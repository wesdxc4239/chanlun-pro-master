"""中枢结局与回抽重入诊断（2026-12-31 裁定：state 两态 + 第 20 课定理一/走势级别延续定理二）。

只加字段，不改账本：`state`、`level_up`、`seg_end`、`leave_seg`、`third_point`、
`seg_count` 一律不动；本模块只写 `outcome` / `covered_by` / `reentered_departures` /
`lv_up_candidate` 四个正交字段，并在 `assert_outcome_contract` 里做一致性断言。

口径：
- `outcome`：未封口 → `none`；已封口（有 `leave_seg`）且与**后续同级别中枢**的波动区间
  `[dd, gg]` 重叠（走势级别延续定理二）→ `expansion` 且 `covered_by` = 该中枢展示 id（`idx + 1`）；
  其余已封口中枢 → `trend_continue`。
- `reentered_departures`：离开段之后、下一个同级别中枢开始之前，线段价格区间与中枢区间
  `[zd, zg]` 重叠的诊断记录（`seg/bar/dt/lo/hi`）。它是事件诊断，**不写入 `leave_seg`**。
- `lv_up_candidate`：`seg_count >= 9` 但不满足走势级别延续定理二 → 只标记候选，**不改 `level_up`**，
  因而不影响 30 中枢 / 7 个 L4 的账本与 `structure_hash`。

「破坏成立 bar ≥ 回抽次级别走势确认 bar」只做统计（`confirmed_bar_would_move`），
不写回 `confirmed_at`，避免波及 19 条三类点与 20 条信号的时序字段。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

OUTCOMES = ("none", "trend_continue", "expansion")


def _band(p) -> tuple:
    return float(p.dd), float(p.gg)


def _overlap_ddgg(a, b) -> bool:
    """走势级别延续定理二：前后同级别中枢的**波动区间** [dd, gg] 重叠（含边界相接）。"""
    a_dd, a_gg = _band(a)
    b_dd, b_gg = _band(b)
    return not (b_dd > a_gg or b_gg < a_dd)


def _next_same_level(pivots: Sequence[Any], i: int):
    p = pivots[i]
    for q in pivots[i + 1:]:
        if q.level == p.level:
            return q
    return None


def _reentries(p, segments: Sequence[Any], stop: int) -> List[Dict[str, Any]]:
    """离开段之后、下一个同级别中枢开始之前，与 [zd, zg] 重叠的线段。"""
    if p.leave_seg is None:
        return []
    out: List[Dict[str, Any]] = []
    for j in range(int(p.leave_seg) + 1, min(len(segments), stop)):
        s = segments[j]
        sp, ep = float(s.start.price), float(s.end.price)
        lo, hi = min(sp, ep), max(sp, ep)
        if hi >= float(p.zd) and lo <= float(p.zg):
            out.append({"seg": int(s.idx), "bar": int(s.start.extreme_src),
                        "dt": s.start.dt.strftime("%Y-%m-%d %H:%M"),
                        "lo": round(lo, 2), "hi": round(hi, 2)})
    return out


def annotate_outcomes(pivots: Sequence[Any], segments: Sequence[Any]) -> Dict[str, Any]:
    """写入四个正交字段并返回统计（幂等；不返回账本以外的副作用）。"""
    reps: Dict[str, Any] = {"outcome": {}, "expansion": [], "trend_continue": [],
                            "none": [], "lv_up_candidate": [], "reentered": {},
                            "confirmed_bar_would_move": []}
    for i, p in enumerate(pivots):
        nxt = _next_same_level(pivots, i)
        stop = int(nxt.seg_start) if nxt is not None else len(segments)
        p.reentered_departures = _reentries(p, segments, stop)
        if p.leave_seg is None:
            p.outcome, p.covered_by = "none", None
        elif nxt is not None and _overlap_ddgg(p, nxt):
            p.outcome, p.covered_by = "expansion", int(nxt.idx) + 1
        else:
            p.outcome, p.covered_by = "trend_continue", None
        p.lv_up_candidate = bool(p.level_up) and p.outcome != "expansion"
        if p.lv_up_candidate:
            reps["lv_up_candidate"].append(p.idx + 1)
        reps["outcome"][p.idx + 1] = p.outcome
        reps[p.outcome].append(p.idx + 1)
        if p.reentered_departures:
            reps["reentered"][p.idx + 1] = len(p.reentered_departures)
        # 统计：若按「破坏成立 bar ≥ 回抽段确认 bar」修正，哪些中枢的 confirmed_at 会变。
        if p.reentered_departures and p.confirmed_at is not None:
            re_segs = {r["seg"] for r in p.reentered_departures}
            re_bars = [int(segments[j].confirmed_at) for j in sorted(re_segs)
                       if getattr(segments[j], "confirmed_at", None) is not None]
            if re_bars:
                want = max([int(p.confirmed_at)] + re_bars)
                if want > int(p.confirmed_at):
                    reps["confirmed_bar_would_move"].append(
                        {"pivot": p.idx + 1, "now": int(p.confirmed_at), "want": want})
    return reps


def assert_outcome_contract(pivots: Sequence[Any], segments: Sequence[Any]) -> None:
    """新守卫：结局字段与账本不变量一致，违反即抛错。

    1) `outcome` 只能取三值之一；`covered_by` 仅在 expansion 时非空且指向存在的同级别中枢；
    2) `reentered_departures` 非空 + 与后续同级别中枢波动区间重叠 → 必须 expansion + covered_by；
    3) `reentered_departures` 为空 → 不得凭空写 expansion（除走势级别延续定理二重叠外）；
    4) `lv_up_candidate` 只允许出现在「9 段但不满足走势级别延续定理二」的中枢上，且 `level_up` 原值不变；
    5) `reentered_departures` 不得写进 `leave_seg`（离开段仍是封口段）。
    """
    bad: List[Dict[str, Any]] = []
    for i, p in enumerate(pivots):
        nxt = _next_same_level(pivots, i)
        if p.outcome not in OUTCOMES:
            bad.append({"rule": "outcome-enum", "pivot": p.idx + 1, "value": p.outcome})
        if p.outcome == "expansion":
            if p.covered_by is None or nxt is None or p.covered_by != nxt.idx + 1:
                bad.append({"rule": "covered_by", "pivot": p.idx + 1,
                            "covered_by": p.covered_by})
            elif not _overlap_ddgg(p, nxt):
                bad.append({"rule": "expansion-without-overlap", "pivot": p.idx + 1})
        elif p.covered_by is not None:
            bad.append({"rule": "covered_by-without-expansion", "pivot": p.idx + 1,
                        "covered_by": p.covered_by})
        if p.reentered_departures:
            if p.leave_seg is None:
                bad.append({"rule": "reentry-without-departure", "pivot": p.idx + 1})
            if nxt is not None and _overlap_ddgg(p, nxt) and p.outcome != "expansion":
                bad.append({"rule": "reentry-overlap-must-expand", "pivot": p.idx + 1})
        if p.lv_up_candidate and not (p.seg_count >= 9 and p.outcome != "expansion"):
            bad.append({"rule": "lv_up_candidate", "pivot": p.idx + 1,
                        "seg_count": p.seg_count, "outcome": p.outcome})
        if p.reentered_departures and p.leave_seg is not None and any(
                int(r["seg"]) == int(p.leave_seg) for r in p.reentered_departures):
            bad.append({"rule": "reentry-overwrites-leave_seg", "pivot": p.idx + 1})
    if bad:
        raise ValueError(f"结局正交字段违规 {len(bad)} 条: {bad[:3]}")
