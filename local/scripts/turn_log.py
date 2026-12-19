#!/usr/bin/env python3
"""试用调试日志：把每一轮对话的关键量写进 local/debug/，供事后复盘。

为什么要有：反馈常常是「声音小」「语气怪」这种主观描述，光有描述没法查。
这里把当轮的**可复现量**记下来：谁在答、首字多快、回复多长、合成几批、
音频响度多少 LUFS。下次反馈时对着日志就能定位。

日志写在 local/debug/（已被 .gitignore 排除），按天分文件，JSONL 便于 grep。
关闭：export CARAMEL_DEBUG=0
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

DEBUG_DIR = Path(__file__).resolve().parents[1] / "debug"
ENABLED = (os.environ.get("CARAMEL_DEBUG") or "1").strip() not in ("0", "off", "false", "no")


def log_path() -> Path:
    return DEBUG_DIR / ("turns-%s.jsonl" % time.strftime("%Y-%m-%d"))


def record(**fields) -> None:
    """追加一条记录。写失败不影响主流程。"""
    if not ENABLED:
        return
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        row = dict(fields)
        row.setdefault("ts", time.strftime("%Y-%m-%d %H:%M:%S"))
        with log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001
        pass


def audio_stats(samples, rate: int) -> dict:
    """音频的关键量：峰值 / RMS / LUFS（响度，最能说明「声音小」）。"""
    import numpy as np

    x = np.asarray(samples, dtype=np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    out = {"dur": round(len(x) / float(rate), 2)}
    if x.size == 0:
        return out
    out["peak"] = round(float(np.max(np.abs(x))), 4)
    out["rms"] = round(float(np.sqrt(np.mean(x ** 2))), 5)
    try:
        import pyloudnorm as pyln

        padded = np.pad(x, (0, max(0, round(rate * 0.4) - len(x))))
        out["lufs"] = round(float(pyln.Meter(rate).integrated_loudness(padded)), 2)
    except Exception:  # noqa: BLE001
        pass
    return out


def tail(n: int = 20) -> None:
    """打印最近 n 条记录（给人看）。"""
    files = sorted(DEBUG_DIR.glob("turns-*.jsonl"))
    if not files:
        print("没有日志")
        return
    rows = []
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    for row in rows[-n:]:
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    import sys

    n = 20
    if "--tail" in sys.argv:
        try:
            n = int(sys.argv[sys.argv.index("--tail") + 1])
        except (IndexError, ValueError):
            pass
    tail(n)
