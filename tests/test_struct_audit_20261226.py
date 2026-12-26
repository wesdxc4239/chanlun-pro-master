"""2026-12-26 发起人九条纠错的结构验收（先红后绿）。

每条断言对应一条口径裁定（docs/spec/rulings_20261226.md）：
- R1 线段端点 = 特征序列分型极值；首段标准化；
- R2 走势段首段从首个走势极值之前的反向极值起算，切点不 3+3；
- R3 显著跳空成笔（>=0.5%），并按极值原始K计笔的最小间隔。

在修复前的 fff9cf3 上运行本文件应大面积变红（见交付报告 §先红后绿）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "_work" / "sh000001_1m.csv"


@pytest.fixture(scope="module")
def built():
    bars = list(CsvBarFeed(str(CSV)))
    eng = ChanEngine(ChanConfig())
    eng.rebuild(bars)
    return bars, eng


def _t(bars, i):
    return bars[i].dt.strftime("%Y-%m-%d %H:%M")


def _seg(eng, idx):
    return eng.segments.segments[idx]


def test_first_segment_starts_at_0901_0952(built):
    bars, eng = built
    s = _seg(eng, 0)
    assert (s.start.extreme_src, _t(bars, s.start.extreme_src), round(s.start.price, 2)) == (21, "2025-09-01 09:52", 3853.66)
    assert (s.end.extreme_src, _t(bars, s.end.extreme_src), round(s.end.price, 2)) == (111, "2025-09-01 11:22", 3879.05)
    assert s.direction == "up"


def test_second_segment_1122_to_1349(built):
    bars, eng = built
    s = _seg(eng, 1)
    assert (s.start.extreme_src, s.end.extreme_src) == (111, 168)
    assert _t(bars, s.start.extreme_src) == "2025-09-01 11:22"
    assert _t(bars, s.end.extreme_src) == "2025-09-01 13:49"
    assert round(s.start.price, 2) == 3879.05
    assert round(s.end.price, 2) == 3861.54
    assert s.direction == "down"


def test_first_rung_is_0901_0952_to_0902_0947(built):
    bars, eng = built
    r = eng.rungs.rungs[0]
    assert _t(bars, r.start.extreme_src) == "2025-09-01 09:52"
    assert _t(bars, r.end.extreme_src) == "2025-09-02 09:47"
    assert (r.start.extreme_src, r.end.extreme_src) == (21, 256)
    assert r.direction == "up"


def test_gap_1010_1500_to_1013_0931_is_a_bi(built):
    bars, eng = built
    hits = [b for b in eng.bi.bis
            if b.start.extreme_src == 5759 and b.end.extreme_src == 5760]
    assert len(hits) == 1
    b = hits[0]
    assert b.direction == "down"
    assert round(b.start.price, 2) == 3897.04
    assert round(b.end.price, 2) == 3800.11


def test_no_three_k_bi(built):
    """新笔：顶底分型极值之间至少 3 根原始K；只有显著跳空笔可豁免。"""
    bars, eng = built
    gap_pair = {(5759, 5760), (9839, 9840), (12719, 12720), (5999, 6000)}
    bad = []
    for b in eng.bi.bis:
        pair = (b.start.extreme_src, b.end.extreme_src)
        if b.end.extreme_src - b.start.extreme_src < 4 and pair not in gap_pair:
            bad.append((b.idx, pair, round(b.start.price, 2), round(b.end.price, 2)))
    assert bad == []


def test_all_segment_endpoints_are_fractal_extremes(built):
    bars, eng = built
    fx = {(f.extreme_src, round(f.price, 2)) for f in eng.fractals.fractals}
    bad = []
    for s in eng.segments.segments:
        for which, ep in (("start", s.start), ("end", s.end)):
            if (ep.extreme_src, round(ep.price, 2)) not in fx:
                bad.append((s.idx + 1, which, ep.extreme_src, round(ep.price, 2)))
    assert bad == []


def test_no_segment_contains_a_legal_inner_segment(built):
    bars, eng = built
    sb = eng.segments
    bad = []
    for s in sb.segments:
        up = s.direction == "up"
        for k in range(s.bi_start + 2, s.bi_end - 1, 2):
            ctx = sb._build_ctx(s.bi_start, k, up)
            if ctx is None:
                continue
            c1 = sb._check_case1(ctx)
            c2 = sb._check_case2(ctx) if c1 is None else None
            if c1 is None and c2 is None:
                continue
            if sb._segment_ok(s.bi_start, k, up) and sb._next_ok(k, up):
                bad.append((s.idx + 1, k, _t(bars, eng.bi.bis[k].end.extreme_src)))
                break
    assert bad == []


def test_rung_cuts_are_feature_not_3_plus_3(built):
    _, eng = built
    rungs = eng.rungs.rungs
    assert rungs
    assert all(r.kind == "feature" for r in rungs)
    for a, b in zip(rungs, rungs[1:]):
        assert b.seg_start == a.seg_end + 1
        assert b.direction != a.direction
    assert all(r.seg_count >= 3 for r in rungs)
