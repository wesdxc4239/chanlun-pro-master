"""v8.2 高等级上下文：由 G1 链递归出 L2/L3 中枢，给 L1 背驰做上下文门。

原则：L1 背驰只是必要条件，能否引发大级别转折，要看 L2 是否处于背驰段：
- L2 处于背驰段：L1 反向背驰可升级为高等级信号；
- L1 背驰与 L2 主趋势同向：只是小级别回调，标注 MINOR_PULLBACK；
- L1 背驰逆 L2 主趋势：可视为高等级转折的一部分，标注 HIGH。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .chain import Move, build_centers_from_moves, moves_between
from .force import _dir, _get, weak
from .levelguard import compare_force


def _leg_at(bars: List[Any], lo: int, t: int, direction: str,
            start_px: float) -> Dict[str, Any]:
    hi = max((bars[i].h for i in range(lo, t + 1)), default=start_px)
    low = min((bars[i].l for i in range(lo, t + 1)), default=start_px)
    ext_px = hi if direction == "up" else low
    ext_t = max(range(lo, t + 1),
                key=lambda i: bars[i].h if direction == "up" else -bars[i].l) \
        if t >= lo else lo
    return {"start_bar": lo, "end_bar": ext_t,
            "start_px": start_px, "end_px": ext_px,
            "high": max(start_px, ext_px), "low": min(start_px, ext_px),
            "direction": direction, "complete": False}


def _state(centers: List[Any], moves: List[Any], bars: List[Any],
           t: int, tag: str) -> Dict[str, Any]:
    for k in range(len(moves) - 1, -1, -1):
        if k + 1 >= len(centers):
            continue
        A, B = moves[k], centers[k + 1]
        if _get(B, "open_bar") is None or int(_get(B, "open_bar")) > t:
            continue
        if int(_get(B, "end_bar")) > t:
            continue
        direction = _dir(A)
        leg = _leg_at(bars, int(_get(B, "end_bar")), t, direction,
                      float(_get(B, "end_px")))
        leg["granularity"] = tag
        leg["level"] = tag
        f = compare_force(leg, A, B, kind=f"{tag}_LEAVE_VS_ENTRY")
        left = ((float(_get(leg, "high")) > float(_get(B, "zg")))
                if direction == "up"
                else (float(_get(leg, "low")) < float(_get(B, "zd"))))
        if not left:
            state = f"{tag}_CENTER"
        elif weak(f):
            state = f"{tag}_BC_SEGMENT"
        else:
            if direction == "up":
                over = float(_get(leg, "high")) > float(_get(B, "gg"))
                main = over and float(_get(leg, "high")) > float(_get(A, "high"))
                state = f"{tag}_MAIN_UP" if main else (
                    f"{tag}_CONSOLIDATION_OUT" if over else f"{tag}_CENTER")
            else:
                over = float(_get(leg, "low")) < float(_get(B, "dd"))
                main = over and float(_get(leg, "low")) < float(_get(A, "low"))
                state = f"{tag}_MAIN_DOWN" if main else (
                    f"{tag}_CONSOLIDATION_OUT" if over else f"{tag}_CENTER")
        return {"state": state, "pair": f"{tag}:{centers[k].idx}-{B.idx}"
                                        f"#{direction}",
                "direction": direction, "centers": k + 2,
                "R": f.R, "progress": round(float(_get(leg, "end_bar"))
                                            - int(_get(B, "end_bar")), 2),
                "left": bool(left), "macd_ready": False}
    return {"state": f"{tag}_NO_DATA", "pair": None, "direction": None,
            "centers": 0, "R": None, "progress": None, "left": None,
            "macd_ready": False}


@dataclass
class HigherContext:
    l2: List[Any]
    m3: List[Move]
    l3: List[Any]
    m4: List[Move]
    bars: List[Any]

    def l2_at(self, t: int) -> Dict[str, Any]:
        return _state(self.l2, self.m3, self.bars, t, "L2")

    def l3_at(self, t: int) -> Dict[str, Any]:
        return _state(self.l3, self.m4, self.bars, t, "L3")

    def gate(self, t: int, direction: str) -> Dict[str, Any]:
        l2 = self.l2_at(t)
        l3 = self.l3_at(t)
        s = l2["state"]
        if s in ("L2_BC_SEGMENT", "L2_NO_DATA", "L2_CENTER"):
            level, note = "NEUTRAL", "L2 未进入可确认的背驰段"
        elif direction == "up" and s == "L2_MAIN_DOWN":
            level, note = "HIGH", "L2 主跌，L1 顶背驰可升级"
        elif direction == "down" and s == "L2_MAIN_UP":
            level, note = "HIGH", "L2 主升，L1 底背驰可升级"
        elif direction == "up" and s in ("L2_MAIN_UP", "L2_CONSOLIDATION_OUT"):
            level, note = "MINOR_PULLBACK", "L2 主升/盘整突破中，L1 顶背驰多为回调"
        elif direction == "down" and s == "L2_MAIN_DOWN":
            level, note = "MINOR_PULLBACK", "L2 主跌中，L1 底背驰多为反抽"
        else:
            level, note = "NEUTRAL", "L2 方向不明确"
        if s == "L2_BC_SEGMENT":
            level, note = "HIGH", "L2 已进入背驰段，L1 背驰可升级"
        return {"level": level, "note": note, "l2": l2, "l3": l3,
                "actionable": level == "HIGH"}

    def summary(self) -> Dict[str, Any]:
        return {"l2_centers": len(self.l2), "l3_centers": len(self.l3),
                "m3": len(self.m3), "m4": len(self.m4)}


def build_higher_context(chain: Any, structure: Any) -> HigherContext:
    l2 = build_centers_from_moves(chain.m2, min_seg=3, level="L2",
                                  granularity="L2", max_segments=9)
    for c in l2:
        c.open_bar = (chain.m2[c.seg_start + 2].conf_bar
                      if c.seg_start + 2 < len(chain.m2) else None)
    m3 = moves_between(l2, structure.bars)
    for i, m in enumerate(m3):
        m.conf_bar = l2[i + 1].open_bar if i + 1 < len(l2) else None
        m.granularity, m.level = "L2", "L2"
    l3 = build_centers_from_moves(m3, min_seg=3, level="L3",
                                  granularity="L3", max_segments=9)
    for c in l3:
        c.open_bar = (m3[c.seg_start + 2].conf_bar
                      if c.seg_start + 2 < len(m3) else None)
    m4 = moves_between(l3, structure.bars)
    for i, m in enumerate(m4):
        m.conf_bar = l3[i + 1].open_bar if i + 1 < len(l3) else None
        m.granularity, m.level = "L3", "L3"
    return HigherContext(l2=l2, m3=m3, l3=l3, m4=m4, bars=structure.bars)
