"""边界接口：上游 BarFeed / 下游 SignalSink。核心引擎不感知行情源与下单层。"""
from __future__ import annotations

import csv
from datetime import datetime
from typing import Iterable, Iterator, List, Optional, Protocol, Sequence

from .types import Bar, Signal

_DT_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M", "%Y/%m/%d")


def parse_dt(text: str) -> datetime:
    text = text.strip()
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"无法解析时间戳: {text!r}")


class BarFeed(Protocol):
    """上游接口：时间戳/OHLCV/标的/周期。"""

    def __iter__(self) -> Iterator[Bar]:  # pragma: no cover - 协议
        ...


class CsvBarFeed:
    """最小可用的 CSV 行情源：dt,open,high,low,close[,volume]。"""

    def __init__(self, path: str, symbol: str = "", freq: str = "1m", encoding: str = "utf-8"):
        self.path = path
        self.symbol = symbol
        self.freq = freq
        self.encoding = encoding

    def __iter__(self) -> Iterator[Bar]:
        with open(self.path, "r", encoding=self.encoding, newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                yield Bar(
                    dt=parse_dt(row["dt"]),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row.get("volume") or 0.0),
                    symbol=row.get("symbol") or self.symbol,
                    freq=row.get("freq") or self.freq,
                )


class SignalSink(Protocol):
    def push(self, signal: Signal) -> None:  # pragma: no cover - 协议
        ...


class ListSink:
    def __init__(self) -> None:
        self.signals: List[Signal] = []

    def push(self, signal: Signal) -> None:
        self.signals.append(signal)


def bars_from_rows(rows: Iterable[dict], symbol: str = "", freq: str = "1m") -> List[Bar]:
    out: List[Bar] = []
    for i, row in enumerate(rows):
        out.append(
            Bar(
                dt=row["dt"] if isinstance(row["dt"], datetime) else parse_dt(str(row["dt"])),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume", 0.0)),
                symbol=row.get("symbol", symbol),
                freq=row.get("freq", freq),
                index=i,
            )
        )
    return out
