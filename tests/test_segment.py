"""线段层测试：四类结束判定 + 包含合并方向。

用人工构造的笔序列直接驱动 SegmentBuilder，避免笔层误差干扰线段层断言。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from chanstruct.config import ChanConfig
from chanstruct.segment import SegmentBuilder, _fe, merge_elements
from chanstruct.types import Bar, Bi, Endpoint, FeatureElement

DT0 = datetime(2026, 1, 1, 9, 30)


def ep(kind: str, src: int, price: float) -> Endpoint:
    return Endpoint(
        kind=kind,
        m_idx=src,
        src_idx=src,
        dt=DT0 + timedelta(minutes=src),
        price=price,
        extreme_src=src,
        extreme_dt=DT0 + timedelta(minutes=src),
    )


def zigzag(points, confirmed_at=None, src_per_leg: int = 2):
    """由端点价格序列造出连续笔：points[0] 起，方向交替，第一笔为上涨。"""
    bis = []
    for i in range(len(points) - 1):
        up = i % 2 == 0
        s_src = i * src_per_leg
        e_src = (i + 1) * src_per_leg
        bis.append(
            Bi(
                idx=i,
                direction="up" if up else "down",
                start=ep("bottom" if up else "top", s_src, points[i]),
                end=ep("top" if up else "bottom", e_src, points[i + 1]),
                merged_span=5,
                raw_span=5,
                rule="old",
                born_at=s_src,
                confirmed_at=(confirmed_at[i] if confirmed_at else e_src + 50),
                tentative=False,
            )
        )
    return bis


def run(bis, bars=None, cfg=None):
    b = SegmentBuilder(cfg or ChanConfig(), "1m", bars)
    out = []
    for bi in bis:
        out.extend(b.feed(bi))
    return b, out


def make_bars(n: int, low_at=None, high_at=None):
    low_at = low_at or {}
    high_at = high_at or {}
    bars = []
    for i in range(n):
        bars.append(
            Bar(
                dt=DT0 + timedelta(minutes=i),
                open=100,
                high=high_at.get(i, 101),
                low=low_at.get(i, 99),
                close=100,
                index=i,
            )
        )
    return bars


# ---------------------------------------------------------------- 用例 1
def test_case1_no_gap_ends_at_fractal_high():
    """第一种情况：第一、二元素无缺口，第二元素高点最高 -> 线段在该高点结束。"""
    # bi0 100->110, bi1 110->104, bi2 104->118(顶), bi3 118->108, bi4 108->115, bi5 115->105
    bis = zigzag([100, 110, 104, 118, 108, 115, 105])
    builder, segs = run(bis)

    assert len(segs) == 1, [s.to_dict() for s in segs]
    seg = segs[0]
    assert seg.direction == "up"
    assert seg.case == "case1"
    assert seg.end.price == pytest.approx(118)
    assert (seg.bi_start, seg.bi_end, seg.bi_count) == (0, 2, 3)
    assert seg.gap is False
    # 第二元素(bi3)低点 108 未高于第一元素(bi1)高点 110 -> 无缺口
    ctx = builder._build_ctx(0, 2, True)
    assert ctx["gap"] is False
    # 确认时间 = 第三元素所在笔(bi5)的 confirmed_at
    assert seg.confirmed_at == bis[5].confirmed_at
    assert seg.tentative is False


# ---------------------------------------------------------------- 用例 2
def test_case2_gap_closed_by_third_element():
    """第二种情况：有缺口且第三元素跌回缺口带内(e3.low <= e1.high) -> 线段结束。"""
    # bi1 高点 110；bi3 区间 118~112（低点 112 > 110 -> 有缺口）；
    # bi5 低点 104 <= 110 -> 缺口被第三元素封闭；反向序列 bi4/bi6/bi8 = (116,112)(114,104)(118,106)
    # -> 中间元素最低，反向分型成立
    bis = zigzag([100, 110, 104, 118, 112, 116, 104, 114, 106, 118])
    builder, segs = run(bis)

    assert segs, [s.to_dict() for s in segs]
    seg = segs[0]
    assert (seg.bi_start, seg.bi_end) == (0, 2)
    assert seg.case == "case2"
    assert seg.gap is True
    assert seg.gap_closed is True
    assert seg.end.price == pytest.approx(118)
    assert seg.evidence["prefold"] is False
    # 缺口判据：e2.low(112) > e1.high(110)
    assert 112 > 110


# ---------------------------------------------------------------- 用例 3
def test_case2_gap_not_closed_stays_pending():
    """缺口未被第三元素封闭且反向序列未成分型 -> 原线段保持待定，不产出已确认线段。"""
    # bi3 区间 118~112，bi5 区间 116~113：113 > 110，缺口未封闭
    bis = zigzag([100, 110, 104, 118, 112, 116, 113])
    builder, segs = run(bis)

    assert segs == []
    cur = builder.current()
    assert cur is not None
    assert cur.tentative is True
    assert cur.case == "pending"
    assert cur.confirmed_at is None


# ---------------------------------------------------------------- 用例 4
def test_break2_confirmed_at_is_crossing_bar_not_third_bi_confirmation():
    """笔破坏第二种：第三笔越过第一笔结束位置"那一刻"确认，与第三笔自身确认时间分离。

    注：这条通道默认关闭（与手绘标准答案冲突），用例显式开启以保留该口径的实现与证据。
    """
    # 段内同向笔的最高点必须就是段端点：段顶在 bi2(108)，bi4(106) 没有越过它，
    # 转折点落在 bi4 -> 不可能走 case1/case2（中项 106 低于 e1 高点 108）
    pts = [100, 102, 101, 108, 103, 106, 99, 102, 94]
    bis = zigzag(pts, src_per_leg=2, confirmed_at=[0, 0, 0, 0, 0, 0, 0, 30])
    # 第三笔 = bi7，src 14..16；越过第一笔结束位置 99 的第一根K线是 15
    bars = make_bars(20, low_at={14: 102, 15: 98, 16: 94})
    bis[7].end.extreme_src = 16
    bis[7].end.src_idx = 16
    builder, segs = run(bis, bars=bars, cfg=ChanConfig(segment_allow_break_confirm=True))

    assert len(segs) == 1, [s.to_dict() for s in segs]
    seg = segs[0]
    assert seg.case == "break2"
    assert seg.end.price == pytest.approx(108)
    assert seg.evidence["first_leg_end"] == pytest.approx(99)
    assert seg.evidence["cross_bar"] == 15
    assert seg.confirmed_at == 15
    # 与第三笔自身的确认时间不同：第三笔要晚得多才确认
    assert seg.evidence["third_confirmed_at"] == 30
    assert seg.confirmed_at != bis[7].confirmed_at


# ---------------------------------------------------------------- 用例 5
def test_merge_direction_follows_segment_direction():
    """包含合并方向跟随线段方向：上涨线段向上包含，下跌线段向下包含，不得写反。"""
    a = FeatureElement(idx=0, bi_idx=0, direction="down", high=10.0, low=3.0, src=[0, 1])
    b = FeatureElement(idx=1, bi_idx=1, direction="down", high=8.0, low=5.0, src=[2, 3])

    up_merged = merge_elements([a, b], up=True)[0]
    down_merged = merge_elements([a, b], up=False)[0]

    # 上涨线段：高点取高(10)、低点取高(5)
    assert (up_merged.high, up_merged.low) == pytest.approx((10.0, 5.0))
    # 下跌线段：高点取低(8)、低点取低(3)
    assert (down_merged.high, down_merged.low) == pytest.approx((8.0, 3.0))
    # 防止方向写反：上涨线段绝不能得到 (8,3)
    assert (up_merged.high, up_merged.low) != pytest.approx((8.0, 3.0))


def test_builder_keeps_fractal_middle_element_raw():
    """分型中项必须保持原始区间：并入后面更高的笔会把顶点凭空抬高（上证 2023-03-07）。

    2026-12-26 裁定 R1 追加：分型只由 e1/e2/e3 三元素判定，不再要求“反向先跌破中项
    低点”。本 fixture 的反向最低 106.5 高于中项低点 106，按新口径顶分型成立；
    同时 e2 仍是原始区间 112~106，没有被后续元素抬高。
    """
    # e2 = bi3 区间 112~106；若把它与 bi5（110~108，被包含）合并，顶点会被抬到 112 以外
    bis = zigzag([100, 108, 104, 112, 106, 110, 108, 107.5, 106.5])
    builder, _ = run(bis)

    up_ctx = builder._build_ctx(0, 2, True)
    assert (up_ctx["tail"][0].high, up_ctx["tail"][0].low) == pytest.approx((112, 106))
    assert (up_ctx["e1"].high, up_ctx["e1"].low) == pytest.approx((108, 104))
    assert up_ctx["fractal"] is True
    # 反例：中项 109 低于右项 110，三元素顶分型不成立
    bad = zigzag([100, 108, 104, 109, 106, 110, 108, 107.5, 106.5])
    bad_ctx = run(bad)[0]._build_ctx(0, 2, True)
    assert bad_ctx["fractal"] is False
