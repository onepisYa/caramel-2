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
import json
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # 不在仓库根留 __pycache__（上游目录保持干净）
sys.path.insert(0, str(PROJ))
sys.path.insert(0, str(SCRIPTS))

import web as upstream_web  # noqa: E402  upstream 自己的网页实现
from caramel import STYLES, VOICES, CaramelEngine  # noqa: E402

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
#chat .log{max-height:260px;overflow:auto;border:1px solid var(--fg,#888);border-radius:8px;padding:8px;
  margin:8px 0;font-size:.92em;line-height:1.5;}
#chat .bubble{padding:3px 2px;white-space:pre-wrap;}
#chat .bubble.me{color:var(--fg,#222);font-weight:600;}
#chat .bubble.ai{color:#2a7;}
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
    <label>音色 <select id="cVoice"></select></label>
    <label>语气 <select id="cStyle"></select></label>
    <label>取样 <select id="cBest">
      <option value="1" selected>快 1 take</option>
      <option value="4">干净 4 takes</option>
    </select></label>
    <label>麦克风 <select id="cDev"><option value="">浏览器默认</option></select></label>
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
  var voiceSel = document.getElementById("cVoice");
  var styleSel = document.getElementById("cStyle");
  var hist = [];
  var mr = null, chunks = [], stream = null;

  function say(cls, who, text) {
    var d = document.createElement("div");
    d.className = "bubble " + cls;
    d.textContent = who + "：" + text;
    logEl.appendChild(d);
    logEl.scrollTop = logEl.scrollHeight;
  }
  function status(t) { st.textContent = t; }

  fetch("/api/config").then(function (r) { return r.json(); }).then(function (cfg) {
    cfg.voices.forEach(function (v) { var o = document.createElement("option"); o.value = v; o.textContent = v; voiceSel.appendChild(o); });
    cfg.styles.forEach(function (s) { var o = document.createElement("option"); o.value = s; o.textContent = s; styleSel.appendChild(o); });
    if (cfg.voices.indexOf("caramel-2-female") >= 0) { voiceSel.value = "caramel-2-female"; }
    if (cfg.styles.indexOf("normal") >= 0) { styleSel.value = "normal"; }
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

  function chat(payload) {
    payload.voice = voiceSel.value;
    payload.style = styleSel.value;
    payload.level = document.getElementById("cLevel").value;
    payload.role = document.getElementById("cRole").value;
    payload.best_of = parseInt(document.getElementById("cBest").value, 10);
    payload.history = hist;
    status("思考中…");
    fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) { throw new Error(j.error || ("HTTP " + r.status)); } return j; });
    }).then(function (j) {
      say("me", "我", j.transcript);
      say("ai", "Caramel", j.reply);
      hist.push([j.transcript, j.reply]);
      if (hist.length > 6) { hist = hist.slice(-6); }
      var a = new Audio(j.url);
      a.play().catch(function () {});
      status("应答 " + j.duration.toFixed(2) + "s · 合成 " + j.tts_elapsed.toFixed(2) + "s · 全程 " + j.total + "s");
    }).catch(function (e) {
      status("失败：" + e.message);
    });
  }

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
        status("识别中…");
        var blob = new Blob(chunks, { type: chunks[0] ? chunks[0].type : "audio/webm" });
        blob.arrayBuffer().then(function (buf) {
          var bytes = new Uint8Array(buf);
          var bin = "", CH = 0x8000;
          for (var i = 0; i < bytes.length; i += CH) {
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
          }
          chat({ audio_b64: btoa(bin) });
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
    chat({ text: t });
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


def chat_pipeline(server, req: dict) -> dict:
    """一次对话往返：识别 → 应答 → 合成。TTS 走 upstream 的 MLX 单线程池（线程亲和性要求）。"""
    voice = req.get("voice") or VOICES[0]
    style = req.get("style") or "normal"
    level = req.get("level") or "intermediate"
    role = req.get("role") or "tutor"
    try:
        best_of = max(1, min(4, int(req.get("best_of") or 1)))
    except (TypeError, ValueError):
        best_of = 1
    hist = []
    for item in (req.get("history") or [])[-6:]:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            hist.append((str(item[0]), str(item[1])))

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
        raise ValueError("既没听到内容，也没有文字输入。")

    reply = voice_loop.llm_reply(transcript, level, role, hist)
    path, duration, elapsed = server.model.submit(
        server.engine.generate, reply, voice=voice, style=style, best_of=best_of
    ).result()
    return {
        "transcript": transcript,
        "reply": reply,
        "url": "/generations/" + path.name,
        "duration": duration,
        "tts_elapsed": elapsed,
        "total": round(time.perf_counter() - t0, 2),
    }


# ---------------------------------------------------------------- HTTP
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
