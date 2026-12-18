#!/bin/bash
# 单句语音转文字（英语）
# 用法: scripts/asr.sh <音频文件.wav> [whisper模型]
# 模型默认 tiny.en（已缓存在 ~/.cache/whisper）；更大的模型首次会下载
set -euo pipefail
F="${1:?用法: asr.sh <音频文件> [模型]}"
MODEL="${2:-tiny.en}"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
uvx --index-url https://mirrors.aliyun.com/pypi/simple/ --from openai-whisper \
  whisper "$F" --model "$MODEL" --language en --output_dir "$OUT" --output_format txt --verbose False >/dev/null 2>&1
cat "$OUT/$(basename "${F%.*}").txt"
