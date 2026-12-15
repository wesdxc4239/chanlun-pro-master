"""v8.1 力度内核（按审计清单 2026-11-30 修正）。

R = 0.5625*r_amp + 0.4375*r_slope
- 原 0.45/0.35/0.20 中位置项 r_ctr 与 r_amp 共线且量纲无界，已退出 R（P0-1）；
  0.5625/0.4375 为原 0.45:0.35 的归一化，保持幅度/速度的相对权重。
- r_ctr 仅作诊断与门控证据输出，不参与合成。
- T = end_bar - start_bar（不 +1，退化时下限 1）
- r_amp = amp_c / amp_b
- r_slope = (amp_c / T_c) / (amp_b / T_b)
- 共线禁令：r_slope ≡ r_amp * (T_b / T_c)，不得再加入独立耗时项。
- 每个分量与 R 对外 round(...,4)；内部判定一律用未取整值（P2-4）。
- both_weaker 用未取整的 r_amp/r_slope 判 <1。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

EPS = 0.05
W_AMP, W_SLOPE = 0.5625, 0.4375
W_CTR = 0.20              # 仅保留作对照/文档，不进入 R
MAX_COMPONENT = 3.0       # 进入 R 的分量期望区间上界（超出只记诊断，不放大）
DEGEN_AMP = 1e-9


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """同时兼容 dataclass 对象与 dict（参考实现用 dict）。"""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _dir(obj: Any) -> Optional[str]:
    return _get(obj, "direction", _get(obj, "dir"))


def _t(obj: Any) -> int:
    return max(int(_get(obj, "end_bar")) - int(_get(obj, "start_bar")), 1)


def _amp(obj: Any) -> float:
    return abs(float(_get(obj, "end_px")) - float(_get(obj, "start_px")))


@dataclass
class SegmentView:
    idx: int
    direction: str
    start_bar: int
    end_bar: int
    start_px: float
    end_px: float
    high: float
    low: float
    complete: bool = False
    granularity: str = "G1"
    level: str = "L1"

    @property
    def amp(self) -> float:
        return abs(self.end_px - self.start_px)

    @property
    def bars(self) -> int:
        return max(0, self.end_bar - self.start_bar + 1)

    def to_dict(self) -> Dict[str, Any]:
        return {"idx": self.idx, "dir": self.direction,
                "start_bar": self.start_bar, "end_bar": self.end_bar,
                "start_px": round(self.start_px, 6), "end_px": round(self.end_px, 6),
                "high": round(self.high, 6), "low": round(self.low, 6),
                "complete": self.complete}


@dataclass
class ForceResult:
    R: float
    r_amp: float
    r_slope: float
    r_ctr: float
    progress: float = 0.0
    pen_b: float = 0.0
    pen_c: float = 0.0
    amp_b: float = 0.0
    amp_c: float = 0.0
    T_b: int = 0
    T_c: int = 0
    both_weaker: bool = False
    degenerate: bool = False
    bounded: bool = True
    r_amp_raw: float = 0.0
    r_slope_raw: float = 0.0
    R_raw: float = 0.0
    notes: List[str] = field(default_factory=list)

    @property
    def r_speed(self) -> float:
        """v7 旧属性名，映射到 v8 的 r_slope。"""
        return self.r_slope

    def to_dict(self) -> Dict[str, Any]:
        return {"R": self.R, "r_amp": self.r_amp, "r_slope": self.r_slope,
                "r_speed": self.r_slope, "r_ctr": self.r_ctr,
                "progress": round(self.progress, 6),
                "pen_b": round(self.pen_b, 6), "pen_c": round(self.pen_c, 6),
                "amp_b": round(self.amp_b, 6), "amp_c": round(self.amp_c, 6),
                "T_b": self.T_b, "T_c": self.T_c,
                "both_weaker": self.both_weaker,
                "degenerate": self.degenerate, "bounded": self.bounded,
                "notes": list(self.notes)}


def ctr_pen(high: float, low: float, zg: float, zd: float,
            direction: Optional[str] = None) -> float:
    """中枢穿透度（P2-3：按走势方向选边）。

    向上段只看 high 越过 ZG，向下段只看 low 跌破 ZD；方向未知时保留
    「先上后下」的旧回退口径。
    """
    band = zg - zd
    if band <= 0:
        return 0.0
    if direction == "up":
        return (high - zg) / band if high > zg else 0.0
    if direction == "down":
        return (zd - low) / band if low < zd else 0.0
    if high > zg:
        return (high - zg) / band
    if low < zd:
        return (zd - low) / band
    return 0.0


def compute_force(seg_c: Any, seg_b: Any, center: Any = None) -> ForceResult:
    """计算 C 段相对 B 段的力度比；seg/center 可为 dataclass 或 dict。"""
    notes: List[str] = []
    T_c, T_b = _t(seg_c), _t(seg_b)
    amp_c, amp_b = _amp(seg_c), _amp(seg_b)
    degenerate = False

    if amp_b <= DEGEN_AMP:
        r_amp = r_slope = 1.0
        degenerate = True
        notes.append("DEGENERATE:amp_b")
    else:
        r_amp = amp_c / amp_b
        r_slope = (amp_c / T_c) / (amp_b / T_b)
        scale = max(1.0, abs(r_slope))
        if abs(r_slope - r_amp * T_b / T_c) > 1e-9 * scale:
            raise AssertionError("r_slope 与 r_amp*T_b/T_c 不恒等")

    zg = float(_get(center, "zg", 0.0) or 0.0)
    zd = float(_get(center, "zd", 0.0) or 0.0)
    high_b = float(_get(seg_b, "high"))
    low_b = float(_get(seg_b, "low"))
    high_c = float(_get(seg_c, "high"))
    low_c = float(_get(seg_c, "low"))
    pen_b = ctr_pen(high_b, low_b, zg, zd, _dir(seg_b))
    pen_c = ctr_pen(high_c, low_c, zg, zd, _dir(seg_c))
    r_ctr = (1.0 + pen_c) / (1.0 + pen_b) if (1.0 + pen_b) > 0 else 1.0

    R = W_AMP * r_amp + W_SLOPE * r_slope
    bounded = (math.isfinite(r_amp) and math.isfinite(r_slope)
               and 0.0 <= r_amp <= MAX_COMPONENT
               and 0.0 <= r_slope <= MAX_COMPONENT)
    if not bounded:
        notes.append("OUT_OF_RANGE")
    both_weaker = (r_amp < 1.0 and r_slope < 1.0)
    return ForceResult(
        R=round(R, 4), r_amp=round(r_amp, 4), r_slope=round(r_slope, 4),
        r_ctr=round(r_ctr, 4),
        progress=(T_c / T_b) if T_b > 0 else 0.0,
        pen_b=pen_b, pen_c=pen_c, amp_b=amp_b, amp_c=amp_c,
        T_b=T_b, T_c=T_c, both_weaker=both_weaker,
        degenerate=degenerate, bounded=bounded,
        r_amp_raw=r_amp, r_slope_raw=r_slope, R_raw=R,
        notes=notes)


def weak(f: ForceResult) -> bool:
    """背驰弱判：双分量同时走弱且综合力度显著低于 1（5% 容差，未取整值）。"""
    return f.both_weaker and f.R_raw < 1.0 - EPS


class Verdict(str):
    """状态名（可直接与字符串比较），同时可按 v7 习惯取 stage/allowed/judge。"""

    def __new__(cls, state: str, judge: str, allowed: List[str]):
        obj = str.__new__(cls, state)
        obj.state = state
        obj.judge = judge
        obj.allowed = allowed
        return obj

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __getitem__(self, key: str) -> Any:
        if key in ("stage", "state"):
            return self.state
        if key == "judge":
            return self.judge
        if key == "allowed":
            return self.allowed
        raise KeyError(key)


def _verdict(state: str, judge: str) -> Verdict:
    return Verdict(state, judge,
                   [state] if state in ("WEAKENING", "FALSIFIED", "SPEED_DECAY") else [])


def classify(f: ForceResult, progress: Optional[float] = None,
             gated: bool = True, mature: bool = True) -> Verdict:
    """v8.1 分档判据。

    - gated：是否已离开中枢（越过 ZG/ZD）。
    - mature：C 段是否已长出 G2 笔中枢（结构成熟度，取代 progress 开关）。
    - 证伪：r_amp>=1 且 r_slope>=1（累计幅度与速度都不衰减）。
    - progress 仅保留为诊断，不再作为判定开关。
    """
    if not gated:
        return _verdict("IN_CENTER", "NOT_LEFT_CENTER")
    if f.degenerate:
        return _verdict("NO_COMPARE", "DEGENERATE_AMP_B")
    if not mature:
        return _verdict("C_SEG_INCOMPLETE", "NO_SUBLEVEL_CENTER")
    # C 段长度/幅度保护（P0-2）：不足 3 根或没有实际位移时不得判弱
    if f.T_c < 3 or f.amp_c <= DEGEN_AMP:
        return _verdict("C_SEG_INCOMPLETE", "C_SEG_TOO_SHORT_OR_FLAT")
    if f.r_amp_raw >= 1.0 and f.r_slope_raw >= 1.0:
        return _verdict("FALSIFIED", "r_amp>=1 & r_slope>=1")
    if weak(f):
        return _verdict("WEAKENING", "R<0.95 & r_amp<1 & r_slope<1")
    if f.r_slope_raw < 1.0 - EPS:
        return _verdict("SPEED_DECAY", "r_slope<0.95")
    return _verdict("NEUTRAL", "not weak / not falsified")
