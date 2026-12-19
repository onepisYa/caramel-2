# Caramel-2 本地运行档案（OPERATIONS）

> 本文件是 **caramel-2 长期维护项目**的唯一真源档案。过程、依赖状态、下载手段、文件清单、验证方法、维护规则全部记录在此。
> 建档：2026-12-18 15:35　｜　**v2 修订：2026-12-18 16:2x（权重全部就位 + 校验通过 + 冒烟通过）**
> 版本保存：**自 2026-12-18 19:0x 起由 git 历史承担**（分支 `onepisya-dev-fork`），不再保留 `.bak` 旁挂文件 —— 备份文件是「拉屎」，版本该由版本库管
> 上游 README 仍是权威功能文档（README.md，英文）；本文件只管**本地怎么跑、怎么维护**。
> 修订记录：v2.1（16:2x 补 ASR 复核结果 + whisper 模型并发拉取记录 + bootstrap 端到端复跑 + 事故 G/H）→ v2 附录
> 修订记录：v3.4（19:5x **长度策略改成「提示词治本 + 分批保质量 + 合成成一整句」**（主公口径：别截断，超长就分批生成多个音频，播的时候合成一条）：提示词改成「≤20 词、一句话、用日常简单词」；超长回复**不砍**，切成 1–3 句/≤28 词一批分别合成；各批 PCM **首尾相接合成一个连续音轨**再播（网页流式已实测采样点差 0；终端则先落盘再合并 + 统一增益，段间无音量跳变）；保险丝 = 一轮最多 8 批；规则 23）
> 修订记录：v3.3（19:5x **回复长度闸门**（照上游 README 的最佳实践切文本）：提示词里写死「≤32 词 / ≤2 句 / 纯文本」+ 回复后按句边界校验截断 + 合成按 1–3 句切块（≤28 词）+ 合成前洗掉 markdown/emoji；预算满了**停掉 LLM 生成**（同问句整轮 56.7 s → 5.3 s）；本地 WER 回环实测：整段 2.8% → 切块 2.1% → 限长 1.2%；**事故 S**（洗完变空串仍送合成）/ **事故 T**（pi-ai 的 assistant 消息 content 必须是块数组，多轮对话必炸）；规则 22）
> 修订记录：v3.2（19:5x **页面上加「文本模型」下拉**（模型选择器）：`GET /api/models` 返回合并后的模型清单（每个模型单独标引擎：Pi引擎 / 原生）；前端按 provider 分组、标 ★ = 当前默认、localStorage 记住选择；请求带 `model_pick=provider|model`，**只覆盖 provider + model**（base_url/key/协议仍按该 provider 自己的配置走 ⇒ 这边可以用另一套，Pi 那套不受影响）；默认模型改 `MiniMax-M3`（在 Pi 目录里 ⇒ 默认走 pi-ai 引擎、零环境变量）；**事故 R**（对话台 JS 因 Python 非 raw 字符串整体哑掉，curl 测不出来）；规则 20 / 21）
> 修订记录：v3.1（19:5x **文本引擎外包给 Pi**：新增 `local/scripts/pi_ai_bridge.mjs`（Node 侧车，直接 import **Pi 自带的 pi-ai**；key/URL/协议/重试全归 Pi 管）；判定自动：provider 来自 Pi 注册表且模型在 Pi 目录里 → 走 pi-ai，否则走原生适配器（零依赖兜底）；node 启动+导入 pi-ai 实测仅 37–61 ms；规则 19）
> 修订记录：v3.0（19:4x **复用 Pi Coding Agent 的 provider 注册表**：`~/.pi/agent/models.json` / `settings.json` / `auth.json` 自动读取，Pi 支持的模型零配置可用（含 `!命令` 取 key）；协议扩到三种（加 OpenAI Responses）；LiteLLM 做成**可选后端**（import 保护，没装不影响）；Ollama 本地模型仓库路径打通；规则 17）
> 修订记录：v2.9（19:5x **真·流式对话台**：LLM 走 SSE 逐 token → 按句切 → 逐句合成 → SSE 推 PCM（端到端首声 2.1 s，旧的整段阻塞是 3.5 s）；**语气在流式模式下解锁**（接 upstream 私有 `_patches`，上游文件零改动）；**播放节流 + 暂停/停止**（连点不叠音、⏹ 立刻掐掉实时语音）；**多 provider × 多协议**应答脑（`local/scripts/llm_client.py` + `local/config/llm.json`，认 anthropic_messages 与 chat_completions 两种协议，复用 Hermes provider 配置）；事故 P / Q）
> 修订记录：v2.8（19:3x 对话台三件套：双方音色 + 每句「▶ 回放」缓存 + 流式 PCM 输出；应答脑多 provider 兜底（事故 O、规则 15）；附作者演示视频拆解结论）
> 修订记录：v2.7（19:0x **目录收拢**：4 份文档 + 9 个脚本 + 清单全部移入 `local/{docs,scripts}/`；删除 `OPERATIONS-v1.md.bak`（版本交给 git）；脚本路径改用 `SCRIPT_DIR` 自推导）
> 修订记录：v2.6（18:4x 第三轮回收账 + 对话台证据资产登记 + 第二轮四维复盘落盘 + token 统计口径更正）
> 修订记录：v2.5（18:1x 新增 local/scripts/chat_web.py 网页对话台（扩展 upstream web.py，不改上游）+ 事故 N + 规则 14 + 纳入分支 onepisya-dev-fork）
> 修订记录：v2.4（17:3x 复盘补 hindsight reflect 不可用边界 + 第二轮回收账 7 项 23.9 KB + hindsight 记忆库写入四条 fact）
> 修订记录：v2.3（17:1x 会话级复盘落盘 + 会话结束环境回收账 + hindsight 记忆库写入三条 fact）
> 修订记录：v2.2（16:4x 新增实时语音对话链路 + 手册 + 复盘；档案补 4 条实时链路事故）
> 修订记录：v1（15:35 建档）→ v2（16:2x 权重就位 + 校验 + 冒烟 + 档案重写 + 哈希清单程序化生成 + 脚本参数/代理环境修复 + bootstrap 端到端复跑）

---

## 0. 项目定位

| 项 | 内容 |
|---|---|
| 名称 | Caramel-2（1.1B 参数 TTS，Apple Silicon 本地跑） |
| 用途 | 本地离线语音合成测试：文本 → 48kHz 单声道 WAV |
| 项目根 | ~/Projects/caramel-2（与 ~/Projects/router-resolver-slim 平级，**独立不污染**） |
| 上游仓库 | https://github.com/naklecha/caramel-2.git（远端 `upstream`） |
| 自己的 fork | https://github.com/onepisYa/caramel-2.git（远端 `origin`，公开 fork，见 §7.1） |
| **目录边界** | **上游文件留在仓库根（`caramel.py` / `web.py` / `README.md` / `LICENSE` / `NOTICE` / `cover.png` / `requirements.txt`）；我们自己的产出全部收在 `local/`（`local/docs/` + `local/scripts/`）。上游永远没有 `local/` 这个路径 ⇒ 拉上游更新不会与我们的文件冲突。 |
| 当前 commit | f44268e — "Caramel-2, a voice model that runs on your MacBook" |
| 模型仓库 | https://huggingface.co/naklecha/caramel-2 （2.39 GB，已完整落盘并校验） |
| 许可证 | Apache 2.0（可商用，保留 LICENSE + NOTICE，致谢 Cloudy） |
| 与 router-resolver-slim 关系 | **零耦合、零改动**。本仓工作树全程未被本项目触碰 |

---

## 1. 环境基线（实测指纹，2026-12-18）

### 1.1 主机

| 项 | 值 |
|---|---|
| 系统 | macOS 15.7.3 (darwin 24.6.0) arm64 / Apple Silicon |
| 磁盘 | 460 GiB 总量 / 386 GiB 已用 / **51 GiB 可用**（建档时） |
| 外网 | 全部流量走本地代理 127.0.0.1:7890（mihomo-party / Clash Party，订阅「扬帆云」） |

### 1.2 工具链（**除 aria2 外全部本地已有，无需 brew 安装 uv / ffmpeg**）

| 工具 | 版本 | 路径 | 说明 |
|---|---|---|---|
| uv | 0.10.11 (006b56b12) | /Users/onepisya/.local/bin/uv | 建 venv / 装依赖 |
| ffmpeg | 9.0.1 | /opt/homebrew/bin/ffmpeg | 拼接音频 |
| python3.12 | 3.12.14 (CPython) | /opt/homebrew/opt/python@3.12/bin/python3.12 | venv 解释器 |
| brew | 7.0.21-174-gbd35fb4 | /opt/homebrew/bin/brew | 仅本次装了 aria2 |
| git | 2.55.0 | 系统 | 上游同步 |
| **aria2c** | **1.37.0** | /opt/homebrew/bin/aria2c | **本次为并发下载而装**（见 §4） |

### 1.3 MLX 运行时自检（已通过）

    mlx 0.32.5
    metal avail: True
    default device: Device(gpu, 0)
    numpy 2.2.6

### 1.4 venv 依赖清单（~/Projects/caramel-2/.venv，22 包，与上游 requirements.txt 严格一致）

    mlx==0.32.5            mlx-metal==0.32.5     numpy==2.2.6
    scipy==1.15.3          soundfile==0.13.1     tokenizers==0.22.2
    pyloudnorm==0.2.0      huggingface-hub==0.36.2
    certifi 2026.11.20     cffi 2.1.1            charset-normalizer 3.5.3
    filelock 4.6.1         fsspec 2026.9.0       hf-xet 1.8.2
    idna 3.23              packaging 26.4        pycparser 3.12
    pyyaml 6.0.5           requests 2.34.2       tqdm 4.70.2
    typing-extensions 4.16.0                    urllib3 2.8.1

> hf-transfer 曾被装进 venv 做实验，**已卸载**（本机代理下不可用，见 §4.3）。venv 与 requirements.txt 保持零差异。
> ASR 复核用的 whisper 走 `uvx` 临时环境，**不进本 venv**，不污染依赖树。

### 1.5 模型输出规格（实测修正，与上游 README 不同）

| 项 | README 说法 | 实测 |
|---|---|---|
| 采样率 | 48 kHz | 48000 Hz ✅ |
| 声道 | — | 单声道 |
| **位深** | 未说明 | **PCM_24（24 bit）** ← 实测结论，断言按此写 |

---

## 2. 搭建过程实录（决策与踩坑）

### 2.1 工具链检查 —— 结论：全部已装

原始提示词让 brew install uv ffmpeg，实测 uv 0.10.11 / ffmpeg 9.0.1 / python3.12 / hf CLI 均已存在，**未执行任何 brew install**（除 §4 需要的 aria2）。

### 2.2 依赖安装 —— 官方 PyPI 源会卡死

| 尝试 | 结果 |
|---|---|
| uv pip install -r requirements.txt（官方源） | **600 秒超时，0 个包装上** |
| 镜像源连通性对比 | pypi.org 6.7s / tuna 8.3s / **mirrors.aliyun.com 0.2s** |
| --index-url https://mirrors.aliyun.com/pypi/simple/ | **25 秒装完 22 个包**（~80MB ≈ 3.2 MB/s） |

**定论**：不是网络不通，是官方源在这个网络下握手极慢。固定用阿里云源。

### 2.3 权重下载 —— 本项目最大的一坑

HF 官方 CDN 落点是 us.aws.cdn.hf.co（xet-bridge-us）。实测矩阵：

| 路径 | 实测速率 | 结论 |
|---|---|---|
| 直连 huggingface.co（不走代理） | 46 KB/s | 慢 |
| 直连 hf-mirror.com | 54 KB/s | 慢 |
| 经代理 huggingface.co | 53 KB/s | 慢 |
| 经代理，8 连接并发 | 385 KB/s | **并发可叠加** |
| 经代理，16 连接并发（aria2c） | **~1.0 MB/s** | **采用** |
| 节点切换前（16 连接） | 1.6 KB/s | 节点质量决定成败 |

**核心发现**：瓶颈是**单连接被限速**（约 55 KB/s/连接），不是总带宽，更不是镜像问题。「换镜像」是错路，「加并发」才是对路。

### 2.4 事故 A：手抄 sha256 抄错一个字符（2026-12-18 16:1x）

**现象**：权重全部下载完成后，机械校验报 `voices.safetensors` sha256 与预期不符。但手工 `shasum` 与肉眼比对「完全一致」。

**定位**：`cmp` 二进制比对 → **第 11 字节不同**。官方值是 `d7d9b56e15**e**1a2be…`，我手抄进脚本时写成了 `d7d9b56e15**a**1a2be…`。差一个字符，肉眼 100% 看不出来（两个串打印出来一模一样）。

**根因**：哈希被**手工转录**进脚本 —— 这类错误肉眼不可见，只有机械校验能抓。

**根治**：见 §5。哈希清单改为**从 HF API 程序化生成**，任何人不得手抄。
**教训**：肉眼比对哈希 = 没有比对。校验必须是机器对机器。

### 2.5 事故 B：bash 在 UTF-8 locale 下把全角标点吞进变量名（2026-12-18 16:2x）

**现象**：`VERIFY ... （来源 $src）` 报 `src：unbound variable`，但 `$src` 明明被赋值过。

**根因**：bash 5 的 `legal_variable_char()` 在多字节 locale 下用 `isalnum()` 判断，**全角括号「）」的字节被判定为字母数字**，于是变量名被解析成 `src）`（src + 全角括号两字节）—— 这个变量永远不存在。脚本里 `$src）` 这类「变量名后紧跟全角标点」的写法全部中招。

**根治**：所有变量引用一律用 `${var}` 花括号形式；已用脚本扫描器全量排查（见 §8 规则 9）。

### 2.6 事故 P：SSE 请求漏了 `stream: true`（2026-12-19 10:0x）

**现象**：对话台应答主源报 `empty text`，但直接 curl 同一个端点完全正常。
**根因**：改成 SSE 解析后，请求体里忘了带 `"stream": true` —— 服务端于是按老规矩返回**整段 JSON**，
而解析器只认 `data:` 行，于是正文一个字节都读不到，最后报「空文本」（错误信息完全指错方向）。
**处置**：请求体强制 `stream: true`；同时保留 `Accept: application/octet-stream` 的旧协议分支（脚本化调用不受影响）。
**教训**：换协议时**先写最小复现**（`curl -N` 看原始流），再改主链路；否则「服务端坏了」和「我请求写错了」分不清。

### 2.7 事故 Q：同一句话被合成两遍（2026-12-19 10:2x）

**现象**：流式对话的音频时长是预期的两倍多，字幕里同一句话出现两遍。
**根因**：SSE 的 `final` 事件里带的**完整文本**被 `strip()` 过，而客户端累积的 delta 缓冲区没 strip，
两者对不上 → 补发逻辑判定「不一致」→ **把整段当成增量又发了一遍** → 同一句被合成两次。
**处置**：`final` 文本不再 strip（保证 == 所有 delta 逐字拼接）；补发逻辑改成只补真正多出来的尾巴。
**教训**：**增量流与最终值的契约要写死**（`final == 全部 delta 拼接`），否则任何一处 strip/trim 都会引发重复。

### 2.8 事故 R：对话台 JS 被 Python 先吃掉转义 ⇒ 整个面板哑掉（2026-12-19 19:4x）

**现象**：对话台在浏览器里**完全不工作**（按钮没反应、模型下拉空的），但服务端一切正常 —— `curl` 测 SSE、流式、模型切换**全绿**。
**根因**：`CHAT_PANEL` 是**普通**三引号字符串，JS 里的 `"\n\n"` 被 **Python 先解释成真换行** ⇒ 浏览器拿到的是「字符串中间换行」⇒ **整段脚本语法错误** ⇒ 面板一行代码都没执行。
（引入于 fb361b6「真·流式」那一次提交 —— 当时只用 curl 验，没在浏览器里跑过。）
**处置**：`CHAT_PANEL = r`"""`（raw 字符串）；新增**浏览器级验收**：用无头 Chrome `--dump-dom` 检查各下拉是否被填充 + `node --check` 校验页内脚本语法。
**教训**：**后端绿 ≠ 前端活**。凡是「JS 嵌在 Python 字符串里」的产物，必须 (1) 语法过 `node --check`，(2) 在真实浏览器引擎里跑一次交互 —— 只用 curl 验后端会整块漏掉前端。

### 2.9 事故 S：洗完 markdown 变成空串，照送合成 → `Input text cannot be empty`（2026-12-19 19:6x）

**现象**：对话台偶尔直接失败，状态栏写「合成失败：Input text cannot be empty.」
**根因**：模型回了一个**纯 emoji 的句子**（"…everything! 😄"）→ 洗 markdown/emoji 后该句变成**空串** → 仍然送进引擎 → 上游 tokenizer 拒绝空文本。
**处置**：洗完是空的句子**直接跳过**（不念、不计预算）；`synthesize()` 再加一道空块守卫。
**教训**：**清洗层必须自己兜住「洗成空」** —— 过滤器造出空输入时，要么跳过，要么明确报错，不能原样往下传。

### 2.10 事故 T：多轮对话必炸 `assistantMsg.content.flatMap is not a function`（2026-12-19 19:7x）

**现象**：第一轮正常，**第二轮起**就报「Pi 引擎报错：assistantMsg.content.flatMap is not a function」。
**根因**：Pi 的 `pi-aia` 消息契约里，**assistant 消息的 `content` 必须是块数组**（`AssistantMessage.content: (TextContent | ThinkingContent | ToolCall)[]`），
而我们的历史里 assistant 消息是**纯字符串** → pi-ai 的 `transformMessages` 里 `assistantMsg.content.flatMap(...)` 直接抛 TypeError。
（user 消息用字符串是合法的，只有 assistant 这边必须是数组 —— 所以第一轮没事、历史一来才炸。）
**处置**：侧车 `pi_ai_bridge.mjs` 构造 context 时把 assistant 消息转成 `[{type:"text", text:...}]`；user/system 保持字符串。
**教训**：**外包给别人的运行时，就得按它的类型契约来**（读它的 `types.d.ts`，别凭直觉传参）；只测一轮对话会漏掉所有「历史相关」的炸点。

---

## 3. 脚本体系（全部在本项目内，服务本项目）

脚本不放在 Hermes 侧、不放 /tmp。全部位于 ~/Projects/caramel-2/local/scripts/，路径自适应（用 BASH_SOURCE 推导项目根），可整体搬家。

| 脚本 / 文件 | 作用 | 典型调用 |
|---|---|---|
| local/scripts/bootstrap.sh | 一键重建：工具链自检 → venv → 依赖（阿里云源）→ 下权重 → 校验 | bash local/scripts/bootstrap.sh |
| local/scripts/fetch-weights.sh | aria2c 16 并发断点续传下载权重 | HF_PROXY=http://127.0.0.1:7890 bash local/scripts/fetch-weights.sh |
| local/scripts/update-manifest.sh | **从 HF API 重新生成权重校验清单**（禁手抄哈希的根治件） | bash local/scripts/update-manifest.sh |
| local/scripts/verify-weights.sh | 读清单逐文件验字节数 + 校验和 | bash local/scripts/verify-weights.sh |
| local/scripts/smoke-test.sh | 合成 3 句 → 校验音频属性 → ffmpeg 拼接 | bash local/scripts/smoke-test.sh |
| local/scripts/weights-manifest.tsv | **校验清单真源**（自动生成，勿手改） | 由 update-manifest.sh 维护 |
| local/scripts/voice-loop.py | **实时语音对话循环**（麦克风→ASR→LLM→流式朗读；--auto 免回车） | python local/scripts/voice-loop.py --auto |
| local/scripts/asr.sh | 单句语音转文字 | bash local/scripts/asr.sh x.wav |
| local/scripts/chat_web.py | **网页对话台**（继承 upstream web.py 的 Handler 注入面板；SSE 真流式 + 每句回放 + 语气 + 播放控制） | python local/scripts/chat_web.py |
| local/scripts/llm_client.py | **多 provider × 多协议** LLM 客户端（anthropic_messages / chat_completions） | python local/scripts/llm_client.py --probe |

五个脚本均已过 bash -n 语法检查。

---

## 4. 权重下载手段（复用请直接照抄）

### 4.1 正确命令

    export http_proxy='http://127.0.0.1:7890' https_proxy='http://127.0.0.1:7890' \
           HTTP_PROXY='http://127.0.0.1:7890' HTTPS_PROXY='http://127.0.0.1:7890' \
           all_proxy='socks5://127.0.0.1:7890' ALL_PROXY='socks5://127.0.0.1:7890' \
           no_proxy='localhost,127.0.0.1,localaddress,.localdomain.com'

    aria2c -x16 -s16 -k1M --file-allocation=none --continue=true --max-tries=0 \
      --retry-wait=5 --timeout=30 --all-proxy='http://127.0.0.1:7890' \
      -d weights -o model.safetensors \
      'https://huggingface.co/naklecha/caramel-2/resolve/main/model.safetensors'

参数含义：-x16 -s16 每服务器 16 连接 / 16 分片；-k1M 分片最小 1MiB；--file-allocation=none 不预分配（配合 §4.4 的读数陷阱）；--continue=true 断点续传；--max-tries=0 无限重试。

### 4.2 为什么不用官方 hf download

| 方案 | 实测 |
|---|---|
| hf download（xet 协议，默认） | 单流，~82 KB/s，2.39 GB 预计 8 小时 |
| hf download + HF_HUB_ENABLE_HF_TRANSFER=1 | **卡死**：.incomplete 一直 0 字节，数分钟无进展 |
| hf download + HF_HUB_DISABLE_XET=1 + hf_transfer | 同样卡死 |
| **aria2c -x16** | **~1.0 MB/s，实测 16:09 下完全部 2.39 GB** ✅ |

### 4.3 踩坑：hf_transfer 在本机代理下不可用

表现为 weights/.cache/huggingface/download/*.incomplete 始终 0 字节且不报错，进程活着但零进展。已卸载 hf-transfer，**不要在本机再用它**。

### 4.4 踩坑：稀疏文件让进度读数全部失真

aria2 分片乱序写入，文件呈稀疏状：
- ls -l 显示 2.07 GB（apparent size），**不代表下了多少**
- du -sh 显示 1.31 GB，**也不代表**（我据此一度误报 34 MB/s）
- aria2 自带进度条显示 106MiB/2.0GiB，**与磁盘占用对不上**

**唯一可信的测速法：数非零字节**

    tot = 0
    with open(p, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b: break
            tot += len(b) - b.count(0)   # 真实已下载字节

实测下载全程速率 ~1.0 MB/s（16:09 完成）。

### 4.5 代理侧信息（备查）

- 客户端：mihomo-party（Clash Party），mixed-port 7890，external-controller 127.0.0.1:9097，secret 见 ~/Library/Application Support/mihomo-party/mihomo.yaml
- HF 命中的分流规则：DomainSuffix huggingface.co / hf.co → **分流·AI编程** 组（规则 index 31/32/40）
- 当前该组 → 地区·全部 → 地区·新加坡
- **未修改本机任何代理配置**；如需提速，可在 Clash Party 里把「分流·AI编程」切到更快节点（单连接 ~55 KB/s 是当前上限）

---

## 5. 校验方法与证据协议（v2 重写）

### 5.1 清单真源：程序化生成，禁手抄

    # local/scripts/weights-manifest.tsv —— 由 local/scripts/update-manifest.sh 从 HF API 自动生成
    文件名<TAB>字节数<TAB>校验和<TAB>类型<TAB>来源

当前清单内容（由 API 生成，非手抄）：

    config.json         4171        8903ba49add9fe4118f1141b97dee45fc9b61028  git-blob-sha1  HF-blobId
    tokenizer.json      3676772     41a5c2a8dba4058dd1ad73fb898abf5e4f64f0f9  git-blob-sha1  HF-blobId
    model.safetensors   2201743416  8b450164f911c252e4bf3c6814acc4baf7c1c77d9c991fa0c129da07a87ff08a  sha256  HF-LFS
    vocoder.safetensors 182957428   ca9f684d651c06ce388a091300afac81675102c10a11b39f4454adc721fe1e73  sha256  HF-LFS
    voices.safetensors  1789343     d7d9b56e15e1a2be6a4200cfae415a86f3c91ef6122a85a1a35ff747dd6f76f1  sha256  HF-LFS

**双源指纹**：3 个 LFS 文件用 sha256；2 个非 LFS 文件用 git blob sha1（实测 `git hash-object` 输出与 HF API 的 `blobId` **完全相等**，即第三方可验证）。5 个文件全部具备机器可校验指纹。

### 5.2 校验输出（2026-12-18 16:2x 实跑，退出码 0）

    VERIFY .../config.json         sha256=8903ba49add9fe41 PASS | 字节数 4171 + git-blob-sha1 与清单一致（来源 HF-blobId）
    VERIFY .../tokenizer.json      sha256=41a5c2a8dba4058d PASS | 字节数 3676772 + git-blob-sha1 与清单一致（来源 HF-blobId）
    VERIFY .../model.safetensors   sha256=8b450164f911c252 PASS | 字节数 2201743416 + sha256 与清单一致（来源 HF-LFS）
    VERIFY .../vocoder.safetensors sha256=ca9f684d651c06ce PASS | 字节数 182957428 + sha256 与清单一致（来源 HF-LFS）
    VERIFY .../voices.safetensors  sha256=d7d9b56e15e1a2be PASS | 字节数 1789343 + sha256 与清单一致（来源 HF-LFS）

### 5.3 证据行格式

    VERIFY <绝对路径> sha256=<16> PASS|FAIL | <契约摘要>

校验器退出码：0 = 全过；非 0 = 有文件缺失/字节数不符/校验和不符。

### 5.4 冒烟测试断言（口径已按实测修正）

| 断言 | 阈值 |
|---|---|
| 采样率 | == 48000 |
| 声道 | == 1 |
| 编码 | PCM_24 |
| 峰值 | > 0.01 |
| RMS | > 0.001 |
| 时长 | > 0.5 s |

> 峰值/响度用 soundfile 读成 float 再算，**不做位深假设**（初版按 16-bit 解析导致误报 FAIL，已修）。
> `demo_join.wav`（ffmpeg 派生拼接件）不纳入模型输出断言集，单独用 `-c:a pcm_s24le` 输出。

---

## 6. 使用手册

### 6.1 CLI

    cd ~/Projects/caramel-2
    .venv/bin/python caramel.py "Hey, um... I'm Caramel. This is actually my voice."
    .venv/bin/python caramel.py --voice caramel-2-male --tone happy -o 02.wav "Wait, hold on... you actually got the apartment?"
    .venv/bin/python caramel.py --tone excited -o 03.wav "I can't believe you remembered."

| 参数 | 取值 | 默认 |
|---|---|---|
| --voice | caramel-2-female / caramel-2-male | female |
| --tone | normal / thinking / happy / excited / serious / shout | normal |
| --seed | 任意整数 | 697 |
| --best-of | 1–4（1 = 只出一稿，快一倍） | 4 |
| --steps | 流量步数（10 更快） | 16 |
| -o | 输出文件名（落在 generations/） | 自动 |

内联标记：停顿 <p:200> / <p:500> / <p:900>；犹豫/结巴直接写字（"um,"、"I... I think so"）；笑声与呼吸由模型自行生成，无标签。
输出恒为 **48 kHz / 单声道 / 24-bit PCM WAV**（实测，见 §1.5）。

### 6.2 Python API（多行场景用这个，模型只加载一次）

    from caramel import CaramelEngine
    engine = CaramelEngine()
    path, seconds, took = engine.generate("Honestly, you can make me say anything.",
                                          voice="caramel-2-female", style="happy")
    # 流式（首声约 0.2s）：for chunk in engine.stream(text, voice): ...

### 6.3 Web UI

**上游原版（合成台）**：

    cd ~/Projects/caramel-2 && .venv/bin/python web.py   # http://127.0.0.1:7860

**本项目扩展版（合成台 + 对话台同一页）**：

    cd ~/Projects/caramel-2 && .venv/bin/python local/scripts/chat_web.py --port 7860

- `local/scripts/chat_web.py` **不修改 upstream 任何文件**：它继承 upstream `web.py` 的 `Handler`，把对话面板注入 upstream 的 HTML 外壳，其余路由（`/api/generate`、`/api/list`、`/generations/*.wav`）原样交给上游 —— 符合 §8 规则 5，upstream 更新时零冲突。
- 对话台链路：浏览器麦克风 → base64 → ffmpeg 转 16k 单声道 → whisper ASR → LLM 应答 → CaramelEngine 合成 → 浏览器回放。
- 复用 `local/scripts/voice-loop.py` 的 `transcribe`（ASR）、`llm_reply`（应答脑）、`probe_level`（麦克风电平探测），不复制代码。
- 实测（2026-12-18 18:1x）：文字模式全程 **5.68 s**；语音模式全程 **11.12 s**（ASR 3.7 s + LLM 1.9 s + TTS 5.4 s），ASR 逐词正确。
- **upstream `web.py` 本身没有对话能力**：端点全集只有 `GET /`、`GET /api/list`、`GET /generations/*.wav`、`POST /api/generate`；全文无 `getUserMedia` / `MediaRecorder` / `SpeechRecognition` / `/api/chat`。它只做「打字 → 合成 WAV」，对话那一段 upstream 根本没提供（见 §12 事故 N 注）。
**本项目扩展的三个接口（2026-12-18 19:3x）**：

| 接口 | 作用 | 实现要点 |
|---|---|---|
| `POST /api/chat` | 整段模式：识别 → 应答 → 一次性合成 | 语气可选；返回 wav 路径 |
| `POST /api/chat/stream` | **流式模式**：对方音频以 float32 PCM 逐块吐出 | 响应头带 `X-Transcript` / `X-Reply` / `X-Sample-Rate` / `X-Partner-File`；body 是原始 PCM |
| `POST /api/speak` | 把一句话合成并**缓存**，供「▶ 回放」按钮调用 | 文件名 `chat_<sha1(文字 音色 语气)>.wav`；同参二次调用直接命中缓存 |

**流式的关键实现**：`engine.stream()` 必须在 MLX 线程里跑（线程亲和性），而 socket 写要在 HTTP 线程 —— 故用 `ThreadPoolExecutor(max_workers=1)` + `queue.Queue` 把音频块从模型线程搬到 HTTP 线程；浏览器端用 Web Audio API 的 `createBufferSource` 按块排队，首声即到。

**两侧音色**：对方默认 `caramel-2-female`，我方默认 `caramel-2-male`；我方台词由 `/api/speak` 单独合成，所以「你说的话」也能用指定嗓子回放。

**语速（2026-12-19 09:4x）**：**上游没有任何 speed/rate 参数** —— `--schedule` 是 flow-matching 引导窗口，`--steps` 是生成快慢，都不是语速；模型词速约 206 WPM 是固有属性。页面加的「语速」滑块（0.70×–1.40×）作用在**播放层**：回放走 `Audio.playbackRate`，流式走 `AudioBufferSourceNode.playbackRate`，两者都可在播放中被实时改写（音调不变，等价 ffmpeg `atempo`）。

**实测（2026-12-18 19:2x–19:3x）**：流式 TTFB **0.73 s**（含一次失败的 LLM 调用）/ 总 2.79 s / 音频 5.44 s；端到端（备用源应答）TTFB **2.60 s** / 总 4.48 s / 音频 4.80 s；`engine.stream()` 首声 **0.13 s**（冷 0.38 s），2.24 s 音频 0.82 s 生成完（比实时快）。

### 6.4 播放

    afplay generations/01_female_normal.wav

---

## 7. 文件清单（我创建 / 产生的东西，全部登记）

> **本清单只登记 `local/` 下的自有资产。** 仓库根的上游文件（`caramel.py`、`web.py`、`README.md` 等）不是我们造的，不登记、不修改。
> 运行时产物（`weights/`、`.venv/`、`generations/`）留在仓库根，因为 upstream 的 `caramel.py` 与 README 就是按这个约定找它们的。

### 7.1 源码级（**长期资产，不可删**）

| 路径 | 类型 | 用途 | 删除条件 |
|---|---|---|---|
| local/docs/OPERATIONS.md | 文档 | 本档案 v2，唯一真源 | 无（项目退役时整体删） |
| local/README.md | 文档 | **`local/` 目录边界说明**（这个目录是什么、为什么放在这里、怎么扩展） | 无 |
| local/scripts/bootstrap.sh | 脚本 | 一键重建全环境 | 无 |
| local/scripts/fetch-weights.sh | 脚本 | aria2c 16 并发下载权重 | 无 |
| local/scripts/update-manifest.sh | 脚本 | 从 HF API 程序化生成校验清单 | 无 |
| local/scripts/verify-weights.sh | 脚本 | 按清单校验 5 个权重文件 | 无 |
| local/scripts/smoke-test.sh | 脚本 | 合成冒烟测试 + ffmpeg 拼接 | 无 |
| local/scripts/weights-manifest.tsv | 数据 | 校验清单真源（自动生成） | 无（上游模型更新时由脚本重生成） |
| local/scripts/voice-loop.py | 脚本 | 实时语音对话循环（英语训练用） | 无 |
| local/scripts/asr.sh | 脚本 | 单句语音转文字 | 无 |
| local/scripts/chat_web.py | 脚本 | **网页对话台**（继承 upstream web.py 的 Handler 注入对话面板，不改 upstream 任何文件） | 无 |
| local/scripts/token-stats.py | 脚本 | 会话 token 统计（口径写在文件头，保证档案里的数字可复现） | 无 |
| local/scripts/llm_client.py | 脚本 | 多 provider × 多协议的 LLM 客户端（**读 Pi / Hermes / 项目三份注册表**；anthropic_messages / chat_completions / openai_responses 三种协议；LiteLLM 可选后端） | 无 |
| local/config/llm.json | 配置 | **可编辑的大模型配置**（provider / 模型 / 协议 / 兜底链 / key 变量名） | 无（换 provider 就改这个文件） |
| local/scripts/pi_ai_bridge.mjs | 脚本 | **Pi 侧车**（Node）：import Pi 自带的 pi-ai，把 Pi 的 provider/模型/认证变成 NDJSON 流 | 无（Pi 不在时自动不启用） |
| generations/caramel-2-female_20261218_181811.wav | 证据 | upstream `/api/generate` 路径可用（2.88 s 音频 / 2.36 s 合成） | 可重跑 API 复现则可删 |
| generations/caramel-2-female_20261218_181824.wav | 证据 | 文字模式对话路径（5.28 s 应答） | 同上 |
| generations/caramel-2-female_20261218_181840.wav | 证据 | 语音模式全链路 ASR→LLM→TTS（7.04 s 应答） | 同上 |
| generations/chat_web_page.png | 证据 | 对话台与合成台同页的界面实况截图 | 无 |
| local/docs/MANUAL.md | 文档 | **面向人的使用手册**（启动/使用/实时对话/故障排查） | 无 |
| local/docs/RETRO.md | 文档 | 本次搭建复盘（16 个坑 → 根因 → 防线 → 教训） | 无 |
| local/docs/RETRO-2026-12-18-session.md | 文档 | **会话级复盘**（问题与过程 / token 效率实测 / 人类注意力门槛设计 / 知识复利与环境净化） | 无 |

> **已纳入版本管理（2026-12-18 18:1x）**：分支 **`onepisya-dev-fork`**（主公的个人开发分支）。
> 远端 `origin` = `https://github.com/onepisYa/caramel-2.git`（主公自己的 fork，保留 GitHub fork 关系；**可见性 PUBLIC** —— GitHub 不允许把公开仓库的 fork 设为私有，所以「fork」即「公开」；若主公要私人笔记不外露，需改走「独立私有仓库 + upstream 手动 fetch」路线）
> 远端 `upstream` = `https://github.com/naklecha/caramel-2.git`（原作者）。
> `main` 保持与 upstream 一致（`f44268e`），个人资产全部在 `onepisya-dev-fork` 上。
> 追作者更新：`git fetch upstream && git rebase upstream/main`。

### 7.2 运行时产物（上游 .gitignore 已忽略，可随时重建/删除）

| 路径 | 体量 | 用途 | 删除条件 |
|---|---|---|---|
| .venv/ | ~400 MB | Python 环境（22 包 == requirements.txt） | 随时；local/scripts/bootstrap.sh 可一键重建 |
| weights/ | 2.39 GB | 模型权重（5 文件全部校验通过） | 磁盘紧张即删；local/scripts/fetch-weights.sh 可重下 |
| generations/01_female_normal.wav | 645 KB | 冒烟样本：女声 normal，4.48s | 随时 |
| generations/02_male_happy.wav | 415 KB | 冒烟样本：男声 happy，2.88s | 随时 |
| generations/03_female_excited.wav | 277 KB | 冒烟样本：女声 excited，1.92s | 随时 |
| generations/demo_join.wav | 1.3 MB | ffmpeg 三段拼接演示，9.28s | 随时 |

### 7.3 系统级改动（外部资产）

| 改动 | 状态 | 回滚方式 |
|---|---|---|
| brew install aria2（aria2 1.37.0） | 已装 | brew uninstall aria2（仅当确认不再用并发下载） |
| mihomo 代理配置 | **未改动** | — |
| uv 缓存中的 whisper / torch（ASR 复核用，uvx 临时环境） | 已缓存于 ~/.cache | uv cache clean（可选） |
| `~/.hermes/scripts/verifiers/oneoff-2026-12-19/`（验收探针 10 个：sse-model-pick-probe.py / sse-turn-probe.py / sse-turn-probe2.py / sse-audio-continuity.py / browser-turn-probe.mjs / browser-reset-probe.mjs / cdp-eval.mjs / wer-check.py / wer-check2.py / merge-check.py） | 已落盘 | 模型选择器 + 长度策略退役时整目录删（README 里已写删除条件） |
| `~/.hermes/logs/caramel-7860.log` + `.pid`（7860 服务日志与 PID） | 运行中 | 随服务停；服务不占端口时可直接删 |
| 无头 Chrome 验收实例（`--remote-debugging-port=9333` + 独立 user-data-dir） | 用完即停 | 杀进程 + 删 `~/.hermes/logs/chrome-cdp-9333` |

### 7.4 会话结束时的环境回收（2026-12-18 17:0x）

回收 28 项 / 4.2 KB：项目内 2 个 __pycache__；/tmp 13 个临时文件；/tmp 3 个临时目录；
系统临时目录 10 个 caramel_voice_* / caramel_probe_* 目录；Hermes 侧 2 个过渡脚本（下载结束后才删）。

保留并说明：weights/ 2.2G（模型本体）、.venv/ 320M（与 requirements.txt 一致）、generations/ 6.0M（样音+真人对话录音）、
~/.cache/whisper/tiny.en.pt 72M（ASR 模型）、~/.cache/uv 2.7G（含 openai-whisper 环境，**有条件保留**：
uv cache clean 可回收，但下次 ASR 需重装）、brew aria2（并发下载器，不用时 brew uninstall）。

他人会话遗留（如 /tmp 里 2026-12-05～18 的数百个文件）**不动** —— 回收只限本次自造物。

**第三轮回收（2026-12-18 18:3x，第二轮复盘期间产生）**：再删 7 项 / 150 KB ——
`__pycache__/`（项目根，2 个 .pyc，96 K）、`local/scripts/__pycache__/`（2 个 .pyc，48 K）、`generations/.DS_Store`（6,148 B）。
三轮合计回收 **42 项 / 约 178 KB**。**未动**：`/private/tmp` 下 `com.sangfor.ca.*`、`copilot-*.tmp`、`hermes_rpc_*.sock`、`wiki-split`（均非本会话自造物）。

**第二轮回收（2026-12-18 17:3x，hindsight 复盘期间产生）**：再删 7 项 / 23.9 KB ——
`/tmp/reflect1.json`(114B)、`/tmp/reflect2.json`(114B)、`/tmp/reflect_payload.json`(859B)、`/tmp/reflect_payload2.json`(128B)、
`/tmp/reflect_threshold.txt`(20381B)、`/tmp/retain2.txt`(1272B)、`/tmp/retain4.txt`(1051B)。
两轮合计回收 **35 项 / 28.1 KB**。

**记忆库最终状态（bank hermes）**：写入 **4 条 fact**（`cli_put_20261218_170329` 项目落点与运行方式 / `_170358` 实时链路 4 坑配方 /
`_170536` 下载与校验 7 坑 / `_171732` hindsight 可用边界）；**未清库、未开第二库**（技能禁忌）。
`recall` / `retain` / `bank stats` / `health` 均正常；**`reflect` 不可用** —— 服务端 300 秒硬超时，根因是 bank 体量
（237,905 节点 / 7,062,395 links）。复盘改由 agent 自写落盘于 `local/docs/RETRO-2026-12-18-session.md`（未作为 fact 入库）。

### 7.5 过渡件 —— **已全部清理（2026-12-18 16:2x）**

| 路径 | 处置 |
|---|---|
| ~/.hermes/scripts/fetch-hf-weights.sh | **已删除**（下载进程结束后删除，避免 bash 惰性读脚本中断循环） |
| ~/.hermes/scripts/verifiers/verify-caramel2-weights.sh | **已删除**（功能迁入项目内 local/scripts/verify-weights.sh） |
| ~/Projects/caramel-2/weights/.cache | **已删除**（hf CLI 残留缓存） |

---

## 8. 长期维护规则

1. **新增即登记**：任何新增脚本 / 文档 / 配置，必须在 §7 文件清单补一行（用途 + 删除条件）。只增不登记的资产会腐烂。
2. **哈希禁手抄**：任何 sha256 / 指纹一律用 `local/scripts/update-manifest.sh` 从 HF API 程序化生成（事故 A 的根治，见 §2.4）。
3. **校验必须是机器对机器**：肉眼比对哈希等于没比对。改动校验逻辑后必须用已知坏样本反测（确认能 FAIL）。
4. **权重版本绑定**：§5.1 清单是权重真源。上游模型更新时跑 `local/scripts/update-manifest.sh` 重生成，再跑 `local/scripts/verify-weights.sh`。
5. **不改上游源码**：caramel.py / web.py 保持与 upstream 一致以便 diff 与 pull。真要改，先在本档案登记改动意图与补丁位置。
6. **重建优先**：换机 / 环境损坏 → 跑 `local/scripts/bootstrap.sh`，不要手工重装。
7. **外网走代理**：本机所有 HF / PyPI 操作必须显式带 127.0.0.1:7890 环境变量（bootstrap.sh 已内置）。
8. **进度读数用非零字节法**（§4.4），不要用 du / ls 判断下载进度。
9. **变量引用一律加花括号**：`${var}` 而非 `$var`，尤其当变量名后面紧跟中文/全角标点时 —— bash 在 UTF-8 locale 下会把全角字符吞进变量名（事故 B，见 §2.5）。
10. **闭环**：发现即处理，不留「已知但先放着」的问题；待清理项在条件满足时立刻删。
11. **证据可复现**：对外报告的任何「已完成」都要能用 local/scripts/verify-weights.sh + local/scripts/smoke-test.sh 物理复现。
12. **恢复路径必须端到端跑过一次**：写完 bootstrap.sh 不等于它能用 —— 必须真的执行一次并看到退出码 0（事故 H 就是这么抓到的）。
13. **子进程环境要清干净**：aria2 会读 curl 风格的 all_proxy 环境变量，本机的 socks5:// 协议会让它抛错（事故 G），故在脚本内 unset。
15. **应答大脑必须有兜底源**：单一 LLM 端点会限流（事故 O）。`llm_reply` 应从 `~/.hermes/config.yaml` 收集所有「能拿到 key」的 provider，主源优先、失败自动换源；并且**任何失败都要抛干净错误，绝不能把错误文本当台词合成出来**。
16. **协议适配要覆盖两种线**（事故 P / Q）：只支持一种协议等于「假可配置」 —— 别人换个 provider 就接不上。
    应答脑必须同时认 Anthropic 风格（`content_block_delta`）与 OpenAI 风格（`choices[0].delta.content`），
    SSE 请求体必须显式带 `stream: true`；增量流与最终值的契约写死（`final == 全部 delta 拼接`）。
    配置要**项目内可编辑**（`local/config/llm.json`），别人 clone 下来改一个文件就能用自己的 key，不用改代码、不用碰全局配置。
17. **配置源要合并，不要三选一**：本机有三份现成 provider 注册表（项目 `local/config/llm.json`、Pi 的 `~/.pi/agent/models.json`、
    Hermes 的 `~/.hermes/config.yaml`）—— 同一个 provider 名按优先级合并字段，缺的由别人补。
    别人的注册表**只读不写**；key 不进我们的仓库。
18. **重依赖要设成可选后端**：LiteLLM 这类重包不设为默认依赖（供应链 + 安装成本），改成 `backend: litellm` 的 import 保护式可选路径 —— 想要的人自己装，不想要的人零成本。
19. **能外包就别重写**：文本模型这块已有成熟实现（Pi 的 `pi-ai`，20+ provider、MIT 许可），
    我们的做法是**直接 import Pi 自己安装目录里那份**（零安装、零 npm），只在 Pi 缺席时退回自研适配器。
    判断口径：先问「现成实现能不能直接用」，再问「要不要做成可选路径」。
20. **模型目录归 Pi 管，我们只读；要覆盖就显式覆盖**（模型选择器）：
    目录来源 = Pi 的 `models.json` + 项目 `local/config/llm.json` **合并**，我们**不维护 Pi 的注册表**（用户想加模型自己改 Pi，刷新即见）。
    页面上按 provider 分组列出，**每个模型单独标引擎**（Pi引擎 = Pi 的 pi-ai 发的；原生 = 我们的适配器）—— 引擎是「逐模型」属性，不是「逐 provider」属性。
    用户在 UI 选中的 `provider|model` **只覆盖 provider + model**；`base_url` / key / 协议仍按该 provider 自己的配置走 ⇒ **Pi 用它那套、这边可以用另一套**，两边互不干扰。
    目录是**每次请求现取**的（不缓存）：用户刚改完 Pi 的配置，刷新页面就能用。
21. **前端产物必须过浏览器这一关**（事故 R）：凡是「代码嵌进字符串」的前端（JS 写在 Python 字符串里），
    交付前必须两件事：`node --check` 校验页内每段脚本的语法 + 用真实浏览器引擎跑一次交互（下拉被填充 / 点发送能拿到回复）。
    只用 curl 验后端**会整块漏掉前端**——本项目因此漏检过整整一轮（fb361b6 起面板全哑）。
22. **长度闸门要三道一起上**（依据是上游 README 的实测，不是拍脑袋）：
    ① **提示词里写死上限**（"at most N words, at most 2 sentences, plain text only"）—— 让模型一开始就别写长；
    ② **回复后校验并按句边界截断**（绝不切半词），把词数/上限/是否截断**回显给用户**；
    ③ **合成按 1–3 句切块**（upstream 原话："one to three sentences long"、"split long text into shorter pieces"）。
    另外两条配套：**预算满了就停掉 LLM 生成**（否则干等，56.7 s → 5.3 s）；**合成前洗掉 markdown/emoji**（否则会念出 "asterisk"）。
    上限用环境变量可调（`CARAMEL_MAX_REPLY_WORDS` / `CARAMEL_MAX_TTS_WORDS`）。
23. **别用截断治长度，要用「提示词 + 分批 + 合成」三件套**（主公口径，2026-12-19）：
    · **提示词治本**：要求「≤N 词、一句话、**用日常简单词**」—— 越用大词越难念、越拖沓；事后砍掉半句话只会更糟。
    · **分批保质量**：超长**不丢内容**，切成 1–3 句 / ≤N 词一批分别合成（上游："split long text into shorter pieces"）。
    · **合成成一整句**：各批是模型**独立**的一次生成，分开播就是「一段段放」⇒ 必须把各批 PCM **首尾相接合成一个音轨**再播；
      网页侧实时播放本来就是同一条时间轴（实测流式采样点 = 合并文件采样点，差 0），终端侧要显式合并并**统一算一次增益**（否则段间音量跳变）。
    · **同一口气的几句要合成成一批**：逐句合成 = 多次起音 = 听着是拼的。做法是拿到第一句后等一个**合并窗口**
      （本机实测取 250 ms：常见句子到达间隔 0–0.1 s，真停顿会隔 1 s 以上），
      能并进同一批（≤3 句 / ≤28 词）就并，回复一结束立刻冲刷。代价：多句回复的首声晚约 0.3–0.5 s。
    · **保险丝**：批数要有上限（默认 8 批），超了才停，并明确告诉用户「已到段数上限」。
14. **优先扩展 upstream，不平行重造**：评估「上游是不是已经能做这事」要读到**端点级**（列它的路由与前端调用），不能只跑个冒烟测试就下结论。缺的那一段用**继承 + 注入**的方式补（如 `local/scripts/chat_web.py` 继承 `web.py` 的 Handler），这样上游的 UI、播放列表、主题与后续修复红利都能直接接上。

---

## 9. 已知限制（上游模型固有，非环境问题）

| 限制 | 数据 |
|---|---|
| 只支持英语 | 中文/其他语种无效 |
| 长回复错词率高 | 长回复 8.5% 错词率，占全部错误的 59% → 长文本必须切短 |
| 数字与字母错 | 约 10% 错 → 电话号码、验证码类内容必须人工复核 |
| 停顿长度不准 | 145 次实测只有 23 次落在 ±0.1s 内；需要准就换 --seed 多次 |
| 内存占用 | 最高约 5.3 GB |

---

## 10. 本次实测结果（2026-12-18 16:2x）

### 10.1 权重校验 —— PASS（退出码 0）

5 个文件字节数与校验和全部与 HF 官方清单一致（明细见 §5.2）。

### 10.2 合成冒烟 —— PASS（退出码 0）

| # | 音色 / 语气 | 文本 | 音频时长 | 合成耗时 | peak | rms |
|---|---|---|---|---|---|---|
| 1 | 女声 normal | "Hey, um... I'm Caramel. This is actually my voice." | 4.48 s | 7.78 s | 0.629 | 0.156 |
| 2 | 男声 happy | "Wait, hold on... you actually got the apartment?" | 2.88 s | 4.31 s | 0.856 | 0.168 |
| 3 | 女声 excited | "I can't believe you remembered." | 1.92 s | 3.10 s | 0.745 | 0.154 |

首次运行含模型加载 12.72 s（之后约 1.5x 实时）。ffmpeg 拼接产物 demo_join.wav = 9.28 s / 1336422 bytes。

### 10.4.1 实时语音对话实测（16:48–16:55，真人麦克风）

| 轮次 | 转写 | 识别 | 应答 | 首声 | 回答音频 |
|---|---|---|---|---|---|
| 1 | hello can you hear me / please introduce yourself | 2.1 s | 2.7 s | **0.29 s** | 7.36 s |
| 2 | Okay, I hear you. I heard, I heard of you. | 2.1 s | 2.3 s | **0.23 s** | 11.52 s |

自动切轮（--auto + silencedetect）可用；教练模式会自动纠错；回答音频 48kHz/mono/PCM_24，
rms 0.141 / p99 0.52 / 削波 0.04%。麦克风自动探测选中内置麦（-45.7 dBFS）并跳过 iPhone 死设备（-120 dBFS）。

### 10.4 文档化路径端到端复跑（16:3x）

| 路径 | 命令 | 结果 |
|---|---|---|
| 一键重建 | bash local/scripts/bootstrap.sh | **BOOTSTRAP OK，退出码 0**（工具链自检 → venv → 依赖已满足 → 权重按清单字节数判定 SKIP → 5/5 校验 PASS） |
| 权重校验 | bash local/scripts/verify-weights.sh | 5/5 PASS，退出码 0 |
| 合成冒烟 | bash local/scripts/smoke-test.sh | SMOKE PASS，退出码 0 |
| Web UI | .venv/bin/python web.py | **HTTP 200**，13424 bytes，日志 Loading Caramel-2... Ready in 0.31s，监听 http://127.0.0.1:7860（测完已停止） |

### 10.3 语音内容复核（ASR，whisper tiny.en，CPU FP32）

模型来源：OpenAI CDN 直链，**用本项目 §4 的并发招数拉取**（单连接 75 KB/s → aria2c -x16 后 840 KiB/s，72 MB 用 90 秒）。
模型缓存于 ~/.cache/whisper/tiny.en.pt（不入本项目，非持久资产）。

| 原文 | ASR 转写 | 判定 |
|---|---|---|
| Hey, um... I'm Caramel. This is actually my voice. | Hey, I'm Caramel, this is actually my voice. | ✅ 逐词正确（填充词 um 被 ASR 漏掉，属 ASR 侧行为，非合成错误） |
| Wait, hold on... you actually got the apartment? | Wait, hold on, you actually got the apartment. | ✅ 逐词正确 |
| I can't believe you remembered. | Hey, I can't believe you remembered. | ✅ 词全对（前缀 Hey 为 whisper 在短片段上的幻听，非模型输出） |

**结论**：合成内容与原文一致，机器复核通过。

### 10.5 仍未验证的项（**未验证，不是已通过**）

- **音色自然度**：未做人工试听（需 afplay generations/*.wav 由人耳判断）。
- 长文本 / 中文 / 数字串场景未测；按上游说明中文无效、数字字母约 10% 错词率。

---

## 11. 待办

- [x] 权重下载完成 → local/scripts/verify-weights.sh 全量校验（5/5 PASS，退出码 0）
- [x] local/scripts/smoke-test.sh → 三句合成 + 音频属性断言 + ffmpeg 拼接（SMOKE PASS，退出码 0）
- [x] 清理 weights/.cache/ 与 Hermes 侧两个过渡脚本
- [x] 归档 v1 原文 → **19:0x 改为 git 历史保存，`.bak` 文件已删除**（备份旁挂文件属于「拉屎」）
- [x] 哈希清单改为程序化生成（根治事故 A）
- [x] 脚本全量排查变量名吞并隐患（根治事故 B）
- [x] ASR 复核语音内容（whisper tiny.en，3/3 逐词正确，见 §10.3）
- [x] 写面向人的使用手册（local/docs/MANUAL.md，8 章）
- [x] 写搭建复盘（local/docs/RETRO.md，16 个坑 → 根因 → 防线 → 教训）
- [x] 实现并验证实时语音对话循环（local/scripts/voice-loop.py，三种模式全通）
- [ ] 人工试听三段样本，确认音色自然度（afplay generations/*.wav）
- [ ] 若提速需求强：在 Clash Party 把「分流·AI编程」组切到更快节点后复测 §4 速率表

---

## 12. 事故与坑（索引）

| 编号 | 现象 | 根因 | 处置 | 详见 |
|---|---|---|---|---|
| A | 校验报 voices.safetensors 哈希不符，但肉眼一模一样 | 手抄 sha256 抄错 1 个字符（第 11 字节 a↔e） | 清单改为 API 程序化生成；归档 v1 | §2.4 / §5.1 |
| B | `src：unbound variable`，而 src 明确已赋值 | bash UTF-8 locale 下全角括号被吞进变量名 | 全部改用 `${var}`；脚本扫描排查 | §2.5 / §8 规则 9 |
| C | 冒烟断言全 FAIL，而音频其实正常 | 断言假设 16-bit，实测输出是 24-bit | 断言改用 soundfile 读 float，不假设位深 | §1.5 / §5.4 |
| D | 进度显示 34 MB/s，实际只有 1 MB/s | aria2 稀疏文件使 du/ls 读数失真 | 改用非零字节计数法测速 | §4.4 |
| E | hf download / hf_transfer 卡在 0 字节 | 本机代理下该下载路径不可用 | 改用 aria2c -x16 并发 | §4.2 / §4.3 |
| F | uv pip install 600s 超时 0 包 | 官方 PyPI 源握手极慢 | 换阿里云源，25s 装完 | §2.2 |
| G | aria2 抛 unrecognized proxy format | aria2 解析 curl 风格 all_proxy 环境变量，不认 socks5:// 协议 | 脚本内 unset all_proxy/ALL_PROXY，只用 --all-proxy | §8 规则 13 |
| H | bootstrap.sh 把 5 个文件名拼成一个字符串去下载 | 脚本里用 ${@:-默认列表} 导致多词被当成单个参数 | 改用 if [ "$#" -gt 0 ] 分支；并用清单字节数判断 SKIP | §8 规则 12 |
| I | 语音循环脚本一启动就打印 bye 退出 | ffmpeg 子进程继承管道 stdin 并读空 | 所有 ffmpeg 子进程 stdin=DEVNULL | local/docs/RETRO.md §1.C1 |
| J | 录音永远不结束（挂死） | -t 是输出选项；silenceremove 滤光后输出达不到时长，ffmpeg 一直读实时麦克风 | -t 移到输入侧（-i 之前） | local/docs/RETRO.md §1.C2 |
| K | 播放报 BrokenPipe | ffmpeg 9 里 ffplay 的 -ac 改名 -ch_layout，且默认要开视频窗口 | -ch_layout mono -nodisp -autoexit | local/docs/RETRO.md §1.C3 |
| L | 麦克风录出来全零 | macOS 同时暴露 iPhone 连续互通麦克风等死设备（-91 dB） | 启动时逐设备探测电平，自动选最响的 | local/docs/RETRO.md §1.C4 |
| M | 录到 5.9s 但转写为空 | 安静房间底噪约 -49 dBFS 与静音阈值 -45 dB 太贴近，说话一停就切轮 | 阈值/时长参数化（--silence），手册写清底噪关系 | local/docs/RETRO.md §1.D1 |
| O | 应答脑直接返回 429 限流错误串，甚至被当成台词念出来 | 共享的 `MINIMAX_CN_API_KEY` 触发限流；`llm_reply` 只认一个 provider 且把异常文本当回复 | 应答脑改为**多 provider 兜底**（主源失败自动切备用源，兜底源 token 预算放大到 1500）；失败时抛干净错误，**绝不合成错误串**；并从 `~/.hermes/.env` 补齐缺失的 key | §8 规则 15 |
| N | `import voice_loop` 报 ModuleNotFoundError | 文件名带连字符（`voice-loop.py`）不是合法 Python 模块名 | 用 `importlib.util.spec_from_file_location` 按路径加载，不改名（免得连带改既有文档与引用） | §6.3 |
| P | 应答主源报 `empty text`，但 curl 同端点完全正常 | SSE 请求体漏了 `"stream": true`，服务端返回整段 JSON，解析器只认 `data:` 行 | 请求体强制开流式；保留旧协议分支；换协议先写最小复现 | §2.6 |
| Q | 同一句话被合成两遍，音频时长翻倍 | `final` 文本被 strip 过，与累积的 delta 缓冲对不上 → 整段被当增量重发 | `final` 不 strip；补发只补真正的尾巴；契约写死 | §2.7 |
