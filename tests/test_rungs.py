"""第1级走势段（chanstruct.rungs）与唯一中枢口径的回归测试。

生产口径：上证日线自 2014-01-02 预热，线段中枢从 2015-06-12 起算。
本文件已随线段新口径升级（无缺口不再要求反向分型；单笔尖峰可作连接笔），
锁住四件事：
1) 2018-10-19→2019-04-08 三段构成的中枢确实存在（P1）；
2) 中枢区间严格等于“前三根线段的 min(高) / max(低)”，不随后续延伸重算；
3) 走势段首尾相连、涨跌交替、覆盖到最后一条线段；
4) 走势段切点是否确认，只由“中枢封口段是否正好落在该切点”决定。
"""
from pathlib import Path

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed

ROOT = Path(__file__).resolve().parents[1]
START_DT = "2015-06-12"
EPS = 0.02


@pytest.fixture(scope="module")
def snap():
    bars = list(CsvBarFeed(str(ROOT / "_work" / "sh999999_2015.csv"), symbol="SH", freq="1d"))
    eng = ChanEngine(ChanConfig(pivot_start_dt=START_DT), symbol="SH")
    return eng.rebuild(bars).to_dict()


def _day(d) -> str:
    return d["dt"][:10] if isinstance(d, dict) else d[:10]


def _span(seg):
    """线段覆盖的原始K线下标区间（含两端）。"""
    a = seg["start"]["extreme_src"]
    b = seg["end"]["extreme_src"]
    return (min(a, b), max(a, b) + 1)


def _pivot_by_seg(snap, seg_start: int):
    hits = [p for p in snap["pivots"] if p["seg_start"] == seg_start]
    assert len(hits) == 1, f"seg_start={seg_start} 应恰有一个中枢，实际 {len(hits)}"
    return hits[0]


def test_pivot_start_dt_skips_warmup(snap):
    """2015-06-12 之前的线段只作预热，不参与形成中枢。"""
    first = snap["pivots"][0]
    assert _day(snap["segments"][first["seg_start"]]["start"]) == START_DT
    assert all(_day(s["start"]) < START_DT
               for s in snap["segments"][:first["seg_start"]])


def test_2018_pivot_exists(snap):
    """2018 三段的上/下/上必须构成一个独立中枢。"""
    p = next(x for x in snap["pivots"]
             if x["zg"] == pytest.approx(2703.51, abs=EPS)
             and x["zd"] == pytest.approx(2449.20, abs=EPS))
    assert (p["seg_start"], p["seg_end"]) == (15, 17)
    assert p["leave_seg"] == 18                 # 封口段是 2019-08-06 的回抽
    tp = p["evidence"]["third_point"]
    assert tp["kind"] == "buy3"
    assert tp["price"] == pytest.approx(2733.92, abs=EPS)
    assert tp["dt"] == "2019-08-06"
    assert p["evidence"]["close_dt"] == "2019-04-08"


def test_pivot_zone_is_locked_by_first_three_segments(snap):
    """区间只由期初三根决定：ZG=min(真实高)，ZD=max(真实低)，后续延伸不重算。

    真实高/低取线段覆盖区间内 K 线的极值（见 PivotBuilder._ext），不是线段两端价格。
    """
    bars = snap["bars"]
    for p in snap["pivots"]:
        win = snap["segments"][p["seg_start"]:p["seg_start"] + 3]
        hi = [max(bars[j]["high"] for j in range(*_span(s))) for s in win]
        lo = [min(bars[j]["low"] for j in range(*_span(s))) for s in win]
        assert p["zg"] == pytest.approx(min(hi), abs=EPS), f"P{p['idx']} ZG 不应重算"
        assert p["zd"] == pytest.approx(max(lo), abs=EPS), f"P{p['idx']} ZD 不应重算"
        assert p["zg"] > p["zd"]


def test_rungs_cover_segments_and_alternate(snap):
    rs = snap["rungs"]
    assert len(rs) == 7
    assert [_day(r["start"]["dt"]) for r in rs] == [
        "2015-06-12", "2016-03-01", "2018-01-29", "2020-01-14",
        "2021-09-14", "2024-02-05", "2025-12-16",
    ]
    # 首段起点 = 第一个线段特征序列分型的极值点（5178.19），首段为下跌
    assert rs[0]["direction"] == "down"
    assert (rs[0]["seg_start"], rs[0]["seg_end"]) == (4, 6)
    # P0 横跨多条走势段，且中枢区间锁定在前三根
    p0 = snap["pivots"][0]
    assert p0["seg_start"] < rs[0]["seg_end"] < p0["seg_end"]
    # 红线：首尾相连、涨跌交替，末段覆盖到最后一条线段
    for a, b in zip(rs, rs[1:]):
        assert b["seg_start"] == a["seg_end"] + 1
        assert b["start"]["price"] == pytest.approx(a["end"]["price"], abs=1e-9)
        assert a["direction"] != b["direction"]
    assert rs[-1]["seg_end"] == len(snap["segments"]) - 1
    assert all(r["seg_end"] - r["seg_start"] + 1 >= 3 for r in rs)


def test_cuts_follow_pivot_closes(snap):
    """切点确认只由中枢封口段是否落在该切点决定；末段永远未确认。"""
    for r in snap["rungs"][:-1]:
        p = next((x for x in snap["pivots"]
                  if x["evidence"].get("close_seg") == r["seg_end"]
                  and x["evidence"].get("third_point")), None)
        assert (r["cut"]["status"] == "confirmed") == (p is not None), (
            f"R{r['idx']} cut 状态与中枢封口不一致")
        if p is not None:
            assert r["cut"]["pivot"] == p["idx"]
    assert snap["rungs"][-1]["tentative"] is True
    assert snap["rungs"][-1]["cut"]["status"] == "unconfirmed"


def test_pivots_single_owner_and_levels_stable(snap):
    """中枢对象唯一、级别与段数对应；段内重建后允许与升级中枢边界共享线段。"""
    ps = snap["pivots"]
    assert len({p["idx"] for p in ps}) == len(ps)
    assert len({(p["seg_start"], p["seg_end"], round(p["zg"], 6), round(p["zd"], 6))
                for p in ps if p["sub_of_center"] is None}) == \
        len([p for p in ps if p["sub_of_center"] is None])
    # 计入账本的中枢（sub_of_center=null）核心+延伸必须落在同一走势段
    rungs = snap["rungs"]
    for p in ps:
        if p["sub_of_center"] is not None or p["level_up"]:
            continue
        assert any(r["seg_start"] <= p["seg_start"] and p["seg_end"] <= r["seg_end"]
                   for r in rungs), f"P{p['idx']+1} 未落在任何走势段内"
    assert len({s["level"] for s in snap["segments"]}) == 1
    # A1（2026-12-28）：线段中枢 L3，延伸 seg_count>=9 升级 L4；级别与段数一一对应，不漂移。
    assert {p["level"] for p in ps if p["sub_of_center"] is None} <= {"L3", "L4"}
    assert all((p["level"] == "L4") == bool(p["upgraded_from"])
               for p in ps if p["sub_of_center"] is None)
    assert len({r["level"] for r in snap["rungs"]}) == 1
