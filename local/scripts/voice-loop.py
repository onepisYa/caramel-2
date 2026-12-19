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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm_client  # noqa: E402  多 provider × 多协议客户端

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

# ---------------------------------------------------------------- 长度闸门
#
# 上游 README 的实测口径（作者原话 + 数据，本项目引用不改上游文件）：
#   · "Make each line its own file, one to three sentences long, since long text causes more mistakes."
#   · 错词率 / 自然度：long replies 8.5% / 3.33，short exchanges 2.1% / 3.81，scripted calls 1.5% / 4.08
#   · "Long replies. They cause 59% of all the mistakes ... split long text into shorter pieces."
#   · 长度 → 音频时长：5 词≈2 s，14 词≈3.5 s，32 词≈9 s
# ⇒ 两条处方：**回复要短**（提示词写死上限 + 回复后校验）+ **合成按 1–3 句切块**。
# 数字都能用环境变量调（CARAMEL_MAX_REPLY_WORDS / CARAMEL_MAX_TTS_WORDS）。

def _int_env(name: str, default: int) -> int:
    try:
        v = int((os.environ.get(name) or "").strip())
        return v if v > 0 else default
    except Exception:  # noqa: BLE001
        return default


# 三个数字各管一件事：
#   MAX_REPLY_WORDS  = **提示词里的目标**（让模型自己写短、写简单；不是事后砍）
#   MAX_TTS_WORDS    = 每段合成上限（上游口径：1–3 句、越短越准）
#   MAX_TTS_BATCHES  = 一轮最多合成几段（防跑飞的保险丝，正常回复用不到）
MAX_REPLY_WORDS = _int_env("CARAMEL_MAX_REPLY_WORDS", 20)
MAX_TTS_WORDS = _int_env("CARAMEL_MAX_TTS_WORDS", 28)
MAX_TTS_BATCHES = _int_env("CARAMEL_MAX_TTS_BATCHES", 8)

_MD_FENCE = re.compile(r"```.*?```", re.S)
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_CODE = re.compile(r"`([^`]*)`")
_MD_BOLD = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__")
_MD_ITAL = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?!\*)|(?<!\w)_([^_\n]+)_(?!\w)")
_MD_HEAD = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_MD_BULLET = re.compile(r"^\s{0,3}(?:[-*+]\s+|\d+[.)]\s+)", re.M)
_MD_QUOTE = re.compile(r"^\s{0,3}>\s?", re.M)
_MD_RULE = re.compile(r"^\s{0,3}(?:[-*_]\s*){3,}$", re.M)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF←-⇿⌀-⏿]+")


def strip_markup(text: str) -> str:
    """把 markdown / emoji 洗成「能念出来」的纯文本。

    大模型爱回粗体、列表、代码块、emoji —— 直接念出来会听到 "asterisk" 或者一串乱码，
    听感立刻变差（上游目标：清晰、自然）。只影响**要念的文本**，字幕另存一份。
    """
    t = _MD_FENCE.sub(" ", text or "")
    t = _MD_LINK.sub(r"\1", t)
    t = _MD_CODE.sub(r"\1", t)
    t = _MD_BOLD.sub(lambda m: m.group(1) or m.group(2), t)
    t = _MD_ITAL.sub(lambda m: m.group(1) or m.group(2), t)
    t = _MD_RULE.sub(" ", t)
    t = _MD_HEAD.sub("", t)
    t = _MD_BULLET.sub("", t)
    t = _MD_QUOTE.sub("", t)
    t = _EMOJI.sub(" ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()


def word_count(text: str) -> int:
    """要念出来的词数（不算停顿标签、不算标点）。"""
    t = PAUSE_TAG_RE.sub(" ", text or "")
    t = re.sub(r"[^\w'’-]+", " ", t, flags=re.U)
    return len([w for w in t.split() if w])


def split_sentences(text: str) -> list:
    """按句切（句末标点；数字里的点不算句号，3.5 不会被切开）。"""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return []
    parts = re.split(r"(?<![0-9])(?<=[.!?…])\s+", t)
    return [p.strip() for p in parts if p.strip()]


def _split_long_sentence(sent: str, max_words: int) -> list:
    """一句太长 → 先按逗号/分号/冒号/破折号切；还长就按词边界切（绝不切半词）。"""
    words = sent.split()
    if len(words) <= max_words:
        return [sent]
    clauses = re.split(r"(?<=[,;:—–])\s+", sent)
    out, cur, cur_w = [], [], 0
    for cl in clauses:
        w = word_count(cl)
        if cur and cur_w + w > max_words:
            out.append(" ".join(cur))
            cur, cur_w = [], 0
        if w > max_words:
            cl_words = cl.split()
            for i in range(0, len(cl_words), max_words):
                out.append(" ".join(cl_words[i:i + max_words]))
            continue
        cur.append(cl)
        cur_w += w
    if cur:
        out.append(" ".join(cur))
    return [c for c in out if c.strip()]


def split_for_tts(text: str, max_words: int = MAX_TTS_WORDS, max_sentences: int = 3) -> list:
    """按上游最佳实践切块：**1–3 句、每块 ≤ max_words 词**。

    upstream README：long replies 错词率 8.5%（naturalness 3.33），short exchanges 2.1%（3.81）；
    "Long replies cause 59% of all the mistakes ... split long text into shorter pieces."
    """
    clean = strip_markup(text)
    if not clean:
        return []
    pieces = []
    for s in split_sentences(clean):
        pieces.extend(_split_long_sentence(s, max_words))
    chunks, cur, cur_w, cur_n = [], [], 0, 0
    for p in pieces:
        w = word_count(p)
        if cur and (cur_w + w > max_words or cur_n >= max_sentences):
            chunks.append(" ".join(cur))
            cur, cur_w, cur_n = [], 0, 0
        cur.append(p)
        cur_w += w
        cur_n += 1
    if cur:
        chunks.append(" ".join(cur))
    return chunks


def plan_batches(text: str, max_words: int = MAX_TTS_WORDS,
                  max_batches: int = MAX_TTS_BATCHES) -> tuple:
    """把回复**分批**送去合成。返回 (批次列表, 是否撞到批数上限)。

    关键：**不丢内容**。回复超长不是「砍掉」，而是**切成几段、每段都是短句**，
    分别合成 —— 这才是上游说的 "split long text into shorter pieces"。
    只有批数多到不像「一轮对话」了（默认 8 段 ≈ 200 词）才停，且会明确报出来。
    """
    chunks = split_for_tts(text, max_words=max_words)
    if len(chunks) <= max_batches:
        return chunks, False
    return chunks[:max_batches], True


# ---------------------------------------------------------------- 应答脑（LLM）
#
# 大模型源从哪来（优先级从高到低）：
#   1) local/config/llm.json          ← 项目内可编辑；别人 clone 下来改这个文件就能用自己的 key
#   2) ~/.hermes/config.yaml          ← 复用主公既有的 providers.* / model.* / fallback_providers
#   3) 惯用环境变量（ANTHROPIC_API_KEY / OPENAI_API_KEY / …）
#   4) 内置预设（minimax-cn）
#
# 协议由 api_mode 决定：
#   anthropic_messages  Anthropic 风格（x-api-key + /v1/messages）
#   chat_completions    OpenAI 风格（Bearer + /chat/completions）—— 兼容 OpenAI / DeepSeek /
#                       通义 / Kimi / SiliconFlow / OpenRouter / Ollama / LM Studio / vLLM /
#                       OneAPI / LiteLLM 代理等一大票服务
#   可选：export CARAMEL_LLM_THINKING=off  （关掉思考；不认这个参数的模型会 400 并自动去掉重试）
#
# 密钥**永远只从环境变量取**：代码与 git 里没有任何密钥字面量。
# 实现见 local/scripts/llm_client.py。
ENV_THINKING = "CARAMEL_LLM_THINKING"
LLM_TIMEOUT = 90
LLM_OVERRIDE: dict = {}     # 命令行覆盖（--llm-provider / --llm-model / …）
_SENT_BOUNDARY = re.compile(r'(?<=[.!?">])\s+')


def _flag_off(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("0", "off", "false", "no")


def split_incremental(buf: str, max_chars: int = 220) -> tuple:
    """从缓冲区里切出**已经说完整**的句子，返回 (句子列表, 剩余缓冲)。

    流式专用：LLM 的文字是一块块来的，切出完整句就立刻送去合成，
    不用等整段回复结束 —— 这是「点一下就出声」的关键。
    """
    out = []
    while buf:
        m = _SENT_BOUNDARY.search(buf)
        if m:
            s = buf[:m.start()].strip()
            buf = buf[m.end():]
            if s:
                out.append(s)
            continue
        if len(buf) >= max_chars:
            cut = buf.rfind(" ", 0, max_chars)
            if cut <= 0:
                cut = max_chars
            s = buf[:cut].strip()
            buf = buf[cut:].strip()
            if s:
                out.append(s)
            continue
        break
    return out, buf


def _llm_candidates(override: dict | None = None) -> list:
    """列出可用的 LLM 源（主源优先，其余按配置顺序兜底）。

    解析规则见 local/scripts/llm_client.py 的 resolve()：
    项目内 local/config/llm.json → ~/.hermes/config.yaml → 惯用环境变量 → 内置预设。
    """
    _load_env_file()
    provs = llm_client.resolve({**LLM_OVERRIDE, **(override or {})})
    if _flag_off(ENV_THINKING):
        for p in provs:
            p.setdefault("extra_body", {}).setdefault("thinking", {"type": "disabled"})
    return provs


def _llm_prompt(text: str, level: str, role: str, history: list) -> tuple:
    """构造 (system, messages)。"""
    role_prompt = {
        "tutor": ("You are an English speaking coach for a Chinese learner. "
                  "Reply in natural spoken English, in ONE short sentence. "
                  "If the learner made a mistake, correct it briefly inside that same sentence. "
                  "End with a question to keep the conversation going."),
        "partner": ("You are a friendly conversation partner. Reply in natural spoken English, "
                    "in ONE short sentence, and always end with a question."),
        "interviewer": ("You are an English job interviewer. Ask one short question at a time "
                        "and follow up, in ONE short sentence. Reply in natural spoken English."),
    }.get(role, "You are a friendly English conversation partner.")

    # 上游 README 的实测口径：长回复错词率 8.5%、naturalness 3.33；短回复 2.1% / 3.81，
    # 且「Long replies cause 59% of all the mistakes」⇒ 治本办法是**在提示词里就要求写短**，
    # 而且要**用简单词**（越用大词越容易念错、越拖沓）。事后截断反而会丢掉半句话。
    role_prompt = (
        "%s ANSWER BRIEFLY: at most %d words in ONE short sentence, using plain everyday words "
        "(no fancy or literary vocabulary, no long words when a short one works). "
        "Say only the most important thing, then stop - no lists, no examples, no explanations, "
        "no repetition, no markdown, no bullet points, no code, no emoji, no links, no headings."
        % (role_prompt, MAX_REPLY_WORDS)
    )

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
    return system, msgs


def llm_reply_stream(text: str, level: str, role: str, history: list, override: dict | None = None):
    """流式应答脑。产出：
         ('meta', {provider, model, engine})  谁在答（第一个字出来时发一次）
         ('delta', 片段)  正文增量（思考块已剔除，只留要说出口的部分）
         ('final', 全文)  结束（== 所有 delta 拼起来）
         ('error', 说明)  所有源都失败
    主源 429 / 超时 / 空文本 → 自动切备用源。"""
    import http.client
    import urllib.error

    cands = _llm_candidates(override)
    if not cands:
        yield ("error", "LLM brain: 没有可用的大模型源"
                        "（检查 local/config/llm.json，或设好 key 的环境变量）。")
        return
    system, msgs = _llm_prompt(text, level, role, history)
    errors = []
    for cand in cands:
        acc = []
        stop = None
        told = False
        try:
            for kind, val in llm_client.stream(cand, system, msgs,
                                               cand.get("max_tokens") or 800, LLM_TIMEOUT):
                if kind == "text":
                    if val:
                        if not told:
                            # 第一个字出来 = 这个源真的在答 ⇒ 告诉前端「是谁在答」
                            told = True
                            yield ("meta", {"provider": cand["name"], "model": cand["model"],
                                            "engine": cand.get("backend") or "native"})
                        acc.append(val)
                        yield ("delta", val)
                elif kind == "done":
                    stop = (val or {}).get("stop_reason")
                    break
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
            errors.append("%s: %s" % (cand["name"], exc))
            partial = "".join(acc)
            if len(partial.strip()) >= 8:   # 已经说了一半 → 就用这半句，不再切源重复
                yield ("final", partial)
                return
            continue
        full = "".join(acc)          # 不 strip：必须和 delta 逐字一致，
        if full.strip():            # 否则调用方对不上会把整段当增量重发一遍
            if stop == "max_tokens":
                errors.append("%s: 输出被 max_tokens 截断" % cand["name"])
            yield ("final", full)
            return
        errors.append("%s: empty text" % cand["name"])
    yield ("error", "LLM brain failed: " + " | ".join(errors))


def llm_reply(text: str, level: str, role: str, history: list, override: dict | None = None) -> str:
    """阻塞式应答（保留旧的调用方式），内部走同一条 SSE 链路。"""
    parts, err = [], ""
    for kind, val in llm_reply_stream(text, level, role, history, override):
        if kind == "delta":
            parts.append(val)
        elif kind == "final":
            return val.strip()
        elif kind == "error":
            err = val
    return "".join(parts).strip() or err

def stream_with_style(engine, text: str, voice: str, style: str = "normal"):
    """按指定语气流式合成。

    upstream 的 engine.stream() 把语气**硬编码成 normal**（caramel.py:790），所以网页上的
    语气选择器以前是灰的。这里照抄 upstream stream() 的分块逻辑，但改调它的
    _patches(text, voice, seed, steps, style, schedule) 把语气接进去 —— 上游文件零改动。
    upstream 哪天换了私有 API，这里自动退回 engine.stream()（语气退回 normal）。
    """
    import mlx.core as mx
    from caramel import STYLES
    if style not in STYLES:
        style = "normal"
    patches = getattr(engine, "_patches", None)
    if patches is None:
        yield from engine.stream(text, voice)
        return
    state, pending = {}, []
    for patch in patches(text, voice, 697, 7, style, "cosine125_180"):
        pending.append(patch)
        if len(pending) == 2:          # 320 ms 一块，和 upstream stream() 一致
            yield engine.vocoder.decode(mx.concatenate(pending, axis=1), state)
            pending.clear()
    if pending:
        yield engine.vocoder.decode(pending[0], state)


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


def speak_batches(engine, batches: list, voice: str, gain, outdir, turn: int, play: bool,
                   tone: str = "normal", best_of: int = 1, mode: str = "stream") -> tuple:
    """分批合成 → **合并成一个连续音轨**再播。

    为什么要合并：每批是模型**独立**的一次生成（上游口径：split long text into shorter pieces），
    分开播就是「一段段放」，听起来是断的；合并成一个文件后才是**一整句话**。
    合并时响度也统一算（流式模式：先按原始增益合成，全合并后按整体峰值算一次增益）
    ⇒ 段与段之间不会有音量跳变。

    返回 (首声延迟, 音频总时长, 合并文件, 各批文件)。
    """
    import soundfile as sf

    files, first, dur_total, pieces = [], None, 0.0, []
    for i, b in enumerate(batches):
        out = outdir / ("turn_%03d_reply_p%d.wav" % (turn, i))
        if mode == "stream":
            # 先按原始增益生成（不播）：增益留到合并后统一算
            f, d = speak_stream(engine, b, voice, "1", out, False)
        else:
            el, d = speak_file(engine, b, voice, tone, best_of, out, False)
            f = el
        if first is None:
            first = f
        dur_total += d
        files.append(out)
        data, _sr = sf.read(str(out))
        pieces.append(data)
    if not pieces:
        return first or 0.0, 0.0, None, files
    merged = np.concatenate(pieces)
    if mode == "stream":
        if gain == "auto":
            peak = float(np.max(np.abs(merged))) if merged.size else 0.0
            g = float(np.clip(0.6 / peak, 1.0, 6.0)) if peak > 0.01 else 1.0
        else:
            g = float(gain)
        merged = np.clip(merged * g, -1.0, 1.0)
        off = 0
        for p, out in zip(pieces, files):     # 各批文件也按同一个增益重写（保持一致）
            n = len(p)
            sf.write(str(out), merged[off:off + n], SAMPLE_RATE, subtype="PCM_24")
            off += n
    merged_file = outdir / ("turn_%03d_reply.wav" % turn)
    sf.write(str(merged_file), merged, SAMPLE_RATE, subtype="PCM_24")
    if play and have("afplay"):
        subprocess.run(["afplay", str(merged_file)], check=False)
    return first, dur_total, merged_file, files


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
    ap.add_argument("--llm-provider", default="", help="覆盖 LLM provider 名（见 local/config/llm.json）")
    ap.add_argument("--llm-model", default="", help="覆盖模型名")
    ap.add_argument("--llm-base-url", default="", help="覆盖 base_url")
    ap.add_argument("--llm-api-mode", default="",
                    choices=["", "anthropic_messages", "chat_completions"], help="协议")
    ap.add_argument("--llm-key-env", default="", help="key 放在哪个环境变量里")
    args = ap.parse_args()

    global LLM_OVERRIDE
    LLM_OVERRIDE = {"provider": args.llm_provider, "model": args.llm_model,
                    "base_url": args.llm_base_url, "api_mode": args.llm_api_mode,
                    "key_env": args.llm_key_env}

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

        # 分批合成：回复超长不砍，**切成几段短句**分别合成（上游：split long text into shorter pieces）
        batches, cut_batch = plan_batches(reply)
        if cut_batch:
            log("    (reply very long: only the first %d batches are spoken)" % len(batches))
        first, dur, merged_file, files = speak_batches(engine, batches, args.voice, args.gain,
                                                        outdir, turn, not args.no_play, tone=args.tone,
                                                        best_of=args.best_of, mode=args.mode)
        log("    ▶ replied: first sound %.2fs, audio %.2fs, %d batch(s) → merged %s"
            % (first, dur, len(files), merged_file.name if merged_file else "-"))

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
