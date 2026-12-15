"""级别链与各层背驰点的最小回归：级别序、嵌套不变量、8 层齐全。"""
from __future__ import annotations

from chanstruct.config import ChanConfig
from chanstruct.demo import build_wave_bars
from chanstruct.engine import ChanEngine
from chanstruct.level_chain import LEVELS, RANK, build_level_chain
from chanbei.level_points import LEVEL_ORDER, build_level_series


def _parts():
    eng = ChanEngine(ChanConfig())
    eng.rebuild(build_wave_bars())
    return (eng.inclusion.merged, eng.bi.bis,
            eng.segments.segments, eng.rungs.rungs)


def test_level_order_is_strict():
    assert list(LEVELS) == ["3K", "笔", "线段", "走势段", "高一级走势段"]
    assert [RANK[x] for x in LEVELS] == [0, 1, 2, 3, 4]
    assert LEVEL_ORDER[:3] == ("3K", "笔", "笔类中枢")


def test_nested_invariants_are_asserted():
    merged, bis, segs, rungs = _parts()
    out = build_level_chain(merged, bis, segs, rungs)
    assert out["counts"]["笔"] == len(bis)
    assert all(x["ok"] and x["missing"] == 0 for x in out["invariants"])
    # 级别标签不得漂移：笔类中枢挂在笔级，线段级中枢挂在线段级。
    assert out["levels"][1] == "笔" and out["levels"][2] == "线段"


def test_all_eight_levels_are_present():
    merged, bis, segs, rungs = _parts()
    lc = build_level_chain(merged, bis, segs, rungs)
    series = build_level_series(merged, bis, segs, rungs, lc["upper"])
    assert [s.key for s in series] == list(LEVEL_ORDER)
    for s in series:
        assert "zero_reason" in s.stats
        for p in s.points:
            assert p["lookahead"] is False
            assert p["confirm_bar"] is None or p["confirm_bar"] >= 0
