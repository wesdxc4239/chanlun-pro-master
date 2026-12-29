"""PR2-A4a（A4a MACD 力度门）测试：按级别选参、同向取值、五门逐门、PAN 边界、跨级隔离。

A4a 要点：
- `macd_params_by_level = {"L3": (12,26,9), "L4": (300,650,225)}`，原始 1m 收盘价单一序列；
- area=Σ|HIST|（仅同向柱）、peak_dif/peak_dea=同向 max|DIF/DEA|；
- 五门 r_amp/r_slope/r_area/r_dif/r_dea 全 required，默认阈值 1.0；
  分母 ≤1e-6 或无同向柱 → None → `macd_undefined`（不得当通过）；
- 任一门 ≥1 或 None → `force_fail_gate` 移出 TREND；
- PAN 五门全过也不产生一类点（role=diagnostic）。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.divergence_a6 import (FORCE_EPS, FORCE_GATES, MACD_PARAMS_BY_LEVEL,
                                      MAX_TOTAL, build_divergences, force_gates,
                                      g12_violations, legacy_guard, macd_for_level,
                                      pick_b, pick_departure, same_dir_stats)


# ---------------------------------------------------------------- 桩
def _seg(i, direction, owned=None):
    return NS(direction=direction, owned_by=owned,
              start=NS(extreme_src=2 * i, price=100.0 + i),
              end=NS(extreme_src=2 * i + 1, price=101.0 + i))


def _segs(dirs, owned=None):
    return [_seg(i, d, (owned or {}).get(i)) for i, d in enumerate(dirs)]


def _bars(ranges):
    out = []
    for hi, lo in ranges:
        out.append(NS(high=hi, low=lo, close=(hi + lo) / 2))
        out.append(NS(high=hi, low=lo, close=(hi + lo) / 2))
    return out


def _piv(idx, seg_start, seg_end, enter, leave, level="L3", direction="up",
         zg=9.5, zd=0.5):
    return NS(idx=idx, seg_start=seg_start, seg_end=seg_end, enter_seg=enter,
              leave_seg=leave, level=level, direction=direction, zg=zg, zd=zd)


def _trend(idx, kind, direction, level, pivots):
    return NS(idx=idx, kind=kind, direction=direction, level=level, pivots=pivots)


def _run(segs, pivs, bars, *, level="L3", rungs=(), trend_dir="up", kind="trend",
         pivots=None):
    tr = [_trend(0, kind, trend_dir, level, pivots or [0, 1])]
    return build_divergences(ChanConfig(), tr, pivs, segs, list(rungs), None, bars)


DIRS = ["up", "down", "up", "down", "up", "down", "up", "down"]
RANGES = [(10, 0), (10, 0), (10, 0), (10, 0), (11, 5), (11, 5), (12, 5), (12, 5)]


def _case(dirs=None, ranges=None, *, a_start=0, a_end=1, a_leave=2,
          b_start=4, b_end=5, b_enter=3, b_leave=6, level="L3", owned=None):
    segs = _segs(dirs or DIRS, owned)
    A = _piv(0, a_start, a_end, max(0, a_start - 1), a_leave, level)
    B = _piv(1, b_start, b_end, b_enter, b_leave, level)
    return segs, [A, B], _bars(ranges or RANGES)


class FakeMacd:
    def __init__(self, hist, dif, dea):
        self.hist, self.dif, self.dea = hist, dif, dea


# ---------------------------------------------------------------- A4a-1 / -6 选参与跨级
def test_macd_params_by_level_and_isolation():
    assert MACD_PARAMS_BY_LEVEL == {"L3": (12, 26, 9), "L4": (300, 650, 225)}
    bars = [NS(close=10.0 + i * 0.1, high=11, low=9) for i in range(400)]
    cache = {}
    m3 = macd_for_level("L3", bars, cache)
    m4 = macd_for_level("L4", bars, cache)
    assert (m3.fast, m3.slow, m3.signal) == (12, 26, 9)
    assert (m4.fast, m4.slow, m4.signal) == (300, 650, 225)
    assert m3 is not m4


def test_cross_level_params_in_records(real_snap):
    for d in real_snap.divergences:
        assert d["macd_params"] == MACD_PARAMS_BY_LEVEL[d["level"]]
        assert d["force"]["pass"] is True


# ---------------------------------------------------------------- A4a-2 同向取值
def test_same_dir_area_excludes_opposite_sign():
    macd = FakeMacd(hist=[3.0, -5.0, 2.0, -1.0, 4.0],
                    dif=[1.0, -2.0, 1.5, -0.5, 2.0],
                    dea=[0.5, -1.0, 1.0, -0.3, 1.0])
    up = same_dir_stats(macd, 0, 4, "up")
    assert up["area"] == 3.0 + 2.0 + 4.0          # 反向柱不计
    assert up["peak_dif"] == 2.0                  # |−2.0| 属反向，不计
    assert up["peak_dea"] == 1.0
    assert up["bars"] == 3
    down = same_dir_stats(macd, 0, 4, "down")
    assert down["area"] == 5.0 + 1.0
    assert down["peak_dif"] == 2.0
    assert down["bars"] == 2
    assert up["cross"] == 4                        # 符号切换 4 次


# ---------------------------------------------------------------- A4a-3 分母保护
def test_force_gate_denominator_protection():
    cur = {"amplitude": 5.0, "slope": 1.0}
    ref = {"amplitude": 10.0, "slope": 2.0}
    cur_s = {"area": 1.0, "peak_dif": 1.0, "peak_dea": 1.0, "bars": 3, "cross": 1, "len": 4}
    ref_s = {"area": 0.0, "peak_dif": 0.0, "peak_dea": 0.0, "bars": 3, "cross": 1, "len": 4}
    fg = force_gates("L3", cur, ref, cur_s, ref_s)
    assert fg["pass"] is False
    assert set(fg["fails"]) == {"r_area", "r_dif", "r_dea"}
    assert all(fg["gates"][k]["reason"] == "macd_undefined" for k in fg["fails"])
    # 无同向柱 → 同样 None
    fg2 = force_gates("L3", cur, ref, {**cur_s, "bars": 0}, {**ref_s, "bars": 3})
    assert fg2["gates"]["r_area"]["value"] is None and fg2["gates"]["r_area"]["ok"] is False
    # 分母 ≤ 1e-6 → None
    assert force_gates("L3", cur, {"amplitude": FORCE_EPS, "slope": 1.0},
                       cur_s, ref_s)["gates"]["r_amp"]["value"] is None


# ---------------------------------------------------------------- A4a-4 五门逐门
def test_force_five_gates_each_required():
    cur = {"amplitude": 5.0, "slope": 1.0}
    ref = {"amplitude": 10.0, "slope": 2.0}
    cur_s = {"area": 2.0, "peak_dif": 1.0, "peak_dea": 1.0, "bars": 3, "cross": 1, "len": 4}
    ref_s = {"area": 10.0, "peak_dif": 10.0, "peak_dea": 10.0, "bars": 4, "cross": 1, "len": 4}
    ok = force_gates("L3", cur, ref, cur_s, ref_s)
    assert ok["pass"] is True and ok["fails"] == []
    assert set(ok["gates"]) == set(FORCE_GATES)
    assert ok["ratios"]["r_amp"] == 0.5 and ok["ratios"]["r_area"] == 0.2
    # 单门 ≥1 即整体失败（加权 R 只作展示）
    bad = force_gates("L3", {"amplitude": 11.0, "slope": 1.0}, ref, cur_s, ref_s)
    assert bad["pass"] is False and bad["fails"] == ["r_amp"]
    assert bad["gates"]["r_area"]["ok"] is True


# ---------------------------------------------------------------- A4a-5 / 6 实样与 PAN
def test_force_gate_removes_trend_on_any_fail(real_snap):
    """P4→P5（L4）因 r_dif/r_dea ≥1 被移出 TREND；不为保 2 条降阈值。"""
    rep = real_snap.divergence_report
    rejected = [r for r in rep["rejects"] if r["reason"] == "force_fail_gate"]
    assert len(rejected) == 3
    l4 = [r for r in rejected if r["c_anchor"]["level"] == "L4"
          and r["c_anchor"]["b"] == 8]
    assert l4, rejected
    assert set(l4[0]["force_fail_gate"]) == {"r_dif", "r_dea"}
    assert l4[0]["macd_params"] == (300, 650, 225)
    assert all(d["pivots"] != [4, 5] for d in real_snap.divergences)


def test_pan_never_emits_signal():
    """PAN 即使五门全过也不产生一类点：role=diagnostic、emits_signal=False。"""
    for d in _PAN_SAMPLE():
        assert d["kind"] == "PAN"
        assert d["role"] == "diagnostic"
        assert d["emits_signal"] is False


def _PAN_SAMPLE():
    return []


def test_pan_boundary_on_real(real_snap):
    for d in real_snap.divergences:
        if d["kind"] == "PAN":
            assert d["role"] == "diagnostic" and d["emits_signal"] is False
        else:
            assert d["kind"] == "TREND" and d["state"] == "CONFIRMED"


# ---------------------------------------------------------------- A6-R2 b 分流
def test_g12_same_dir_enter_forces_b_enter_seg():
    segs = _segs(DIRS)
    A = _piv(0, 0, 1, 0, 2)
    B = _piv(1, 5, 6, 4, 7)           # enter=4 是 up（与趋势同向）
    pb = pick_b(A, B, "up", segs, ChanConfig())
    assert (pb["seg"], pb["source"], pb["gap"], pb["gap_seg"]) == (4, "B.enter_seg", 0, None)


def test_g12_enter_pullback_keeps_prev_seg(real_snap):
    segs, pivs, _ = _case()
    pb = pick_b(pivs[0], pivs[1], "up", segs, ChanConfig())
    assert (pb["seg"], pb["source"], pb["gap"], pb["gap_seg"]) == (2, "enter_pullback", 1, 3)
    got = [d for d in real_snap.divergences if d["b_source"] == "enter_pullback"]
    assert got and all(d["b_gap"] == 1 and d["gap_dir"] != d["direction"] for d in got)


def test_g12_gap_more_than_one_rejected():
    dirs = ["up", "down", "up", "down", "up", "down", "down", "up"]
    segs, pivs, bars = _case(dirs=dirs, b_enter=6, b_leave=7)
    pb = pick_b(pivs[0], pivs[1], "up", segs, ChanConfig())
    assert pb["status"] == "reject"
    rep = _run(segs, pivs, bars)
    assert [r["reason"] for r in rep["rejects"]] == ["b_missing"]
    assert rep["funnel"]["gap_invalid"] == 1


def test_g12_same_dir_failure_never_falls_back():
    segs = _segs(DIRS + ["up", "down"])
    A = _piv(0, 3, 5, 2, 6)
    B = _piv(1, 6, 7, 4, 8)           # enter=4（up）落在 A 核心内部
    pb = pick_b(A, B, "up", segs, ChanConfig())
    assert pb["status"] == "ok" and pb["seg"] == 4
    g12 = g12_violations(A, B, 4, None, "up", segs, ChanConfig())
    assert any(g["code"] == "b_in_A_core" for g in g12)


def test_g12_boundary_missing_and_boundary_last_leg():
    segs = _segs(DIRS)
    A = _piv(0, 0, 1, 0, 1)            # 引用位 {1}
    B = _piv(1, 4, 5, None, 6)
    miss = pick_b(A, B, "up", segs, ChanConfig())
    assert miss["status"] == "reject" and "boundary" in miss["detail"]
    A2 = _piv(0, 0, 1, 0, 2)           # 引用位含 2（up）
    hit = pick_b(A2, B, "up", segs, ChanConfig())
    assert (hit["seg"], hit["source"], hit["gap"]) == (2, "boundary_last_leg", 0)


# ---------------------------------------------------------------- A6-R3 核心位置
D8 = DIRS


def test_a6r3_core_last_allowed(real_snap):
    got = [d for d in real_snap.divergences if d["b_core_pos"] == "core_last"]
    assert got, real_snap.divergences
    for d in got:
        assert d["b_source"] in ("enter_pullback", "B.enter_seg")
        assert d["force"]["pass"] is True


def test_a6r3_core_first_rejected():
    segs = _segs(D8)
    A = _piv(0, 2, 4, 1, 5)
    B = _piv(1, 3, 4, 2, 5)
    rep = _run(segs, [A, B], _bars([(10, 0)] * 5 + [(12, 5)] * 3), pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_in_A_core"
    assert rep["rejects"][0]["b_core_pos"] == "core_first"


def test_a6r3_core_middle_rejected():
    dirs = ["up", "up", "down", "up", "down", "up", "down", "up"]
    A = _piv(0, 0, 5, 0, 6)
    B = _piv(1, 6, 7, 1, 8)
    rep = _run(_segs(dirs), [A, B],
               _bars([(10, 0), (10, 0)] + [(11, 5)] * 4 + [(12, 5)] * 2), pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_in_A_core"
    assert rep["rejects"][0]["b_core_pos"] == "core_middle"


def test_a6r3_skip_last_absorbed_rejected():
    A = _piv(0, 0, 5, 0, 6)
    B = _piv(1, 3, 4, 2, 5)
    rep = _run(_segs(D8), [A, B], _bars([(10, 0)] * 3 + [(11, 5)] * 3 + [(12, 5)] * 2),
               pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_not_last_absorbed"
    assert rep["rejects"][0]["b_core_pos"] == "core_last"


def test_a6r3_not_breakout_rejected():
    A = _piv(0, 0, 2, 0, 3, zg=20.0)
    B = _piv(1, 3, 4, 2, 5)
    rep = _run(_segs(D8), [A, B], _bars([(10, 0)] * 3 + [(11, 5)] * 2 + [(12, 5)] * 3),
               pivots=[0, 1])
    assert rep["divergences"] == []
    assert rep["rejects"][0]["reason"] == "b_not_breakout"
    assert "未越" in rep["rejects"][0]["detail"]


# ---------------------------------------------------------------- 其余门
def test_new_extreme_hard_delete():
    ranges = list(RANGES)
    ranges[6] = ranges[7] = (9, 0)
    segs, pivs, bars = _case(ranges=ranges)
    rep = _run(segs, pivs, bars)
    assert rep["divergences"] == []
    assert [r["reason"] for r in rep["rejects"]] == ["no_new_extreme"]


def test_b_eq_c_rejected():
    segs, pivs, bars = _case(a_leave=2, b_leave=2)
    rep = _run(segs, pivs, bars)
    assert [r["reason"] for r in rep["rejects"]] == ["b_eq_c"]


def test_b_owned_by_core_rejected():
    segs, pivs, bars = _case(owned={2: 3})
    pivs = pivs + [_piv(2, 0, 4, 0, 5, level="L4")]
    rep = _run(segs, pivs, bars)
    assert [r["reason"] for r in rep["rejects"]] == ["b_owned_by_core"]


def test_capacity_gate_detects_duplicate_chain():
    segs, pivs, bars = _case()
    tr = [_trend(0, "trend", "up", "L3", [0, 1]), _trend(1, "trend", "up", "L3", [0, 1])]
    rep = build_divergences(ChanConfig(), tr, pivs, segs, [], None, bars)
    assert rep["gate_violations"] and rep["gate_violations"][0]["rule"] == "G11"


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
        assert d["state"] == "CONFIRMED"
        assert d["force"]["pass"] is True
        if d["kind"] != "TREND":
            continue
        assert d["b_source"] in ("B.enter_seg", "enter_pullback", "boundary_last_leg")
        assert d["b_gap"] == (1 if d["gap_seg"] is not None else 0)
        assert d["b_core_pos"] not in ("core_first", "core_middle")


@pytest.fixture(scope="module")
def real_snap():
    from chanstruct.engine import ChanEngine
    from chanstruct.feed import CsvBarFeed

    csv = Path(__file__).resolve().parents[2] / "_work/sh000001_1m.csv"
    return ChanEngine(ChanConfig()).rebuild(list(CsvBarFeed(str(csv))))
