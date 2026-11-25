"""第 6 层前半：走势类型分解。

趋势 = 至少两个同级别中枢，其波动区间 GG/DD 无重叠，且中枢方向一致；
盘整 = 只有一个中枢。
"""
from __future__ import annotations

from typing import List, Sequence

from .config import ChanConfig
from .types import Pivot, Segment, Trend


def _bands_overlap(a: Pivot, b: Pivot) -> bool:
    return not (a.dd > b.gg or a.gg < b.dd)


def decompose(pivots: Sequence[Pivot], segments: Sequence[Segment], cfg: ChanConfig, level: str = "1m") -> List[Trend]:
    if not pivots:
        return []
    groups: List[List[Pivot]] = [[pivots[0]]]
    for p in list(pivots)[1:]:
        prev = groups[-1][-1]
        if p.direction == prev.direction and not _bands_overlap(p, prev):
            groups[-1].append(p)
        else:
            groups.append([p])

    trends: List[Trend] = []
    for gi, group in enumerate(groups):
        first, last = group[0], group[-1]
        start = segments[first.seg_start].start if first.seg_start < len(segments) else None
        end = segments[last.seg_end].end if last.seg_end < len(segments) else None
        kind = "trend" if len(group) >= cfg.trend_min_pivots else "consolidation"
        trends.append(
            Trend(
                idx=gi,
                kind=kind,
                direction=first.direction,
                level=level,
                pivots=[p.idx for p in group],
                start=start,
                end=end,
                born_at=first.born_at,
                confirmed_at=last.confirmed_at,
                tentative=any(p.tentative for p in group),
                evidence={
                    "rule": "趋势: >=2 同向中枢且 GG/DD 无重叠；盘整: 1 个中枢",
                    "pivot_bands": [[p.dd, p.gg] for p in group],
                    "config_hash": cfg.hash,
                },
            )
        )
    return trends
