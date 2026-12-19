#!/bin/bash
# caramel-2 冒烟测试：合成三句 → 校验音频属性 → ffmpeg 拼接
#
# 断言口径（2026-12-18 实测修正）:
#   上游只承诺 48kHz，实际输出是 48kHz / 单声道 / 24-bit PCM（不是 16-bit）
#   因此峰值/响度一律用 soundfile 读成 float 再算，不做位深假设
#   通过条件: sr==48000 且 ch==1 且 bits 属于 {16,24} 且 peak>0.01 且 rms>0.001 且 dur>0.5s
#
# 用法: scripts/smoke-test.sh [project_dir]
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
P="${1:-$PROJ}"
cd "$P" || exit 1
PY="$P/.venv/bin/python"
mkdir -p generations

echo "### 1) 女声 normal"
"$PY" caramel.py -o 01_female_normal.wav "Hey, um... I'm Caramel. This is actually my voice." 2>&1 | tail -2 || exit 1
echo "### 2) 男声 happy"
"$PY" caramel.py --voice caramel-2-male --tone happy -o 02_male_happy.wav "Wait, hold on... you actually got the apartment?" 2>&1 | tail -2 || exit 1
echo "### 3) 女声 excited"
"$PY" caramel.py --tone excited -o 03_female_excited.wav "I can't believe you remembered." 2>&1 | tail -2 || exit 1

echo "### 音频属性校验"
"$PY" - <<'PYEOF'
import os, soundfile as sf
import numpy as np

EXPECTED = ("01_female_normal.wav", "02_male_happy.wav", "03_female_excited.wav")
ok = True
for name in EXPECTED:
    f = os.path.join("generations", name)
    if not os.path.exists(f):
        print("FAIL %s 缺失（合成没产出文件）" % f)
        ok = False
        continue
    data, sr = sf.read(f, always_2d=False)
    info = sf.info(f)
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    rms = float(np.sqrt(np.mean(data ** 2))) if data.size else 0.0
    dur = len(data) / sr
    good = (sr == 48000) and (info.channels == 1) and (info.subtype == "PCM_24") \
           and (peak > 0.01) and (rms > 0.001) and (dur > 0.5)
    ok = ok and good
    print("%s %s sr=%d ch=%d subtype=%s dur=%.2fs peak=%.4f rms=%.5f bytes=%d"
          % ("PASS" if good else "FAIL", f, sr, info.channels, info.subtype, dur, peak, rms,
             os.path.getsize(f)))
print("SMOKE", "PASS" if ok else "FAIL")
raise SystemExit(0 if ok else 1)
PYEOF
rc=$?

echo "### ffmpeg 拼接演示"
if command -v ffmpeg >/dev/null 2>&1; then
  ffmpeg -y -loglevel error -i generations/01_female_normal.wav -i generations/02_male_happy.wav -i generations/03_female_excited.wav \
    -filter_complex "[0:a][1:a][2:a]concat=n=3:v=0:a=1[out]" -map "[out]" -c:a pcm_s24le generations/demo_join.wav \
    && echo "demo_join.wav OK ($(stat -f %z generations/demo_join.wav) bytes)"
fi
exit $rc
