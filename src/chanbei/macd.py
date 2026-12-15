"""MACD 辅助（只印证，不主判）。参数按级别档位，不按 K 线周期。"""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

from .model import Bar

DEFAULT_MACD_TIERS: Dict[str, Tuple[int, int, int]] = {
    "L0": (12, 26, 9),
    "L1": (12, 26, 9),
    "L2": (60, 130, 45),
    "L3": (300, 650, 225),
}


class MacdSeries:
    def __init__(self, bars: Sequence[Bar], fast: int, slow: int, signal: int):
        self.fast, self.slow, self.signal = fast, slow, signal
        self.dif: List[float] = []
        self.dea: List[float] = []
        self.hist: List[float] = []
        ef = es = dea = None
        af, asig, ag = 2.0 / (fast + 1), 2.0 / (slow + 1), 2.0 / (signal + 1)
        for b in bars:
            px = b.c
            if ef is None:
                ef = es = px
                dea = 0.0
                self.dif.append(0.0)
                self.dea.append(0.0)
                self.hist.append(0.0)
                continue
            ef += af * (px - ef)
            es += asig * (px - es)
            d = ef - es
            dea += ag * (d - dea)
            self.dif.append(d)
            self.dea.append(dea)
            self.hist.append(2.0 * (d - dea))

    def area(self, i0: int, i1: int, direction: str) -> float:
        lo, hi = sorted((max(0, i0), min(len(self.hist) - 1, i1)))
        if hi < lo:
            return 0.0
        seg = self.hist[lo:hi + 1]
        if direction == "up":
            return float(sum(x for x in seg if x > 0))
        return float(-sum(x for x in seg if x < 0))

    def decelerating(self, i0: int, i1: int, direction: str) -> bool:
        lo, hi = sorted((max(0, i0), min(len(self.hist) - 1, i1)))
        vals = [abs(x) for x in self.hist[lo:hi + 1]
                if (x > 0 if direction == "up" else x < 0)]
        if len(vals) < 3:
            return False
        return vals[-1] <= vals[-2] and vals[-2] <= vals[-3]


def build_macd(bars: Sequence[Bar], level: str) -> MacdSeries:
    f, s, g = DEFAULT_MACD_TIERS.get(level, (12, 26, 9))
    return MacdSeries(bars, f, s, g)


def macd_block(series: MacdSeries, seg_b, seg_c, level: str,
               extrapolate: bool = True) -> Dict:
    f, s, g = DEFAULT_MACD_TIERS.get(level, (12, 26, 9))
    out = {"param_tier": level, "params": [f, s, g], "area_b": None,
           "area_c": None, "ratio": None, "available": False,
           "extrapolated": False, "note": None}
    if series is None or len(series.hist) == 0:
        out["note"] = "MACD_UNAVAILABLE"
        return out
    area_b = series.area(seg_b.start_bar, seg_b.end_bar, seg_b.direction)
    area_c = series.area(seg_c.start_bar, seg_c.end_bar, seg_c.direction)
    out["area_b"] = round(area_b, 6)
    out["area_c"] = round(area_c, 6)
    if area_b <= 0 or area_c <= 0:
        out["note"] = "AREA_ZERO"
        return out
    if extrapolate and not seg_c.complete:
        if series.decelerating(seg_c.start_bar, seg_c.end_bar, seg_c.direction):
            area_c *= 2.0
            out["extrapolated"] = True
            out["area_c"] = round(area_c, 6)
    ratio = area_c / area_b
    if ratio > 20.0:
        out["note"] = "AREA_RATIO_GT20"
        return out
    out["ratio"] = round(ratio, 6)
    out["available"] = True
    return out
