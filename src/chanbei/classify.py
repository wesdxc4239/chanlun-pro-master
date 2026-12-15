"""v8.2 趋势/盘整分类器与趋势硬前提。

按用户 2026-12-04 的修订口径：
- 走势先分类再判背驰；未通过趋势前提的只走盘整背驰，不进趋势背驰比较。
- 走势段级（L1）：A、B 同级别 + 至少两个同级别中枢 + b<=c。
- 趋势/盘整分流：相邻中枢 A、B 的 GG/DD 无重叠且对 B 有三类买卖点 -> 趋势；
  无重叠但无三类点、或有重叠但有三类点 -> 盘整；单中枢盘整。
- 含三类买卖点的离开走势，先用 tc_internal_ratio 比较三类点前后两个同向走势，
  再与进入段、中枢内同向段比较。
- c 内次级别中枢数、c 创新高/新低仅作诊断证据，不再单独作为趋势一票否决。
- 中枢内线段数 >=9 触发升级标记（只对线段及以上有效；笔类中枢不升级）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .force import _dir, _get, _amp, weak
from .levelguard import compare_force, rank

UPGRADE_SEGMENTS = 9


def third_class_bar(bis: List[Any], center: Any,
                    direction: str, t: Optional[int] = None) -> Optional[int]:
    """相对 B 中枢的第三类买卖点确认时刻。

    向上：某笔 high 越过 ZG，随后反向笔 low 仍 > ZG；
    向下：某笔 low 跌破 ZD，随后反向笔 high 仍 < ZD。
    """
    zg, zd = float(_get(center, "zg")), float(_get(center, "zd"))
    for i, b in enumerate(bis):
        if int(_get(b, "start_bar")) < int(_get(center, "end_bar")):
            continue
        if _dir(b) != direction:
            continue
        broken = (float(_get(b, "high")) > zg) if direction == "up" \
            else (float(_get(b, "low")) < zd)
        if not broken:
            continue
        for b2 in bis[i + 1:]:
            if _dir(b2) == direction:
                continue
            if _get(b2, "conf_bar") is None:
                continue
            stay = (float(_get(b2, "low")) > zg) if direction == "up" \
                else (float(_get(b2, "high")) < zd)
            if stay:
                cb = int(_get(b2, "conf_bar"))
                # t 时刻还没确认的三类点不能提前写进判定行（不取未来）。
                return None if (t is not None and cb > t) else cb
            break
    return None


def inner_centers(g2: List[Any], lo: int, hi: int) -> List[Any]:
    return [c for c in g2
            if _get(c, "open_bar") is not None
            and int(_get(c, "start_bar")) >= lo
            and int(_get(c, "end_bar")) <= hi]


def same_dir_bis(bis: List[Any], center: Any, direction: str) -> List[Any]:
    s0, s1 = int(_get(center, "seg_start")), int(_get(center, "seg_end"))
    return [b for b in bis[s0:s1 + 1] if _dir(b) == direction]


def tc_internal_ratio(bis: List[Any], center: Any,
                      direction: str, t: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """三类点前后两个同向走势的内部比较（最新口径）。

    返回 before/after 两段与 R；没有完整“离开-回抽-再离开”则 None。
    """
    zg, zd = float(_get(center, "zg")), float(_get(center, "zd"))
    b1 = None
    def usable(b) -> bool:
        c = _get(b, "conf_bar")
        return t is None or (c is not None and int(c) <= t)

    for b in bis:
        if int(_get(b, "start_bar")) < int(_get(center, "end_bar")):
            continue
        if _dir(b) != direction or not usable(b):
            continue
        broken = (float(_get(b, "high")) > zg) if direction == "up" \
            else (float(_get(b, "low")) < zd)
        if broken:
            b1 = b
            break
    if b1 is None:
        return None
    b2 = None
    for b in bis:
        if int(_get(b, "start_bar")) < int(_get(b1, "end_bar")):
            continue
        if _dir(b) == direction or _get(b, "conf_bar") is None or not usable(b):
            continue
        stay = (float(_get(b, "low")) > zg) if direction == "up" \
            else (float(_get(b, "high")) < zd)
        if stay:
            b2 = b
            break
    if b2 is None:
        return None
    b3 = None
    for b in bis:
        if int(_get(b, "start_bar")) < int(_get(b2, "end_bar")):
            continue
        if _dir(b) == direction and usable(b):
            b3 = b
            break
    if b3 is None:
        return None
    f = compare_force(b3, b1, center, kind="G3_TC_INTERNAL")
    return {"R": f.R, "weak": bool(weak(f)),
            "before": [int(_get(b1, "start_bar")), int(_get(b1, "end_bar"))],
            "after": [int(_get(b3, "start_bar")), int(_get(b3, "end_bar"))],
            "tc_bar": int(_get(b2, "conf_bar"))}


def fast_inner_ratio(bis: List[Any], g2: List[Any], lo: int, hi: int,
                     direction: str) -> Optional[float]:
    """c3 内部背驰且 c3<c1 时返回内层力度比 R，否则 None。"""
    inside = [c for c in inner_centers(g2, lo, hi)
              if int(_get(c, "end_bar")) <= hi]
    for c in reversed(inside):
        same = same_dir_bis(bis, c, direction)
        if len(same) < 2:
            continue
        c3, c1 = same[-1], same[-2]
        f = compare_force(c3, c1, c, kind="G3_INNER_FAST")
        if weak(f) and _amp(c3) < _amp(c1):
            return float(f.R)
    return None


def fast_inner_bc(bis: List[Any], g2: List[Any], lo: int, hi: int,
                  direction: str) -> bool:
    return fast_inner_ratio(bis, g2, lo, hi, direction) is not None


def gg_dd_overlap(a: Any, b: Any) -> bool:
    """A、B 的 GG/DD 区间是否重叠（趋势/盘整分流口径）。

    A、B 可为中枢（gg/dd）或走势段（high/low）；优先取 GG/DD。
    向上离开时 A 在下、B 在上，A.gg < B.dd 视为无重叠；
    向下离开时 A 在上、B 在下，A.dd > B.gg 视为无重叠。
    其余情形都算重叠（含互相包含、边界触碰）。
    """
    ah = float(_get(a, "gg", _get(a, "high")))
    al = float(_get(a, "dd", _get(a, "low")))
    bg = float(_get(b, "gg", _get(b, "high")))
    bd = float(_get(b, "dd", _get(b, "low")))
    return not (ah < bd or al > bg)


def segment_centers(g2: List[Any], move: Any) -> List[Any]:
    return [c for c in g2
            if int(_get(c, "start_bar")) >= int(_get(move, "start_bar"))
            and int(_get(c, "end_bar")) <= int(_get(move, "end_bar"))]


def segment_pool(g2: List[Any], move: Any) -> Dict[str, Any]:
    """线段级分类：用它内部的笔中枢数量判趋势/盘整。"""
    cs = segment_centers(g2, move)
    same = [c for c in cs if _dir(c) == _dir(move)]
    return {"level": "L0", "centers": len(cs), "same_dir": len(same),
            "pool": "TREND" if len(same) >= 2 else "CONSOLIDATION"}


def center_count(chain: Any, k: int, direction: str) -> int:
    """A、B 在内，同向连续中枢个数；最少的相邻一对即为 2。"""
    n = 1
    for i in range(k, -1, -1):
        if _dir(chain.m2[i]) != direction:
            break
        n += 1
    return n


@dataclass
class TrendProfile:
    level: str
    pool: str
    trend_ok: bool
    hard_ok: bool
    ab_same_level: bool
    centers: int
    b_le_c: bool
    c_has_third_class_B: bool
    third_class_bar: Optional[int]
    inner_centers: int
    c_new_extreme: bool
    fast_inner_bc: bool
    fast_R: Optional[float]
    entry_rule: str
    upgrade: bool
    split_bar: Optional[int]
    gg_dd_overlap: bool = False
    tc_internal_R: Optional[float] = None
    tc_internal_weak: Optional[bool] = None
    tc_internal_before: Optional[List[int]] = None
    tc_internal_after: Optional[List[int]] = None
    segment: Dict[str, Any] = field(default_factory=dict)
    line: Dict[str, Any] = field(default_factory=dict)
    reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "level": self.level, "pool": self.pool,
            "trend_ok": self.trend_ok, "hard_ok": self.hard_ok,
            "ab_same_level": self.ab_same_level, "centers": self.centers,
            "b_le_c": self.b_le_c,
            "c_has_third_class_B": self.c_has_third_class_B,
            "third_class_bar": self.third_class_bar,
            "inner_centers": self.inner_centers,
            "c_new_extreme": self.c_new_extreme,
            "fast_inner_bc": self.fast_inner_bc,
            "fast_R": self.fast_R, "entry_rule": self.entry_rule,
            "upgrade": self.upgrade, "split_bar": self.split_bar,
            "gg_dd_overlap": self.gg_dd_overlap,
            "tc_internal_R": self.tc_internal_R,
            "tc_internal_weak": self.tc_internal_weak,
            "tc_internal_before": self.tc_internal_before,
            "tc_internal_after": self.tc_internal_after,
            "segment": self.segment, "line": self.line,
            "reason": self.reason}


def classify_pair(chain: Any, k: int, leg: Any, ext_t: int,
                  t: int, base: Optional[Dict[str, Any]] = None,
                  entry: Any = None, single: bool = False) -> TrendProfile:
    if entry is not None:
        A = entry
        B = chain.g1[k] if single else chain.g1[k + 1]
    else:
        A, B = chain.m2[k], chain.g1[k + 1]
    direction = _dir(A)
    lo = int(_get(B, "end_bar"))

    ab_same = True if single else (
        _get(chain.g1[k], "level") == _get(B, "level") == "L1"
        and _get(B, "granularity") == "G1")
    base = base or {}
    centers = (int(base["centers"]) if "centers" in base
               else center_count(chain, k, direction))

    seg_b = base.get("seg_b") or segment_pool(chain.g2, A)
    inner = inner_centers(chain.g2, lo, ext_t)
    seg_c = {"level": "L1",
             "centers": len(inner),
             "same_dir": len([c for c in inner if _dir(c) == direction]),
             "pool": "TREND" if len(inner) >= 2 else "CONSOLIDATION"}
    b_rank = rank(A)
    c_rank = 2  # C 段按 G2 线段级比较
    b_le_c = b_rank <= c_rank

    # 三类点必须按当前 t 截断：全量重算里 t 之后才确认的三类点不能写进 t 行。
    tc_bar = third_class_bar(chain.bis, B, direction, t)
    third_ok = tc_bar is not None

    if direction == "up":
        prev_px = max(float(_get(B, "gg")), float(_get(A, "high")))
        if not single:
            prev_px = max(prev_px, float(_get(chain.g1[k], "gg")))
        new_ext = float(_get(leg, "high")) > prev_px
    else:
        prev_px = min(float(_get(B, "dd")), float(_get(A, "low")))
        if not single:
            prev_px = min(prev_px, float(_get(chain.g1[k], "dd")))
        new_ext = float(_get(leg, "low")) < prev_px

    fast_r = fast_inner_ratio(chain.bis, chain.g2, lo, ext_t, direction)
    fast = (fast_r is not None and float(fast_r) < 1.0
            and _amp(leg) < _amp(A))

    hard_ok = ab_same and centers >= 2 and b_le_c and third_ok
    # 趋势/盘整分流（最新口径）：相邻中枢 A、B 的 GG/DD 无重叠且对 B 有三类
    # 买卖点才叫趋势；无重叠但无三类点、或有重叠但有三类点，一律按盘整处理。
    overlap = True if single else gg_dd_overlap(chain.g1[k], B)
    trend_ok = hard_ok and not overlap
    # 含三类买卖点的离开走势：先比较三类点前后两个同向走势（内部比较证据）
    tc_int = (None if single else
              tc_internal_ratio(chain.bis, B, direction, t))

    fails: List[str] = []
    if not ab_same:
        fails.append("AB_LEVEL_DIFF")
    if centers < 2:
        fails.append("CENTER_COUNT_LT2")
    if not b_le_c:
        fails.append("B_GT_C")
    if not third_ok:
        fails.append("NO_THIRD_CLASS_B")
    if overlap:
        fails.append("GGDD_OVERLAP")
    if not trend_ok:
        fails.append("NOT_TREND")

    seg_n = int(_get(B, "seg_end")) - int(_get(B, "seg_start")) + 1
    upgrade = seg_n >= UPGRADE_SEGMENTS
    split_bar = (int(_get(B, "end_bar")) if upgrade else None)
    line = segment_pool(chain.g2, B)
    line["expanded"] = bool(getattr(B, "expanded", False))
    line["upgraded"] = bool(getattr(B, "upgraded", False))

    return TrendProfile(
        level="L1", pool="TREND" if trend_ok else "CONSOLIDATION",
        trend_ok=trend_ok, hard_ok=hard_ok,
        ab_same_level=ab_same, centers=centers, b_le_c=b_le_c,
        c_has_third_class_B=third_ok, third_class_bar=tc_bar,
        inner_centers=len(inner), c_new_extreme=new_ext,
        fast_inner_bc=fast, fast_R=fast_r,
        entry_rule=("TREND_START_TO_CENTER" if single
                    else "PREV_CENTER_DEPARTURE"),
        upgrade=upgrade, split_bar=split_bar,
        gg_dd_overlap=overlap,
        tc_internal_R=(tc_int["R"] if tc_int else None),
        tc_internal_weak=(tc_int["weak"] if tc_int else None),
        tc_internal_before=(tc_int["before"] if tc_int else None),
        tc_internal_after=(tc_int["after"] if tc_int else None),
        segment={"b": seg_b, "c": seg_c},
        line=line,
        reason=",".join(fails) if fails else None)
