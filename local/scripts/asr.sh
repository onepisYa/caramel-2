#!/bin/bash
# 用法: scripts/asr.sh <音频文件.wav> [whisper模型]
# 环境: PIP_INDEX (默认官方 PyPI)
set -euo pipefail
F="${1:?用法: asr.sh <音频文件> [模型]}"
MODEL="${2:-tiny.en}"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
uvx --default-index "${PIP_INDEX:-https://pypi.org/simple}" --from openai-whisper \
  whisper "$F" --model "$MODEL" --language en --output_dir "$OUT" --output_format txt --verbose False >/dev/null 2>&1
cat "$OUT/$(basename "${F%.*}").txt"
