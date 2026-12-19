#!/bin/bash
# 一键重建本地环境（全新机器 / 环境损坏时用）
# 用法: scripts/bootstrap.sh
# 环境: PIP_INDEX (默认官方 PyPI)   HF_PROXY (默认空 = 直连)
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$PROJ"

echo "== 0) 工具链自检（缺什么再装，已装则跳过）=="
for c in git uv ffmpeg aria2c; do
  if command -v "$c" >/dev/null 2>&1; then
    echo "OK   $c -> $(command -v "$c")"
  else
    echo "MISS $c -> 需要 brew install $c"
  fi
done
command -v python3.12 >/dev/null 2>&1 || echo "MISS python3.12 -> brew install python@3.12"

echo "== 1) venv =="
[ -d .venv ] || uv venv --python 3.12 .venv

echo "== 2) 依赖 =="
uv pip install --python .venv/bin/python -r requirements.txt \
  --default-index "${PIP_INDEX:-https://pypi.org/simple}"

echo "== 3) 权重（约 2.39 GB）=="
"$SCRIPT_DIR/fetch-weights.sh"

echo "== 4) 权重校验 =="
"$SCRIPT_DIR/verify-weights.sh"
echo "BOOTSTRAP OK  $PROJ"
