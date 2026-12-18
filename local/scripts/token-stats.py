#!/usr/bin/env python3
"""会话 token 统计（口径固定，数字必须连口径一起落盘 —— 见 RETRO-2026-12-18-session.md §7.4 准则 7）。

口径（改这个脚本 = 改口径 = 必须同步更新档案里的数字）：
  1. 累加字段：usage.input / usage.output / usage.cacheRead / usage.cacheWrite
  2. 只统计带 usage 的 assistant 消息（本机 provider 只在 assistant 消息上记 usage，两口径等价）
  3. 不去重、不按消息去重统计；每行 JSONL 计一条
  4. 消息角色取 message.role；content 为数组时把 text 块拼起来算字节

用法：
  .venv/bin/python local/scripts/token-stats.py <messages.jsonl> [更多文件...]

历史教训：2026-12-18 上一轮复盘写下的 11,230,742 因为口径没落盘，复算只有 8,413,885（差 33%），已作废。
"""

import json
import sys
from collections import Counter


def scan(path):
    U = Counter()
    roles = Counter()
    tool_calls = 0
    tool_out_bytes = 0
    tool_out_count = 0
    max_tool = (0, '')
    thinking = 0
    lines = 0
    human = 0
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                m = json.loads(line)
            except Exception:
                continue
            lines += 1
            msg = m.get('message') if isinstance(m.get('message'), dict) else m
            role = msg.get('role') or 'unknown'
            roles[role] += 1
            u = msg.get('usage')
            if isinstance(u, dict) and role == 'assistant':
                for k in ('input', 'output', 'cacheRead', 'cacheWrite'):
                    v = u.get(k)
                    if isinstance(v, (int, float)):
                        U[k] += v
            c = msg.get('content')
            blocks = c if isinstance(c, list) else []
            txt = ''.join(str(x.get('text', '')) for x in blocks if isinstance(x, dict)) if blocks else str(c or '')
            if role == 'assistant':
                for x in blocks:
                    if not isinstance(x, dict):
                        continue
                    t = x.get('type') or ''
                    if t in ('thinking', 'reasoning'):
                        thinking += 1
                    if t in ('toolCall', 'tool_call', 'toolUse', 'tool_use') or x.get('toolCallId'):
                        tool_calls += 1
            if role == 'toolResult':
                b = len(txt.encode('utf-8'))
                tool_out_bytes += b
                tool_out_count += 1
                if b > max_tool[0]:
                    max_tool = (b, txt[:60].replace(chr(10), ' '))
            if role == 'user' and txt.strip() and not txt.strip().startswith('<'):
                human += 1
    total = U['input'] + U['output'] + U['cacheRead'] + U['cacheWrite']
    return dict(U), total, roles, lines, tool_calls, tool_out_bytes, tool_out_count, max_tool, thinking, human


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    agg = Counter()
    for p in sys.argv[1:]:
        U, total, roles, lines, tc, tb, tcnt, mx, th, hm = scan(p)
        print('FILE', p)
        print('  lines=%d roles=%s' % (lines, dict(roles)))
        print('  input=%d output=%d cacheRead=%d cacheWrite=%d TOTAL=%d cacheRead%%=%.1f'
              % (U['input'], U['output'], U['cacheRead'], U['cacheWrite'], total,
                 (100.0 * U['cacheRead'] / total) if total else 0))
        print('  tool_calls=%d tool_results=%d tool_out=%.1fKB max=%dB thinking=%d human_msgs=%d'
              % (tc, tcnt, tb / 1024.0, mx[0], th, hm))
        for k in ('input', 'output', 'cacheRead', 'cacheWrite'):
            agg[k] += U[k]
        agg['lines'] += lines
        agg['tool_calls'] += tc
        agg['tool_out'] += tb
        agg['human'] += hm
    gt = agg['input'] + agg['output'] + agg['cacheRead'] + agg['cacheWrite']
    print('TOTAL_ALL_FILES lines=%d input=%d output=%d cacheRead=%d TOTAL=%d cacheRead%%=%.1f tool_calls=%d tool_out=%.1fKB human_msgs=%d'
          % (agg['lines'], agg['input'], agg['output'], agg['cacheRead'], gt,
             (100.0 * agg['cacheRead'] / gt) if gt else 0, agg['tool_calls'], agg['tool_out'] / 1024.0, agg['human']))
    return 0


if __name__ == "__main__":
    sys.exit(main())
