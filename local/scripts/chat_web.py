#!/usr/bin/env python3
"""Caramel-2 实时对话网页 —— 在 upstream web.py 之上扩展，不改动 upstream 任何文件。

复用（不重写）：
  upstream web.py      HTML/CSS 外壳、/api/generate 合成台、/generations/*.wav 播放、/api/list 列表
  upstream caramel.py  CaramelEngine（generate / stream）
  本仓 local/scripts/voice-loop.py  ASR（whisper tiny.en）、应答脑 llm_reply、麦克风电平探测

新增（upstream 没有的那一段）：
  浏览器麦克风采集 → ffmpeg 转 16k 单声道 → ASR → LLM 应答 → CaramelEngine 合成 → 浏览器回放

用法：
  .venv/bin/python local/scripts/chat_web.py [--port 7860]
  浏览器打开 http://127.0.0.1:7860
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np
import soundfile as sf

PROJ = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # 不在仓库根留 __pycache__（上游目录保持干净）
sys.path.insert(0, str(PROJ))
sys.path.insert(0, str(SCRIPTS))

import llm_client  # noqa: E402  多 provider 客户端（模型目录 / 引擎判定）
import turn_log  # noqa: E402  试用调试日志（local/debug/，已 gitignore）
import web as upstream_web  # noqa: E402  upstream 自己的网页实现
from caramel import OUT_DIR, SAMPLE_RATE, STYLES, VOICES, CaramelEngine  # noqa: E402

# 文件名带连字符，不能直接 import，按路径加载
import importlib.util as _ilu  # noqa: E402

_spec = _ilu.spec_from_file_location("voice_loop", SCRIPTS / "voice-loop.py")
voice_loop = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(voice_loop)

MAX_CHAT_BYTES = 16 * 1024 * 1024
MAX_AUDIO_SEC = 60


# 必须 raw 字符串：面板 JS 自带 \n 转义，非 raw 会被 Python 先吃掉 → 整段脚本语法错误。
CHAT_PANEL = r"""
<style>
#chat{border:1px solid var(--fg,#888);border-radius:10px;padding:12px 14px;margin:0 0 18px;}
#chat h2{margin:.1em 0 .6em;font-size:1.05em;}
#chat .row{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:8px 0;}
#chat .row label{font-size:.85em;display:flex;gap:4px;align-items:center;}
#chat select,#chat input[type=text]{padding:4px 6px;border-radius:6px;border:1px solid var(--fg,#888);
  background:var(--bg,#fff);color:var(--fg,#222);font-size:.9em;}
#chat #cText{flex:1;min-width:180px;}
#chat .log{max-height:340px;overflow:auto;border:1px solid var(--fg,#888);border-radius:8px;padding:8px;margin:8px 0;
  font-size:.92em;line-height:1.5;}
#chat .turn{border-left:3px solid #999;padding:5px 9px;margin:9px 0;border-radius:0 6px 6px 0;}
#chat .turn.me{border-left-color:#e08030;}
#chat .turn.ai{border-left-color:#2a7;}
#chat .who{font-size:.78em;opacity:.7;}
#chat .txt{white-space:pre-wrap;}
#chat .play{margin-top:5px;font-size:.78em;padding:2px 10px;border-radius:6px;
  border:1px solid var(--fg,#888);background:transparent;color:var(--fg,#222);cursor:pointer;}
#chat .play:disabled{opacity:.35;cursor:default;}
#chat .status{font-size:.82em;opacity:.75;min-height:1.2em;}
</style>
<section id="chat">
  <h2>实时对话 · English practice</h2>
  <div class="row">
    <label>角色 <select id="cRole">
      <option value="tutor" selected>教练 tutor</option>
      <option value="partner">搭档 partner</option>
      <option value="interviewer">面试官 interviewer</option>
    </select></label>
    <label>水平 <select id="cLevel">
      <option value="beginner">beginner</option>
      <option value="intermediate" selected>intermediate</option>
      <option value="advanced">advanced</option>
    </select></label>
    <label>对方音色 <select id="cPartner"></select></label>
    <label>我的音色 <select id="cMine"></select></label>
    <label>语气 <select id="cStyle"></select></label>
    <label>取样 <select id="cBest">
      <option value="1" selected>快 1 take</option>
      <option value="4">干净 4 takes</option>
    </select></label>
    <label>模式 <select id="cMode">
      <option value="stream" selected>流式（先出声）</option>
      <option value="whole">整段（语气可选）</option>
    </select></label>
    <label>麦克风 <select id="cDev"><option value="">浏览器默认</option></select></label>
    <label>文本模型 <select id="cModel" title="当应答脑的大模型（目录 = 已配置的大模型来源合并结果；★ = 当前默认）"></select></label>
    <label>语速 <input type="range" id="cRate" min="0.7" max="1.4" step="0.05" value="1" style="width:96px">
      <span id="cRateVal">1.00×</span></label>
    <button type="button" class="link-btn" id="cStopPlay" title="立刻停掉正在播放的一切（实时语音 + 回放）">⏹ 停止播放</button>
  </div>
  <div class="row">
    <button type="button" class="primary" id="cRec">● 录音</button>
    <button type="button" class="link-btn" id="cStop" disabled>■ 停止</button>
    <input type="text" id="cText" placeholder="或直接打字，Enter 发送">
    <button type="button" class="link-btn" id="cSend">发送</button>
  </div>
  <div class="log" id="cLog"></div>
  <div class="status" id="cStatus"></div>
</section>
<script>
(function () {
  var logEl = document.getElementById("cLog");
  var st = document.getElementById("cStatus");
  var rec = document.getElementById("cRec");
  var stop = document.getElementById("cStop");
  var send = document.getElementById("cSend");
  var textEl = document.getElementById("cText");
  var devSel = document.getElementById("cDev");
  var voiceSel = document.getElementById("cPartner");
  var mineSel = document.getElementById("cMine");
  var styleSel = document.getElementById("cStyle");
  var modeSel = document.getElementById("cMode");
  var modelSel = document.getElementById("cModel");
  var hist = [];
  var mr = null, chunks = [], stream = null;
  var actx = null;
  var nextAt = 0;
  var rate = 1.0;
  var rateEl = document.getElementById("cRate");
  var rateVal = document.getElementById("cRateVal");
  var activeSources = [];
  var activeAudios = [];
  var currentTurn = null;

  // 上游没有语速参数：模型的词速是固有的。语速只能在**播放层**调（音调不变），
  // 而且可以拖到正在播放的声音上 —— 这就是「实时调整」能做到的最真的一层。
  function setRate(v) {
    rate = v;
    if (rateVal) { rateVal.textContent = v.toFixed(2) + "×"; }
    activeSources.forEach(function (s) { try { s.playbackRate.value = v; } catch (e) {} });
    activeAudios.forEach(function (a) { try { a.playbackRate = v; } catch (e) {} });
  }
  if (rateEl) {
    rateEl.addEventListener("input", function () { setRate(parseFloat(rateEl.value)); });
    setRate(1.0);
  }
  var stopPlayEl = document.getElementById("cStopPlay");
  if (stopPlayEl) {
    stopPlayEl.addEventListener("click", function () {
      stopAllAudio();
      status("已停止播放");
    });
  }

  function ensureCtx() {
    if (!actx) {
      var AC = window.AudioContext || window.webkitAudioContext;
      actx = new AC();
    }
    if (actx.state === "suspended") { actx.resume(); }
    return actx;
  }
  function b64(s) { return btoa(unescape(encodeURIComponent(s))); }
  function unb64(s) { return decodeURIComponent(escape(atob(s))); }
  function status(t) { st.textContent = t; }

  function addTurn(who, tag, text, cls) {
    var d = document.createElement("div");
    d.className = "turn " + cls;
    var w = document.createElement("div");
    w.className = "who";
    w.textContent = who + " · " + tag;
    var t = document.createElement("div");
    t.className = "txt";
    t.textContent = text;
    var b = document.createElement("button");
    b.className = "play";
    b.textContent = "▶ 回放";
    b.disabled = true;
    var rb = document.createElement("button");
    rb.className = "play";
    rb.textContent = "🎲 换一稿";
    rb.disabled = true;
    d.appendChild(w); d.appendChild(t); d.appendChild(b); d.appendChild(rb);
    logEl.appendChild(d);
    logEl.scrollTop = logEl.scrollHeight;
    return { root: d, btn: b, rbtn: rb, txt: t, url: null, audio: null, last: 0 };
  }

  // 播放控制：
  //  · 同一时刻只放一段 —— 连点两次不会叠音（第二次变暂停）
  //  · 120ms 内的重复点击直接忽略（防抖）
  //  · ⏹ 停止播放：立刻掐掉实时语音（对方说到一半不想听了）
  function stopAllAudio() {
    activeAudios.forEach(function (a) { try { a.pause(); a.currentTime = 0; } catch (e) {} });
    activeAudios = [];
    var srcs = activeSources;
    activeSources = [];
    srcs.forEach(function (s) { try { s.stop(); } catch (e) {} });
    nextAt = 0;
    if (currentTurn) {
      currentTurn.btn.textContent = "▶ 回放";
      currentTurn.audio = null;
      currentTurn = null;
    }
  }

  function setPlay(turn, url) {
    turn.url = url;
    turn.btn.disabled = false;
    turn.btn.textContent = "▶ 回放";
    turn.btn.onclick = function () { togglePlay(turn); };
  }

  function togglePlay(turn) {
    var now = Date.now();
    if (now - (turn.last || 0) < 120) { return; }    // 防抖：手抖连点不算两次
    turn.last = now;
    if (!turn.url) { return; }
    if (currentTurn === turn && turn.audio) {
      if (turn.audio.paused) {                       // 暂停 → 继续
        turn.audio.play().catch(function () {});
        turn.btn.textContent = "⏸ 暂停";
      } else {                                        // 正在播 → 暂停
        turn.audio.pause();
        turn.btn.textContent = "▶ 继续";
      }
      return;
    }
    stopAllAudio();                                  // 播新的之前，先把旧的停了
    var a = new Audio(turn.url);
    a.playbackRate = rate;
    turn.audio = a;
    currentTurn = turn;
    activeAudios.push(a);
    a.onended = function () {
      activeAudios = activeAudios.filter(function (x) { return x !== a; });
      if (currentTurn === turn) { turn.btn.textContent = "▶ 回放"; currentTurn = null; }
    };
    a.play().then(function () { turn.btn.textContent = "⏸ 暂停"; })
            .catch(function () { turn.btn.textContent = "▶ 回放"; });
  }

  function scheduleChunk(f32, sr) {
    var c = ensureCtx();
    var buf = c.createBuffer(1, f32.length, sr);
    buf.copyToChannel(f32, 0);
    var src = c.createBufferSource();
    src.buffer = buf;
    src.playbackRate.value = rate;
    src.connect(c.destination);
    var t0 = Math.max(nextAt, c.currentTime + 0.03);
    src.start(t0);
    nextAt = t0 + buf.duration;
    activeSources.push(src);
    src.onended = function () {
      activeSources = activeSources.filter(function (x) { return x !== src; });
    };
  }

  function b64bytes(s) {
    var bin = atob(s);
    var out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) { out[i] = bin.charCodeAt(i); }
    return out;
  }
  function pushPcm(u8, sr, state) {
    var buf = new Uint8Array(state.rest.length + u8.length);
    buf.set(state.rest, 0);
    buf.set(u8, state.rest.length);
    var n = buf.length - (buf.length % 4);
    if (n > 0) {
      var f32 = new Float32Array(buf.buffer, 0, n / 4);
      scheduleChunk(f32, sr);
    }
    state.rest = buf.slice(n);
  }

  function syncMode() {
    // 流式也能选语气了：我们在自己的 stream_with_style 里把 style 接进 upstream 的 _patches，
    // upstream 文件仍然零改动。
    styleSel.disabled = false;
    styleSel.title = "";
  }
  modeSel.addEventListener("change", syncMode);

  function reseed(turn, text, voice, style) {
    if (!text || !turn.rbtn) { return; }
    turn.rbtn.disabled = true;
    fetch("/api/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text, voice: voice, style: style,
                             seed: Math.floor(Math.random() * 900000) })
    }).then(function (r) { return r.json(); }).then(function (j) {
      if (j && j.url) { setPlay(turn, j.url); }
      turn.rbtn.disabled = false;
    }).catch(function () { turn.rbtn.disabled = false; });
  }

  function cfg() {
    return {
      partner_voice: voiceSel.value,
      my_voice: mineSel.value,
      style: styleSel.value,
      level: document.getElementById("cLevel").value,
      role: document.getElementById("cRole").value,
      best_of: parseInt(document.getElementById("cBest").value, 10),
      model_pick: modelSel ? modelSel.value : "",
      history: hist
    };
  }

  function pushHist(q, a) {
    hist.push([q, a]);
    if (hist.length > 6) { hist = hist.slice(-6); }
  }

  function speakMine(text, mine, style, turn) {
    if (!text) { return; }
    fetch("/api/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text, voice: mine, style: style })
    }).then(function (r) { return r.json(); }).then(function (j) {
      if (j && j.url) { setPlay(turn, j.url); }
    }).catch(function () {});
  }

  function runStream(payload) {
    status("识别 / 思考中…");
    var t0 = Date.now();
    var mine = payload.my_voice, partner = payload.partner_voice;
    fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      if (!res.ok) { throw new Error("HTTP " + res.status); }
      var tr = unb64(res.headers.get("X-Transcript") || "");
      var sr = parseInt(res.headers.get("X-Sample-Rate") || "48000", 10);
      var tMine = addTurn("我", mine, tr || "…", "me");
      var tAi = addTurn("对方", partner, "", "ai");
      nextAt = 0;
      var state = { rest: new Uint8Array(0) };
      var first = 0, reply = "", fin = null;
      var reader = res.body.getReader();
      var dec = new TextDecoder();
      var buf = "";
      function onEvent(ev, data) {
        var j = {};
        try { j = JSON.parse(data); } catch (e) { return; }
        if (ev === "delta") {
          reply += j.text || "";
          tAi.txt.textContent = reply;
          logEl.scrollTop = logEl.scrollHeight;
        } else if (ev === "cut") {
          reply = j.text || reply;      // 超上限被截断：字幕跟声音对齐
          tAi.txt.textContent = reply;
        } else if (ev === "pcm") {
          if (!first) { first = Date.now(); status("首声 " + (first - t0) + " ms（端到端）"); }
          pushPcm(b64bytes(j.b64), sr, state);
        } else if (ev === "final") {
          fin = j;
        } else if (ev === "error") {
          throw new Error(j.message || "服务端错误");
        }
      }
      function pump() {
        return reader.read().then(function (r) {
          if (r.done) { return null; }
          buf += dec.decode(r.value, { stream: true });
          var idx;
          while ((idx = buf.indexOf("\n\n")) >= 0) {
            var block = buf.slice(0, idx);
            buf = buf.slice(idx + 2);
            var ev = "", data = "";
            block.split("\n").forEach(function (ln) {
              if (ln.indexOf("event:") === 0) { ev = ln.slice(6).trim(); }
              else if (ln.indexOf("data:") === 0) { data += ln.slice(5).trim(); }
            });
            if (ev) { onEvent(ev, data); }
          }
          return pump();
        });
      }
      return pump().then(function () {
        var total = Date.now() - t0;
        if (fin) {
          reply = fin.reply || reply;
          tAi.txt.textContent = fin.display || reply;
          if (fin.partner_file) { setPlay(tAi, "/generations/" + fin.partner_file); }
        }
        if (!reply) { throw new Error("没有拿到回复"); }
        pushHist(tr, reply);
        speakMine(tr, mine, payload.style, tMine);
        tAi.rbtn.disabled = false;
        tMine.rbtn.disabled = false;
        tAi.rbtn.onclick = function () { reseed(tAi, reply, partner, payload.style); };
        tMine.rbtn.onclick = function () { reseed(tMine, tr, mine, payload.style); };
        var who = (fin && fin.llm) ? (fin.llm.provider + "/" + fin.llm.model + " · " +
                    (fin.llm.engine === "pi-ai" ? "Pi引擎" : "原生")) : "";
        var wtxt = "";
        if (fin && fin.reply_words != null) {
          wtxt = " · " + fin.reply_words + " 词（目标 ≤" + fin.reply_target + "）· 分 " +
                  fin.tts_batches + " 段合成" + (fin.truncated ? "（已到段数上限）" : "");
        }
        status("首声 " + (first - t0) + " ms（端到端）· 全程 " + total + " ms" +
               (who ? " · " + who : "") + wtxt + " · 每句都可点「回放」");
      });
    }).catch(function (e) { status("失败：" + e.message); });
  }

  function runWhole(payload) {
    status("识别 / 思考中…");
    var mine = payload.my_voice, partner = payload.partner_voice;
    fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (j) {
      if (j.error) { throw new Error(j.error); }
      var tMine = addTurn("我", mine, j.transcript, "me");
      var tAi = addTurn("对方", partner, j.display || j.reply, "ai");
      pushHist(j.transcript, j.reply);
      setPlay(tAi, j.url);
      speakMine(j.transcript, mine, payload.style, tMine);
      tAi.rbtn.disabled = false;
      tMine.rbtn.disabled = false;
      tAi.rbtn.onclick = function () { reseed(tAi, j.reply, partner, payload.style); };
      tMine.rbtn.onclick = function () { reseed(tMine, j.transcript, mine, payload.style); };
      var wt = (j.reply_words != null) ? (" · " + j.reply_words + " 词（目标 ≤" + j.reply_target +
                  "）· 分 " + j.tts_batches + " 段合成" + (j.truncated ? "（已到段数上限）" : "")) : "";
      status("全程 " + j.total + " s · 合成 " + j.tts_elapsed.toFixed(2) + " s" + wt);
    }).catch(function (e) { status("失败：" + e.message); });
  }

  function sendTurn(base) {
    var c = cfg();
    for (var k in c) { base[k] = c[k]; }
    stopAllAudio();                    // 新一轮开始前，先停掉上一轮的声音
    if (modeSel.value === "stream") { runStream(base); } else { runWhole(base); }
  }

  fetch("/api/config").then(function (r) { return r.json(); }).then(function (cfgd) {
    cfgd.voices.forEach(function (v) {
      var o1 = document.createElement("option"); o1.value = v; o1.textContent = v; voiceSel.appendChild(o1);
      var o2 = document.createElement("option"); o2.value = v; o2.textContent = v; mineSel.appendChild(o2);
    });
    // 常用的排前面，其余仍可选（上游支持的语气一个不删）
    var STYLE_ORDER = ["normal", "happy", "thinking"];
    var styles = cfgd.styles.slice();
    styles.sort(function (a, b) {
      var ia = STYLE_ORDER.indexOf(a), ib = STYLE_ORDER.indexOf(b);
      if (ia < 0) { ia = 99; }
      if (ib < 0) { ib = 99; }
      return ia - ib;
    });
    styles.forEach(function (s) {
      var o = document.createElement("option"); o.value = s; o.textContent = s; styleSel.appendChild(o);
    });
    if (cfgd.voices.indexOf("caramel-2-female") >= 0) { voiceSel.value = "caramel-2-female"; }
    if (cfgd.voices.indexOf("caramel-2-male") >= 0) { mineSel.value = "caramel-2-male"; }
    if (cfgd.styles.indexOf("normal") >= 0) { styleSel.value = "normal"; }
  }).catch(function () {});

  // 模型选择器：目录来自服务端 /api/models（本项目配置 + 可选的外部注册表合并结果）。
  // 只读不改 —— 想加模型就改对应的注册表文件，刷新页面就能看到。
  function fillModels(data) {
    if (!modelSel) { return; }
    var saved = "";
    try { saved = localStorage.getItem("caramel.chat.model") || ""; } catch (e) {}
    modelSel.innerHTML = "";
    var groups = (data && data.groups) || [];
    var defVal = "";
    groups.forEach(function (g) {
      var og = document.createElement("optgroup");
      og.label = g.provider + (g.from_pi ? " · Pi" : "");
      (g.models || []).forEach(function (m) {
        var o = document.createElement("option");
        o.value = g.provider + "|" + m.id;
        o.textContent = m.id + (m.default ? " ★" : "") + (m.engine === "pi-ai" ? " · Pi引擎" : " · 原生");
        og.appendChild(o);
        // 第一组里的 ★ = 全局默认（groups 的顺序 = provider 的优先级顺序）
        if (m.default && !defVal) { defVal = o.value; }
      });
      modelSel.appendChild(og);
    });
    if (!modelSel.options.length) {
      var o0 = document.createElement("option");
      o0.value = ""; o0.textContent = "默认（用配置里的）";
      modelSel.appendChild(o0);
    }
    // 注意：select 一旦有 option，浏览器会自动选中第一个 —— 所以必须显式覆盖，
    // 不能靠「value 为空」来判断（那会把 ★ 默认项跳过去）。
    var want = saved || defVal;
    if (want) { modelSel.value = want; }
    if (!modelSel.value && modelSel.options.length) { modelSel.selectedIndex = 0; }
    try { localStorage.setItem("caramel.chat.model", modelSel.value); } catch (e) {}
  }
  if (modelSel) {
    modelSel.addEventListener("change", function () {
      try { localStorage.setItem("caramel.chat.model", modelSel.value); } catch (e) {}
      status("文本模型：" + modelSel.value.replace("|", " / "));
    });
  }
  fetch("/api/models").then(function (r) { return r.json(); }).then(fillModels).catch(function () {
    if (modelSel) { modelSel.innerHTML = "<option value=''>默认（用配置里的）</option>"; }
  });

  function fillDevices() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) { return; }
    navigator.mediaDevices.enumerateDevices().then(function (list) {
      var keep = devSel.value;
      devSel.innerHTML = "";
      var d0 = document.createElement("option");
      d0.value = ""; d0.textContent = "浏览器默认";
      devSel.appendChild(d0);
      list.forEach(function (d) {
        if (d.kind === "audioinput") {
          var o = document.createElement("option");
          o.value = d.deviceId;
          o.textContent = d.label || ("输入 " + d.deviceId.slice(0, 8));
          devSel.appendChild(o);
        }
      });
      devSel.value = keep;
    }).catch(function () {});
  }
  fillDevices();
  syncMode();

  rec.onclick = function () {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { status("此浏览器不支持麦克风采集"); return; }
    var cons = devSel.value ? { audio: { deviceId: { exact: devSel.value } } } : { audio: true };
    navigator.mediaDevices.getUserMedia(cons).then(function (s) {
      stream = s; chunks = [];
      var mime = "";
      ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].some(function (m) {
        if (window.MediaRecorder && MediaRecorder.isTypeSupported(m)) { mime = m; return true; }
        return false;
      });
      mr = mime ? new MediaRecorder(s, { mimeType: mime }) : new MediaRecorder(s);
      mr.ondataavailable = function (e) { if (e.data && e.data.size) { chunks.push(e.data); } };
      mr.onstop = function () {
        rec.disabled = false; stop.disabled = true;
        var blob = new Blob(chunks, { type: chunks[0] ? chunks[0].type : "audio/webm" });
        blob.arrayBuffer().then(function (buf) {
          var bytes = new Uint8Array(buf);
          var bin = "", CH = 0x8000;
          for (var i = 0; i < bytes.length; i += CH) {
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
          }
          sendTurn({ audio_b64: btoa(bin) });
        }).catch(function (e) { status("音频编码失败：" + e.message); });
      };
      mr.start();
      rec.disabled = true; stop.disabled = false;
      status("录音中… 说完点「停止」");
      fillDevices();
    }).catch(function (e) { status("麦克风被拒绝：" + e.message); });
  };
  stop.onclick = function () { if (mr && mr.state !== "inactive") { mr.stop(); } };
  send.onclick = function () {
    var t = textEl.value.trim();
    if (!t) { return; }
    textEl.value = "";
    sendTurn({ text: t });
  };
  textEl.addEventListener("keydown", function (ev) { if (ev.key === "Enter") { send.onclick(); } });
})();
</script>
"""


def build_page() -> str:
    """把对话面板注入 upstream 的页面外壳；upstream 改结构时这里会显式失败而不是静默跑偏。"""
    html = upstream_web.HTML
    for anchor in ("<main>", "<body>"):
        if anchor in html:
            return html.replace(anchor, anchor + "\n" + CHAT_PANEL, 1)
    raise RuntimeError("upstream web.py 的页面骨架变了，注入锚点 <main>/<body> 都没找到，需要更新 build_page()。")


def decode_audio(b64: str, max_sec: int = MAX_AUDIO_SEC) -> Path:
    """浏览器上传的音频（webm/opus 或 mp4）→ 16k 单声道 wav，whisper 需要这个格式。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="caramel_chat_"))
    raw = tmpdir / "in.audio"
    raw.write_bytes(base64.b64decode(b64))
    wav = tmpdir / "in.wav"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-i", str(raw), "-t", str(max_sec),
           "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=40)
    if not wav.exists() or wav.stat().st_size <= 44:
        raise ValueError("无法解码浏览器音频：" + (proc.stderr.decode("utf-8", "replace")[:200] or "ffmpeg 无输出"))
    return wav


def model_override(pick: str) -> dict:
    """把 UI 传来的 'provider|model' 转成 llm_client.resolve() 的覆盖参数。

    只覆盖 provider / model —— base_url、key、协议仍按该 provider 自己的配置走：
    本项目的 local/config/llm.json 优先级最高，可以压过外部注册表 ⇒ 这边能用另一套。
    """
    pick = (pick or "").strip()
    if not pick:
        return {}
    if "|" not in pick:
        raise ValueError("模型选择格式不对，应为 provider|model。")
    prov, model = (x.strip() for x in pick.split("|", 1))
    if not prov or not model:
        raise ValueError("模型选择格式不对，应为 provider|model。")
    try:
        groups = llm_client.model_catalog().get("groups") or []
    except Exception:  # noqa: BLE001
        groups = []
    if groups:
        known = {g["provider"]: [m["id"] for m in g.get("models") or []] for g in groups}
        if prov not in known:
            raise ValueError("没有这个模型源：%s（可选：%s）" % (prov, "、".join(sorted(known))))
        if model not in known[prov]:
            raise ValueError("%s 里没有模型 %s（可选：%s）" % (prov, model, "、".join(known[prov])))
    return {"provider": prov, "model": model}


def analyze_turn(req: dict) -> tuple:
    """一轮对话的前半段：识别 + 应答（不含合成）。返回 (transcript, reply, stats)。"""
    audio_b64 = req.get("audio_b64")
    if audio_b64:
        wav = decode_audio(audio_b64)
        try:
            transcript = voice_loop.transcribe(wav)
        finally:
            shutil.rmtree(wav.parent, ignore_errors=True)
    else:
        transcript = str(req.get("text") or "").strip()
    if not transcript:
        raise ValueError("既没听到内容，也没有文字输入。")
    level = req.get("level") or "intermediate"
    role = req.get("role") or "tutor"
    hist = []
    for item in (req.get("history") or [])[-6:]:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            hist.append((str(item[0]), str(item[1])))
    reply = voice_loop.llm_reply(transcript, level, role, hist,
                                 override=model_override(req.get("model_pick")))
    if reply.startswith("LLM brain"):
        raise ValueError("应答大脑暂时不可用：" + reply.replace("LLM brain", "").strip(" :"))
    batches, cut_batch = voice_loop.plan_batches(reply)
    stats = {"reply_words": voice_loop.word_count(reply),
             "reply_target": voice_loop.MAX_REPLY_WORDS,
             "tts_batches": len(batches),
             "truncated": cut_batch}
    return transcript, reply, stats


def chat_pipeline(server, req: dict) -> dict:
    """整段模式：识别 → 应答 → 一次性合成（语气可选）。"""
    t0 = time.perf_counter()
    transcript, reply, stats = analyze_turn(req)
    voice = req.get("partner_voice") or req.get("voice") or VOICES[0]
    style = req.get("style") or "normal"
    try:
        best_of = max(1, min(4, int(req.get("best_of") or 1)))
    except (TypeError, ValueError):
        best_of = 1
    path, duration, elapsed = synthesize(server, reply, voice, style, best_of=best_of,
                                          out_name="chat_%s" % hashlib.sha1(
                                              ("%s|%s|%s" % (reply, voice, style)).encode("utf-8")).hexdigest()[:16])
    try:
        samples, _sr = sf.read(str(path), always_2d=False)
    except Exception:  # noqa: BLE001
        samples = np.zeros(0, dtype=np.float32)
    turn_log.record(
        mode="whole",
        transcript=transcript,
        reply=reply,
        style=style,
        voice=voice,
        model_pick=req.get("model_pick") or "",
        reply_words=stats.get("reply_words"),
        tts_batches=stats.get("tts_batches"),
        truncated=bool(stats.get("truncated")),
        total_ms=int((time.perf_counter() - t0) * 1000),
        file=path.name,
        audio=turn_log.audio_stats(samples, SAMPLE_RATE),
    )
    return {
        "transcript": transcript,
        "reply": reply,
        "display": voice_loop.strip_pause_tags(reply),
        "url": "/generations/" + path.name,
        "duration": duration,
        "tts_elapsed": elapsed,
        "total": round(time.perf_counter() - t0, 2),
        "partner_voice": voice,
        "model_pick": req.get("model_pick") or "",
        "reply_words": stats.get("reply_words"),
        "reply_target": stats.get("reply_target"),
        "tts_batches": stats.get("tts_batches"),
        "truncated": bool(stats.get("truncated")),
    }


def synthesize(server, text: str, voice: str, style: str, best_of: int = 1,
               seed=None, out_name: str = None):
    """按句切分 → 逐段合成 → 拼成一个 wav。返回 (path, duration, elapsed)。"""
    chunks, _cut = voice_loop.plan_batches(text)
    chunks = [c for c in chunks if c.strip()]
    if not chunks:
        raise ValueError("没有可念的内容（洗掉 markdown 之后是空的）。")
    pieces, total, first = [], 0.0, None
    for i, c in enumerate(chunks):
        name = out_name if (out_name and i == 0) else ("%s_p%d" % (out_name or "chat_tmp", i))
        kw = {}
        if seed is not None:
            kw["seed"] = int(seed) + i
        path, _dur, el = server.model.submit(
            server.engine.generate, c, voice=voice, style=style, best_of=best_of,
            output=Path(name + ".wav"), **kw
        ).result()
        if first is None:
            first = path
        total += el
        data, _sr = sf.read(str(path))
        pieces.append(data)
        if i:
            try:
                Path(path).unlink()
            except OSError:
                pass
    if len(pieces) == 1:
        return first, len(pieces[0]) / SAMPLE_RATE, total
    merged = np.concatenate(pieces)
    final = OUT_DIR / ((out_name or "chat_tmp") + ".wav")
    sf.write(str(final), merged, SAMPLE_RATE, subtype="PCM_24")
    return final, len(merged) / SAMPLE_RATE, total


def speak_cached(server, req: dict) -> dict:
    """把一段文字合成成语音并**缓存**：同样的（文字, 音色, 语气）只生成一次，之后直接回放。"""
    text = str(req.get("text") or "").strip()
    if not text:
        raise ValueError("空文本，没法合成。")
    voice = req.get("voice") or VOICES[0]
    style = req.get("style") or "normal"
    seed = req.get("seed")
    try:
        seed = int(seed) if seed is not None else None
    except (TypeError, ValueError):
        seed = None
    key = hashlib.sha1(("%s|%s|%s|%s" % (text, voice, style, seed)).encode("utf-8")).hexdigest()[:16]
    out = OUT_DIR / ("chat_%s.wav" % key)
    if out.exists():
        try:
            info = sf.info(str(out))
            return {"url": "/generations/" + out.name, "duration": info.duration, "cached": True}
        except Exception:  # noqa: BLE001
            pass
    path, duration, elapsed = synthesize(server, text, voice, style, best_of=1,
                                          seed=seed, out_name=out.stem)
    return {"url": "/generations/" + path.name, "duration": duration,
            "elapsed": elapsed, "cached": False, "seed": seed}


def _stream_producer(engine, text: str, voice: str, q, style: str = "normal") -> None:
    """在 MLX 线程里跑流式合成，把音频块塞进队列（HTTP 线程只负责写 socket）。"""
    try:
        for chunk in voice_loop.master_stream(voice_loop.stream_with_style(engine, text, voice, style)):
            q.put(chunk)
        q.put(None)
    except Exception as exc:  # noqa: BLE001
        q.put(exc)


class ChatHandler(upstream_web.Handler):
    """在 upstream Handler 上加对话路由；其余路由（合成台/文件/列表）原样交给上游。"""

    def do_GET(self):  # noqa: N802
        if self.path == "/":
            self._send(200, "text/html; charset=utf-8", build_page().encode("utf-8"))
        elif self.path == "/api/config":
            body = json.dumps({"voices": list(VOICES), "styles": list(STYLES.keys())}).encode("utf-8")
            self._send(200, "application/json", body)
        elif self.path == "/api/models":
            try:
                cat = llm_client.model_catalog()
            except Exception as exc:  # noqa: BLE001
                cat = {"groups": [], "error": str(exc)}
            body = json.dumps(cat, ensure_ascii=False).encode("utf-8")
            self._send(200, "application/json", body)
        elif self.path == "/api/devices":
            items = []
            for num, name in voice_loop.audio_devices():
                try:
                    db = voice_loop.probe_level(num, seconds=0.8)
                except Exception:  # noqa: BLE001
                    db = -120.0
                items.append({"index": num, "name": name, "dbfs": round(db, 1)})
            body = json.dumps({"items": items}, ensure_ascii=False).encode("utf-8")
            self._send(200, "application/json", body)
        else:
            super().do_GET()

    def do_POST(self):  # noqa: N802
        if self.path == "/api/chat/stream":
            self._handle_stream()
            return
        if self.path == "/api/speak":
            self._handle_speak()
            return
        if self.path != "/api/chat":
            super().do_POST()
            return
        if not self._from_local_page():
            self._send(403, "application/json", b'{"error":"Use the local page."}')
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= MAX_CHAT_BYTES:
                raise ValueError("请求体为空或过大。")
            req = json.loads(self.rfile.read(n))
            body = self.server.work.submit(chat_pipeline, self.server, req).result()
            self._send(200, "application/json", json.dumps(body, ensure_ascii=False).encode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            err = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
            self._send(400, "application/json", err)

    def _handle_speak(self):
        """把一句话合成为语音文件（同文同音色只生成一次，之后可反复回放）。"""
        if not self._from_local_page():
            self._send(403, "application/json", b'{"error":"Use the local page."}')
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= MAX_CHAT_BYTES:
                raise ValueError("请求体为空或过大。")
            req = json.loads(self.rfile.read(n))
            body = self.server.work.submit(speak_cached, self.server, req).result()
            self._send(200, "application/json", json.dumps(body, ensure_ascii=False).encode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            err = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
            self._send(400, "application/json", err)

    def _sse(self, name, data):
        """写一条 SSE 事件。"""
        payload = ("event: %s\ndata: %s\n\n" % (name, json.dumps(data, ensure_ascii=False))).encode("utf-8")
        self.wfile.write(payload)
        self.wfile.flush()

    def _handle_stream(self):
        """流式模式。

        默认走 **SSE**：LLM 逐 token 出 → 按句切开 → 一句合成完立刻推给浏览器，
        边生成边出声，字幕同步长出来。
        客户端带 Accept: application/octet-stream 时走旧协议（整段 LLM + 裸 PCM body）。
        """
        if not self._from_local_page():
            self._send(403, "application/json", b'{"error":"Use the local page."}')
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= MAX_CHAT_BYTES:
                raise ValueError("请求体为空或过大。")
            req = json.loads(self.rfile.read(n))
        except Exception as exc:  # noqa: BLE001
            err = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
            self._send(400, "application/json", err)
            return
        if "application/octet-stream" in (self.headers.get("Accept") or ""):
            self._handle_stream_pcm(req)
        else:
            self._handle_stream_sse(req)

    def _handle_stream_sse(self, req):
        """SSE 流式：识别 → LLM 流式 → 按句合成 → PCM 事件边生成边推。"""
        t0 = time.perf_counter()
        audio_b64 = req.get("audio_b64")
        if audio_b64:
            wav = decode_audio(audio_b64)
            try:
                transcript = voice_loop.transcribe(wav)
            finally:
                shutil.rmtree(wav.parent, ignore_errors=True)
        else:
            transcript = str(req.get("text") or "").strip()
        if not transcript:
            self._send(400, "application/json",
                       json.dumps({"error": "既没听到内容，也没有文字输入。"}, ensure_ascii=False).encode("utf-8"))
            return
        level = req.get("level") or "intermediate"
        role = req.get("role") or "tutor"
        hist = []
        for item in (req.get("history") or [])[-6:]:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                hist.append((str(item[0]), str(item[1])))
        voice = req.get("partner_voice") or req.get("voice") or VOICES[0]
        style = req.get("style") or "normal"
        try:
            override = model_override(req.get("model_pick"))
        except ValueError as exc:
            self._send(400, "application/json",
                       json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8"))
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Transcript", base64.b64encode(transcript.encode("utf-8")).decode("ascii"))
        self.send_header("X-Sample-Rate", str(SAMPLE_RATE))
        self.end_headers()
        try:
            self.wfile.flush()
        except Exception:  # noqa: BLE001
            pass

        ev_q = queue.Queue()      # ('delta'|'pcm'|'reply'|'cut'|'error'|'done', 值)
        sent_q = queue.Queue()    # 一句一句的文本，交给合成线程
        stats = {"chunks": 0}     # 实际送去合成的块数

        def llm_producer():
            """LLM → 句子 → **分批**合成。

            长度闸门（上游实测：长回复错词率 8.5%、短回复 2.1%）：
              · **回复不砍** —— 提示词已要求「更少、更简单的词」；万一还是长，
                就**切成几段短句分别合成**（上游原话：split long text into shorter pieces）；
              · 每段都洗掉 markdown/emoji，字幕 = 声音；
              · 只有批数多到不像「一轮对话」（默认 8 段）才停，并明确报出来。
            """
            buf = ""
            batches = 0
            kept = []          # 已送去合成的句子（已洗掉 markdown）
            cut = [False]      # 撞到批数上限（保险丝）
            final_text = [""]
            errored = [False]

            def push(part: str) -> bool:
                """送一段去合成。返回 False = 撞到批数上限。"""
                nonlocal batches
                if batches >= voice_loop.MAX_TTS_BATCHES:
                    cut[0] = True
                    return False
                batches += 1
                kept.append(part)
                sent_q.put(part)
                return True

            def take(sents):
                for s in sents:
                    for part in voice_loop.split_for_tts(s):
                        if not part.strip():
                            continue
                        if not push(part):
                            return

            def flush_tail():
                """最后那句不完整的：照样切批合成。"""
                nonlocal buf
                if not buf.strip():
                    return
                s = buf.strip()
                buf = ""
                take([s])

            try:
                for kind, val in voice_loop.llm_reply_stream(transcript, level, role, hist,
                                                              override=override):
                    if kind == "meta":
                        ev_q.put(("meta", val))
                    elif kind == "delta":
                        if cut[0]:
                            break              # 段数到上限了：**停掉 LLM 生成**（省时间省 token）
                        ev_q.put(("delta", val))
                        buf += val
                        sents, buf = voice_loop.split_incremental(buf)
                        take(sents)
                    elif kind == "final":
                        final_text[0] = val
                        # final 必须 == 已发出的 delta 拼接；只补多出来的尾巴，否则同一句合成两遍
                        if not cut[0] and val.startswith(buf):
                            tail = val[len(buf):]
                            if tail:
                                ev_q.put(("delta", tail))
                                buf += tail
                                sents, buf = voice_loop.split_incremental(buf)
                                take(sents)
                    elif kind == "error":
                        if not cut[0]:      # 预算满了是我们主动停的，产生的报错不算失败
                            errored[0] = True
                            ev_q.put(("error", val))
            except Exception as exc:  # noqa: BLE001
                if not cut[0]:          # 同上：主动停掉的生成不算失败
                    errored[0] = True
                    ev_q.put(("error", "应答脑异常：" + str(exc)))
            finally:
                # 收尾必须把 None 送出去：哪怕 flush_tail 炸了，合成线程也不能永久挂着
                try:
                    flush_tail()
                    if not errored[0]:
                        text = " ".join(kept) if cut[0] else (
                            voice_loop.strip_markup(final_text[0].strip()) or " ".join(kept))
                        if cut[0]:
                            ev_q.put(("cut", {"text": text}))
                        ev_q.put(("reply", {"text": text,
                                            "words": voice_loop.word_count(text),
                                            "batches": batches,
                                            "truncated": cut[0]}))
                except Exception:  # noqa: BLE001
                    pass
                sent_q.put(("flush",))   # 回复结束 ⇒ 立刻把最后这批念掉，不等合并窗口
                sent_q.put(None)

        def tts_worker():
            """把句子合并成「1–3 句、≤28 词」的**一批**再合成。

            为什么等一等：同一口气里接着说的两三句，合成成一批才像**一整句话**；
            分开合成就是「一段一段放」（每批都是模型独立的一次生成 = 各自一次起音）。
            实测 LLM 的句子到达间隔：常见的 0–0.1 s（能并进一批），
            真有停顿的会隔 1 s 以上（那就该分开，停顿本身要听得见）。

            合并窗口 250 ms；回复一结束就立刻冲刷（不等窗口）。
            """
            pending = []
            carry = None
            done = [False]

            def flush():
                nonlocal pending
                if not pending:
                    return
                batch = " ".join(pending)
                pending = []
                if stats["chunks"] >= voice_loop.MAX_TTS_BATCHES:
                    return                      # 保险丝：不再多合成
                stats["chunks"] += 1
                for chunk in voice_loop.master_stream(
                        voice_loop.stream_with_style(self.server.engine, batch, voice, style)):
                    ev_q.put(("pcm", chunk))

            def fits(text):
                return (len(pending) < 3
                        and voice_loop.word_count(" ".join(pending + [text])) <= voice_loop.MAX_TTS_WORDS)

            try:
                while not done[0]:
                    item = carry
                    carry = None
                    if item is None:
                        try:
                            item = sent_q.get(timeout=0.25)
                        except queue.Empty:
                            flush()            # 闲下来 ⇒ 把手上这批念掉
                            continue
                    if item is None:
                        done[0] = True
                        flush()
                        break
                    if isinstance(item, tuple):
                        flush()                # 显式「念掉」标记（回复结束了）
                        continue
                    pending.append(item)
                    deadline = time.perf_counter() + 0.25
                    while len(pending) < 3:
                        left = deadline - time.perf_counter()
                        if left <= 0:
                            break
                        try:
                            nxt = sent_q.get(timeout=left)
                        except queue.Empty:
                            break
                        if nxt is None:
                            done[0] = True
                            break
                        if isinstance(nxt, tuple):
                            carry = nxt
                            break
                        if not fits(nxt):
                            carry = nxt         # 放不下 ⇒ 留给下一批
                            break
                        pending.append(nxt)
                    if len(pending) >= 3 or voice_loop.word_count(" ".join(pending)) >= voice_loop.MAX_TTS_WORDS:
                        flush()
                    if done[0]:
                        flush()
                        break
            except Exception as exc:  # noqa: BLE001
                ev_q.put(("error", "合成失败：" + str(exc)))
            finally:
                ev_q.put(("done", None))

        self.server.work.submit(llm_producer)
        self.server.model.submit(tts_worker)

        pieces, reply, meta = [], "", {}
        reply_stats = {}
        t_llm_first = t_pcm_first = None
        try:
            while True:
                kind, val = ev_q.get()
                if kind == "delta":
                    if t_llm_first is None:
                        t_llm_first = time.perf_counter()
                    self._sse("delta", {"text": val})
                elif kind == "meta":
                    meta = val or {}
                elif kind == "cut":
                    self._sse("cut", {"text": (val or {}).get("text") or ""})
                elif kind == "reply":
                    reply = (val or {}).get("text") or ""
                    reply_stats = val or {}
                elif kind == "pcm":
                    if t_pcm_first is None:
                        t_pcm_first = time.perf_counter()
                    arr = np.asarray(val, dtype=np.float32)
                    pieces.append(arr)
                    self._sse("pcm", {"b64": base64.b64encode(arr.tobytes()).decode("ascii")})
                elif kind == "error":
                    self._sse("error", {"message": val})
                elif kind == "done":
                    break
        except (BrokenPipeError, ConnectionResetError):
            return
        fname = ""
        merged = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
        if pieces and reply:
            fname = "chat_%s.wav" % hashlib.sha1(
                ("%s|%s|%s|stream" % (reply, voice, style)).encode("utf-8")).hexdigest()[:16]
            try:
                sf.write(str(OUT_DIR / fname), merged, SAMPLE_RATE, subtype="PCM_24")
            except Exception:  # noqa: BLE001
                fname = ""
        final = {
            "transcript": transcript,
            "reply": reply,
            "display": voice_loop.strip_pause_tags(reply),
            "partner_file": fname,
            "voice": voice,
            "style": style,
            "llm": meta,
            "reply_words": reply_stats.get("words"),
            "reply_target": voice_loop.MAX_REPLY_WORDS,
            "tts_batches": stats["chunks"],
            "truncated": bool(reply_stats.get("truncated")),
            "tts_chunks": stats["chunks"],
            "llm_first_ms": int((t_llm_first - t0) * 1000) if t_llm_first else None,
            "first_audio_ms": int((t_pcm_first - t0) * 1000) if t_pcm_first else None,
            "total_ms": int((time.perf_counter() - t0) * 1000),
        }
        turn_log.record(
            mode="stream",
            transcript=transcript,
            reply=reply,
            style=style,
            voice=voice,
            llm=meta,
            reply_words=reply_stats.get("words"),
            tts_batches=stats["chunks"],
            truncated=bool(reply_stats.get("truncated")),
            llm_first_ms=final["llm_first_ms"],
            first_audio_ms=final["first_audio_ms"],
            total_ms=final["total_ms"],
            file=fname,
            audio=turn_log.audio_stats(merged, SAMPLE_RATE),
        )
        self._sse("final", final)

    def _handle_stream_pcm(self, req):
        """旧协议：整段 LLM + 裸 PCM body（字幕在响应头）。给脚本化调用用。"""
        try:
            transcript, reply, stats = self.server.work.submit(analyze_turn, req).result()
        except Exception as exc:  # noqa: BLE001
            err = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
            self._send(400, "application/json", err)
            return
        voice = req.get("partner_voice") or req.get("voice") or VOICES[0]
        style = req.get("style") or "normal"
        key = hashlib.sha1(("%s|%s|%s" % (reply, voice, style)).encode("utf-8")).hexdigest()[:16]
        fname = "chat_%s.wav" % key
        q = queue.Queue()
        self.server.model.submit(_stream_producer, self.server.engine, reply, voice, q, style)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("X-Transcript", base64.b64encode(transcript.encode("utf-8")).decode("ascii"))
        self.send_header("X-Reply", base64.b64encode(voice_loop.strip_pause_tags(reply).encode("utf-8")).decode("ascii"))
        self.send_header("X-Sample-Rate", str(SAMPLE_RATE))
        self.send_header("X-Partner-File", fname)
        self.send_header("X-Reply-Words", str(stats.get("reply_words")))
        self.send_header("X-Reply-Target", str(stats.get("reply_target")))
        self.send_header("X-Reply-Batches", str(stats.get("tts_batches")))
        self.end_headers()
        pieces = []
        done = False
        try:
            while True:
                item = q.get()
                if item is None:
                    done = True
                    break
                if isinstance(item, Exception):
                    raise item
                self.wfile.write(item.astype(np.float32).tobytes())
                self.wfile.flush()
                pieces.append(item)
        except (BrokenPipeError, ConnectionResetError):
            return
        finally:
            if done and pieces:
                try:
                    sf.write(str(OUT_DIR / fname), np.concatenate(pieces), SAMPLE_RATE, subtype="PCM_24")
                except Exception:  # noqa: BLE001
                    pass


class ChatServer(ThreadingHTTPServer):
    def __init__(self, addr):
        super().__init__(addr, ChatHandler)
        self.model = ThreadPoolExecutor(max_workers=1)
        self.engine = self.model.submit(CaramelEngine).result()
        self.work = ThreadPoolExecutor(max_workers=2)


def main() -> int:
    ap = argparse.ArgumentParser(description="Caramel-2 实时对话网页（扩展 upstream web.py）")
    ap.add_argument("--port", type=int, default=7860)
    ap.add_argument("--llm-provider", default="", help="覆盖 LLM provider 名（见 local/config/llm.json）")
    ap.add_argument("--llm-model", default="", help="覆盖模型名")
    ap.add_argument("--llm-base-url", default="", help="覆盖 base_url")
    ap.add_argument("--llm-api-mode", default="",
                    choices=["", "anthropic_messages", "chat_completions"], help="协议")
    ap.add_argument("--llm-key-env", default="", help="key 放在哪个环境变量里")
    args = ap.parse_args()
    voice_loop.LLM_OVERRIDE = {"provider": args.llm_provider, "model": args.llm_model,
                               "base_url": args.llm_base_url, "api_mode": args.llm_api_mode,
                               "key_env": args.llm_key_env}
    try:
        server = ChatServer(("127.0.0.1", args.port))
    except OSError as exc:
        print("端口 %d 用不了（%s）。换一个：--port 7870" % (args.port, exc.strerror), flush=True)
        return 1
    print("加载 Caramel-2 …", flush=True)
    print("打开 http://127.0.0.1:%d  （合成台 + 对话台在同一页）" % args.port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
