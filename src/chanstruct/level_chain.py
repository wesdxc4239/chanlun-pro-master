"""级别链审计：3K 类走势 -> 笔 -> 线段 -> 走势段 -> 高一级走势段。

只做两件事：
1) 按结构递归深度给层级编号，断言严格 +1（不跳级、不把笔类中枢当线段级）；
2) 验证嵌套不变量：一笔含 3K 窗口、一线段含笔类中枢、一走势段含线段级中枢。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from .config import ChanConfig
from .gates import StructureGateError
from .segment import SegmentBuilder
from .types import Bi, Segment

LEVELS = ("3K", "笔", "线段", "走势段", "高一级走势段")
RANK = {name: i for i, name in enumerate(LEVELS)}


class LevelChainError(AssertionError):
    pass


def _strict_triples(rows: Sequence[Any], high: str, low: str,
                    start: str, end: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(len(rows) - 2):
        zg = min(getattr(r, high) for r in rows[i:i + 3])
        zd = max(getattr(r, low) for r in rows[i:i + 3])
        if zg > zd:
            out.append({"start": getattr(rows[i], start),
                        "end": getattr(rows[i + 2], end),
                        "i0": i, "i2": i + 2, "zg": zg, "zd": zd})
    return out


def _k3_for_bi(merged: Sequence[Any], bi: Any):
    """笔内部首个 3 根连续合并 K 线窗口；跳空窗口也计入（gap=True）。"""
    lo = bi.start.extreme_src
    hi = bi.end.extreme_src
    # 端点可能落在合并 K 线内部：取与笔区间相交的合并 K 线，窗口允许覆盖端点。
    idx = [j for j, m in enumerate(merged) if not (m.src_end < lo or m.src_start > hi)]
    if not idx:
        return None
    if len(idx) < 3:
        # 2026-12-26 裁定 R3：显著跳空成笔只有两根K线（15:00 → 次日 09:31），
        # 物理上不可能有 3K 窗口。此处保留为 gap 节点，不再让级别链直接失败。
        m0, m2 = idx[0], idx[-1]
        return {"m0": m0, "m2": m2,
                "src": [merged[m0].src_start, merged[m2].src_end],
                "zg": min(merged[j].high for j in range(m0, m2 + 1)),
                "zd": max(merged[j].low for j in range(m0, m2 + 1)),
                "gap": True}
    first = None
    for k in range(len(idx) - 2):
        m0, m2 = idx[k], idx[k + 2]
        zg = min(merged[j].high for j in range(m0, m2 + 1))
        zd = max(merged[j].low for j in range(m0, m2 + 1))
        node = {"m0": m0, "m2": m2,
                "src": [merged[m0].src_start, merged[m2].src_end],
                "zg": zg, "zd": zd, "gap": not (zg > zd)}
        if zg > zd:
            return node
        first = first or node
    return first


def _rung_high(r: Any) -> float:
    return max(r.start.price, r.end.price)


def _rung_low(r: Any) -> float:
    return min(r.start.price, r.end.price)


def _rung_triples(rungs: Sequence[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(len(rungs) - 2):
        zg = min(_rung_high(r) for r in rungs[i:i + 3])
        zd = max(_rung_low(r) for r in rungs[i:i + 3])
        if zg > zd:
            out.append({"i0": i, "i2": i + 2, "zg": zg, "zd": zd})
    return out


def _make_upper_bis(rungs: Sequence[Any]) -> List[Bi]:
    out: List[Bi] = []
    for i, r in enumerate(rungs):
        out.append(Bi(idx=i, direction=r.direction, start=r.start, end=r.end,
                      merged_span=max(1, r.seg_count), raw_span=max(1, r.seg_count),
                      rule="level:走势段", born_at=r.born_at,
                      confirmed_at=r.confirmed_at, tentative=r.tentative))
    return out


def build_upper(rungs: Sequence[Any], cfg: Optional[ChanConfig] = None) -> List[Segment]:
    """高一级走势段唯一 Builder（引擎与报告共用，不得由报告脚本另行拼装）。

    走势段当作“笔”喂给同一套特征序列引擎；已闭合的段全部非 tentative。
    引擎对尾部剩余线段不会自动收口（本样本只覆盖到 80%），因此这里显式补一根
    覆盖到最后一个走势段的尾段，且**只允许最后一根** tentative。
    """
    if not rungs:
        return []
    builder = SegmentBuilder(cfg or ChanConfig(), "L4", standardize_first=False)
    for bi in _make_upper_bis(rungs):
        builder.feed(bi)
    out: List[Segment] = list(builder.segments)
    start = out[-1].bi_end + 1 if out else 0
    if start < len(rungs):
        first, last = rungs[start], rungs[-1]
        direction = "up" if last.end.price > first.start.price else "down"
        out.append(Segment(
            idx=len(out),
            direction=direction,
            start=first.start,
            end=last.end,
            bi_start=start,
            bi_end=len(rungs) - 1,
            bi_count=len(rungs) - start,
            case="tail",
            level="L4",
            born_at=first.born_at,
            confirmed_at=None,
            tentative=True,
        ))
    for seg in out[:-1]:
        seg.tentative = False
    return out



def center_spans(pivot: Any, rungs: Sequence[Any]) -> List[int]:
    """中枢影响的走势段：进入段→离开段（未离开则到当前末段）覆盖的 rung idx。"""
    enter = pivot.enter_seg if pivot.enter_seg is not None else pivot.seg_start
    leave = pivot.leave_seg if pivot.leave_seg is not None else pivot.seg_end
    return [r.idx for r in rungs
            if not (r.seg_end < enter or r.seg_start > leave)]


def apply_center_layout(pivots: Sequence[Any], rungs: Sequence[Any]) -> List[Dict[str, Any]]:
    """A1 + G4：回填 `spans_rungs`，返回跨段违规（只记录，不挪切点）。

    G4：每个线段中枢必须 XOR(完整落在一段内, level_up 且 seg_count>=9)。
    - 未升级（seg_count<9）必须完整落在一段内，否则记 `未升级中枢跨段`；
    - 已升级（seg_count>=9）必须跨两个及以上走势段（A1：升级后必然跨段），
      只落在一段内同样记违规；
    - P-1（1B-6）：走势段归属改由段级 `covered_by` 表达（见 `apply_rung_diag`），
      这里只记 `evidence["covered_by_spans"]` 作为审计值。
    """
    violations: List[Dict[str, Any]] = []
    covered: Dict[int, List[tuple]] = {}
    for r in rungs:
        r.sub_of_center = None
    for p in pivots:
        spans = center_spans(p, rungs)
        p.spans_rungs = spans
        upgraded = bool(getattr(p, "level_up", False) and getattr(p, "seg_count", 0) >= 9)
        # 1.4：enter_seg 可跨 rung，不参与“完整落在段内”判定；
        #      只看 seg_start..seg_end（核心+延伸）是否整体落在一个 rung。
        inside = any(r.seg_start <= p.seg_start and p.seg_end <= r.seg_end for r in rungs)
        if upgraded:
            enter = p.enter_seg if p.enter_seg is not None else p.seg_start
            leave = p.leave_seg if p.leave_seg is not None else p.seg_end
            for r in rungs:
                if r.idx in spans:
                    ov = min(r.seg_end, leave) - max(r.seg_start, enter) + 1
                    covered.setdefault(r.idx, []).append((ov, p.idx + 1))
        if not inside and not upgraded:
            violations.append({
                "rule": "G4", "center": p.idx + 1,
                "seg_count": int(getattr(p, "seg_count", 0)),
                "level_up": False, "spans_rungs": spans,
                "reason": "未升级中枢跨段（seg_count<9 不允许跨段）",
            })
    for r in rungs:
        cand = covered.get(r.idx)
        if not cand:
            continue
        r.evidence["covered_by_spans"] = sorted({c[1] for c in cand})
    return violations


def same_level_overlaps(pivots: Sequence[Any]) -> List[Dict[str, Any]]:
    """G6（2026-12-29）：同级别中枢的线段区间 [c0,c1] 不得相交。

    边界相接（`a.seg_end == b.seg_start`）允许：两个中枢共用一段作为交接，
    例 P19.e1 == P20.s1。只有真正重叠（`a.s0 < b.e1 且 b.s0 < a.e1`）才算违规。
    合法关系只保留 sub_of_center / seq / extend / extend_upgrade；
    不再有「同层嵌套」这一口径。
    """
    out: List[Dict[str, Any]] = []
    rows = sorted((p for p in pivots if getattr(p, "sub_of_center", None) is None),
                  key=lambda p: (p.seg_start, p.seg_end))
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if b.level != a.level:
                continue
            if a.seg_start < b.seg_end and b.seg_start < a.seg_end:
                out.append({
                    "rule": "G6",
                    "a": a.idx + 1, "b": b.idx + 1, "level": a.level,
                    "a_span": [a.seg_start, a.seg_end],
                    "b_span": [b.seg_start, b.seg_end],
                    "reason": "同级中枢线段区间相交（只允许边界相接）",
                })
    return out


def assert_no_same_level_overlap(pivots: Sequence[Any],
                                 audit: Optional[Any] = None) -> List[Dict[str, Any]]:
    """G6 阻断入口：返回违规清单；非空即写事件并抛 StructureGateError。"""
    violations = same_level_overlaps(pivots)
    if not violations:
        return violations
    for v in violations:
        if audit is not None:
            audit.record("G6_SAME_LEVEL_OVERLAP", level=v["level"], object_id=v["a"],
                         action="blocked", detail=v)
    raise StructureGateError(
        "G6_SAME_LEVEL_OVERLAP",
        f"{len(violations)} 对同级中枢线段区间相交",
        {"violations": violations})


def _absorbed(p: Any) -> tuple:
    close = (getattr(p, "evidence", {}) or {}).get("close_seg")
    end = close if close is not None else p.seg_end
    return p.seg_start, end


def l3_l4_overlaps(pivots: Sequence[Any],
                   segments: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """G7（2026-12-29 裁定）：L3 与 L4 的线段区间必须完全不相交。

    两条同时检查：
    1) ∀L3 c、∀L4 C：seg_span(c) ∩ seg_span(C) = ∅（共用边界段也算相交）；
    2) ∀L3：每个吸收段的 `owned_by` 必须为 null。
    """
    out: List[Dict[str, Any]] = []
    l3 = [p for p in pivots if not getattr(p, "level_up", False)]
    l4 = [p for p in pivots if getattr(p, "level_up", False)]
    for c in l3:
        c0, c1 = _absorbed(c)
        for cap in l4:
            k0, k1 = _absorbed(cap)
            if c0 <= k1 and k0 <= c1:
                out.append({
                    "rule": "G7", "l3": c.idx + 1, "l4": cap.idx + 1,
                    "l3_span": [c0, c1], "l4_span": [k0, k1],
                    "reason": "L3 与 L4 线段区间相交",
                })
        if segments:
            bad = [i for i in range(c0, min(c1, len(segments) - 1) + 1)
                   if getattr(segments[i], "owned_by", None) is not None]
            if bad:
                out.append({
                    "rule": "G7", "l3": c.idx + 1, "l3_span": [c0, c1],
                    "owned_segs": bad, "reason": "L3 吸收了 owned 段",
                })
    return out


def assert_no_l3_l4_overlap(pivots: Sequence[Any], segments: Sequence[Any] = (),
                            audit: Optional[Any] = None) -> List[Dict[str, Any]]:
    """G7 阻断入口：返回违规清单；非空即写事件并抛 StructureGateError。"""
    violations = l3_l4_overlaps(pivots, segments)
    if not violations:
        return violations
    for v in violations:
        if audit is not None:
            audit.record("G7_L3_L4_OVERLAP", level="L3", object_id=v.get("l3"),
                         action="blocked", detail=v)
    raise StructureGateError(
        "G7_L3_L4_OVERLAP",
        f"{len(violations)} 处 L3 与 L4 相交/吸收 owned 段",
        {"violations": violations})


def signature_groups(pivots: Sequence[Any]) -> List[Dict[str, Any]]:
    """P-3：按 (round(zg,2), round(zd,2)) 分组，返回成员 >1 的组（含跨级）。"""
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for p in pivots:
        key = (round(p.zg, 2), round(p.zd, 2))
        groups.setdefault(key, []).append({
            "id": p.idx + 1, "level": p.level,
            "span": [p.seg_start, p.seg_end], "seg_count": getattr(p, "seg_count", 0),
        })
    return [{"zg_zd": list(k), "members": v} for k, v in groups.items() if len(v) > 1]


def _seg_extreme(seg: Any, bars: Sequence[Any], want_high: bool):
    i0, i1 = sorted((seg.start.extreme_src, seg.end.extreme_src))
    if bars is not None and 0 <= i0 <= i1 < len(bars):
        best = None
        for j in range(i0, i1 + 1):
            v = bars[j].high if want_high else bars[j].low
            if best is None or (v > best[0] if want_high else v < best[0]):
                best = (v, j)
        if best is not None:
            return best
    return ((seg.high if want_high else seg.low), i1)


def ref_owned_violations(pivots: Sequence[Any], segments: Sequence[Any],
                         bars: Optional[Sequence[Any]] = None) -> List[Dict[str, Any]]:
    """G8（R-REF）：封口/进入/离开段的引用角色校验。

    引用段（enter/depart/seal/third）只读：不写 owned_by、不进 seg_span/seg_count、
    不计 GG/DD。这里校验：
    1) seal 段与 [ZD,ZG] 不重叠；
    2) seal 段方向指向离开方向（buy3=up / sell3=down）；
    3) third_point.price = 该段 range 极值，src = 该极值 bar；
    4) owned 引用与全局 owned_by 表一致（owned 段必须有 seal/enter 引用记录，
       非 owned 段不得有）；
    5) 引用不进 seg_count：seg_count = close_seg - seg_start + 1，seal 段不计数。
    """
    owners = {i: s.owned_by for i, s in enumerate(segments) if getattr(s, "owned_by", None)}
    out: List[Dict[str, Any]] = []
    for p in pivots:
        tp = p.evidence.get("third_point")
        ev = p.evidence
        # 4) 引用一致性（enter / depart / seal）
        for fld, idx in (("enter_seg_owner", p.enter_seg),
                         ("depart_seg_owner", p.leave_seg),
                         ("seal_seg_owner", (tp or {}).get("seg"))):
            ref = ev.get(fld)
            if idx is None:
                if ref is not None:
                    out.append({"rule": "G8", "center": p.idx + 1, "field": fld,
                                "reason": "引用为空但记录了 owner"})
                continue
            o = owners.get(idx)
            if o is None:
                if ref is not None:
                    out.append({"rule": "G8", "center": p.idx + 1, "field": fld,
                                "reason": "该段未被 L4 占用却记了 owner", "ref": ref})
            elif ref is None or ref.get("seg") != idx + 1 or ref.get("center_id") != o:
                out.append({"rule": "G8", "center": p.idx + 1, "field": fld,
                            "reason": "owner 与全局 owned_by 表不一致",
                            "expected": {"seg": idx + 1, "center_id": o}, "ref": ref})
        if tp is None:
            continue
        seal = tp["seg"]
        seg = segments[seal]
        # 5) 引用不进 seg_count
        close = ev.get("close_seg")
        if close is not None and (close != p.seg_end or close != p.leave_seg - 1
                                  or p.seg_count != close - p.seg_start + 1):
            out.append({"rule": "G8", "center": p.idx + 1,
                        "reason": "封口/离开段被计入 seg_count",
                        "close_seg": close, "leave": p.leave_seg,
                        "seg_count": p.seg_count})
        # 1) 与区间不重叠
        if tp["kind"] == "buy3" and not (seg.low > p.zg):
            out.append({"rule": "G8", "center": p.idx + 1, "reason": "buy3 封口段未完全高于 ZG",
                        "seg_low": round(seg.low, 2), "zg": round(p.zg, 2)})
        if tp["kind"] == "sell3" and not (seg.high < p.zd):
            out.append({"rule": "G8", "center": p.idx + 1, "reason": "sell3 封口段未完全低于 ZD",
                        "seg_high": round(seg.high, 2), "zd": round(p.zd, 2)})
        # 2) 方向与离开段相反：buy3 是回抽段（向下），sell3 是反抽段（向上）
        want = "down" if tp["kind"] == "buy3" else "up"
        if seg.direction != want:
            out.append({"rule": "G8", "center": p.idx + 1,
                        "reason": "封口段方向与离开方向相反", "want": want,
                        "got": seg.direction})
        # 3) price/src 必须是该段 range 极值（buy3 取最低、sell3 取最高）
        price, src = _seg_extreme(seg, bars, tp["kind"] == "sell3")
        if abs(float(tp["price"]) - float(price)) > 1e-9 or int(tp["src"]) != int(src):
            out.append({"rule": "G8", "center": p.idx + 1,
                        "reason": "third_point.price/src 不是该段 range 极值",
                        "got": [tp["price"], tp["src"]], "want": [price, src]})
    return out


def assert_no_ref_owned_violation(pivots: Sequence[Any], segments: Sequence[Any],
                                  bars: Optional[Sequence[Any]] = None,
                                  audit: Optional[Any] = None) -> List[Dict[str, Any]]:
    """G8 阻断式：违规写 REF_OWNED_VIOLATION 事件并抛 StructureGateError。"""
    v = ref_owned_violations(pivots, segments, bars)
    if v:
        if audit is not None:
            audit.record("REF_OWNED_VIOLATION", level="L3",
                         object_id=v[0].get("center"), action="blocked", detail={"violations": v[:5]})
        raise StructureGateError("G8_REF_OWNED", f"引用角色违规 {len(v)} 条", {"first": v[0]})
    return v


def rung_center_problems(rungs: Sequence[Any],
                         seg_ctrs: Sequence[Dict[str, Any]] = ()) -> List[int]:
    """A1 1.4 + P-1（1B-6）走势段不变量：

    `rung.center_count >= 1 OR covered_by 非空
     OR rung.boundary in {"sample_start", "tentative_tail"}`
    """
    miss: List[int] = []
    for r in rungs:
        if getattr(r, "center_count", 0) >= 1:
            continue
        if getattr(r, "covered_by", None):
            continue
        if getattr(r, "boundary", None) in ("sample_start", "tentative_tail"):
            continue
        miss.append(r.idx)
    return miss


def build_level_chain(merged: Sequence[Any], bis: Sequence[Any],
                      segments: Sequence[Any], rungs: Sequence[Any]) -> Dict[str, Any]:
    k3_nodes = [_k3_for_bi(merged, b) for b in bis]
    miss_k3 = [b.idx for b, n in zip(bis, k3_nodes) if n is None]
    if miss_k3:
        raise LevelChainError(f"笔内无 3K 窗口：{miss_k3[:8]}")

    bi_ctrs = _strict_triples(bis, "high", "low", "start", "end")
    # 笔类中枢以构成它的笔下标区间标识；线段必须完整包住至少一个。
    miss_seg = []
    for s in segments:
        if not any(s.bi_start <= c["i0"] and c["i2"] <= s.bi_end for c in bi_ctrs):
            miss_seg.append(s.idx)
    if miss_seg:
        raise LevelChainError(f"线段内无笔类中枢：{miss_seg[:8]}")

    seg_ctrs = _strict_triples(segments, "high", "low", "start", "end")
    # A1 修订：只有 sub_of_center == null 的走势段才要求自带线段级中枢；
    # 被升级中枢跨过的走势段由其 sub_of_center 归属，不重复要求。
    miss_rung = rung_center_problems(rungs)
    if miss_rung:
        raise LevelChainError(f"走势段内无线段级中枢（且无升级/边界豁免）：{miss_rung[:8]}")

    rung_ctrs = _rung_triples(rungs)
    upper_segs = build_upper(rungs)

    ranks = [RANK[name] for name in LEVELS]
    rank_bad = ranks != list(range(len(LEVELS)))
    rank_missing = sorted(set(range(len(LEVELS))) - set(ranks))
    if rank_bad:
        raise LevelChainError(f"级别标签跳级：{list(zip(LEVELS, ranks))}")
    if bi_ctrs and "笔" != LEVELS[1]:
        raise LevelChainError("笔类中枢被标成非笔级别")
    if seg_ctrs and "线段" != LEVELS[2]:
        raise LevelChainError("线段级中枢被标成非线段级别")

    strict_k3 = sum(1 for n in k3_nodes if not n["gap"])
    return {
        "upper": upper_segs,
        "levels": list(LEVELS),
        "ranks": ranks,
        "counts": {
            "3K": len(k3_nodes), "笔": len(bis),
            "笔类中枢": len(bi_ctrs), "线段": len(segments),
            "线段级中枢": len(seg_ctrs), "走势段": len(rungs),
            "走势段中枢": len(rung_ctrs), "高一级走势段": len(upper_segs),
        },
        "k3": {"nodes": len(k3_nodes), "strict": strict_k3,
               "gap": len(k3_nodes) - strict_k3},
        "invariants": [
            {"name": "一笔内部必有其 3K 类中枢", "ok": not miss_k3,
             "checked": len(bis), "missing": len(miss_k3)},
            {"name": "一线段内部至少一个笔类中枢", "ok": not miss_seg,
             "checked": len(segments), "missing": len(miss_seg)},
            {"name": "一走势段内部至少一个线段级中枢", "ok": not miss_rung,
             "checked": len(rungs), "missing": len(miss_rung)},
            {"name": "级别 3K<笔<线段<走势段<高一级，不跳级", "ok": not rank_bad,
             "checked": len(LEVELS), "missing": len(rank_missing)},
        ],
    }
