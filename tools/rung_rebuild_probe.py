"""A1 §1.3-3 预演：按走势段切片重建线段中枢，检查是否每段都能重建出中枢。

只读探针，不改结构。两种切法：
  A) 纯切片：segments[rung.seg_start .. rung.seg_end]
  B) 带 1 根预热段：segments[rung.seg_start-1 .. rung.seg_end]，只保留核心完整落在段内的中枢

用途：在真正实施“16 个未升级跨段中枢按段内重建”前，先定位无法重建的走势段。
"""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chanstruct.config import ChanConfig          # noqa: E402
from chanstruct.engine import ChanEngine          # noqa: E402
from chanstruct.feed import CsvBarFeed            # noqa: E402
from chanstruct.pivot import PivotBuilder         # noqa: E402


def _build(cfg, segs, bars):
    pb = PivotBuilder(cfg, "L2", bars)
    for s in segs:
        pb.feed(s)
    return pb.pivots


def main() -> int:
    bars = list(CsvBarFeed(str(ROOT / "_work/sh000001_1m.csv")))
    cfg = ChanConfig()
    eng = ChanEngine(cfg)
    eng.rebuild(bars)
    segs = eng.segments.segments
    cfg2 = dataclasses.replace(cfg, pivot_start_dt=None)

    print("rung | segs | A:无预热 | B:预热1根(核心在段内) | 升级覆盖 | 结论")
    blocked = []
    total_b = 0
    for r in eng.rungs.rungs:
        a, b = r.seg_start, r.seg_end
        pa = _build(cfg2, segs[a:b + 1], bars)
        lo = max(0, a - 1)
        pb = [p for p in _build(cfg2, segs[lo:b + 1], bars)
              if p.seg_start + lo >= a and p.seg_end + lo <= b]
        covered = r.sub_of_center is not None
        if not covered:
            total_b += len(pb)
        if not pb and not covered:
            blocked.append(r.idx)
        print(f"{r.idx:>4} | {b - a + 1:>4} | {len(pa):>7} | {len(pb):>21} | "
              f"{str(covered):>8} | {'无中枢且无升级' if (not pb and not covered) else ''}")
    print(f"blocked_rungs={blocked}")
    print(f"预演总数（7 升级 + 非升级段重建 B 切法）= {7 + total_b}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
