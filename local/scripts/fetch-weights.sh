#!/bin/bash
# 用法: scripts/fetch-weights.sh [file...]   # 不给参数 = 下载清单里的全部文件
# 环境: HF_PROXY (默认空 = 直连)   HF_CONN (默认 16)   HF_REPO (默认 naklecha/caramel-2)
# 为什么用 aria2c 而不是 hf download：HF 单连接被限速（实测约 55 KB/s），
# 并发 16 连接聚合约 1.0 MB/s；瓶颈是单连接不是总带宽，换镜像没用。
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
REPO="${HF_REPO:-naklecha/caramel-2}"
PROXY="${HF_PROXY:-}"
CONN="${HF_CONN:-16}"
DEST="$PROJ/weights"
MAN="$SCRIPT_DIR/weights-manifest.tsv"
mkdir -p "$DEST"

if ! command -v aria2c >/dev/null 2>&1; then
  echo "缺少 aria2c（并发下载权重用）：brew install aria2" >&2
  exit 1
fi

# aria2 只认 --all-proxy；环境里的 all_proxy（socks:// 形式）会让它抛 unrecognized proxy format。
# shell 的 http_proxy/https_proxy 同样会影响 aria2，HF_PROXY 为空时一并清掉＝真直连。
unset all_proxy ALL_PROXY
if [ -z "$PROXY" ]; then
  unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
fi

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
  args=(-x"$CONN" -s"$CONN" -k1M --file-allocation=none --continue=true
         --max-tries=0 --retry-wait=5 --timeout=30 --connect-timeout=20
         --summary-interval=60 -d "$DEST" -o "$f"
         "https://huggingface.co/$REPO/resolve/main/$f")
  if [ -n "$PROXY" ]; then
    args+=(--all-proxy="$PROXY")
  fi
  aria2c "${args[@]}"
  rc=$?
  if [ $rc -ne 0 ]; then echo "FAIL  $f rc=$rc"; exit $rc; fi
done
echo "ALL DONE  $DEST"
