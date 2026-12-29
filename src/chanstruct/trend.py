"""第 6 层前半：走势类型分解（R-TREND，2026-12-29 裁定）。

口径（v2.1 §5.3 D4 + §5.1，第 17/20 课）：
- **趋势** = 同级、相邻、区间分离且分离方向一致的中枢链，链长 ≥ 2；
- **盘整** = 链长 1；
- **无中枢** = 链长 0。

R-TREND 要点：
1. 方向取**分离方向**：`sep_up: b.zd > a.zg` / `sep_dn: b.zg < a.zd`，
   **不得**用 `center.direction`（进入段方向）门控成链——进入方向会交替，
   用它会系统性把趋势判成盘整；
2. 级别隔离：L3 与 L4 各自成链，不混级；
3. 首中枢（a，enter 方向）不作要求；`strict_a_match` / `b_depart_match`
   只作诊断字段，不作门；
4. 相邻 = 同级别序列中前后相邻且线段区间不重叠（`b.seg_start > a.seg_end`）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import ChanConfig
from .types import Pivot, Segment, Trend

TREND_RULE = ("同级 + 相邻 + 区间分离且分离方向一致 → 成链；链长>=2 趋势，"
              "=1 盘整，=0 无中枢（R-TREND）")


def _sep(a: Pivot, b: Pivot) -> Optional[str]:
    """分离方向：b 在 a 上方 → up；b 在 a 下方 → down；重叠 → None。"""
    if b.zd > a.zg:
        return "up"
    if b.zg < a.zd:
        return "down"
    return None


def trend_pair_diagnostics(pivots: Sequence[Pivot]) -> Dict[str, Any]:
    """相邻同级中枢对的四条判据 + 拒绝原因（只诊断，不改账本）。"""
    ordered = sorted(pivots, key=lambda p: (p.seg_start, p.seg_end, p.idx))
    rows: List[Dict[str, Any]] = []
    stats: Dict[str, int] = {}
    for a, b in zip(ordered, ordered[1:]):
        same_level = a.level == b.level
        adjacent = b.seg_start > a.seg_end
        sep = _sep(a, b) if same_level else None
        dir_consistent = a.direction == b.direction
        reject = None
        if not same_level:
            reject = "level"
        elif not adjacent:
            reject = "gap"
        elif sep is None:
            reject = "overlap"
        elif not dir_consistent:
            # 旧口径（enter 方向）会在此拒绝；R-TREND 不再据此拒绝
            reject = "direction_legacy"
        rows.append({
            "a": a.idx + 1, "b": b.idx + 1, "level": a.level,
            "a_span": [a.seg_start, a.seg_end], "b_span": [b.seg_start, b.seg_end],
            "same_level": same_level, "adjacent": adjacent,
            "separated": sep, "dir_consistent": dir_consistent,
            "reject_reason": reject,
            "chainable": reject in (None, "direction_legacy"),
        })
        key = reject or "chainable"
        stats[key] = stats.get(key, 0) + 1
    return {"pairs": rows, "trend_reject_stats": stats}


_RANK = {"L3": 3, "L4": 4}


def _crosses_higher(a: Pivot, b: Pivot, all_pivots: Sequence[Pivot]) -> bool:
    """a、b 之间是否夹着更高级别中枢（L4 夹在两 L3 之间 → L3 不得成链）。"""
    ra = _RANK.get(a.level, 0)
    return any(q.level != a.level and _RANK.get(q.level, 0) > ra
               and q.seg_start > a.seg_end and q.seg_end < b.seg_start
               for q in all_pivots)


def _chain(ordered: Sequence[Pivot],
           all_pivots: Sequence[Pivot] = ()) -> List[List[Tuple[Pivot, Optional[str]]]]:
    """按分离方向把同级别中枢串成链；每条链记录 (中枢, 与上一个的分离方向)。"""
    out: List[List[Tuple[Pivot, Optional[str]]]] = []
    cur: List[Tuple[Pivot, Optional[str]]] = []
    prev: Optional[Pivot] = None
    cur_sep: Optional[str] = None
    for p in ordered:
        if prev is None:
            cur, prev, cur_sep = [(p, None)], p, None
            continue
        adjacent = (p.seg_start > prev.seg_end
                    and not _crosses_higher(prev, p, all_pivots or ordered))
        sep = _sep(prev, p)
        if adjacent and sep is not None and (cur_sep is None or sep == cur_sep):
            cur_sep = sep
            cur.append((p, sep))
        else:
            out.append(cur)
            cur, cur_sep = [(p, None)], None
        prev = p
    if cur:
        out.append(cur)
    return out


def decompose(pivots: Sequence[Pivot], segments: Sequence[Segment],
              cfg: ChanConfig, level: str = "1m") -> List[Trend]:
    if not pivots:
        return []
    trends: List[Trend] = []
    gi = 0
    for lv in ("L3", "L4"):                      # 级别隔离：不混级成链
        rows = sorted((p for p in pivots if p.level == lv),
                      key=lambda p: (p.seg_start, p.seg_end, p.idx))
        for group in _chain(rows, pivots):
            members = [p for p, _ in group]
            seps = [s for _, s in group if s]
            direction = seps[0] if seps else members[0].direction
            first, last = members[0], members[-1]
            start = segments[first.seg_start].start if first.seg_start < len(segments) else None
            end = segments[last.seg_end].end if last.seg_end < len(segments) else None
            kind = "trend" if len(members) >= cfg.trend_min_pivots else "consolidation"
            trends.append(Trend(
                idx=gi,
                kind=kind,
                direction=direction,
                level=lv,
                pivots=[p.idx for p in members],
                start=start,
                end=end,
                born_at=first.born_at,
                confirmed_at=last.confirmed_at,
                tentative=any(p.tentative for p in members),
                evidence={
                    "rule": TREND_RULE,
                    "pivot_bands": [[p.dd, p.gg] for p in members],
                    "seg_spans": [[p.seg_start, p.seg_end] for p in members],
                    "seps": seps,
                    "a_enter_direction": first.direction,
                    "b_depart_direction": last.direction,
                    # 诊断：旧 enter 方向门控会不会拒掉这条链（不得作门）
                    "strict_a_match": first.direction == direction,
                    "b_depart_match": last.direction == direction,
                    "config_hash": cfg.hash,
                },
            ))
            gi += 1
    return trends


def trend_chain_violations(trends: Sequence[Trend],
                           pivots: Sequence[Pivot]) -> List[Dict[str, Any]]:
    """断言 trend 链合法：同级、相邻、分离且分离方向一致、链长 >= 2。

    R-TREND：方向只取分离方向；进入段方向（center.direction）不参与门控，
    因此 `dir_consistent=False` 的相邻同向分离中枢必须成链，不得被拒。
    """
    by_id = {p.idx: p for p in pivots}
    out: List[Dict[str, Any]] = []
    for t in trends:
        ms = [by_id[i] for i in t.pivots if i in by_id]
        if len(ms) != len(t.pivots):
            out.append({"rule": "T-CHAIN", "trend": t.idx, "reason": "引用了不存在的中枢"})
            continue
        if t.level not in ("L3", "L4"):
            out.append({"rule": "T-CHAIN", "trend": t.idx, "reason": f"级别未隔离：{t.level}"})
        if t.kind == "trend" and len(ms) < 2:
            out.append({"rule": "T-CHAIN", "trend": t.idx, "reason": "趋势链长 < 2"})
        if t.kind == "consolidation" and len(ms) != 1:
            out.append({"rule": "T-CHAIN", "trend": t.idx, "reason": "盘整链长 != 1"})
        for a, b in zip(ms, ms[1:]):
            if a.level != b.level or a.level != t.level:
                out.append({"rule": "T-CHAIN", "trend": t.idx,
                            "reason": "混级成链", "a": a.idx + 1, "b": b.idx + 1})
            if b.seg_start <= a.seg_end:
                out.append({"rule": "T-CHAIN", "trend": t.idx, "reason": "不相邻（区间相交）",
                            "a": a.idx + 1, "b": b.idx + 1})
            sep = _sep(a, b)
            if sep is None:
                out.append({"rule": "T-CHAIN", "trend": t.idx, "reason": "未分离",
                            "a": a.idx + 1, "b": b.idx + 1})
            elif sep != t.direction:
                out.append({"rule": "T-CHAIN", "trend": t.idx, "reason": "分离方向与趋势不一致",
                            "a": a.idx + 1, "b": b.idx + 1, "sep": sep})
    return out
