# -*- coding: utf-8 -*-
"""v8.0 验收测试：共线恒等 / 分档门控 / 粒度隔离 / 区间套 AND / B2 /
前缀一致性 / 买卖点命名 / 事件密度。

被测对象：src/chanbei（生产路）与 tools/candidate_v8.py（干净房）。
"""
from __future__ import annotations

import importlib.util
import json
import random
from collections import defaultdict
from pathlib import Path

import pytest

from chanbei.chain import Move, build_chain
from chanbei.force import SegmentView, classify, compute_force, weak
from chanbei.model import Bar, Center
from chanbei.monitor import Monitor, c_endpoint
from chanbei.nesting import nest_g2
from chanbei.points import first_class, third_class
from chanbei.structure import build_structure_v8

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "fixture_v8.json"
GOLDEN = ROOT / "tests" / "fixtures" / "golden_v8.json"
CANDIDATE = ROOT / "tools" / "candidate_v8.py"
REF_FIXTURE = ROOT / "ref" / "fixture_v8.json"
REF_GOLDEN = ROOT / "ref" / "golden_v8.json"


# --------------------------------------------------------------------- 夹具
@pytest.fixture(scope="module")
def fixture():
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def bars(fixture):
    return [Bar(i=b["i"], ts=b["ts"], o=b["o"], h=b["h"], l=b["l"], c=b["c"])
            for b in fixture["bars"]]


@pytest.fixture(scope="module")
def replay(bars):
    structure = build_structure_v8(bars)
    mon = Monitor(structure, level="L1")
    mon.run()
    return structure, mon


@pytest.fixture(scope="module")
def finalized(replay):
    """在 Monitor.run() 之后补齐 alerts/hints 通道（与 tables.finalize 一致）。"""
    from chanbei.tables import finalize

    structure, mon = replay
    finalize(mon, structure, "L1")
    return mon


@pytest.fixture(scope="module")
def golden():
    with open(GOLDEN, encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def clean_room():
    spec = importlib.util.spec_from_file_location("candidate_v8_cleanroom", CANDIDATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rand_seg(rnd, direction="up", base_px=100.0):
    """随机走势段：起点/终点/跨度/高低都被显式记录。"""
    start = rnd.uniform(50, 150)
    amp = rnd.uniform(0.5, 8.0) * (1 if direction == "up" else -1)
    sb = rnd.randint(0, 400)
    eb = sb + rnd.randint(1, 60)
    end = start + amp
    return SegmentView(idx=0, direction=direction, start_bar=sb, end_bar=eb,
                       start_px=start, end_px=end,
                       high=max(start, end) + rnd.uniform(0, 0.2),
                       low=min(start, end) - rnd.uniform(0, 0.2), complete=True)


# ------------------------------------------------ 1. 共线恒等（多组随机输入）
def test_conlinear_identity_random():
    rnd = random.Random(20261129)
    for _ in range(200):
        base = _rand_seg(rnd)
        seg = _rand_seg(rnd)
        center = Center(0, "L1", "up", 0, 0, 0, 0,
                        zg=max(base.high, seg.high) + 1.0,
                        zd=min(base.low, seg.low) - 1.0,
                        gg=0.0, dd=0.0)
        f = compute_force(seg, base, center)
        raw_amp = f.amp_c / f.amp_b
        raw_slope = (f.amp_c / f.T_c) / (f.amp_b / f.T_b)
        scale = max(1.0, abs(raw_slope))
        # 共线禁令：r_slope 必须恒等于 r_amp*T_b/T_c，不得含独立耗时项
        assert abs(raw_slope - raw_amp * f.T_b / f.T_c) < 1e-9 * scale
        # 对外值只做 4 位取整，底层不得改写公式
        assert abs(f.r_amp - round(raw_amp, 4)) < 1e-12
        assert abs(f.r_slope - round(raw_slope, 4)) < 1e-12
        assert not hasattr(f, "r_time")
        assert f.r_speed == f.r_slope


def test_conlinear_identity_clean_room(clean_room):
    rnd = random.Random(7)
    for _ in range(100):
        base = _rand_seg(rnd)
        seg = _rand_seg(rnd)
        center = {"zg": max(base.high, seg.high) + 1.0,
                  "zd": min(base.low, seg.low) - 1.0}
        seg_d = {"start_bar": seg.start_bar, "end_bar": seg.end_bar,
                 "start_px": seg.start_px, "end_px": seg.end_px,
                 "high": seg.high, "low": seg.low}
        base_d = {"start_bar": base.start_bar, "end_bar": base.end_bar,
                  "start_px": base.start_px, "end_px": base.end_px,
                  "high": base.high, "low": base.low}
        f = clean_room.force(seg_d, base_d, center)
        t_b = max(base.end_bar - base.start_bar, 1)
        t_c = max(seg.end_bar - seg.start_bar, 1)
        r_amp = abs(seg.end_px - seg.start_px) / abs(base.end_px - base.start_px)
        r_slope = (abs(seg.end_px - seg.start_px) / t_c) / \
                  (abs(base.end_px - base.start_px) / t_b)
        assert abs(r_slope - r_amp * t_b / t_c) < 1e-9 * max(1.0, abs(r_slope))
        assert abs(f["r_slope"] - round(r_slope, 4)) < 1e-12


# ------------- 2. 审计 P0-1/P0-2/P0-3：位置项退出 R、progress 不再是开关、证伪双条件
def _fixed_seg(start_bar=0, end_bar=20, start_px=100.0, end_px=101.0,
               direction="up", high=None, low=None):
    return SegmentView(idx=0, direction=direction, start_bar=start_bar,
                       end_bar=end_bar, start_px=start_px, end_px=end_px,
                       high=max(start_px, end_px) if high is None else high,
                       low=min(start_px, end_px) if low is None else low,
                       complete=True)


def test_position_term_not_in_R():
    """P0-1：同一对段，换一个极窄/极宽的中枢，R 必须完全不变。"""
    base = _fixed_seg(0, 20, 100.0, 110.0)
    seg = _fixed_seg(20, 40, 110.0, 111.0)
    wide = Center(0, "L1", "up", 0, 0, 0, 0, zg=200.0, zd=0.0, gg=0.0, dd=0.0)
    narrow = Center(0, "L1", "up", 0, 0, 0, 0, zg=110.01, zd=110.0,
                    gg=0.0, dd=0.0)
    f1 = compute_force(seg, base, wide)
    f2 = compute_force(seg, base, narrow)
    assert f1.R == f2.R, "R 仍受位置项影响"
    assert f1.R_raw == pytest.approx(0.5625 * f1.r_amp_raw
                                     + 0.4375 * f1.r_slope_raw, rel=1e-12)
    # r_ctr 仍输出，但不进入 R
    assert f2.r_ctr > f1.r_ctr
    # 审计 §7.2：幅度/速度双衰、band 极窄，不得被位置项顶成 FALSIFIED
    assert f2.r_ctr > 10.0
    assert classify(f2, 0.5, gated=True, mature=True) == "WEAKENING"


def test_progress_is_diagnostic_not_gate():
    """P0-2：progress<1 不再阻断；结构成熟度才是开关。"""
    base = _fixed_seg(0, 20, 100.0, 110.0)
    seg = _fixed_seg(20, 40, 110.0, 111.0)   # 幅度 10%，速度也衰减
    center = Center(0, "L1", "up", 0, 0, 0, 0, zg=200.0, zd=0.0,
                    gg=0.0, dd=0.0)
    f = compute_force(seg, base, center)
    assert weak(f)
    for p in (0.1, 0.3, 0.9):
        assert classify(f, p, gated=True, mature=True) == "WEAKENING"
        assert classify(f, p, gated=True, mature=False) == "C_SEG_INCOMPLETE"


def test_falsified_requires_both_amp_and_slope():
    """P0-3：r_slope>=1 单独不证伪；必须 r_amp>=1 且 r_slope>=1。"""
    base = _fixed_seg(0, 40, 100.0, 110.0)      # amp_b=10, T_b=40
    fast = _fixed_seg(40, 50, 110.0, 115.0)     # amp_c=5, T_c=10 -> r_slope=2
    center = Center(0, "L1", "up", 0, 0, 0, 0, zg=200.0, zd=0.0,
                    gg=0.0, dd=0.0)
    f = compute_force(fast, base, center)
    assert f.r_amp_raw < 1.0 and f.r_slope_raw >= 1.0
    assert classify(f, 0.5, gated=True, mature=True) != "FALSIFIED"

    long_ = _fixed_seg(40, 90, 110.0, 130.0)    # amp_c=20, T_c=50 -> 两项都>=1
    f2 = compute_force(long_, base, center)
    assert f2.r_amp_raw >= 1.0 and f2.r_slope_raw >= 1.0
    assert classify(f2, 2.0, gated=True, mature=True) == "FALSIFIED"


def test_progress_gating_clean_room(clean_room):
    rnd = random.Random(13)
    for _ in range(100):
        direction = "up"
        sb = rnd.randint(0, 300)
        base = {"start_bar": sb, "end_bar": sb + 20, "start_px": 100.0,
                "end_px": 100.0 + rnd.uniform(1, 5),
                "high": 110.0, "low": 99.0}
        seg = {"start_bar": sb + 20, "end_bar": sb + 20 + rnd.randint(1, 30),
               "start_px": 101.0, "end_px": 101.0 + rnd.uniform(0.1, 1.0),
               "high": 105.0, "low": 100.0}
        center = {"zg": 200.0, "zd": 0.0}
        f = clean_room.force(seg, base, center)
        for p in (0.0, 0.1, 0.29):
            assert clean_room.judge(f, p, True) == "IN_CENTER"
        for p in (0.3, 0.5, 0.99):
            assert clean_room.judge(f, p, True) != "WEAKENING"


# ------------------------------------------- 3. 事件流只含 G1（无 G2/G3 混流）
def test_events_only_g1(replay):
    _, mon = replay
    assert mon.events, "生产输出没有任何 G1 事件（空转）"
    for e in mon.events:
        assert str(e["pair"]).startswith("G1:"), e["pair"]
        assert not str(e["pair"]).startswith("G2:"), e["pair"]
        assert not str(e["pair"]).startswith("G3:"), e["pair"]
        assert e["nest_level"] != "G3"


# --------------------------------------------- 4. 区间套 AND（OR 不得冒充 AND）
def _nest_case(prev_amp: float, ref_amp: float,
               with_prev: bool = True, with_ref: bool = True):
    """内部笔恒弱；prev（前同向 m1 段）/ ref（进入段 A）幅度决定比较结果。"""
    c = {"idx": 1, "direction": "up", "seg_start": 0, "seg_end": 1,
         "start_bar": 10, "end_bar": 40, "open_bar": 5, "zg": 1000.0, "zd": 0.0}
    base = {"idx": 0, "dir": "up", "start_bar": 10, "end_bar": 30,
            "start_px": 95.0, "end_px": 100.0, "high": 100.0, "low": 95.0}
    tail = {"idx": 1, "dir": "up", "start_bar": 30, "end_bar": 40,
            "start_px": 100.0, "end_px": 101.0, "high": 101.0, "low": 100.0}
    prev_tail = {"idx": 2, "dir": "up", "start_bar": 0, "end_bar": 10,
                 "start_px": 100.0, "end_px": 100.0 + prev_amp,
                 "high": 100.0 + prev_amp, "low": 100.0,
                 "granularity": "G2", "level": None}
    ref = {"idx": 0, "dir": "up", "start_bar": 0, "end_bar": 10,
           "start_px": 100.0, "end_px": 100.0 + ref_amp,
           "high": 100.0 + ref_amp, "low": 100.0,
           "granularity": "G2", "level": None}
    pc = {"idx": 0, "direction": "up", "seg_start": 2, "seg_end": 2,
          "start_bar": 0, "end_bar": 10, "open_bar": 1, "zg": 1000.0, "zd": 0.0}
    g2 = [c] if not with_prev else [pc, c]
    # 中枢内同向段（prev_line）与进入段（g1_ref）是两个不同对象
    m2 = [prev_tail] if with_prev else []
    leg = {"start_bar": 10, "end_bar": 1000, "start_px": 100.0,
           "end_px": 101.0, "high": 101.0, "low": 100.0, "direction": "up",
           "granularity": "G2", "level": None}
    A = ref if with_ref else None
    return [base, tail, prev_tail], g2, m2, A, leg


def test_nest_is_and_not_or():
    # 前置关不满足（离开段不强于中枢内同向段）：PARTIAL_NEST
    bis, g2, m2, A, leg = _nest_case(prev_amp=10.0, ref_amp=0.5)
    nd = nest_g2(bis, g2, m2, A, leg, "up", force_bar=100)
    assert nd["checks"] == {"inner": True, "prev_line": False, "g1_ref": False}
    assert nd["nest_state"] == "PARTIAL_NEST"

    # 三者全真才 CONFIRMED：离开段 > 中枢内同向段，且离开段 < 进入段
    bis, g2, m2, A, leg = _nest_case(prev_amp=0.2, ref_amp=2.0)
    nd = nest_g2(bis, g2, m2, A, leg, "up", force_bar=100)
    assert nd["checks"] == {"inner": True, "prev_line": True, "g1_ref": True}
    assert nd["nest_state"] == "CONFIRMED"


def test_nest_missing_is_not_negative():
    """P1-1：prev/ref 缺失记原因码，不计入 checks 的 False；证据不全只判 PARTIAL。"""
    bis, g2, m2, A, leg = _nest_case(prev_amp=0.2, ref_amp=0.5,
                                     with_prev=False, with_ref=False)
    nd = nest_g2(bis, g2, m2, A, leg, "up", force_bar=100)
    assert nd["checks"] == {"inner": True}
    assert set(nd["missing"]) == {"NO_PREV_LINE", "NO_G1_REF"}
    assert nd["nest_state"] == "PARTIAL_NEST"


# --------------------------------------------- 5. B2：C 终点 = 窗口内趋势极值
def test_b2_endpoint_is_window_extreme(bars):
    with open(GOLDEN, encoding="utf-8") as fh:
        ev = json.load(fh)["events"][0]
    lo, hi = ev["C"]
    direction = ev["pair"].rsplit("#", 1)[-1]
    ext_t, ext_px = c_endpoint(bars, lo, hi, direction)
    assert ext_t == hi
    window = bars[lo:hi + 1]
    if direction == "up":
        assert ext_px == max(b.h for b in window) == bars[hi].h
    else:
        assert ext_px == min(b.l for b in window) == bars[hi].l


# ------------------------------------------- 6. 前缀一致性（30 个随机截断点）
def test_prefix_consistency(bars):
    full = build_chain(build_structure_v8(bars))
    rnd = random.Random(20261129)
    cuts = sorted(rnd.sample(range(300, len(bars)), 30))

    def key(c):
        # bars[:t] 的最后一根是 t-1，故 t 时刻可用 <=> open_bar < t。
        # 只比形成期几何；end_bar/seg_end/gg/dd 会随生长追加，属归档字段。
        return (c.idx, c.seg_start, round(c.zg, 6), round(c.zd, 6), c.open_bar)

    def usable(cs, t):
        return [key(c) for c in cs
                if c.open_bar is not None and c.open_bar < t]

    for t in cuts:
        part = build_chain(build_structure_v8(bars[:t]))
        assert usable(full.g1, t) == usable(part.g1, t), f"G1 前缀不一致 t={t}"
        assert usable(full.g2, t) == usable(part.g2, t), f"G2 前缀不一致 t={t}"


# ------------------------- 7. 买卖点：TREND_BC -> buy1/sell1 + div_ref；结构源分流
def test_points_naming_and_structure_only_flow(bars):
    ev_up = {"force_bar": 100, "ts": bars[100].ts, "pair": "G1:5-6#up",
             "state": "TREND_BC", "R": 0.5, "C": [90, 100],
             "nest_R": 0.45, "nest_state": "CONFIRMED"}
    ev_down = dict(ev_up, pair="G1:5-6#down")
    up_pts = first_class(bars, [ev_up], "L1")
    down_pts = first_class(bars, [ev_down], "L1")
    assert up_pts and up_pts[0]["kind"] == "sell1"
    assert down_pts and down_pts[0]["kind"] == "buy1"
    for p in up_pts + down_pts:
        assert p["div_ref"]
        assert p["div_source"] != "STRUCTURE_ONLY"

    # 三类点：结构源只进 context，不得进信号流
    c = Center(0, "L1", "up", seg_start=0, seg_end=2, start_bar=0, end_bar=10,
               zg=100.0, zd=95.0, gg=110.0, dd=90.0, dep_seg=0)
    d = Move(0, "up", 10, 15, 100.0, 103.0, 103.0, 101.0, 16, "G2", None)
    r = Move(1, "down", 15, 20, 103.0, 102.0, 103.0, 102.0, 20, "G2", None)

    class _Chain:
        g1 = [c]
        m1 = [d, r]

    signals_off, context_off = third_class(bars, _Chain(), set(), "L1")
    assert not signals_off
    assert context_off and all(p["div_source"] == "STRUCTURE_ONLY"
                               for p in context_off)

    signals_on, context_on = third_class(bars, _Chain(), {0}, "L1")
    assert signals_on and not context_on
    assert all(p["div_source"] != "STRUCTURE_ONLY" for p in signals_on)
    assert all(p["div_ref"] for p in signals_on)


# --------------------------------------------- 8. 密度：G1 事件 ≤1/日 且 >0
def test_event_density(replay, fixture):
    _, mon = replay
    days = {b["ts"][:10] for b in fixture["bars"]}
    assert days
    n_ev = len(mon.events)
    assert n_ev > 0, "系统空转：无任何 G1 事件"
    assert n_ev / len(days) <= 1.0, f"{n_ev}/{len(days)} 过密"


# --------------------------------- 11. alerts：次级别预警流单列且不混流
def test_alerts_subsidiary_stream(finalized, fixture):
    alerts = finalized.alerts
    assert alerts, "次级别预警通道空转"

    ev_pairs = {e["pair"] for e in finalized.events}
    ev_by_pair = {}
    for e in finalized.events:
        ev_by_pair.setdefault(e["pair"], e)
    for a in alerts:
        assert a["granularity"] == "G2", a["pair"]
        assert a["level"] is None, a["pair"]
        assert a["state"] == "ALERT", a["pair"]
        assert str(a["pair"]).startswith("G2:"), a["pair"]
        assert a["pair"] not in ev_pairs, f"预警混入事件流：{a['pair']}"
        assert a["force_bar"] == a["t"] and a["confirm_bar"] is None
        assert a["parent"] in ev_by_pair, f"预警父级不存在：{a['parent']}"
        states = {e["state"] for e in finalized.events if e["pair"] == a["parent"]}
        assert (a["parent_state"] == "PRE_WARNING"
                or a["parent_state"] in states), a["pair"]
        assert a["sampled_state"] in ("IN_CENTER", "C_SEG_INCOMPLETE", "LEFT",
                                      "NEUTRAL", "SPEED_DECAY", "WEAKENING",
                                      "FALSIFIED", "NO_COMPARE")

    # v8.1：分母随周期（1m -> 240）；非空 + 每 G1 事件实例≥1 + ≤10/日
    days = len(fixture["bars"]) / 240.0
    dens = len(alerts) / days
    assert dens <= 10, f"预警密度 {dens:.3f}/日 > 10"
    per_inst: dict = {}
    for a in alerts:
        per_inst[a["parent"]] = per_inst.get(a["parent"], 0) + 1
    for e in finalized.events:
        if e["state"] in ("TREND_BC", "BC_CANDIDATE"):
            assert per_inst.get(e["pair"], 0) >= 1, \
                f"G1 趋势事件 {e['pair']} 无任何预警"


# --------------------------------- 12. hints：3K 类背驰单列且不混流
def test_hints_3k_stream(finalized):
    hints = finalized.hints
    assert hints, "3K 类背驰通道空转"

    ev_pairs = {e["pair"] for e in finalized.events}
    alert_pairs = {a["pair"] for a in finalized.alerts}
    for h in hints:
        assert h["granularity"] == "G3K", h["pair"]
        assert h["state"] == "G3K_BC", h["pair"]
        assert h["level"] is None, h["pair"]
        assert h["center"]["zg"] > h["center"]["zd"], h["pair"]
        assert h["center"]["gg"] >= h["center"]["zg"], h["pair"]
        assert h["center"]["dd"] <= h["center"]["zd"], h["pair"]
        assert h["force_bar"] >= h["C"][0], h["pair"]
        assert h["pair"] not in ev_pairs, f"3K 混入事件流：{h['pair']}"
        assert h["pair"] not in alert_pairs, f"3K 混入预警流：{h['pair']}"
    assert set(finalized.hint_reasons) <= {"NO_A_SEG", "NO_OVERLAP",
                                           "IN_CLASS_CENTER", "NO_DEPARTURE"}


# ------------------- 13. 终态：FALSIFIED 后须先出现 RESET 才能再次 WEAKENING/发事件
def test_terminal_state_after_falsified(finalized):
    by_pair = defaultdict(list)
    for r in finalized.rows:
        by_pair[r["pair"]].append(r)

    for pair, rows in by_pair.items():
        rows.sort(key=lambda x: x["t"])
        seen_falsified = reset = False
        for r in rows:
            if r.get("pool") != "TREND":
                continue
            if r["state"] == "FALSIFIED":
                seen_falsified, reset = True, False
            elif r.get("reason") == "RESET_AFTER_FALSIFIED":
                reset = True
            elif seen_falsified and r["state"] == "WEAKENING":
                assert reset, f"{pair} FALSIFIED 后未重置就再次 WEAKENING t={r['t']}"
                seen_falsified, reset = False, False

    for e in finalized.events:
        if e.get("pool") != "TREND":
            continue
        rows = sorted(by_pair[e["pair"]], key=lambda x: x["t"])
        state, reset = "OK", True
        for r in rows:
            if r["t"] >= e["t"]:
                break
            if r["state"] == "FALSIFIED":
                state, reset = "FALSIFIED", False
            elif r.get("reason") == "RESET_AFTER_FALSIFIED":
                reset = True
        if state == "FALSIFIED":
            assert reset, f"{e['pair']} FALSIFIED 后未重置仍发事件 t={e['t']}"


# ---------------- 14. 官方 fixture：新口径自洽（不再对齐 v8.0 golden 计数）
def test_cross_sample_official_fixture():
    from chanbei.tables import build_result

    with open(REF_FIXTURE, encoding="utf-8") as fh:
        fx = json.load(fh)
    bars = [Bar(i=b["i"], ts=b["ts"], o=b["o"], h=b["h"], l=b["l"], c=b["c"])
            for b in fx["bars"]]
    structure = build_structure_v8(bars)
    mon = Monitor(structure, level="L1")
    mon.run()
    res = build_result(mon, structure, "L1")

    assert res["table1"], "官方样本无逐根行"
    for e in res["table2"]:
        assert str(e["pair"]).startswith("G1:"), e["pair"]
    for h in res["hints"]:
        assert h["state"] == "G3K_BC"
    for a in res["alerts"]:
        assert a["granularity"] == "G2" and a["level"] is None
    # 审计 P0-1：R 只能由幅度/斜率两项构成
    for r in res["table1"]:
        if r["R"] is None:
            continue
        want = round(0.5625 * r["r_amp"] + 0.4375 * r["r_slope"], 4)
        assert abs(r["R"] - want) < 1e-3, (r["pair"], r["t"], r["R"], want)


# ---------------- 15. 审计 P0-5：run() 与 now() 同一状态机
def test_run_now_consistency(finalized):
    last_t = len(finalized.bars) - 1
    rows = {(r["pair"], r["t"]): r for r in finalized.rows}
    now = finalized.now()
    assert now["levels"]
    for lv in now["levels"]:
        row = rows.get((lv["pair"], last_t))
        assert row is not None, f"当下行 {lv['pair']} 未复用逐根行"
        assert lv["state"] == row["state"], lv["pair"]
        assert lv["progress"] == row["progress"], lv["pair"]


# ---------------- 16. v8.2：趋势/盘积分池与硬前提
def test_v82_pools_and_hard_preconditions(finalized):
    pools = {r["pool"] for r in finalized.rows}
    assert "CONSOLIDATION" in pools
    assert pools <= {"TREND", "CONSOLIDATION"}
    for r in finalized.rows:
        pre = r["preconditions"]
        if r["pool"] == "TREND":
            assert pre["trend_ok"] and pre["hard_ok"]
            assert pre["ab_same_level"] and pre["centers"] >= 2 and pre["b_le_c"]
            # 最新分流：无 GG/DD 重叠 + 有三类买卖点
            assert pre["c_has_third_class_B"]
            assert pre["gg_dd_overlap"] is False
        else:
            assert not pre["trend_ok"]
            assert pre["gg_dd_overlap"] or not pre["c_has_third_class_B"]
    for e in finalized.events:
        assert e["pool"] in ("TREND", "CONSOLIDATION")
        if e["state"] == "TREND_BC":
            pre = e["preconditions"]
            assert pre["trend_ok"] and pre["c_has_third_class_B"]
            assert pre["gg_dd_overlap"] is False


def test_v82_third_class_bar_hard_gate():
    from chanbei.classify import third_class_bar
    center = {"end_bar": 10, "zg": 100.0, "zd": 90.0}
    broken = {"direction": "up", "start_bar": 10, "end_bar": 20,
              "high": 105.0, "low": 99.0, "conf_bar": 21}
    pull_ok = {"direction": "down", "start_bar": 20, "end_bar": 30,
               "high": 104.0, "low": 101.0, "conf_bar": 31}
    pull_bad = {"direction": "down", "start_bar": 20, "end_bar": 30,
                "high": 104.0, "low": 99.0, "conf_bar": 31}
    assert third_class_bar([broken, pull_ok], center, "up") == 31
    assert third_class_bar([broken, pull_bad], center, "up") is None


# ---------------- 17. v8.2：盘整背驰两支（不破中枢 / 破后重回）
def test_v82_consolidation_branches(finalized):
    branches = {r["branch"] for r in finalized.rows}
    assert {"IN_CENTER", "BREAKOUT_HOLD"} <= branches
    # 串行过关后：任何 WEAKENING 行都必须先过“离开段>中枢内同向段”前置关
    for r in finalized.rows:
        if r["state"] == "WEAKENING":
            assert r["serial_stage"] == "WEAKENING"
            assert r["dual_ratio_ok"] is True
            assert r["R_center_gate_ok"] is True and r["R_entry_ok"] is True
    for e in finalized.events:
        assert e["serial_stage"] == "WEAKENING"
        if e["state"] == "CONSOLIDATION_BC":
            assert e["branch"] in ("IN_CENTER", "BREAKOUT_HOLD",
                                   "BREAKOUT_REENTRY")


# ---------------- 18. v8.2：MACD 面积作为并列证据
def test_v82_macd_confirm_or_downgrade(finalized):
    ev = finalized.events
    assert ev and all(e["macd_role"] == "CONFIRM_OR_DOWNGRADE" for e in ev)
    assert any(e["macd_available"] for e in ev)
    for e in ev:
        assert e["macd_confidence"] in ("HIGH", "MEDIUM", "LOW")
        if e["macd_available"]:
            assert (e["macd_confirm"] or e["macd_downgrade"])
            assert e["macd_confidence"] == (
                "HIGH" if e["macd_confirm"] else "LOW")
    # 存在 R 弱但 MACD 面积比 >1 的事件：证明两者不是同一个判据
    assert any(e["state"] == "WEAKENING" and e["macd_ratio"] is not None
               and e["macd_ratio"] > 1.0 for e in finalized.rows)


# ---------------- 20. v8.2：线段及以上中枢 9 段升级切割，笔类中枢不升级
def test_v82_upgrade_split_only_above_bi():
    from chanbei.chain import Move, build_centers_from_moves
    moves = [Move(idx=i, direction="up" if i % 2 == 0 else "down",
                  start_bar=i * 10, end_bar=(i + 1) * 10,
                  start_px=100.0, end_px=101.0, high=102.0, low=99.0,
                  conf_bar=(i + 1) * 10 + 1, granularity="G1", level="L1")
             for i in range(12)]
    plain = build_centers_from_moves(moves, max_segments=None)
    assert len(plain) == 1
    assert plain[0].seg_end - plain[0].seg_start + 1 == 12
    split = build_centers_from_moves(moves, max_segments=9)
    assert len(split) >= 2
    assert split[0].seg_end - split[0].seg_start + 1 == 9
    assert getattr(split[0], "upgraded", False)


# ---------------- 19. v8.2：L2 上下文门
# ---------------- 22. v8.2：单中枢盘整与无中枢线段
def test_v82_single_center_consolidation():
    from types import SimpleNamespace
    from chanbei.classify import classify_pair
    A = SegmentView(idx=-1, direction="up", start_bar=0, end_bar=10,
                    start_px=90.0, end_px=100.0, high=101.0, low=89.0,
                    complete=True, granularity="G2", level=None)
    B = SimpleNamespace(idx=0, level="L1", granularity="G1",
                        start_bar=10, end_bar=40, end_px=100.0,
                        gg=110.0, dd=95.0, zg=108.0, zd=98.0,
                        seg_start=0, seg_end=8, direction="up")
    leg = SegmentView(idx=-1, direction="up", start_bar=40, end_bar=60,
                      start_px=100.0, end_px=111.0, high=112.0, low=99.0,
                      complete=False, granularity="G2", level=None)
    chain = SimpleNamespace(g1=[B], g2=[], bis=[], m2=[])
    p = classify_pair(chain, 0, leg, 60, 60,
                      base={"centers": 0, "seg_b": {}}, entry=A,
                      single=True)
    assert p.ab_same_level is True
    assert p.entry_rule == "TREND_START_TO_CENTER"
    assert p.trend_ok is False and p.pool == "CONSOLIDATION"


def test_v82_line_no_center_hints():
    from types import SimpleNamespace
    from chanbei.hints import line_no_center_hints
    def mv(i, d, b0, b1, p0, p1, hi, lo):
        return SimpleNamespace(idx=i, direction=d, start_bar=b0, end_bar=b1,
                               start_px=p0, end_px=p1, high=hi, low=lo,
                               granularity="G2", level=None)
    m1 = [
        mv(0, "up", 0, 10, 90, 100, 101, 89),
        mv(1, "down", 10, 20, 100, 95, 101, 94),
        mv(2, "up", 20, 30, 95, 108, 109, 94),   # entry 3-4
        mv(3, "down", 30, 40, 108, 104, 109, 103),
        mv(4, "up", 40, 50, 104, 110, 112, 103),  # leave 5-6
    ]
    bars = [SimpleNamespace(ts=i, h=0, l=0) for i in range(64)]
    out = line_no_center_hints(m1, [], bars)
    assert any(h["pair"].endswith("#up") for h in out)
    for h in out:
        assert h["state"] == "LINE_BC" and h["granularity"] == "G2"
        assert h["comparison_levels"]["leave"] == ["G2", "G2"]
def test_v82_level_guard_rejects_cross_level():
    from types import SimpleNamespace
    from chanbei.levelguard import LevelMismatch, compare_force, same_level
    bi = SimpleNamespace()                    # 默认 G3
    seg = SimpleNamespace(granularity="G1")   # 走势段
    assert not same_level(bi, seg)
    with pytest.raises(LevelMismatch):
        compare_force(bi, seg, kind="SHOULD_FAIL")
    assert same_level(SimpleNamespace(granularity="G3"),
                      SimpleNamespace(granularity="G3"))


def test_v82_event_comparison_levels_same(finalized):
    for e in finalized.events:
        levels = e.get("comparison_levels") or {}
        for pair in levels.values():
            assert pair[0] == pair[1], (e["pair"], pair)


# ---------------- 19. v8.2：L2 上下文门
def test_v82_l2_context_gate(finalized):
    now = finalized.now()
    assert now["l2_summary"] and now["l2_summary"]["l2_centers"] >= 1
    assert now["levels"]
    assert all("l2_context" in lv for lv in now["levels"])
    for e in finalized.events:
        ctx = e["l2_context"]
        assert set(ctx) >= {"level", "note", "l2", "actionable"}
        assert ctx["level"] in ("HIGH", "MINOR_PULLBACK", "NEUTRAL")


# ---------------- 23. v8.2：GG/DD 无重叠才是趋势
def test_v82_gg_dd_overlap_gate():
    from types import SimpleNamespace
    from chanbei.classify import gg_dd_overlap

    A = SimpleNamespace(high=100.0, low=90.0)
    B_far = SimpleNamespace(gg=120.0, dd=105.0)
    B_near = SimpleNamespace(gg=110.0, dd=95.0)
    A_down = SimpleNamespace(high=130.0, low=120.0)
    assert gg_dd_overlap(A, B_far) is False       # 向上：A 完全在 B 下方
    assert gg_dd_overlap(A, B_near) is True       # 有重叠
    assert gg_dd_overlap(A_down, B_near) is False  # 向下：A 完全在 B 上方


# ---------------- 24. v8.2：三类点前后两个同向走势的内部比较
def test_v82_tc_internal_ratio_around_third_class():
    from chanbei.classify import tc_internal_ratio

    center = {"end_bar": 10, "zg": 100.0, "zd": 90.0}
    b1 = {"direction": "up", "start_bar": 10, "end_bar": 20,
          "start_px": 100.0, "end_px": 110.0, "high": 111.0, "low": 99.0,
          "conf_bar": 21}
    b2 = {"direction": "down", "start_bar": 20, "end_bar": 30,
          "start_px": 110.0, "end_px": 104.0, "high": 110.0, "low": 103.0,
          "conf_bar": 31}
    b3 = {"direction": "up", "start_bar": 30, "end_bar": 40,
          "start_px": 104.0, "end_px": 107.0, "high": 108.0, "low": 103.0,
          "conf_bar": 41}
    out = tc_internal_ratio([b1, b2, b3], center, "up")
    assert out is not None
    assert out["before"] == [10, 20] and out["after"] == [30, 40]
    assert out["tc_bar"] == 31
    assert out["R"] < 1.0 and out["weak"] is True


# ---------------- 25. v8.2：删除「反向进入取第一个同向」
def test_v82_center_internal_always_last_same_dir():
    from chanbei.nesting import _center_base_bi, _prev_ref_bi

    center = {"direction": "down", "seg_start": 0, "seg_end": 3}
    bis = [
        {"direction": "up", "start_bar": 0, "end_bar": 1},
        {"direction": "down", "start_bar": 1, "end_bar": 2},
        {"direction": "up", "start_bar": 2, "end_bar": 3},
        {"direction": "down", "start_bar": 3, "end_bar": 4},
    ]
    # 中枢方向与离开方向相反时，也取最后一个同向笔（不再回退到第一个）
    assert _center_base_bi(bis, center, "up")["start_bar"] == 0
    assert _prev_ref_bi(bis, center, "up")["start_bar"] == 2


# ---------------- 27. v8.2：串行过关严格比较（无 EPS / 不放宽 ≥1）
def test_v82_serial_gate_strict():
    from chanbei.monitor import Monitor

    stage = Monitor._serial_stage
    assert stage(None, 1.0001, 0.5) == "WEAKENING"
    assert stage(None, 1.0, 0.5) == "NOT_DEPARTURE_FORCE"
    assert stage(None, 1.2, 1.0) == "EXTENDING"
    assert stage(None, 1.2, 1.0001) == "EXTENDING"
    assert stage(1.0, 1.2, 0.5) == "TC_INTERNAL_WEAK"
    assert stage(1.0001, 1.2, 0.5) == "WEAKENING"
    assert stage(None, None, 0.5) == "NOT_DEPARTURE_FORCE"


# ---------------- 26. v8.2：双比值前置关（离开>中枢内段，再 离开<进入）
def test_v82_dual_ratio_pre_gate(finalized):
    # 前置关单元语义：离开段力度 > 中枢内同向段，且离开段 < 进入段
    bis, g2, m2, A, leg = _nest_case(prev_amp=0.2, ref_amp=2.0)
    nd = nest_g2(bis, g2, m2, A, leg, "up", force_bar=100)
    assert nd["center_gate"] is True and nd["entry_weak"] is True
    bis, g2, m2, A, leg = _nest_case(prev_amp=10.0, ref_amp=0.5)
    nd = nest_g2(bis, g2, m2, A, leg, "up", force_bar=100)
    assert nd["center_gate"] is False and nd["entry_weak"] is False

    for e in finalized.events:
        assert e["R_entry_ok"] == (e["R_entry"] is not None
                                   and e["R_entry"] < 1.0)
        assert e["dual_ratio_ok"] == bool(e["R_center_gate_ok"]
                                          and e["R_entry_ok"])
    # 趋势分支：若存在趋势事件，必须同时通过前置关与进入段弱判
    for e in finalized.events:
        if e["pool"] == "TREND":
            assert e["R_entry_ok"] is True and e["R_entry"] < 1.0
            assert e["R_center_gate_ok"] is True
            assert e["R_center_seg"] is not None and e["R_center_seg"] >= 1.0
            assert e["dual_ratio_ok"] is True
