"""CHK-060：零宽中枢（`ZG == ZD`）必须成立（P0：`zd <= zg` 允许零宽）。

反例（应当失败，见 `test_inverted_window_still_rejected`）：
`ZG < ZD`（无重叠）仍然不能成枢——把 `>=` 放宽成恒成立即会被这条抓住。

fixture 几何（无 K 线，直接喂线段端点）：
    seg0(enter)  10 → 100
    seg1         100 → 90      hi=100 lo=90
    seg2         96 → 96       hi=96  lo=96   ← 零宽接触点
    seg3         100 → 90      hi=100 lo=90
    ZG = min(hi) = 96, ZD = max(lo) = 96  ⇒ 旧判据 `zg > zd` 为假（0 中枢），新判据 `>=` 成立（1 中枢）。
"""
from datetime import datetime, timedelta

from chanstruct.config import ChanConfig
from chanstruct.pivot import PivotBuilder
from chanstruct.types import Endpoint, Segment

T0 = datetime(2026, 1, 1)


def _ep(i: int, price: float, kind: str) -> Endpoint:
    return Endpoint(kind=kind, m_idx=i, src_idx=i, dt=T0 + timedelta(days=i),
                    price=price, extreme_src=i, extreme_dt=T0 + timedelta(days=i))


def _seg(idx: int, p0: float, p1: float, direction: str) -> Segment:
    return Segment(idx=idx, direction=direction,
                   start=_ep(idx * 2, p0, "bottom" if direction == "up" else "top"),
                   end=_ep(idx * 2 + 1, p1, "top" if direction == "up" else "bottom"),
                   bi_start=idx * 2, bi_end=idx * 2 + 1, bi_count=2)


def _build(prices):
    pb = PivotBuilder(ChanConfig(pivot_start_dt=""))
    dirs = ["up", "down", "up", "down"]
    out = []
    for i, (p0, p1) in enumerate(prices):
        out.extend(pb.feed(_seg(i, p0, p1, dirs[i])))
    return pb, out


def test_zero_width_pivot_is_formed():
    """ZG == ZD 必须成枢：旧 `zg > zd` 得 0 个，新 `zg >= zd` 得 1 个。"""
    prices = [(10, 100), (100, 90), (96, 96), (100, 90)]
    pb, _ = _build(prices)
    wins = [(100, 90), (96, 96), (100, 90)]
    zg = min(max(a, b) for a, b in wins)
    zd = max(min(a, b) for a, b in wins)
    assert zg == zd == 96                       # fixture 几何确实是零宽
    assert not (zg > zd)                        # 旧判据在此为假 → 旧实现 0 中枢
    assert len(pb.pivots) == 1                  # 新判据成立 → 1 中枢
    p = pb.pivots[0]
    assert p.zg == p.zd == 96
    assert (p.seg_start, p.seg_end) == (1, 3)


def test_inverted_window_still_rejected():
    """反例：ZG < ZD（三期线段无重叠）不得成枢，防把判据放宽成恒真。"""
    prices = [(10, 100), (100, 90), (70, 60), (100, 90)]
    pb, _ = _build(prices)
    assert [p for p in pb.pivots if p.zg < p.zd] == []
    assert all(p.zg >= p.zd for p in pb.pivots)
