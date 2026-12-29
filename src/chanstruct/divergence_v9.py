"""v9 单链背驰引擎（原文口径，代码为准）。

只有一条级别链，层永远是走势段，中枢永远是锚点：

    K线走势段(tier -1, level=null)
      -> 笔(tier 0, level=null，不能作中枢零件)
      -> 线段(SL1)
      -> 线段中枢(SL2) / 走势段(SL2)
      -> 走势段中枢(SL3) / 高一级走势段(SL3)

关键口径：
1. 中枢 = 某级别走势类型中被至少三个连续次级别走势类型重叠的部分；中枢级别 =
   零件级别 + 1。由 1 分钟线段构成的中枢是 5 分钟中枢（SL2），不是 1 分钟中枢。
2. 中枢区间 [ZD,ZG] 由最初三段锁定，延伸不改；波动区间 [DD,GG] 取中枢内所有段
   的最高高点和最低低点，随延伸扩展。
3. 相邻中枢先按 GG/DD 判趋势，再按 ZG/ZD + GG/DD 判扩张；扩张是升级，不是趋势。
4. 走势只有三类：趋势上涨 / 趋势下跌 / 盘整。方向由进入段判，不由离开段判。
5. 区间套入口必须是已成立背驰段；候选由几何给出，成立由力度给出。只允许三个
   停止理由：结构不能再分 / 已到最小级别 / 内部找不到该级别背驰段。不要求各级
   共振；提前收手只降精度，不把背驰写成不成立。
6. 趋势背驰 -> 一买/一卖；盘整背驰 -> 震荡买卖点。笔的 level 恒为 None。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ------------------------------------------------------------------ 级别

TIER_KLINE = -1
TIER_BI = 0
TIER_SEG = 1
TIER_RUNG = 2
TIER_UPPER = 3

LEVEL_NAME = {0: "SL0", 1: "SL1", 2: "SL2", 3: "SL3"}
LEVEL_NUM = {v: k for k, v in LEVEL_NAME.items()}

KLINE = "K线走势段"
BI = "笔"
SEG = "线段"
SEG_CENTER = "线段中枢"
RUNG = "走势段"
RUNG_CENTER = "走势段中枢"
UPPER_RUNG = "高一级走势段"

CENTER_STATES = ("延伸", "离开", "破坏", "扩张", "新生")

# A5 裁定方案①（2026-12-29，A5_SIGNED）：v9 原地保留为 LEGACY_ONLY——
# 仅供审计（tools/system_audit.py）与证据复现（docs/audit/chanops_20261226/**），
# 生产链路禁止引用 build_centers / build_trends；不删、不移目录、不加运行期 warning。
LEGACY_ONLY = True


class V9Error(AssertionError):
    """口径被破坏时抛出。"""


@dataclass
class PartV9:
    """某一级别的走势单位。level 为 None 只允许 K 线与笔。"""

    idx: int
    direction: str
    start_bar: int
    end_bar: int
    start_px: float
    end_px: float
    high: float
    low: float
    conf_bar: Optional[int]
    level: Optional[str]
    tier: int
    kind: str
    tentative: bool = False
    ref: Any = None

    @property
    def level_num(self) -> Optional[int]:
        return LEVEL_NUM.get(self.level) if self.level else None

    @property
    def amp(self) -> float:
        return max(abs(self.end_px - self.start_px), self.high - self.low, 1e-12)

    @property
    def bars(self) -> int:
        return max(1, self.end_bar - self.start_bar + 1)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx, "dir": self.direction,
            "start_bar": self.start_bar, "end_bar": self.end_bar,
            "start_px": round(self.start_px, 4), "end_px": round(self.end_px, 4),
            "high": round(self.high, 4), "low": round(self.low, 4),
            "conf_bar": self.conf_bar, "level": self.level,
            "tier": self.tier, "kind": self.kind,
            "tentative": self.tentative,
        }


@dataclass
class CenterV9:
    idx: int
    level: str
    level_num: int
    part_level_num: int
    part_kind: str
    direction: str
    seg_start: int
    seg_end: int
    start_bar: int
    end_bar: int
    zg: float
    zd: float
    gg: float
    dd: float
    enter_seg: Optional[int]
    leave_seg: Optional[int]
    open_bar: Optional[int]
    close_bar: Optional[int]
    state: str
    states: List[Dict[str, Any]] = field(default_factory=list)
    third_point: Optional[Dict[str, Any]] = None
    next_relation: Optional[str] = None
    next_state: Optional[str] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def closed(self) -> bool:
        return self.state in ("破坏", "离开")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx, "level": self.level, "level_num": self.level_num,
            "part_level_num": self.part_level_num, "part_kind": self.part_kind,
            "dir": self.direction, "seg_start": self.seg_start,
            "seg_end": self.seg_end, "start_bar": self.start_bar,
            "end_bar": self.end_bar, "zg": round(self.zg, 4),
            "zd": round(self.zd, 4), "gg": round(self.gg, 4),
            "dd": round(self.dd, 4), "enter_seg": self.enter_seg,
            "leave_seg": self.leave_seg, "open_bar": self.open_bar,
            "close_bar": self.close_bar, "state": self.state,
            "states": self.states, "third_point": self.third_point,
            "next_relation": self.next_relation,
            "next_state": self.next_state, "evidence": self.evidence,
        }


@dataclass
class TrendV9:
    idx: int
    type: str
    direction: str
    entry_dir: str
    level: Optional[str]
    level_num: Optional[int]
    centers: List[CenterV9]
    relations: List[str]
    upgraded: bool
    start_bar: int
    end_bar: int
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx, "type": self.type, "dir": self.direction,
            "entry_dir": self.entry_dir, "level": self.level,
            "level_num": self.level_num,
            "centers": [c.idx for c in self.centers],
            "relations": self.relations, "upgraded": self.upgraded,
            "start_bar": self.start_bar, "end_bar": self.end_bar,
            "evidence": self.evidence,
        }


@dataclass
class DivergenceV9:
    idx: int
    level: str
    level_num: int
    kind: str                       # TREND / CONSOLIDATION
    direction: str                  # 离开段方向
    action: str                     # 一买/一卖/震荡买点/震荡卖点
    is_first_class: bool
    state: str                      # CONFIRMED / CANDIDATE / OBSERVE
    back_seg: Optional[PartV9]
    ref_seg: Optional[PartV9]
    center: CenterV9
    trend: Optional[TrendV9]
    r_amp: Optional[float]
    r_slope: Optional[float]
    r_area: Optional[float]
    macd_half_ok: Optional[bool]
    tolerance: float
    confirm_bar: Optional[int]
    extreme: Optional[float]
    invalidation: str
    context: str = ""
    nest: Optional[Dict[str, Any]] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx, "level": self.level, "level_num": self.level_num,
            "kind": self.kind, "dir": self.direction, "action": self.action,
            "is_first_class": self.is_first_class, "state": self.state,
            "back_seg": None if self.back_seg is None else self.back_seg.to_dict(),
            "ref_seg": None if self.ref_seg is None else self.ref_seg.to_dict(),
            "center": self.center.idx, "trend": None if self.trend is None else self.trend.idx,
            "r_amp": None if self.r_amp is None else round(self.r_amp, 4),
            "r_slope": None if self.r_slope is None else round(self.r_slope, 4),
            "r_area": None if self.r_area is None else round(self.r_area, 4),
            "macd_half_ok": self.macd_half_ok, "tolerance": self.tolerance,
            "confirm_bar": self.confirm_bar,
            "extreme": None if self.extreme is None else round(self.extreme, 4),
            "invalidation": self.invalidation, "context": self.context,
            "nest": self.nest, "evidence": self.evidence,
        }


# ------------------------------------------------------------------ 适配器

def _bar_high(b: Any) -> float:
    if hasattr(b, "high"):
        return float(b.high)
    return float(b.h)


def _bar_low(b: Any) -> float:
    if hasattr(b, "low"):
        return float(b.low)
    return float(b.l)


def _extent(bars: Optional[Sequence[Any]], lo: int, hi: int,
            default_hi: float, default_lo: float) -> Tuple[float, float]:
    if bars is None:
        return default_hi, default_lo
    lo, hi = max(0, int(lo)), min(len(bars) - 1, int(hi))
    if lo > hi:
        return default_hi, default_lo
    hi_px = max(_bar_high(bars[i]) for i in range(lo, hi + 1))
    lo_px = min(_bar_low(bars[i]) for i in range(lo, hi + 1))
    return max(hi_px, default_hi), min(lo_px, default_lo)


def part_from_segment(seg: Any, bars: Optional[Sequence[Any]] = None,
                      level: str = "SL1", tier: int = TIER_SEG,
                      kind: str = SEG) -> PartV9:
    sb = int(getattr(seg.start, "extreme_src", getattr(seg, "bi_start", 0)))
    eb = int(getattr(seg.end, "extreme_src", getattr(seg, "bi_end", 0)))
    spx, epx = float(seg.start.price), float(seg.end.price)
    hi, lo = _extent(bars, sb, eb, max(spx, epx), min(spx, epx))
    conf = getattr(seg, "confirmed_at", None)
    return PartV9(idx=int(getattr(seg, "idx", 0)), direction=seg.direction,
                  start_bar=sb, end_bar=eb, start_px=spx, end_px=epx,
                  high=hi, low=lo, conf_bar=None if conf is None else int(conf),
                  level=level, tier=tier, kind=kind,
                  tentative=bool(getattr(seg, "tentative", False)), ref=seg)


def parts_from_segments(segments: Sequence[Any],
                        bars: Optional[Sequence[Any]] = None) -> List[PartV9]:
    return [part_from_segment(s, bars) for s in segments]


def parts_from_rungs(rungs: Sequence[Any],
                     bars: Optional[Sequence[Any]] = None) -> List[PartV9]:
    out: List[PartV9] = []
    for r in rungs:
        sb = int(getattr(r.start, "extreme_src", 0))
        eb = int(getattr(r.end, "extreme_src", 0))
        spx, epx = float(r.start.price), float(r.end.price)
        hi, lo = _extent(bars, sb, eb, max(spx, epx), min(spx, epx))
        conf = getattr(r, "confirmed_at", None)
        tentative = bool(getattr(r, "tentative", False))
        if conf is None and not tentative:
            # 非末段走势段已由下一段切点确认；保守取本段终点作为确认时刻。
            conf = eb
        out.append(PartV9(idx=int(getattr(r, "idx", 0)), direction=r.direction,
                          start_bar=sb, end_bar=eb, start_px=spx, end_px=epx,
                          high=hi, low=lo,
                          conf_bar=None if conf is None else int(conf),
                          level="SL2", tier=TIER_RUNG, kind=RUNG,
                          tentative=tentative, ref=r))
    return out


def parts_from_upper(upper: Sequence[Any],
                     bars: Optional[Sequence[Any]] = None) -> List[PartV9]:
    out: List[PartV9] = []
    for k, u in enumerate(upper):
        sb = int(getattr(u.start, "extreme_src", 0))
        eb = int(getattr(u.end, "extreme_src", 0))
        spx, epx = float(u.start.price), float(u.end.price)
        hi, lo = _extent(bars, sb, eb, max(spx, epx), min(spx, epx))
        conf = getattr(u, "confirmed_at", None)
        tentative = bool(getattr(u, "tentative", False))
        if conf is None and not tentative:
            conf = eb
        out.append(PartV9(idx=k, direction=u.direction, start_bar=sb, end_bar=eb,
                          start_px=spx, end_px=epx, high=hi, low=lo,
                          conf_bar=None if conf is None else int(conf),
                          level="SL3", tier=TIER_UPPER, kind=UPPER_RUNG,
                          tentative=tentative, ref=u))
    return out


def parts_from_bis(bis: Sequence[Any],
                   bars: Optional[Sequence[Any]] = None) -> List[PartV9]:
    out: List[PartV9] = []
    for b in bis:
        sb = int(getattr(b.start, "extreme_src", 0))
        eb = int(getattr(b.end, "extreme_src", 0))
        spx, epx = float(b.start.price), float(b.end.price)
        hi, lo = _extent(bars, sb, eb, max(spx, epx), min(spx, epx))
        conf = getattr(b, "confirmed_at", None)
        out.append(PartV9(idx=int(getattr(b, "idx", 0)), direction=b.direction,
                          start_bar=sb, end_bar=eb, start_px=spx, end_px=epx,
                          high=hi, low=lo,
                          conf_bar=None if conf is None else int(conf),
                          level=None, tier=TIER_BI, kind=BI,
                          tentative=bool(getattr(b, "tentative", False)), ref=b))
    return out


def parts_from_merged(merged: Sequence[Any]) -> List[PartV9]:
    out: List[PartV9] = []
    for m in merged:
        d = str(getattr(m, "direction", "up"))
        if d not in ("up", "down"):
            d = "up"
        spx, epx = ((float(m.high), float(m.low)) if d == "down"
                    else (float(m.low), float(m.high)))
        out.append(PartV9(idx=int(getattr(m, "index", len(out))), direction=d,
                          start_bar=int(m.src_start), end_bar=int(m.src_end),
                          start_px=spx, end_px=epx,
                          high=float(m.high), low=float(m.low),
                          conf_bar=getattr(m, "sealed_at", None),
                          level=None, tier=TIER_KLINE, kind=KLINE,
                          tentative=getattr(m, "sealed_at", None) is None, ref=m))
    return out


def build_kline_moves(merged: Sequence[PartV9],
                      centers: Sequence[CenterV9],
                      bars: Optional[Sequence[Any]] = None,
                      min_len: int = 5) -> List[PartV9]:
    """K 线走势段（tier -1）：K 线类中枢 + 前后连接段。

    旧实现把每个合并 K 线当成一段（13217 个），这是计数口径错误。这里：
    - 连续重叠的 3K 窗口已由 build_centers 归并为 K 线类中枢（锚点）；
    - 每个走势段的边界取该中枢进入连接的起点；
    - 段内包含该中枢及其进入连接，直到下一中枢进入连接前；
      其离开连接段成为下一段的进入连接；
    - 每段至少含 1 个 K 线类中枢，长度下限 min_len 个合并 K 线；
    - 过短段与相邻段合并，首段含前置连接，末段含尾部连接。
    """
    if not merged or not centers:
        return []
    n = len(merged)
    cs = sorted((c for c in centers if c.part_kind == KLINE),
                key=lambda c: c.seg_start)
    if not cs:
        return []
    bounds: List[int] = []
    last = 0
    for c in cs:
        b = c.enter_seg if c.enter_seg is not None else c.seg_start
        b = max(last, min(n - 1, int(b)))
        bounds.append(b)
        last = b

    spans: List[Tuple[int, int, List[int]]] = []
    for i, c in enumerate(cs):
        lo = 0 if i == 0 else bounds[i]
        hi = (bounds[i + 1] - 1) if i + 1 < len(cs) else n - 1
        if hi < lo:
            continue
        spans.append((lo, hi, [c.idx]))

    merged_spans: List[Tuple[int, int, List[int]]] = []
    for lo, hi, ids in spans:
        if merged_spans and (hi - lo + 1) < min_len:
            plo, phi, pids = merged_spans[-1]
            merged_spans[-1] = (plo, hi, pids + ids)
        else:
            merged_spans.append((lo, hi, ids))
    if len(merged_spans) >= 2 and \
            (merged_spans[-1][1] - merged_spans[-1][0] + 1) < min_len:
        plo, phi, pids = merged_spans[-2]
        lo, hi, ids = merged_spans[-1]
        merged_spans[-2] = (plo, hi, pids + ids)
        merged_spans.pop()

    out: List[PartV9] = []
    for k, (lo, hi, ids) in enumerate(merged_spans):
        sb = int(merged[lo].start_bar)
        eb = int(merged[hi].end_bar)
        hi_px = max(m.high for m in merged[lo:hi + 1])
        lo_px = min(m.low for m in merged[lo:hi + 1])
        hi_px, lo_px = _extent(bars, sb, eb, hi_px, lo_px)
        c0 = cs[ids[0]] if ids else None
        direction = c0.direction if c0 is not None else "up"
        if bars is not None:
            try:
                first_close = float(getattr(bars[sb], "close"))
                last_close = float(getattr(bars[eb], "close"))
                direction = "up" if last_close >= first_close else "down"
            except (AttributeError, IndexError, TypeError):
                pass
        spx, epx = ((lo_px, hi_px) if direction == "up"
                    else (hi_px, lo_px))
        conf = merged[hi].conf_bar
        if conf is None and k + 1 < len(merged_spans):
            conf = eb
        out.append(PartV9(
            idx=k, direction=direction, start_bar=sb, end_bar=eb,
            start_px=spx, end_px=epx, high=hi_px, low=lo_px,
            conf_bar=None if conf is None else int(conf),
            level=None, tier=TIER_KLINE, kind=KLINE,
            tentative=conf is None,
            ref={"merged_start": lo, "merged_end": hi,
                 "merged_len": hi - lo + 1, "center_ids": ids}))
    return out


def build_upper_rungs(rungs: Sequence[Any], cfg: Any = None) -> List[Any]:
    """走势段 -> 高一级走势段（SL3）。"""
    from .bi import Bi
    from .config import ChanConfig
    from .segment import SegmentBuilder

    cfg = cfg or ChanConfig()
    builder = SegmentBuilder(cfg, "SL3")
    out: List[Any] = []
    for i, r in enumerate(rungs):
        bi = Bi(idx=i, direction=r.direction, start=r.start, end=r.end,
                merged_span=max(1, int(getattr(r, "seg_count", 1))),
                raw_span=max(1, int(getattr(r, "seg_count", 1))),
                rule="level:走势段", born_at=r.born_at,
                confirmed_at=r.confirmed_at, tentative=r.tentative)
        out.extend(builder.feed(bi))
    cur = builder.current()
    if cur is not None:
        out.append(cur)
    return out


# ------------------------------------------------------------------ 中枢

def _overlaps(part: PartV9, zd: float, zg: float) -> bool:
    return not (part.high < zd or part.low > zg)


def _departure(part: PartV9, zd: float, zg: float) -> Optional[str]:
    if part.direction == "up" and part.end_px > zg:
        return "up"
    if part.direction == "down" and part.end_px < zd:
        return "down"
    return None


def _stays_outside(part: PartV9, direction: str, zd: float, zg: float) -> bool:
    if direction == "up":
        return part.low > zg
    return part.high < zd


def build_centers(parts: Sequence[PartV9], *, min_parts: int = 3,
                  require_enter: bool = True,
                  allow_touch: bool = True) -> List[CenterV9]:
    """由次级别走势构造中枢。

    笔不能作中枢零件；K 线（tier -1）是基例允许的零件。

    legacy_only=True（A5 裁定方案①）：本函数与 PivotBuilder 是两套口径
    （v9 先判离开再判重叠，PivotBuilder 先判重叠再封口），中枢编号不可互换；
    主链中枢只用 PivotBuilder，本函数仅供审计与证据复现，生产链路禁止调用。
    """
    for p in parts:
        if p.kind == BI:
            raise V9Error("笔不能作中枢零件：请用线段或 K 线走势单位")
    out: List[CenterV9] = []
    n = len(parts)
    i = 1 if require_enter else 0
    while i + min_parts - 1 < n:
        win = list(parts[i:i + min_parts])
        zg = min(p.high for p in win)
        zd = max(p.low for p in win)
        ok = zg > zd or (allow_touch and abs(zg - zd) <= 1e-9)
        if not ok:
            i += 1
            continue

        j = i + min_parts - 1
        gg = max(p.high for p in win)
        dd = min(p.low for p in win)
        states: List[Dict[str, Any]] = [{
            "seg": j, "bar": win[-1].end_bar, "event": "形成",
            "state": "延伸", "reason": "期初三段连续重叠，ZD/ZG 锁定"}]
        leave: Optional[int] = None
        state = "延伸"
        third: Optional[Dict[str, Any]] = None

        while j + 1 < n:
            s = parts[j + 1]
            dep = _departure(s, zd, zg)
            if dep is None:
                if _overlaps(s, zd, zg):
                    gg = max(gg, s.high)
                    dd = min(dd, s.low)
                    j += 1
                    states.append({"seg": j, "bar": s.end_bar, "event": "延伸",
                                   "state": "延伸", "reason": "与中枢区间重叠"})
                    continue
                # 与中枢区间不重叠且端点不在离开方向：作为离开处理
                dep = "up" if s.end_px >= zg else "down"

            # 离开候选：破坏（三买三卖）需要离开后的回抽仍留在中枢外。
            nxt = parts[j + 2] if j + 2 < n else None
            if nxt is not None and _stays_outside(nxt, dep, zd, zg):
                leave, state = j + 1, "破坏"
            elif _stays_outside(s, dep, zd, zg):
                leave, state = j + 1, "离开"
            elif nxt is not None and _overlaps(nxt, zd, zg) and _departure(nxt, zd, zg) is None:
                # 离开失败，回到中枢：把离开段和回抽段一起并入，继续延伸
                gg = max(gg, s.high, nxt.high)
                dd = min(dd, s.low, nxt.low)
                j += 2
                states.append({"seg": j, "bar": nxt.end_bar, "event": "延伸",
                               "state": "延伸", "reason": "离开后重回中枢，继续延伸"})
                continue
            else:
                leave, state = j + 1, "离开"

            if leave is not None:
                dpart = parts[leave]
                if state == "破坏":
                    if dep == "up":
                        third = {"kind": "buy3", "seg": leave,
                                 "price": dpart.high, "edge": zg,
                                 "bar": dpart.end_bar}
                    else:
                        third = {"kind": "sell3", "seg": leave,
                                 "price": dpart.low, "edge": zd,
                                 "bar": dpart.end_bar}
                states.append({"seg": leave, "bar": dpart.end_bar,
                               "event": "离开" if state == "离开" else "破坏",
                               "state": state,
                               "reason": "离开段端点越过中枢边界"})
                break

        enter = i - 1 if i - 1 >= 0 else None
        direction = parts[enter].direction if enter is not None else win[0].direction
        c = CenterV9(
            idx=len(out), level=LEVEL_NAME.get(win[0].tier + 1, f"SL{win[0].tier + 1}"),
            level_num=win[0].tier + 1, part_level_num=win[0].tier,
            part_kind=win[0].kind, direction=direction,
            seg_start=i, seg_end=j, start_bar=win[0].start_bar,
            end_bar=parts[j].end_bar, zg=zg, zd=zd, gg=gg, dd=dd,
            enter_seg=enter, leave_seg=leave,
            open_bar=win[-1].conf_bar,
            close_bar=(parts[leave].conf_bar if leave is not None else None),
            state=state, states=states, third_point=third,
            evidence={"parts": list(range(i, j + 1)),
                      "rule": "期初三段锁定 ZD/ZG；延伸只扩 GG/DD",
                      "touch": bool(abs(zg - zd) <= 1e-9)})
        out.append(c)
        if leave is None:
            break
        i = leave + 1
    return out


build_centers.legacy_only = True   # A5 方案①：审计/证据复现专用，不进生产主链


def center_relation(prev: CenterV9, cur: CenterV9) -> str:
    """两中枢四支：先 GG/DD 判趋势，再 ZG/ZD + GG/DD 判扩张。"""
    if cur.gg < prev.dd:
        return "trend_down"
    if cur.dd > prev.gg:
        return "trend_up"
    if cur.zg < prev.zd and cur.gg >= prev.dd:
        return "expand_down"
    if cur.zd > prev.zg and cur.dd <= prev.gg:
        return "expand_up"
    return "overlap"


def link_centers(centers: Sequence[CenterV9]) -> List[Dict[str, Any]]:
    """给相邻中枢标注扩张/新生；扩张与新生分开存。"""
    links: List[Dict[str, Any]] = []
    for a, b in zip(centers, centers[1:]):
        rel = center_relation(a, b)
        a.next_relation = rel
        if rel in ("expand_up", "expand_down"):
            a.next_state = "扩张"
            b.evidence["born_from"] = a.idx
            b.evidence["born_state"] = "扩张"
            links.append({"kind": "扩张", "prev": a.idx, "cur": b.idx,
                          "relation": rel,
                          "upgraded_level": max(a.level_num, b.level_num) + 1})
        elif rel in ("trend_up", "trend_down"):
            a.next_state = "新生"
            b.evidence["born_from"] = a.idx
            b.evidence["born_state"] = "新生"
            links.append({"kind": "新生", "prev": a.idx, "cur": b.idx,
                          "relation": rel, "trend_dir": rel.split("_")[-1]})
        else:
            a.next_state = "新生"
            b.evidence["born_from"] = a.idx
            b.evidence["born_state"] = "新生"
            links.append({"kind": "新生", "prev": a.idx, "cur": b.idx,
                          "relation": rel})
    return links


# ------------------------------------------------------------------ 走势分类

def build_trends(centers: Sequence[CenterV9],
                 parts: Sequence[PartV9]) -> List[TrendV9]:
    """只输出三类：趋势上涨 / 趋势下跌 / 盘整。方向取进入段。

    legacy_only=True（A5 裁定方案①）：走势类型主账本在 engine（R-TREND/R-TURN），
    本函数仅供审计与证据复现，生产链路禁止调用。
    """
    if not centers:
        return []
    groups: List[Tuple[List[CenterV9], Optional[str]]] = []
    current: List[CenterV9] = [centers[0]]
    current_rel: Optional[str] = None
    for k in range(len(centers) - 1):
        rel = center_relation(centers[k], centers[k + 1])
        if rel in ("trend_up", "trend_down"):
            if current_rel is None or current_rel == rel:
                current.append(centers[k + 1])
                current_rel = rel
            else:
                groups.append((current, current_rel))
                current = [centers[k + 1]]
                current_rel = None
        else:
            groups.append((current, current_rel))
            current = [centers[k + 1]]
            current_rel = None
    groups.append((current, current_rel))

    out: List[TrendV9] = []
    for gi, (group, rel) in enumerate(groups):
        first = group[0]
        enter_dir = first.direction
        if first.enter_seg is not None and 0 <= first.enter_seg < len(parts):
            enter_dir = parts[first.enter_seg].direction
        if len(group) >= 2 and rel in ("trend_up", "trend_down"):
            typ = "趋势上涨" if rel == "trend_up" else "趋势下跌"
        else:
            typ = "盘整"
        # 方向由进入段判，不由离开段判；趋势类型由中枢关系给出。
        direction = enter_dir
        lv = max(c.level_num for c in group)
        relations = [center_relation(a, b) for a, b in zip(group, group[1:])]
        out.append(TrendV9(
            idx=gi, type=typ, direction=direction, entry_dir=enter_dir,
            level=LEVEL_NAME.get(lv, f"SL{lv}"), level_num=lv,
            centers=list(group), relations=relations,
            upgraded=any(getattr(c, "next_state", None) == "扩张" for c in group),
            start_bar=first.start_bar, end_bar=group[-1].end_bar,
            evidence={"rule": "趋势=同向连续中枢且 GG/DD 完全分离；"
                              "扩张/重叠一律盘整；方向取进入段",
                      "entry_dir": enter_dir,
                      "center_rel": rel}))
    return out


build_trends.legacy_only = True    # A5 方案①：审计/证据复现专用，不进生产主链


# ------------------------------------------------------------------ 力度

def force_ratio(cur: Optional[PartV9], ref: Optional[PartV9],
                macd: Any = None, tol: float = 0.10) -> Dict[str, Any]:
    """两比值（振幅、斜率）各留 tolerance 容差；MACD 只作辅助验证。"""
    if cur is None or ref is None:
        return {"ok": False, "reason": "缺少比较段"}
    if cur.direction != ref.direction:
        return {"ok": False, "reason": "方向不同，不能比力度"}
    amp_c, amp_r = cur.amp, ref.amp
    slope_c = amp_c / cur.bars
    slope_r = amp_r / ref.bars
    r_amp = amp_c / amp_r if amp_r > 0 else None
    r_slope = slope_c / slope_r if slope_r > 0 else None
    r_area = None
    macd_half_ok = None
    if macd is not None:
        try:
            area_c = macd.abs_area(cur.start_bar, cur.end_bar)
            area_r = macd.abs_area(ref.start_bar, ref.end_bar)
            r_area = area_c / area_r if area_r > 0 else None
            macd_half_ok = bool(area_c * 2.0 < area_r) if area_r > 0 else False
        except Exception:
            r_area, macd_half_ok = None, None
    weak_amp = r_amp is not None and r_amp <= 1.0 - tol
    weak_slope = r_slope is not None and r_slope <= 1.0 - tol
    return {"ok": True, "r_amp": r_amp, "r_slope": r_slope,
            "r_area": r_area, "macd_half_ok": macd_half_ok,
            "weak_amp": weak_amp, "weak_slope": weak_slope,
            "weakened": bool(weak_amp and weak_slope),
            "tolerance": tol}


def classify_action(kind: str, leave_dir: str,
                    entry_dir: Optional[str] = None) -> Dict[str, Any]:
    if kind == "TREND":
        action = "一买" if leave_dir == "down" else "一卖"
        return {"action": action, "is_first_class": True,
                "context": "趋势背驰"}
    if entry_dir == leave_dir:
        ctx = "顺势盘整"
    else:
        ctx = ("下跌中的向上离开" if leave_dir == "up"
               else "上涨中的向下离开")
    action = "震荡买点" if leave_dir == "down" else "震荡卖点"
    return {"action": action, "is_first_class": False, "context": ctx}


def _same_dir_ref(parts: Sequence[PartV9], center: CenterV9,
                  leave_idx: int, direction: str) -> Optional[PartV9]:
    if center.enter_seg is not None and 0 <= center.enter_seg < len(parts):
        p = parts[center.enter_seg]
        if p.direction == direction:
            return p
    for k in range(leave_idx - 1, max(-1, center.seg_start - 1), -1):
        p = parts[k]
        if p.direction == direction:
            return p
    return None


def detect_divergences(centers: Sequence[CenterV9],
                       trends: Sequence[TrendV9],
                       parts: Sequence[PartV9],
                       macd: Any = None, tol: float = 0.10) -> List[DivergenceV9]:
    """每个中枢的离开段先按盘整背驰处理；趋势组末日再用趋势背驰覆盖。"""
    out: List[DivergenceV9] = []
    trend_by_last = {t.centers[-1].idx: t for t in trends
                     if len(t.centers) >= 2
                     and t.type in ("趋势上涨", "趋势下跌")}
    for c in centers:
        if c.leave_seg is None or c.leave_seg >= len(parts):
            continue
        leave = parts[c.leave_seg]
        # 趋势组：最后一个中枢按趋势背驰比较前一中枢离开段
        t = trend_by_last.get(c.idx)
        if t is not None:
            trend_dir = "up" if t.type == "趋势上涨" else "down"
            if leave.direction == trend_dir:
                prev = t.centers[-2]
                ref = (parts[prev.leave_seg]
                       if prev.leave_seg is not None and prev.leave_seg < len(parts)
                       else None)
                if ref is not None and ref.direction == leave.direction:
                    f = force_ratio(leave, ref, macd, tol)
                    if f.get("weakened"):
                        ac = classify_action("TREND", leave.direction, t.entry_dir)
                        cb = max([x for x in (leave.conf_bar, ref.conf_bar,
                                              c.close_bar) if x is not None],
                                 default=None)
                        out.append(DivergenceV9(
                            idx=len(out), level=c.level, level_num=c.level_num,
                            kind="TREND", direction=leave.direction,
                            action=ac["action"], is_first_class=True,
                            state="CONFIRMED" if cb is not None else "CANDIDATE",
                            back_seg=leave, ref_seg=ref, center=c, trend=t,
                            r_amp=f.get("r_amp"), r_slope=f.get("r_slope"),
                            r_area=f.get("r_area"),
                            macd_half_ok=f.get("macd_half_ok"),
                            tolerance=tol, confirm_bar=cb,
                            extreme=leave.end_px,
                            invalidation=(f"若价格突破 {leave.end_px:.2f} "
                                          f"{'向上' if leave.direction == 'up' else '向下'}"
                                          "则本背驰失效"),
                            context=ac["context"],
                            evidence={"compare": "前一同向中枢离开段",
                                      "force": f}))
                        continue
        # 盘整背驰：离开段 vs 进入段/中枢内最近同向段
        ref = _same_dir_ref(parts, c, c.leave_seg, leave.direction)
        if ref is None:
            continue
        f = force_ratio(leave, ref, macd, tol)
        if not f.get("weakened"):
            continue
        ac = classify_action("CONSOLIDATION", leave.direction, c.direction)
        cb = max([x for x in (leave.conf_bar, ref.conf_bar, c.close_bar)
                  if x is not None], default=None)
        is_enter = (c.enter_seg is not None and 0 <= c.enter_seg < len(parts)
                    and ref is parts[c.enter_seg])
        out.append(DivergenceV9(
            idx=len(out), level=c.level, level_num=c.level_num,
            kind="CONSOLIDATION", direction=leave.direction,
            action=ac["action"], is_first_class=False,
            state="CONFIRMED" if cb is not None else "CANDIDATE",
            back_seg=leave, ref_seg=ref, center=c, trend=None,
            r_amp=f.get("r_amp"), r_slope=f.get("r_slope"),
            r_area=f.get("r_area"), macd_half_ok=f.get("macd_half_ok"),
            tolerance=tol, confirm_bar=cb, extreme=leave.end_px,
            invalidation=(f"若价格突破 {leave.end_px:.2f} "
                          f"{'向上' if leave.direction == 'up' else '向下'}"
                          "则本背驰失效"),
            context=ac["context"],
            evidence={"compare": "进入段" if is_enter else "最近同向段",
                      "force": f}))
    return out


# ------------------------------------------------------------------ 区间套

NEST_STOPS = {
    "no_structure": "结构不能再分",
    "min_level": "已到最小级别",
    "no_inner": "内部找不到该级别背驰段",
}


def nest_divergence(parent: PartV9, levels: Dict[int, Sequence[PartV9]],
                    macd: Any = None, tol: float = 0.10,
                    min_tier: int = TIER_KLINE) -> Dict[str, Any]:
    """从已成立背驰段向下找承担衰竭的末段。

    只允许三个停止理由；找不到子级别背驰时返回父段极值点，父背驰仍然成立。
    """
    chain: List[Dict[str, Any]] = []
    cur = parent
    cur_tier = parent.tier
    stop_key = "no_inner"
    point = parent.end_px
    observation = bool(parent.tentative or parent.conf_bar is None)
    while True:
        child_tier = cur_tier - 1
        if child_tier < min_tier:
            stop_key = "min_level"
            break
        pool = list(levels.get(child_tier, []))
        kids = [p for p in pool
                if p.start_bar >= cur.start_bar and p.end_bar <= cur.end_bar
                and p.direction == cur.direction
                and (p.start_bar, p.end_bar) != (cur.start_bar, cur.end_bar)]
        if not kids:
            stop_key = "no_structure" if not pool else "no_inner"
            break
        last = kids[-1]
        prev = kids[-2] if len(kids) >= 2 else None
        if prev is None:
            stop_key = "no_inner"
            break
        f = force_ratio(last, prev, macd, tol)
        if not f.get("weakened"):
            stop_key = "no_inner"
            break
        # 严格包含 + 级别逐级 -1
        if not (last.start_bar >= cur.start_bar and last.end_bar <= cur.end_bar):
            stop_key = "no_structure"
            break
        chain.append({
            "tier": child_tier,
            "level": last.level,
            "start_bar": last.start_bar,
            "end_bar": last.end_bar,
            "extreme": last.end_px,
            "r_amp": f.get("r_amp"),
            "r_slope": f.get("r_slope"),
            "observation": bool(last.tentative or last.conf_bar is None),
            "invalid_if": (f"若价格突破 {last.end_px:.2f} "
                           f"{'向上' if last.direction == 'up' else '向下'}"
                           "则本层背驰失效"),
        })
        observation = observation or bool(last.tentative or last.conf_bar is None)
        cur, cur_tier = last, child_tier
        point = last.end_px
        if child_tier <= min_tier:
            stop_key = "min_level"
            break
    return {
        "valid": True,
        "point": point,
        "direction": parent.direction,
        "stop_reason": NEST_STOPS[stop_key],
        "stop_key": stop_key,
        "observation": observation,
        "chain": chain,
        "parent": {"tier": parent.tier, "level": parent.level,
                   "start_bar": parent.start_bar, "end_bar": parent.end_bar,
                   "extreme": parent.end_px,
                   "invalid_if": (f"若价格突破 {parent.end_px:.2f} "
                                  f"{'向上' if parent.direction == 'up' else '向下'}"
                                  "则父背驰失效")},
    }


# ------------------------------------------------------------------ 级别断言

def assert_level_contract(bis: Sequence[Any],
                          centers: Sequence[CenterV9],
                          trends: Sequence[TrendV9],
                          rung_levels: Optional[Sequence[Dict[str, Any]]] = None
                          ) -> List[Dict[str, Any]]:
    """运行时断言：笔 null、中枢=零件+1、走势=所含最高中枢。"""
    report: List[Dict[str, Any]] = []

    bad_bi = [getattr(b, "idx", k) for k, b in enumerate(bis)
              if getattr(b, "level", None) is not None]
    report.append({"name": "笔 level 恒为 null", "checked": len(bis),
                   "failed": len(bad_bi),
                   "detail": "" if not bad_bi else f"非 null: {bad_bi[:8]}",
                   "ok": not bad_bi})
    if bad_bi:
        raise V9Error(f"笔 level 必须为 null：{bad_bi[:8]}")

    bad_c = [c.idx for c in centers if c.level_num != c.part_level_num + 1]
    report.append({"name": "中枢 level = 零件 level + 1",
                   "checked": len(centers), "failed": len(bad_c),
                   "detail": "" if not bad_c else f"不符: {bad_c[:8]}",
                   "ok": not bad_c})
    if bad_c:
        raise V9Error(f"中枢级别不等于零件级别+1：{bad_c[:8]}")

    bad_seg_center = [c.idx for c in centers
                      if c.part_kind == SEG and c.level != "SL2"]
    report.append({"name": "1 分钟线段中枢是 SL2（5 分钟），不是 SL1",
                   "checked": sum(1 for c in centers if c.part_kind == SEG),
                   "failed": len(bad_seg_center),
                   "detail": "" if not bad_seg_center else f"错标: {bad_seg_center[:8]}",
                   "ok": not bad_seg_center})
    if bad_seg_center:
        raise V9Error(f"线段中枢级别错位：{bad_seg_center[:8]}")

    bad_bi_part = [c.idx for c in centers if c.part_kind == BI]
    report.append({"name": "笔不能作中枢零件", "checked": len(centers),
                   "failed": len(bad_bi_part),
                   "detail": "" if not bad_bi_part else f"违规: {bad_bi_part[:8]}",
                   "ok": not bad_bi_part})
    if bad_bi_part:
        raise V9Error(f"笔被用作中枢零件：{bad_bi_part[:8]}")

    bad_t = [t.idx for t in trends
             if t.centers and t.level_num != max(c.level_num for c in t.centers)]
    report.append({"name": "走势 level = 所含最高中枢级别",
                   "checked": len(trends), "failed": len(bad_t),
                   "detail": "" if not bad_t else f"不符: {bad_t[:8]}",
                   "ok": not bad_t})
    if bad_t:
        raise V9Error(f"走势级别不等于所含最高中枢级别：{bad_t[:8]}")

    if rung_levels is not None:
        bad_r = [r["idx"] for r in rung_levels if not r.get("ok", True)]
        report.append({"name": "走势段 level = 所含最高中枢级别",
                       "checked": len(rung_levels), "failed": len(bad_r),
                       "detail": "" if not bad_r else f"不符: {bad_r[:8]}",
                       "ok": not bad_r})
        if bad_r:
            raise V9Error(f"走势段级别标注错误：{bad_r[:8]}")
    return report


def tag_rung_levels(rungs: Sequence[PartV9],
                    centers: Sequence[CenterV9]) -> List[Dict[str, Any]]:
    """给走势段标注：level = 所含最高中枢级别。"""
    out: List[Dict[str, Any]] = []
    for r in rungs:
        inside = [c for c in centers
                  if c.start_bar >= r.start_bar and c.end_bar <= r.end_bar]
        if not inside:
            r.level = None
            out.append({"idx": r.idx, "level": None, "level_num": None,
                        "centers": [], "ok": True,
                        "reason": "段内无中枢，level 未定义"})
            continue
        lv = max(c.level_num for c in inside)
        expected = LEVEL_NAME.get(lv)
        actual = r.level
        ok = (r.level_num == lv)
        r.level = expected
        out.append({"idx": r.idx, "level": expected, "level_num": lv,
                    "centers": [c.idx for c in inside], "ok": ok,
                    "actual_level": actual, "expected_level": expected})
    return out


# ------------------------------------------------------------------ 当下

def current_judgement(centers: Sequence[CenterV9],
                      parts: Sequence[PartV9], levels: Dict[int, Sequence[PartV9]],
                      macd: Any = None, tol: float = 0.10) -> Dict[str, Any]:
    if not centers:
        return {"satisfied": False, "reason": "无中枢"}
    c = centers[-1]
    if c.leave_seg is None or c.leave_seg >= len(parts):
        return {"satisfied": False, "reason": "最后中枢仍在延伸，无离开段",
                "center": c.idx, "level": c.level}
    leave = parts[c.leave_seg]
    ref = _same_dir_ref(parts, c, c.leave_seg, leave.direction)
    f = force_ratio(leave, ref, macd, tol)
    inner = nest_divergence(leave, levels, macd, tol)
    # 背驰段内部也背驰，才视为“当下”满足
    internal_weaker = any(x.get("r_amp") is not None for x in inner.get("chain", []))
    return {
        "satisfied": bool(f.get("weakened") and internal_weaker),
        "center": c.idx, "level": c.level, "leave": leave.to_dict(),
        "ref": None if ref is None else ref.to_dict(),
        "r_amp": f.get("r_amp"), "r_slope": f.get("r_slope"),
        "r_area": f.get("r_area"), "macd_half_ok": f.get("macd_half_ok"),
        "internal_weaker": internal_weaker,
        "action": (classify_action("CONSOLIDATION", leave.direction, c.direction)
                   ["action"] if f.get("weakened") else "无"),
        "invalidation": f"若价格突破 {leave.end_px:.2f} 则当下判断失效",
        "nest_stop": inner.get("stop_reason"),
    }
