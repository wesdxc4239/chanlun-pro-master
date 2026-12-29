"""PR2 信号层（signals2）验收：一类点门槛、二类点 gap、三类点 range 校验、状态机。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.signals2 import (GAP_K, TICK, _state, assert_third_capacity,
                                 assert_time_order, build_signals, first_class,
                                 second_class)


@pytest.fixture(scope="module")
def snap():
    csv = Path(__file__).resolve().parents[2] / "_work/sh000001_1m.csv"
    return ChanEngine(ChanConfig()).rebuild(list(CsvBarFeed(str(csv))))


def test_first_class_only_from_confirmed_trend(snap):
    """一类点只由 TREND + state=CONFIRMED 产生，level 继承背驰级别。"""
    first = [s for s in snap.signals if s["class"] == 1]
    assert len(first) == 1
    s = first[0]
    assert s["kind"] == "buy1" and s["level"] == "L3" and s["direction"] == "up"
    assert s["bar"] <= s["confirmed_at"] or s["confirmed_at"] is None
    assert s["emits_signal"] is False
    conf_trend = [d for d in snap.divergences
                  if d["kind"] == "TREND" and d["state"] == "CONFIRMED"]
    assert len(first) == len(conf_trend)


def test_second_class_gap_rule(snap):
    """二类点必须满足 gap >= max(tick, k*ATR)；本样本回抽不足 → 0 条。"""
    first = [s for s in snap.signals if s["class"] == 1][0]
    assert [s for s in snap.signals if s["class"] == 2] == []
    # 手工核算：一买后第一次回抽 0.87 < 1.0*ATR（故无二类点）
    csv = Path(__file__).resolve().parents[2] / "_work/sh000001_1m.csv"
    bars = list(CsvBarFeed(str(csv)))
    assert second_class(first, bars) is None


def test_third_class_range_review(snap):
    """三类点按 range 口径逐条校验：24/24 保留，无一剔除。"""
    rep = snap.signals_report
    assert rep["funnel"]["third_total"] == 24
    assert rep["funnel"]["third_kept"] == 24
    assert rep["funnel"]["third_dropped"] == 0
    for row in rep["third_point_review"]:
        assert row["keep"] is True
        assert abs(row["range_extreme"] - row["price"]) <= 0.01
    owners = [r for r in rep["third_point_review"] if r["seal_seg_owner"] is not None]
    assert owners and all(r["owned_ref_ok"] for r in owners)


def test_state_machine_invalidates_after_confirm():
    """确认后跌破失效价 → INVALIDATED（不得停在 CONFIRMED）。"""
    bars = [NS(open=10, high=10.5, low=9.5, close=10.0) for _ in range(6)]
    bars[1] = NS(open=10, high=11.0, low=10.0, close=10.8)      # 确认
    bars[2] = NS(open=10.8, high=10.9, low=10.4, close=10.6)
    bars[3] = NS(open=10.6, high=10.7, low=9.4, close=9.6)      # 破失效价
    st = _state(bars, 0, True, 10.5, 9.9)
    assert st["confirmed_at"] == 1 and st["invalidated_at"] == 3
    assert st["state"] == "INVALIDATED"
    # 始终不破且越过确认线 → CONFIRMED
    st2 = _state(bars[:3], 0, True, 10.5, 9.9)
    assert st2["state"] == "CONFIRMED"


def test_no_trading_instruction(snap):
    for s in snap.signals:
        assert s["emits_signal"] is False
        for k in ("bar", "price", "born_at", "confirmed_at",
                  "invalidated_at", "expired_at", "state"):
            assert k in s
        assert s["state"] in ("CANDIDATE", "CONFIRMED", "INVALIDATED", "EXPIRED")


# ---------------------------------------------------------------- 时间语义（PR2-SIG2）
def test_time_identity_no_inversion(snap):
    """恒等式：born_at >= position_bar、confirmed_at >= verdict_bar/born_at。"""
    assert snap.signals_report["funnel"]["time_order_violations"] == 0
    for x in snap.signals:
        assert x["born_at"] >= x["position_bar"]
        if x["confirmed_at"] is not None:
            assert x["confirmed_at"] >= x["verdict_bar"]
            assert x["confirmed_at"] >= x["born_at"]


def test_first_class_confirm_not_before_verdict():
    """verdict_bar 晚于 position_bar 时，confirmed_at 不得早于 verdict_bar。"""
    bars = [NS(open=10, high=10.2, low=9.8, close=10.0) for _ in range(120)]
    for i in range(30, 60):                     # 价格下行到 9.0（c 段低点）
        bars[i] = NS(open=10, high=10.0, low=9.0 + (i - 30) * 0.01,
                     close=9.1 + (i - 30) * 0.01)
    for i in range(60, 120):                    # 之后回升
        bars[i] = NS(open=10, high=10.0 + (i - 60) * 0.01,
                     low=9.5, close=9.6 + (i - 60) * 0.01)
    div = {"kind": "TREND", "state": "CONFIRMED", "direction": "up", "level": "L3",
           "b": 3, "c": 7, "chain": 0, "score": 0.5,
           "c_bars": [31, 59], "b_bars": [10, 20],
           "position_bar": 44, "verdict_bar": 90}
    sig = first_class(div, [], bars)
    assert sig is not None
    assert sig["position_bar"] == 31        # c 段最低点所在的 bar
    assert sig["verdict_bar"] == 90
    assert sig["born_at"] == 90             # 背驰成立前不可观测
    assert sig["confirmed_at"] is None or sig["confirmed_at"] >= 90


def test_assert_time_order_rejects_inversion():
    good = {"kind": "buy1", "bar": 10, "position_bar": 10, "verdict_bar": 12,
            "born_at": 12, "confirmed_at": 13}
    assert assert_time_order([good]) == []
    bad = dict(good, confirmed_at=11)
    with pytest.raises(ValueError):
        assert_time_order([bad])


# ---------------------------------------------------------------- 三类点容量（PR4-B）
def test_third_capacity_one_per_center(snap):
    """每个中枢最多 1 条三类点信号；本样本 24 条 ↔ 24 个中枢，1:1。"""
    assert snap.signals_report["funnel"]["third_capacity_violations"] == 0
    rows = [x for x in snap.signals if x["class"] == 3]
    pids = [x["source"]["pivot"] for x in rows]
    assert len(pids) == len(set(pids))
    assert snap.signals_report["funnel"]["third_centers"] == len(rows)
    # 中枢侧（third_point）与信号侧必须同集合
    with_tp = {p["idx"] + 1 for p in snap.pivots if p["evidence"].get("third_point")}
    assert with_tp == set(pids)


def test_third_capacity_rejects_duplicate():
    """同一中枢第 2 条三类点 → 容量断言抛错（不静默合并）。"""
    one = {"kind": "buy3", "bar": 10, "source": {"pivot": 7, "seal_seg": 3}}
    assert assert_third_capacity([one]) == []
    dup = {"kind": "sell3", "bar": 42, "source": {"pivot": 7, "seal_seg": 9}}
    with pytest.raises(ValueError):
        assert_third_capacity([one, dup])
