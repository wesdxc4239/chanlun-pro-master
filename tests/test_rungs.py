"""第1级走势段（chanstruct.rungs）与唯一中枢口径的回归测试。

生产口径：上证日线自 2014-01-02 预热，线段中枢从 2015-06-12 起算。
锁住三件事：
1) 2018-10-19→2019-04-08 三段构成的中枢确实存在（P1，横跨 S1~S2）；
2) 中枢区间严格等于“前三根线段的 min(高) / max(低)”，不随后续延伸重算；
3) 走势段为 8 段（首段起点取第一个线段特征序列分型的极值点，即 2015-06-12 的 5178.19），
   确认分界仍只有 2021-02-18 与 2024-02-05 两个；末段覆盖到最后一条线段。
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
    assert snap["pivots"][0]["seg_start"] == 3
    assert _day(snap["segments"][3]["start"]) == START_DT


def test_2018_pivot_exists(snap):
    """2018 三段的上/下/上必须构成一个独立中枢。"""
    p = _pivot_by_seg(snap, 12)
    assert (p["seg_start"], p["seg_end"]) == (12, 14)
    assert p["zg"] == pytest.approx(2703.51, abs=EPS)
    assert p["zd"] == pytest.approx(2449.20, abs=EPS)
    assert p["leave_seg"] == 15                 # 封口段是线段 15（2019-08-06 的回抽）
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


def test_rungs_are_eight_and_cross_rung_pivot(snap):
    rs = snap["rungs"]
    assert len(rs) == 8
    assert [_day(r["start"]["dt"]) for r in rs] == [
        "2015-06-12", "2016-03-01", "2018-01-29", "2019-01-04",
        "2021-02-18", "2022-04-27", "2023-05-09", "2024-02-05",
    ]
    # 首段起点 = 第一个线段特征序列分型的极值点（S3 顶 5178.19），首段为下跌
    assert rs[0]["direction"] == "down"
    assert (rs[0]["seg_start"], rs[0]["seg_end"]) == (3, 5)
    # P1（S12~S14）横跨走势段 R3（S11~S13）与 R4（S14~S18）
    s1, s2 = rs[2], rs[3]
    assert (s1["seg_start"], s1["seg_end"]) == (11, 13)
    assert (s2["seg_start"], s2["seg_end"]) == (14, 18)
    # 红线：首尾相连、涨跌交替，末段覆盖到最后一条线段
    for a, b in zip(rs, rs[1:]):
        assert b["seg_start"] == a["seg_end"] + 1
        assert b["start"]["price"] == pytest.approx(a["end"]["price"], abs=1e-9)
        assert a["direction"] != b["direction"]
    assert rs[-1]["seg_end"] == len(snap["segments"]) - 1
    assert all(r["seg_end"] - r["seg_start"] + 1 >= 2 for r in rs)


def test_only_two_confirmed_cuts(snap):
    confirmed = [r for r in snap["rungs"] if r["cut"]["status"] == "confirmed"]
    assert [_day(r["end"]["dt"]) for r in confirmed] == ["2021-02-18", "2024-02-05"]
    kinds = [r["cut"]["kind"] for r in confirmed]
    assert kinds == ["buy", "sell"]
    assert "三买 3312.72" in confirmed[0]["cut"]["reason"]
    assert "三卖 3174.27" in confirmed[1]["cut"]["reason"]
    # 末段仍在生长
    assert snap["rungs"][-1]["tentative"] is True
