# Caramel-2 本地维护手册（OPERATIONS）

> 面向维护者：**怎么把环境跑起来、怎么验证它是对的、哪些坑已经踩过**。
> 过程记录、版本演进、实测流水账一律不进本文件 —— git 历史就是那些东西的真源。
> 面向使用者的内容在 `local/docs/MANUAL.md`。

---

## 1. 环境基线

| 项 | 要求 |
|---|---|
| 系统 | macOS + Apple Silicon（MLX 依赖 Metal） |
| Python | 3.12（venv 建在 `.venv/`） |
| 必备工具 | `uv`（建 venv / 装依赖）、`ffmpeg`（录音与拼接）、`aria2c`（并发下权重） |
| 磁盘 | 权重约 2.4 GB + venv 约 400 MB |

venv 与上游 `requirements.txt` 保持一致（7 个直接依赖）；其余是它们的传递依赖。
**不要往 venv 里手动装包** —— 换机统一跑 `bootstrap.sh` 重建。

### 1.1 网络相关（默认直连，需要时按需传参）

| 变量 | 作用 | 默认 |
|---|---|---|
| `PIP_INDEX` | PyPI 源 | 官方 `https://pypi.org/simple` |
| `HF_PROXY` | 权重下载走哪个代理 | 空（直连） |
| `HF_CONN` | aria2c 并发连接数 | 16 |
| `HF_REPO` | 权重仓库 | `naklecha/caramel-2` |

例（按你的网络环境填）：`PIP_INDEX=https://<你的镜像>/simple HF_PROXY=http://<你的代理>:7890 bash local/scripts/bootstrap.sh`。

### 1.2 模型输出规格（实测，不是抄来的）

| 项 | 值 |
|---|---|
| 采样率 / 声道 | 48000 Hz / 单声道 |
| 位深 | **PCM_24**（上游 README 未说明，实测结论；断言按此写） |
| 响度 | **-16 LUFS**（上游 `_master_audio` 的目标值） |
| 音色 | `caramel-2-female`、`caramel-2-male` |
| 语气 | `normal` `thinking` `happy` `excited` `serious` `shout` |

### 1.3 响度：流式路径必须自己补母带

上游 `generate()` 走 `_master_audio()`：72 Hz 高通 + 2.7 kHz 存在感提升 + Opus 往返 + 归一到 **-16 LUFS**。
但 `engine.stream()` / `_patches()` **完全绕过母带** —— 实测同一句话：

| 路径 | LUFS |
|---|---|
| `generate()`（有母带） | **-16.05** |
| `stream()`（无母带） | **-30.60** |

差 14.5 dB，听起来就是「悄悄话」。本项目的流式路径（网页对话台、终端循环）都经 `voice_loop.master_stream()`
补上等价母带；**上游文件零改动**。

凡是新增合成路径，都要确认它过了 `master_stream()` —— 漏了就会出现「同一段文字有时大有时小」。

---

## 2. 脚本清单

| 脚本 | 作用 |
|---|---|
| `local/scripts/bootstrap.sh` | 一键重建环境：工具链自检 → venv → 依赖 → 权重 → 校验 |
| `local/scripts/fetch-weights.sh` | 并发下载权重（aria2c，断点续传） |
| `local/scripts/update-manifest.sh` | 从 HF API 重新生成权重校验清单 |
| `local/scripts/verify-weights.sh` | 按清单校验权重（字节数 + 校验和） |
| `local/scripts/smoke-test.sh` | 合成三句 → 校验音频属性 → ffmpeg 拼接 |
| `local/scripts/weights-manifest.tsv` | 校验清单真源（由上条脚本生成，勿手改） |
| `local/scripts/voice-loop.py` | 终端实时语音对话循环 |
| `local/scripts/chat_web.py` | 网页对话台（继承上游 `web.py` 的 Handler） |
| `local/scripts/llm_client.py` | 多 provider × 多协议 LLM 客户端 |
| `local/scripts/pi_ai_bridge.mjs` | Node 侧车：直接 import Pi 自带的 pi-ai |
| `local/scripts/asr.sh` | 单句语音转文字 |
| `local/config/llm.json` | 可编辑的 LLM 配置 |

---

## 3. 校验与证据协议

### 3.1 权重校验

清单真源 = `local/scripts/weights-manifest.tsv`，由 `update-manifest.sh` 从 HF API **程序化生成**。
哈希一律不手抄（见 §5 已知坑第一行）。

证据行格式：

```
VERIFY <绝对路径> sha256=<16> PASS|FAIL | <契约摘要>
```

退出码 0 = 全过；非 0 = 有文件缺失、字节数不符或校验和不符。
大文件（3 个 LFS 文件）用 sha256，小文件（2 个非 LFS）用 git blob sha1 —— `git hash-object` 的输出与 HF API 的 `blobId` 相等，第三方可独立验证。

### 3.2 合成冒烟断言

| 断言 | 阈值 |
|---|---|
| 采样率 | == 48000 |
| 声道 | == 1 |
| 编码 | PCM_24 |
| 峰值 | > 0.01 |
| RMS | > 0.001 |
| 时长 | > 0.5 s |

峰值与响度一律用 soundfile 读成 float 再算，**不做位深假设**（初版按 16-bit 解析导致假失败）。

### 3.3 自检三连

```bash
bash local/scripts/verify-weights.sh   # 权重完整性
bash local/scripts/smoke-test.sh       # 三句合成 + 音频属性断言
bash local/scripts/bootstrap.sh        # 全套重建（最慢但最彻底）
```

三个都退出码 0 才算环境健康。

### 3.4 试用调试日志

对话台与终端循环的每一轮都会往 `local/debug/turns-YYYY-MM-DD.jsonl` 追加一条记录：
谁在答、首字多快、回复多长、合成几批、音频峰值/RMS/LUFS。

```bash
.venv/bin/python local/scripts/turn_log.py --tail 20   # 看最近 20 条
```

`local/debug/` 已被 `local/.gitignore` 排除，不会进版本库。关闭：`export CARAMEL_DEBUG=0`。
反馈「声音小」「语气怪」这类主观问题时，先看日志 —— 里面是可直接复核的数字。

---

## 4. LLM 应答脑配置

配置源按此顺序合并，**后面的覆盖前面的**（同名字段）：

1. 外部 provider 注册表（可选；路径用 `CARAMEL_LLM_CONFIG` 覆盖，JSON / YAML 都认）
2. Pi 的 provider 注册表（可选；路径用 `CARAMEL_PI_DIR` 覆盖）
3. `local/config/llm.json`（项目内可编辑）
4. 命令行覆盖（`--llm-provider` / `--llm-model` / …）
5. 内置预设

第 1、2 项**都是可选的**：没装对应工具时自动跳过，不影响第 3 项工作。
环境变量只提供 key（`key_env` 指定变量名，或按惯用名兜底），本身不创建 provider。
key 永远只从环境变量取，代码与 git 里没有密钥字面量。

外部 `.env` 文件用 `CARAMEL_LLM_ENV` 指定路径；不设时依次探测 `~/.config/caramel/llm.env`、
`~/.hermes/.env`（存在即加载，只补缺失的变量，不覆盖已有值）。

协议由 `api_mode` 决定：`anthropic_messages`（`x-api-key` + `/v1/messages`）、`chat_completions`（Bearer + `/chat/completions`）、`openai_responses`（Bearer + `/responses`）。
正文按字段形状自动判别，`api_mode` 填错也能跑。

`backend` 可选 `litellm`（装了才用）。provider 来自 Pi 且该模型在 Pi 目录里时自动走 Pi 自带的 pi-ai 引擎，
key / URL / 协议 / 重试全外包给 Pi。

---

## 5. 已知坑（机制，不是流水账）

每条只留**机制与防线**，事故时间线在 git 历史里。

| 现象 | 机制 | 防线 |
|---|---|---|
| 权重校验报哈希不符，但肉眼看着一样 | 哈希被手工转录，差一个字符肉眼不可见 | 清单由 API 程序化生成，禁止手抄 |
| `var：unbound variable`，而变量确已赋值 | bash 在 UTF-8 locale 下把全角标点吞进变量名 | 变量引用一律写 `${var}` |
| 冒烟断言全 FAIL，音频其实正常 | 断言假设 16-bit，实测输出是 24-bit | 用 soundfile 读 float，不假设位深 |
| 下载进度读数与真实进度不符 | aria2 分片写入产生稀疏文件，`ls` / `du` 读数失真 | 测速只数非零字节 |
| 依赖安装长时间无进展 | 源握手慢 | `PIP_INDEX` 换成更近的镜像 |
| aria2 抛 unrecognized proxy format | aria2 只认 `--all-proxy`，不认环境里的 socks 形式 `all_proxy` | 脚本内 `unset all_proxy` |
| 恢复脚本把多个文件名当成一个参数 | 用 `${@:-默认列表}` 展开多词参数 | 显式分支判断参数个数 |
| 语音脚本一启动就退出 | ffmpeg 子进程继承管道并读空 stdin | 所有 ffmpeg 子进程 `stdin=DEVNULL` |
| 录音永远不结束 | `-t` 放输出侧时声音被滤空，输出达不到时长上限 | `-t` 放输入侧（`-i` 之前） |
| 播放报 BrokenPipe | ffplay 的 `-ac` 已改名 `-ch_layout`，且默认开视频窗口 | `-ch_layout mono -nodisp -autoexit` |
| 麦克风录出来全零 | macOS 常同时暴露已失效的连续互通设备 | 启动时逐设备探测电平，选最响的 |
| 录到了但转写为空 | 底噪与静音阈值太贴近，说话一停就切轮 | 阈值/时长参数化（`--silence`） |
| `import voice_loop` 报 ModuleNotFoundError | 文件名带连字符不是合法模块名 | 用 `importlib.util.spec_from_file_location` 按路径加载 |
| 应答脑把 429 错误串当台词念出来 | 单源无兜底，异常文本被当回复 | 多源兜底；失败抛干净错误，**绝不合成错误串** |
| 应答源报 empty text，但 curl 同端点正常 | SSE 请求体漏了 `stream: true`，服务端返回整段 JSON 而解析器只认 `data:` 行 | 请求体强制开流式；换协议先写最小复现 |
| 同一句话被合成两遍 | `final` 文本被 strip 过，与累积的 delta 对不上 | 契约写死：`final` == 全部 delta 拼接，只补真正的尾巴 |
| 页面按钮全部无反应，但 curl 全绿 | 嵌在 Python 字符串里的 JS 被 Python 先吃掉转义，整段脚本语法错误 | 面板用 raw 字符串；交付前过 `node --check` + 真实浏览器跑一次交互 |
| 合成报 Input text cannot be empty | 洗 markdown/emoji 后句子变成空串仍送进引擎 | 洗完是空则跳过；引擎侧再加空块守卫 |
| 多轮对话报 `content.flatMap is not a function` | 外包运行时的类型契约：assistant 消息 content 必须是块数组 | 侧车构造 context 时按其类型契约转换 |

---

## 6. 长期维护规则

1. **上游文件零改动**：保持与 upstream 一致以便 diff 与 pull。要扩展就继承或导入，别改。
2. **新增即登记**：新脚本 / 文档要在 §8 文件清单补一行，写清用途与删除条件。只增不登记的资产库必然腐烂。
3. **校验必须机器对机器**：肉眼比对哈希等于没比对。改完校验逻辑要用已知坏样本反测，确认能 FAIL。
4. **证据可复现**：对外说「已完成」必须能用 `verify-weights.sh` + `smoke-test.sh` 物理复现。
5. **恢复路径要端到端跑过一次**：写完 `bootstrap.sh` 不等于它能用 —— 必须真的执行一次并看到退出码 0。
6. **面向删除编程**：新增代码单一职责、无隐藏耦合、依赖显式；删掉它不该弄坏别的功能。
7. **注释分级**（参考 xAI Grok Bot 的 Dune 口径）：只写代码表达不了的东西 —— 契约、陷阱、不可直读的约束。
   复述代码、解释历史、记录流水账的注释不写；能变成断言或 lint 规则的优先变成规则。理由：agent 会照抄已有注释，
   一条临时 workaround 注释会像杂草一样扩散成永久规则。
8. **发现即处理**：不留「已知但先放着」的问题。
9. **key 永不进仓库**：只写变量名，不写字面量。

---

## 7. 已知限制（上游模型固有）

| 限制 | 数据 |
|---|---|
| 只支持英语 | 中文无效 |
| 长回复错词率高 | long replies 8.5%、short exchanges 2.1%、scripted calls 1.5%；长回复占全部错误 59% |
| 数字与字母错 | 约 10% |
| 停顿长度不准 | 145 次实测只有 23 次落在 ±0.1 s 内 |
| 内存占用 | 最高约 5 GB |

上游给出的处方是「one to three sentences long」与「split long text into shorter pieces」——
本项目的长度策略（提示词写死上限 + 超长分批合成 + 各批合并成一个音轨）就是照这条执行。

---

## 8. 文件清单

只登记 `local/` 下的自有资产；仓库根的上游文件不是我们造的，不登记不修改。

| 路径 | 类型 | 用途 | 删除条件 |
|---|---|---|---|
| `local/README.md` | 文档 | `local/` 目录边界与入口 | 无 |
| `local/docs/MANUAL.md` | 文档 | 面向人的使用手册 | 无 |
| `local/docs/OPERATIONS.md` | 文档 | 本文件，维护手册 | 无 |
| `local/scripts/bootstrap.sh` | 脚本 | 一键重建环境 | 无 |
| `local/scripts/fetch-weights.sh` | 脚本 | 并发下载权重 | 无 |
| `local/scripts/update-manifest.sh` | 脚本 | 重新生成校验清单 | 无 |
| `local/scripts/verify-weights.sh` | 脚本 | 权重完整性校验 | 无 |
| `local/scripts/smoke-test.sh` | 脚本 | 合成冒烟测试 | 无 |
| `local/scripts/asr.sh` | 脚本 | 单句语音转文字 | 无 |
| `local/scripts/turn_log.py` | 脚本 | 试用调试日志（写 `local/debug/`，已 gitignore） | 无 |
| `local/scripts/voice-loop.py` | 脚本 | 终端实时语音对话 | 无 |
| `local/scripts/chat_web.py` | 脚本 | 网页对话台 | 无 |
| `local/scripts/llm_client.py` | 脚本 | 多 provider × 多协议客户端 | 无 |
| `local/scripts/pi_ai_bridge.mjs` | 脚本 | Pi 侧车（Pi 不在时自动不启用） | 无 |
| `local/config/llm.json` | 配置 | 可编辑的 LLM 配置 | 无 |
| `local/scripts/weights-manifest.tsv` | 数据 | 校验清单真源（自动生成） | 上游模型更新时由脚本重生成 |

运行时产物（`.venv/`、`weights/`、`generations/`）可随时重建，不进版本库。
