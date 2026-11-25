"""缠论结构分析引擎（方言规格 v0.1）。

链路：1分钟K线 -> 包含处理 -> K线分型 -> 笔 -> 特征序列/缺口 -> 线段 -> 中枢
      -> 走势类型 -> 背驰 -> 买卖点
"""
from __future__ import annotations

from .bi import BiBuilder, build_bis, can_form
from .config import ChanConfig
from .demo import build_demo_bars
from .divergence import Divergence, DivergenceDetector
from .engine import ChanEngine, compute_layers_batch
from .feed import BarFeed, CsvBarFeed, ListSink, SignalSink
from .fractal import FractalDetector, detect_fractals
from .inclusion import InclusionProcessor, process_inclusion_batch
from .levels import LevelMapper, segment_to_bi
from .macd import Macd
from .pivot import PivotBuilder
from .rungs import RungBuilder
from .segment import SegmentBuilder
from .signals import SignalBuilder
from .snapshot import StructureSnapshot
from .trend import decompose
from .types import Bar, Bi, Endpoint, FeatureElement, Fractal, MergedBar, Pivot, Rung, Segment, Signal, Trend

__version__ = "0.1.0"

__all__ = [
    "ChanConfig",
    "ChanEngine",
    "StructureSnapshot",
    "Bar",
    "MergedBar",
    "Fractal",
    "Bi",
    "Segment",
    "Pivot",
    "Rung",
    "Trend",
    "Signal",
    "Endpoint",
    "FeatureElement",
    "Divergence",
    "DivergenceDetector",
    "BarFeed",
    "CsvBarFeed",
    "SignalSink",
    "ListSink",
    "InclusionProcessor",
    "process_inclusion_batch",
    "FractalDetector",
    "detect_fractals",
    "BiBuilder",
    "build_bis",
    "can_form",
    "SegmentBuilder",
    "PivotBuilder",
    "RungBuilder",
    "Macd",
    "decompose",
    "SignalBuilder",
    "LevelMapper",
    "segment_to_bi",
    "compute_layers_batch",
    "build_demo_bars",
]
