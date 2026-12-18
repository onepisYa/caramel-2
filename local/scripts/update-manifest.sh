#!/bin/bash
# 从 HF API 重新生成权重校验清单（scripts/weights-manifest.tsv）
#
# 为什么要有这个脚本:
#   2026-12-18 实测事故 —— 手工把 sha256 抄进脚本时第 11 个字符写错
#   （把官方的 e 抄成 a），肉眼比对完全看不出来，只有机械校验能抓到。
#   因此: 哈希永远从 API 程序化生成，任何人都不许手抄。
#
# 用法: scripts/update-manifest.sh
# 环境: HF_REPO (默认 naklecha/caramel-2)
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
REPO="${HF_REPO:-naklecha/caramel-2}"
OUT="$SCRIPT_DIR/weights-manifest.tsv"
W="$PROJ/weights"
API="https://huggingface.co/api/models/$REPO?blobs=true"

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
curl -sf --max-time 60 "$API" -o "$TMP"

python3 - "$TMP" > "$OUT" <<'PYEOF'
import json, sys
api = sys.argv[1]
d = json.load(open(api))
want = ['config.json', 'tokenizer.json', 'model.safetensors', 'vocoder.safetensors', 'voices.safetensors']
by = {s['rfilename']: s for s in d.get('siblings', [])}
print('# caramel-2 权重校验清单 —— 由 scripts/update-manifest.sh 从 HF API 自动生成，请勿手改')
print('# 字段: 文件名<TAB>字节数<TAB>校验和<TAB>类型<TAB>参考来源')
for name in want:
    s = by.get(name)
    if not s:
        sys.exit('API 中缺少文件: ' + name)
    lfs = s.get('lfs') or {}
    size = lfs.get('size') or s.get('size')
    if lfs.get('sha256'):
        print('%s\t%d\t%s\tsha256\tHF-LFS' % (name, size, lfs['sha256']))
    else:
        print('%s\t%d\t%s\tgit-blob-sha1\tHF-blobId' % (name, size, s['blobId']))
PYEOF

echo "MANIFEST UPDATED $OUT"
cat "$OUT"
