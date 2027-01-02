"""CHK-053：级别契约门必须在生产链路出口执行（不是只在测试里调用）。

反例（应当失败，均断言 `ValueError`）：
1) 笔带 `level`；2) 中枢级别 ≠ 构件+1（L4 但未升级）；3) 走势级别 ≠ 所含最高中枢。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.demo import build_demo_bars
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.level_contract import assert_level_contract

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "_work/sh000001_1m.csv"


def _seg(idx: int, level: str = "L2") -> NS:
    return NS(idx=idx, level=level)


def _pivot(idx: int, level: str, level_up: bool = False) -> NS:
    return NS(idx=idx, level=level, level_up=level_up, seg_start=idx, seg_end=idx + 2,
              zg=100.0, zd=90.0)


@pytest.fixture(scope="module")
def snap():
    return ChanEngine(ChanConfig()).rebuild(list(CsvBarFeed(str(CSV))))


def test_sample_contract_zero_violations(snap):
    lc = snap.level_contract
    assert lc["violations"] == []
    assert lc["checked"] == {"bis": 1535, "pivots": 30, "rungs": 32, "trends": 19}
    assert "level_contract" in snap.to_dict()


def test_snapshot_exit_calls_contract(monkeypatch):
    """接线证明：把契约门替换成必抛版本，snapshot() 出口必须炸（不是只在测试里调用）。"""
    import chanstruct.engine as eng_mod

    eng = ChanEngine(ChanConfig())
    eng.rebuild(build_demo_bars())          # 先正常建好，再替换出口契约门

    def boom(*a, **k):
        raise ValueError("contract gate must run at snapshot exit")

    monkeypatch.setattr(eng_mod, "assert_level_contract", boom)
    with pytest.raises(ValueError, match="snapshot exit"):
        eng.snapshot()


def test_bi_with_level_raises():
    bis = [NS(idx=0, level="L1")]
    with pytest.raises(ValueError, match="笔 level"):
        assert_level_contract(bis, [_seg(0), _seg(1), _seg(2)], [], [], [])


def test_center_level_mismatch_raises():
    segs = [_seg(i) for i in range(3)]
    pivots = [_pivot(0, "L4", level_up=False)]          # L4 但未升级 → 违反构件+1
    with pytest.raises(ValueError, match="P1 级别"):
        assert_level_contract([], segs, pivots, [], [])


def test_trend_level_mismatch_raises():
    segs = [_seg(i) for i in range(3)]
    pivots = [_pivot(0, "L3")]
    trends = [NS(idx=0, level="L4", pivots=[0])]        # 走势 L4 ≠ 所含最高中枢 L3
    with pytest.raises(ValueError, match="走势#0"):
        assert_level_contract([], segs, pivots, [], trends)
