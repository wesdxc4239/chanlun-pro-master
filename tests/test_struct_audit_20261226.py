"""2026-12-26 发起人九条纠错的结构验收（先红后绿）。

每条断言对应一条口径裁定（docs/spec/rulings_20261226.md）：
- R1 线段端点 = 特征序列分型极值；首段标准化；
- R2 走势段首段从首个走势极值之前的反向极值起算，切点不 3+3；
- R3 缺口三分类（口径 v1.0）：删除 0.5% 幅度阈值；10-13 缺口按 K 类处理，
  缺口笔端点不再取 09:31 / 3800.11，而由分型规则决定。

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


def test_gap_1013_is_k_class_and_pen_endpoint_by_fractal(built):
    """10-13 缺口按 v1.0 归 K 类；笔端点由分型规则定，不再是 09:31 / 3800.11。

    缺口方向 down 与所属笔（B-0531，down）同向，未穿越前一线段最后中枢 -> K。
    K 只折算 1 根实体K（span bonus=1），不改笔端点；09:31 的底分型与 15:00 的顶分型
    共用一根合并K线，按笔最小间隔规则不构成一笔，故该笔终点落在 09:40 / 3836.91。
    """
    bars, eng = built
    gaps = [g for g in eng.gap_report().gaps if g.bar == 5760]
    assert len(gaps) == 1
    g = gaps[0]
    assert (g.direction, g.kind) == ("down", "K")
    assert g.synthetic["type"] == "entity_bar" and g.synthetic["count"] == 1
    hits = [b for b in eng.bi.bis if b.start.extreme_src == 5759]
    assert len(hits) == 1
    b = hits[0]
    assert b.direction == "down"
    assert round(b.start.price, 2) == 3897.04
    assert (b.end.extreme_src, _t(bars, b.end.extreme_src), round(b.end.price, 2)) == (
        5769, "2025-10-13 09:40", 3836.91)


def test_no_amplitude_threshold_in_gap_rules(built):
    """R3 作废后不得残留幅度阈值常量（0.5%）。"""
    import chanstruct.bi as bi_mod
    assert not hasattr(bi_mod, "GAP_BI_MIN_RATIO")


def test_no_three_k_bi(built):
    """新笔：顶底分型极值之间至少 3 根原始K；缺口不再豁免该条（幅度阈值作废）。"""
    bars, eng = built
    bad = []
    for b in eng.bi.bis:
        pair = (b.start.extreme_src, b.end.extreme_src)
        if b.end.extreme_src - b.start.extreme_src < 4:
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


def test_no_segment_breaks_its_start(built):
    """硬不变量：破位前存在合法切割点时，段必须已在切割点终结。

    修复前本样本有 7 段破起点（42/48/78/96/103/148/151），全部由 break_start 规则切掉。
    剩余 1 段（10-24 09:40 down）破位前只有 1 笔同向极值，切下去会不足 3 笔 -> 无合法
    切割点，单独登记为 NO_CUT_POINT（不在此不变量内，需另行裁定，未用别的手段凑）。
    """
    bars, eng = built
    cut_bad, no_cut = [], []
    for s in eng.segments.segments:
        up = s.direction == "up"
        brk = None
        for i in range(s.start.extreme_src + 1, s.end.extreme_src + 1):
            if (bars[i].low < s.start.price) if up else (bars[i].high > s.start.price):
                brk = i
                break
        if brk is None:
            continue
        cut = None
        for j in range(s.bi_start + 2, s.bi_end + 1, 2):
            if eng.bi.bis[j].end.extreme_src >= brk:
                break
            if j - s.bi_start + 1 < 3:
                continue
            px = eng.bi.bis[j].end.price
            if (px > s.start.price) if up else (px < s.start.price):
                cut = j
                break
        row = (s.idx + 1, s.direction, s.start.extreme_src, _t(bars, s.start.extreme_src))
        if cut is None:
            no_cut.append(row)
        else:
            cut_bad.append(row + (cut,))
    assert cut_bad == []
    assert [(x[1], x[3]) for x in no_cut] == [("down", "2025-10-24 09:40")]


def test_seg103_terminates_before_start_break(built):
    """seg103 必须在 10-30 10:35 / 4025.70 终结（破位前同向极值），并从该极值起新段。"""
    bars, eng = built
    starts = [i for i, b in enumerate(bars) if b.dt.strftime("%Y-%m-%d %H:%M") == "2025-10-30 09:55"]
    assert starts, "样本缺 10-30 09:55"
    s0 = starts[0]
    seg = next((x for x in eng.segments.segments if x.start.extreme_src == s0), None)
    assert seg is not None, "10-30 09:55 起没有线段"
    assert seg.direction == "up"
    assert (_t(bars, seg.end.extreme_src), round(seg.end.price, 2)) == ("2025-10-30 10:35", 4025.70)
    assert seg.case == "break_start"
    nxt = next((x for x in eng.segments.segments if x.bi_start == seg.bi_end + 1), None)
    assert nxt is not None and nxt.direction == "down"
    assert (nxt.start.extreme_src, round(nxt.start.price, 2)) == (
        seg.end.extreme_src, round(seg.end.price, 2))


def test_window_segments_do_not_break_start(built):
    """重点窗口 2025-10-30 09:37 ~ 11-14 10:37：除已登记的无切点伪段外，不得破起点。"""
    bars, eng = built
    w0 = next(i for i, b in enumerate(bars) if b.dt.strftime("%Y-%m-%d %H:%M") == "2025-10-30 09:37")
    w1 = next(i for i, b in enumerate(bars) if b.dt.strftime("%Y-%m-%d %H:%M") == "2025-11-14 10:37")
    bad = []
    for s in eng.segments.segments:
        if not (w0 <= s.start.extreme_src <= w1):
            continue
        up = s.direction == "up"
        for i in range(s.start.extreme_src + 1, min(s.end.extreme_src, w1) + 1):
            if (bars[i].low < s.start.price) if up else (bars[i].high > s.start.price):
                bad.append((s.idx + 1, s.direction, _t(bars, i)))
                break
    assert bad == []


def test_seg103_terminates_before_start_break(built):
    """seg103 必须在 10-30 10:35 / 4025.70 终结（破位前同向极值），并从该极值起新段。"""
    bars, eng = built
    starts = [i for i, b in enumerate(bars) if b.dt.strftime("%Y-%m-%d %H:%M") == "2025-10-30 09:55"]
    assert starts, "样本缺 10-30 09:55"
    s0 = starts[0]
    seg = next((x for x in eng.segments.segments if x.start.extreme_src == s0), None)
    assert seg is not None, "10-30 09:55 起没有线段"
    assert seg.direction == "up"
    assert (_t(bars, seg.end.extreme_src), round(seg.end.price, 2)) == ("2025-10-30 10:35", 4025.70)
    nxt = next((x for x in eng.segments.segments if x.bi_start == seg.bi_end + 1), None)
    assert nxt is not None and nxt.direction == "down"
    assert (nxt.start.extreme_src, round(nxt.start.price, 2)) == (
        seg.end.extreme_src, round(seg.end.price, 2))
