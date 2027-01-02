# -*- coding: utf-8 -*-
"""12 条独立金标永久测试（发起人 2026-12-31 裁定第 5、6 条；2027-01-02 修订）。

修订点：
1. G2/G3 期望值按规则人工推导（离开段 / 回抽终点 / 不回中枢区间 / 中枢级别），
   测试以「时间 + 价格」定位，不出现点编号。
2. N6/N7 两层否定（无盘整背驰信号 + 无任何已入账信号），并各配一条正例：
   3032 ↔ 其后 4531 的 L4 卖三；5218 ↔ 其后 5302 的 L3 买三。
3. 每条金标标「推导依据」：人工推导 / 取自引擎输出（回归快照）。

金标清单（编号 / 内容 / 来源 / 类型 / 推导依据）：
    G1  chain7 一类点（S1）      独立标注  正例  人工推导（S1-R2 + A4b-① 手写表）
    G2  L3 三买                  回归快照  正例  人工推导（按规则推 1441/3813.67 等）
    G3  L3 三卖                  回归快照  正例  人工推导（按规则推 897/3772.56 等）
    G4  L4 三类点（P4 / P23）    回归快照  正例  取自引擎输出（回归快照）
    G5  PAN 全拒                 独立标注  正例  人工推导（9 拒 = 6+3，accepted 0）
    N1  P5  回抽重入 5408        独立标注  反例  人工推导（c7 锚点 + M0 四字段）
    N2  P7  回抽重入 5760        独立标注  反例  人工推导
    N3  P20 回抽重入 12211       独立标注  反例  人工推导
    N4  P24 回抽重入 13950       独立标注  反例  人工推导
    N5  P26 回抽重入 15633       独立标注  反例  人工推导
    N6  3032 不得入账            回归快照  反例  取自引擎输出（回归快照）
    N7  5218 不得入账            回归快照  反例  取自引擎输出（回归快照）
    S1T S1 终态的统计性判定      独立标注  统计项 人工推导（首根越锚价）

口径：
- 三类点 `position_bar == born_at == struct_verdict_bar == 锚点 bar`（A4b-① 裁定 5）。
- L3 三类点锚点 = 封口（回抽）线段端点；买三要求回抽终点 > ZG，卖三要求 < ZD。
- `confirmed_at = max(封口段 c1, 封口段所在 rung 的 confirmed_at)`；
  失效观察窗 `HORIZON=480`，买三 `low < ZG` / 卖三 `high > ZD` 为首个失效 bar。
- N1–N5 的「四字段」= M0 落账的 `outcome / covered_by / reentered_departures / lv_up_candidate`。
- 价格比较统一 `round(x, 2)`；时间/bar/level/状态/原因码精确比较。

统计项：任务书「S1 一类点 25 根即失效」与账本不符：25 根是 born 8886→confirmed 8911
的确认滞后；terminal 8931 是 born 后 45 根、确认后 20 根，且为首根 `high > 4016.39`（4016.70）。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CSV = REPO / "_work" / "sh000001_1m.csv"


@pytest.fixture(scope="module")
def snapshot():
    """只读重建一次基线账本；期望值不在本 fixture 内产生。"""
    from chanstruct.config import ChanConfig
    from chanstruct.engine import ChanEngine
    from chanstruct.feed import CsvBarFeed

    bars = list(CsvBarFeed(str(CSV)))
    return ChanEngine(ChanConfig()).rebuild(bars)


# ---------------------------------------------------------------- helpers
def _dt(snap, bar):
    return datetime.fromisoformat(snap.bars[bar]["dt"])


def _locate(snap, when, price, *, cls=3):
    """按时间 + 价格定位唯一信号，不使用点编号。"""
    hits = [s for s in snap.signals
            if s["class"] == cls and _dt(snap, s["bar"]) == when
            and round(s["price"], 2) == price]
    assert len(hits) == 1, f"{when} @ {price} 期望 1 条，实得 {len(hits)}"
    return hits[0]


def _rows(snap, cls=None):
    rows = list(snap.signals)
    if cls is not None:
        rows = [s for s in rows if s.get("class") == cls]
    return rows


def _center_of_seg(snap, seg_idx, level):
    hits = [p for p in snap.pivots
            if p["level"] == level and p["seg_start"] <= seg_idx <= p["seg_end"]]
    assert len(hits) == 1, f"seg {seg_idx} 的 {level} 中枢期望 1 个，实得 {len(hits)}"
    return hits[0]


def _span(snap, p):
    s = snap.segments[p["seg_start"]]
    e = snap.segments[p["seg_end"]]
    return (min(s["start"]["src_idx"], s["end"]["src_idx"]),
            max(e["start"]["src_idx"], e["end"]["src_idx"]))


def _center_at_bar(snap, bar):
    hits = [p for p in snap.pivots if _span(snap, p)[0] <= bar <= _span(snap, p)[1]]
    assert len(hits) == 1, f"bar {bar} 所在中枢期望 1 个，实得 {len(hits)}"
    return hits[0]


def _assert_common(sig, *, cls, kind, level, bar, price, state, confirmed, terminal):
    assert sig["class"] == cls
    assert sig["kind"] == kind
    assert sig["level"] == level
    assert sig["bar"] == bar
    assert round(sig["price"], 2) == price
    assert sig["position_bar"] == bar
    assert sig["born_at"] == bar
    assert sig["struct_verdict_bar"] == bar
    assert sig["confirmed_at"] == confirmed
    assert sig["terminal_bar"] == terminal
    assert sig["state"] == state
    assert sig["emits_signal"] is False


# ---------------------------------------------------------------- G1
def test_g1_chain7_first_class_point(snapshot):
    """G1 chain7 一类点；来源=独立标注；类型=正例；推导依据=人工推导。"""
    firsts = _rows(snapshot, 1)
    assert len(firsts) == 1
    sig = firsts[0]
    assert sig["source"]["divergence"]["chain"] == 7
    assert sig["kind"] == "sell1"
    assert sig["level"] == "L3"
    assert sig["direction"] == "down"
    assert round(sig["price"], 2) == 4016.39
    assert sig["bar"] == 8886
    assert sig["position_bar"] == 8886
    assert sig["born_at"] == 8886
    assert sig["struct_verdict_bar"] == 8886
    assert sig["confirmed_at"] == 8911
    assert sig["terminal_bar"] == 8931
    assert sig["invalidated_at"] == 8931
    assert sig["state"] == "INVALIDATED"
    assert sig["emits_signal"] is False


def test_g1t_s1_terminal_is_first_break_of_anchor_bar(snapshot):
    """S1T S1 终态统计性判定；来源=独立标注；类型=统计项；推导依据=人工推导。"""
    bars = snapshot.bars
    first_break = next(j for j in range(8886, len(bars)) if bars[j]["high"] > 4016.39)
    assert first_break == 8931
    assert round(bars[8931]["high"], 2) == 4016.70
    assert round(bars[8930]["high"], 2) == 4015.79  # 前一根未越
    assert 8911 - 8886 == 25   # born→confirmed 的确认滞后
    assert 8931 - 8886 == 45   # born→terminal，并非 25


# ---------------------------------------------------------------- G2
def test_g2_l3_buy3_derived_by_rule(snapshot):
    """G2 L3 三买；来源=回归快照；类型=正例；推导依据=人工推导。

    推导：封口（回抽）段 = 止于 2025-09-09 09:32 @3813.67 的下跌段；
    其前一段为向上离开段，终点 3833.14 > 中枢 ZG 3782.78；
    回抽终点 3813.67 仍 > ZG → 未回到中枢区间 → buy3，点级别=L3。
    """
    sig = _locate(snapshot, datetime(2025, 9, 9, 9, 32), 3813.67)
    seal_idx = sig["source"]["seal_seg"]
    seal = snapshot.segments[seal_idx]
    dep = snapshot.segments[seal_idx - 1]
    center = _center_of_seg(snapshot, seal_idx - 1, "L3")

    assert sig["kind"] == "buy3"
    assert seal["direction"] == "down"
    assert seal["end"]["src_idx"] == 1441
    assert round(seal["end"]["price"], 2) == 3813.67
    assert dep["direction"] == "up"
    assert round(dep["end"]["price"], 2) == 3833.14
    assert center["level"] == "L3"
    assert round(center["zg"], 2) == 3782.78
    assert round(center["zd"], 2) == 3771.91
    assert round(dep["end"]["price"], 2) > round(center["zg"], 2)      # 离开段向上越过 ZG
    assert round(seal["end"]["price"], 2) > round(center["zg"], 2)     # 回抽未回到中枢区间
    assert round(sig["source"]["edge"], 2) == round(center["zg"], 2)

    _assert_common(sig, cls=3, kind="buy3", level="L3", bar=1441, price=3813.67,
                   state="CONFIRMED", confirmed=1668, terminal=2148)
    # 确认 = max(封口段 c1 1493, 所在 rung c1 1668)；失效窗 1669..2148 最低 3794.06 > ZG
    assert 1668 - 1493 == 175
    assert min(snapshot.bars[j]["low"] for j in range(1669, 2149)) > center["zg"]


# ---------------------------------------------------------------- G3
def test_g3_l3_sell3_derived_by_rule(snapshot):
    """G3 L3 三卖；来源=回归快照；类型=正例；推导依据=人工推导。

    推导：封口（回抽）段 = 止于 2025-09-04 13:58 @3772.56 的上涨段；
    其前一段为向下离开段，终点 3733.34 < 中枢 ZD 3828.68；
    回抽终点 3772.56 仍 < ZD → 未回到中枢区间 → sell3，点级别=L3。
    """
    sig = _locate(snapshot, datetime(2025, 9, 4, 13, 58), 3772.56)
    seal_idx = sig["source"]["seal_seg"]
    seal = snapshot.segments[seal_idx]
    dep = snapshot.segments[seal_idx - 1]
    center = _center_of_seg(snapshot, seal_idx - 1, "L3")

    assert sig["kind"] == "sell3"
    assert seal["direction"] == "up"
    assert seal["end"]["src_idx"] == 897
    assert round(seal["end"]["price"], 2) == 3772.56
    assert dep["direction"] == "down"
    assert round(dep["end"]["price"], 2) == 3733.34
    assert center["level"] == "L3"
    assert round(center["zg"], 2) == 3868.39
    assert round(center["zd"], 2) == 3828.68
    assert round(dep["end"]["price"], 2) < round(center["zd"], 2)      # 离开段向下越过 ZD
    assert round(seal["end"]["price"], 2) < round(center["zd"], 2)     # 回抽未回到中枢区间
    assert round(sig["source"]["edge"], 2) == round(center["zd"], 2)

    _assert_common(sig, cls=3, kind="sell3", level="L3", bar=897, price=3772.56,
                   state="INVALIDATED", confirmed=976, terminal=1208)
    # 失效 = 确认后首根 high > ZD(3828.68)
    assert 976 - 931 == 45
    assert next(j for j in range(977, 1457) if snapshot.bars[j]["high"] > center["zd"]) == 1208


# ---------------------------------------------------------------- G4
def test_g4_l4_third_points(snapshot):
    """G4 L4 三类点（P4 / P23）；来源=回归快照；类型=正例；推导依据=取自引擎输出（回归快照）。"""
    p4 = [s for s in _rows(snapshot, 3) if s["source"]["pivot_id"] == 4]
    assert len(p4) == 1
    _assert_common(p4[0], cls=3, kind="sell3", level="L4", bar=4531, price=3866.11,
                   state="INVALIDATED", confirmed=4573, terminal=4970)
    p23 = [s for s in _rows(snapshot, 3) if s["source"]["pivot_id"] == 23]
    assert len(p23) == 1
    _assert_common(p23[0], cls=3, kind="sell3", level="L4", bar=13714, price=3890.72,
                   state="CONFIRMED", confirmed=13746, terminal=14226)


# ---------------------------------------------------------------- G5
def test_g5_pan_all_rejected(snapshot):
    """G5 PAN 全拒；来源=独立标注；类型=正例；推导依据=人工推导。"""
    funnel = snapshot.signals_report["funnel"]
    assert funnel["pan_types"] == 9
    assert funnel["accepted_pan"] == 0
    assert funnel["pan_by_reason"] == {"still_in_center": 6, "not_in_chain": 3}
    assert funnel["pan_rows"] == 0
    assert funnel["g22"] == 0
    assert funnel["pan_branch_status"] == "UNVERIFIED"
    assert funnel["pan_branch_verified"] is False

    pans = [d for d in snapshot.divergence_report["rejects"] if d.get("kind") == "PAN"]
    assert len(pans) == 9
    assert {d["reason"] for d in pans} == {"still_in_center", "not_in_chain"}
    assert not [s for s in snapshot.signals if s.get("kind") in ("PAN", "pan")]
    assert not [s for s in snapshot.signals
                if s.get("source", {}).get("divergence", {}).get("kind") == "PAN"]


# ---------------------------------------------------------------- N1–N5
# (pivot_id, level, kind, anchor_bar, anchor_price, outcome, covered_by, reentered, lv_up)
REENTRY_GOLD = [
    (5, "L4", "sell3", 5408, 3936.58, "expansion", 7, 2, False),
    (7, "L4", "buy3", 5760, 3800.11, "trend_continue", None, 10, True),
    (20, "L4", "buy3", 12211, 3926.59, "trend_continue", None, 1, True),
    (24, "L4", "buy3", 13950, 3856.25, "expansion", 26, 2, False),
    (26, "L4", "sell3", 15633, 3923.90, "trend_continue", None, 5, True),
]


@pytest.mark.parametrize("gold", REENTRY_GOLD, ids=[f"N{i+1}_P{g[0]}" for i, g in enumerate(REENTRY_GOLD)])
def test_n1_n5_pullback_reentry_rejected(snapshot, gold):
    """N1–N5 五个 L4 回抽重入点；来源=独立标注；类型=反例；推导依据=人工推导。

    期望（c7 锚点 + M0 四字段）：回抽终点重新进入中枢区间 → 剔除为三类点。
    """
    (pid, level, kind, abar, aprice, outcome, covered_by, reentered, lv_up) = gold

    rej = [x for x in snapshot.signals_report["third_point_rejects"] if x["pivot_id"] == pid]
    assert len(rej) == 1, f"P{pid} 剔除记录应恰 1 条"
    r = rej[0]
    assert r["keep"] is False
    assert r["reason"] == "pullback_reentered"
    assert r["level"] == level
    assert r["kind"] == kind
    assert r["anchor_level"] == "rung"
    assert r["anchor_is_level_end"] is True
    assert r["anchor"]["bar"] == abar
    assert round(r["anchor"]["price"], 2) == aprice

    # 未进入三类点账本
    assert not [s for s in _rows(snapshot, 3) if s["source"]["pivot_id"] == pid]

    # 四字段（M0）：outcome / covered_by / reentered_departures / lv_up_candidate
    pivot = next(p for p in snapshot.pivots if p["idx"] + 1 == pid)
    assert pivot["level"] == level
    assert pivot["outcome"] == outcome
    assert pivot["covered_by"] == covered_by
    assert len(pivot["reentered_departures"]) == reentered
    assert pivot["lv_up_candidate"] is lv_up


# ---------------------------------------------------------------- N6–N7
def test_n6_bar_3032_never_booked(snapshot):
    """N6 3032 不得入账；来源=回归快照；类型=反例；推导依据=取自引擎输出（回归快照）。

    两层否定：① 无盘整背驰信号；② 无任何已入账信号。
    理由：3032 的 K 线区间 [3866.87, 3869.67] 与 P4（L4）的 [ZD,ZG]=[3867.18,3889.32]
    重叠（最低价 3866.87 低于 ZD 0.31 点，最高价 3869.67 ≥ ZD），按 ε=0 判为中枢内 K 线，
    不是回抽终点；该中枢之后的实际 L4 卖三终点在 4531 @3866.11。
    """
    bars = snapshot.bars
    assert datetime.fromisoformat(bars[3032]["dt"]) == datetime(2025, 9, 17, 13, 33)
    assert round(bars[3032]["low"], 2) == 3866.87

    # 层 1：无盘整背驰信号
    assert not [s for s in snapshot.signals
                if s["bar"] == 3032 and s.get("kind") in ("pan_watch", "PAN")]
    # 层 2：无任何已入账信号（含一类/二类/三类/pan_watch）
    assert not [s for s in snapshot.signals if s["bar"] == 3032]

    center = _center_at_bar(snapshot, 3032)
    assert center["level"] == "L4"
    assert round(center["zd"], 2) == 3867.18
    assert round(center["zg"], 2) == 3889.32
    low, high = 3866.87, 3869.67
    assert round(bars[3032]["low"], 2) == low
    assert round(bars[3032]["high"], 2) == high
    # 「在中枢内」= K 线区间与 [ZD,ZG] 重叠，ε=0 严格比较（含边界相接）
    assert low <= round(center["zg"], 2) and high >= round(center["zd"], 2)
    assert low < round(center["zd"], 2)  # 最低价低于 ZD

    # 配对正例：同一中枢之后的 L4 sell3 在 4531 @3866.11
    pos = _locate(snapshot, datetime(2025, 9, 25, 14, 32), 3866.11)
    assert pos["kind"] == "sell3" and pos["level"] == "L4" and pos["bar"] == 4531
    assert pos["bar"] > 3032
    assert round(pos["source"]["edge"], 2) == round(center["zd"], 2)


def test_n7_bar_5218_never_booked(snapshot):
    """N7 5218 不得入账；来源=回归快照；类型=反例；推导依据=取自引擎输出（回归快照）。

    两层否定：① 无盘整背驰信号；② 无任何已入账信号。
    理由：5218 低点 3876.09 = P35（L3）ZD，落在 [DD,GG]=[3855.04,3898.71] 核心区，
    是离开段起点而非回抽终点；实际回抽终点在 5302 @3885.74（> ZG 3880.09）。
    """
    bars = snapshot.bars
    assert datetime.fromisoformat(bars[5218]["dt"]) == datetime(2025, 9, 30, 13, 59)
    assert round(bars[5218]["low"], 2) == 3876.09

    # 层 1：无盘整背驰信号
    assert not [s for s in snapshot.signals
                if s["bar"] == 5218 and s.get("kind") in ("pan_watch", "PAN")]
    # 层 2：无任何已入账信号
    assert not [s for s in snapshot.signals if s["bar"] == 5218]

    center = _center_at_bar(snapshot, 5218)
    assert center["level"] == "L3"
    assert round(center["dd"], 2) == 3855.04
    assert round(center["gg"], 2) == 3898.71
    assert round(center["zd"], 2) == 3876.09
    assert center["dd"] <= bars[5218]["low"] <= center["gg"]

    # 配对正例：同一中枢的 L3 buy3 在 5302 @3885.74
    pos = _locate(snapshot, datetime(2025, 10, 9, 9, 53), 3885.74)
    assert pos["kind"] == "buy3" and pos["level"] == "L3" and pos["bar"] == 5302
    assert pos["bar"] > 5218
    assert _center_of_seg(snapshot, pos["source"]["seal_seg"] - 1, "L3")["idx"] == center["idx"]
    assert round(pos["price"], 2) > round(center["zg"], 2)   # 回抽终点越过 ZG
    assert snapshot.segments[center["seg_end"]]["start"]["src_idx"] == 5218  # 离开段起点
