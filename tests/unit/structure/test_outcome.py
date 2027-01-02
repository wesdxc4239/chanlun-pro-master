"""中枢结局正交字段（2026-12-31 裁定）：只加字段 / 不改账本 / 守卫有反例。

覆盖：
- 账本零漂移（30 中枢 / 7 L4 / 19 三类点 / 20 信号 / emits_signal=false）；
- `reentered_departures` 能看到 P5/P7/P20/P24/P26，且不写进 `leave_seg`；
- `outcome`/`covered_by`/`lv_up_candidate` 与第 20 课走势级别延续定理二一致；
- 守卫反例：reentry+重叠却不 expansion、covered_by 错指、candidate 误标、无离开段却有重入。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.outcome import annotate_outcomes, assert_outcome_contract

ROOT = Path(__file__).resolve().parents[3]
CSV = ROOT / "_work/sh000001_1m.csv"


@pytest.fixture(scope="module")
def snap():
    return ChanEngine(ChanConfig()).rebuild(list(CsvBarFeed(str(CSV))))


def _seg(idx, sp, ep, bar=0, confirmed=0):
    return NS(idx=idx, start=NS(price=sp, extreme_src=bar, dt=datetime(2025, 9, 1, 9, 31)),
              end=NS(price=ep), confirmed_at=confirmed)


def _pivot(idx, dd, gg, zd, zg, leave=None, seg_start=0, seg_count=3, level="L3"):
    return NS(idx=idx, level=level, dd=dd, gg=gg, zd=zd, zg=zg, leave_seg=leave,
              seg_start=seg_start, seg_count=seg_count, level_up=seg_count >= 9,
              confirmed_at=100, outcome="none", covered_by=None,
              reentered_departures=[], lv_up_candidate=False)


# ---------------------------------------------------------------- 账本零漂移
def test_ledger_unchanged(snap):
    d = snap.to_dict()
    assert len(d["bis"]) == 1536 and len(d["segments"]) == 204
    assert len(d["rungs"]) == 32 and len(d["pivots"]) == 30 and len(d["trends"]) == 19
    assert sum(1 for p in d["pivots"] if p["level_up"]) == 7
    assert sum(1 for x in d["signals"] if x["class"] == 3) == 19
    assert len(d["signals"]) == 20
    assert all(x["emits_signal"] is False for x in d["signals"])


# ---------------------------------------------------------------- 回抽重入可见
def test_reentered_departures_visible(snap):
    d = snap.to_dict()
    seen = {p["idx"] + 1: len(p["reentered_departures"]) for p in d["pivots"]
            if p["reentered_departures"]}
    for pid in (5, 7, 20, 24, 26):
        assert pid in seen, f"P{pid} 缺 reentered_departures（实际 {sorted(seen)}）"
    # 重入段不得是离开段自身，leave_seg 保持封口段
    for p in d["pivots"]:
        if p["reentered_departures"]:
            assert p["leave_seg"] is not None
            assert all(r["seg"] != p["leave_seg"] for r in p["reentered_departures"])
    p5 = next(p for p in d["pivots"] if p["idx"] + 1 == 5)
    assert p5["leave_seg"] == 46
    assert [r["seg"] for r in p5["reentered_departures"]] == [48, 49]


# ---------------------------------------------------------------- 结局/候选
def test_outcome_and_candidate(snap):
    d = snap.to_dict()
    piv = d["pivots"]
    for pos, p in enumerate(piv):
        assert p["outcome"] in ("none", "trend_continue", "expansion")
        if p["leave_seg"] is None:
            assert p["outcome"] == "none" and p["covered_by"] is None
        if p["outcome"] == "expansion":
            # 「后续同级别中枢」按账本顺序取，不是按 idx 数值（idx 是构建期编号，不连续）
            nxt = next((q for q in piv[pos + 1:] if q["level"] == p["level"]), None)
            assert nxt is not None and p["covered_by"] == nxt["idx"] + 1
            assert not (nxt["dd"] > p["gg"] or nxt["gg"] < p["dd"])
        else:
            assert p["covered_by"] is None
    assert [p["idx"] + 1 for p in d["pivots"] if p["lv_up_candidate"]] == [7, 20, 26]


# ---------------------------------------------------------------- 守卫反例
def test_guard_reentry_overlap_must_expand():
    a = _pivot(0, 5.0, 25.0, 10.0, 20.0, leave=0, seg_start=0)
    b = _pivot(1, 15.0, 30.0, 16.0, 25.0, leave=None, seg_start=3)
    segs = [_seg(0, 9.0, 9.5), _seg(1, 12.0, 18.0), _seg(2, 30.0, 31.0)]
    reps = annotate_outcomes([a, b], segs)
    assert a.reentered_departures and a.outcome == "expansion" and a.covered_by == 2
    assert reps["reentered"] == {1: 1}
    a.outcome, a.covered_by = "trend_continue", None       # 人为破坏
    with pytest.raises(ValueError):
        assert_outcome_contract([a, b], segs)


def test_guard_wrong_covered_by_and_candidate():
    a = _pivot(0, 5.0, 25.0, 10.0, 20.0, leave=0, seg_start=0)
    b = _pivot(1, 15.0, 30.0, 16.0, 25.0, seg_start=3)
    segs = [_seg(0, 9.0, 9.5), _seg(1, 12.0, 18.0)]
    annotate_outcomes([a, b], segs)
    a.covered_by = 99                                     # 反例：指错中枢
    with pytest.raises(ValueError):
        assert_outcome_contract([a, b], segs)
    a.covered_by = 2
    a.lv_up_candidate = True                              # 反例：expansion 不能是升级候选
    with pytest.raises(ValueError):
        assert_outcome_contract([a, b], segs)


def test_guard_reentry_without_departure():
    a = _pivot(0, 5.0, 25.0, 10.0, 20.0, leave=None, seg_start=0)
    a.reentered_departures = [{"seg": 1}]
    with pytest.raises(ValueError):
        assert_outcome_contract([a], [])


def test_annotate_idempotent():
    a = _pivot(0, 5.0, 25.0, 10.0, 20.0, leave=0, seg_start=0)
    b = _pivot(1, 15.0, 30.0, 16.0, 25.0, seg_start=3)
    segs = [_seg(0, 9.0, 9.5), _seg(1, 12.0, 18.0)]
    snap1 = annotate_outcomes([a, b], segs)
    first = (a.outcome, a.covered_by, list(a.reentered_departures))
    snap2 = annotate_outcomes([a, b], segs)
    assert first == (a.outcome, a.covered_by, list(a.reentered_departures))
    assert snap1["outcome"] == snap2["outcome"]
