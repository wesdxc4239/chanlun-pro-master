"""§6 力度内核（v6.0，几何主判 + MACD 辅判）。

严格按 v6.0 §6 实现，四个分量一律"后段 / 前段"：
  r_amp   = |P1−P0|_c / |P1−P0|_b
  r_slope = (|P1−P0|_c / T_c) / (|P1−P0|_b / T_b)
  r_time  = T_b / T_c                       ← 取倒数（后段耗时更长 → 弱）
  r_ctr   = (1 + pen_c) / (1 + pen_b)
            pen(up) = max(0, H − ZG) / (ZG − ZD)
            pen(down) = max(0, ZD − L) / (ZG − ZD)
  R = (0.35·r_amp + 0.30·r_slope + 0.20·r_time + 0.25·r_ctr) / 1.10   ← 必须归一化

判据（§6.2）：R < 1−eps → WEAKENING（衰竭候选）；0.95 ≤ R < 1 → NEUTRAL（不发事件）；
            R ≥ 1 → STRENGTHENING（背驰不成立）。
「唯一生效」权重/边界见 §1/§6.1，w 和 1.10，不归一会系统性放大 R 约 10%（反幻想 20）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from .contract import Center, Element, Params, element_seg_input


class MacdSeries:
    """原始 K 线序列上的 MACD（不做包含合并；指标永远用原始 Bar，v6.0 §6.4.2）。"""

    def __init__(self, bars, fast: int, slow: int, signal: int):
        self.fast, self.slow, self.signal = fast, slow, signal
        self.dif = []
        self.dea = []
        self.hist = []
        ef = es = dea = None
        af, asig, ag = 2.0 / (fast + 1), 2.0 / (slow + 1), 2.0 / (signal + 1)
        for b in bars:
            price = b.close
            if ef is None:
                ef = es = price
                dea = 0.0
                self.dif.append(0.0)
                self.dea.append(0.0)
                self.hist.append(0.0)
                continue
            ef += af * (price - ef)
            es += asig * (price - es)
            d = ef - es
            dea += ag * (d - dea)
            self.dif.append(d)
            self.dea.append(dea)
            self.hist.append(2.0 * (d - dea))

    def __len__(self) -> int:
        return len(self.hist)

    def area(self, i0: int, i1: int, direction: str) -> float:
        """同色柱面积：上涨累加 hist>0，下跌累加 |hist<0|；反向柱不计入也不抵扣（§6.4.2）。"""
        lo, hi = sorted((max(0, int(i0)), min(len(self.hist) - 1, int(i1))))
        if hi < lo:
            return 0.0
        seg = self.hist[lo:hi + 1]
        if direction == "up":
            return float(sum(x for x in seg if x > 0))
        return float(-sum(x for x in seg if x < 0))

    def decelerating(self, i0: int, i1: int, direction: str) -> bool:
        """柱高减速：最近同向柱高的一阶差分连续 2 次 ≤ 0（§6.4.3 外推前提）。"""
        lo, hi = sorted((max(0, int(i0)), min(len(self.hist) - 1, int(i1))))
        vals = [abs(x) for x in self.hist[lo:hi + 1]
                if (x > 0 if direction == "up" else x < 0)]
        if len(vals) < 3:
            return False
        d1 = vals[-1] - vals[-2]
        d2 = vals[-2] - vals[-3]
        return d1 <= 0 and d2 <= 0


def build_macd_map(bars, params: Params) -> Dict[str, MacdSeries]:
    """每个结构级别一套参数（同对同档；参数只作力度标尺，§6.4.4）。"""
    out: Dict[str, MacdSeries] = {}
    for lv in ("L0", "L1", "L2", "L3"):
        f, s, g = params.macd_params(lv)
        out[lv] = MacdSeries(bars, f, s, g)
    return out


@dataclass
class Force:
    R: Optional[float]
    r_amp: Optional[float]
    r_slope: Optional[float]
    r_time: Optional[float]
    r_ctr: Optional[float]
    force_state: str                       # WEAKENING / NEUTRAL / STRENGTHENING / INSUFFICIENT / INVALID
    seg_c: Dict[str, Any]
    seg_b: Dict[str, Any]
    center: Optional[Dict[str, Any]]
    macd: Dict[str, Any]
    conflict: bool = False
    notes: List[str] = field(default_factory=list)

    def weak(self, eps: float) -> bool:
        return self.R is not None and self.R < 1.0 - eps

    def to_dict(self) -> Dict[str, Any]:
        r = (lambda x: None if x is None else round(x, 6))
        return {
            "r_amp": r(self.r_amp), "r_slope": r(self.r_slope),
            "r_time": r(self.r_time), "r_ctr": r(self.r_ctr), "R": r(self.R),
            "force_state": self.force_state,
            "seg_c": self.seg_c, "seg_b": self.seg_b, "center": self.center,
            "macd": self.macd, "conflict": self.conflict, "notes": list(self.notes),
        }


def classify_force_state(R: Optional[float], eps: float) -> str:
    """§6.2：R<1−eps→WEAKENING；[1−eps,1)→NEUTRAL；R≥1→STRENGTHENING。"""
    if R is None:
        return "INSUFFICIENT"
    if R < 1.0 - eps:
        return "WEAKENING"
    if R < 1.0:
        return "NEUTRAL"
    return "STRENGTHENING"


def _penetration(seg: Element, center: Optional[Center]) -> float:
    if center is None:
        return 0.0
    band = center.zg - center.zd
    if band <= 0:
        return 0.0
    if seg.direction == "up":
        return max(0.0, seg.high - center.zg) / band
    return max(0.0, center.zd - seg.low) / band


def _macd_block(seg_c: Element, seg_b: Element, macd: Optional[MacdSeries],
                params: Params, level: str, incomplete_c: bool) -> Dict[str, Any]:
    f, s, g = params.macd_params(level)
    block: Dict[str, Any] = {
        "param_tier": level, "params": [f, s, g],
        "area_bc": None, "area_cmp": None, "area_ratio": None,
        "available": False, "extrapolated": False,
        "area_range_bc": [seg_c.start_bar, seg_c.end_bar],
    }
    if macd is None or len(macd) == 0:
        block["note"] = "MACD_UNAVAILABLE"
        return block
    need = params.MACD_WARMUP_MULT * s
    tc = int(seg_c.bar_count)
    tb = int(seg_b.bar_count)
    if tc < need or tb < need:
        block["note"] = "MACD_INSUFFICIENT_DATA"
        return block
    area_c = macd.area(seg_c.start_bar, seg_c.end_bar, seg_c.direction)
    area_b = macd.area(seg_b.start_bar, seg_b.end_bar, seg_b.direction)
    extrapolated = False
    if incomplete_c and params.MACD_EXTRAPOLATE > 1.0:
        if macd.decelerating(seg_c.start_bar, seg_c.end_bar, seg_c.direction):
            area_c *= params.MACD_EXTRAPOLATE
            extrapolated = True
    block.update({
        "area_bc": round(area_c, 6), "area_cmp": round(area_b, 6),
        "available": True, "extrapolated": extrapolated,
    })
    if area_b > 0:
        block["area_ratio"] = round(area_c / area_b, 6)
    else:
        block["note"] = "AREA_CMP_ZERO"
    return block


def compute_force(seg_c: Element, seg_b: Element, center: Optional[Center],
                  macd: Optional[MacdSeries], params: Params, level: str,
                  incomplete_c: bool = False) -> Force:
    """计算比较对（后段 seg_c vs 前段 seg_b）的几何四项与 MACD 印证。"""
    notes: List[str] = []
    seg_c_in = element_seg_input(seg_c)
    seg_b_in = element_seg_input(seg_b)
    center_d = None
    if center is not None:
        center_d = {"idx": center.idx, "zg": round(center.zg, 4), "zd": round(center.zd, 4),
                    "gg": round(center.gg, 4), "dd": round(center.dd, 4),
                    "closed": center.closed}
    macd_block = _macd_block(seg_c, seg_b, macd, params, level, incomplete_c)

    tc = int(seg_c.bar_count)
    tb = int(seg_b.bar_count)
    if tc < params.MIN_BARS_FOR_FORCE or tb < params.MIN_BARS_FOR_FORCE:
        notes.append(f"INSUFFICIENT(T_c={tc},T_b={tb}<min_bars_for_force)")
        return Force(None, None, None, None, None, "INSUFFICIENT",
                     seg_c_in, seg_b_in, center_d, macd_block, False, notes)

    amp_c = abs(seg_c.end_price - seg_c.start_price)
    amp_b = abs(seg_b.end_price - seg_b.start_price)

    # 幅度比
    if amp_b > 0:
        r_amp = amp_c / amp_b
    else:
        r_amp = 1.0
        notes.append("ZERO_DENOM:amp")

    # 斜率比
    vel_c, vel_b = amp_c / tc, amp_b / tb
    if vel_b > 0:
        r_slope = vel_c / vel_b
    else:
        r_slope = 1.0
        notes.append("ZERO_DENOM:slope")

    # 耗时比（取倒数，v6.0 §6.1）
    r_time = tb / tc

    # 中枢位置修正：(1+pen_c)/(1+pen_b)
    pen_c = _penetration(seg_c, center)
    pen_b = _penetration(seg_b, center)
    r_ctr = (1.0 + pen_c) / (1.0 + pen_b)

    w = params.weights
    R = (w[0] * r_amp + w[1] * r_slope + w[2] * r_time + w[3] * r_ctr) / params.weight_sum

    if any(math.isnan(x) or math.isinf(x) for x in (r_amp, r_slope, r_time, r_ctr, R)):
        notes.append("FORCE_INVALID: NaN/Inf")
        return Force(None, None, None, None, None, "INVALID",
                     seg_c_in, seg_b_in, center_d, macd_block, False, notes)

    state = classify_force_state(R, params.EPS)

    ratio = macd_block.get("area_ratio")
    conflict = False
    if ratio is not None:
        conflict = (R < 1.0 - params.EPS) != (ratio < 1.0)
        if conflict:
            notes.append("CONFLICT_WARNING: 几何与 MACD 方向不一致，以几何为准（§2.5）")

    return Force(R, r_amp, r_slope, r_time, r_ctr, state,
                 seg_c_in, seg_b_in, center_d, macd_block, conflict, notes)
