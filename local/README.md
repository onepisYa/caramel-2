# local/ —— 本项目自己的东西

这个目录里的每一个文件都不是上游 `naklecha/caramel-2` 的，是本项目的自有产出。
放在这里是为了给上游留出干净的仓库根：`git pull` / 合并上游更新时，上游碰不到 `local/`，我们的文件也不会与之冲突。

## 里面有什么

| 路径 | 内容 |
|---|---|
| `local/docs/MANUAL.md` | 使用手册（给人看）：怎么跑、怎么用、故障排查 |
| `local/docs/OPERATIONS.md` | 维护手册（给维护者）：环境基线、脚本清单、校验协议、已知坑 |
| `local/scripts/` | 全部脚本（下载、校验、冒烟、语音对话、网页对话台、LLM 客户端） |
| `local/config/llm.json` | 可编辑的 LLM 配置（换大模型改这里，不用改代码） |

## 仓库根保留什么（上游的，不动）

`caramel.py`、`web.py`、`README.md`、`LICENSE`、`NOTICE`、`cover.png`、`requirements.txt` —— 全部保持与 upstream 一致。
运行时产物 `weights/`、`.venv/`、`generations/` 也留在仓库根，因为上游的 `caramel.py` 与 README 就是按这个约定找它们的。

## 规矩

1. **上游文件一律不改**。要扩展上游就继承它的类或导入它的模块（如 `local/scripts/chat_web.py` 继承 `web.py` 的 `Handler`）。
2. **不写 `.bak` / 备份旁挂文件**，历史版本交给 git。
3. **新增即登记**：新脚本 / 文档必须在 `local/docs/OPERATIONS.md` 的文件清单里补一行（用途 + 删除条件）。
4. **脚本路径自推导**：用 `SCRIPT_DIR`（bash：`${BASH_SOURCE[0]}`；python：`Path(__file__).resolve().parent`）定位自己，不写死相对深度。
5. **不在上游目录留运行残留**：脚本已设 `sys.dont_write_bytecode = True`，导入上游模块时不在仓库根生成 `__pycache__`。
6. **注释分级**（参考 xAI Grok Bot 的 Dune 口径）：只写代码表达不了的东西 —— 契约、陷阱、不可直读的约束。
   复述代码、解释历史、记录流水账的注释一律不写；能变成断言或 lint 规则的，优先变成规则。
7. **面向删除编程**：新增代码要易于删除 —— 单一职责、无隐藏耦合、依赖显式；删掉它不该弄坏别的功能。

## 常用入口

```bash
bash local/scripts/verify-weights.sh     # 权重校验
bash local/scripts/smoke-test.sh         # 合成冒烟
bash local/scripts/bootstrap.sh          # 一键重建环境
.venv/bin/python local/scripts/chat_web.py       # 网页对话台 http://127.0.0.1:7860
.venv/bin/python local/scripts/voice-loop.py     # 终端实时语音对话
.venv/bin/python local/scripts/llm_client.py --probe   # 看当前用的是哪个大模型（不泄露 key）
node local/scripts/pi_ai_bridge.mjs --check              # 探测 Pi 的 pi-ai 是否可用
.venv/bin/python local/scripts/turn_log.py --tail 20    # 试用调试日志（最近 20 轮）
```

## 换文本模型（对话台）

页面控件行有「文本模型」下拉，不用改配置就能换应答脑。目录 = `local/config/llm.json` 与可选的外部注册表合并；
每项标出引擎（`Pi引擎` = 由 Pi 自带的 pi-ai 发出 / `原生` = 本项目适配器），★ = 当前默认。
在 UI 选中的 `provider|model` **只覆盖 provider + model**，`base_url` / key / 协议仍按该 provider 自己的配置走。

## 回复长度：提示词治本 + 分批保质量 + 合成成一整句

上游实测 long replies 错词率 8.5%、short exchanges 2.1%，且长回复占全部错误的 59%，作者处方是「split long text into shorter pieces」。
因此：**提示词**要求「≤20 词、一句话、用日常简单词」；超长**不截断**，切成 1–3 句 / ≤28 词一批分别合成；
各批 PCM 再首尾相接合成一个连续音轨再播（听起来才像一整句话）。
markdown / emoji 洗掉再念。参数：`CARAMEL_MAX_REPLY_WORDS` / `CARAMEL_MAX_TTS_WORDS` / `CARAMEL_MAX_TTS_BATCHES`。

详细用法见 `local/docs/MANUAL.md`；维护方式见 `local/docs/OPERATIONS.md`。
