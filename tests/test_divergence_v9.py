"""v9 单链背驰引擎：级别断言 + 三个反例。

反例都按“复现输入 -> 期望 vs 实际 -> 断言名”组织：
1. 扩张被误判成趋势；
2. 盘整背驰冒充一买；
3. 要求各级共振导致整类漏判。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from chanstruct import divergence_v9 as v9
from chanstruct.divergence_v9 import (
    BI, SEG, LEVEL_NAME, CenterV9, PartV9, TrendV9,
    assert_level_contract, build_centers, build_kline_moves, build_trends,
    center_relation, classify_action, detect_divergences, force_ratio,
    link_centers, nest_divergence, NEST_STOPS,
)


def P(idx, direction, sb, eb, spx, epx, level="SL1", tier=1, kind=SEG,
      conf=None):
    return PartV9(idx=idx, direction=direction, start_bar=sb, end_bar=eb,
                  start_px=spx, end_px=epx, high=max(spx, epx),
                  low=min(spx, epx), conf_bar=conf if conf is not None else eb,
                  level=level, tier=tier, kind=kind)


def C(idx, zg, zd, gg, dd, *, level_num=2, kind=SEG, direction="up",
      seg_start=1, seg_end=3, enter_seg=0, leave_seg=4,
      start_bar=0, end_bar=100, state="破坏"):
    return CenterV9(idx=idx, level=LEVEL_NAME[level_num], level_num=level_num,
                    part_level_num=level_num - 1, part_kind=kind,
                    direction=direction, seg_start=seg_start, seg_end=seg_end,
                    start_bar=start_bar, end_bar=end_bar, zg=zg, zd=zd,
                    gg=gg, dd=dd, enter_seg=enter_seg, leave_seg=leave_seg,
                    open_bar=3, close_bar=4, state=state)


# ---------------------------------------------------------------- 级别断言
def test_bi_level_is_null_and_center_is_part_plus_one():
    # 笔 level 恒为 null；中枢 level = 零件 level + 1；走势 level = 最高中枢级别。
    parts = [P(0, "up", 0, 10, 90, 100, conf=10),
             P(1, "down", 10, 20, 100, 95, conf=20),
             P(2, "up", 20, 30, 95, 105, conf=30),
             P(3, "down", 30, 40, 105, 98, conf=40)]
    centers = build_centers(parts)
    assert centers, "三段重叠应形成中枢"
    assert all(c.level_num == c.part_level_num + 1 for c in centers)
    assert all(c.level == "SL2" for c in centers)      # 1m 线段中枢是 5m 中枢
    trends = build_trends(centers, parts)
    assert all(t.level_num == max(c.level_num for c in t.centers) for t in trends)
    report = assert_level_contract(
        [SimpleNamespace(idx=0, level=None), SimpleNamespace(idx=1, level=None)],
        centers, trends)
    assert all(x["ok"] for x in report)

    with pytest.raises(v9.V9Error):
        assert_level_contract([SimpleNamespace(idx=9, level="L1")], centers, trends)

    # 走势段（tier 2）作零件 -> 中枢 SL3，走势仍是最高中枢级别。
    rung_parts = [P(0, "up", 0, 10, 90, 100, level="SL2", tier=2, kind="走势段"),
                  P(1, "down", 10, 20, 100, 95, level="SL2", tier=2, kind="走势段"),
                  P(2, "up", 20, 30, 95, 105, level="SL2", tier=2, kind="走势段"),
                  P(3, "down", 30, 40, 105, 98, level="SL2", tier=2, kind="走势段")]
    rc = build_centers(rung_parts)
    assert rc and all(c.level == "SL3" for c in rc)
    rt = build_trends(rc, rung_parts)
    assert all(t.level_num == 3 for t in rt)


def test_bi_cannot_be_a_center_part():
    bi = P(0, "up", 0, 10, 90, 100, level=None, tier=0, kind=BI)
    with pytest.raises(v9.V9Error):
        build_centers([bi, bi, bi])


def test_kline_base_center_is_a_formal_sl0_center():
    # 最低不可分解级别：至少三根单位 K 线重叠，是正式中枢，不是类中枢。
    parts = [P(0, "up", 0, 10, 90, 100, level=None, tier=-1, kind="K线走势段"),
             P(1, "down", 10, 20, 100, 95, level=None, tier=-1, kind="K线走势段"),
             P(2, "up", 20, 30, 95, 105, level=None, tier=-1, kind="K线走势段"),
             P(3, "down", 30, 40, 105, 100, level=None, tier=-1, kind="K线走势段")]
    cs = build_centers(parts, require_enter=False)
    assert len(cs) == 1
    c = cs[0]
    assert c.level == "SL0"
    assert c.level_num == 0 and c.part_level_num == -1
    assert c.level_num == c.part_level_num + 1


def test_kline_moves_are_centers_plus_connections_not_each_kline():
    # 旧 bug：每根合并 K 线被当成一个 tier -1 段，13217 段。
    # 新口径：连续重叠 3K 窗口归并为 SL0 中枢，再由中枢+连接段组成走势段。
    parts = []
    for i in range(20):
        hi = 105 + (i % 3)
        lo = 90 - (i % 2)
        parts.append(P(i, "up" if i % 2 == 0 else "down", i, i, lo, hi,
                       level=None, tier=-1, kind="K线走势段", conf=i + 1))
    centers = build_centers(parts, require_enter=False)
    moves = build_kline_moves(parts, centers, bars=None, min_len=5)
    assert centers and moves
    assert len(moves) < len(parts)              # 不能一问一答地逐根成段
    assert len(moves) <= len(centers)
    for m in moves:
        assert m.ref["merged_len"] >= 5
        inside = [c for c in centers
                  if c.start_bar >= m.start_bar and c.end_bar <= m.end_bar]
        assert inside, "每个 K 线走势段必须至少含一个 K 线类中枢"
    refs = [m.ref for m in moves]
    for a, b in zip(refs, refs[1:]):
        assert a["merged_end"] + 1 == b["merged_start"]


def test_center_band_locked_and_fluctuation_extends():
    parts = [P(0, "down", 0, 10, 100, 90),
             P(1, "up", 10, 20, 90, 100),
             P(2, "down", 20, 30, 100, 95),
             P(3, "up", 30, 40, 95, 105),
             P(4, "down", 40, 50, 105, 100)]       # 与前中枢区间重叠 -> 延伸
    cs = build_centers(parts)
    assert len(cs) == 1
    c = cs[0]
    assert (c.zg, c.zd) == (100, 95)               # 最初三段锁定，延伸不改
    assert (c.gg, c.dd) == (105, 90)               # 波动区间随延伸扩展
    assert c.state == "延伸"


def test_center_terminal_states_leave_and_break():
    base = [P(0, "down", 0, 10, 100, 90),
            P(1, "up", 10, 20, 90, 100),
            P(2, "down", 20, 30, 100, 95),
            P(3, "up", 30, 40, 95, 105)]
    leave_only = build_centers(base + [P(4, "up", 40, 50, 98, 112)])
    assert leave_only[0].state == "离开"
    broken = build_centers(base + [P(4, "up", 40, 50, 98, 112),
                                  P(5, "down", 50, 60, 112, 108)])
    assert broken[0].state == "破坏"
    # 扩张 / 新生分开存
    a = C(0, zg=108, zd=104, gg=112, dd=100)
    b = C(1, zg=101, zd=94, gg=103, dd=90)
    d = C(2, zg=130, zd=120, gg=140, dd=118)
    links = link_centers([a, b, d])
    assert links[0]["kind"] == "扩张" and links[1]["kind"] == "新生"


def test_four_relations_are_distinct():
    prev = C(0, zg=108, zd=104, gg=112, dd=100)
    assert center_relation(prev, C(1, zg=100, zd=95, gg=90, dd=80)) == "trend_down"
    assert center_relation(prev, C(1, zg=125, zd=120, gg=130, dd=118)) == "trend_up"
    assert center_relation(prev, C(1, zg=101, zd=94, gg=103, dd=90)) == "expand_down"
    assert center_relation(prev, C(1, zg=114, zd=110, gg=118, dd=109)) == "expand_up"


def test_trend_direction_comes_from_entry_and_only_three_types():
    parts = [P(0, "up", 0, 10, 80, 100, conf=10)]
    center = C(0, zg=108, zd=100, gg=112, dd=98, direction="down",
               enter_seg=0, leave_seg=None, state="延伸")
    trends = build_trends([center], parts)
    assert trends[0].type in {"趋势上涨", "趋势下跌", "盘整"}
    assert trends[0].direction == "up"          # 进入段向上，不由离开段/中枢方向决定
    assert trends[0].entry_dir == "up"


def test_force_tolerance_is_ten_percent_by_default():
    ref = P(0, "down", 0, 10, 100, 90)          # 振幅 10
    cur = P(1, "down", 0, 10, 100, 90.5)        # 振幅 9.5，仅弱 5%
    f = force_ratio(cur, ref)
    assert f["tolerance"] == pytest.approx(0.10)
    assert f["weakened"] is False
    assert force_ratio(cur, ref, tol=0.0)["weakened"] is True


def test_unclosed_nested_layer_is_observation_with_invalidation():
    parent = P(0, "down", 0, 100, 100, 90, level="SL2", tier=2,
               kind="走势段", conf=100)
    kids = [P(1, "down", 10, 40, 100, 90, conf=40),
            P(2, "down", 50, 90, 96, 92, conf=None)]
    kids[1].tentative = True
    out = nest_divergence(parent, {1: kids})
    assert out["chain"] and out["chain"][0]["observation"] is True
    assert out["observation"] is True
    assert out["chain"][0]["invalid_if"]


def test_tangent_three_segments_zg_eq_zd_is_a_formal_center():
    # 三段恰好相切 ZG=ZD：按中枢定义仍是正式中枢（交于一点）。
    parts = [P(0, "up", 0, 10, 90, 100),
             P(1, "down", 10, 20, 100, 95),
             P(2, "up", 20, 30, 95, 105),
             P(3, "down", 30, 40, 105, 100)]
    got = build_centers(parts, allow_touch=True)
    assert len(got) == 1
    assert got[0].zg == pytest.approx(100) and got[0].zd == pytest.approx(100)
    assert build_centers(parts, allow_touch=False) == []


# ---------------------------------------------------------------- 反例 1
def test_expansion_must_not_be_misread_as_trend():
    """复现输入：后中枢 ZG < 前中枢 ZD，但后 GG >= 前 DD（两波动区间仍重叠）。

    期望：关系=扩张，走势=盘整；实际：旧“只比 [ZD,ZG]”会得到 trend_down。
    断言名：test_expansion_must_not_be_misread_as_trend
    """
    prev = C(0, zg=108, zd=104, gg=112, dd=100, start_bar=0, end_bar=50)
    cur_down = C(1, zg=101, zd=94, gg=103, dd=90, start_bar=60, end_bar=110)
    # 旧口径只看 [ZD,ZG] 会误判成下跌趋势：
    assert cur_down.zg < prev.zd
    # 但波动区间仍重叠，按四支是扩张，不是趋势：
    assert cur_down.gg >= prev.dd
    assert center_relation(prev, cur_down) == "expand_down"

    links = link_centers([prev, cur_down])
    assert links[0]["kind"] == "扩张"
    assert prev.next_state == "扩张"
    trends = build_trends([prev, cur_down], [])
    assert all(t.type == "盘整" for t in trends)
    assert not any(t.type.startswith("趋势") for t in trends)

    prev2 = C(2, zg=108, zd=104, gg=112, dd=100, start_bar=0, end_bar=50)
    cur_up = C(3, zg=114, zd=110, gg=118, dd=109, start_bar=60, end_bar=110)
    assert cur_up.zd > prev2.zg and cur_up.dd <= prev2.gg
    assert center_relation(prev2, cur_up) == "expand_up"
    links2 = link_centers([prev2, cur_up])
    assert links2[0]["kind"] == "扩张"
    assert all(t.type == "盘整" for t in build_trends([prev2, cur_up], []))


# ---------------------------------------------------------------- 反例 2
def test_consolidation_divergence_must_not_pretend_to_be_first_buy():
    """复现输入：单中枢，进入段向下，离开段向下且力度更弱。

    期望：盘整背驰 -> 震荡买点；实际：旧实现会把它命名成一买。
    断言名：test_consolidation_divergence_must_not_pretend_to_be_first_buy
    """
    parts = [
        P(0, "down", 0, 20, 120, 100, conf=20),     # 进入段
        P(1, "up", 20, 40, 100, 108, conf=40),
        P(2, "down", 40, 60, 108, 102, conf=60),
        P(3, "up", 60, 75, 102, 110, conf=75),
        P(4, "down", 80, 90, 100, 95, conf=90),     # 离开段，力度更弱
    ]
    center = C(0, zg=108, zd=100, gg=112, dd=98, direction="down",
               seg_start=1, seg_end=3, enter_seg=0, leave_seg=4)
    trends = build_trends([center], parts)
    assert trends[0].type == "盘整"
    pts = detect_divergences([center], trends, parts)
    assert len(pts) == 1
    p = pts[0]
    assert p.kind == "CONSOLIDATION"
    assert p.action == "震荡买点"
    assert p.is_first_class is False
    assert p.action != "一买"
    f = force_ratio(parts[4], parts[0])
    assert f["weakened"] is True


def test_counter_trend_consolidation_action_is_opposite():
    # 进入段向上、离开段向下：不是一买，是“上涨中的向下离开”震荡买点。
    out = classify_action("CONSOLIDATION", "down", "up")
    assert out["action"] == "震荡买点"
    assert out["is_first_class"] is False
    assert out["context"] == "上涨中的向下离开"


def test_trend_divergence_is_first_class():
    parts = [
        P(0, "up", 0, 10, 80, 100, conf=10),
        P(1, "down", 10, 20, 100, 96, conf=20),
        P(2, "up", 20, 30, 96, 104, conf=30),
        P(3, "down", 30, 40, 104, 98, conf=40),
        P(4, "down", 40, 60, 120, 100, conf=60),    # 前中枢离开段（强）
        P(5, "up", 60, 70, 90, 94, conf=70),
        P(6, "down", 70, 80, 94, 91, conf=80),
        P(7, "up", 80, 90, 91, 93, conf=90),
        P(8, "down", 90, 110, 93, 88, conf=110),    # 后中枢离开段（弱）
    ]
    c0 = C(0, zg=104, zd=98, gg=120, dd=96, direction="down",
           seg_start=1, seg_end=3, enter_seg=0, leave_seg=4,
           start_bar=10, end_bar=40)
    c1 = C(1, zg=93, zd=91, gg=94, dd=90, direction="down",
           seg_start=5, seg_end=7, enter_seg=4, leave_seg=8,
           start_bar=60, end_bar=90)
    trends = build_trends([c0, c1], parts)
    assert trends[0].type == "趋势下跌"
    pts = detect_divergences([c0, c1], trends, parts)
    tr = [p for p in pts if p.kind == "TREND"]
    assert tr, "应产生趋势背驰"
    assert tr[0].action == "一买" and tr[0].is_first_class is True


# ---------------------------------------------------------------- 反例 3
def test_nesting_without_inner_resonance_keeps_parent_true():
    """复现输入：父背驰段（SL2）内部没有同级别背驰段。

    期望：返回父段极值点，valid=True，停止理由=内部找不到该级别背驰段；
    实际：要求各级共振的实现会把整类判成背驰不成立。
    断言名：test_nesting_without_inner_resonance_keeps_parent_true
    """
    parent = P(0, "down", 0, 100, 100, 90, level="SL2", tier=2, kind="走势段",
               conf=100)
    # 子段同向但后一段并不更弱 -> 内部没有该级别背驰段
    kids = [P(1, "down", 10, 40, 100, 95, conf=40),
            P(2, "down", 50, 90, 96, 90, conf=90)]
    out = nest_divergence(parent, {1: kids})
    assert out["valid"] is True
    assert out["point"] == pytest.approx(parent.end_px)
    assert out["stop_reason"] == "内部找不到该级别背驰段"
    assert out["stop_key"] == "no_inner"
    assert set(NEST_STOPS.values()) == {
        "结构不能再分", "已到最小级别", "内部找不到该级别背驰段"}


def test_nesting_descends_one_tier_and_keeps_child_inside_parent():
    parent = P(0, "down", 0, 100, 100, 90, level="SL2", tier=2, kind="走势段",
               conf=100)
    kids = [P(1, "down", 10, 40, 100, 90, conf=40),
            P(2, "down", 50, 90, 96, 92, conf=90)]       # 更弱 -> 降一级
    out = nest_divergence(parent, {1: kids})
    assert out["chain"], "应下钻一层"
    node = out["chain"][0]
    assert node["tier"] == 1
    assert node["start_bar"] >= parent.start_bar
    assert node["end_bar"] <= parent.end_bar
    assert out["point"] == pytest.approx(92)
    # 最小级别：再降就停
    # 已下钻到 tier 1，但 tier 0 没有结构：只能停在“结构不能再分”
    out2 = nest_divergence(parent, {1: kids, 0: []})
    assert out2["valid"] is True
    assert out2["stop_reason"] == "结构不能再分"
    # 结构不能再分
    out3 = nest_divergence(parent, {})
    assert out3["valid"] is True and out3["stop_reason"] == "结构不能再分"


def test_nesting_at_minimum_tier_stops_immediately():
    parent = P(0, "down", 0, 10, 100, 90, level=None, tier=-1,
               kind="K线走势段", conf=10)
    out = nest_divergence(parent, {})
    assert out["valid"] is True
    assert out["stop_reason"] == "已到最小级别"
    assert out["point"] == pytest.approx(90)
