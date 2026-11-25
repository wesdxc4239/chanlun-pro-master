"""级别递归接口：1分钟线段 -> 高级别笔/走势的对象映射。

不使用K线重采样替代级别定义：高级别结构由低级别线段直接映射而来
（1分钟线段 = 高级别的一笔的原料）。
"""
from __future__ import annotations

from typing import List, Sequence

from .bi import Bi
from .config import ChanConfig
from .segment import SegmentBuilder


def segment_to_bi(seg, idx: int, cfg: ChanConfig) -> Bi:
    """把一段低级别线段映射为高级别的一笔。"""
    return Bi(
        idx=idx,
        direction=seg.direction,
        start=seg.start,
        end=seg.end,
        merged_span=seg.bi_count,
        raw_span=abs(seg.end.extreme_src - seg.start.extreme_src) + 1,
        rule=f"level:{cfg.level}",
        born_at=seg.born_at,
        confirmed_at=seg.confirmed_at,
        tentative=seg.tentative,
        evidence={
            "rule": "低级别线段 -> 高级别笔",
            "source_segment": seg.idx,
            "source_level": cfg.level,
            "config_hash": cfg.hash,
        },
    )


class LevelMapper:
    """把某一级别的线段映射成上一级别的笔，然后复用同一套笔->线段->中枢链路。"""

    def __init__(self, source_level: str, target_level: str, cfg: ChanConfig):
        self.source_level = source_level
        self.target_level = target_level
        self.cfg = cfg

    def promote(self, segments: Sequence) -> List[Bi]:
        return [segment_to_bi(s, i, self.cfg) for i, s in enumerate(segments)]

    def build_upper_segments(self, segments: Sequence):
        builder = SegmentBuilder(self.cfg, self.target_level)
        out = []
        for bi in self.promote(segments):
            out.extend(builder.feed(bi))
        return out, builder
