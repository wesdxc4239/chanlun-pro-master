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
from .gates import StructureGateError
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


def _incoming_seps(ordered: Sequence[Pivot]) -> List[Optional[str]]:
    """每个中枢相对前一个同级中枢的分离方向（链首的方向标签用）。"""
    return [None] + [_sep(a, b) for a, b in zip(ordered, ordered[1:])]


def decompose(pivots: Sequence[Pivot], segments: Sequence[Segment],
              cfg: ChanConfig, level: str = "1m") -> List[Trend]:
    if not pivots:
        return []
    trends: List[Trend] = []
    gi = 0
    for lv in ("L3", "L4"):                      # 级别隔离：不混级成链
        rows = sorted((p for p in pivots if p.level == lv),
                      key=lambda p: (p.seg_start, p.seg_end, p.idx))
        inc = _incoming_seps(rows)
        start_of = {p.idx: i for i, p in enumerate(rows)}
        for group in _chain(rows, pivots):
            members = [p for p, _ in group]
            seps = [s for _, s in group if s]
            first_i = start_of[members[0].idx]
            direction = seps[0] if seps else (inc[first_i] or members[0].direction)
            first, last = members[0], members[-1]
            start = segments[first.seg_start].start if first.seg_start < len(segments) else None
            end = segments[last.seg_end].end if last.seg_end < len(segments) else None
            kind = "trend" if len(members) >= cfg.trend_min_pivots else "consolidation"
            nxt_rows = [p for p in rows if p.seg_start > members[-1].seg_end]
            nxt = min(nxt_rows, key=lambda p: p.seg_start) if nxt_rows else None
            closed_by_turn = bool(nxt is not None and _sep(members[-1], nxt) not in (None, direction))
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
                    "closed_by_turn": closed_by_turn,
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


# ---------------------------------------------------------------- R-TURN（2026-12-29）
def chain_membership(trends: Sequence[Trend],
                     pivots: Sequence[Pivot]) -> Dict[str, Any]:
    """每中枢的链归属：chain_id / role(first/mid/last/only)，并统计冲突。"""
    rows: Dict[int, Dict[str, Any]] = {}
    conflict: List[Dict[str, Any]] = []
    for t in trends:
        n = len(t.pivots)
        for k, pid in enumerate(t.pivots):
            role = "only" if n == 1 else ("first" if k == 0 else
                                          ("last" if k == n - 1 else "mid"))
            if pid in rows:
                conflict.append({"pivot": pid + 1, "chains": [rows[pid]["chain_id"], t.idx]})
                continue
            rows[pid] = {"chain_id": t.idx, "role": role, "level": t.level,
                         "kind": t.kind, "direction": t.direction, "len": n}
    missing = [p.idx + 1 for p in pivots if p.idx not in rows]
    return {"membership": {f"P{k + 1}": v for k, v in sorted(rows.items())},
            "conflicts": conflict, "membership_conflicts": len(conflict),
            "missing": missing}


def _turns_scan(pivots: Sequence[Pivot], trends: Sequence[Trend]):
    """三元组扫描：前一对与后一对都非 overlap 且方向相反 → 中间中枢是转折候选。"""
    mem = chain_membership(trends, pivots)["membership"]
    by_chain = {t.idx: t for t in trends}

    def _chain_of(pid: int) -> Dict[str, Any]:
        m = mem.get(f"P{pid + 1}")
        c = by_chain.get(m["chain_id"]) if m else None
        if c is None:
            return {"id": None, "dir": None, "len": 0, "kind": None}
        return {"id": c.idx, "dir": c.direction, "len": len(c.pivots), "kind": c.kind}

    turns: List[Dict[str, Any]] = []
    heads: List[Dict[str, Any]] = []
    for lv in ("L3", "L4"):
        rows = sorted((p for p in pivots if p.level == lv),
                      key=lambda p: (p.seg_start, p.seg_end, p.idx))
        for a, b, c in zip(rows, rows[1:], rows[2:]):
            s1, s2 = _sep(a, b), _sep(b, c)
            if s1 is None or s2 is None or s1 == s2:
                continue
            prev, nxt = _chain_of(b.idx), _chain_of(c.idx)
            row = {
                "turn_center": f"P{b.idx + 1}",
                "level": lv,
                "turn_span": [b.seg_start + 1, b.seg_end + 1],
                "prev_sep": s1, "next_sep": s2,
                "prev_chain": prev, "next_chain": nxt,
                "kept_by": "prev",
                "loser_becomes": "new_chain_head",
                "next_chain_kind": nxt["kind"],
                "was_conflict": True,
            }
            m = mem.get(f"P{b.idx + 1}") or {}
            if prev["len"] >= 2 and m.get("role") == "last":
                turns.append(row)          # R-TURN 转折中枢：归先成的链（末中枢）
            else:
                row["note"] = "链首反向（非转折中枢，归后链）"
                heads.append(row)          # 链首反向：只作诊断
    return turns, heads


def chain_turns(pivots: Sequence[Pivot], trends: Sequence[Trend]) -> List[Dict[str, Any]]:
    """R-TURN 转折点：三元组反向 **且** 该中枢是长度≥2 链的末中枢。"""
    return _turns_scan(pivots, trends)[0]


def chain_head_reversals(pivots: Sequence[Pivot],
                         trends: Sequence[Trend]) -> List[Dict[str, Any]]:
    """诊断：三元组反向但该中枢是链首（不属先成链，归后链）。"""
    return _turns_scan(pivots, trends)[1]


def chain_cross_rung(trends: Sequence[Trend], pivots: Sequence[Pivot],
                     rungs: Sequence[Any]) -> List[Dict[str, Any]]:
    """诊断（只报不断）：L3 链跨 rung 时列出 chain_id / rungs / dir vs rung.dir。"""
    by_id = {p.idx: p for p in pivots}
    out: List[Dict[str, Any]] = []
    for t in trends:
        if t.level != "L3" or len(t.pivots) < 2:
            continue
        ms = [by_id[i] for i in t.pivots if i in by_id]
        hit = []
        for p in ms:
            for r in rungs:
                if r.seg_start <= p.seg_start <= r.seg_end and r.idx not in [x[0] for x in hit]:
                    hit.append((r.idx, r.direction))
        if len(hit) > 1:
            out.append({"chain_id": t.idx, "dir": t.direction, "len": len(ms),
                        "rungs": [x[0] for x in hit],
                        "rung_dirs": [x[1] for x in hit],
                        "dir_mismatch": [x[0] for x in hit if x[1] != t.direction]})
    return out


def chain_gate_violations(trends: Sequence[Trend], pivots: Sequence[Pivot],
                          membership: Dict[str, Any]) -> List[Dict[str, Any]]:
    """G9：链成员互斥；每个中枢恰属 1 条链；链内按时间连续且分离方向一致。"""
    out: List[Dict[str, Any]] = []
    for c in membership["conflicts"]:
        out.append({"rule": "G9", "reason": "同一中枢属于多条链", **c})
    for pid in membership["missing"]:
        out.append({"rule": "G9", "reason": "中枢不属于任何链", "pivot": pid})
    for t in trends:
        if t.level not in ("L3", "L4"):
            out.append({"rule": "G9", "trend": t.idx, "reason": "级别未隔离"})
        ms = [p for p in pivots if p.idx in t.pivots]
        ms.sort(key=lambda p: p.seg_start)
        if [p.idx for p in ms] != list(t.pivots):
            out.append({"rule": "G9", "trend": t.idx, "reason": "链内未按时间排序"})
        for a, b in zip(ms, ms[1:]):
            if a.level != b.level or a.level != t.level:
                out.append({"rule": "G9", "trend": t.idx, "reason": "混级成链"})
            if b.seg_start <= a.seg_end:
                out.append({"rule": "G9", "trend": t.idx, "reason": "链内不相邻"})
            sep = _sep(a, b)
            if sep is None or sep != t.direction:
                out.append({"rule": "G9", "trend": t.idx, "reason": "分离方向不一致"})
    return out


def assert_chain_gate(trends: Sequence[Trend], pivots: Sequence[Pivot]) -> Dict[str, Any]:
    """G9 阻断式：返回 {membership, turns, violations, cross_rung}。"""
    mem = chain_membership(trends, pivots)
    v = chain_gate_violations(trends, pivots, mem)
    if v:
        raise StructureGateError("G9_CHAIN", f"链归属违规 {len(v)} 条", {"first": v[0]})
    return {"membership": mem, "turns": chain_turns(pivots, trends),
            "violations": v, "cross_rung": []}
