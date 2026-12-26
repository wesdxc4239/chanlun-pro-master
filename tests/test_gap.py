"""缺口三分类验收（口径《K 线缺口处理口径 · AI 指令 v1.0》§6 G1–G9 + 不变量）。

合成用例不依赖真实行情；真实样本的回归在 tests/test_struct_audit_20261226.py。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from chanstruct.config import ChanConfig
from chanstruct.gap import GAP_KINDS, GapClassifier, classify_gaps, crosses_center, q1_direction

CFG = ChanConfig()


def m(i: int, high: float, low: float, src_start: int = None) -> SimpleNamespace:
    """合成合并K线。"""
    s = i if src_start is None else src_start
    return SimpleNamespace(index=i, high=high, low=low, src_start=s, src_end=s)


def bar(i: int, high: float, low: float) -> SimpleNamespace:
    return SimpleNamespace(index=i, high=high, low=low)


def pen(idx: int, direction: str, start_src: int, end_src: int) -> dict:
    return {"idx": idx, "direction": direction, "start_src": start_src, "end_src": end_src}


def center(idx: int, zd: float, zg: float, seg: int = 0, conf: int = 0) -> dict:
    return {"idx": idx, "zd": zd, "zg": zg, "seg_start": seg, "seg_end": seg,
            "confirmed_at": conf}


def seg(idx: int, a: int, b: int) -> dict:
    return {"idx": idx, "start_src": a, "end_src": b, "bi_start": 0, "bi_end": 1}


def kinds(merged, **kw):
    return [g.kind for g in classify_gaps(merged, CFG, **kw).gaps]


# ------------------------------------------------------------------ G1–G9
def test_g1_adjacent_overlap_is_not_gap():
    """G1：prev=[10.0,10.2], cur=[10.0,10.3] -> 非缺口。"""
    merged = [m(0, 10.2, 10.0), m(1, 10.3, 10.0)]
    rep = classify_gaps(merged, CFG)
    assert rep.gaps == []
    assert q1_direction(10.2, 10.0, 10.3, 10.0) is None


def test_g2_same_direction_without_center_is_k():
    """G2：向上缺口 10.0->10.5，所属笔 up，无中枢 -> K，bonus=1，无占位。"""
    merged = [m(0, 10.0, 9.8), m(1, 10.7, 10.5)]
    rep = classify_gaps(merged, CFG, pens=[pen(0, "up", 0, 1)], segments=[seg(0, 0, 1)])
    g = rep.gaps[0]
    assert g.kind == "K"
    assert g.synthetic["type"] == "entity_bar" and g.synthetic["count"] == 1
    assert g.synthetic["open"] == 10.0 and g.synthetic["close"] == 10.5
    assert g.synthetic["high"] == 10.5 and g.synthetic["low"] == 10.0
    assert g.crossed_center is False


def test_g3_same_direction_crossing_center_is_s():
    """G3：向上缺口穿越最后中枢 [9.8,10.0] -> S，3 个 0 向量笔，不加 bonus。"""
    merged = [m(0, 10.0, 9.8), m(1, 10.8, 10.6)]
    rep = classify_gaps(merged, CFG, pens=[pen(0, "up", 0, 1)],
                        segments=[seg(0, 0, 1)], centers=[center(0, 9.8, 10.0)])
    g = rep.gaps[0]
    assert g.kind == "S"
    assert g.crossed_center is True
    assert g.synthetic["type"] == "zero_vec_pens" and g.synthetic["count"] == 3
    assert g.synthetic["points"] == [10.0, 10.0, 10.6]


def test_g4_reverse_gap_is_r_gap_pen():
    """G4：向上笔中向下缺口 10.5->10.0 -> R，虚拟缺口笔 down / 10.5->10.0。"""
    merged = [m(0, 11.0, 10.5), m(1, 10.0, 9.9)]
    rep = classify_gaps(merged, CFG, pens=[pen(0, "up", 0, 1)], segments=[seg(0, 0, 1)])
    g = rep.gaps[0]
    assert g.direction == "down"
    assert g.kind == "R"
    assert g.synthetic["type"] == "gap_pen"
    assert g.synthetic["dir"] == "down"
    assert g.synthetic["points"] == [10.5, 10.0]


def test_g5_reverse_gap_with_crossing_stays_r():
    """G5（D-GAP-1 默认）：反向缺口即使穿越最后中枢也归 R，只记 crossed_center。"""
    merged = [m(0, 10.6, 10.5), m(1, 10.0, 9.9)]
    rep = classify_gaps(merged, CFG, pens=[pen(0, "up", 0, 1)],
                        segments=[seg(0, 0, 1)], centers=[center(0, 10.1, 10.5)])
    g = rep.gaps[0]
    assert g.kind == "R"
    assert g.crossed_center is True
    assert "gap.crossed_center_recorded" in g.events


def test_g6_gap_absorbed_by_inclusion():
    """G6：包含合并后缺口消失 -> 只记 absorbed_by_inclusion，不进分类。"""
    merged = [m(0, 11.0, 10.0, src_start=0)]
    merged[0].src_end = 1
    raw = [bar(0, 10.2, 10.0), bar(1, 11.0, 10.5)]
    rep = classify_gaps(merged, CFG, raw_bars=raw)
    assert rep.gaps == []
    assert len(rep.absorbed) == 1
    assert rep.absorbed[0]["absorbed_by_inclusion"] is True
    assert rep.absorbed[0]["bar"] == 1


def test_g7_equal_edge_is_not_gap():
    """G7：相邻相等（一字板）prev.high == cur.low -> 非缺口。"""
    merged = [m(0, 10.0, 9.0), m(1, 11.0, 10.0)]
    assert q1_direction(10.0, 9.0, 11.0, 10.0) is None
    assert classify_gaps(merged, CFG).gaps == []


def test_g8_as_of_is_causal():
    """G8：as_of 截断在缺口后第一根，分类结果与全量一致。"""
    merged = [m(0, 10.0, 9.8), m(1, 10.7, 10.5), m(2, 10.9, 10.6)]
    pens = [pen(0, "up", 0, 2), pen(1, "down", 2, 2)]
    full = classify_gaps(merged, CFG, pens=pens, segments=[seg(0, 0, 2)])
    cut = classify_gaps(merged, CFG, pens=pens, segments=[seg(0, 0, 2)], as_of=1)
    assert [g.kind for g in cut.gaps] == [full.gaps[0].kind]
    assert cut.gaps[0].bar == 1


def test_g9_idempotent():
    """G9：同输入运行两次，gaps[] 字节级一致。"""
    merged = [m(0, 10.0, 9.8), m(1, 10.7, 10.5), m(2, 10.9, 10.6)]
    kw = dict(pens=[pen(0, "up", 0, 2)], segments=[seg(0, 0, 2)],
              centers=[center(0, 9.8, 10.0)])
    a = classify_gaps(merged, CFG, **kw).to_dict()
    b = classify_gaps(merged, CFG, **kw).to_dict()
    assert a == b


# ------------------------------------------------------------------ 不变量
def test_invariant_q1_holds_for_every_gap():
    """每个缺口都必须满足 Q1（相邻合并K线严格无重叠）。"""
    merged = [m(0, 10.0, 9.8), m(1, 10.7, 10.5), m(2, 10.9, 10.8), m(3, 11.2, 11.0)]
    rep = classify_gaps(merged, CFG, pens=[pen(0, "up", 0, 3)], segments=[seg(0, 0, 3)])
    for g in rep.gaps:
        assert g.direction in ("up", "down")
        assert g.band[0] < g.band[1]
        assert g.evidence["q1"] is True


def test_invariant_kinds_are_exhaustive_and_single():
    """kind 只能是五类之一，且每处缺口只有一个 kind。"""
    merged = [m(0, 10.0, 9.8), m(1, 10.7, 10.5), m(2, 9.0, 8.8)]
    rep = classify_gaps(merged, CFG, pens=[pen(0, "up", 0, 2)], segments=[seg(0, 0, 2)])
    for g in rep.gaps:
        assert g.kind in GAP_KINDS
    assert len({g.id for g in rep.gaps}) == len(rep.gaps)


def test_invariant_unresolved_when_no_pen():
    """无笔可归属 -> UNRESOLVED，不得猜成 K/S/R。"""
    merged = [m(0, 10.0, 9.8), m(1, 10.7, 10.5)]
    rep = classify_gaps(merged, CFG)
    assert [g.kind for g in rep.gaps] == ["UNRESOLVED"]
    assert "gap.unresolved" in rep.gaps[0].events


def test_invariant_insignificant_downgrades_without_structure():
    """gap_min_ratio > 0 时低于阈值的缺口 -> INSIGNIFICANT，不折算。"""
    cfg = ChanConfig(gap_min_ratio=0.1)
    merged = [m(0, 10.0, 9.8), m(1, 10.2, 10.1)]
    rep = classify_gaps(merged, cfg, pens=[pen(0, "up", 0, 1)], segments=[seg(0, 0, 1)])
    g = rep.gaps[0]
    assert g.kind == "INSIGNIFICANT"
    assert g.synthetic is None


def test_invariant_no_gap_at_series_head():
    """序列首根不判缺口。"""
    assert classify_gaps([m(0, 10.0, 9.0)], CFG).gaps == []


def test_crosses_center_mirror():
    """穿越判定镜像：向下缺口必须跌破 ZD，只看 GG/DD 不算。"""
    assert crosses_center("up", 10.0, 9.5, 11.0, 10.5, 9.8, 10.0) is True
    assert crosses_center("up", 10.0, 9.5, 10.5, 10.1, 9.8, 10.3) is False  # 缺口未越过 ZG
    assert crosses_center("down", 10.5, 10.0, 9.9, 9.5, 10.0, 10.2) is True
    assert crosses_center("down", 10.5, 10.1, 9.9, 9.7, 9.8, 10.2) is False
