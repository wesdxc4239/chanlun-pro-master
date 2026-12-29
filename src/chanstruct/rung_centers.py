"""A1 1.4（2026-12-29）：按走势段切片重建线段中枢。

规则（发起人 1.4）：
1. rung 1 无前一段可借：center_count=0、boundary="sample_start"、
   centerless_reason="no_enter_segment"，只记录不计数；
2. enter_seg 可跨 rung 借前一段，不要求 ⊆ rung；但中枢的 seg_start..seg_end
   （核心 + 延伸）必须 ⊆ rung；
3. 7 个升级中枢保持单对象、不重建、不重复计数；按段内重建出的中枢若整段落在
   某个升级中枢范围内，标 sub_of_center（不计数）；
4. 同段中枢重建结果若与原中枢完全一致（段区间 + 四值），沿用原 id。

PR1.5-1B-5（2026-12-29 发起人裁定）追加三条规则，只约束 L4（seg_count>=9）：
- R-CORE：rung 线段数>=4 时核心只能从第 2 条线段起算，`ss[0]` 作进入段且必须与
  rung 同向；一段不能既是进入段又是核心首段。rung 恰 3 段才允许借上一 rung 末段。
- R-COVER：L4 吸收的线段（核心+延伸，不含进入段）标 `owned_by=<center_id>`，
  同一线段只能有一个 owner；rung 被完全覆盖时 0 自有中枢，标 `sub_of_center`。
- R-EXT：延伸按 [ZD,ZG] 连续吸收到第一根完全离开的线段；升级后跨 rung 必须吸收完，
  `seg_count` 不含进入段、不含封口段。
- 同一中枢被建两次（核移重复 / 范围被吞）只保留一个，删除必须写 `dedupe.removed`
  审计事件，不得静默。
"""
from __future__ import annotations

import dataclasses
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import ChanConfig
from .gates import StructureGateError
from .pivot import PivotBuilder, refresh_upgrade
from .types import Bar, Pivot, Rung, Segment

RULING_ID = "PR1.5-1B-5-20261229"
DEDUPE_REMOVED = "dedupe.removed"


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


def absorbed_range(p: Pivot) -> Tuple[int, int]:
    """R-EXT：吸收范围 = 核心 + 延伸（不含进入段、不含封口段），左闭右闭。"""
    close = p.evidence.get("close_seg")
    end = close if close is not None else p.seg_end
    return p.seg_start, end


def _core_span(p: Pivot) -> List[int]:
    """期初 3 段（对外编号 1 起）。"""
    return [p.seg_start + 1, p.seg_start + 3]


def _rung_of(rungs: Sequence[Rung], seg: int) -> Optional[Rung]:
    for r in rungs:
        if r.seg_start <= seg <= r.seg_end:
            return r
    return None


def _duplicate_reason(a: Pivot, b: Pivot, rungs: Sequence[Rung]) -> Optional[str]:
    """a 是否与 b 是「同一中枢被建两次」；返回 reason 或 None。"""
    a0, a1 = absorbed_range(a)
    b0, b1 = absorbed_range(b)
    same_range = abs(a.zg - b.zg) < 1e-9 and abs(a.zd - b.zd) < 1e-9
    # R-CORE：b 的进入段就是 a 的核心首段，且 a 的核心整体被 b 吞掉。
    if (same_range and a.seg_start == b.enter_seg and a.seg_start + 1 == b.seg_start
            and a1 <= b1):
        r = _rung_of(rungs, b.seg_start)
        if r is None or b.direction == r.direction:
            return "duplicate_core_shift"
    # R-COVER：a 的吸收范围整段落在 b 的吸收范围内。
    if a0 >= b0 and a1 <= b1 and (a0, a1) != (b0, b1):
        return "duplicate_owned_range"
    return None


def resolve_duplicates(pivots: Sequence[Pivot],
                       rungs: Sequence[Rung]) -> Tuple[List[Pivot], List[Dict[str, Any]]]:
    """R-CORE/R-COVER：同一中枢被建两次只保留一个。

    只对 L4（level_up）生效：段内重建出来的 L3 允许与 L4 部分相邻/相交，
    但任一 L4 不得再与另一个 L4 同源重复。删除写 `dedupe.removed` 事件。
    """
    ups = sorted((p for p in pivots if getattr(p, "level_up", False)),
                 key=lambda p: (p.seg_start, p.seg_end, p.idx))
    removed: Dict[int, Pivot] = {}
    events: List[Dict[str, Any]] = []
    for a in ups:
        if a.idx in removed:
            continue
        for b in ups:
            if b.idx == a.idx or b.idx in removed:
                continue
            why = _duplicate_reason(a, b, rungs)
            if why is None:
                continue
            a0, a1 = absorbed_range(a)
            b0, b1 = absorbed_range(b)
            same = abs(a.zg - b.zg) < 1e-9 and abs(a.zd - b.zd) < 1e-9
            removed[a.idx] = b
            events.append({
                "event": DEDUPE_REMOVED,
                "removed": f"P{a.idx + 1}",
                "kept": f"P{b.idx + 1}",
                "reason": why,
                "core_removed": _core_span(a),
                "core_kept": _core_span(b),
                "same_zg_zd": [round(a.zg, 2), round(a.zd, 2)] if same else None,
                "removed_zg_zd": [round(a.zg, 2), round(a.zd, 2)],
                "kept_zg_zd": [round(b.zg, 2), round(b.zd, 2)],
                "absorbed_removed": [a0 + 1, a1 + 1],
                "absorbed_kept": [b0 + 1, b1 + 1],
                "seg_count_removed": int(a.seg_count),
                "seg_count_kept": int(b.seg_count),
                "rule": "R-CORE/R-COVER",
                "ruling": RULING_ID,
            })
            break
    kept = [p for p in pivots if p.idx not in removed]
    return kept, events


def assign_owned(segments: Sequence[Segment],
                 pivots: Sequence[Pivot]) -> Dict[int, int]:
    """R-COVER：把 L4 吸收的线段标 `owned_by`；同一线段只能有一个 owner。"""
    for s in segments:
        s.owned_by = None
    owners: Dict[int, int] = {}
    for p in pivots:
        if not getattr(p, "level_up", False):
            continue
        s0, s1 = absorbed_range(p)
        for i in range(s0, min(s1, len(segments) - 1) + 1):
            prev = owners.get(i)
            if prev is not None and prev != p.idx + 1:
                raise StructureGateError(
                    "R_COVER_OWNED_TWICE",
                    f"seg{i} 被 P{prev} 与 P{p.idx + 1} 同时吸收",
                    {"seg": i, "owners": [prev, p.idx + 1]})
            owners[i] = p.idx + 1
            segments[i].owned_by = p.idx + 1
    return owners


def rebuild_centers_by_rung(
    cfg: ChanConfig,
    bars: Optional[Sequence[Bar]],
    segments: Sequence[Segment],
    rungs: Sequence[Rung],
    originals: Sequence[Pivot],
) -> Tuple[List[Pivot], Dict[int, Dict[str, Any]], List[Dict[str, Any]]]:
    """返回（重建后的中枢账本, 每个 rung 的诊断, dedupe 审计事件）。

    账本 = 升级中枢（单对象）+ 各 rung 内计数的 L3 中枢；
    落在升级中枢范围内的段内中枢标 sub_of_center，不计数。
    """
    upgrades = [p for p in originals if p.level_up]
    upgrade_keys = {_key(u) for u in upgrades}
    orig_by_key: Dict[Tuple, Pivot] = {}
    for p in originals:
        if not p.level_up:
            orig_by_key.setdefault(_key(p), p)

    cfg2 = dataclasses.replace(cfg, pivot_start_dt=None)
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

    # ---------------- 去重：同一中枢被建两次（R-CORE / R-COVER） ----------------
    raw = list(upgrades) + locals_
    ledger, events = resolve_duplicates(raw, rungs)

    # ---------------- 归属：非升级中枢若整段落在升级中枢内，标 sub ----------------
    upgrades_all = [p for p in ledger if p.level_up]
    for p in ledger:
        if p.level_up:
            p.sub_of_center = None
            continue
        holder = next((u for u in upgrades_all
                       if p.seg_start >= u.seg_start and p.seg_end <= u.seg_end), None)
        p.sub_of_center = (holder.idx + 1) if holder is not None else None

    # R-COVER：L4 吸收段标 owned_by（唯一）
    assign_owned(segments, ledger)

    for r in rungs:
        kept = [p for p in ledger if p.evidence.get("rung") == r.idx]
        diag[r.idx] = {
            "center_count": sum(1 for p in kept if p.sub_of_center is None),
            "sub_centers": [p for p in kept if p.sub_of_center is not None],
            "centers": kept,
        }

    # ---------------- rung 诊断 ----------------
    apply_rung_diag(rungs, diag, segments)

    ledger = sorted(ledger, key=lambda p: (p.seg_start, p.seg_end, p.idx))
    return ledger, diag, events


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
