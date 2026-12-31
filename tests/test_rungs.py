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


@pytest.fixture(scope="module", params=["new", "old"])
def snap_mode(request):
    """C 表（2026-12-31 按 `pen_mode` 分档重定）：同一日线数据两档各自成账本。"""
    bars = list(CsvBarFeed(str(ROOT / "_work" / "sh999999_2015.csv"), symbol="SH", freq="1d"))
    eng = ChanEngine(ChanConfig(pivot_start_dt=START_DT, bi_mode=request.param), symbol="SH")
    out = eng.rebuild(bars).to_dict()
    out["_pen_mode"] = request.param
    return out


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


def test_2018_pivot_exists(snap_mode):
    """回归快照（2026-12-31 分档）：2018-10~2019-04 已被 L4 P1 吸收，不再单独成枢。

    new：P1 跨 seg[3,15]，封口段 16；old：跨 seg[1,11]，封口段 12。
    原「P1 区间 zg=2703.51 / zd=2449.20、seg[15,17]」的独立中枢已随 A1 重建并入 L4。
    """
    mode = snap_mode["_pen_mode"]
    span, leave = {"new": ((3, 15), 16), "old": ((1, 11), 12)}[mode]
    p = snap_mode["pivots"][0]
    assert p["level"] == "L4"
    assert (p["seg_start"], p["seg_end"]) == span
    assert p["leave_seg"] == leave
    assert p["zg"] == pytest.approx(3684.57, abs=EPS)
    assert p["zd"] == pytest.approx(2850.71, abs=EPS)
    assert p["evidence"]["close_dt"] == "2018-10-19"
    tp = p["evidence"]["third_point"]
    assert tp["kind"] == "sell3"
    assert tp["price"] == pytest.approx(2703.51, abs=EPS)
    assert tp["dt"] == "2018-11-19"
    # 吸收判据：旧 2018 独立中枢（zg 2703.51 / zd 2449.20）不得再作为独立中枢出现
    assert not [x for x in snap_mode["pivots"]
                if abs(x["zg"] - 2703.51) < EPS and abs(x["zd"] - 2449.20) < EPS]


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


def test_rungs_cover_segments_and_alternate(snap_mode):
    """回归快照（2026-12-31 分档）：new 7 段 / old 5 段；首段 up、末段 = len(segs)-2。

    跨段方言按档位显式区分：old 档 P1 横跨首段走势段（True），new 档不横跨（False），
    不再把单一「横跨」写法锁死为全局方言。
    """
    mode = snap_mode["_pen_mode"]
    rs = snap_mode["rungs"]
    expect_starts = {
        "new": ["2014-03-12", "2015-06-12", "2016-03-01", "2016-11-29",
                "2019-01-04", "2021-02-18", "2024-02-05"],
        "old": ["2014-03-12", "2018-01-29", "2019-01-04", "2021-02-18", "2024-02-05"],
    }[mode]
    assert len(rs) == (7 if mode == "new" else 5)
    assert [_day(r["start"]["dt"]) for r in rs] == expect_starts
    assert rs[0]["direction"] == "up"
    assert rs[0]["start"]["price"] == pytest.approx(1974.38, abs=EPS)
    # 首段终点：new 2015-06-12 / old 2018-01-29（old 一笔到底，走势段更长）
    assert _day(rs[0]["end"]["dt"]) == ("2015-06-12" if mode == "new" else "2018-01-29")
    # P1 与首段走势段的横跨关系：old 档跨段、new 档不跨段（分档断言，不锁单一方言）
    p0 = snap_mode["pivots"][0]
    a, b, c = p0["seg_start"], rs[0]["seg_end"], p0["seg_end"]
    assert (a < b < c) is (mode == "old")
    # 红线：首尾相连、涨跌交替，末段止于 len(segs)-2
    for x, y in zip(rs, rs[1:]):
        assert y["seg_start"] == x["seg_end"] + 1
        assert y["start"]["price"] == pytest.approx(x["end"]["price"], abs=1e-9)
        assert x["direction"] != y["direction"]
    assert rs[-1]["seg_end"] == len(snap_mode["segments"]) - 2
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
