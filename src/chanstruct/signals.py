"""第 7 层：买卖点。

规格（§7）：
- 一买 = 趋势背驰点；二买 = 次级别回调不破前低；三买 = 回调不进入中枢（ZG 之上）；卖点对称；
- 每个信号必须携带级别标注与结构证据。

说明：单级别实现里，"次级别回调"用当前级别线段近似（真正的次级别由 levels.py 递归提供）。
盘整背驰不构成规格意义的一买，只作为结构记录，不产生买卖点信号。
"""
from __future__ import annotations

from typing import List, Optional, Sequence

from .config import ChanConfig
from .divergence import Divergence
from .types import Bar, Pivot, Segment, Signal


class SignalBuilder:
    def __init__(self, cfg: ChanConfig, symbol: str, level: str = "1m"):
        self.cfg = cfg
        self.symbol = symbol
        self.level = level
        self.signals: List[Signal] = []
        self._buy1: Optional[dict] = None
        self._sell1: Optional[dict] = None
        self._emitted: set = set()

    def _emit(self, sig: Signal) -> Optional[Signal]:
        key = (sig.kind, sig.bar_index, round(sig.price, 6))
        if key in self._emitted:
            return None
        if sig.confidence < self.cfg.min_signal_confidence:
            return None
        self._emitted.add(key)
        self.signals.append(sig)
        return sig

    def on_segment(
        self,
        seg_idx: int,
        seg: Segment,
        div: Optional[Divergence],
        bars: Sequence[Bar],
    ) -> List[Signal]:
        out: List[Signal] = []
        bi = seg.end.extreme_src
        dt = bars[bi].dt

        # 一买 / 一卖：仅趋势背驰
        if div is not None and div.kind == "trend":
            conf = min(0.95, 0.6 + (1.0 - max(0.0, min(div.score, 1.0))) * 0.4)
            if div.direction == "down":
                sig = self._emit(
                    Signal(
                        dt=dt,
                        symbol=self.symbol,
                        kind="buy1",
                        level=self.level,
                        direction="up",
                        price=seg.end.price,
                        bar_index=bi,
                        confidence=conf,
                        evidence={
                            "rule": "一买 = 趋势背驰点",
                            "divergence": div.to_dict(),
                            "segment": seg.to_dict(),
                            "bars": [seg.start.extreme_src, seg.end.extreme_src],
                            "config_hash": self.cfg.hash,
                        },
                        born_at=bi,
                        confirmed_at=seg.confirmed_at,
                    )
                )
                if sig:
                    out.append(sig)
                    self._buy1 = {"price": seg.end.price, "seg": seg_idx}
            elif div.direction == "up":
                sig = self._emit(
                    Signal(
                        dt=dt,
                        symbol=self.symbol,
                        kind="sell1",
                        level=self.level,
                        direction="down",
                        price=seg.end.price,
                        bar_index=bi,
                        confidence=conf,
                        evidence={
                            "rule": "一卖 = 趋势背驰点",
                            "divergence": div.to_dict(),
                            "segment": seg.to_dict(),
                            "bars": [seg.start.extreme_src, seg.end.extreme_src],
                            "config_hash": self.cfg.hash,
                        },
                        born_at=bi,
                        confirmed_at=seg.confirmed_at,
                    )
                )
                if sig:
                    out.append(sig)
                    self._sell1 = {"price": seg.end.price, "seg": seg_idx}

        # 二买 / 二卖：一买后的下一段回调不破前低（卖点对称）
        if self._buy1 is not None and seg.direction == "down" and seg_idx > self._buy1["seg"]:
            if seg.end.price > self._buy1["price"]:
                sig = self._emit(
                    Signal(
                        dt=dt,
                        symbol=self.symbol,
                        kind="buy2",
                        level=self.level,
                        direction="up",
                        price=seg.end.price,
                        bar_index=bi,
                        confidence=0.65,
                        evidence={
                            "rule": "二买 = 回调不破前低",
                            "prev_low": self._buy1["price"],
                            "segment": seg.to_dict(),
                            "bars": [seg.start.extreme_src, seg.end.extreme_src],
                            "config_hash": self.cfg.hash,
                        },
                        born_at=bi,
                        confirmed_at=seg.confirmed_at,
                    )
                )
                if sig:
                    out.append(sig)
                self._buy1 = None

        if self._sell1 is not None and seg.direction == "up" and seg_idx > self._sell1["seg"]:
            if seg.end.price < self._sell1["price"]:
                sig = self._emit(
                    Signal(
                        dt=dt,
                        symbol=self.symbol,
                        kind="sell2",
                        level=self.level,
                        direction="down",
                        price=seg.end.price,
                        bar_index=bi,
                        confidence=0.65,
                        evidence={
                            "rule": "二卖 = 反弹不破前高",
                            "prev_high": self._sell1["price"],
                            "segment": seg.to_dict(),
                            "bars": [seg.start.extreme_src, seg.end.extreme_src],
                            "config_hash": self.cfg.hash,
                        },
                        born_at=bi,
                        confirmed_at=seg.confirmed_at,
                    )
                )
                if sig:
                    out.append(sig)
                self._sell1 = None
        return out

    def on_pivot_newborn(self, pivot: Pivot, seg: Segment, bars: Sequence[Bar]) -> List[Signal]:
        """三买 / 三卖：中枢新生（第三类买卖点成立且不再回中枢）。"""
        third = pivot.evidence.get("third_point")
        if not third:
            return []
        bi = seg.start.extreme_src
        dt = bars[bi].dt
        if third["kind"] == "buy3":
            margin = max(1e-9, (third["price"] - pivot.zg) / max(pivot.zg, 1e-9))
            conf = min(0.9, 0.6 + min(margin * 50.0, 0.3))
            sig = self._emit(
                Signal(
                    dt=dt,
                    symbol=self.symbol,
                    kind="buy3",
                    level=self.level,
                    direction="up",
                    price=third["price"],
                    bar_index=bi,
                    confidence=conf,
                    evidence={
                        "rule": "三买 = 回调不进入中枢（ZG 之上）",
                        "zg": pivot.zg,
                        "zd": pivot.zd,
                        "pivot": pivot.to_dict(),
                        "bars": [bi],
                        "config_hash": self.cfg.hash,
                    },
                    born_at=bi,
                    confirmed_at=pivot.confirmed_at,
                )
            )
            return [sig] if sig else []
        if third["kind"] == "sell3":
            margin = max(1e-9, (pivot.zd - third["price"]) / max(pivot.zd, 1e-9))
            conf = min(0.9, 0.6 + min(margin * 50.0, 0.3))
            sig = self._emit(
                Signal(
                    dt=dt,
                    symbol=self.symbol,
                    kind="sell3",
                    level=self.level,
                    direction="down",
                    price=third["price"],
                    bar_index=bi,
                    confidence=conf,
                    evidence={
                        "rule": "三卖 = 反弹不进入中枢（ZD 之下）",
                        "zg": pivot.zg,
                        "zd": pivot.zd,
                        "pivot": pivot.to_dict(),
                        "bars": [bi],
                        "config_hash": self.cfg.hash,
                    },
                    born_at=bi,
                    confirmed_at=pivot.confirmed_at,
                )
            )
            return [sig] if sig else []
        return []
