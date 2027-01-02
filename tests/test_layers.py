"""前四层（包含处理 / 分型 / 笔 / 线段）与引擎等价性测试。"""
from __future__ import annotations

from datetime import datetime

import pytest

from chanstruct.config import ChanConfig
from chanstruct.demo import (
    EXPECTED_BI_POINTS,
    build_demo_bars,
    build_wave_bars,
)
from chanstruct.engine import ChanEngine, compute_layers_batch
from chanstruct.inclusion import InclusionProcessor, process_inclusion_batch
from chanstruct.types import Bar


def _bars_fingerprint(merged):
    return [(m.high, m.low, m.src_start, m.src_end) for m in merged]


# C 表（2026-12-31 按 pen_mode 分档重定）：old 档期望，demo 合成数据回归快照。
EXPECTED_BI_POINTS_OLD = [
    ("2026-06-23", "2026-07-31"),
    ("2026-07-31", "2026-08-18"),
    ("2026-08-18", "2026-08-25"),
    ("2026-08-25", "2026-09-01"),
    ("2026-09-01", "2026-09-16"),
    ("2026-09-16", "2026-09-22"),
    ("2026-09-22", "2026-10-23"),
]
EXPECTED_STD_LOW = {"new": "2026-06-29", "old": "2026-07-31"}


# ---------------------------------------------------------------- 包含处理
def test_inclusion_stream_equals_batch():
    bars = build_demo_bars()
    cfg = ChanConfig()
    batch = process_inclusion_batch(bars, cfg)

    proc = InclusionProcessor(cfg)
    for i, bar in enumerate(bars):
        bar.index = i
        proc.feed(bar)

    assert _bars_fingerprint(proc.merged) == _bars_fingerprint(batch)


def test_inclusion_containment_merges_high_low():
    """完全包含的两根K线合并为一根，且 high 取高、low 取低（方向向上时 low 取高）。"""
    cfg = ChanConfig()
    bars = [
        Bar(dt=datetime(2026, 1, 1), open=10, high=10, low=8, close=9, index=0),
        Bar(dt=datetime(2026, 1, 2), open=9, high=11, low=7, close=10, index=1),  # 包含第 1 根
        Bar(dt=datetime(2026, 1, 3), open=10, high=12, low=9, close=11, index=2),
    ]
    merged = process_inclusion_batch(bars, cfg)
    assert len(merged) == 2
    assert merged[0].group_size == 2
    # 首对没有 k1，按 first_bar_direction='up' 向上包含：高点取高(11)、低点取高(8)
    assert merged[0].high == pytest.approx(11)
    assert merged[0].low == pytest.approx(8)
    # 11/8 与 12/9 不构成包含，第二根保持独立
    assert merged[1].high == pytest.approx(12)


# ---------------------------------------------------------------- 分型
def test_fractal_top_bottom_detection():
    bars = [
        Bar(dt=datetime(2026, 1, 1), open=10, high=10, low=8, close=9, index=0),
        Bar(dt=datetime(2026, 1, 2), open=9, high=13, low=11, close=12, index=1),
        Bar(dt=datetime(2026, 1, 3), open=12, high=12, low=9, close=10, index=2),
        Bar(dt=datetime(2026, 1, 4), open=10, high=10, low=7, close=8, index=3),
        Bar(dt=datetime(2026, 1, 5), open=8, high=9, low=5, close=6, index=4),
        Bar(dt=datetime(2026, 1, 6), open=6, high=10, low=7, close=9, index=5),
        Bar(dt=datetime(2026, 1, 7), open=9, high=11, low=8, close=10, index=6),
    ]
    merged, fractals, _ = compute_layers_batch(bars, ChanConfig())
    kinds = [f.kind for f in fractals]
    assert "top" in kinds
    assert "bottom" in kinds
    top = next(f for f in fractals if f.kind == "top")
    assert top.price == pytest.approx(13)
    assert top.m_idx == 1


# ---------------------------------------------------------------- 笔（规格上证实例）
@pytest.mark.parametrize("pen_mode", ["new", "old"])
def test_bi_matches_spec_shanghai_instance(pen_mode):
    """回归快照（2026-12-31 按 `pen_mode` 分档重定）：new 11 笔 / old 7 笔。

    分档来源（方向性）：new 笔只要求合并 K 不共用 3K 窗口、极值间≥3 根原始 K，
    所以 07-21→07-27、07-27→07-31 这类短促回抽也能成笔（11 笔）；
    old 笔要求顶底极值之间至少 5 根非包含 K，07-27 一带的回抽不成立，
    06-23 的底直接顺延到 07-31（7 笔）。两档各自锁自己的字面量，不互相换算。
    """
    bars = build_demo_bars()
    _, fractals, bis = compute_layers_batch(bars, ChanConfig(bi_mode=pen_mode))

    got = [(b.start.dt.date().isoformat(), b.end.dt.date().isoformat()) for b in bis]
    expect = EXPECTED_BI_POINTS if pen_mode == "new" else EXPECTED_BI_POINTS_OLD
    assert len(bis) == (11 if pen_mode == "new" else 7)
    assert got == expect, f"pen_mode={pen_mode} 实际 {got}"

    first = bis[0]
    assert first.direction == "down"
    assert first.extended is (pen_mode == "old")
    assert first.end.extreme_dt.date().isoformat() == EXPECTED_STD_LOW[pen_mode]


# ---------------------------------------------------------------- 引擎等价性
def test_update_equals_rebuild_and_state_roundtrip():
    bars = build_wave_bars()
    cfg = ChanConfig()

    incremental = ChanEngine(cfg)
    for bar in bars:
        incremental.update(bar)
    snap_incremental = incremental.snapshot().to_dict()

    rebuilt = ChanEngine(cfg).rebuild(build_wave_bars())
    assert rebuilt.to_dict() == snap_incremental

    restored = ChanEngine.load_state(incremental.state_dict())
    assert restored.snapshot().to_dict() == snap_incremental


def test_segments_are_produced_and_alternate():
    snap = ChanEngine(ChanConfig()).rebuild(build_wave_bars())
    segs = [s for s in snap.segments if not s["tentative"]]
    assert len(segs) >= 1
    assert any(s["case"] == "case1" for s in segs)
    for a, b in zip(segs, segs[1:]):
        assert a["direction"] != b["direction"]
        assert b["bi_start"] == a["bi_end"] + 1
