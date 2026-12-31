"""已定稿判定点的回归锁（真实日线）。

这些判定点是用户逐根核对后确认的，任何改动只要把其中一处改坏，这里必须立刻红灯。
数据与生产口径一致：上证自 2018-01-02 起、深证自 2015-01-05 起。
"""
from pathlib import Path

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed

ROOT = Path(__file__).resolve().parents[2]
EPS = 0.011


def _snapshot(filename: str, pen_mode: str = "new"):
    bars = list(CsvBarFeed(str(ROOT / "_work" / filename), symbol=filename, freq="1d"))
    return ChanEngine(ChanConfig(bi_mode=pen_mode)).rebuild(bars).to_dict()


@pytest.fixture(scope="module")
def sh():
    return _snapshot("sh999999_full.csv")


@pytest.fixture(scope="module")
def sz():
    return _snapshot("sz399001_full.csv")


def _day(endpoint: dict) -> str:
    return endpoint["dt"][:10]


def _find_bi(snap, d0: str, d1: str, p0: float, p1: float) -> dict:
    hits = [
        b for b in snap["bis"]
        if _day(b["start"]) == d0 and _day(b["end"]) == d1
        and abs(b["start"]["price"] - p0) <= EPS and abs(b["end"]["price"] - p1) <= EPS
    ]
    assert len(hits) == 1, (
        f"未找到唯一的笔 {d0}({p0}) -> {d1}({p1})，实际命中 {[(b['direction'], _day(b['start']), _day(b['end'])) for b in hits]}"
    )
    return hits[0]


# ---------------- 上证 ----------------

@pytest.mark.parametrize("pen_mode", ["new", "old"])
def test_sh_first_bi_starts_2020_03_19_ends_2020_04_10(pen_mode):
    """金标（独立推导，2026-12-31 按 `pen_mode` 分档重定；两档同值）。

    2020-03-19 2646.80 → 2020-04-10 2833.02（一笔）→ 2020-04-16 2796.84 → 2020-04-20 2854.96。
    三笔端点全部用日期+价格字面量锁死；两档只改笔最小规模，不改这里是同一个三段结构。
    """
    sh = _snapshot("sh999999_full.csv", pen_mode)
    seq = [b for b in sh["bis"] if _day(b["start"]) >= "2020-03-19"][:3]
    got = [(b["direction"], _day(b["start"]), round(b["start"]["price"], 2),
            _day(b["end"]), round(b["end"]["price"], 2)) for b in seq]
    assert got == [
        ("up", "2020-03-19", 2646.80, "2020-04-10", 2833.02),
        ("down", "2020-04-10", 2833.02, "2020-04-16", 2796.84),
        ("up", "2020-04-16", 2796.84, "2020-04-20", 2854.96),
    ], f"pen_mode={pen_mode} 实际 {got}"


def test_sh_dec_2020_is_three_bis(sh):
    anchor = next(
        k for k, b in enumerate(sh["bis"])
        if _day(b["end"]) == "2020-12-21" and b["end"]["price"] == pytest.approx(3423.61, abs=EPS)
    )
    first = sh["bis"][anchor]
    assert _day(first["start"]) == "2020-12-14"
    assert first["start"]["price"] == pytest.approx(3325.17, abs=EPS)

    window = sh["bis"][anchor:anchor + 3]
    prices = [(b["direction"], round(b["start"]["price"], 2), round(b["end"]["price"], 2)) for b in window]
    assert prices == [
        ("up", 3325.17, 3423.61),
        ("down", 3423.61, 3374.42),
        ("up", 3374.42, 3637.10),
    ], f"2020 年 12 月应为三笔，实际 {prices}"
    assert _day(window[1]["start"]) == "2020-12-21"
    assert _day(window[1]["end"]) == "2020-12-30"
    assert _day(window[2]["end"]) == "2021-01-25"


def test_sh_2022_06_bi(sh):
    bi = _find_bi(sh, "2022-06-15", "2022-06-23", 3358.55, 3262.29)
    assert bi["direction"] == "down"


def test_sh_segment_peak_2023_05_09(sh):
    hits = [
        s for s in sh["segments"]
        if _day(s["end"]) == "2023-05-09" and s["end"]["price"] == pytest.approx(3418.95, abs=EPS)
    ]
    assert len(hits) == 1, "2023-05-09 的 3418.95 必须是某一上涨段的终点"
    assert hits[0]["direction"] == "up"


# ---------------- 深证 ----------------

def test_sz_2023_08_25_to_09_05_bi(sz):
    bi = _find_bi(sz, "2023-08-25", "2023-09-05", 10091.86, 10611.74)
    assert bi["direction"] == "up"


def test_sz_2026_03_09_to_03_20_bi(sz):
    bi = _find_bi(sz, "2026-03-09", "2026-03-20", 13701.67, 14144.99)
    assert bi["direction"] == "up"
    # 02-26 起的下跌笔止于 03-09，不再一路延伸到 03-24
    assert not [
        b for b in sz["bis"]
        if _day(b["start"]) == "2026-02-26" and _day(b["end"]) == "2026-03-24"
    ], "02-26 起的下跌笔不应延伸到 03-24"
    pre = _find_bi(sz, "2026-02-26", "2026-03-09", 14536.08, 13701.67)
    assert pre["direction"] == "down"


def test_sz_2025_09_02_to_09_10_bi(sz):
    bi = _find_bi(sz, "2025-09-02", "2025-09-10", 12857.16, 12415.19)
    assert bi["direction"] == "down"


def test_sz_2025_06_23_to_10_09_is_three_bi_segment(sz):
    hits = [
        s for s in sz["segments"]
        if _day(s["start"]) == "2025-06-23" and _day(s["end"]) == "2025-10-09"
        and abs(s["start"]["price"] - 9950.14) <= EPS and abs(s["end"]["price"] - 13806.69) <= EPS
    ]
    assert len(hits) == 1, "06-23 -> 10-09 应是一段"
    assert hits[0]["direction"] == "up"
    assert hits[0]["bi_count"] == 3
