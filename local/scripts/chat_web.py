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

import web as upstream_web  # noqa: E402  upstream 自己的网页实现
from caramel import OUT_DIR, SAMPLE_RATE, STYLES, VOICES, CaramelEngine  # noqa: E402

# voice-loop.py 文件名带连字符，不能直接 import，按路径加载（不改动该文件名与既有文档）
import importlib.util as _ilu  # noqa: E402

_spec = _ilu.spec_from_file_location("voice_loop", SCRIPTS / "voice-loop.py")
voice_loop = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(voice_loop)

MAX_CHAT_BYTES = 16 * 1024 * 1024
MAX_AUDIO_SEC = 60


# ---------------------------------------------------------------- 浏览器面板
CHAT_PANEL = """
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
    <label>语速 <input type="range" id="cRate" min="0.7" max="1.4" step="0.05" value="1" style="width:96px">
      <span id="cRateVal">1.00×</span></label>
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
  var hist = [];
  var mr = null, chunks = [], stream = null;
  var actx = null;
  var nextAt = 0;
  var rate = 1.0;
  var rateEl = document.getElementById("cRate");
  var rateVal = document.getElementById("cRateVal");
  var activeSources = [];
  var activeAudios = [];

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
    return { root: d, btn: b, rbtn: rb };
  }
  function setPlay(turn, url) {
    turn.btn.disabled = false;
    turn.btn.onclick = function () {
      var a = new Audio(url);
      a.playbackRate = rate;
      activeAudios.push(a);
      a.play().catch(function () {});
    };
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
    var streaming = modeSel.value === "stream";
    styleSel.disabled = streaming;
    styleSel.title = streaming ? "上游 stream() 的语气固定为 normal（整段模式可选语气）" : "";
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
      var rp = unb64(res.headers.get("X-Reply") || "");
      var sr = parseInt(res.headers.get("X-Sample-Rate") || "48000", 10);
      var pf = res.headers.get("X-Partner-File") || "";
      var tMine = addTurn("我", mine, tr || "…", "me");
      var tAi = addTurn("对方", partner, rp, "ai");
      pushHist(tr, rp);
      tAi.rbtn.disabled = false;
      tMine.rbtn.disabled = false;
      tAi.rbtn.onclick = function () { reseed(tAi, rp, partner, payload.style); };
      tMine.rbtn.onclick = function () { reseed(tMine, tr, mine, payload.style); };
      nextAt = 0;
      var state = { rest: new Uint8Array(0) };
      var first = 0;
      var reader = res.body.getReader();
      function pump() {
        return reader.read().then(function (r) {
          if (r.done) { return null; }
          if (!first) { first = Date.now(); status("首声 " + (first - t0) + " ms"); }
          pushPcm(new Uint8Array(r.value), sr, state);
          return pump();
        });
      }
      return pump().then(function () {
        var total = Date.now() - t0;
        if (pf) { setPlay(tAi, "/generations/" + pf); }
        speakMine(tr, mine, payload.style, tMine);
        status("首声 " + (first - t0) + " ms · 全程 " + total + " ms · 每句都可点「回放」");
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
      status("全程 " + j.total + " s · 合成 " + j.tts_elapsed.toFixed(2) + " s");
    }).catch(function (e) { status("失败：" + e.message); });
  }

  function sendTurn(base) {
    var c = cfg();
    for (var k in c) { base[k] = c[k]; }
    if (modeSel.value === "stream") { runStream(base); } else { runWhole(base); }
  }

  fetch("/api/config").then(function (r) { return r.json(); }).then(function (cfgd) {
    cfgd.voices.forEach(function (v) {
      var o1 = document.createElement("option"); o1.value = v; o1.textContent = v; voiceSel.appendChild(o1);
      var o2 = document.createElement("option"); o2.value = v; o2.textContent = v; mineSel.appendChild(o2);
    });
    cfgd.styles.forEach(function (s) {
      var o = document.createElement("option"); o.value = s; o.textContent = s; styleSel.appendChild(o);
    });
    if (cfgd.voices.indexOf("caramel-2-female") >= 0) { voiceSel.value = "caramel-2-female"; }
    if (cfgd.voices.indexOf("caramel-2-male") >= 0) { mineSel.value = "caramel-2-male"; }
    if (cfgd.styles.indexOf("normal") >= 0) { styleSel.value = "normal"; }
  }).catch(function () {});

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


# ---------------------------------------------------------------- 音频与应答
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


def analyze_turn(req: dict) -> tuple:
    """一轮对话的前半段：识别 + 应答（不含合成）。返回 (transcript, reply)。"""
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
    reply = voice_loop.llm_reply(transcript, level, role, hist)
    if reply.startswith("LLM brain"):
        # 大脑不可用（如限流 429）时不要把错误串当台词合成出来
        raise ValueError("应答大脑暂时不可用：" + reply.replace("LLM brain", "").strip(" :"))
    return transcript, reply


def chat_pipeline(server, req: dict) -> dict:
    """整段模式：识别 → 应答 → 一次性合成（语气可选）。"""
    t0 = time.perf_counter()
    transcript, reply = analyze_turn(req)
    voice = req.get("partner_voice") or req.get("voice") or VOICES[0]
    style = req.get("style") or "normal"
    try:
        best_of = max(1, min(4, int(req.get("best_of") or 1)))
    except (TypeError, ValueError):
        best_of = 1
    path, duration, elapsed = synthesize(server, reply, voice, style, best_of=best_of,
                                          out_name="chat_%s" % hashlib.sha1(
                                              ("%s|%s|%s" % (reply, voice, style)).encode("utf-8")).hexdigest()[:16])
    return {
        "transcript": transcript,
        "reply": reply,
        "display": voice_loop.strip_pause_tags(reply),
        "url": "/generations/" + path.name,
        "duration": duration,
        "tts_elapsed": elapsed,
        "total": round(time.perf_counter() - t0, 2),
        "partner_voice": voice,
    }


def split_sentences(text: str, max_chars: int = 220) -> list:
    """upstream 明确：长文本错词率显著上升（长回复占全部错误 59%）⇒ 按句切开再逐段合成。"""
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    chunks, cur = [], ""
    for p in parts:
        if not p:
            continue
        if cur and len(cur) + len(p) + 1 > max_chars:
            chunks.append(cur)
            cur = p
        else:
            cur = (cur + " " + p).strip()
    if cur:
        chunks.append(cur)
    return chunks or [(text or "").strip()]


def synthesize(server, text: str, voice: str, style: str, best_of: int = 1,
               seed=None, out_name: str = None):
    """按句切分 → 逐段合成 → 拼成一个 wav。返回 (path, duration, elapsed)。"""
    chunks = split_sentences(text)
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


def _stream_producer(engine, text: str, voice: str, q) -> None:
    """在 MLX 线程里跑 engine.stream，把音频块塞进队列（HTTP 线程只负责写 socket）。"""
    try:
        for chunk in engine.stream(text, voice):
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

    def _handle_stream(self):
        """流式模式：识别 + 应答后，把对方的 PCM 音频一块块吐给浏览器，边生成边播。"""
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
        try:
            transcript, reply = self.server.work.submit(analyze_turn, req).result()
        except Exception as exc:  # noqa: BLE001
            err = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
            self._send(400, "application/json", err)
            return
        voice = req.get("partner_voice") or req.get("voice") or VOICES[0]
        key = hashlib.sha1(("%s|%s" % (reply, voice)).encode("utf-8")).hexdigest()[:16]
        fname = "chat_%s.wav" % key
        q = queue.Queue()
        self.server.model.submit(_stream_producer, self.server.engine, reply, voice, q)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("X-Transcript", base64.b64encode(transcript.encode("utf-8")).decode("ascii"))
        self.send_header("X-Reply", base64.b64encode(voice_loop.strip_pause_tags(reply).encode("utf-8")).decode("ascii"))
        self.send_header("X-Sample-Rate", str(SAMPLE_RATE))
        self.send_header("X-Partner-File", fname)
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
    args = ap.parse_args()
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
