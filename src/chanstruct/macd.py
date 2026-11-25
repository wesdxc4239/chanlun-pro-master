"""MACD：只在原始K线上计算。包含处理结果不参与指标。"""
from __future__ import annotations

from typing import List, Sequence

from .types import Bar


class Macd:
    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9):
        self.fast = fast
        self.slow = slow
        self.signal = signal
        self.ema_fast: List[float] = []
        self.ema_slow: List[float] = []
        self.dif: List[float] = []
        self.dea: List[float] = []
        self.hist: List[float] = []

    @staticmethod
    def _ema(prev: float, value: float, n: int) -> float:
        alpha = 2.0 / (n + 1.0)
        return prev + alpha * (value - prev)

    def update(self, bar: Bar) -> float:
        price = bar.close
        if not self.ema_fast:
            self.ema_fast.append(price)
            self.ema_slow.append(price)
            self.dif.append(0.0)
            self.dea.append(0.0)
            self.hist.append(0.0)
            return 0.0
        ef = self._ema(self.ema_fast[-1], price, self.fast)
        es = self._ema(self.ema_slow[-1], price, self.slow)
        dif = ef - es
        dea = self._ema(self.dea[-1], dif, self.signal)
        hist = 2.0 * (dif - dea)
        self.ema_fast.append(ef)
        self.ema_slow.append(es)
        self.dif.append(dif)
        self.dea.append(dea)
        self.hist.append(hist)
        return hist

    def area(self, start: int, end: int) -> float:
        """区间内 MACD 柱面积（带符号）。"""
        lo = max(0, start)
        hi = min(len(self.hist) - 1, end)
        if hi < lo:
            return 0.0
        return float(sum(self.hist[lo:hi + 1]))

    def abs_area(self, start: int, end: int) -> float:
        return abs(self.area(start, end))

    def dif_at(self, idx: int) -> float:
        if not self.dif:
            return 0.0
        return self.dif[min(max(idx, 0), len(self.dif) - 1)]

    def dif_extreme(self, start: int, end: int, highest: bool) -> float:
        lo = max(0, start)
        hi = min(len(self.dif) - 1, end)
        if hi < lo:
            return 0.0
        seg = self.dif[lo:hi + 1]
        return max(seg) if highest else min(seg)

    def compute(self, bars: Sequence[Bar]) -> None:
        for b in bars:
            self.update(b)
