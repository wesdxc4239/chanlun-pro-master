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
RULING_ID_B6 = "PR1.5-1B-6-20261229"
DEDUPE_REMOVED = "dedupe.removed"
LEGACY_PHANTOM_IDS = {
    # (保留的 L4 编号, 幻影核心首段) -> 历史账本编号；只用于审计事件里的可读引用
    (5, 33): 34,      # P34：2026-12-29 裁定删除（跨级重复）
    (20, 126): 44,    # P44：1B-5 裁定删除
}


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


def _free_runs(r: Rung, owned: Dict[int, int]) -> List[Tuple[int, int]]:
    """P-1：rung 内连续未被 L4 占用的线段区间（闭区间，1 起/0 起混用见调用处）。"""
    runs: List[Tuple[int, int]] = []
    start: Optional[int] = None
    for i in range(r.seg_start, r.seg_end + 1):
        if i in owned:
            if start is not None:
                runs.append((start, i - 1))
                start = None
            continue
        if start is None:
            start = i
    if start is not None:
        runs.append((start, r.seg_end))
    return runs


def _phantom_core_shifts(cfg2: ChanConfig, bars: Optional[Sequence[Bar]],
                         segments: Sequence[Segment], rungs: Sequence[Rung],
                         upgrades: Sequence[Pivot]) -> List[Tuple[Pivot, Pivot]]:
    """P-1/R-CORE 审计：检测「进入段被当成核心首段」的幻影中枢（P34/P44 型）。

    按 L4 核心首段所在 rung 切片重建（与旧段内重建同一切法），只用于写
    `dedupe.removed`，不进入账本。
    """
    out: List[Tuple[Pivot, Pivot]] = []
    for u in upgrades:
        a = u.seg_start - 1
        if a < 1:
            continue
        r = _rung_of(rungs, a)
        if r is None or a != r.seg_start:
            continue                          # 幻影核心必须从某个 rung 的首段起算
        lo = a - 1
        ps = PivotBuilder.rebuild(cfg2, "L2", bars, segments[lo:r.seg_end + 1])
        if not ps:
            continue
        p = ps[0]
        _shift(p, lo)
        if (p.seg_start == a and p.seg_end <= r.seg_end
                and abs(p.zg - u.zg) < 1e-9 and abs(p.zd - u.zd) < 1e-9):
            out.append((p, u))
    return out


def _tag_refs(p: Pivot, segments: Sequence[Segment], owned: Dict[int, int]) -> None:
    """R-REF：enter/depart/seal 只做**只读引用**，若引用段属于某个 L4 就记 owner。

    引用段不写 `owned_by`、不进 seg_span/seg_count/GG/DD，也不产生 dedupe 事件。
    """
    for k in ("enter_seg_owner", "depart_seg_owner", "seal_seg_owner"):
        p.evidence.pop(k, None)

    def _ref(i: Optional[int]) -> Optional[Dict[str, Any]]:
        if i is None:
            return None
        o = owned.get(i)
        if o is None:
            return None
        return {"seg": i + 1, "center_id": o, "level": "L4"}

    if p.enter_seg is not None:
        r = _ref(p.enter_seg)
        if r:
            p.evidence["enter_seg_owner"] = r
    seal = (p.evidence.get("third_point") or {}).get("seg")
    if seal is None:
        seal = p.leave_seg
    if seal is not None:
        r = _ref(seal)
        if r:
            p.evidence["seal_seg_owner"] = dict(r)
            p.evidence["depart_seg_owner"] = dict(r)


def _seal_on_departure(cfg: ChanConfig, bars: Optional[Sequence[Bar]], p: Pivot,
                       segments: Sequence[Segment], free_end: int,
                       owned: Dict[int, int], lo: int) -> Optional[Pivot]:
    """R-REF：延伸循环之外，取第一条不与 [ZD,ZG] 重叠的段作 seal/depart 候选。

    - 若那条段与区间**重叠**（即延伸本可继续）：延伸到此为止，只截断不吸收；
      该段是 owned 段时记 `extension_blocked_by_owner`，否则记
      `extension_blocked_by_rung_boundary`（跨段延伸会破 G4，不上扩）。
    - 若不重叠：无论 owned 与否都照常封口并判三类点（引用角色豁免）。
    """
    nxt = free_end + 1
    if nxt >= len(segments):
        return None
    probe = PivotBuilder(cfg, "L2", bars)
    if probe._overlaps(p, segments[nxt]):
        owner = owned.get(nxt)
        if owner is not None:
            p.evidence["extension_blocked_by_owner"] = {
                "seg": nxt + 1, "center_id": owner, "level": "L4"}
        else:
            p.evidence["extension_blocked_by_rung_boundary"] = {"seg": nxt + 1}
        return None
    for q in PivotBuilder.rebuild(cfg, "L2", bars, segments[lo:nxt + 1]):
        _shift(q, lo)
        if q.seg_start != p.seg_start or abs(q.zg - p.zg) > 1e-9:
            continue
        if q.evidence.get("close_seg") is None:
            continue
        q.evidence["config_hash"] = p.evidence.get("config_hash")
        q.evidence["level_source"] = "L2"
        q.evidence["rung"] = p.evidence.get("rung")
        refresh_upgrade(q)
        return q
    return None


def rebuild_centers_by_rung(
    cfg: ChanConfig,
    bars: Optional[Sequence[Bar]],
    segments: Sequence[Segment],
    rungs: Sequence[Rung],
    originals: Sequence[Pivot],
) -> Tuple[List[Pivot], Dict[int, Dict[str, Any]], List[Dict[str, Any]]]:
    """返回（重建后的中枢账本, 每个 rung 的诊断, dedupe/invalid 审计事件）。

    P-1（2026-12-29 裁定）：先给 L4 的核心+延伸段写 `owned_by`；L3 只在
    `owned_by=null` 的 free 段上重建，吸收碰到 owned 段即中止；absorbed 仍含
    owned 段的候选一律丢弃并记 `center.invalid`（不再有 sub_of_center 对象）。
    """
    upgrades = [p for p in originals if p.level_up]
    upgrades, events = resolve_duplicates(upgrades, rungs)
    upgrade_keys = {_key(u) for u in upgrades}
    # R-COVER（段级）：L4 先占段，L3 只能落在 free 段
    assign_owned(segments, upgrades)
    owned = {i: s.owned_by for i, s in enumerate(segments) if s.owned_by is not None}

    cfg2 = dataclasses.replace(cfg, pivot_start_dt=None)
    # 审计：进入段被当成核心首段的幻影（P34/P44 型）——只记录，不进账本
    phantom_starts = set()
    for ph, u in _phantom_core_shifts(cfg2, bars, segments, rungs, upgrades):
        phantom_starts.add(ph.seg_start)
        cross = "+cross_level" if ph.level != u.level else ""
        legacy = LEGACY_PHANTOM_IDS.get((u.idx + 1, ph.seg_start))
        events.append({
            "event": DEDUPE_REMOVED,
            "removed": f"P{legacy}" if legacy else f"L3@seg{ph.seg_start + 1}-{ph.seg_end + 1}",
            "legacy_id": legacy,
            "removed_core": [ph.seg_start + 1, ph.seg_end + 1],
            "kept": f"P{u.idx + 1}",
            "reason": f"duplicate_core_shift{cross}",
            "core_removed": _core_span(ph),
            "core_kept": _core_span(u),
            "same_zg_zd": [round(ph.zg, 2), round(ph.zd, 2)],
            "enter": ph.enter_seg,
            "owned_segs": sorted(i + 1 for i in range(ph.seg_start, ph.seg_end + 1)
                                 if i in owned),
            "rule": "R-CORE/R-COVER",
            "ruling": RULING_ID_B6 if cross else RULING_ID,
        })

    orig_by_key: Dict[Tuple, Pivot] = {}
    for p in originals:
        if not p.level_up:
            orig_by_key.setdefault(_key(p), p)

    # ---- (1) 旧切片候选：只用于「编号锚定」与「被重建/被丢弃」审计 ----
    legacy: List[Pivot] = []
    for r in rungs:
        lo = max(0, r.seg_start - 1)
        for p in PivotBuilder.rebuild(cfg2, "L2", bars, segments[lo:r.seg_end + 1]):
            _shift(p, lo)
            if p.seg_start < r.seg_start or p.seg_end > r.seg_end:
                continue
            if _key(p) in upgrade_keys:
                continue
            p.evidence["rung"] = r.idx
            refresh_upgrade(p)
            legacy.append(p)

    next_id = max((p.idx for p in originals), default=-1) + 1
    used_orig: set = set(p.idx for p in upgrades)
    legacy_sub = {id(p): any(p.seg_start >= u.seg_start and p.seg_end <= u.seg_end
                             for u in upgrades) for p in legacy}
    for p in sorted((x for x in legacy if not legacy_sub[id(x)]),
                    key=lambda p: (p.seg_start, p.seg_end)):
        old = orig_by_key.get(_key(p))
        if old is not None and old.idx not in used_orig:
            p.idx = old.idx
            used_orig.add(old.idx)
        else:
            p.idx = next_id
            next_id += 1
    for p in sorted((x for x in legacy if legacy_sub[id(x)]),
                    key=lambda p: (p.seg_start, p.seg_end)):
        p.idx = next_id
        next_id += 1

    # ---- (2) free 段重建：真正的账本 L3 ----
    locals_: List[Pivot] = []
    diag: Dict[int, Dict[str, Any]] = {}
    blocked: List[Dict[str, Any]] = []
    for r in rungs:
        kept: List[Pivot] = []
        for a, b in _free_runs(r, owned):
            if b - a + 1 < 3:
                continue                      # free 段不足 3 根：成不了中枢
            lo = max(0, a - 1)                # enter 可借上一段（允许是 owned 段）
            ps = PivotBuilder.rebuild(cfg2, "L2", bars, segments[lo:b + 1])
            for p in ps:
                _shift(p, lo)
                if p.seg_start < a or p.seg_end > b:
                    continue                  # 核心+延伸只能落在 free 段内
                if _key(p) in upgrade_keys:
                    continue
                p.evidence["config_hash"] = cfg.hash
                p.evidence["level_source"] = "L2"
                p.evidence["rung"] = r.idx
                refresh_upgrade(p)
                p.sub_of_center = None
                s0, s1 = absorbed_range(p)
                bad = [i for i in range(s0, s1 + 1) if i in owned]
                if bad:                       # 理论上不会发生：free 段重建不会碰 owned
                    events.append({"event": "center.invalid", "rung": r.idx,
                                   "span": [s0 + 1, s1 + 1], "owned_segs": [i + 1 for i in bad],
                                   "reason": "absorbed_contains_owned",
                                   "rule": "R-COVER", "ruling": RULING_ID_B6})
                    continue
                # R-REF：延伸循环之外的封口段可引用 owned 段（只读，不计数）
                sealed = None
                if p.evidence.get("close_seg") is None:
                    sealed = _seal_on_departure(cfg2, bars, p, segments, b, owned, lo)
                if p.evidence.get("extension_blocked_by_owner"):
                    blocked.append({"rung": r.idx, "center_start": p.seg_start + 1,
                                    "free_end": b + 1,
                                    **p.evidence["extension_blocked_by_owner"]})
                q = sealed or p
                _tag_refs(q, segments, owned)
                kept.append(q)
        locals_.extend(kept)

    # R-REF：L4 自身的 enter/depart 也是只读引用（如 P5 的进入段属 P4）
    for u in upgrades:
        _tag_refs(u, segments, owned)
    for rec in blocked:
        rungs[rec["rung"]].evidence.setdefault("extension_blocked_by_owner", []).append(rec)

    # ---- (3) 编号继承：同 rung 同序位沿用上一账本编号（消失对象留空号） ----
    for r in rungs:
        old_rows = sorted((p for p in legacy
                           if p.evidence.get("rung") == r.idx and not p.level_up
                           and not legacy_sub[id(p)]),
                          key=lambda p: (p.seg_start, p.seg_end))
        new_rows = sorted((p for p in locals_ if p.evidence.get("rung") == r.idx),
                          key=lambda p: (p.seg_start, p.seg_end))
        for k, p in enumerate(new_rows):
            if k < len(old_rows):
                p.idx = old_rows[k].idx
            else:
                p.idx = next_id
                next_id += 1

    ledger = list(upgrades) + locals_
    for p in ledger:
        p.sub_of_center = None

    # ---- (4) 审计：旧候选被重建 / 被丢弃，逐条留痕 ----
    kept_spans = {(p.evidence.get("rung"), p.seg_start, p.seg_end) for p in locals_}
    for p in legacy:
        if p.level_up or p.seg_start in phantom_starts:
            continue                          # 幻影已记 dedupe.removed；升级另记
        if (p.evidence.get("rung"), p.seg_start, p.seg_end) in kept_spans:
            continue                          # 未变
        s0, s1 = absorbed_range(p)
        same_rung = [x for x in locals_ if x.evidence.get("rung") == p.evidence.get("rung")
                     and x.seg_start >= s0 and x.seg_end <= s1]
        events.append({
            "event": "center.rebuilt" if same_rung else "center.dropped",
            "rung": p.evidence.get("rung"),
            "legacy_id": f"P{p.idx + 1}",
            "old_span": [s0 + 1, s1 + 1],
            "new_span": ([same_rung[0].seg_start + 1, same_rung[0].seg_end + 1]
                         if same_rung else None),
            "owned_segs": sorted(i + 1 for i in range(s0, s1 + 1) if i in owned),
            "sub_of_upgraded": bool(legacy_sub[id(p)]),
            "reason": "rebuilt_on_free_runs" if same_rung else "absorbed_contains_owned",
            "rule": "R-COVER", "ruling": RULING_ID_B6,
        })

    # ---------------- rung 诊断 ----------------
    for r in rungs:
        kept = [p for p in locals_ if p.evidence.get("rung") == r.idx]
        diag[r.idx] = {"center_count": len(kept), "centers": kept}
    apply_rung_diag(rungs, diag, segments)

    ledger = sorted(ledger, key=lambda p: (p.seg_start, p.seg_end, p.idx))
    return ledger, diag, events


def apply_rung_diag(rungs: Sequence[Rung], diag: Dict[int, Dict[str, Any]],
                    segments: Sequence[Segment]) -> None:
    """把段内重建诊断写回 rung（二次重建 rung 后需要重新贴一次）。

    P-1：`covered_by` = 本 rung 内被哪些 L4 占用（1..2 成员，按编号升序）；
    被完全覆盖的 rung 允许 0 自有中枢。
    """
    for r in rungs:
        d = diag.get(r.idx, {"center_count": 0})
        r.center_count = d["center_count"]
        r.covered_by = sorted({segments[i].owned_by
                               for i in range(r.seg_start, min(r.seg_end, len(segments) - 1) + 1)
                               if segments[i].owned_by is not None})
        r.sub_of_center = None
        if r.covered_by:
            r.boundary = None
            r.centerless_reason = None if r.center_count else "covered_by_upgraded_center"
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
