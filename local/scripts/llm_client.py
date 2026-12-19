#!/usr/bin/env python3
"""Caramel-2 的 LLM 应答脑客户端：**多 provider × 多协议**。

为什么不是自己造一套环境变量名：
  · 协议适配层是真的有两种线 —— Anthropic 风格和 OpenAI 风格。
    只支持 Anthropic 风格的话，别人手上的 OpenAI / DeepSeek / 通义 / Kimi /
    SiliconFlow / OpenRouter / Ollama / LM Studio / vLLM / OneAPI / LiteLLM
    代理全都接不上（协议不一样）。
  · 配置**复用 Hermes 已有 schema**（providers.* / model.* / fallback_providers /
    api_mode），主公现有的 ~/.hermes/config.yaml 直接生效，零迁移。
  · 再加一层**项目内可编辑**的 local/config/llm.json —— 别人 clone 下来
    改这个文件就能用自己的 key，不用碰任何全局配置。
  · key **永远只从环境变量取**（key_env 或 ENV_VAR 引用形式），代码与 git 里没有密钥字面量。

支持的协议（api_mode）：
  anthropic_messages   POST {base}/v1/messages      x-api-key + anthropic-version
                                                正文在 content_block_delta.delta.text
                                                结束标记 event: message_stop
  chat_completions     POST {base}/chat/completions Authorization: Bearer
                                                正文在 choices[0].delta.content
                                                结束标记 data: [DONE]

注意：LiteLLM / OpenRouter / OneAPI 这类「现成的包」暴露的就是 OpenAI 兼容端点，
所以本模块的 chat_completions 模式**直接就能吃**，不需要额外装依赖。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
PROJECT_CONFIG = PROJ / "local" / "config" / "llm.json"
HERMES_CONFIG = Path(os.path.expanduser("~/.hermes/config.yaml"))

# 惯用的 key 环境变量名：provider 没写 key_env 时按顺序找
COMMON_KEY_ENVS = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
    "MOONSHOT_API_KEY", "KIMI_API_KEY", "SILICONFLOW_API_KEY", "OPENROUTER_API_KEY",
    "GROQ_API_KEY", "MISTRAL_API_KEY", "GEMINI_API_KEY", "TELEAI_API_KEY",
    "MINIMAX_API_KEY", "MINIMAX_CN_API_KEY", "LLM_API_KEY", "API_KEY",
)

DEFAULT_PROVIDER = {
    "name": "minimax-cn",
    "base_url": "https://api.minimaxi.com/anthropic",
    "model": "MiniMax-M3.1-Flash",
    "key_env": "MINIMAX_CN_API_KEY",
    "api_mode": "anthropic_messages",
}

_ENV_REF = re.compile(r"^\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))$")


# ---------------------------------------------------------------- 配置读取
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


def _key_for(prov: dict) -> str:
    """按约定取 key：key_env → ENV_VAR 引用 → 惯用环境变量名 → 空（本地免鉴权）。"""
    key_env = prov.get("key_env")
    if key_env:
        val = os.environ.get(key_env)
        if val:
            return val.strip()
    ref = prov.get("api_key")
    if isinstance(ref, str) and ref.strip():
        m = _ENV_REF.match(ref.strip())
        if m:
            return (os.environ.get(m.group(1) or m.group(2)) or "").strip()
        return ref.strip()      # 也允许直接写 key（只是别提交到 git）
    name = (prov.get("name") or "").upper().replace("-", "_").replace(".", "_")
    if name:
        val = os.environ.get(name + "_API_KEY")
        if val:
            return val.strip()
    for env in COMMON_KEY_ENVS:
        val = os.environ.get(env)
        if val:
            return val.strip()
    return ""


def _norm(prov: dict, name: str, primary: bool) -> dict:
    base = (prov.get("base_url") or "").strip()
    model = (prov.get("model") or prov.get("default_model") or "").strip()
    mode = (prov.get("api_mode") or "").strip() or ("anthropic_messages" if primary else "chat_completions")
    if mode in ("openai", "openai_chat", "openai_chatcompletions", "openai-completions"):
        mode = "chat_completions"
    if mode in ("anthropic", "anthropic-messages", "messages"):
        mode = "anthropic_messages"
    return {
        "name": name,
        "base_url": base.rstrip("/"),
        "model": model,
        "api_mode": mode,
        "key": _key_for(prov),
        "key_env": prov.get("key_env") or "",
        "extra_body": dict(prov.get("extra_body") or {}),
        "auth": prov.get("auth") or ("x-api-key" if mode == "anthropic_messages" else "bearer"),
        "token_param": prov.get("token_param") or "max_tokens",
        "path": prov.get("path") or "",
        # 思考模型会把思考 token 算进预算里，所以主源也给得宽裕些
        "max_tokens": int(prov.get("max_tokens") or (800 if primary else 1500)),
    }


def resolve(overrides: dict | None = None) -> list:
    """解析出可用 provider 列表：主源在前，兜底源在后。

    overrides 来自命令行（--llm-provider / --llm-model / --llm-base-url / …），
    优先级最高，直接改写主源。
    """
    overrides = {k: v for k, v in (overrides or {}).items() if v}
    proj = load_project_config()
    hermes = load_hermes_config()

    raw = {}          # name -> provider dict
    order = []

    def put(name, pcfg):
        if not name:
            return
        if name not in raw:
            order.append(name)
        raw[name] = {**(raw.get(name) or {}), **(pcfg or {})}

    # 1) Hermes 配置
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

    # 2) 项目内配置（同名覆盖 Hermes）
    for pname, pcfg in (proj.get("providers") or {}).items():
        put(pname, pcfg)
    primary = proj.get("provider") or hname or (order[0] if order else "")

    # 3) 命令行覆盖
    if overrides.get("provider"):
        primary = overrides["provider"]
    if overrides and primary:
        raw.setdefault(primary, {}).update(overrides)
    if not primary and overrides:
        primary = "custom"
        raw.setdefault(primary, {}).update(overrides)

    # 4) 兜底链：显式 fallbacks 优先，其余 provider 按顺序殿后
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
        prov = _norm(raw.get(nm) or {}, nm, i == 0)
        if not prov["base_url"] or not prov["model"]:
            continue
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
    return base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")


def build_request(prov: dict, system: str, messages: list, max_tokens: int):
    """按协议拼出 (url, body, headers)。"""
    headers = {"content-type": "application/json", "accept": "text/event-stream"}
    if prov["key"]:
        if prov["auth"] == "bearer":
            headers["authorization"] = "Bearer " + prov["key"]
        else:
            headers["x-api-key"] = prov["key"]
    if prov["api_mode"] == "anthropic_messages":
        headers["anthropic-version"] = "2023-06-01"
        body = {"model": prov["model"], "max_tokens": max_tokens, "system": system,
                "messages": messages, "stream": True}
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


def stream(prov: dict, system: str, messages: list, max_tokens: int, timeout: int = 90):
    """向 provider 发一次流式请求，产出 ('text', 片段) / ('done', 收尾信息)。

    两种协议的 SSE 都认；正文靠**字段形状**自动判别（choices → OpenAI，
    content_block_delta → Anthropic），所以 api_mode 填错也能跑。
    provider 若不认 extra_body（如 thinking / temperature），400 时自动去掉重试一次。
    """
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
                continue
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


def reply(prov: dict, system: str, messages: list, max_tokens: int, timeout: int = 90) -> str:
    """一次性拿到完整回复（流式收集）。失败抛异常，由调用方决定换不换源。"""
    parts = []
    for kind, val in stream(prov, system, messages, max_tokens, timeout):
        if kind == "text":
            parts.append(val)
    return "".join(parts).strip()


def describe(providers: list) -> str:
    """给人看的一行状态（不泄露 key）。"""
    lines = []
    for i, p in enumerate(providers):
        key_state = "有 key" if p["key"] else "无 key（免鉴权）"
        lines.append("  %d) %-16s %-22s %-18s %s" % (
            i + 1, p["name"], p["model"], p["api_mode"], key_state))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    print("当前解析到的 provider：")
    print(describe(resolve()))
    if "--probe" in sys.argv:
        for p in resolve():
            try:
                out = reply(p, "Say hi in one short sentence.",
                            [{"role": "user", "content": "hi"}], 200)
                print("  %-16s OK  %r" % (p["name"], out[:80]))
            except Exception as exc:  # noqa: BLE001
                print("  %-16s FAIL %s" % (p["name"], exc))
