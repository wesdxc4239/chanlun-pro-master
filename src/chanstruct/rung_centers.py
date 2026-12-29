"""A1 1.4（2026-12-29）：按走势段切片重建线段中枢。

规则（发起人 1.4）：
1. rung 1 无前一段可借：center_count=0、boundary="sample_start"、
   centerless_reason="no_enter_segment"，只记录不计数；
2. enter_seg 可跨 rung 借前一段，不要求 ⊆ rung；但中枢的 seg_start..seg_end
   （核心 + 延伸）必须 ⊆ rung；
3. 7 个升级中枢保持单对象、不重建、不重复计数；按段内重建出的中枢若整段落在
   某个升级中枢范围内，标 sub_of_center（不计数）；
4. 同段中枢重建结果若与原中枢完全一致（段区间 + 四值），沿用原 id。
"""
from __future__ import annotations

import dataclasses
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import ChanConfig
from .pivot import PivotBuilder, refresh_upgrade
from .types import Bar, Pivot, Rung, Segment


def _key(p: Pivot) -> Tuple:
    return (p.seg_start, p.seg_end, round(p.zg, 6), round(p.zd, 6),
            round(p.gg, 6), round(p.dd, 6))


def _shift(p: Pivot, off: int) -> None:
    """把切片内的局部下标换成全局线段下标。"""
    p.seg_start += off
    p.seg_end += off
    if p.enter_seg is not None:
        p.enter_seg += off
    if p.leave_seg is not None:
        p.leave_seg += off
    ev = p.evidence
    for k in ("segments", "extend_segs"):
        if ev.get(k):
            ev[k] = [i + off for i in ev[k]]
    for k in ("enter_seg", "close_seg"):
        if ev.get(k) is not None:
            ev[k] += off
    tp = ev.get("third_point")
    if tp and tp.get("seg") is not None:
        tp["seg"] += off
    for st in ev.get("state_path", []):
        if st.get("seg") is not None:
            st["seg"] += off


def _overlap_zg_zd(segs: Sequence[Segment]) -> Tuple[Optional[float], Optional[float]]:
    if not segs:
        return None, None
    return (min(s.high for s in segs), max(s.low for s in segs))


def rebuild_centers_by_rung(
    cfg: ChanConfig,
    bars: Optional[Sequence[Bar]],
    segments: Sequence[Segment],
    rungs: Sequence[Rung],
    originals: Sequence[Pivot],
) -> Tuple[List[Pivot], Dict[int, Dict[str, Any]]]:
    """返回（重建后的中枢账本, 每个 rung 的诊断）。

    账本 = 7 个升级中枢（单对象）+ 各 rung 内计数的 L3 中枢；
    落在升级中枢范围内的段内中枢标 sub_of_center，不计数。
    """
    upgrades = [p for p in originals if p.level_up]
    upgrade_keys = {_key(u) for u in upgrades}
    orig_by_key: Dict[Tuple, Pivot] = {}
    for p in originals:
        if not p.level_up:
            orig_by_key.setdefault(_key(p), p)

    cfg2 = dataclasses.replace(cfg, pivot_start_dt=None)
    used_orig: set = set()
    locals_: List[Pivot] = []
    diag: Dict[int, Dict[str, Any]] = {}

    for r in rungs:
        lo = max(0, r.seg_start - 1)
        ps = PivotBuilder.rebuild(cfg2, "L2", bars, segments[lo:r.seg_end + 1])
        kept: List[Pivot] = []
        for p in ps:
            _shift(p, lo)
            if p.seg_start < r.seg_start or p.seg_end > r.seg_end:
                continue                      # 核心+延伸必须 ⊆ rung；enter 可在外
            if _key(p) in upgrade_keys:
                continue                      # 与升级中枢完全同一对象：不重复造
            p.evidence["config_hash"] = cfg.hash
            p.evidence["level_source"] = "L2"
            p.evidence["rung"] = r.idx
            # 1.4 统一规则：任何线段中枢 seg_count>=9 都升 L4（含段内重建出来的），
            # 只改级别/归属，不改 id 与四值。
            refresh_upgrade(p)
            p.sub_of_center = None
            kept.append(p)
        locals_.extend(kept)

    # ---------------- id 分配（沿用 1B-2 编号，升级不改 id） ----------------
    # 1B-2 的编号顺序：先分“旧升级范围内之外”的段内中枢，再分其子段。
    # 这里用旧升级集合复现同一顺序，保证统一升级后 P44/P49/P58 的 id 不变。
    legacy_sub = {}
    for p in locals_:
        legacy_sub[id(p)] = next(
            (u for u in upgrades
             if p.seg_start >= u.seg_start and p.seg_end <= u.seg_end), None)
    next_id = max((p.idx for p in originals), default=-1) + 1
    used_orig: set = set(p.idx for p in upgrades)
    for p in sorted((x for x in locals_ if legacy_sub[id(x)] is None),
                    key=lambda p: (p.seg_start, p.seg_end)):
        key = _key(p)
        old = orig_by_key.get(key)
        if old is not None and old.idx not in used_orig:
            p.idx = old.idx
            used_orig.add(old.idx)
        else:
            p.idx = next_id
            next_id += 1
    for p in sorted((x for x in locals_ if legacy_sub[id(x)] is not None),
                    key=lambda p: (p.seg_start, p.seg_end)):
        p.idx = next_id
        next_id += 1

    # ---------------- 归属：非升级中枢若整段落在升级中枢内，标 sub ----------------
    upgrades_all = list(upgrades) + [p for p in locals_ if p.level_up]
    for p in locals_:
        if p.level_up:
            p.sub_of_center = None
            continue
        holder = next((u for u in upgrades_all
                       if p.seg_start >= u.seg_start and p.seg_end <= u.seg_end), None)
        p.sub_of_center = (holder.idx + 1) if holder is not None else None

    for r in rungs:
        kept = [p for p in locals_ if p.evidence.get("rung") == r.idx]
        diag[r.idx] = {
            "center_count": sum(1 for p in kept if p.sub_of_center is None),
            "sub_centers": [p for p in kept if p.sub_of_center is not None],
            "centers": kept,
        }

    # ---------------- rung 诊断 ----------------
    apply_rung_diag(rungs, diag, segments)

    ledger = sorted(list(upgrades) + locals_, key=lambda p: (p.seg_start, p.seg_end, p.idx))
    return ledger, diag


def apply_rung_diag(rungs: Sequence[Rung], diag: Dict[int, Dict[str, Any]],
                    segments: Sequence[Segment]) -> None:
    """把段内重建诊断写回 rung（二次重建 rung 后需要重新贴一次）。"""
    for r in rungs:
        d = diag.get(r.idx, {"center_count": 0})
        r.center_count = d["center_count"]
        if r.sub_of_center is not None:
            r.boundary = None
            r.centerless_reason = None if r.center_count else "sub_of_upgraded_center"
            r.boundary_overlap = None
            continue
        if r.idx == 1 and r.seg_start == 0:
            r.boundary = "sample_start"
            if r.center_count == 0:
                r.centerless_reason = "no_enter_segment"
                zg, zd = _overlap_zg_zd(segments[r.seg_start:r.seg_end + 1])
                r.boundary_overlap = {"segs": list(range(r.seg_start, r.seg_end + 1)),
                                      "zg": round(zg, 2) if zg is not None else None,
                                      "zd": round(zd, 2) if zd is not None else None,
                                      "counted": False}
        elif r.tentative:
            r.boundary = "tentative_tail"
            r.centerless_reason = None
            r.boundary_overlap = None
        else:
            r.boundary = None
            r.centerless_reason = None
            r.boundary_overlap = None
