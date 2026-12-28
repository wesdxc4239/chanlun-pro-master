"""第 6 层后半：背驰（可替换打分器，趋势背驰与盘整背驰分别打分）。

结构前提（§6）：
- 背驰仅存于趋势走势类型中，无趋势不背驰；
- 趋势背驰：a + A + b + B + c，c 内部背驰且力度小于 b；
- 盘整背驰：a + A + b，b 内部背驰且力度小于 a；
- 类背驰：A(上) + B(下) + C(上)，C 弱于 A；
- 比较必须同级别（区间套由 levels.py 的递归接口保证；本层只做同级别比较）。

力度度量做成可替换打分器，返回"力度比"（当前段 / 参照段），< threshold 视为背驰。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .config import ChanConfig
from .macd import Macd
from .types import Pivot, Segment, Trend


@dataclass
class Divergence:
    kind: str                 # 'trend' | 'consolidation' | 'quasi'
    direction: str            # 'down' = 底背驰(看买点) | 'up' = 顶背驰(看卖点)
    level: str
    seg: int
    ref_seg: int
    score: float
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "direction": self.direction,
            "level": self.level,
            "seg": self.seg,
            "ref_seg": self.ref_seg,
            "score": self.score,
            "detail": self.detail,
        }


class BaseScorer:
    """力度打分器基类：返回 cur/ref 的加权力度比。"""

    weights: Dict[str, float] = {"amplitude": 0.4, "area": 0.4, "slope": 0.2}

    def metrics(self, seg: Segment, macd: Macd, bars: Optional[Sequence[Any]] = None) -> Dict[str, float]:
        s, e = seg.start.extreme_src, seg.end.extreme_src
        duration = max(1, abs(e - s) + 1)
        # A2：力度幅度一律用区间极值 range（原始K high/low），不用线段端点价 struct。
        amplitude = seg.amplitude
        if bars is not None:
            lo, hi = min(s, e), max(s, e)
            if 0 <= lo <= hi < len(bars):
                amplitude = max(bars[j].high for j in range(lo, hi + 1)) - \
                    min(bars[j].low for j in range(lo, hi + 1))
        return {
            "amplitude": amplitude,
            "duration": float(duration),
            "area": macd.abs_area(min(s, e), max(s, e)),
            "slope": amplitude / duration,
            "price_basis": "range",
        }

    def score(self, cur: Dict[str, float], ref: Dict[str, float]) -> float:
        total_w = 0.0
        acc = 0.0
        for key, w in self.weights.items():
            r = ref.get(key, 0.0)
            if r <= 0:
                continue
            acc += w * (cur.get(key, 0.0) / r)
            total_w += w
        if total_w == 0:
            return 1.0
        return acc / total_w


class DefaultScorer(BaseScorer):
    weights = {"amplitude": 0.4, "area": 0.4, "slope": 0.2}


class MacdAreaScorer(BaseScorer):
    weights = {"area": 1.0}


class LinearScorer(BaseScorer):
    weights = {"amplitude": 0.5, "duration": 0.5}


SCORERS = {"default": DefaultScorer, "macd_area": MacdAreaScorer, "linear": LinearScorer}


class DivergenceDetector:
    def __init__(self, cfg: ChanConfig, level: str = "1m"):
        self.cfg = cfg
        self.level = level
        self.scorer = SCORERS[cfg.divergence_scorer]()

    def detect(
        self,
        seg_idx: int,
        segments: Sequence[Segment],
        pivots: Sequence[Pivot],
        macd: Macd,
        bars: Optional[Sequence[Any]] = None,
    ) -> Optional[Divergence]:
        if seg_idx >= len(segments):
            return None
        seg = segments[seg_idx]
        kind, ref_idx = self._reference(seg_idx, segments, pivots)
        if ref_idx is None:
            return None
        ref = segments[ref_idx]
        if ref.direction != seg.direction:
            return None
        cur_m = self.scorer.metrics(seg, macd, bars)
        ref_m = self.scorer.metrics(ref, macd, bars)
        score = self.scorer.score(cur_m, ref_m)
        if score >= self.cfg.divergence_threshold:
            return None
        return Divergence(
            kind=kind,
            direction=seg.direction,
            level=self.level,
            seg=seg_idx,
            ref_seg=ref_idx,
            score=score,
            detail={
                "rule": {
                    "trend": "a+A+b+B+c，c 弱于 b（趋势背驰）",
                    "consolidation": "a+A+b，b 弱于 a（盘整背驰）",
                    "quasi": "A+B+C，C 弱于 A（类背驰）",
                }[kind],
                "scorer": self.cfg.divergence_scorer,
                "threshold": self.cfg.divergence_threshold,
                "cur_metrics": cur_m,
                "ref_metrics": ref_m,
                "structural": {
                    "pivots": [p.idx for p in pivots],
                    "seg_bars": [seg.start.extreme_src, seg.end.extreme_src],
                    "ref_bars": [ref.start.extreme_src, ref.end.extreme_src],
                },
                "config_hash": self.cfg.hash,
            },
        )

    def _reference(self, seg_idx: int, segments: Sequence[Segment], pivots: Sequence[Pivot]):
        """按 趋势背驰 -> 盘整背驰 -> 类背驰 的优先级确定参照段。"""
        prev_pivots = [p for p in pivots if p.seg_end < seg_idx]
        if prev_pivots:
            p_prev = prev_pivots[-1]
            # 趋势背驰：前一个同向中枢的离开段
            same_dir = [p for p in prev_pivots[:-1] if p.direction == p_prev.direction]
            if same_dir:
                p_prev2 = same_dir[-1]
                ref_idx = p_prev2.seg_end + 1
                if ref_idx < seg_idx and ref_idx < len(segments):
                    if segments[ref_idx].direction == segments[seg_idx].direction:
                        return "trend", ref_idx
            # 盘整背驰：进入段
            if p_prev.enter_seg is not None and p_prev.enter_seg < len(segments):
                if segments[p_prev.enter_seg].direction == segments[seg_idx].direction:
                    return "consolidation", p_prev.enter_seg
        # 类背驰：往前找同向的最近一段
        for j in range(seg_idx - 2, -1, -2):
            if segments[j].direction == segments[seg_idx].direction:
                return "quasi", j
        return "quasi", None
