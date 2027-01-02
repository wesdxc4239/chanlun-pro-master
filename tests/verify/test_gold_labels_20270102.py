# -*- coding: utf-8 -*-
"""12 条独立金标永久测试（发起人 2026-12-31 裁定第 5、6 条）。

固化为永久测试：G1–G5（5 正例）+ N1–N7（7 反例），另将 S1 的统计性终态单独断言。
全部期望值均为本文件内写死的字面量，不在运行时由引擎输出推导；引擎只提供 actual。

来源与类型（独立标注 / 回归快照，二者不混称）：
    G1  chain7 一类点（S1）        独立标注  正例  —— S1-R2 裁定 + A4b-① 四字段表
    G2  L3 三买（P31）             回归快照  正例  —— 19 条账本首条 L3 buy3（c7 表第 2 行）
    G3  L3 三卖（P30）             回归快照  正例  —— 19 条账本首条 L3 sell3（c7 表第 1 行）
    G4  L4 三类点（P4 / P23）      回归快照  正例  —— 锚点为 c7 ★手工金标
    G5  PAN 全拒                   独立标注  正例  —— PR2-A4b-②：accepted_pan=0、9 拒
    N1  P5  回抽重入（5408）       独立标注  反例  —— c7 5 锚点 + M0 四字段
    N2  P7  回抽重入（5760）       独立标注  反例
    N3  P20 回抽重入（12211）      独立标注  反例
    N4  P24 回抽重入（13950）      独立标注  反例
    N5  P26 回抽重入（15633）      独立标注  反例
    N6  3032 旧锚点不得入账        回归快照  反例
    N7  5218 旧锚点不得入账        回归快照  反例
    S1T S1 终态的统计性判定        独立标注  统计项 —— 见下方说明

口径说明：
- 三类点 `position_bar == born_at == struct_verdict_bar == 锚点 bar`，`price` 为锚点端点价
  （A4b-① 裁定 5）。
- N1–N5 的「四字段」取 M0 落账的 `outcome / covered_by / reentered_departures / lv_up_candidate`；
  三类点账本四字段（position/born/struct_verdict/confirmed）对被剔除点不存在，故以剔除记录为准。
- 价格比较统一 `round(x, 2)`，时间/bar/level/状态/原因码为精确比较。

统计项说明（任务书「S1 一类点 25 根即失效」）：
- 实测 born 8886 → confirmed 8911 为 **25 根**（确认滞后），terminal 8931 是确认后 **20 根**、
  born 后 **45 根**；8931 为首根 `high > 4016.39`（4016.70）。故「25 根即失效」与账本不符，
  本文件按「首根越锚价」断言终态，不把 25 根写成失效间隔。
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


def _rows(snapshot, cls=None):
    rows = list(snapshot.signals)
    if cls is not None:
        rows = [s for s in rows if s.get("class") == cls]
    return rows


def _one(snapshot, cls, pivot_id):
    hits = [s for s in _rows(snapshot, cls) if s.get("source", {}).get("pivot_id") == pivot_id]
    assert len(hits) == 1, f"class={cls} pivot_id={pivot_id} 期望 1 条，实得 {len(hits)}"
    return hits[0]


def _assert_signal(sig, *, cls, kind, level, bar, price, state, confirmed, terminal):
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
    """G1 chain7 一类点；来源=独立标注；类型=正例。"""
    # 全账本只有一条一类点，chain=7（一类点 source 无 pivot_id，按全表定位）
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
    """S1T S1 终态的统计性判定；来源=独立标注；类型=统计项（单独断言）。"""
    bars = snapshot.bars
    first_break = next(j for j in range(8886, len(bars)) if bars[j]["high"] > 4016.39)
    assert first_break == 8931
    assert round(bars[8931]["high"], 2) == 4016.70
    assert round(bars[8930]["high"], 2) == 4015.79  # 前一根未越
    # 25 根是 born→confirmed 的确认滞后，不是失效间隔
    assert 8911 - 8886 == 25
    assert 8931 - 8886 == 45


# ---------------------------------------------------------------- G2
def test_g2_l3_buy3(snapshot):
    """G2 L3 三买（P31）；来源=回归快照；类型=正例。"""
    sig = _one(snapshot, 3, 31)
    _assert_signal(sig, cls=3, kind="buy3", level="L3", bar=1441, price=3813.67,
                   state="CONFIRMED", confirmed=1668, terminal=2148)


# ---------------------------------------------------------------- G3
def test_g3_l3_sell3(snapshot):
    """G3 L3 三卖（P30）；来源=回归快照；类型=正例。"""
    sig = _one(snapshot, 3, 30)
    _assert_signal(sig, cls=3, kind="sell3", level="L3", bar=897, price=3772.56,
                   state="INVALIDATED", confirmed=976, terminal=1208)


# ---------------------------------------------------------------- G4
def test_g4_l4_third_points(snapshot):
    """G4 L4 三类点（P4 / P23）；来源=回归快照；类型=正例。"""
    p4 = _one(snapshot, 3, 4)
    _assert_signal(p4, cls=3, kind="sell3", level="L4", bar=4531, price=3866.11,
                   state="INVALIDATED", confirmed=4573, terminal=4970)
    p23 = _one(snapshot, 3, 23)
    _assert_signal(p23, cls=3, kind="sell3", level="L4", bar=13714, price=3890.72,
                   state="CONFIRMED", confirmed=13746, terminal=14226)


# ---------------------------------------------------------------- G5
def test_g5_pan_all_rejected(snapshot):
    """G5 PAN 全拒；来源=独立标注；类型=正例。"""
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
    assert not [s for s in snapshot.signals if s.get("source", {}).get("divergence", {}).get("kind") == "PAN"]


# ---------------------------------------------------------------- N1–N5
# (pivot_id, level, kind, anchor_bar, anchor_price, depart_rung, pullback_rung,
#  pullback_dir, pullback_confirmed_at, gap, outcome, covered_by, reentered, lv_up)
REENTRY_GOLD = [
    (5, "L4", "sell3", 5408, 3936.58, 10, 11, "up", 5461, -123.25, "expansion", 7, 2, False),
    (7, "L4", "buy3", 5760, 3800.11, 11, 12, "down", 5790, -54.81, "trend_continue", None, 10, True),
    (20, "L4", "buy3", 12211, 3926.59, 23, 24, "down", 12260, -80.60, "trend_continue", None, 1, True),
    (24, "L4", "buy3", 13950, 3856.25, 27, 28, "down", 13994, -22.63, "expansion", 26, 2, False),
    (26, "L4", "sell3", 15633, 3923.90, 30, 31, "up", 15692, -26.78, "trend_continue", None, 5, True),
]


@pytest.mark.parametrize("gold", REENTRY_GOLD, ids=[f"N{i+1}_P{g[0]}" for i, g in enumerate(REENTRY_GOLD)])
def test_n1_n5_pullback_reentry_rejected(snapshot, gold):
    """N1–N5 五个 L4 回抽重入点；来源=独立标注；类型=反例（不得入三类点账本）。"""
    (pid, level, kind, abar, aprice, drung, prung, pdir, pconf, gap,
     outcome, covered_by, reentered, lv_up) = gold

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
    assert r["depart_rung"] == drung
    assert r["pullback_rung"] == prung
    assert r["pullback_dir"] == pdir
    assert r["pullback_confirmed_at"] == pconf
    assert round(r["gap"], 2) == gap
    assert r["marginal"] is False

    # 未进入三类点账本
    assert not [s for s in _rows(snapshot, 3) if s.get("source", {}).get("pivot_id") == pid]

    # 四字段（M0）：outcome / covered_by / reentered_departures / lv_up_candidate
    pivot = next(p for p in snapshot.pivots if p["idx"] + 1 == pid)
    assert pivot["level"] == level
    assert pivot["outcome"] == outcome
    assert pivot["covered_by"] == covered_by
    assert len(pivot["reentered_departures"]) == reentered
    assert pivot["lv_up_candidate"] is lv_up


# ---------------------------------------------------------------- N6–N7
def test_n6_bar_3032_never_booked(snapshot):
    """N6 旧锚点 3032 不得入账；来源=回归快照；类型=反例。"""
    bars = snapshot.bars
    assert datetime.fromisoformat(bars[3032]["dt"]) == datetime(2025, 9, 17, 13, 33)
    assert round(bars[3032]["low"], 2) == 3866.87
    assert not [s for s in snapshot.signals if s["bar"] == 3032]
    assert not [x for x in snapshot.signals_report["third_point_review"]
                if x["anchor"]["bar"] == 3032]
    segs = [s for s in snapshot.segments if s["start"]["src_idx"] <= 3032 <= s["end"]["src_idx"]]
    assert len(segs) == 1
    seg = segs[0]
    assert seg["level"] == "L2"
    assert seg["direction"] == "down"
    assert seg["end"]["src_idx"] == 3033
    assert round(seg["end"]["price"], 2) == 3866.87


def test_n7_bar_5218_never_booked(snapshot):
    """N7 旧锚点 5218 不得入账；来源=回归快照；类型=反例。"""
    bars = snapshot.bars
    assert datetime.fromisoformat(bars[5218]["dt"]) == datetime(2025, 9, 30, 13, 59)
    assert round(bars[5218]["low"], 2) == 3876.09
    assert not [s for s in snapshot.signals if s["bar"] == 5218]
    assert not [x for x in snapshot.signals_report["third_point_review"]
                if x["anchor"]["bar"] == 5218]
    down = [s for s in snapshot.segments if s["end"]["src_idx"] == 5218]
    up = [s for s in snapshot.segments if s["start"]["src_idx"] == 5218]
    assert len(down) == 1 and len(up) == 1
    assert down[0]["level"] == "L2" and down[0]["direction"] == "down"
    assert round(down[0]["end"]["price"], 2) == 3876.09
    assert up[0]["level"] == "L2" and up[0]["direction"] == "up"
    assert round(up[0]["start"]["price"], 2) == 3876.09
