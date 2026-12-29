"""PR2-A（A3 + A6 终裁）：背驰重建 8 条验收测试。

覆盖裁定第 9 条要求的 8 个用例：
strict / fallback(R17 型) / c_invalid / not_in_chain / b_owned_by_core /
new_extreme 真删 / L4 独立 / 容量断言。
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.divergence_a6 import (MAX_TOTAL, build_divergences, legacy_guard,
                                      pick_departure)


# ---------------------------------------------------------------- 合成工具
class FakeMacd:
    def abs_area(self, i0: int, i1: int) -> float:
        return 1.0


def _bars(ranges):
    """每段两个 bar，range=(hi, lo) → 该段区间即 [lo, hi]。"""
    out = []
    for hi, lo in ranges:
        out.append(NS(high=hi, low=lo))
        out.append(NS(high=hi, low=lo))
    return out


def _seg(i, direction, owned=None):
    return NS(direction=direction, owned_by=owned,
              start=NS(extreme_src=2 * i), end=NS(extreme_src=2 * i + 1))


def _piv(idx, seg_start, seg_end, enter, leave, level="L3", direction="up"):
    return NS(idx=idx, seg_start=seg_start, seg_end=seg_end, enter_seg=enter,
              leave_seg=leave, level=level, direction=direction)


def _trend(idx, kind, direction, level, pivots):
    return NS(idx=idx, kind=kind, direction=direction, level=level, pivots=pivots)


def _base(seg_dirs, ranges, *, a_leave=2, a_end=1, b_enter=3, b_start=4,
          b_end=5, b_leave=6, a_level="L3", b_level="L3", owned=None):
    """A 段 0..1、B 段 4..5 的上升趋势骨架；c=6 创新高 12、b=2 高点 10。"""
    segs = [_seg(i, d, (owned or {}).get(i)) for i, d in enumerate(seg_dirs)]
    A = _piv(0, 0, a_end, 0, a_leave, a_level)
    B = _piv(1, b_start, b_end, b_enter, b_leave, b_level)
    pivs = [A, B]
    tr = [_trend(0, "trend", "up", "L3", [0, 1])]
    return segs, pivs, tr, _bars(ranges)


DIRS8 = ["up", "down", "up", "down", "up", "down", "up", "down"]
RANGES_OK = [(10, 0), (10, 0), (10, 0), (10, 0),
             (11, 5), (11, 5), (12, 5), (12, 5)]


# ---------------------------------------------------------------- 1. strict
def test_strict_pick_departure_depart_seg():
    """b/c 都取 depart_seg，new_extreme 通过、力度更弱 → 入账 1 条 TREND。"""
    segs, pivs, tr, bars = _base(DIRS8, RANGES_OK)
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], FakeMacd(), bars)
    assert len(rep["divergences"]) == 1
    d = rep["divergences"][0]
    assert d["kind"] == "TREND" and d["role"] == "signal"
    assert (d["b"], d["c"]) == (2, 6)
    assert d["b_source"] == d["c_source"] == "depart_seg"
    assert d["new_extreme"]["pass"] is True
    assert d["score"] < 1.0
    assert d["verdict_bar"] >= d["position_bar"]
    assert rep["gate_violations"] == [] and rep["capacity_violations"] == []


# ---------------------------------------------------------------- 2. fallback
def test_fallback_last_absorbed_reference():
    """depart_seg 方向不符时退到 last_absorbed（R17 型链路）。"""
    segs, pivs, tr, bars = _base(DIRS8, RANGES_OK, a_leave=3, a_end=2,
                                 b_leave=7, b_end=4)
    # A.leave=3 是 down，与 up 不符 → 退到 A.seg_end=1（up）
    b_seg, src = pick_departure(pivs[0], "up", segs)
    assert (b_seg, src) == (2, "last_absorbed")
    # B.leave=7 是 down → 退到 B.seg_end=5（up）
    c_seg, csrc = pick_departure(pivs[1], "up", segs)
    assert (c_seg, csrc) == (4, "last_absorbed")
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], FakeMacd(), bars)
    assert len(rep["divergences"]) == 1
    d = rep["divergences"][0]
    assert d["b_source"] == d["c_source"] == "last_absorbed"


# ---------------------------------------------------------------- 3. c_invalid
def test_c_invalid_when_unit_missing():
    """L4 的 c 线段落在走势段之外 → c_invalid（不得硬造）。"""
    segs, pivs, tr, bars = _base(DIRS8, RANGES_OK, a_level="L4", b_level="L4")
    tr = [_trend(0, "trend", "up", "L4", [0, 1])]
    rungs = [NS(idx=0, seg_start=0, seg_end=3, direction="up")]   # 只覆盖 0..3
    rep = build_divergences(ChanConfig(), tr, pivs, segs, rungs, FakeMacd(), bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["c_invalid"]


# ---------------------------------------------------------------- 4. not_in_chain
def test_not_in_chain_rejects_missing_pivot():
    segs, pivs, _, bars = _base(DIRS8, RANGES_OK)
    tr = [_trend(0, "trend", "up", "L3", [0, 99])]     # 引用不存在的中枢
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], FakeMacd(), bars)
    assert rep["divergences"] == []
    assert rep["funnel"]["not_in_chain"] == 1


# ---------------------------------------------------------------- 5. b_owned_by_core
def test_b_owned_by_core_rejected():
    """b 落在 L4 核心 3 段内 → reject b_owned_by_core（防 P34/P44 复发）。"""
    segs, pivs, tr, bars = _base(DIRS8, RANGES_OK, owned={2: 3})
    l4 = _piv(2, 0, 4, 0, 5, level="L4")
    pivs = pivs + [l4]
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], FakeMacd(), bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["b_owned_by_core"]


# ---------------------------------------------------------------- 6. new_extreme 真删
def test_new_extreme_hard_delete():
    """c 未创新高 → 不进 divergences、进 div_rejects（真删，不是降级）。"""
    ranges = list(RANGES_OK)
    ranges[6] = ranges[7] = (9, 0)      # c 高点 9 < b 高点 10
    segs, pivs, tr, bars = _base(DIRS8, ranges)
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], FakeMacd(), bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["no_new_extreme"]
    r = rep["rejects"][0]
    assert r["cur_hi"] == 9.0 and r["ref_hi"] == 10.0
    assert r["c_anchor"]["kind"] == "TREND"


def test_b_eq_c_rejected():
    """b 与 c 同一段 → reject b_eq_c。"""
    segs, pivs, tr, bars = _base(DIRS8, RANGES_OK, b_leave=2, b_end=1, b_start=0)
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], FakeMacd(), bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["b_eq_c"]


# ---------------------------------------------------------------- 7. L4 独立
def test_l4_independent_from_l3():
    """同一几何在 L3（线段）与 L4（走势段）各自成账，去重键含 level。"""
    segs, pivs, tr3, bars = _base(DIRS8, RANGES_OK)
    r3 = build_divergences(ChanConfig(), tr3, pivs, segs, [], FakeMacd(), bars)
    assert len(r3["divergences"]) == 1 and r3["divergences"][0]["level"] == "L3"

    segs4, pivs4, _, _ = _base(DIRS8, RANGES_OK, a_level="L4", b_level="L4")
    tr4 = [_trend(0, "trend", "up", "L4", [0, 1])]
    rungs = [NS(idx=0, seg_start=0, seg_end=3, direction="up"),
             NS(idx=1, seg_start=4, seg_end=7, direction="up")]
    r4 = build_divergences(ChanConfig(), tr4, pivs4, segs4, rungs, FakeMacd(), bars)
    assert len(r4["divergences"]) == 1
    d4 = r4["divergences"][0]
    assert d4["level"] == "L4" and d4["c_unit"] == "rung"
    keys = {(d["level"], d["kind"], d.get("c", d.get("a")), d["b"])
            for d in r3["divergences"] + r4["divergences"]}
    assert len(keys) == 2, "去重键含 level：L3/L4 不得互相顶掉"


# ---------------------------------------------------------------- 8. 容量断言
def test_capacity_gate_detects_duplicate_chain():
    """同一链出现两条 TREND → G11 容量门记违规，且账本不重复入账。"""
    segs, pivs, tr, bars = _base(DIRS8, RANGES_OK)
    dup = tr + [_trend(1, "trend", "up", "L3", [0, 1])]
    rep = build_divergences(ChanConfig(), dup, pivs, segs, [], FakeMacd(), bars)
    assert len(rep["divergences"]) == 1
    assert rep["gate_violations"]
    assert rep["gate_violations"][0]["rule"] == "G11"


def test_real_ledger_capacity_and_no_legacy(real_snap):
    """真实样本：账本 ≤19、只有 TREND/PAN、legacy 0 条、G10/G11 无违规。"""
    rep = real_snap.divergence_report
    led = real_snap.divergences
    assert len(led) <= MAX_TOTAL
    assert {d["kind"] for d in led} <= {"TREND", "PAN"}
    assert legacy_guard(led) == 0
    assert rep["gate_violations"] == []
    assert rep["capacity_violations"] == []
    assert rep["level_violations"] == []
    assert rep["cross_level_compare"] == []
    assert sum(1 for d in led if d["kind"] == "TREND" and d["level"] == "L4") <= 3
    for d in led:
        assert d["emits_signal"] is False          # A4 未签：本轮不出买卖点
        assert d["role"] in ("signal", "diagnostic")


@pytest.fixture(scope="module")
def real_snap():
    from chanstruct.engine import ChanEngine
    from chanstruct.feed import CsvBarFeed
    from pathlib import Path

    csv = Path(__file__).resolve().parents[2] / "_work/sh000001_1m.csv"
    bars = list(CsvBarFeed(str(csv)))
    eng = ChanEngine(ChanConfig())
    return eng.rebuild(bars)
