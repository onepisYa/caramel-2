#!/bin/bash
# 校验 caramel-2 权重完整性
#
# 清单真源: scripts/weights-manifest.tsv（由 scripts/update-manifest.sh 从 HF API 程序化生成）
# 用法: scripts/verify-weights.sh [weights_dir]
# 输出: VERIFY <绝对路径> sha256=<16> PASS|FAIL | <契约摘要>
# 退出码: 0 = 全过；非 0 = 有文件缺失或校验和不符
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
W="${1:-$PROJ/weights}"
MAN="$SCRIPT_DIR/weights-manifest.tsv"

if [ ! -f "$MAN" ]; then
  echo "VERIFY $MAN sha256=-------- FAIL | 校验清单缺失，先跑 local/scripts/update-manifest.sh"
  exit 2
fi

rc=0
while IFS=$'\t' read -r name size want kind src; do
  [ -z "${name:-}" ] && continue
  case "$name" in \#*) continue ;; esac
  f="$W/$name"
  if [ ! -f "$f" ]; then
    echo "VERIFY $f sha256=-------- FAIL | 文件缺失"; rc=1; continue
  fi
  sz=$(stat -f %z "$f")
  if [ "$sz" != "$size" ]; then
    echo "VERIFY $f sha256=$(shasum -a 256 "$f" | cut -c1-16) FAIL | 字节数 $sz != 清单 $size"
    rc=1; continue
  fi
  if [ "$kind" = "sha256" ]; then
    got=$(shasum -a 256 "$f" | cut -d' ' -f1)
  else
    got=$(git hash-object "$f")
  fi
  if [ "$got" != "$want" ]; then
    echo "VERIFY $f sha256=${got:0:16} FAIL | $kind 与清单不符（期望 ${want:0:16}）"
    rc=1; continue
  fi
  echo "VERIFY $f sha256=${got:0:16} PASS | 字节数 $sz + $kind 与清单一致（来源 ${src}）"
done < "$MAN"
exit $rc
