# Caramel-2 使用手册（给人看的）

> 写给第一次用这个模型的人。全程离线，模型跑在你自己的 Mac 上。
> 项目位置：`~/Projects/caramel-2`　｜　运维细节见 `local/docs/OPERATIONS.md`
> 本文所有数字都是本机实测（2026-12-18），不是抄来的。

---

## 0. 三分钟速览

Caramel-2 是一个 **1.1B 参数的英语语音合成模型**：你给它一段文字，它像真人一样念出来 —— 会笑、会停顿、会「呃……」。完全离线，不联网上传。

| 你想要 | 用这个 |
|---|---|
| 快速试听一句话 | `cd ~/Projects/caramel-2 && .venv/bin/python caramel.py "Hello there."` |
| 在网页上打字听效果 | `cd ~/Projects/caramel-2 && .venv/bin/python web.py` 然后开 http://127.0.0.1:7860 |
| 给自己的程序批量生成语音 | 用 Python 的 `CaramelEngine`（见 §1.3） |
| **对着麦克风练英语对话** | `cd ~/Projects/caramel-2 && .venv/bin/python local/scripts/voice-loop.py`（见 §3） |

**三件事先记住：**

1. **它只会说英语。** 中文念出来是乱的。
2. **句子要短。** 官方实测：短句错词率 1.5%，长句高达 8.5%（长句占了全部错误的 59%）。一句话说 1–3 句最好。
3. **数字和字母容易错**（约 10%）。电话号码、验证码一定要人工核对。

---

### 0.1 五分钟验收清单（照着做一遍，全绿就算装好了）

本机 2026-12-19 09:5x 实测通过。下面每一条的「预期」都是真实输出，不是估的。

#### 第 1 步 · 命令行体检（2 分钟，退出码全是 0）

```bash
cd ~/Projects/caramel-2

bash local/scripts/verify-weights.sh; echo "EXIT=$?"   # 权重完整性
bash local/scripts/smoke-test.sh;     echo "EXIT=$?"   # 三句真合成
bash local/scripts/asr.sh generations/01_female_normal.wav   # 转写能力
```

| 命令 | 预期输出 | 不对时看 |
|---|---|---|
| `verify-weights.sh` | 5 行 `VERIFY ... PASS`，最后 `EXIT=0` | 有 FAIL ⇒ 重跑 `fetch-weights.sh` |
| `smoke-test.sh` | 若干 `PASS generations/... sr=48000 ch=1 ...` + `SMOKE PASS` + `demo_join.wav OK` + `EXIT=0` | 报 `mlx` 缺失 ⇒ `bootstrap.sh` |
| `asr.sh` | 一行英文句子（本机实测：`Hey, I'm Caramel, this is actually my voice.`） | 报错 ⇒ 看 §4 表格 |

想连环境一起重建（最彻底、最慢）：`bash local/scripts/bootstrap.sh` → 末行 `BOOTSTRAP OK`。

#### 第 2 步 · 网页对话台（1 分钟起手，3 分钟玩明白）

```bash
cd ~/Projects/caramel-2
.venv/bin/python local/scripts/chat_web.py          # 端口被占就加 --port 7870
```

浏览器打开 **http://127.0.0.1:7860**。页面**上半部分是对话台**、下半部分是上游原版合成台（两边都能用）。

按这个顺序点一遍，每一步都有可观察的信号：

| # | 做什么 | 预期现象 | 本机实测 |
|---|---|---|---|
| 1 | 打字框输入 `Um, that sounds fun. <p:300>`，按 Enter | 对方（女声）**边生成边出声**，字幕一行行长出来 | 端到端首声 **2.1–2.5 s**（LLM 出字约 1.9 s + 合成 0.25 s） |
| 2 | 点「🎲 换一稿」 | 同一句换一个 seed 重合成，**语气/停顿变样** | 文件落 `generations/chat_<hash>.wav` |
| 3 | 点**对方**那句话旁的「▶ 回放」 | 播**女声**（caramel-2-female） | 生成的音频秒出 |
| 4 | 点**你**说过的话旁的「▶ 回放」 | 播**男声**（caramel-2-male） | 同（文字,音色,语气,seed）只合成一次，之后秒回 |
| 5 | 拖「语速」滑块到 0.8× / 1.3× | **正在播的声音**当场变速，音调不变 | 0.70×–1.40× 实时生效 |
| 6 | 点「● 录音」→ 说话 → 点「■ 停止」 | 自动识别 → 自动应答 → 自动出声 | 一轮约 11 s（ASR + 大脑 + 合成） |
| 7 | 选语气（如 happy），两种模式各试一次 | **两种模式语气都生效**（流式也能选） | 同种子同语气 = 同结果 |
| 8 | 播放中点「⏹ 停止播放」 | 声音**立刻停**，不再继续念 | 实时语音与回放都能停 |
| 9 | 连点两次「▶ 回放」 | **不会叠音**：第二次变暂停，再点继续 | 120 ms 内的重复点击直接忽略 |

命令行也能直接打这几个接口（不想开浏览器时）：

```bash
# 文字对话（整段，字幕在返回 JSON 里）
curl -s -X POST http://127.0.0.1:7860/api/chat -H 'Content-Type: application/json' \
  -H 'Origin: http://127.0.0.1:7860' \
  -d '{"text":"Hi! How was your day?","role":"tutor","level":"beginner",
       "partner_voice":"caramel-2-female","my_voice":"caramel-2-male","style":"happy","best_of":1}'

# 流式（默认 SSE 协议）：delta=字幕增量，pcm=base64 音频块，final=收尾
curl -sN -X POST http://127.0.0.1:7860/api/chat/stream -H 'Content-Type: application/json' \
  -H 'Origin: http://127.0.0.1:7860' \
  -d '{"text":"Hey! What are we doing today?","role":"partner","partner_voice":"caramel-2-female"}'
# 输出形如：
#   event: delta / data: {"text":"Hey! What"}
#   event: pcm   / data: {"b64":"AAAA..."}
#   event: final / data: {"reply":"...","partner_file":"chat_xxx.wav"}

# 想要「裸 PCM body + 字幕在响应头」的旧协议，加这个请求头即可：
curl -s -D - -o out.bin -w 'TTFB=%{time_starttransfer}s TOTAL=%{time_total}s\n' \
  -X POST http://127.0.0.1:7860/api/chat/stream -H 'Content-Type: application/json' \
  -H 'Origin: http://127.0.0.1:7860' -H 'Accept: application/octet-stream' \
  -d '{"text":"Hey! What are we doing today?","role":"partner","partner_voice":"caramel-2-female"}'

# 只合成不问答（可带 seed 做「换一稿」）
curl -s -X POST http://127.0.0.1:7860/api/speak -H 'Content-Type: application/json' \
  -H 'Origin: http://127.0.0.1:7860' \
  -d '{"text":"I did. <p:500> I still cannot believe it.","voice":"caramel-2-male","style":"normal","seed":424242}'
```

实测：`/api/speak` 冷调 **3.75 s**（4.96 s 音频）→ 同参数再调 **0.001 s**（`"cached": true`）；
流式 `TTFB=2.52s`（含 LLM 往返）、`TOTAL=4.54s`、下载 **983040 B** PCM。

#### 第 3 步 · 终端语音循环（可选，1 分钟）

```bash
cd ~/Projects/caramel-2
.venv/bin/python local/scripts/voice-loop.py --list-devices     # 先看麦
.venv/bin/python local/scripts/voice-loop.py --auto --max-sec 20 --silence 1.2 \
  --brain llm --role tutor --level intermediate                # 免回车，20 秒封顶
```

本机设备：**0 = iPhone 14 麦克风（连续互通，多半是死的）**，**1 = MacBook Pro 内置麦**。
不指定 `--device` 时脚本会自动探测最响的那个；两个都不响就显式 `--device 1`。

#### 怎么停

对话台：终端里按 `Ctrl-C`（别直接关浏览器 —— 浏览器关了服务还在跑）。
终端循环：再按一次 `Ctrl-C`；或先按回车说完让它停。

#### 已知坑（照抄解法）

| 现象 | 原因 | 解法 |
|---|---|---|
| `Address already in use` / 7860 打不开 | 上一轮服务还活着 | `lsof -nP -iTCP:7860 -sTCP:LISTEN` 查到 PID 后 `kill <PID>`，或直接换端口 `--port 7870` |
| 第一次点击很久没声 | 模型还在加载 | 第一次合成要 **10–15 秒**（加载 1.1B），之后就快了 |
| 录音录到静音 | 选到已死的 iPhone 连续互通麦 | 用 `--list-devices` 看电平，或页面里换麦克风 |
| 对话台应答慢 / 答非所问 | 主 LLM 源限流（HTTP 429），已自动切备用源 | 不用管，等限流恢复；备用源话偏长、偶尔带 emoji |
| 流式模式下语气选不了 | upstream `engine.stream()` 硬编码 `style="normal"` | 想要语气就切「整段」模式 |
| 端口换了之后浏览器打不开 | 页面地址没跟着换 | 地址栏改成 `http://127.0.0.1:7870` |

---

## 1. 怎么启动

### 1.1 命令行（最快，一条命令出音频）

```bash
cd ~/Projects/caramel-2
.venv/bin/python caramel.py "Hey, um... I'm Caramel. This is actually my voice."
```

输出在 `generations/` 目录，文件名形如 `caramel-2-female_20261218_164500.wav`。

播一下：

```bash
afplay generations/caramel-2-female_20261218_164500.wav
```

### 1.2 网页界面（图形化，适合试参数）

```bash
cd ~/Projects/caramel-2
.venv/bin/python web.py
```

浏览器打开 **http://127.0.0.1:7860**，输入文字、选音色和语气、点 Generate。
本机实测：启动到可访问约 0.3 秒，页面 HTTP 200，离线可用。

### 1.3 Python（批量生成 / 嵌进你自己的程序）

模型只加载一次，之后每句话都很快 —— 做多句内容时必须用这个，别一行一个 `caramel.py`（那样每句都要重新加载 1.1B 模型）。

```python
from caramel import CaramelEngine

engine = CaramelEngine()          # 第一次加载，约 1 秒（实测 0.8s）

path, seconds, took = engine.generate(
    "Honestly, you can make me say anything.",
    voice="caramel-2-female",
    style="happy",
)
print(path, seconds, took)
```

边生成边播（流式，首声约 0.25 秒）：

```python
for chunk in engine.stream("Wait, hold on... you actually got the apartment?", "caramel-2-male"):
    # chunk 是 48kHz 单声道 float32 音频块，每块 320ms
    ...   # 丢给播放器即可
```

### 1.4 实时语音对话（英语训练）

见 **第 3 章**。

**最快的一档是网页对话台**（合成台和对话台在同一个页面里）：

    cd ~/Projects/caramel-2 && .venv/bin/python local/scripts/chat_web.py

浏览器打开 http://127.0.0.1:7860 → 点「● 录音」→ 说话 → 点「■ 停止」→ 自动识别、自动应答、自动出声。

---

## 2. 怎么用

### 2.1 两个音色

| 参数 | 值 | 感觉 |
|---|---|---|
| `--voice` | `caramel-2-female`（默认） | 女声 |
| | `caramel-2-male` | 男声 |

### 2.2 六种语气

| 参数 | 值 |
|---|---|
| `--tone` | `normal`（默认）、`thinking`、`happy`、`excited`、`serious`、`shout` |

### 2.3 停顿、犹豫、笑声

- **停顿**：在文字里写 `<p:200>`（短）、`<p:500>`（中）、`<p:900>`（长）
- **犹豫/结巴**：直接照人说话的样子写，比如 `"um,"`、`"I... I think so"`
- **笑声和呼吸**：模型自己决定什么时候加，**没有标签**，你不用管

示例：

```bash
.venv/bin/python caramel.py --voice caramel-2-male --tone happy -o 02.wav \
  "I did. <p:500> I, um... I still can't believe it."
```

### 2.4 换一稿 / 只要一稿

同一个 seed 出同一句话，不同 seed 出不同版本 —— 听着不对就换一个：

```bash
.venv/bin/python caramel.py --seed 42 "I can't believe you remembered."
```

默认生成 **4 稿自动挑最好的**（耗时约 2 倍）。赶时间用 `--best-of 1`（只要一稿）：

```bash
.venv/bin/python caramel.py --best-of 1 "I can't believe you remembered."
```

### 2.5 批量生成 + 拼接

```bash
cd ~/Projects/caramel-2
.venv/bin/python caramel.py -o 01.wav "Line one."
.venv/bin/python caramel.py --voice caramel-2-male -o 02.wav "Line two."
ffmpeg -y -i generations/01.wav -i generations/02.wav \
  -filter_complex "[0:a][1:a]concat=n=2:v=0:a=1[out]" -map "[out]" generations/joined.wav
afplay generations/joined.wav
```

> 多句内容请用 §1.3 的 Python 方式，模型只加载一次。

### 2.6 本机实测速度与规格

| 项 | 实测值 |
|---|---|
| 输出格式 | **48 kHz / 单声道 / 24-bit PCM WAV** |
| 合成速度 | 4.48 秒音频用了 7.78 秒（约 1.7 倍实时，4 稿） |
| 流式首声 | **0.25–0.36 秒** |
| 模型加载 | 0.8 秒 |
| 磁盘占用 | 权重 2.2 GB + venv 320 MB |

### 2.7 常用参数速查

| 参数 | 说明 | 默认 |
|---|---|---|
| `--voice` | 音色 | female |
| `--tone` | 语气 | normal |
| `--seed` | 随机种子（同种子=同结果） | 697 |
| `--best-of` | 生成几稿择优（1–4） | 4 |
| `--steps` | 采样步数（10 更快） | 16 |
| `-o` | 输出文件名（落在 `generations/`） | 自动命名 |

---

## 3. 实时对话（英语训练）

### 3.1 三种做法，按省事程度排

| 方案 | 怎么做 | 适合 |
|---|---|---|
| **A 半自动**（5 分钟搞定） | 按回车 → 说话 → 自动转成文字 → 你把它贴给任意 LLM → 把回复贴回来 → 一键朗读 | 想先练起来，不想折腾 |
| **B′ 网页对话台**（最省事） | `local/scripts/chat_web.py`：浏览器里点「录音」→ 说话 → 自动识别、应答、出声；同一页还有合成台 | 边看文字边练 |
| **B 全自动本地循环** | `local/scripts/voice-loop.py`：麦克风 → 转写 → LLM 应答 → 流式朗读，全自动 | 日常陪练 / 免鼠标 |
| **C 自己搭** | 用 `engine.stream()` + 任意 ASR/LLM，自己写 | 想做产品 |

### 3.1.1 方案 B′：网页对话台（双方音色 + 回放 + 流式）

```bash
cd ~/Projects/caramel-2
.venv/bin/python local/scripts/chat_web.py          # 默认 7860；端口占用就加 --port 7870
```

打开 http://127.0.0.1:7860，页面上半部分是**对话台**，下半部分是**上游原版合成台**（两边都能用）。

| 控件 | 作用 |
|---|---|
| 角色 | 教练 tutor / 搭档 partner / 面试官 interviewer |
| 水平 | beginner / intermediate / advanced（决定 LLM 用词难度） |
| **对方音色** | 对方说话用哪个嗓子（默认 caramel-2-female） |
| **我的音色** | **你的话回放时用哪个嗓子**（默认 caramel-2-male） |
| 语气 | normal / happy / excited …（**两种模式都能选**：upstream 的 `stream()` 把语气写死成 normal，我们另走 `_patches` 把语气接进去，上游文件零改动） |
| 取样 | 「快 1 take」约快一倍；「干净 4 takes」质量更好 |
| **模式** | **流式**：LLM 逐字出 → 切句 → 逐句合成 → 边生成边出声（端到端首声 ~2.1 s）；**整段**：一次性生成 |
| 麦克风 | 选具体输入设备；**macOS 会暴露已死的 iPhone 连续互通麦克风，选错就录到静音** |
| **语速** | 0.70×–1.40× 滑块，**实时生效**（连正在播放的声音一起变），音调不变 |
| ● 录音 → ■ 停止 | 说完点停止，自动识别 → 应答 → 出声 |
| 打字框 | 不想说话时直接打字，Enter 发送 |

**每句话旁边都有「▶ 回放」按钮**：

- **对方说的话** → 回放对方音色（女声）的那段音频；
- **你说的**（打字或被 ASR 识别出来的）→ 用**我的音色**（男声）现生成一段再回放。
- 音频**生成一次就缓存**：同样的（文字, 音色, 语气）只合成一次，之后再点直接秒出（文件名 `generations/chat_<hash>.wav`）。

**延迟账（本机实测，2026-12-18 19:3x）**：

| 环节 | 耗时 |
|---|---|
| 流式首声（模型出第一块 PCM） | **0.13 s**（冷启动 0.38 s） |
| 纯 TTS 整段生成 | 2.24 s 音频 / 0.82 s（比实时快） |
| 应答脑往返 | 约 1.9 s（主源）；主源限流时自动切备用源，再加约 0.5 s |
| 语音模式一轮（ASR + 大脑 + 合成） | 约 11 s |

#### 语速怎么调（模型本身没有语速参数）

**上游 Caramel-2 没有 speed / rate 参数** —— `--voice` `--tone` `--schedule` `--seed` `--steps` `--best-of` 都不是语速旋钮：
`--schedule` 是 flow-matching 的引导窗口，`--steps` 影响的是**生成快慢**（不是说话快慢）。模型词速约 206 WPM，是固有属性。

能调语速的只有三层，按实时性排序：

| 层 | 怎么调 | 实时性 | 说明 |
|---|---|---|---|
| **① 播放层（页面「语速」滑块）** | 拖 0.70×–1.40× | **立即，连正在播的也一起变** | 改播放不改文件，音调不变（等价 ffmpeg `atempo`） |
| ② 语气层 | 选 `serious` / `excited` | 下一轮 | upstream 自己写明 serious 是 "slow and restrained"、excited 是 "at an easy pace" —— 这是**模型层的语速感** |
| ③ 文本层 | 句子写短；插 `<p:500>` / `<p:900>` | 下一轮 | 唯一的**合成层**节奏旋钮：停顿标签是模型级的时长控制 |

**要一个真的变速后的文件**（比如下载给别人听）：用 ffmpeg 变速，音调不变 ——

```bash
ffmpeg -i generations/01_female_normal.wav -filter:a "atempo=1.15" faster.wav   # 1.15×
```

### 3.2 方案 A：半自动三步

```bash
cd ~/Projects/caramel-2

# 1) 录音（按 Ctrl-C 结束，说完再停）
ffmpeg -y -f avfoundation -t 10 -i ':1' -ac 1 -ar 16000 /tmp/you.wav

# 2) 转成文字
bash local/scripts/asr.sh /tmp/you.wav

# 3) 把回复贴进来朗读
.venv/bin/python caramel.py --tone happy -o reply.wav "Nice to meet you! How was your day?"
afplay generations/reply.wav
```

### 3.3 方案 B：全自动语音循环

```bash
cd ~/Projects/caramel-2
.venv/bin/python local/scripts/voice-loop.py
```

启动后：

1. 自动探测可用的麦克风（会跳过没信号的设备）
2. 加载模型（约 1 秒）
3. **按回车 → 说话**（默认最长 10 秒，说完安静 0.6 秒自动停）
4. 自动转写 → LLM 应答 → **流式播报**（约 0.25 秒后就有声）
5. 回到第 3 步，继续下一轮

**免回车模式（推荐日常用）**：```bash
.venv/bin/python local/scripts/voice-loop.py --auto
```

持续监听，你说就录、说完安静 1.2 秒自动切轮，无需按任何键（Ctrl-C 结束）。
`--silence 2.0` 可以放宽「说完」的判定，`--max-sec 20` 是单轮上限。

常用参数：

| 参数 | 说明 |
|---|---|
| `--role tutor`（默认） | 口语教练：答完顺手纠错，最后抛问题 |
| `--role partner` | 闲聊搭子 |
| `--role interviewer` | 面试官，一次问一个问题 |
| `--level beginner\|intermediate\|advanced` | 你的水平，决定用词难度 |
| `--voice caramel-2-male` | 换男声（默认女声） |
| `--mode file` | 不用流式：整句生成完再播（音质好、延迟高、支持语气） |
| `--tone` | 只在 `--mode file` 下生效（流式固定 normal 语气） |
| `--asr-model base.en` | 换更准的识别模型（tiny.en 默认够用） |
| `--device 1` | 指定麦克风（默认自动探测） |
| `--max-sec 15` | 单次最长录音秒数 |
| `--auto` | 免回车：持续监听，说完自动切轮 |
| `--silence 1.2` | auto 模式下静音多久算「说完」（秒） |
| `--no-play` | 只转写不播声音 |
| `--list-devices` | 列出所有麦克风 |

**LLM 从哪来**：脚本读 `~/.hermes/config.yaml` 里配的 provider，密钥从环境变量取（当前环境已配好 `minimax-cn`）。所以**先跑一次不依赖网络的验证**：

```bash
.venv/bin/python local/scripts/voice-loop.py --brain echo     # 只回声，不联网
.venv/bin/python local/scripts/voice-loop.py --brain script:/tmp/dialog.txt   # 按脚本应答
```

**离线陪练（不联网）**：写一个对话脚本，每行一句，让它按顺序念：

```bash
cat > ~/english-drills.txt <<'EOF'
Nice to meet you. What do you do for a living?
That's interesting. Tell me more about your weekend.
So, would you like to practice phrasal verbs today?
EOF

.venv/bin/python local/scripts/voice-loop.py --brain script:~/english-drills.txt --role partner
```

### 3.4 延迟账（本机实测，一轮）

| 环节 | 耗时 | 能不能再快 |
|---|---|---|
| 你说话 | 你自己的语速 | — |
| 语音转文字（whisper tiny.en） | 2–4 秒 | 换 `--asr-model base.en` 更准但更慢 |
| LLM 应答 | 2–3 秒 | 换更快的模型 |
| **首声延迟（流式）** | **0.25–0.36 秒** | 已经很快了 |
| 整句播完 | 音频长度的 1.5–2 倍 | `--mode file` 音质更好但更慢 |

体验建议：**说话别太长**。模型的输入越短，ASR 越快、LLM 越快、合成越快，一轮下来可以做到 5 秒左右。

### 3.4.1 真实对话实测（2026-12-18 本机）

在安静房间里用内置麦真人对话，两轮完整记录：

| 轮次 | 转写结果 | 识别耗时 | 应答耗时 | **首声延迟** | 回答音频 |
|---|---|---|---|---|---|
| 1 | "hello hello can you hear me / hey can you hear me please introduce yourself" | 2.1 s | 2.7 s | **0.29 s** | 7.36 s |
| 2 | "Okay, I hear you. I heard, I heard of you." | 2.1 s | 2.3 s | **0.23 s** | 11.52 s |

教练模式的实际表现（第 2 轮，模型自己改了语法）：

> 你：Okay, I hear you. I heard, I heard of you.
> 它：That's fine—I can understand you perfectly. A more natural way to say it is,
>     "Okay, I hear you. I've heard of you." Have you heard of me before?

**端到端体感**：你说完 → 约 4.3 秒（识别+应答）→ 0.25 秒后开始出声 → 整句念完。
比理论值快，因为识别和应答有重叠。

**电平实测**：回答音频 48 kHz / 单声道 / 24-bit，rms 0.141、p99 0.52，削波仅 0.04%（听感无失真）。

### 3.5 实时链路上踩过的坑（都已修，也写进了运维档案）

| 症状 | 原因 | 处理 |
|---|---|---|
| 脚本一启动就退出，说 "bye" | ffmpeg 子进程继承了管道并把 stdin 读空了 | 所有 ffmpeg 子进程加 `stdin=DEVNULL` |
| 录音永远不结束 | `-t` 放输出侧，silenceremove 滤掉声音后输出达不到时长 | `-t` 放**输入侧**（`-i` 之前） |
| 播放报 BrokenPipe | ffmpeg 9 里 ffplay 的 `-ac` 改名成 `-ch_layout`，且默认要开视频窗口 | `-ch_layout mono -nodisp -autoexit` |
| 录不到声音 | macOS 会同时暴露「iPhone 连续互通麦克风」等**死设备**（-91 dB 全静音） | 启动时自动探测各设备电平，选最响的 |
| 麦克风没权限 | macOS 隐私设置 | 系统设置 → 隐私与安全性 → 麦克声 → 允许你的终端 |
| 录到了但转写是空的 | 说话太轻或离麦太远（安静房间底噪约 -49 dBFS） | 靠近一点说，或把 `--silence` 调小到 2.0；底噪高于 -45 dB 时加 `--asr-model base.en` |

### 3.5.1 回复长度：提示词治本 + 分批保质量 + 合成成一整句

上游 README 写得很清楚（作者的实测，我们照抄执行）：

| 上游实测口径 | 数据 |
|---|---|
| 错词率：long replies | **8.5%** |
| 错词率：short exchanges | 2.1% |
| 错词率：scripted calls | 1.5% |
| 自然度 UTMOS：long replies / short exchanges | 3.33 / 3.81 |
| 作者原话 | "Long replies. They cause **59% of all the mistakes** … split long text into shorter pieces." |
| 作者原话 | "Make each line its own file, **one to three sentences long**, since long text causes more mistakes." |

所以我们这么干（都在 `local/scripts/voice-loop.py` 与 `local/scripts/chat_web.py` 里，不改上游任何文件）：

**① 治本：提示词里就要求写短、用简单词**
system prompt 明写「**at most 20 words, ONE short sentence, using plain everyday words**（别用大词、别列清单、别解释、别 markdown、别 emoji）」。
让模型一开始就不写长，比事后砍掉半句话有效得多。

**② 保质量：超长就分批合成，不丢内容**
每批 **1–3 句、≤ 28 词**（上游那句 "split long text into shorter pieces"），
一批一批送进模型 —— 每批都是短句 ⇒ 合成质量不塌。

**②' 同一口气的几句合成成一批**（听感的关键）：拿到第一句后最多等 **250 ms** ——
实测本机 LLM 的句子到达间隔：常见的只有 **0–0.1 s**（能并进一批），真有停顿的会隔 **1 s 以上**
（那就该分开，停顿本身要听得见）。于是「Hi! I'm doing well, thanks. How are you today?」这种
三句会合成**一次** ⇒ 听起来是**一整句**，而不是三段拼接（代价：首声比逐句合成晚约 0.3–0.5 s）。

**③ 听起来像一整句：分批之后合并成一个连续音轨**
每批是模型**独立**的一次生成，分开播就是「一段段放」。所以我们把各批的 PCM **首尾相接合成一个音轨**再播/再存：

- 网页对话台：实时播放本来就是同一条时间轴上无缝排的（实测：流式推送的采样点与合并后的回放文件**差 0**）；
- 终端语音循环：各批先落盘 → 合并成 `turn_XXX_reply.wav` → 播这一条；**增益统一算一次**（按合并后的整体峰值），段与段之间不会有音量跳变。

**④ 保险丝**：一轮最多合成 8 批（≈200 词）。真超了才停，并会在界面上写明「已到段数上限」。

顺带把 **markdown / emoji 洗掉**再念：模型爱回粗体、列表、代码块、😄，直接念出来会听到 "asterisk" 或乱码，听感立刻变差。

| 想改 | 改哪儿 |
|---|---|
| 提示词目标长度（词） | 环境变量 `CARAMEL_MAX_REPLY_WORDS`（默认 20） |
| 每批合成上限（词） | 环境变量 `CARAMEL_MAX_TTS_WORDS`（默认 28） |
| 一轮最多几批 | 环境变量 `CARAMEL_MAX_TTS_BATCHES`（默认 8） |

> **实测**：普通闲聊 8–12 词 / 1–2 批（≈一整句话的长度）；刻意诱导长文时 83–94 词 / 8 批 / 36 s 音频，界面会标「已到段数上限」。

### 3.6 换个大模型 / 分享给别人（provider 配置）

对话台的「应答脑」用的是**文本大模型**，跟语音模型是两回事。语音模型固定是 Caramel-2（本地离线），**文本模型随便换**。

#### 页面上的「文本模型」下拉（模型选择器）

对话台控件行里有一个 **「文本模型」** 下拉 —— **不用改任何配置文件就能换应答脑**。

| 界面上看到 | 含义 |
|---|---|
| `MiniMax-M3 ★ · Pi引擎` | 模型名；**★** = 当前配置的默认模型；**引擎**：`Pi引擎` = 请求由 **Pi 自带的 pi-ai** 发出去，`原生` = 我们自己的适配器 |
| 分组标题 `minimax-cn · Pi` | provider 名；带 `· Pi` = 来自 Pi 的注册表 `~/.pi/agent/models.json` |

- **目录 = Pi 的 `models.json` + `local/config/llm.json` 合并**的结果。我们**只读 Pi 的配置、不维护它** —— 想加模型（比如 M3.1-Flash）自己改 Pi 的 `models.json`，刷新页面就能看到。
- 选中的项**会被记住**（浏览器 localStorage），下次打开还是它；首次打开选中带 ★ 的那个。
- 切换只覆盖 **provider + model**；`base_url` / key / 协议仍按该 provider 自己的配置走 ⇒ **Pi 用它那套、这边可以用另一套**（`local/config/llm.json` 压过 Pi 的同名字段）。
- 每轮回复后状态栏会写明**这次是谁在答**（`provider/model · 引擎`），一眼可验。
- 命令行等价物：`--llm-provider step --llm-model step-5`（对所有轮次生效）。

#### 配置文件在哪

| 来源 | 作用 | 适合谁 |
|---|---|---|
| `local/config/llm.json` | **首选**：项目内可编辑，换 provider / 模型 / 协议都改这里 | 别人 clone 下来改这个就能用自己的 key |
| `~/.pi/agent/models.json` | **Pi Coding Agent 的 provider 注册表**（自动读取，零配置） | 用 Pi 的人：Pi 支持的模型这里直接就能选 |
| `~/.hermes/config.yaml` | 复用你已有的 Hermes provider 配置（`model.provider` + `providers.*` + `fallback_providers`） | 已经在用 Hermes 的人，零迁移 |
| 环境变量 | key 放哪儿（`key_env` 指定变量名） | 所有人 |

优先级：命令行覆盖 → `local/config/llm.json` → `~/.hermes/config.yaml`（Pi 的注册表在两者之间）→ 惯用环境变量 → 内置预设。

**三份注册表是合并的**，不是三选一：同一个 provider 名会以项目配置为准，缺的字段由 Pi / Hermes 补上。

#### 配置文件长什么样

```json
{
  "provider": "minimax-cn",
  "providers": {
    "minimax-cn": {
      "base_url": "https://api.minimaxi.com/anthropic",
      "model": "MiniMax-M3",
      "key_env": "MINIMAX_CN_API_KEY",
      "api_mode": "anthropic_messages"
    },
    "deepseek": {
      "base_url": "https://api.deepseek.com/v1",
      "model": "deepseek-chat",
      "key_env": "DEEPSEEK_API_KEY",
      "api_mode": "chat_completions"
    }
  },
  "fallbacks": ["deepseek"]
}
```

| 字段 | 意思 |
|---|---|
| `provider` | 当前主源的名字 |
| `base_url` | 服务地址（**只填到 `/v1`**，别填到 `/chat/completions`**） |
| `model` | 模型名 |
| `key_env` | key 放在哪个环境变量里；本地免鉴权（Ollama）就留空 |
| `api_mode` | 协议：`anthropic_messages` 或 `chat_completions` |
| `extra_body` | 额外参数（如 `{"thinking": {"type": "disabled"}}`） |
| `disabled` | `true` = 这个源先不用（示例条目默认关着） |
| `fallbacks` | 主源挂了自动换谁 |

#### 两种协议分别对应谁

| `api_mode` | 长相 | 谁在用 |
|---|---|---|
| `anthropic_messages` | `x-api-key` + `/v1/messages`，正文在 `content_block_delta` | MiniMax、Anthropic 官方、TeleAI、不少国产推理服务 |
| `chat_completions` | `Authorization: Bearer` + `/chat/completions`，正文在 `choices[0].delta.content` | OpenAI、DeepSeek、通义、Kimi、SiliconFlow、OpenRouter、Ollama、LM Studio、vLLM、OneAPI、**LiteLLM 代理** |
| `openai_responses` | `Authorization: Bearer` + `/responses`，正文在 `response.output_text.delta` | OpenAI Responses 协议、Codex 类网关 |

> **想用现成的包（LiteLLM）？不用改代码。** LiteLLM 代理暴露的就是 OpenAI 兼容端点，起一个代理 → 把 `base_url` 指过去 + `api_mode: chat_completions` 即可：
> `litellm --model anthropic/claude-sonnet-4-5 --model openai/gpt-4o-mini`（默认监听 4000 端口）。

#### 三种引擎：Pi（外包） / 原生适配器 / LiteLLM

| backend | 什么时候用 | 依赖 | key 由谁管 |
|---|---|---|---|
| `pi-ai`（**自动首选**） | provider 来自 Pi 的注册表、且该模型在 Pi 的目录里 | Node ≥ 22.19（Pi 自带环境）+ **Pi 自带的 pi-ai**（零安装，直接用 Pi 那份） | **Pi**（models.json 字面量 / `!命令` / auth.json） |
| `native`（自动兜底） | Pi 里没这个模型、或机器上没装 Pi | **零依赖**（只用标准库） | 我们的配置（`key_env` 环境变量） |
| `litellm`（可选） | 想用 LiteLLM 的 100+ provider 目录 | `pip install litellm` | LiteLLM / 我们 |

判定是**自动的**，不用配：

- provider 来自 `~/.pi/agent/models.json` **且** 该模型在 Pi 的目录里 **且** node + pi-ai 可用 → 走 `pi-ai`（**完全外包给 Pi**：key、URL、协议、重试全归 Pi 管）
- 否则 → 走 `native`（保证没装 Pi / 没装 Node 的人也能跑）

**想「一个环境变量都不要」**：把 `local/config/llm.json` 里的 `"provider"` 那一行**删掉**，
就会用 Pi 的 `settings.json` 里的 `defaultProvider` / `defaultModel`，key 由 Pi 自己管。
也可以直接在命令行指定：`--llm-provider step --llm-model step-5`。

#### 现成的包 & 本地模型仓库（「巨人肩膀」我们怎么用）

| 现成物 | 是什么 | 我们怎么用 |
|---|---|---|
| **Pi Coding Agent** | npm 包 `@earendil-works/pi-ai`（20+ provider 的统一 LLM API）+ CLI；provider 注册表在 `~/.pi/agent/models.json` | **直接读它的注册表**（不装任何东西、零依赖）。它的 `api` 字段（`openai-completions` / `anthropic-messages` / `openai-responses`）就是我们认的三种协议；它的 `apiKey` 支持 `!命令` 取 token，我们照抄 |
| **LiteLLM** | Python 包 / 代理，100+ provider，一个 `provider/model` 字符串 | **可选后端**：装了 litellm 就写 `"backend": "litellm"`，模型名直接用 `anthropic/claude-sonnet-4-5`；没装完全不影响（import 保护）。也可以只把它当 OpenAI 兼容代理用（`api_mode: chat_completions`），零依赖 |
| **Ollama** | 本地模型仓库（`ollama pull qwen2.5:7b` 这种「模型包」）+ OpenAI 兼容接口 | 直接填 `base_url: http://127.0.0.1:11434/v1`、`api_mode: chat_completions`、`key_env` 留空即可 —— **应答脑也能完全离线** |

**为什么没把 pi-ai / LiteLLM 装成依赖？**

- Pi 的 LLM 层是 **Node/TypeScript** 包，塞不进 Python venv；我们要的只是它的**配置**，不是它的运行时 —— 读一份 JSON 就够，零依赖零迁移。
- LiteLLM 是重依赖（拖 openai / tiktoken / pydantic 一串），且 2026 年有过两次被投毒的 PyPI 发布；这个项目的卖点是「clone → 下模型 → 直接跑」，多一个重依赖就多一道坎。所以做成**可选后端**：想要的人自己装。
- 我们的原生适配器只有约 80 行、**只依赖标准库** —— 对一个「本地语音聊天面板」来说，**少一个依赖就少一个供应链面**。

**现在能用的 provider（实测）**：本机已解析出 `minimax-cn`（M4 / M3 / M2.7 / M2.7-highspeed 共 4 个模型，默认 M3）、`teleai`（Xing4.1-Preview 等 3 个）、`step`（step-5，OpenAI 兼容）—— 三个源全部实测返回正常文本，且在页面上可逐个切换（2026-12-19 实测：M3 1.59 s 首声、M4 1.96 s、step-5 1.79 s、teleai 1.58 s）。

#### 三种换法

```bash
# 1) 改配置文件（推荐，别人拿到就能用）
vim local/config/llm.json

# 2) 命令行临时换（不动文件）
.venv/bin/python local/scripts/chat_web.py --llm-provider deepseek --llm-model deepseek-chat
.venv/bin/python local/scripts/voice-loop.py --llm-provider openai --llm-base-url https://api.openai.com/v1 --llm-api-mode chat_completions --llm-key-env OPENAI_API_KEY

# 3) 只看当前配置（不泄露 key）
.venv/bin/python local/scripts/llm_client.py            # 列出解析到的 provider
.venv/bin/python local/scripts/llm_client.py --probe    # 逐个试一遍
```

#### key 怎么放（安全约定）

**key 永远只放环境变量**，代码与 git 里没有任何密钥字面量：

```bash
export DEEPSEEK_API_KEY="sk-...."     # 写进 ~/.zshrc 或 ~/.hermes/.env
```

`local/config/llm.json` 里只写**变量名**（`"key_env": "DEEPSEEK_API_KEY"`）。
真要在文件里引用，也用引用形式 `"api_key": "$DEEPSEEK_API_KEY"` —— 但**别提交到 git**。

#### 分享给别人：对方要做几步

1. `git clone` → `bash local/scripts/bootstrap.sh`（下权重 + 建 venv + 校验）
2. `export 自己的KEY=...`（或改 `local/config/llm.json` 里的 `key_env`）
3. `.venv/bin/python local/scripts/chat_web.py` → 开浏览器就能说话

**不用改任何代码。** 语音部分完全离线；只有「应答脑」需要联网（也可以指向本地 Ollama，做到全离线）。
---

## 4. 故障排查（按症状查）

| 症状 | 最可能的原因 | 怎么办 |
|---|---|---|
| `the model isn't in .../weights` | 权重没下全或路径不对 | `bash local/scripts/fetch-weights.sh` 然后 `bash local/scripts/verify-weights.sh` |
| `ModuleNotFoundError: mlx` | venv 没建或依赖没装 | `bash local/scripts/bootstrap.sh` |
| 说话没声音 / 音量为 0 | 选到了没信号的麦克风 | `.venv/bin/python local/scripts/voice-loop.py --list-devices` 看电平，或用 `--device 1` 指定内置麦 |
| 脚本秒退，报 `bye` | 管道 stdin 被子进程吃掉 | 已修；若仍出现，用终端直接跑而不是 `echo | python` |
| 录音卡住不动 | `-t` 位置错了 | 已修；手动跑 ffmpeg 时把 `-t` 放在 `-i` 前面 |
| 播放报 BrokenPipe | ffplay 参数过时 | 用 `-ch_layout mono -nodisp -autoexit` |
| 生成的音调不对 / 像机器人 | 句子太长 | 拆成 1–3 句 |
| 数字念错 | 上游已知限制（约 10%） | 数字写成英文单词，人工复核 |
| 中文出来是乱码 | 模型只支持英语 | 换别的模型 |
| 下载卡住不动 | 单连接被限速 | 用 `local/scripts/fetch-weights.sh`（aria2c 16 并发） |

**自检三连**（怀疑环境有问题时先跑）：

```bash
cd ~/Projects/caramel-2
bash local/scripts/verify-weights.sh   # 权重完整性，退出码 0 才算好
bash local/scripts/smoke-test.sh       # 三句合成 + 音频属性断言
bash local/scripts/bootstrap.sh        # 全套重建（最慢但最彻底）
```

---

## 5. 已知限制（上游模型固有，不是你环境坏了）

| 限制 | 数据 | 对你的影响 |
|---|---|---|
| 只支持英语 | — | 中文无效 |
| 长句错词多 | 长句 8.5%，短句 1.5% | 练口语正好，一句一句来 |
| 数字/字母错 | 约 10% | 练数字场景要人工核对 |
| 停顿长度不准 | 145 次实测只有 23 次落在 ±0.1 秒 | 需要准就多换几个 `--seed` |
| 音色只有两个 | 固定女声/男声 | 不能克隆你自己的声音 |
| 峰值内存 | 约 4.8 GB（MLX） | 16 GB 起步的 Mac 没问题 |

---

## 6. 文件速查

| 路径 | 是什么 |
|---|---|
| `caramel.py` | 上游主程序（命令行 + Python API） |
| `web.py` | 上游网页界面 |
| `weights/` | 模型权重 2.2 GB（已校验） |
| `.venv/` | Python 环境（22 个包，与 requirements.txt 一致） |
| `generations/` | 你生成的音频 |
| `generations/voice_loop/` | 语音对话每一轮的录音和回答 |
| `local/scripts/voice-loop.py` | **实时语音对话循环**（终端） |
| `local/scripts/llm_client.py` | **多 provider × 多协议**的 LLM 客户端（换模型看 §3.6） |
| `local/config/llm.json` | **可编辑的大模型配置**（provider / 模型 / 协议 / 兜底链） |
| `local/scripts/chat_web.py` | **网页对话台**（扩展 upstream 的 web.py，不改上游任何文件） |
| `local/scripts/asr.sh` | 单句转文字 |
| `local/scripts/smoke-test.sh` | 合成冒烟测试 |
| `local/scripts/verify-weights.sh` | 权重完整性校验 |
| `local/scripts/fetch-weights.sh` | 并发下载权重 |
| `local/scripts/update-manifest.sh` | 重新生成校验清单 |
| `local/scripts/bootstrap.sh` | 一键重建全环境 |
| `local/scripts/token-stats.py` | 会话 token 统计（口径写在文件头） |
| `local/README.md` | **`local/` 目录边界说明**（我们的东西都在这，上游碰不到） |
| `local/docs/OPERATIONS.md` | 运维档案（过程、坑、文件清单、维护规则） |
| `local/docs/RETRO.md` | 本次搭建的复盘（坑 → 解决 → 教训） |
| `local/docs/MANUAL.md` | 本文件 |

---

## 7. 一句话版本

- **想听**：`.venv/bin/python caramel.py "Hello"`
- **想在网页上玩**：`.venv/bin/python web.py`
- **想练英语**：`.venv/bin/python local/scripts/chat_web.py` → 浏览器点「录音」→ 说话 → 听到回答
- **想全程终端自动**：`.venv/bin/python local/scripts/voice-loop.py` → 按回车 → 说话 → 听到回答
- **环境出问题了**：`bash local/scripts/bootstrap.sh`
