"""第 1 层：包含处理。

规格要点（见 docs/口径对应说明.md §1）：
- 前提：两相邻K线价格区间"完全重叠"（一根完全包含另一根）才构成包含关系；
- 方向：k1 为关键参照物（k1 与 k2 必不存在完整包含），比较 k2.high 与 k1.high；
- 方向判定不得使用笔；
- 只保留 high/low（high 取 max、low 取 min），量/开/收/MACD 不合并；
- 连续包含：sequential（逐一合并，默认）与 group（整组一次处理）两种等价实现。

本模块同时提供流式（InclusionProcessor）与全量（process_inclusion_batch）两条实现，
二者编码同一套规则但代码路径独立，用于增量/全量等价性测试。
"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .config import ChanConfig
from .types import Bar, MergedBar


def is_contained(a_high: float, a_low: float, b_high: float, b_low: float) -> bool:
    """两根K线是否构成"完全重叠"的包含关系（互相完全覆盖其中一方）。"""
    return (a_high >= b_high and a_low <= b_low) or (b_high >= a_high and b_low <= a_low)


def _pick(a_val: float, a_src: int, b_val: float, b_src: int, higher: bool) -> Tuple[float, int]:
    """在 a、b 之间取更高/更低者；相等时按规格取 b（即 k3）的值与来源。"""
    if higher:
        if a_val > b_val:
            return a_val, a_src
        return b_val, b_src
    if a_val < b_val:
        return a_val, a_src
    return b_val, b_src


def resolve_direction(
    k1: Optional[MergedBar],
    k2: MergedBar,
    k3_high: float,
    k3_low: float,
    cfg: ChanConfig,
) -> str:
    """按规格判定包含处理方向。

    k1 为空表示序列开头、尚无参照物 -> 用 first_bar_direction（规格未覆盖，显式配置）。
    k1.high == k2.high 时规格未给出方向，退化为比较低点（在文档中标注为未覆盖边界）。
    """
    if k1 is None:
        return cfg.first_bar_direction
    if k2.high > k1.high:
        return "up"
    if k2.high < k1.high:
        return "down"
    # 高点一致：规格只规定"取 k3 的高点"，未规定方向 -> 用低点比较
    if k2.low < k1.low:
        return "up"
    if k2.low > k1.low:
        return "down"
    # 高低点都一致：仍无法判定，退化为比较 k3 与 k2
    return "up" if k3_high >= k2.high else "down"


def merge_into(target: MergedBar, bar: Bar, direction: str) -> None:
    """把原始K线 bar 合并进 target（只动 high/low 与溯源信息）。"""
    if direction == "up":
        target.high, target.high_src = _pick(target.high, target.high_src, bar.high, bar.index, True)
        target.low, target.low_src = _pick(target.low, target.low_src, bar.low, bar.index, True)
    else:
        target.high, target.high_src = _pick(target.high, target.high_src, bar.high, bar.index, False)
        target.low, target.low_src = _pick(target.low, target.low_src, bar.low, bar.index, False)
    target.src_end = bar.index
    target.dt = bar.dt
    target.group_size += 1
    target.direction = direction


def new_merged(bar: Bar, index: int) -> MergedBar:
    return MergedBar(
        index=index,
        high=bar.high,
        low=bar.low,
        dt=bar.dt,
        src_start=bar.index,
        src_end=bar.index,
        high_src=bar.index,
        low_src=bar.index,
        direction="none",
        sealed_at=None,
        group_size=1,
    )


class InclusionProcessor:
    """流式包含处理。"""

    def __init__(self, cfg: ChanConfig):
        self.cfg = cfg
        self.merged: List[MergedBar] = []
        self._group_dir: Optional[str] = None
        self._group_anchor: Optional[Tuple[float, float]] = None

    def feed(self, bar: Bar) -> Optional[MergedBar]:
        """喂入一根原始K线；若因此"封存"了上一根合并K线，返回该合并K线。"""
        if not self.merged:
            self.merged.append(new_merged(bar, 0))
            return None

        last = self.merged[-1]
        if self.cfg.inclusion_mode == "group" and self._group_anchor is not None:
            # group 模式：包含关系只与"组内首根"判断，方向沿用 k1 确定的方向
            contained = is_contained(self._group_anchor[0], self._group_anchor[1], bar.high, bar.low)
        else:
            contained = is_contained(last.high, last.low, bar.high, bar.low)

        if not contained:
            last.sealed_at = bar.index
            self._group_dir = None
            self._group_anchor = None
            self.merged.append(new_merged(bar, len(self.merged)))
            return last

        k1 = self.merged[-2] if len(self.merged) >= 2 else None
        if self._group_dir is None:
            self._group_dir = resolve_direction(k1, last, bar.high, bar.low, self.cfg)
            self._group_anchor = (last.high, last.low)
        merge_into(last, bar, self._group_dir)
        return None


def process_inclusion_batch(bars: Sequence[Bar], cfg: ChanConfig) -> List[MergedBar]:
    """全量包含处理（独立实现，用于与流式结果做等价性校验）。"""
    merged: List[MergedBar] = []
    i = 0
    n = len(bars)
    while i < n:
        cur = new_merged(bars[i], len(merged))
        group_dir: Optional[str] = None
        anchor_high, anchor_low = bars[i].high, bars[i].low
        j = i + 1
        while j < n:
            b = bars[j]
            if cfg.inclusion_mode == "group":
                test = is_contained(anchor_high, anchor_low, b.high, b.low)
            else:
                test = is_contained(cur.high, cur.low, b.high, b.low)
            if not test:
                break
            k1 = merged[-1] if merged else None
            if group_dir is None:
                group_dir = resolve_direction(k1, cur, b.high, b.low, cfg)
            merge_into(cur, b, group_dir)
            j += 1
        if j < n:
            cur.sealed_at = bars[j].index
        merged.append(cur)
        i = j
    return merged
