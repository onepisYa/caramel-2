#!/usr/bin/env python3
"""Caramel-2 的 LLM 应答脑客户端：多 provider × 多协议 × 多配置源。

协议由 api_mode 决定：
  anthropic_messages   POST {base}/v1/messages        x-api-key
  chat_completions     POST {base}/chat/completions   Bearer
  openai_responses     POST {base}/responses          Bearer

配置源（按此顺序合并，后面的覆盖前面的）：
  外部注册表（可选）→ Pi 注册表（可选）→ local/config/llm.json → 命令行覆盖
  路径可用 CARAMEL_LLM_CONFIG / CARAMEL_PI_DIR 覆盖；key 只从环境变量取。

backend 可选 litellm（装了才有）；provider 来自 Pi 且模型在 Pi 目录里时自动走 Pi 自带的 pi-ai。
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

# 可选来源：文件不存在就跳过，本项目自带的配置照常工作。
PI_DIR = Path(os.path.expanduser(os.environ.get("CARAMEL_PI_DIR") or "~/.pi/agent"))
PI_MODELS = PI_DIR / "models.json"
PI_SETTINGS = PI_DIR / "settings.json"
PI_AUTH = PI_DIR / "auth.json"

EXTERNAL_CONFIG_CANDIDATES = (
    "~/.config/caramel/llm.json",
    "~/.config/caramel/llm.yaml",
    "~/.hermes/config.yaml",
)
EXTERNAL_ENV_CANDIDATES = ("~/.config/caramel/llm.env", "~/.hermes/.env")

COMMON_KEY_ENVS = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
    "MOONSHOT_API_KEY", "KIMI_API_KEY", "SILICONFLOW_API_KEY", "OPENROUTER_API_KEY",
    "GROQ_API_KEY", "MISTRAL_API_KEY", "GEMINI_API_KEY", "TELEAI_API_KEY",
    "MINIMAX_API_KEY", "MINIMAX_CN_API_KEY", "LLM_API_KEY", "API_KEY",
)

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


def _first_existing(candidates, env_var: str) -> Path | None:
    """按「环境变量覆盖 → 候选列表」的顺序，找第一个存在的文件。"""
    raw = (os.environ.get(env_var) or "").strip()
    if raw:
        p = Path(os.path.expanduser(raw))
        return p if p.exists() else None
    for cand in candidates:
        p = Path(os.path.expanduser(cand))
        if p.exists():
            return p
    return None


def _all_existing(candidates, env_var: str) -> list:
    """同 _first_existing，但返回全部存在的候选（外部 .env 要全部加载）。"""
    raw = (os.environ.get(env_var) or "").strip()
    if raw:
        p = Path(os.path.expanduser(raw))
        return [p] if p.exists() else []
    return [Path(os.path.expanduser(c)) for c in candidates if Path(os.path.expanduser(c)).exists()]


def load_env_files() -> None:
    """从外部 .env 文件补齐缺失的环境变量（已有的不覆盖；文件不存在就跳过）。"""
    env_paths = _all_existing(EXTERNAL_ENV_CANDIDATES, "CARAMEL_LLM_ENV")
    for env_path in env_paths:
        try:
            _read_env_into(env_path)
        except Exception:  # noqa: BLE001
            pass


def _read_env_into(env_path: Path) -> None:
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v and not os.environ.get(k):
                    os.environ[k] = v
    except Exception:  # noqa: BLE001
        pass


def load_project_config() -> dict:
    """项目内配置（别人 clone 下来改这个文件）。"""
    if not PROJECT_CONFIG.exists():
        return {}
    try:
        data = json.loads(PROJECT_CONFIG.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _read_structured(path: Path) -> dict:
    """读一个 JSON 或 YAML 文件（YAML 需要可选依赖 pyyaml，缺失就当没有）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        pass
    try:
        import yaml
    except ImportError:
        return {}
    try:
        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def load_external_config() -> dict:
    """读「外部 provider 注册表」（可选来源），规范化成与项目配置同构的形状。

    支持两种 schema：
      · 通用：{"provider": ..., "providers": {...}, "fallbacks": [...]}
      · agent 工具风格：{"model": {"provider": ...}, "providers": {...},
                    "custom_providers": [...], "fallback_providers": [...]}
    """
    path = _first_existing(EXTERNAL_CONFIG_CANDIDATES, "CARAMEL_LLM_CONFIG")
    if path is None:
        return {}
    raw = _read_structured(path)
    if not raw:
        return {}

    generic = {}
    provs = raw.get("providers")
    if isinstance(provs, dict):
        for name, cfg in provs.items():
            if isinstance(cfg, dict):
                generic[str(name)] = cfg
    custom = {}
    for entry in (raw.get("custom_providers") or []):
        if isinstance(entry, dict) and entry.get("name"):
            custom[str(entry["name"])] = entry

    model = raw.get("model") if isinstance(raw.get("model"), dict) else {}
    pname = str(model.get("provider") or "").strip()

    providers = {}
    if pname:
        hp = generic.get(pname) or {}
        providers[pname] = {
            **hp,
            "base_url": hp.get("base_url") or model.get("base_url") or "",
            "model": hp.get("model") or model.get("default") or model.get("model") or "",
            "api_mode": hp.get("api_mode") or model.get("api_mode") or "",
            "key_env": hp.get("key_env") or "",
        }
    for name, cfg in generic.items():
        if name != pname:
            providers[name] = cfg
    for name, cfg in custom.items():
        providers[name] = {**(providers.get(name) or {}), **cfg}

    fallbacks = []
    for entry in (raw.get("fallbacks") or []):
        if isinstance(entry, str):
            fallbacks.append({"provider": entry})
        elif isinstance(entry, dict) and entry.get("provider"):
            fallbacks.append({"provider": str(entry["provider"]), "model": entry.get("model")})
    for entry in (raw.get("fallback_providers") or []):
        if isinstance(entry, dict) and entry.get("provider"):
            fallbacks.append({"provider": str(entry["provider"]), "model": entry.get("model")})

    primary = str(raw.get("provider") or "").strip() or pname
    return {"provider": primary, "providers": providers, "fallbacks": fallbacks}


def load_pi_config() -> dict:
    """读 Pi 的 provider 注册表（可选：路径可用 CARAMEL_PI_DIR 覆盖）。"""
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
    load_env_files()
    proj = load_project_config()
    ext = load_external_config()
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

    for pname, pcfg in (ext.get("providers") or {}).items():
        put(pname, pcfg)

    for pname, pcfg in (pi.get("providers") or {}).items():
        put(pname, pcfg)
        from_pi.add(pname)
    for pname in pi_auth:
        put(pname, {"api_key": ""})   # 占位，保证 auth.json 里的 provider 也进链

    for pname, pcfg in (proj.get("providers") or {}).items():
        put(pname, pcfg)

    primary = (proj.get("provider") or pi.get("default_provider")
               or ext.get("provider") or (order[0] if order else ""))
    if proj.get("provider") and pi.get("default_model") and not proj.get("model"):
        pass

    if overrides.get("provider"):
        primary = overrides["provider"]
    if overrides and primary:
        raw.setdefault(primary, {}).update(overrides)
    if not primary and overrides:
        primary = "custom"
        raw.setdefault(primary, {}).update(overrides)

    fallbacks = list(proj.get("fallbacks") or [])
    for entry in ext.get("fallbacks") or []:
        nm = str(entry.get("provider") or "")
        if not nm:
            continue
        fallbacks.append(nm)
        # 兜底链的 model 只在该 provider 尚未被更高优先级来源定义时才生效
        if entry.get("model") and not (raw.get(nm) or {}).get("model"):
            put(nm, {"model": entry["model"]})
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
        if not prov.get("backend_explicit"):
            if prov["from_pi"] and prov["model"] in (prov.get("models") or []) and _pi_ai_available():
                prov["backend"] = "pi-ai"
            else:
                prov["backend"] = "native"
        out.append(prov)

    if not out:
        out = [_norm(DEFAULT_PROVIDER, DEFAULT_PROVIDER["name"], True)]
    return out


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
                ch = d.get("choices")
                if isinstance(ch, list) and ch:
                    delta = ch[0].get("delta") or {}
                    if delta.get("content"):
                        yield ("text", delta["content"])
                    if ch[0].get("finish_reason"):
                        stop = ch[0]["finish_reason"]
                    continue
                if d.get("type") == "response.output_text.delta":
                    if d.get("delta"):
                        yield ("text", d["delta"])
                    continue
                if d.get("type") in ("response.completed", "response.failed"):
                    yield ("done", {"stop_reason": stop, "usage": d.get("usage") or {}})
                    return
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
