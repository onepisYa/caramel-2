#!/bin/bash
# 多连接并发下载 HuggingFace 权重（绕开单连接限速，走本地代理）
#
# 为什么用 aria2c 而不是 hf download / hf_transfer:
#   - 本机出口对 HF 单连接被限速到约 55 KB/s，直连、hf-mirror、代理三条路实测相同
#   - aria2c -x16 实测聚合约 1.0 MB/s（8 连接只有 385 KB/s），瓶颈是单连接不是总带宽
#   - hf_transfer 在本机代理下会卡在 0 字节不动（.incomplete 一直为 0），不可用
#
# 用法: scripts/fetch-weights.sh [file...]        # 不给参数 = 下载清单里的全部文件
# 环境: HF_PROXY (默认 http://127.0.0.1:7890)   HF_CONN (默认 16)   HF_REPO (默认 naklecha/caramel-2)
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
REPO="${HF_REPO:-naklecha/caramel-2}"
PROXY="${HF_PROXY:-http://127.0.0.1:7890}"
CONN="${HF_CONN:-16}"
DEST="$PROJ/weights"
MAN="$SCRIPT_DIR/weights-manifest.tsv"
mkdir -p "$DEST"

# aria2 会解析 curl 风格的环境变量；本机 all_proxy=socks5://127.0.0.1:7890
# 会让 aria2 抛 "unrecognized proxy format" 并中断选项处理（虽然非致命，但会污染日志）。
# aria2 只认自己的 --all-proxy 选项，故在此清掉 socks 环境变量。
unset all_proxy ALL_PROXY

if [ "$#" -gt 0 ]; then
  FILES=("$@")
else
  FILES=(config.json tokenizer.json model.safetensors vocoder.safetensors voices.safetensors)
fi

expected_size() {
  [ -f "$MAN" ] || return 0
  awk -F'\t' -v n="$1" '$1==n {print $2; exit}' "$MAN"
}

for f in "${FILES[@]}"; do
  want="$(expected_size "$f")"
  if [ -f "$DEST/$f" ] && [ ! -f "$DEST/$f.aria2" ]; then
    if [ -z "$want" ] || [ "$(stat -f %z "$DEST/$f")" = "$want" ]; then
      echo "SKIP  $f (已就位且字节数符合清单)"; continue
    fi
    echo "RESUME  $f (字节数与清单不符，重新拉取)"
  fi
  echo "=== FETCH $f ==="
  aria2c -x"$CONN" -s"$CONN" -k1M --file-allocation=none --continue=true \
    --max-tries=0 --retry-wait=5 --timeout=30 --connect-timeout=20 \
    --all-proxy="$PROXY" --summary-interval=60 \
    -d "$DEST" -o "$f" "https://huggingface.co/$REPO/resolve/main/$f"
  rc=$?
  if [ $rc -ne 0 ]; then echo "FAIL  $f rc=$rc"; exit $rc; fi
done
echo "ALL DONE  $DEST"
