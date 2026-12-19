#!/usr/bin/env python3
"""Caramel-2 的 LLM 应答脑客户端：**多 provider × 多协议 × 多配置源**。

为什么这么设计（逆向质疑后的结论）：
  · **协议适配层必须覆盖两种以上线**。只支持 Anthropic 风格 = 假可配置：
    OpenAI / DeepSeek / 通义 / Kimi / SiliconFlow / OpenRouter / Ollama /
    LM Studio / vLLM / OneAPI / LiteLLM 代理全都接不上。本模块认三种：
      anthropic_messages   POST {base}/v1/messages      （MiniMax / Anthropic / TeleAI）
      chat_completions     POST {base}/chat/completions （OpenAI 系 / Ollama / LiteLLM 代理）
      openai_responses     POST {base}/responses        （OpenAI Responses 协议）
  · **配置源要能复用现成的**。本机已经有三份现成注册表，全部直接读、零依赖、零迁移：
      1. local/config/llm.json   —— 项目内可编辑（别人 clone 下来改这个）
      2. ~/.pi/agent/models.json  —— **Pi Coding Agent 的 provider 注册表**
         （Pi 的 LLM 层是 npm 包 @earendil-works/pi-ai；schema 见 Pi 文档）
      3. ~/.hermes/config.yaml    —— Hermes 的 model.* / providers.* / fallback_providers
    优先级：命令行覆盖 > 项目配置 > Pi > Hermes > 惯用环境变量 > 内置预设。
  · **key 永远不落进我们的仓库**。项目配置里只写变量名（key_env）；
    Pi 的注册表允许字面量或 "!命令"（取 key 时执行命令），我们照单全收但只读不写。
  · **LiteLLM 作为可选后端**：装了 litellm 就能用它的 provider 目录（100+ 家）；
    没装就完全不影响（import 保护）。

Pi 注册表格式（~/.pi/agent/models.json）：
  {"providers": {"<id>": {"name", "baseUrl", "api", "apiKey", "authHeader",
                          "headers", "models": [{"id", ...}]}}}
  · api ∈ openai-completions | anthropic-messages | openai-responses
  · apiKey 可以是字面量，也可以是 "!命令"（执行命令取 token，key 不落盘）
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
PROJECT_CONFIG = PROJ / "local" / "config" / "llm.json"
HERMES_CONFIG = Path(os.path.expanduser("~/.hermes/config.yaml"))
PI_DIR = Path(os.path.expanduser("~/.pi/agent"))
PI_MODELS = PI_DIR / "models.json"
PI_SETTINGS = PI_DIR / "settings.json"
PI_AUTH = PI_DIR / "auth.json"
HERMES_ENV = Path(os.path.expanduser("~/.hermes/.env"))

# 惯用的 key 环境变量名：provider 没写 key_env 时按顺序找
COMMON_KEY_ENVS = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
    "MOONSHOT_API_KEY", "KIMI_API_KEY", "SILICONFLOW_API_KEY", "OPENROUTER_API_KEY",
    "GROQ_API_KEY", "MISTRAL_API_KEY", "GEMINI_API_KEY", "TELEAI_API_KEY",
    "MINIMAX_API_KEY", "MINIMAX_CN_API_KEY", "LLM_API_KEY", "API_KEY",
)

# Pi / 各家共用的协议别名
API_MODE_ALIASES = {
    "openai-completions": "chat_completions",
    "openai-chat": "chat_completions",
    "openai-chatcompletions": "chat_completions",
    "openai_chat_completions": "chat_completions",
    "chat_completions": "chat_completions",
    "anthropic-messages": "anthropic_messages",
    "anthropic": "anthropic_messages",
    "messages": "anthropic_messages",
    "openai-responses": "openai_responses",
    "openai_responses": "openai_responses",
    "responses": "openai_responses",
}

DEFAULT_PROVIDER = {
    "name": "minimax-cn",
    "base_url": "https://api.minimaxi.com/anthropic",
    "model": "MiniMax-M3",
    "key_env": "MINIMAX_CN_API_KEY",
    "api_mode": "anthropic_messages",
}

_ENV_REF = re.compile(r"^\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))$")
_KEY_CACHE = {}
_PI_AI_CACHE = {}


def _pi_ai_available() -> bool:
    """Pi 自带的 pi-ai 能不能用（Node 在 + pi-ai 找得到）。探测一次就缓存。"""
    if "pi_ai_available" in _PI_AI_CACHE:
        return _PI_AI_CACHE["pi_ai_available"]
    ok = False
    bridge = Path(__file__).resolve().parent / "pi_ai_bridge.mjs"
    if bridge.exists() and shutil.which("node"):
        try:
            r = subprocess.run(["node", str(bridge), "--check"], capture_output=True,
                               text=True, timeout=20)
            ok = r.returncode == 0 and '"ok":true' in (r.stdout or "")
        except Exception:  # noqa: BLE001
            ok = False
    _PI_AI_CACHE["pi_ai_available"] = ok
    return ok


def _load_env_file() -> None:
    """从 ~/.hermes/.env 补齐缺失的环境变量（已有的不覆盖）。"""
    if not HERMES_ENV.exists():
        return
    try:
        for line in HERMES_ENV.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v and not os.environ.get(k):
                    os.environ[k] = v
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 配置源
def load_project_config() -> dict:
    """项目内配置（别人 clone 下来改这个文件）。"""
    if not PROJECT_CONFIG.exists():
        return {}
    try:
        data = json.loads(PROJECT_CONFIG.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def load_hermes_config() -> dict:
    """复用主公已有的 Hermes provider 配置（零迁移）。"""
    if not HERMES_CONFIG.exists():
        return {}
    try:
        import yaml
        data = yaml.safe_load(HERMES_CONFIG.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def load_pi_config() -> dict:
    """读 Pi Coding Agent 的 provider 注册表（~/.pi/agent/models.json 等）。"""
    out = {"providers": {}, "default_provider": "", "default_model": "", "auth": {}}
    if PI_MODELS.exists():
        try:
            data = json.loads(PI_MODELS.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
        for pid, p in (data.get("providers") or {}).items():
            p = p or {}
            models = []
            for m in (p.get("models") or []):
                mid = m.get("id") if isinstance(m, dict) else str(m)
                if mid:
                    models.append(str(mid))
            out["providers"][str(pid)] = {
                "name": p.get("name") or str(pid),
                "base_url": p.get("baseUrl") or p.get("base_url") or "",
                "model": p.get("model") or (models[0] if models else ""),
                "models": models,
                "api_mode": p.get("api") or p.get("api_mode") or "",
                "api_key": p.get("apiKey") or p.get("api_key") or "",
                "auth_header": p.get("authHeader", True),
                "headers": p.get("headers") or {},
                "extra_body": p.get("extraBody") or p.get("extra_body") or {},
            }
    if PI_SETTINGS.exists():
        try:
            s = json.loads(PI_SETTINGS.read_text(encoding="utf-8"))
            out["default_provider"] = s.get("defaultProvider") or ""
            out["default_model"] = s.get("defaultModel") or ""
        except Exception:  # noqa: BLE001
            pass
    if PI_AUTH.exists():
        try:
            a = json.loads(PI_AUTH.read_text(encoding="utf-8"))
            for pid, v in (a or {}).items():
                if isinstance(v, dict) and v.get("key"):
                    out["auth"][str(pid)] = str(v["key"])
        except Exception:  # noqa: BLE001
            pass
    return out


# ---------------------------------------------------------------- key 解析
def _run_key_command(cmd: str) -> str:
    """Pi 允许把 apiKey 写成 '!命令' —— 执行命令取 key（key 不落盘）。结果进程内缓存。"""
    if cmd in _KEY_CACHE:
        return _KEY_CACHE[cmd]
    val = ""
    try:
        r = subprocess.run(cmd[1:], shell=True, capture_output=True, text=True, timeout=20)
        if r.stdout:
            val = r.stdout.strip().splitlines()[0].strip()
    except Exception:  # noqa: BLE001
        val = ""
    _KEY_CACHE[cmd] = val
    return val


def _resolve_key(prov: dict, name: str, pi_auth: dict | None = None) -> str:
    """取 key 的优先级（写清楚，免得猜）：
      1) key_env 指定的环境变量（写了却没设 ⇒ 不猜别的，直接空）
      2) <PROVIDER>_API_KEY 环境变量（Pi 的语义）
      3) api_key / apiKey：$VAR 引用 → 环境变量；!命令 → 执行取 key；字面量 → 直接用
      4) Pi 的 auth.json
      5) 惯用环境变量名（ANTHROPIC_API_KEY / OPENAI_API_KEY / …）
      6) 空 = 免鉴权（本地 Ollama 这类）
    """
    key_env = prov.get("key_env")
    if key_env:
        return (os.environ.get(key_env) or "").strip()
    env_name = (name or "").upper().replace("-", "_").replace(".", "_")
    if env_name:
        val = os.environ.get(env_name + "_API_KEY")
        if val:
            return val.strip()
    raw = (prov.get("api_key") or "").strip()
    if raw:
        m = _ENV_REF.match(raw)
        if m:
            return (os.environ.get(m.group(1) or m.group(2)) or "").strip()
        if raw.startswith("!"):
            return _run_key_command(raw)
        return raw
    if pi_auth and name in pi_auth:
        return str(pi_auth[name]).strip()
    for env in COMMON_KEY_ENVS:
        val = os.environ.get(env)
        if val:
            return val.strip()
    return ""


def _norm(prov: dict, name: str, primary: bool, pi_auth: dict | None = None) -> dict:
    base = (prov.get("base_url") or prov.get("baseUrl") or "").strip()
    models = [str(m) for m in (prov.get("models") or [])]
    model = (prov.get("model") or prov.get("default_model")
             or prov.get("default_model_id") or (models[0] if models else "")).strip()
    raw_mode = (prov.get("api_mode") or prov.get("api") or "").strip()
    mode = API_MODE_ALIASES.get(raw_mode.lower(), raw_mode.lower())
    if not mode:
        mode = "anthropic_messages" if primary else "chat_completions"
    return {
        "name": name,
        "base_url": base.rstrip("/"),
        "model": model,
        "models": models,
        "api_mode": mode,
        "key": _resolve_key(prov, name, pi_auth),
        "key_env": prov.get("key_env") or "",
        "extra_body": dict(prov.get("extra_body") or {}),
        "headers": dict(prov.get("headers") or {}),
        "auth_header": prov.get("auth_header", True),
        "backend": (prov.get("backend") or "").strip().lower(),
        "backend_explicit": bool(prov.get("backend")),
        "auth": prov.get("auth") or ("x-api-key" if mode == "anthropic_messages" else "bearer"),
        "token_param": prov.get("token_param") or (
            "max_output_tokens" if mode == "openai_responses" else "max_tokens"),
        "path": prov.get("path") or "",
        "max_tokens": int(prov.get("max_tokens") or (800 if primary else 1500)),
    }


def resolve(overrides: dict | None = None) -> list:
    """解析出可用 provider 列表：主源在前，兜底源在后。

    overrides 来自命令行（--llm-provider / --llm-model / --llm-base-url / …），优先级最高。
    """
    overrides = {k: v for k, v in (overrides or {}).items() if v}
    _load_env_file()
    proj = load_project_config()
    hermes = load_hermes_config()
    pi = load_pi_config()

    raw = {}          # name -> provider dict
    order = []
    pi_auth = pi.get("auth") or {}
    from_pi = set()  # 来自 Pi 注册表的 provider（可用 Pi 的引擎）

    def put(name, pcfg):
        if not name:
            return
        if name not in raw:
            order.append(name)
        merged = {**(raw.get(name) or {}), **(pcfg or {})}
        # 空值不覆盖已有值（不同源的字段互补，别互相抹掉）
        raw[name] = {k: v for k, v in merged.items() if v not in (None, "", {}, [])}

    # 1) Hermes
    hmodel = hermes.get("model") or {}
    hprovs = hermes.get("providers") or {}
    hname = hmodel.get("provider")
    if hname:
        hp = hprovs.get(hname) or {}
        put(hname, {"base_url": hp.get("base_url") or hmodel.get("base_url"),
                    "model": hp.get("model") or hmodel.get("default"),
                    "api_mode": hp.get("api_mode") or hmodel.get("api_mode"),
                    "key_env": hp.get("key_env")})
    for pname, pcfg in hprovs.items():
        put(pname, pcfg)
    for entry in hermes.get("custom_providers") or []:
        if isinstance(entry, dict) and entry.get("name"):
            put(str(entry["name"]), entry)

    # 2) Pi（Pi 的 schema 与项目配置同构，字段名 baseUrl/api/apiKey 都认）
    for pname, pcfg in (pi.get("providers") or {}).items():
        put(pname, pcfg)
        from_pi.add(pname)
    for pname in pi_auth:
        put(pname, {"api_key": ""})        # 占位，保证 auth.json 里的 provider 也进链

    # 3) 项目内配置（同名覆盖）
    for pname, pcfg in (proj.get("providers") or {}).items():
        put(pname, pcfg)

    primary = (proj.get("provider") or pi.get("default_provider") or hname
               or (order[0] if order else ""))
    if proj.get("provider") and pi.get("default_model") and not proj.get("model"):
        pass

    # 4) 命令行覆盖
    if overrides.get("provider"):
        primary = overrides["provider"]
    if overrides and primary:
        raw.setdefault(primary, {}).update(overrides)
    if not primary and overrides:
        primary = "custom"
        raw.setdefault(primary, {}).update(overrides)

    # 5) 兜底链：显式 fallbacks 优先，其余 provider 按顺序殿后
    fallbacks = list(proj.get("fallbacks") or [])
    for entry in hermes.get("fallback_providers") or []:
        if isinstance(entry, dict) and entry.get("provider"):
            nm = str(entry["provider"])
            fallbacks.append(nm)
            if entry.get("model"):
                put(nm, {**(raw.get(nm) or {}), "model": entry["model"]})
    seen = set()
    chain = []
    for nm in ([primary] if primary else []) + fallbacks + order:
        if not nm or nm in seen:
            continue
        seen.add(nm)
        if (raw.get(nm) or {}).get("disabled"):
            continue          # 示例条目默认关掉：填好 key 后把 disabled 改成 false
        chain.append(nm)

    out = []
    for i, nm in enumerate(chain):
        prov = _norm(raw.get(nm) or {}, nm, i == 0, pi_auth)
        if not prov["base_url"] or not prov["model"]:
            continue
        prov["from_pi"] = nm in from_pi
        # 外包给 Pi 的引擎：provider 来自 Pi、且这个模型在 Pi 的目录里、且 Pi 可用
        if not prov.get("backend_explicit"):
            if prov["from_pi"] and prov["model"] in (prov.get("models") or []) and _pi_ai_available():
                prov["backend"] = "pi-ai"
            else:
                prov["backend"] = "native"
        out.append(prov)

    if not out:
        out = [_norm(DEFAULT_PROVIDER, DEFAULT_PROVIDER["name"], True)]
    return out


# ---------------------------------------------------------------- 协议适配
def endpoint(prov: dict) -> str:
    base = prov["base_url"].rstrip("/")
    if prov.get("path"):
        return base + "/" + prov["path"].lstrip("/")
    if prov["api_mode"] == "anthropic_messages":
        return base + ("/messages" if base.endswith("/v1") else "/v1/messages")
    if prov["api_mode"] == "openai_responses":
        return base + ("/responses" if base.endswith("/v1") else "/v1/responses")
    return base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")


def build_request(prov: dict, system: str, messages: list, max_tokens: int):
    """按协议拼出 (url, body, headers)。"""
    headers = {"content-type": "application/json", "accept": "text/event-stream"}
    headers.update(prov.get("headers") or {})
    if prov["key"] and prov.get("auth_header", True):
        if prov["auth"] == "bearer":
            headers["authorization"] = "Bearer " + prov["key"]
        elif prov["auth"] == "none":
            pass
        else:
            headers["x-api-key"] = prov["key"]
    if prov["api_mode"] == "anthropic_messages":
        headers["anthropic-version"] = "2023-06-01"
        body = {"model": prov["model"], "max_tokens": max_tokens, "system": system,
                "messages": messages, "stream": True}
    elif prov["api_mode"] == "openai_responses":
        inp = [{"role": m.get("role", "user"),
                "content": [{"type": "input_text", "text": m.get("content", "")}]}
               for m in messages]
        body = {"model": prov["model"], "instructions": system, "input": inp,
                "stream": True}
        body[prov["token_param"]] = max(16, max_tokens)   # Responses 协议下限 16
    else:
        msgs = [{"role": "system", "content": system}] + list(messages)
        body = {"model": prov["model"], "messages": msgs, "stream": True}
        body[prov["token_param"]] = max_tokens
    return endpoint(prov), body, headers


def _sse_lines(resp):
    """把 SSE 响应拆成 (event, data) 对。"""
    ev = None
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:"):
            yield ev, line[5:].strip()
            ev = None


def _native_stream(prov: dict, system: str, messages: list, max_tokens: int, timeout: int):
    """走我们自己的协议适配（三种线都认）。"""
    import urllib.error
    import urllib.request

    extra = dict(prov.get("extra_body") or {})
    for attempt in (0, 1):
        url, body, headers = build_request(prov, system, messages, max_tokens)
        if attempt == 0:
            body.update(extra)
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers)
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code == 400 and extra and attempt == 0:
                continue        # provider 不接受额外参数 → 去掉再试一次
            raise
        stop = None
        with resp:
            for _ev, data in _sse_lines(resp):
                if data == "[DONE]":
                    yield ("done", {"stop_reason": stop})
                    return
                try:
                    d = json.loads(data)
                except ValueError:
                    continue
                # OpenAI Chat Completions 形状
                ch = d.get("choices")
                if isinstance(ch, list) and ch:
                    delta = ch[0].get("delta") or {}
                    if delta.get("content"):
                        yield ("text", delta["content"])
                    if ch[0].get("finish_reason"):
                        stop = ch[0]["finish_reason"]
                    continue
                # OpenAI Responses 形状
                if d.get("type") == "response.output_text.delta":
                    if d.get("delta"):
                        yield ("text", d["delta"])
                    continue
                if d.get("type") in ("response.completed", "response.failed"):
                    yield ("done", {"stop_reason": stop, "usage": d.get("usage") or {}})
                    return
                # Anthropic 形状
                kind = d.get("type")
                if kind == "content_block_delta":
                    dl = d.get("delta") or {}
                    if dl.get("type") == "text_delta" and dl.get("text"):
                        yield ("text", dl["text"])
                elif kind == "message_delta":
                    dl = d.get("delta") or {}
                    if dl.get("stop_reason"):
                        stop = dl["stop_reason"]
                elif kind == "message_stop":
                    yield ("done", {"stop_reason": stop, "usage": d.get("usage") or {}})
                    return
        yield ("done", {"stop_reason": stop})
        return


def _litellm_stream(prov: dict, system: str, messages: list, max_tokens: int, timeout: int):
    """可选后端：LiteLLM（装了才用，没装不影响）。"""
    try:
        import litellm
    except ImportError as exc:
        raise RuntimeError(
            "这个 provider 指定了 backend=litellm，但环境里没装 litellm："
            "pip install litellm（或改用 api_mode=chat_completions 直连）") from exc
    kwargs = {"model": prov["model"], "stream": True, "max_tokens": max_tokens,
              "messages": [{"role": "system", "content": system}] + list(messages)}
    if prov.get("base_url"):
        kwargs["api_base"] = prov["base_url"]
    if prov.get("key"):
        kwargs["api_key"] = prov["key"]
    resp = litellm.completion(**kwargs)
    for chunk in resp:
        try:
            delta = chunk.choices[0].delta
            txt = getattr(delta, "content", None)
            if txt:
                yield ("text", txt)
        except Exception:  # noqa: BLE001
            continue
    yield ("done", {"stop_reason": None})


def _pi_ai_stream(prov: dict, system: str, messages: list, max_tokens: int, timeout: int):
    """用 **Pi 自带的 pi-ai** 做引擎（Node 侧车）。

    关键：key 从哪来、URL 是什么、协议怎么讲、失败怎么重试 —— 全部外包给 Pi，
    Python 侧只送「问什么」和「跟谁问」（provider + model）。
    """
    import subprocess
    bridge = Path(__file__).resolve().parent / "pi_ai_bridge.mjs"
    if not bridge.exists():
        raise RuntimeError("找不到 local/scripts/pi_ai_bridge.mjs（Pi 侧车）")
    if not shutil.which("node"):
        raise RuntimeError("要用 Pi 的引擎需要 node（Pi Coding Agent 自带 node 环境）")
    req = json.dumps({"provider": prov["name"], "model": prov["model"],
                      "system": system, "messages": messages,
                      "baseUrl": prov.get("base_url") or "",
                      "apiKey": prov.get("key") or "",
                      "options": {"maxTokens": max_tokens}})
    proc = subprocess.Popen(["node", str(bridge)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, bufsize=1)
    try:
        proc.stdin.write(req + "\n")
        proc.stdin.flush()
        # 侧车读到 stdin EOF 才开跑 ⇒ 写完立刻关，否则两边互等（死锁）
        try:
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("text"):
                yield ("text", ev["text"])
            elif ev.get("error"):
                raise RuntimeError("Pi 引擎报错：" + str(ev["error"]))
            elif "done" in ev:
                yield ("done", ev.get("done") or {})
                break
    finally:
        try:
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass


def stream(prov: dict, system: str, messages: list, max_tokens: int, timeout: int = 90):
    """向 provider 发一次流式请求，产出 ('text', 片段) / ('done', 收尾信息)。

    正文靠**字段形状**自动判别（choices → Chat Completions；
    response.output_text.delta → Responses；content_block_delta → Anthropic），
    所以 api_mode 填错也能跑。
    """
    if prov.get("backend") == "litellm":
        yield from _litellm_stream(prov, system, messages, max_tokens, timeout)
        return
    if prov.get("backend") == "pi-ai":
        yield from _pi_ai_stream(prov, system, messages, max_tokens, timeout)
        return
    yield from _native_stream(prov, system, messages, max_tokens, timeout)


def reply(prov: dict, system: str, messages: list, max_tokens: int, timeout: int = 90) -> str:
    """一次性拿到完整回复（流式收集）。失败抛异常，由调用方决定换不换源。"""
    parts = []
    for kind, val in stream(prov, system, messages, max_tokens, timeout):
        if kind == "text":
            parts.append(val)
    return "".join(parts).strip()


def model_catalog() -> dict:
    """给 UI 的模型清单：每个 provider 一组，**组内每个模型**单独标引擎。

    模型目录来自 Pi 的注册表（+ 我们自己的配置覆盖），我们**只读不维护**：
    用户想加模型，改 Pi 的 models.json 就够了。

    引擎判定跟 resolve() 同一套规则：
      · provider 来自 Pi、模型也在 Pi 的目录里、Pi 可用 → pi-ai（现成的运行时，零安装）
      · 否则 → native（我们自己的原生适配器，只认 3 种协议）
    """
    groups = []
    pi_ok = _pi_ai_available()
    for p in resolve():
        known = [str(m) for m in (p.get("models") or [])]
        ids = list(known)
        if p["model"] not in ids:
            ids.insert(0, p["model"])
        items = []
        for mid in ids:
            if p.get("backend_explicit"):
                eng = p.get("backend") or "native"
            elif p.get("from_pi") and mid in known and pi_ok:
                eng = "pi-ai"
            else:
                eng = "native"
            items.append({"id": mid, "engine": eng, "default": mid == p["model"]})
        groups.append({
            "provider": p["name"],
            "model": p["model"],
            "models": items,
            "api_mode": p["api_mode"],
            "engine": p.get("backend") or "native",
            "from_pi": bool(p.get("from_pi")),
            "has_key": bool(p.get("key")),
        })
    return {"groups": groups}


def describe(providers: list) -> str:
    """给人看的一行状态（不泄露 key）。"""
    lines = []
    for i, p in enumerate(providers):
        key_state = "有 key" if p["key"] else "免鉴权/无 key"
        extra = (" +%d 模型" % len(p["models"])) if p.get("models") else ""
        lines.append("  %d) %-18s %-24s %-18s %s%s" % (
            i + 1, p["name"], p["model"], p["api_mode"], key_state, extra))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    print("当前解析到的 provider：")
    print(describe(resolve()))
    if "--list-models" in sys.argv:
        for p in resolve():
            if p.get("models"):
                print("  %s: %s" % (p["name"], ", ".join(p["models"][:12])))
    if "--probe" in sys.argv:
        for p in resolve():
            try:
                out = reply(p, "Say hi in one short sentence.",
                            [{"role": "user", "content": "hi"}], 200)
                print("  %-18s OK  %r" % (p["name"], out[:80]))
            except Exception as exc:  # noqa: BLE001
                print("  %-18s FAIL %s" % (p["name"], exc))
