"""Q-02 路径 1：中枢层确认时刻（2027-01-02 发起人裁定）。

判据：`Pivot.confirmed_at = max(封口段 c1, 该中枢 leave_seg 所在走势段的 confirmed_at)`。

不变量（正例）：
1) 所有封口中枢 `confirmed_at` 非空，且 `>= 封口段 c1`（原值不回退）；
2) `leave_seg` 能定位到走势段时，`confirmed_at >= 该走势段 confirmed_at`；
3) 未封口中枢 / 未确认走势段 / `leave_seg` 落在走势段之外 -> 原值不变。

反例（应当失败）：
- 把「只后移」改成「覆盖」：走势段确认 bar 早于原值时会把中枢**前移**
  （`test_no_forward_move`，用 300 -> 200 的假数据触发）；
- 把走势段的 `None` 确认时刻当 0 写入：未确认走势段会把中枢确认时刻清零
  （`test_unconfirmed_rung_keeps_original`）；
- 按 `seg_start` 下界切成半开区间：落在 `seg_end` 的 `leave_seg` 定位失败、不再后移
  （`test_seg_end_inclusive`）。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine, lift_pivot_confirm
from chanstruct.feed import CsvBarFeed

ROOT = Path(__file__).resolve().parents[3]
CSV = ROOT / "_work/sh000001_1m.csv"


def _p(confirmed_at, leave_seg):
    return NS(confirmed_at=confirmed_at, leave_seg=leave_seg)


def _r(seg_start, seg_end, confirmed_at):
    return NS(seg_start=seg_start, seg_end=seg_end, confirmed_at=confirmed_at)


def test_moves_to_rung_confirm():
    p = _p(100, 5)
    moved = lift_pivot_confirm([p], [_r(3, 7, 200)])
    assert (p.confirmed_at, moved) == (200, 1)


def test_no_forward_move():
    """反例：走势段确认 bar 早于原值时必须保持原值（不得前移）。"""
    p = _p(300, 5)
    moved = lift_pivot_confirm([p], [_r(3, 7, 200)])
    assert (p.confirmed_at, moved) == (300, 0)


def test_unconfirmed_rung_keeps_original():
    """反例：走势段未确认（confirmed_at=None）不得改写中枢。"""
    p = _p(120, 5)
    moved = lift_pivot_confirm([p], [_r(3, 7, None)])
    assert (p.confirmed_at, moved) == (120, 0)


def test_unclosed_pivot_untouched():
    p = _p(None, None)
    moved = lift_pivot_confirm([p], [_r(3, 7, 200)])
    assert (p.confirmed_at, moved) == (None, 0)


def test_seg_end_inclusive():
    """反例：leave_seg == seg_end 必须能定位到该走势段（闭区间）。"""
    p = _p(100, 7)
    moved = lift_pivot_confirm([p], [_r(3, 7, 200)])
    assert (p.confirmed_at, moved) == (200, 1)


def test_leave_seg_outside_rungs_untouched():
    p = _p(100, 99)
    moved = lift_pivot_confirm([p], [_r(3, 7, 200)])
    assert (p.confirmed_at, moved) == (100, 0)


@pytest.fixture(scope="module")
def eng():
    e = ChanEngine(ChanConfig())
    e.rebuild(list(CsvBarFeed(str(CSV))))
    return e


def test_full_sample_invariants(eng):
    """全量样本：封口中枢确认时刻 >= 封口段 c1，且 >= 所在走势段确认 bar。"""
    rungs = eng.rungs.rungs
    segs = eng.segments.segments
    closed = [p for p in eng.pivots.pivots if p.leave_seg is not None]
    assert closed, "样本应存在封口中枢"
    checked = 0
    for p in closed:
        assert p.confirmed_at is not None, f"封口中枢 {p.idx} 缺 confirmed_at"
        # 封口段 c1 = 前一段的终点极值（pivot.py 封口时写入的初值）
        c1 = int(segs[p.leave_seg - 1].end.extreme_src)
        assert p.confirmed_at >= c1, f"中枢 {p.idx} 确认时刻早于封口段 c1"
        for r in rungs:
            if r.seg_start <= p.leave_seg <= r.seg_end:
                if r.confirmed_at is not None:
                    assert p.confirmed_at >= int(r.confirmed_at), (
                        f"中枢 {p.idx} 确认时刻早于走势段确认 bar")
                    checked += 1
                break
    assert checked > 0, "至少一个中枢应能定位到已确认走势段"


def test_idempotent(eng):
    """重复应用规则不得继续移动（幂等）。"""
    before = {p.idx: p.confirmed_at for p in eng.pivots.pivots}
    assert lift_pivot_confirm(eng.pivots.pivots, eng.rungs.rungs) == 0
    assert {p.idx: p.confirmed_at for p in eng.pivots.pivots} == before
