#!/usr/bin/env python3
"""Caramel-2 实时语音对话循环（英语口语训练用）

链路：麦克风 → whisper 转写 → 应答脑（LLM / 脚本 / 回声）→ Caramel-2 流式合成 → ffplay 边生成边播

用法：
  python local/scripts/voice-loop.py                          # 交互式：回车 → 说话 → 松手/超时 → 听到回答
  python local/scripts/voice-loop.py --file hello.wav         # 处理一个已有音频（调试/验证用）
  python local/scripts/voice-loop.py --brain script:dialog.txt --level intermediate
  python local/scripts/voice-loop.py --mode file              # 不用流式：完整生成再播（音质好、延迟高）
  python local/scripts/voice-loop.py --list-devices           # 列出可用麦克风

说明：
  - 流式模式（默认）用 CaramelEngine.stream()：每 320ms 出一块，首声约 0.2s；
    但 stream() 固定 seed=697 / steps=7 / 语气=normal，且**不做** generate() 的响度母带处理，
    所以声音会比 --mode file 略低（脚本用 --gain auto 做了首次估算补偿）。
  - 录音用 ffmpeg 的 avfoundation，macOS 首次会弹麦克风授权。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

PROJ = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True  # 不在仓库根留 __pycache__（上游目录保持干净）
sys.path.insert(0, str(PROJ))

from caramel import SAMPLE_RATE, VOICES, CaramelEngine  # noqa: E402

WHISPER_IDX = "https://mirrors.aliyun.com/pypi/simple/"
ASR_ENV = dict(os.environ)


# ---------------------------------------------------------------- 工具
def log(msg: str) -> None:
    print(msg, flush=True)


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def audio_devices() -> list:
    """列出 avfoundation 音频输入设备，返回 [(序号, 名称), ...]。"""
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        capture_output=True, text=True,
    ).stderr
    devs, in_audio = [], False
    pat = re.compile(r"\[AVFoundation indev @ [0-9a-fx]+\]\s+\[(\d+)\]\s+(.+)$")
    for line in out.splitlines():
        if "AVFoundation audio devices" in line:
            in_audio = True
            continue
        if not in_audio:
            continue
        if "Error opening input" in line or "AVFoundation outdev" in line:
            break
        m = pat.match(line.strip())
        if m:
            devs.append((int(m.group(1)), m.group(2).strip()))
    return devs


def list_devices() -> int:
    for num, name in audio_devices():
        log("  audio device [%d] %s" % (num, name))
    log("" + chr(10) + "用 --device N 指定；不指定则启动时自动探测最响的一个。")
    return 0


def probe_level(device: int, seconds: float = 1.5) -> float:
    """探测某设备的峰值电平（dBFS），用来挑真正能用的麦克风。"""
    tmp = Path(tempfile.mkdtemp(prefix="caramel_probe_")) / "p.wav"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-f", "avfoundation", "-i", ":%d" % device,
           "-ac", "1", "-ar", "16000", "-t", str(seconds), str(tmp)]
    try:
        subprocess.run(cmd, check=True, timeout=seconds + 12,
                       stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        return -120.0
    try:
        import soundfile as sf
        data, _ = sf.read(str(tmp))
        peak = float(abs(data).max()) if data.size else 0.0
    except Exception:
        peak = 0.0
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)
    return 20 * math.log10(peak) if peak > 1e-6 else -120.0


def pick_device() -> int:
    """自动挑峰值最高的麦克风（macOS 会同时暴露 iPhone Continuity 等常死设备）。"""
    devs = audio_devices()
    if not devs:
        return 0
    best, best_db = devs[0][0], -121.0
    for num, name in devs:
        db = probe_level(num)
        log("  probe device [%d] %s -> %.1f dBFS" % (num, name, db))
        if db > best_db:
            best, best_db = num, db
    log("  using device [%d] (%.1f dBFS)" % (best, best_db))
    return best


# ---------------------------------------------------------------- 录音
def record_mic(device: int, max_sec: float, out_path: Path, rate: int = 16000) -> float:
    """录一段并去掉首尾静音，返回时长（秒）。"""
    cmd = [
        # 注意：-t 必须放在 -i 之前（输入侧）。放在输出侧时，若 silenceremove
        # 把声音全滤掉，输出永远达不到时长上限，ffmpeg 就会一直读实时麦克风 -> 永久挂起。
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "avfoundation", "-t", str(max_sec), "-i", ":%d" % device,
        "-ac", "1", "-ar", str(rate),
        "-af", ("silenceremove=start_periods=1:start_duration=0.3:start_threshold=-40dB"
                ":stop_periods=1:stop_duration=0.6:stop_threshold=-45dB"),
        str(out_path),
    ]
    try:
        # stdin 必须断开：ffmpeg 默认会读 stdin 的键盘命令，会把管道内容吃掉
        subprocess.run(cmd, check=True, timeout=max_sec + 15, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise RuntimeError("麦克风采集超时：设备 %d 可能被占用或没有信号" % device)
    import soundfile as sf
    info = sf.info(str(out_path))
    return info.frames / float(info.samplerate)


def record_auto(device: int, max_sec: float, out_path: Path, rate: int = 16000,
                silence_db: float = -45.0, silence_dur: float = 1.2) -> float:
    """免回车模式：持续监听，靠 silencedetect 判断「你说完了」自动收尾。

    判定：silencedetect 先报 silence_start（初始安静）→ 说话时报 silence_end
    → 说完再报 silence_start，这时才停止录制。
    """
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "info",
        "-f", "avfoundation", "-t", str(max_sec), "-i", ":%d" % device,
        "-ac", "1", "-ar", str(rate),
        "-af", "silencedetect=noise=%ddB:d=%.1f" % (silence_db, silence_dur),
        str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True, bufsize=1)
    t0 = time.time()
    spoke = False
    try:
        for line in proc.stderr:
            if "silence_end" in line:
                spoke = True
            elif "silence_start" in line and spoke:
                time.sleep(0.25)
                proc.terminate()
                break
            if time.time() - t0 > max_sec + 6:
                proc.terminate()
                break
    finally:
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
        try:
            proc.stderr.close()
        except Exception:
            pass
    if not out_path.exists() or out_path.stat().st_size < 200:
        return 0.0
    import soundfile as sf
    try:
        info = sf.info(str(out_path))
        return info.frames / float(info.samplerate)
    except Exception:
        return 0.0


# ---------------------------------------------------------------- ASR
def transcribe(wav_path: Path, model: str = "tiny.en", lang: str = "en") -> str:
    outdir = tempfile.mkdtemp(prefix="caramel_asr_")
    cmd = [
        "uvx", "--index-url", WHISPER_IDX, "--from", "openai-whisper",
        "whisper", str(wav_path),
        "--model", model, "--language", lang,
        "--output_dir", outdir, "--output_format", "txt", "--verbose", "False",
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    txt_file = Path(outdir) / (wav_path.stem + ".txt")
    text = txt_file.read_text(encoding="utf-8").strip() if txt_file.exists() else ""
    shutil.rmtree(outdir, ignore_errors=True)
    return text


# ---------------------------------------------------------------- 应答脑
LEVELS = {
    "beginner": "A1-A2. Use very short sentences and simple words.",
    "intermediate": "B1-B2. Use everyday vocabulary and natural contractions.",
    "advanced": "C1. Speak like a fluent native in a casual conversation.",
}


def _load_env_file() -> None:
    """把 ~/.hermes/.env 里缺失的键补进进程环境（只补没有的，不覆盖已有值）。"""
    env_path = Path(os.path.expanduser("~/.hermes/.env"))
    if not env_path.exists():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and v and not os.environ.get(k):
                os.environ[k] = v
    except Exception:  # noqa: BLE001
        pass


PAUSE_TAG_RE = re.compile(r"<p:\d+>")


def strip_pause_tags(text: str) -> str:
    """把 <p:500> 这类停顿标签从**字幕文本**里去掉（合成时保留，字幕上不显示）。"""
    return re.sub(r"\s{2,}", " ", PAUSE_TAG_RE.sub("", text)).strip()


def llm_reply(text: str, level: str, role: str, history: list) -> str:
    import urllib.request

    _load_env_file()

    cfg_path = Path(os.path.expanduser("~/.hermes/config.yaml"))
    if not cfg_path.exists():
        return "LLM brain needs ~/.hermes/config.yaml (not found)."
    import yaml
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    model_cfg = cfg.get("model", {}) or {}
    provs = cfg.get("providers", {}) or {}
    prov_name = model_cfg.get("provider")

    # 候选 provider：主源优先，其余按配置顺序兜底（限流/故障时自动换源）
    candidates = []

    def add_candidate(pname, pcfg, primary):
        pcfg = pcfg or {}
        base_url = pcfg.get("base_url") or (model_cfg.get("base_url") if primary else None)
        mdl = pcfg.get("model") or (model_cfg.get("default") if primary else None)
        key_env = pcfg.get("key_env") or (pname or "").upper().replace("-", "_") + "_API_KEY"
        key = os.environ.get(key_env)
        if base_url and mdl and key:
            candidates.append({"name": pname or "?", "base_url": base_url,
                               "model": mdl, "key": key, "primary": primary})

    add_candidate(prov_name, provs.get(prov_name), True)
    for pname, pcfg in provs.items():
        if pname != prov_name:
            add_candidate(pname, pcfg, False)

    if not candidates:
        return "LLM brain: provider/base_url/model/key not resolvable from config or env."

    role_prompt = {
        "tutor": ("You are an English speaking coach for a Chinese learner. "
                  "Reply in natural spoken English, 1-3 short sentences. "
                  "If the learner made a mistake, correct it briefly after your reply. "
                  "Always end with a question to keep the conversation going."),
        "partner": ("You are a friendly conversation partner. Reply in natural spoken English, "
                    "1-3 short sentences, and always end with a question."),
        "interviewer": ("You are an English job interviewer. Ask one short question at a time "
                        "and follow up. Reply in natural spoken English."),
    }.get(role, "You are a friendly English conversation partner.")

    # 上游 README 的提示词点明了关键：笑声与换气是模型自己加的，没有标签 ——
    # 触发条件是**文本本身要像人说话**（犹豫、口语、停顿），干净书面句不会带出来。
    style_prompt = (
        " Sound like a person on a phone call, not a textbook: use the occasional "
        "\"um,\" or \"I...\", let a thought trail off, and insert <p:500> where a "
        "person would pause for a beat. Write numbers out as words. Never write "
        "pause tags other than <p:500>."
    )
    role_prompt = role_prompt + style_prompt

    system = "%s Learner level: %s" % (role_prompt, LEVELS.get(level, LEVELS["intermediate"]))
    msgs = []
    for q, a in history[-6:]:
        msgs.append({"role": "user", "content": q})
        msgs.append({"role": "assistant", "content": a})
    msgs.append({"role": "user", "content": text})

    errors = []
    for cand in candidates:
        body = json.dumps({
            "model": cand["model"],
            # 兜底源往往是推理模型，思考会吃掉大部分预算，正文要给够
            "max_tokens": 300 if cand["primary"] else 1500,
            "system": system,
            "messages": msgs,
        }).encode("utf-8")
        req = urllib.request.Request(
            cand["base_url"].rstrip("/") + "/v1/messages",
            data=body,
            headers={"x-api-key": cand["key"], "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s" % (cand["name"], exc))
            continue
        parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        out = " ".join(p for p in parts if p).strip()
        if out:
            return out
        errors.append("%s: empty text" % cand["name"])
    return "LLM brain failed: " + " | ".join(errors)

def script_reply(text: str, lines: list, state: dict) -> str:
    if not lines:
        return "..."
    idx = state.get("i", 0)
    state["i"] = (idx + 1) % len(lines)
    return lines[idx]


# ---------------------------------------------------------------- 说话
def speak_stream(engine: CaramelEngine, text: str, voice: str, gain: str,
                 out_wav: Path | None, play: bool) -> tuple:
    """流式合成 + 边生成边播。返回 (首声延迟秒, 总时长秒)。"""
    import soundfile as sf

    player = None
    if play:
        player = subprocess.Popen(
            ["ffplay", "-hide_banner", "-loglevel", "error",
             "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ch_layout", "mono",
             "-nodisp", "-autoexit", "-"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    wav_file = None
    if out_wav is not None:
        wav_file = sf.SoundFile(str(out_wav), "w", samplerate=SAMPLE_RATE,
                                channels=1, subtype="PCM_24")

    t0 = time.perf_counter()
    first = None
    total = 0
    fixed_gain = 1.0
    chunks = []
    for chunk in engine.stream(text, voice):
        if first is None:
            first = time.perf_counter() - t0
            if gain == "auto":
                peak = float(np.max(np.abs(chunk))) if chunk.size else 0.0
                fixed_gain = float(np.clip(0.6 / peak, 1.0, 6.0)) if peak > 0.01 else 1.0
            else:
                fixed_gain = float(gain)
        data = np.clip(chunk * fixed_gain, -1.0, 1.0)
        chunks.append(data)
        if wav_file is not None:
            wav_file.write(data)
        if player is not None:
            player.stdin.write((data * 32767).astype(np.int16).tobytes())
            player.stdin.flush()
        total += len(data)
    if wav_file is not None:
        wav_file.close()
    if player is not None:
        player.stdin.close()
        player.wait()
    dur = total / float(SAMPLE_RATE)
    return (first if first is not None else dur), dur


def speak_file(engine: CaramelEngine, text: str, voice: str, tone: str,
               best_of: int, out_wav: Path, play: bool) -> tuple:
    """完整生成（带响度母带 + 语气 + 多稿择优）再播。"""
    path, duration, elapsed = engine.generate(text, voice=voice, style=tone,
                                               best_of=best_of, output=out_wav)
    if play and have("afplay"):
        subprocess.run(["afplay", str(path)], check=False)
    return elapsed, duration


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description="Caramel-2 实时语音对话循环")
    ap.add_argument("--file", type=Path, help="处理一个已有音频文件后退出（调试用）")
    ap.add_argument("--brain", default="llm",
                    help="llm | echo | script:FILE （默认 llm）")
    ap.add_argument("--level", default="intermediate",
                    choices=list(LEVELS.keys()))
    ap.add_argument("--role", default="tutor", choices=["tutor", "partner", "interviewer"])
    ap.add_argument("--voice", default=VOICES[0], choices=list(VOICES))
    ap.add_argument("--mode", default="stream", choices=["stream", "file"])
    ap.add_argument("--tone", default="normal",
                    choices=["normal", "thinking", "happy", "excited", "serious", "shout"])
    ap.add_argument("--asr-model", default="tiny.en", help="whisper 模型（tiny.en / base.en / small.en）")
    ap.add_argument("--device", type=int, default=None,
                    help="麦克风设备序号（默认自动探测最响的一个）")
    ap.add_argument("--max-sec", type=float, default=10.0, help="单次最长录音秒数")
    ap.add_argument("--best-of", type=int, default=1, choices=[1, 2, 3, 4], help="file 模式的择优稿数")
    ap.add_argument("--gain", default="auto", help="流式音量补偿：auto | 数值")
    ap.add_argument("--no-play", action="store_true", help="不播声音，只落盘")
    ap.add_argument("--auto", action="store_true",
                    help="免回车：持续监听，说完自动收尾（Ctrl-C 结束）")
    ap.add_argument("--silence", type=float, default=1.2,
                    help="auto 模式下静音多久算说完（秒）")
    ap.add_argument("--list-devices", action="store_true", help="列出麦克风后退出")
    args = ap.parse_args()

    if args.list_devices:
        return list_devices()

    for cmd in ("ffmpeg", "ffplay"):
        if not have(cmd):
            log("missing required tool: %s (brew install ffmpeg)" % cmd)
            return 2

    outdir = PROJ / "generations" / "voice_loop"
    outdir.mkdir(parents=True, exist_ok=True)

    brain_kind, brain_arg = ("script", args.brain.split(":", 1)[1]) if args.brain.startswith("script:") else (args.brain, None)
    script_lines = []
    if brain_kind == "script":
        p = Path(brain_arg).expanduser()
        if not p.exists():
            log("script file not found: %s" % p)
            return 2
        script_lines = [l.strip() for l in p.read_text(encoding="utf-8").splitlines()
                        if l.strip() and not l.strip().startswith("#")]

    device = args.device
    if device is None:
        log("probing microphones...")
        device = pick_device()

    log("loading Caramel-2 model (a few seconds)...")
    t_load = time.perf_counter()
    engine = CaramelEngine()
    log("model ready in %.1fs" % (time.perf_counter() - t_load))

    history = []
    state = {"i": 0}
    turn = 0
    tmpdir = Path(tempfile.mkdtemp(prefix="caramel_voice_"))

    while True:
        turn += 1
        wav_in = tmpdir / ("turn_%03d.wav" % turn)
        if args.file:
            wav_in = args.file
            log("[%d] using file %s" % (turn, wav_in))
        elif args.auto:
            log("[%d] listening... speak now (max %.0fs, silence %.1fs ends the turn)"
                % (turn, args.max_sec, args.silence))
            dur = record_auto(device, args.max_sec, wav_in, silence_dur=args.silence)
            log("    recorded %.2fs" % dur)
            if dur < 0.3:
                log("    (no speech detected, skipped)")
                continue
        else:
            log("[%d] press Enter, then speak (max %.0fs)..." % (turn, args.max_sec))
            try:
                input()
            except (EOFError, KeyboardInterrupt):
                log("\nbye")
                return 0
            dur = record_mic(device, args.max_sec, wav_in)
            log("    recorded %.2fs" % dur)
            if dur < 0.3:
                log("    (no speech detected, skipped)")
                continue

        t0 = time.perf_counter()
        text = transcribe(wav_in, model=args.asr_model)
        t_asr = time.perf_counter() - t0
        log("    you: %s   (ASR %.1fs)" % (text, t_asr))
        if not text:
            log("    (transcript empty, skipped)")
            if args.file:
                return 0
            continue

        t0 = time.perf_counter()
        if brain_kind == "llm":
            reply = llm_reply(text, args.level, args.role, history)
        elif brain_kind == "script":
            reply = script_reply(text, script_lines, state)
        else:
            reply = "You said: %s" % text
        t_brain = time.perf_counter() - t0
        log("    bot: %s   (brain %.1fs)" % (reply, t_brain))

        out_wav = outdir / ("turn_%03d_reply.wav" % turn)
        if args.mode == "stream":
            first, dur = speak_stream(engine, reply, args.voice, args.gain, out_wav, not args.no_play)
            log("    ▶ replied: first sound %.2fs, audio %.2fs, file %s" % (first, dur, out_wav.name))
        else:
            elapsed, dur = speak_file(engine, reply, args.voice, args.tone,
                                      args.best_of, out_wav, not args.no_play)
            log("    ▶ replied: generated in %.2fs, audio %.2fs, file %s" % (elapsed, dur, out_wav.name))

        history.append((text, reply))
        if args.file:
            return 0
        if len(history) > 20:
            history = history[-10:]

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ninterrupted")
        sys.exit(130)
