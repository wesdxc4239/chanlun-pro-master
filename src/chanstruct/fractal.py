"""第 2 层：K线顶底分型（在无包含关系的合并K线上判定）。

规格要点（§2）：
- 顶分型：中间K线高点最高 **且** 低点也最高；底分型对称；
- 相邻顶底分型不允许共用K线（中心间隔 >= fractal_min_gap，默认 3）。

注意：分型只有在"右邻合并K线被后续K线封存"后才算成立——这是 born_at/confirmed_at 的
物理含义，也是实盘延迟的来源之一。
"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .config import ChanConfig
from .types import Bar, Fractal, MergedBar


def _make_fractal(
    merged: Sequence[MergedBar], bars: Sequence[Bar], i: int, kind: str, cfg: ChanConfig
) -> Fractal:
    b = merged[i]
    if kind == "top":
        price, extreme_src = b.high, b.high_src
    else:
        price, extreme_src = b.low, b.low_src
    left, right = merged[i - 1], merged[i + 1]
    confirmed_at = right.sealed_at
    born_at = right.src_end
    return Fractal(
        kind=kind,
        m_idx=i,
        dt=b.dt,
        src_idx=b.src_end,
        src_start=b.src_start,
        price=price,
        extreme_src=extreme_src,
        extreme_dt=bars[extreme_src].dt,
        bar_indices=[left.src_start, left.src_end, b.src_start, b.src_end, right.src_start, right.src_end],
        born_at=born_at,
        confirmed_at=confirmed_at,
        tentative=confirmed_at is None,
        evidence={
            "merged": [i - 1, i, i + 1],
            "highs": [left.high, b.high, right.high],
            "lows": [left.low, b.low, right.low],
            "rule": "top: mid.high 最高且 mid.low 最高" if kind == "top" else "bottom: mid.low 最低且 mid.high 最低",
            "src_bars": [left.src_start, right.src_end],
            "extreme_src": extreme_src,
            "config_hash": cfg.hash,
        },
    )


def _classify(merged: Sequence[MergedBar], i: int) -> Optional[str]:
    b0, b1, b2 = merged[i - 1], merged[i], merged[i + 1]
    if b1.high > b0.high and b1.high > b2.high and b1.low > b0.low and b1.low > b2.low:
        return "top"
    if b1.low < b0.low and b1.low < b2.low and b1.high < b0.high and b1.high < b2.high:
        return "bottom"
    return None


def judge(prev: Optional[Fractal], prev2: Optional[Fractal], cur: Fractal, cfg: ChanConfig) -> str:
    """分型序列的受理裁定。

    - "append"：反向分型一律受理。相邻顶底是否共用K线交给笔层判断：成笔本身要求端点之间
      有足够的间隔K线，共用一个位置的分型自然成不了笔，无需在这里删除；
    - "replace"：与上一个同向且更极端，用更极端者顶替（同向分型之间不该出现两个端点）；
    - "drop"：同向但不够极端。
    """
    if prev is None:
        return "append"
    if cur.kind == prev.kind:
        better = cur.price > prev.price if cur.kind == "top" else cur.price < prev.price
        if not better:
            return "drop"
        cur.evidence["superseded"] = list(prev.evidence.get("superseded") or []) + [prev]
        return "replace"
    return "append"


def accepts(prev: Optional[Fractal], cur: Fractal, cfg: ChanConfig) -> bool:
    """兼容旧接口：只要不是丢弃就算受理。"""
    return judge(prev, None, cur, cfg) != "drop"


class FractalDetector:
    """流式分型识别：只在合并K线被封存时判定它左边一根。"""

    def __init__(self, cfg: ChanConfig, bars: Sequence[Bar]):
        self.cfg = cfg
        self.bars = bars
        self.fractals: List[Fractal] = []

    def check(self, merged: Sequence[MergedBar], sealed_idx: int) -> List[Fractal]:
        """sealed_idx 刚被封存；判定 i = sealed_idx-1 是否为分型（其右邻已封存）。"""
        out: List[Fractal] = []
        i = sealed_idx - 1
        if i < 1 or i + 1 >= len(merged):
            return out
        if merged[i + 1].sealed_at is None:
            return out
        kind = _classify(merged, i)
        if kind is None:
            return out
        fx = _make_fractal(merged, self.bars, i, kind, self.cfg)
        prev = self.fractals[-1] if self.fractals else None
        prev2 = self.fractals[-2] if len(self.fractals) >= 2 else None
        verdict = judge(prev, prev2, fx, self.cfg)
        if verdict == "append":
            self.fractals.append(fx)
            out.append(fx)
        elif verdict == "replace":
            self.fractals[-1] = fx
            out.append(fx)
        return out


def detect_fractals(merged: Sequence[MergedBar], bars: Sequence[Bar], cfg: ChanConfig) -> List[Fractal]:
    """全量分型识别（独立实现）。"""
    out: List[Fractal] = []
    for i in range(1, len(merged) - 1):
        right = merged[i + 1]
        if right.sealed_at is None:
            continue
        kind = _classify(merged, i)
        if kind is None:
            continue
        fx = _make_fractal(merged, bars, i, kind, cfg)
        prev = out[-1] if out else None
        prev2 = out[-2] if len(out) >= 2 else None
        verdict = judge(prev, prev2, fx, cfg)
        if verdict == "append":
            out.append(fx)
        elif verdict == "replace":
            out[-1] = fx
    return out
