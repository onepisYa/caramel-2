# local/ —— 我们自己的东西

这个目录里的每一个文件都不是上游 `naklecha/caramel-2` 的，**是我们自己的产出**。
放在这里是为了给上游留出干净的仓库根：`git pull` / 合并上游更新时，上游永远碰不到 `local/`，我们的文件也不会与之冲突。

## 里面有什么

| 路径 | 内容 |
|---|---|
| `local/docs/` | 面向人的文档（手册、运维档案、复盘） |
| `local/scripts/` | 全部脚本（校验、下载、冒烟、语音对话、网页对话台、token 统计、多协议 LLM 客户端、Pi 侧车） |
| `local/config/` | **可编辑的运行配置**（`llm.json`：换大模型改这里，不用改代码） |

## 仓库根保留什么（上游的，不动）

`caramel.py`、`web.py`、`README.md`、`LICENSE`、`NOTICE`、`cover.png`、`requirements.txt` —— 全部保持与 upstream 一致。
运行时产物 `weights/`、`.venv/`、`generations/` 也留在仓库根，因为 upstream 的 `caramel.py` 与 README 就是按这个约定找它们的。

## 规矩

1. **上游文件一律不改**（`caramel.py` / `web.py` / `.gitignore` 等）。要扩展上游，就继承它的类或导入它的模块（如 `local/scripts/chat_web.py` 继承 `web.py` 的 `Handler`）。
2. **不写 `.bak` / 备份旁挂文件**。历史版本交给 git（分支 `onepisya-dev-fork`）。
3. **新增即登记**：新脚本/文档必须在 `local/docs/OPERATIONS.md` §7 文件清单里补一行（用途 + 删除条件）。
4. **脚本路径自推导**：所有脚本用 `SCRIPT_DIR`（bash：`${BASH_SOURCE[0]}`；python：`Path(__file__).resolve().parent`）定位自己，**不写死相对深度** —— 这样 `local/` 挪位置或再加一层都不用改代码。
5. **不在上游目录留运行残留**：脚本已设 `sys.dont_write_bytecode = True`，导入上游模块时**不在仓库根生成 `__pycache__`**；跑完脚本不要在仓库根堆临时文件。

## 常用入口

```bash
cd ~/Projects/caramel-2
bash local/scripts/verify-weights.sh     # 权重校验
bash local/scripts/smoke-test.sh         # 合成冒烟
bash local/scripts/bootstrap.sh          # 一键重建环境
.venv/bin/python local/scripts/chat_web.py       # 网页对话台 http://127.0.0.1:7860
.venv/bin/python local/scripts/voice-loop.py     # 终端实时语音对话
.venv/bin/python local/scripts/llm_client.py --probe   # 看当前用的是哪个大模型（不泄露 key）
node local/scripts/pi_ai_bridge.mjs --check              # 探测 Pi 的 pi-ai 是否可用
```

## 换文本模型（对话台）

页面控件行有 **「文本模型」下拉** —— 不用改配置就能换应答脑。目录 = **Pi 的 `~/.pi/agent/models.json`**（只读，我们不维护）
**合并** `local/config/llm.json`；每项标出引擎（`Pi引擎` = Pi 自带的 pi-ai 发的 / `原生` = 我们的适配器），★ = 当前默认。
在 UI 选中的 `provider|model` **只覆盖 provider + model**，`base_url`/key/协议仍按该 provider 自己的配置走 ⇒
**Pi 用它那套、这边可以用另一套**。

## 回复长度：提示词治本 + 分批保质量 + 合成成一整句

上游实测：**long replies 错词率 8.5%、short exchanges 2.1%**，且「Long replies cause 59% of all the mistakes」，
作者处方是「one to three sentences long … split long text into shorter pieces」。
所以：**提示词**要求「≤20 词、一句话、**用日常简单词**」；超长**不截断**，切成 **1–3 句 / ≤28 词一批**分别合成；
各批 PCM 再**首尾相接合成一个连续音轨**再播（听起来才像一整句话，而不是一段段放），增益统一算一次。
markdown/emoji 洗掉再念。参数：`CARAMEL_MAX_REPLY_WORDS` / `CARAMEL_MAX_TTS_WORDS` / `CARAMEL_MAX_TTS_BATCHES`。

详细用法见 `local/docs/MANUAL.md`；过程、事故与维护规则见 `local/docs/OPERATIONS.md`。