"""中枢层：形成、区间口径、三类点封口、三类点后另起中枢。"""
from datetime import datetime, timedelta

from chanstruct.config import ChanConfig
from chanstruct.pivot import PivotBuilder
from chanstruct.types import Bar, Endpoint, Segment

T0 = datetime(2024, 1, 1)


def _ep(kind: str, i: int, price: float) -> Endpoint:
    dt = T0 + timedelta(days=i)
    return Endpoint(kind=kind, m_idx=i, src_idx=i, dt=dt, price=price,
                    extreme_src=i, extreme_dt=dt)


def _seg(i: int, p0: float, p1: float, level: str = "30m") -> Segment:
    direction = "up" if p1 > p0 else "down"
    return Segment(
        idx=i, direction=direction,
        start=_ep("bottom" if direction == "up" else "top", i * 2, p0),
        end=_ep("top" if direction == "up" else "bottom", i * 2 + 1, p1),
        bi_start=i, bi_end=i, bi_count=3, case="case1", level=level,
        born_at=i, confirmed_at=i, tentative=False,
    )


def _build(segs):
    b = PivotBuilder(ChanConfig(pivot_require_enter=True), level="30m")
    for s in segs:
        b.feed(s)
    return b


BASE = [
    _seg(0, 70, 100),    # 进入段
    _seg(1, 100, 80),
    _seg(2, 80, 110),
    _seg(3, 110, 90),
]


def test_pivot_forms_from_three_segments_after_enter():
    b = _build(BASE)
    assert len(b.pivots) == 1
    p = b.pivots[0]
    assert p.enter_seg == 0
    assert (p.seg_start, p.seg_end) == (1, 3)
    assert p.zg == 100 and p.zd == 90
    assert p.gg == 110 and p.dd == 80
    assert p.level == "30m"
    assert p.direction == "up"  # 与进入段同向


def test_pivot_band_fixed_while_fluctuation_tracks():
    b = _build(BASE + [_seg(4, 90, 118)])
    p = b.pivots[0]
    assert (p.zg, p.zd) == (100, 90)
    assert p.gg == 118 and p.dd == 80
    assert p.state == "extending"
    assert p.seg_end == 4


def test_buy3_closes_pivot_at_previous_segment_end():
    b = _build(BASE + [_seg(4, 120, 105)])  # 最低 105 > ZG 100
    p = b.pivots[0]
    assert p.state == "closed"
    assert p.seg_end == 3                    # 封口在 C 段终点
    assert p.leave_seg == 4                  # D 段只用来确认三类点
    assert p.evidence["third_point"]["kind"] == "buy3"
    assert p.evidence["third_point"]["price"] == 105
    assert b.counts["closed"] == 1 and b.counts["buy3"] == 1
    assert p.tentative is False


def test_sell3_closes_pivot_at_previous_segment_end():
    b = _build(BASE + [_seg(4, 85, 80)])     # 最高 85 < ZD 90
    p = b.pivots[0]
    assert p.state == "closed" and p.seg_end == 3
    assert p.evidence["third_point"]["kind"] == "sell3"
    assert p.evidence["third_point"]["price"] == 85


def test_extension_then_close_uses_last_absorbed_segment():
    segs = BASE + [
        _seg(4, 95, 92),     # 与 [90,100] 重叠，延伸
        _seg(5, 120, 105),   # 完全在区间之上，三类点
    ]
    b = _build(segs)
    p = b.pivots[0]
    assert p.seg_end == 4 and p.leave_seg == 5
    assert p.evidence["close_seg"] == 4
    assert p.gg == 110 and p.dd == 80   # 离开段不计入波动区间


def test_new_pivot_starts_at_third_point_segment_and_is_newborn():
    segs = BASE + [
        _seg(4, 120, 105),   # 三类买点，封口于 1..3
        _seg(5, 105, 118),
        _seg(6, 118, 108),   # 离开段之后三段重叠
    ]
    b = _build(segs)
    old, new = b.pivots[0], b.pivots[1]
    assert old.state == "newborn"
    assert old.seg_end == 3                      # 封口后不再吸收新线段
    assert old.evidence["adjacent_overlap"] is False
    assert new.seg_start == 4 and new.enter_seg == 3
    assert (new.zg, new.zd) == (118, 108)
    assert b.counts["newborn"] == 1


def test_no_pivot_when_three_segments_do_not_overlap():
    flat = [_seg(0, 70, 100), _seg(1, 100, 80), _seg(2, 78, 70), _seg(3, 68, 60)]
    b = _build(flat)
    assert b.pivots == []


def test_third_point_uses_true_extreme_inside_segment():
    """三类点取线段的真实极值，而不是端点。

    上证 2024-05-20 的 3174.27 因为与前后分型的原始K线间隔不足五根，没能成为笔端点，
    笔顺延到 05-22 的 3166.92。反抽段的最高点仍是 05-20 那根K线，三类卖点按它记录。
    """
    bars = [
        Bar(dt=T0 + timedelta(days=j), open=0, high=h, low=l, close=l, index=j)
        for j, (h, l) in enumerate([
            (71, 70), (100, 99), (100, 99), (81, 80), (81, 80),
            (110, 109), (110, 109), (91, 90), (88, 84), (85, 80),
        ])
    ]
    b = PivotBuilder(ChanConfig(pivot_require_enter=True), level="30m", bars=bars)
    for s in BASE + [_seg(4, 85, 80)]:
        b.feed(s)
    p = b.pivots[0]
    tp = p.evidence["third_point"]
    assert tp["kind"] == "sell3"
    assert tp["price"] == 88                       # 段内真实最高点
    assert tp["dt"] == (T0 + timedelta(days=8)).date().isoformat()
    assert p.seg_end == 3
    mark = p.evidence["end_mark"]
    assert mark["edge"] == "ZD"
    assert mark["dt"] == (T0 + timedelta(days=7)).date().isoformat()


def test_end_mark_is_last_bar_touching_edge_in_last_pivot_segment():
    """终止标注取中枢最后一段里价格最后一次触及边沿的K线（不改判定）。"""
    bars = [
        Bar(dt=T0 + timedelta(days=j), open=0, high=h, low=l, close=l, index=j)
        for j, (h, l) in enumerate([
            (121, 120), (121, 90), (100, 90), (110, 99), (110, 109),
            (100, 99), (112, 100), (125, 104), (130, 129), (116, 115),
        ])
    ]
    segs = [_seg(0, 120, 90), _seg(1, 90, 110), _seg(2, 110, 100),
            _seg(3, 100, 125), _seg(4, 130, 115)]
    b = PivotBuilder(ChanConfig(pivot_require_enter=True), level="30m", bars=bars)
    for s in segs:
        b.feed(s)
    p = b.pivots[0]
    assert p.evidence["third_point"]["kind"] == "buy3"
    assert p.seg_end == 3                       # 封口段仍是第 3 段，判定不变
    mark = p.evidence["end_mark"]
    assert mark["edge"] == "ZG" and mark["edge_price"] == 110
    assert mark["dt"] == (T0 + timedelta(days=7)).date().isoformat()
    assert mark["src"] == segs[3].end.extreme_src  # 最后一次触及即该段终点
