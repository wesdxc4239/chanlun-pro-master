"""§9.2 多级别联立 + §11 应对策略分层（v6.0）。

大级别定方向、小级别定时机（第25课·行55）：
- 大级别已进入背驰段 + 小级别背驰 → value_grade=HIGH（可能引发大级别转折）；
- 大级别主升/主跌或中段刚开始 / 无背驰强趋势 + 小级别背驰 → LOW（盘中调整，只短差）；
- 对应操作按 §11.2：背驰级别 ==/>/< 操作级别三情形，默认"不必要理睬"。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .contract import Params
from .detect import DivCase


@dataclass
class LevelBeacon:
    level: str
    period_label: str
    trend_state: str = "IDLE"
    div_type: str = "NONE"
    div_state: str = "IDLE"
    pair: Optional[Dict[str, Any]] = None
    force: Optional[Dict[str, Any]] = None
    class_points: List[str] = field(default_factory=list)
    direction: str = "NONE"
    interval: List[float] = field(default_factory=list)
    sublevel_ref: Optional[Dict[str, Any]] = None
    contraction_reached_min: bool = False
    key_level_broken: bool = False
    small2big_necessary: bool = False
    in_bc_seg: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return self.__dict__.copy()


def build_beacons(cases: List[DivCase], params: Params,
                  view_states: Dict[str, Dict[str, Any]]) -> Dict[str, LevelBeacon]:
    beacons: Dict[str, LevelBeacon] = {}
    for lv in ("L2", "L1", "L0"):
        beacons[lv] = LevelBeacon(level=lv, period_label=params.period_label(lv))

    # "当下"取每级**最近**的有效 case（同 bar 再按 CONFIRMED>CANDIDATE>FALSIFIED）
    rank = {"CONFIRMED": 3, "CANDIDATE": 2, "FALSIFIED": 1, "WATCH_BC_SEG": 0}
    best: Dict[str, DivCase] = {}
    for c in cases:
        if c.state not in ("CONFIRMED", "CANDIDATE", "FALSIFIED"):
            continue
        cur = best.get(c.level)
        if cur is None or (c.bar, rank.get(c.state, 0)) > (cur.bar, rank.get(cur.state, 0)):
            best[c.level] = c
    for lv, c in best.items():
        b = beacons[lv]
        b.div_type = c.div_type
        b.div_state = c.state
        b.direction = c.direction
        b.in_bc_seg = c.state in ("WATCH_BC_SEG", "CANDIDATE", "CONFIRMED")
        b.trend_state = view_states.get(lv, {}).get("trend_type", "IDLE")
        b.pair = c.pair
        b.force = c.force.to_dict()
        b.class_points = sorted({p["kind"] for p in c.points})
        if c.nested:
            b.contraction_reached_min = bool(c.nested.get("contraction_reached_min"))
            layers = c.nested.get("layers") or []
            if layers:
                b.sublevel_ref = {"last_layer": layers[-1]}
    # 小转大字段（若存在该 case）
    for c in cases:
        if c.div_type == "SMALL2BIG":
            b = beacons[c.level]
            b.small2big_necessary = bool(c.conditions.get("small2big_necessary"))
            b.key_level_broken = bool(c.conditions.get("key_level_broken"))
    return beacons


def multi_level_context(beacons: Dict[str, LevelBeacon], level: str,
                        params: Params) -> Dict[str, Any]:
    """§9.2：本级别背驰时，父级别是否也在背驰段 → value_grade。"""
    r = params.level_rank(level)
    parent = "L2" if r == 1 else ("L1" if r == 2 else None)
    parent_in_bc = bool(parent and beacons.get(parent) and beacons[parent].in_bc_seg)
    grade = "HIGH" if parent_in_bc else "LOW"
    return {"parent_level": parent, "parent_in_bc_seg": parent_in_bc, "value_grade": grade}


def action_for(level: str, direction: str, params: Params,
               parent_grade: str) -> Dict[str, Any]:
    """§11.2 三分支 + §9.2 value_grade 门槛。"""
    r, ro = params.level_rank(level), params.level_rank(params.operation_level)
    if r == ro:
        return {"action": "ACTION_FULL_EXIT" if direction == "up" else "ACTION_FULL_ENTER",
                "note": "背驰级别 == 操作级别：顶背驰直接全部卖出 / 底背驰全部买入（第44课·行224）"}
    if r < ro:
        return {"action": "ACTION_HOLD_WITH_WATCH",
                "optional": "ACTION_PARTIAL_EXIT",
                "note": ("背驰级别 < 操作级别：默认不必要理睬；也可部分出（第44课·行226/232）。"
                         "观察：回抽跌破最后中枢三买对应的次级别回试高点 → 再离开")}
    return {"action": "ABOVE_OPERATION_LEVEL",
            "note": "背驰级别 > 操作级别：正常存在，不可据此直接操作，仅作大方向参考（第43课·行187）"}
