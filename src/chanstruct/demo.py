"""构造数据：等价复现规格里的上证指数日线笔实例。

规格原文（§3）：
"上证指数日线，2026-06-23 起下跌笔，期间 2026-06-30 只是暂定结构、低点在 2026-06-29，
未形成反向笔，故底顺延至 2026-07-21 的底分型，再顺延至 2026-07-31；2026-08-18 上涨笔
成立后可标准化回溯至 2026-07-20。随后 07-20 至 08-18 上涨笔、08-18 至 08-25 下跌笔、
08-25 至 09-01 上涨笔、09-01 至 09-16 下跌笔、09-16 至 09-22 上涨笔、09-22 至 10-23 下跌笔。"

本例用构造日线数据复现上述端点序列：
- 06-25/06-26、07-23/07-24 为包含对：用于压短合并K线根数，使相应的分型不构成笔；
- 06-29/06-30 为包含对：底分型中心在 06-30、实际低点在 06-29（对应"暂定结构、低点在06-29"）；
- 07-20/07-21 为包含对：底分型中心在 07-21、实际低点在 07-20（对应"标准化回溯至 07-20"）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Dict, List, Tuple

from .types import Bar

SYMBOL = "SH000001"

# (日期, 中心价)
ANCHORS: List[Tuple[str, float]] = [
    ("2026-06-10", 3300.0),
    ("2026-06-23", 3400.0),
    ("2026-06-29", 3290.0),
    ("2026-07-03", 3350.0),
    ("2026-07-20", 3228.0),
    ("2026-07-27", 3275.0),
    ("2026-07-31", 3180.0),
    ("2026-08-18", 3450.0),
    ("2026-08-25", 3350.0),
    ("2026-09-01", 3420.0),
    ("2026-09-16", 3200.0),
    ("2026-09-22", 3300.0),
    ("2026-10-23", 3050.0),
    ("2026-10-30", 3120.0),
    ("2026-11-10", 3200.0),
    ("2026-11-20", 3130.0),
]

# 手工指定的 (high, low)：制造包含关系
OVERRIDES: Dict[str, Tuple[float, float]] = {
    "2026-06-25": (3316.0, 3308.0),
    "2026-06-26": (3312.0, 3310.0),
    "2026-06-29": (3296.0, 3282.0),
    "2026-06-30": (3292.0, 3286.0),
    "2026-07-20": (3230.0, 3226.0),
    "2026-07-21": (3229.0, 3227.0),
    "2026-07-23": (3252.0, 3244.0),
    "2026-07-24": (3250.0, 3246.0),
}

# C 表（2026-12-31 按 pen_mode 分档重定，写死字面量）：
# new 档 11 笔（含 07-21→07-27 等短促回抽），old 档 7 笔（06-23 底直接顺延到 07-31）。
EXPECTED_BI_POINTS = [
    ("2026-06-23", "2026-06-30"),
    ("2026-06-30", "2026-07-03"),
    ("2026-07-03", "2026-07-21"),
    ("2026-07-21", "2026-07-27"),
    ("2026-07-27", "2026-07-31"),
    ("2026-07-31", "2026-08-18"),
    ("2026-08-18", "2026-08-25"),
    ("2026-08-25", "2026-09-01"),
    ("2026-09-01", "2026-09-16"),
    ("2026-09-16", "2026-09-22"),
    ("2026-09-22", "2026-10-23"),
]

EXPECTED_STANDARDIZED_LOW_EXTREME = "2026-06-29"


def _to_date(s: str) -> date:
    y, m, d = (int(x) for x in s.split("-"))
    return date(y, m, d)


def business_days(a: date, b: date) -> List[date]:
    out: List[date] = []
    cur = a
    while cur <= b:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def build_demo_bars(symbol: str = SYMBOL) -> List[Bar]:
    anchors = [(_to_date(d), p) for d, p in ANCHORS]
    prices: Dict[date, float] = {}
    for (d0, p0), (d1, p1) in zip(anchors, anchors[1:]):
        days = business_days(d0, d1)
        n = max(1, len(days) - 1)
        for k, d in enumerate(days):
            prices[d] = p0 + (p1 - p0) * (k / n)
    # 锚点自身以锚点价为准
    for d, p in anchors:
        prices[d] = p

    bars: List[Bar] = []
    for i, d in enumerate(sorted(prices)):
        key = d.isoformat()
        if key in OVERRIDES:
            high, low = OVERRIDES[key]
        else:
            high, low = prices[d] + 2.0, prices[d] - 2.0
        mid = (high + low) / 2.0
        bars.append(
            Bar(
                dt=datetime(d.year, d.month, d.day),
                open=mid,
                high=high,
                low=low,
                close=mid,
                volume=1e6,
                symbol=symbol,
                freq="1d",
                index=i,
            )
        )
    return bars


WAVE_ANCHORS: List[float] = [
    1000, 1100, 1060, 1180, 1130, 1260, 1210, 1340, 1290, 1420, 1300, 1380,
    1250, 1330, 1200, 1290, 1150, 1240, 1100, 1180, 1050, 1120, 1000, 1080,
    960, 1050, 1010, 1120, 1060, 1180, 1120, 1250, 1180, 1230, 1130,
]


def build_wave_bars(bars_per_leg: int = 6, symbol: str = "DEMO-WAVE") -> List[Bar]:
    """合成震荡行情：用于线段层可视化（规格上证实例只有一段下跌，画不出多条线段）。

    锚点序列手工构造"上涨五笔 -> 下跌五笔 -> 再上涨"的大级别折返，
    每段 6 个交易日，保证笔与线段都能稳定成立。
    """
    bars: List[Bar] = []
    cur = date(2026, 1, 5)

    def push(price: float) -> None:
        nonlocal cur
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        bars.append(
            Bar(
                dt=datetime(cur.year, cur.month, cur.day),
                open=price,
                high=price + 3.0,
                low=price - 3.0,
                close=price,
                volume=1e6,
                symbol=symbol,
                freq="1d",
                index=len(bars),
            )
        )
        cur += timedelta(days=1)

    for p0, p1 in zip(WAVE_ANCHORS, WAVE_ANCHORS[1:]):
        for j in range(bars_per_leg):
            push(p0 + (p1 - p0) * j / bars_per_leg)
    push(WAVE_ANCHORS[-1])
    return bars
