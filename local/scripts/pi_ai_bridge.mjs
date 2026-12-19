#!/usr/bin/env node
// Caramel-2 的文本模型引擎侧车：**直接用 Pi 自带的 pi-ai**（@earendil-works/pi-ai）。
//
// 为什么要它：key 从哪来、URL 是什么、协议怎么讲、失败怎么重试 —— 全部外包给 Pi，
// 我们不重写一遍。Python 侧只负责「问一句话」，所以本侧车只做三件事：
//   1. 找到 pi-ai（优先用 Pi 自己安装目录里那份 ⇒ 零安装）
//   2. 按 Pi 的 models.json 建 provider（key 支持字面量 / "!命令" / "${ENV}" / auth.json）
//   3. 把 pi-ai 的流式事件转成 NDJSON：{"text":"..."} 逐行吐，最后 {"done":{...}}
//
// 用法：
//   node pi_ai_bridge.mjs --check            # 探测 pi-ai 可用性（输出 JSON）
//   echo '{"provider":"x","model":"y","system":"...","messages":[...]}' | node pi_ai_bridge.mjs

import { readFileSync, existsSync } from "node:fs";
import { homedir, platform } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const HOME = homedir();
const PI_DIR = join(HOME, ".pi", "agent");

function piAiCandidates() {
  const out = [];
  try {
    const ver = readFileSync(join(PI_DIR, "install", "current-version"), "utf8").trim();
    out.push(join(PI_DIR, "install", "releases", ver, "node_modules", "@earendil-works", "pi-ai", "dist"));
  } catch {}
  out.push(join(HERE, "node_modules", "@earendil-works", "pi-ai", "dist"));
  out.push("/opt/homebrew/lib/node_modules/@earendil-works/pi-ai/dist");
  out.push("/usr/local/lib/node_modules/@earendil-works/pi-ai/dist");
  return out;
}

function resolvePiAiDist() {
  for (const dir of piAiCandidates()) {
    if (existsSync(join(dir, "index.js"))) { return dir; }
  }
  return null;
}

async function loadPiAi() {
  const dist = resolvePiAiDist();
  if (!dist) {
    throw new Error(
      "找不到 pi-ai（@earendil-works/pi-ai）。二选一：\n" +
      "  1) 装 Pi Coding Agent（自带 pi-ai）：npm i -g @earendil-works/pi-coding-agent\n" +
      "  2) 单独装：npm i @earendil-works/pi-ai");
  }
  const imp = (p) => import(pathToFileURL(join(dist, p)).href);
  const [index, anthropic, openai, responses] = await Promise.all([
    imp("index.js"),
    imp("api/anthropic-messages.lazy.js"),
    imp("api/openai-completions.lazy.js"),
    imp("api/openai-responses.lazy.js"),
  ]);
  return { dist, index, anthropic, openai, responses };
}

const API_IMPLS = {
  "anthropic-messages": (m) => m.anthropic.anthropicMessagesApi(),
  "openai-completions": (m) => m.openai.openAICompletionsApi(),
  "openai-responses": (m) => m.responses.openAIResponsesApi(),
};

function readJson(path, fallback) {
  try { return JSON.parse(readFileSync(path, "utf8")); } catch { return fallback; }
}

function resolveKey(entry, authStore) {
  const raw = (entry.apiKey || entry.api_key || "").trim();
  if (raw) {
    if (raw.startsWith("!")) {                       // Pi 的 "!命令" 取 token
      try {
        const out = execSync(raw.slice(1), { encoding: "utf8" }).trim().split("\n")[0].trim();
        if (out) { return out; }
      } catch {}
    }
    const m = /^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$/.exec(raw);
    if (m) { return (process.env[m[1]] || "").trim(); }
    return raw;
  }
  const a = authStore && authStore[entry.__id];
  return a && a.key ? String(a.key).trim() : "";
}

import { execSync } from "node:child_process";

const FALLBACK_KEYS = {};

function buildModels(pi, override) {
  const modelsFile = readJson(join(PI_DIR, "models.json"), {});
  const authStore = readJson(join(PI_DIR, "auth.json"), {});
  const authCtx = typeof pi.index.defaultProviderAuthContext === "function"
    ? pi.index.defaultProviderAuthContext()
    : pi.index.defaultProviderAuthContext;
  const models = pi.index.createModels(authCtx ? { authContext: authCtx } : {});
  const providers = modelsFile.providers || {};
  for (const [pid, raw] of Object.entries(providers)) {
    const entry = { ...raw, __id: pid };
    const apiName = entry.api || entry.api_mode || "openai-completions";
    const impl = API_IMPLS[apiName];
    if (!impl) { continue; }
    let key = resolveKey(entry, authStore);
    FALLBACK_KEYS[pid] = key;
    // 我们这边的覆盖优先（Pi 管它自己的，这边可以用另一套）
    if (override && override.provider === pid) {
      if (override.baseUrl) { entry.baseUrl = override.baseUrl; }
      if (override.apiKey) { key = override.apiKey; }
    }
    const list = (entry.models || []).map((m) => {
      const mid = typeof m === "string" ? m : m.id;
      const mm = typeof m === "string" ? {} : m;
      return {
        id: mid,
        name: mm.name || mid,
        api: apiName,
        provider: pid,
        baseUrl: entry.baseUrl || entry.base_url,
        reasoning: !!mm.reasoning,
        input: mm.input || ["text"],
        cost: mm.cost || { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
        contextWindow: mm.contextWindow || 128000,
        maxTokens: mm.maxTokens || 8192,
        type: "chat",
      };
    });
    const auth = key
      ? { apiKey: { name: entry.name + " API key",
                     resolve: async () => ({ auth: { apiKey: key }, source: "pi models.json" }) } }
      : { apiKey: { name: entry.name + " (keyless)",
                     resolve: async () => ({ auth: {}, source: "keyless" }) } };
    try {
      models.setProvider(pi.index.createProvider({
        id: pid,
        name: entry.name || pid,
        baseUrl: entry.baseUrl || entry.base_url,
        headers: entry.headers || undefined,
        auth,
        models: list,
        api: impl(pi),
      }));
    } catch (e) {
      process.stderr.write("[pi_ai_bridge] provider " + pid + " 跳过: " + e.message + "\n");
    }
  }
  return models;
}

async function readStdin() {
  const chunks = [];
  for await (const c of process.stdin) { chunks.push(c); }
  return Buffer.concat(chunks).toString("utf8");
}

async function main() {
  if (process.argv.includes("--check")) {
    const pi = await loadPiAi();
    const models = buildModels(pi);
    const providers = models.getProviders().map((p) => p.id);
    process.stdout.write(JSON.stringify({ ok: true, pi_ai: pi.dist, providers }) + "\n");
    return;
  }
  const req = JSON.parse(await readStdin() || "{}");
  const pi = await loadPiAi();
  const models = buildModels(pi, req);
  const model = models.getModel(req.provider, req.model);
  if (!model) {
    const avail = models.getModels(req.provider).map((m) => m.id);
    throw new Error("Pi 里没有这个模型：" + req.provider + "/" + req.model +
      (avail.length ? "（可用：" + avail.slice(0, 12).join(", ") + "）" : "（该 provider 无模型）"));
  }
  // pi-ai 的 Message 契约（types.d.ts）：
  //   UserMessage.content      = string | (TextContent | ImageContent)[]
  //   AssistantMessage.content = (TextContent | ThinkingContent | ToolCall)[]   ← 必须是数组
  // 我们历史里的 assistant 消息是纯字符串 → pi-ai 的 transformMessages 里
  // assistantMsg.content.flatMap(...) 直接抛 TypeError（**多轮对话必炸**）。
  const toContent = (m) => {
    const c = m.content;
    if (typeof c === "string") { return c; }
    if (Array.isArray(c)) {
      return c.filter((b) => b && b.type === "text" && typeof b.text === "string")
              .map((b) => ({ type: "text", text: b.text }));
    }
    return "";
  };
  const context = {
    systemPrompt: req.system || "",
    messages: (req.messages || []).map((m) => {
      const role = m.role || "user";
      const content = toContent(m);
      // assistant 的 content 必须是块数组；user/system 用字符串即可
      return { role: role, content: role === "assistant" ? [{ type: "text", text: content }] : content };
    }),
  };
  const out = (o) => process.stdout.write(JSON.stringify(o) + "\n");
  const provider = models.getProvider(req.provider);
  // key 优先走 pi-ai 自己的认证解析（外包给 Pi）；失败再退回我们自己从 models.json 解析的
  let apiKey;
  try {
    const auth = await models.getAuth(model);
    apiKey = auth && auth.auth ? auth.auth.apiKey : undefined;
  } catch (e) { apiKey = undefined; }
  if (!apiKey) { apiKey = FALLBACK_KEYS[req.provider] || ""; }
  const events = provider.stream(model, context, Object.assign({ apiKey: apiKey }, req.options || {}));
  for await (const ev of events) {
    if (ev.type === "text_delta") { out({ text: ev.delta }); }
    else if (ev.type === "done") { out({ done: { reason: ev.reason } }); }
    else if (ev.type === "error") {
      const e = ev.error || {};
      const detail = e.errorMessage || e.message || e.stack || ev.reason || "unknown error";
      out({ error: String(detail) }); }
  }
}

main().catch((e) => {
  process.stderr.write("[pi_ai_bridge] " + (e && e.message ? e.message : String(e)) + "\n");
  process.exit(1);
});
