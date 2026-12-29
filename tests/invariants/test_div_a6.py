"""PR2-A2（A6-R2 b 的几何位置）：背驰 b 分流 + G12 的验收测试。

A6-R2 要点：
- b 按 `B.enter_seg` 方向分流，不再从 A 取；
- 同向 enter → b=B.enter_seg（gap=0），失败即 reject，**不退回 A.last_absorbed**；
- 反向回抽 → b=enter 紧前一段（gap=1），须同向 + 首尾相接 + b 是 A 引用位；
- gap>1 禁止（紧前段不合规直接 b_missing，不继续往前找）；
- 边界（enter_seg 缺失）→ b = B 核心前最后一条同向段。
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.divergence_a6 import (MAX_TOTAL, build_divergences, g12_violations,
                                      legacy_guard, pick_b, pick_departure)


class FakeMacd:
    def abs_area(self, i0: int, i1: int) -> float:
        return 1.0


class _Seg(NS):
    """线段桩：价格首尾相接（seg i 的 end == seg i+1 的 start），便于测连续性。"""


def _seg(i: int, direction: str, owned=None) -> _Seg:
    return _Seg(direction=direction, owned_by=owned,
                start=NS(extreme_src=2 * i, price=100.0 + i),
                end=NS(extreme_src=2 * i + 1, price=101.0 + i))


def _segs(dirs, owned=None) -> list:
    return [_seg(i, d, (owned or {}).get(i)) for i, d in enumerate(dirs)]


def _bars(ranges) -> list:
    out = []
    for hi, lo in ranges:
        out.append(NS(high=hi, low=lo))
        out.append(NS(high=hi, low=lo))
    return out


def _piv(idx, seg_start, seg_end, enter, leave, level="L3", direction="up",
         zg=9.5, zd=0.5):
    return NS(idx=idx, seg_start=seg_start, seg_end=seg_end, enter_seg=enter,
              leave_seg=leave, level=level, direction=direction, zg=zg, zd=zd)


def _trend(idx, kind, direction, level, pivots):
    return NS(idx=idx, kind=kind, direction=direction, level=level, pivots=pivots)


DIRS = ["up", "down", "up", "down", "up", "down", "up", "down"]
# 区间：b=2 高 10、c=6 高 12（创新高）、力度 c<b
RANGES = [(10, 0), (10, 0), (10, 0), (10, 0), (11, 5), (11, 5), (12, 5), (12, 5)]


def _case(dirs=None, ranges=None, *, a_start=0, a_end=1, a_leave=2,
          b_start=4, b_end=5, b_enter=3, b_leave=6, level="L3", owned=None,
          trend_dir="up"):
    """A: [a_start..a_end]，B: [b_start..b_end]；默认 enter=3（反向回抽）。"""
    segs = _segs(dirs or DIRS, owned)
    A = _piv(0, a_start, a_end, max(0, a_start - 1), a_leave, level)
    B = _piv(1, b_start, b_end, b_enter, b_leave, level)
    return segs, [A, B], _bars(ranges or RANGES)


def _run(segs, pivs, bars, *, level="L3", rungs=(), trend_dir="up", kind="trend",
         pivots=None):
    tr = [_trend(0, kind, trend_dir, level, pivots or [0, 1])]
    return build_divergences(ChanConfig(), tr, pivs, segs, list(rungs), FakeMacd(), bars)


# ---------------------------------------------------------------- 1. 同向强制
def test_g12_same_dir_enter_forces_b_enter_seg():
    """enter_seg.dir == T.dir → b=B.enter_seg、gap=0、source=B.enter_seg。"""
    segs = _segs(DIRS)
    A = _piv(0, 0, 1, 0, 2)          # A 引用位 {2, 1}
    B = _piv(1, 5, 6, 4, 7)          # enter=4 是 up（与趋势同向）
    bars = _bars([(10, 0), (10, 0), (10, 0), (10, 0), (10, 0), (10, 0), (12, 5), (12, 5)])
    pb = pick_b(A, B, "up", segs, ChanConfig())
    assert pb["status"] == "ok"
    assert (pb["seg"], pb["source"], pb["gap"], pb["gap_seg"]) == (4, "B.enter_seg", 0, None)
    rep = _run(segs, [A, B], bars, pivots=[0, 1])
    assert len(rep["divergences"]) == 1
    d = rep["divergences"][0]
    assert d["b"] == 4 and d["b_gap"] == 0 and d["b_source"] == "B.enter_seg"
    assert d["gap_seg"] is None and d["enter_seg"] == 4


# ---------------------------------------------------------------- 2. 反向回抽保留
def test_g12_enter_pullback_keeps_prev_seg():
    """enter_seg 反向（回抽进入）→ b=enter-1、gap=1、b_gap=enter_pullback。"""
    segs, pivs, bars = _case()
    pb = pick_b(pivs[0], pivs[1], "up", segs, ChanConfig())
    assert (pb["seg"], pb["source"], pb["gap"], pb["gap_seg"]) == (2, "enter_pullback", 1, 3)
    rep = _run(segs, pivs, bars)
    assert len(rep["divergences"]) == 1
    d = rep["divergences"][0]
    assert d["b"] == 2 and d["b_gap"] == 1
    assert d["gap_seg"] == 3 and d["gap_dir"] == "down"
    assert d["b_source"] == "enter_pullback"
    assert rep["funnel"]["b_gap1_enter_pullback"] == 1


# ---------------------------------------------------------------- 3. gap>1 拒
def test_g12_gap_more_than_one_rejected():
    """紧前段与趋势同向（无法作 b）→ b_missing，禁止继续往前找到 gap>1。"""
    dirs = ["up", "down", "up", "down", "up", "down", "down", "up"]
    segs, pivs, bars = _case(dirs=dirs, b_enter=6, b_leave=7)
    # enter=6 是 down（反向），紧前 5 也是 down → 不合规
    pb = pick_b(pivs[0], pivs[1], "up", segs, ChanConfig())
    assert pb["status"] == "reject"
    assert "gap>1" in pb["detail"] or "方向不符" in pb["detail"]
    rep = _run(segs, pivs, bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["b_missing"]
    assert rep["funnel"]["gap_invalid"] == 1


# ---------------------------------------------------------------- 4. 同向失败不退回
def test_g12_same_dir_failure_never_falls_back_to_last_absorbed():
    """同向 enter 但 b 落在 A 核心内部 → reject，不得退回 A.last_absorbed。"""
    segs = _segs(DIRS)
    segs = _segs(DIRS + ["up", "down"])
    A = _piv(0, 3, 5, 2, 6)          # A 核心 3..5，4 是核心内部
    B = _piv(1, 6, 7, 4, 8)          # enter=4 是 up（同向），但 4 在 A 核心内部
    bars = _bars([(10, 0)] * 6 + [(10, 5), (12, 5), (12, 5), (12, 5)])
    pb = pick_b(A, B, "up", segs, ChanConfig())
    assert pb["status"] == "ok" and pb["seg"] == 4      # 同向强制，不退
    g12 = g12_violations(A, B, 4, None, "up", segs, ChanConfig())
    assert any(g["code"] == "b_in_A_core" for g in g12)
    rep = _run(segs, [A, B], bars, pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_in_A_core"
    assert all(d["b_source"] != "last_absorbed" for d in rep["divergences"])


# ---------------------------------------------------------------- 5. 边界缺失
def test_g12_boundary_missing_enter_seg():
    """B.enter_seg 缺失且核心前无合规同向段 → b_missing（边界）。"""
    segs = _segs(DIRS)
    A = _piv(0, 0, 1, 0, 1)          # 引用位 {1}，与核心前同向段 2 不匹配
    B = _piv(1, 4, 5, None, 6)
    pb = pick_b(A, B, "up", segs, ChanConfig())
    assert pb["status"] == "reject" and pb["reason"] == "b_missing"
    assert "boundary" in pb["detail"]
    # 反向回抽场景里 b=2 属 A 引用位 → 走 enter_pullback 路径
    _, pivs, _ = _case()
    assert pick_b(pivs[0], pivs[1], "up", segs, ChanConfig())["gap"] == 1


def test_boundary_last_leg_ok():
    """B.enter_seg 缺失，但核心前一段是 A 引用位同向段 → boundary_last_leg。"""
    segs = _segs(DIRS)
    A = _piv(0, 0, 1, 0, 2)
    B = _piv(1, 4, 5, None, 6)       # 核心前一段 = 3（down，不符）→ 再前 2（up，A 引用位）
    pb = pick_b(A, B, "up", segs, ChanConfig())
    assert pb["status"] == "ok"
    assert (pb["seg"], pb["source"], pb["gap"]) == (2, "boundary_last_leg", 0)


# ---------------------------------------------------------------- 其余既有门
def test_new_extreme_hard_delete():
    """c 未创新高 → 真删（不进 divergences），reject 带 cur/ref 四值。"""
    ranges = list(RANGES)
    ranges[6] = ranges[7] = (9, 0)
    segs, pivs, bars = _case(ranges=ranges)
    rep = _run(segs, pivs, bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["no_new_extreme"]
    r = rep["rejects"][0]
    assert r["cur_hi"] == 9.0 and r["ref_hi"] == 10.0


def test_b_eq_c_rejected():
    segs, pivs, bars = _case(a_leave=2, b_leave=2)
    rep = _run(segs, pivs, bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["b_eq_c"]


def test_b_owned_by_core_rejected():
    segs, pivs, bars = _case(owned={2: 3})
    pivs = pivs + [_piv(2, 0, 4, 0, 5, level="L4")]
    rep = _run(segs, pivs, bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["b_owned_by_core"]


def test_l4_independent_from_l3():
    segs, pivs, bars = _case()
    r3 = _run(segs, pivs, bars)
    assert len(r3["divergences"]) == 1 and r3["divergences"][0]["level"] == "L3"
    segs4, pivs4, bars4 = _case(level="L4")
    rungs = [NS(idx=0, seg_start=0, seg_end=3, direction="up"),
             NS(idx=1, seg_start=4, seg_end=7, direction="up")]
    r4 = _run(segs4, pivs4, bars4, level="L4", rungs=rungs)
    assert len(r4["divergences"]) == 1
    d4 = r4["divergences"][0]
    assert d4["level"] == "L4" and d4["c_unit"] == "rung" and d4["b_unit"] == "rung"
    keys = {(d["level"], d["kind"], d.get("c", d.get("a")), d["b"])
            for d in r3["divergences"] + r4["divergences"]}
    assert len(keys) == 2


def test_capacity_gate_detects_duplicate_chain():
    segs, pivs, bars = _case()
    tr = [_trend(0, "trend", "up", "L3", [0, 1]), _trend(1, "trend", "up", "L3", [0, 1])]
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], FakeMacd(), bars)
    assert len(rep["divergences"]) == 1
    assert rep["gate_violations"][0]["rule"] == "G11"


def test_real_ledger_g12_and_capacity(real_snap):
    rep = real_snap.divergence_report
    led = real_snap.divergences
    assert len(led) <= MAX_TOTAL
    assert {d["kind"] for d in led} <= {"TREND", "PAN"}
    assert legacy_guard(led) == 0
    assert rep["gate_violations"] == [] and rep["capacity_violations"] == []
    assert rep["level_violations"] == [] and rep["cross_level_compare"] == []
    for d in led:
        assert d["emits_signal"] is False
        if d["kind"] != "TREND":
            continue
        assert d["b_source"] in ("B.enter_seg", "enter_pullback", "boundary_last_leg")
        assert d["b_gap"] in (0, 1)
        assert d["b_gap"] == (1 if d["gap_seg"] is not None else 0)
        assert d["b_source"] != "last_absorbed"        # A6-R2：b 不再取自 A
        assert d["b_dir"] == d["direction"]
        if d["gap_seg"] is not None:
            assert d["gap_dir"] != d["direction"]


@pytest.fixture(scope="module")
def real_snap():
    from pathlib import Path

    from chanstruct.engine import ChanEngine
    from chanstruct.feed import CsvBarFeed

    csv = Path(__file__).resolve().parents[2] / "_work/sh000001_1m.csv"
    bars = list(CsvBarFeed(str(csv)))
    return ChanEngine(ChanConfig()).rebuild(bars)


# ---------------------------------------------------------------- A6-R3（G12 边界）
D8 = ["up", "down", "up", "down", "up", "down", "up", "down"]


def _a6r3(dirs, A, B, ranges):
    segs = _segs(dirs)
    return segs, [A, B], _bars(ranges)


def test_a6r3_core_last_allowed():
    """b == A 核心末段（=last_absorbed）且同向越界 → 允许，打 core_last。"""
    A = _piv(0, 0, 2, 0, 3, zg=9.5)
    B = _piv(1, 3, 4, 2, 5)
    segs, pivs, bars = _a6r3(D8, A, B, [(10, 0), (10, 0), (10, 0), (11, 5), (12, 5), (12, 5)])
    rep = _run(segs, pivs, bars, pivots=[0, 1])
    assert len(rep["divergences"]) == 1, rep["rejects"]
    d = rep["divergences"][0]
    assert d["b"] == 2 and d["b_core_pos"] == "core_last"
    assert rep["funnel"]["b_core_core_last"] == 1


def test_a6r3_core_first_rejected():
    """b == A 核心首段 → b_in_A_core。"""
    A = _piv(0, 2, 4, 1, 5)
    B = _piv(1, 3, 4, 2, 5)
    segs, pivs, bars = _a6r3(D8, A, B, [(10, 0)] * 5 + [(12, 5), (12, 5), (12, 5)])
    rep = _run(segs, pivs, bars, pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_in_A_core"
    assert rep["rejects"][0]["b_core_pos"] == "core_first"
    assert rep["funnel"]["b_core_core_first"] == 1


def test_a6r3_core_middle_rejected():
    """b 严格在 A 核心内部（0 < b < core_hi）→ b_in_A_core。"""
    dirs = ["up", "up", "down", "up", "down", "up", "down", "up"]
    A = _piv(0, 0, 5, 0, 6)
    B = _piv(1, 6, 7, 1, 8)
    segs, pivs, bars = _a6r3(dirs, A, B, [(10, 0), (10, 0)] + [(11, 5)] * 4 + [(12, 5), (12, 5)])
    rep = _run(segs, pivs, bars, pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_in_A_core"
    assert rep["rejects"][0]["b_core_pos"] == "core_middle"
    assert rep["funnel"]["b_core_core_middle"] == 1


def test_a6r3_skip_last_absorbed_rejected():
    """A 有延伸时取核心末段而非 last_absorbed → b_not_last_absorbed。"""
    A = _piv(0, 0, 5, 0, 6)
    B = _piv(1, 3, 4, 2, 5)
    segs, pivs, bars = _a6r3(D8, A, B, [(10, 0)] * 3 + [(11, 5)] * 3 + [(12, 5), (12, 5)])
    rep = _run(segs, pivs, bars, pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_not_last_absorbed"
    assert rep["rejects"][0]["b_core_pos"] == "core_last"


def test_a6r3_not_breakout_rejected():
    """核心末段作 b 但未越过 A 边界（up: range_hi <= A.zg）→ b_not_breakout。"""
    A = _piv(0, 0, 2, 0, 3, zg=20.0)
    B = _piv(1, 3, 4, 2, 5)
    segs, pivs, bars = _a6r3(D8, A, B, [(10, 0), (10, 0), (10, 0), (11, 5), (12, 5), (12, 5)])
    rep = _run(segs, pivs, bars, pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_not_breakout"
    assert "未越" in rep["rejects"][0]["detail"]
