#!/bin/bash
# 一键重建 caramel-2 本地环境（全新机器 / 环境损坏时用）
# 步骤: 校验工具链 → 建 venv → 装依赖 → 下权重 → 校验权重
# 用法: scripts/bootstrap.sh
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

echo "== 2) 依赖（阿里云源，官方源在本网络下 6.7s 响应会卡死）=="
uv pip install --python .venv/bin/python -r requirements.txt \
  --index-url https://mirrors.aliyun.com/pypi/simple/

echo "== 3) 权重（约 2.39 GB）=="
HF_PROXY="${HF_PROXY:-http://127.0.0.1:7890}" "$SCRIPT_DIR/fetch-weights.sh"

echo "== 4) 权重校验 =="
"$SCRIPT_DIR/verify-weights.sh"
echo "BOOTSTRAP OK  $PROJ"
