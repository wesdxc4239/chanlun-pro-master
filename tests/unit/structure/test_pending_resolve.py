"""PENDING 到期重判（2027-01-02 发起人裁定，按字面实现）。

判据（字面式，A5 严格式不动）：
1) 走势段确认前（`j < rung_conf`）出现回到中枢的 K 线——三买 `low <= ZD`、
   三卖 `high >= ZG`——即 `INVALIDATED`，`terminal_bar` = 第一根这样的 K 线，
   原因标「未确认即失效」，`confirmed_at` 留空；
2) 否则走势段在第 X 根确认 → `confirmed_at = X`，之后交回 A5 严格式
   （`buy3 low < ZG` / `sell3 high > ZD`）；
3) 两者都没发生 → 保持 `PENDING`，确认前不产生信号。

反例（应当失败）：
- 把判据放宽成变体（三买 `low <= ZG`）→ P47 会提前到 15884（`test_literal_not_variant`）；
- 把「回中枢」的 `<=` 改成 `<` → 16311 那根 `low == ZD` 不再触发（`test_pending_boundary_inclusive`）；
- 第 2 步误用宽松线 ZD → 确认后跌回 ZG 以内的 K 不失效（`test_pending_confirm_uses_strict_line`）；
- 全量 `state_at(X)` 与截断重建不一致 → 必须失败（`test_state_at_matches_truncated_rebuild`）。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.signals2 import (PENDING_INVALID_REASON, _finalize_pending,
                                 assert_four_fields, assert_strict_invalidation)

ROOT = Path(__file__).resolve().parents[3]
CSV = ROOT / "_work/sh000001_1m.csv"


@pytest.fixture(scope="module")
def eng():
    e = ChanEngine(ChanConfig())
    e.rebuild(list(CsvBarFeed(str(CSV))))
    return e


@pytest.fixture(scope="module")
def bars():
    return list(CsvBarFeed(str(CSV)))


def _third(snap):
    return {x["source"]["pivot_id"]: x for x in snap.signals if x["class"] == 3}


def _rung_conf(rungs, seal_idx):
    """封口段所在走势段的确认 bar（未确认返回 None，找不到走势段返回 -1）。"""
    for r in rungs:
        if r.seg_start <= seal_idx <= r.seg_end:
            return None if r.confirmed_at is None else int(r.confirmed_at)
    return -1


def _first_return(bars, born, stop, bullish, zg, zd):
    """字面式首根回中枢 bar；变体式用 zg/zd 互换调用。"""
    for j in range(born + 1, stop + 1):
        b = bars[j]
        if (b.low <= zd) if bullish else (b.high >= zg):
            return j
    return None


# ---------------------------------------------------------------- 1. 字面式结果
def test_pending_literal_resolution(eng, bars):
    """P47 → INVALIDATED@16311（未确认即失效）；P28 → 仍 PENDING（确认前未回中枢）。"""
    snap = eng.snapshot()
    third = _third(snap)
    p47 = third[47]
    assert (p47["kind"], p47["bar"], p47["price"]) == ("buy3", 15685, 3914.58)
    assert p47["state"] == "INVALIDATED"
    assert p47["confirmed_at"] is None and p47["source"]["confirmed_at"] is None
    assert (p47["invalidated_at"], p47["terminal_bar"]) == (16311, 16311)
    assert p47["state_reason"] == PENDING_INVALID_REASON
    assert p47["emits_signal"] is False
    # 首根性质：16310 尚未回中枢、16311 回到中枢（含零宽：low == ZD 也算）
    p = {x.idx + 1: x for x in eng.pivots.pivots}[47]
    assert bars[16310].low > p.zd
    assert bars[16311].low <= p.zd

    p28 = third[28]
    assert (p28["kind"], p28["bar"]) == ("sell3", 15837)
    assert p28["state"] == "PENDING"
    assert (p28["confirmed_at"], p28["terminal_bar"], p28["invalidated_at"]) == (None, None, None)
    assert p28["source"]["confirmed_at"] is None
    assert p28["state_reason"] == "回抽走势段未确认且未回中枢"
    assert p28["emits_signal"] is False


def test_pending_literal_not_variant(eng, bars):
    """反例（应当失败）：变体式（三买 `low <= ZG`）会把 P47 提前到 15884，共 1 条差异。"""
    snap = eng.snapshot()
    piv = {x.idx + 1: x for x in eng.pivots.pivots}
    third = _third(snap)
    diffs = []
    for pid in (28, 47):
        x = third[pid]
        p = piv[pid]
        bull = x["kind"] == "buy3"
        rconf = _rung_conf(eng.rungs.rungs, x["source"]["seal_seg"])
        assert rconf is None, "P28/P47 的封口走势段应仍未确认"
        last = len(bars) - 1
        lit = _first_return(bars, int(x["bar"]), last, bull, p.zg, p.zd)
        var = _first_return(bars, int(x["bar"]), last, bull, p.zd, p.zg)   # zg/zd 互换
        if lit != var:
            diffs.append((pid, lit, var))
    assert diffs == [(47, 16311, 15884)]
    assert third[47]["terminal_bar"] == 16311
    assert third[47]["terminal_bar"] != 15884


# ---------------------------------------------------------------- 2. 边界与先后顺序（合成）
def _flat(n, low=13.0, high=13.0):
    return [NS(open=high, high=high, low=low, close=high) for _ in range(n)]


def test_pending_boundary_inclusive():
    """反例（应当失败）：`<=` 改 `<` → `low == ZD` 那根不再触发；`high == ZG` 同理。"""
    b = _flat(6, low=13.0, high=13.0)
    b[2] = NS(open=11.0, high=11.0, low=10.0, close=11.0)     # low == zd（零宽回中枢）
    rec = _finalize_pending({}, b, 0, None, True, zg=12.0, zd=10.0)
    assert (rec["state"], rec["terminal_bar"]) == ("INVALIDATED", 2)
    bs = _flat(6, low=9.0, high=9.0)                          # 三卖：中枢下方
    bs[2] = NS(open=9.5, high=10.0, low=8.5, close=9.5)       # high == zg（零宽回中枢）
    rec = _finalize_pending({}, bs, 0, None, False, zg=10.0, zd=8.0)
    assert (rec["state"], rec["terminal_bar"]) == ("INVALIDATED", 2)
    # 严格式 `<` 的反例：low 只到 zd 之上 → 不算回中枢
    b2 = _flat(6, low=13.0, high=13.0)
    b2[2] = NS(open=11.0, high=11.0, low=10.01, close=11.0)
    rec = _finalize_pending({}, b2, 0, None, True, zg=12.0, zd=10.0)
    assert (rec["state"], rec["terminal_bar"]) == ("PENDING", None)


def test_pending_confirm_uses_strict_line():
    """走势段确认前未回中枢 → confirmed_at = X，之后按 A5 严格式（买 `low < ZG`）失效。

    反例（应当失败）：第 2 步误用宽松线 ZD，则 11.9（ZG 之内、ZD 之上）不会失效；
    若把严格式写成 `<=`，`low == ZG` 那根会误判失效。
    """
    b = _flat(8, low=13.0, high=13.0)
    b[4] = NS(open=11.9, high=13.0, low=11.9, close=12.5)     # ZD < low < ZG
    rec = _finalize_pending({}, b, 0, 3, True, zg=12.0, zd=10.0)
    assert rec["confirmed_at"] == 3
    assert (rec["state"], rec["terminal_bar"]) == ("INVALIDATED", 4)
    assert rec["state_reason"] == "走势段确认后转 CONFIRMED/失效（A5 严格式）"
    b[4] = NS(open=12.0, high=13.0, low=12.0, close=12.5)     # low == ZG：严格式不触发
    rec = _finalize_pending({}, b, 0, 3, True, zg=12.0, zd=10.0)
    assert (rec["state"], rec["confirmed_at"], rec["terminal_bar"]) == ("CONFIRMED", 3, 7)


def test_pending_keeps_pending_without_rung_confirm():
    """两者都没发生 → PENDING（确认前不产生信号）；走势段确认后无回中枢 → CONFIRMED。"""
    b = _flat(8, low=13.0, high=13.0)
    rec = _finalize_pending({}, b, 0, None, True, zg=12.0, zd=10.0)
    assert (rec["state"], rec["confirmed_at"], rec["terminal_bar"]) == ("PENDING", None, None)
    rec = _finalize_pending({}, b, 0, 5, True, zg=12.0, zd=10.0)
    assert (rec["state"], rec["confirmed_at"]) == ("CONFIRMED", 5)


# ---------------------------------------------------------------- 3. G19 / G24 不因新口径破
def test_pending_new_state_keeps_g19_g24(eng, bars):
    """P47 转 INVALIDATED（confirmed_at=None）后，G19 四字段与 G24 严格式复算仍须干净。"""
    snap = eng.snapshot()
    assert assert_four_fields(snap.signals) == {"g19a": [], "g19b": []}
    assert assert_strict_invalidation(snap.signals, bars) == []
    assert snap.signals_report["funnel"]["g19a"] == 0
    assert snap.signals_report["funnel"]["g19b"] == 0
    assert snap.signals_report["funnel"]["g24"] == 0


# ---------------------------------------------------------------- 4. state_at(X) vs 截断重建
def _masked(x, X):
    def cut(v):
        return int(v) if v is not None and int(v) <= X else None
    return (x["state_at"], cut(x["confirmed_at"]), cut(x["invalidated_at"]),
            cut(x["terminal_bar"]), x["price"], x["bar"])


@pytest.mark.parametrize("cursor", [15685, 16000, 16310, 16311, 16319])
def test_state_at_matches_truncated_rebuild(eng, bars, cursor):
    """全量 `state_at(X)` 与「截断到 X 再重建」逐字段一致（交集内，按 (kind, bar) 对齐）。

    `full_only` 允许：截断侧该中枢尚未成形（如 X=15685 时 P47 未成枢）；
    两侧共有部分必须零 diff，覆盖 state / confirmed_at / invalidated_at / terminal_bar。
    """
    full = {(x["kind"], x["bar"]): _masked(x, cursor)
            for x in eng.snapshot().state_at(cursor)["signals"] if x["class"] == 3}
    sub = ChanEngine(ChanConfig()).rebuild(list(bars[: cursor + 1]))
    trunc = {(x["kind"], x["bar"]): (x["state"], x["confirmed_at"], x["invalidated_at"],
                                     x["terminal_bar"], x["price"], x["bar"])
             for x in sub.signals if x["class"] == 3}
    common = set(full) & set(trunc)
    assert not (set(trunc) - set(full)), "截断侧多出的点在全量视图里必须也能看到"
    assert common, "交集不能为空"
    diff = {k: (full[k], trunc[k]) for k in common if full[k] != trunc[k]}
    assert diff == {}
    if cursor >= 16000:
        assert len(common) == 19


def test_state_at_pending_before_invalidation(eng):
    """未确认即失效的点：失效前一律 PENDING（不产生信号），失效那根才 INVALIDATED。"""
    snap = eng.snapshot()
    p47 = _third(snap)[47]
    for c in (p47["born_at"], 16000, 16310):
        row = next(x for x in snap.state_at(c)["signals"] if x["bar"] == 15685)
        assert row["state_at"] == "PENDING"
    for c in (16311, 16319):
        row = next(x for x in snap.state_at(c)["signals"] if x["bar"] == 15685)
        assert row["state_at"] == "INVALIDATED"
