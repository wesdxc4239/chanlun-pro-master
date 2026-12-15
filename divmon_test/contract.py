"""M1 级别适配器 + M2 结构校验器（测试型，只读）。

原文依据：
- 数据契约：输入 bars / structure / operation_level / level_period_map / params；
  structure.type ∈ {BI, SEG, SEG_CENTER, TREND_SEG, TREND_CENTER}，level ∈ {L0, L1, ...}。
- M1：直接消费上游递归结构，不做 K 线周期聚合，不重算笔/线段/中枢/走势段；
  校验递归链（高级中枢由 ≥3 个低一级走势段重叠构成；走势段由 ≥3 笔构成）；
  每层带 level 与 parent/child，缺失 → STRUCTURE_WARNING 并暂停该支；
  "周线以上"等表述一律查 level_period_map，禁止用 MACD 参数放大推断级别。
- M2：线段必须被线段破坏才算真破坏；背驰段判定前该段必须已被同级别走势段破坏
  （走势完成），未完成只能候选态；精度预设全程一致。
- 反幻想 1：只用 bars 与 structure 实际存在的数据，缺失声明"数据不足，无法判定"。

本文件不改动任何上游文件；上游中枢（SEG_CENTER）直接采用快照结果，
只有走势段中枢（TREND_CENTER）与笔级中枢在模块内派生（快照未提供该层）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------- 参数（v6.0 §1）

DEFAULT_LEVEL_PERIOD_MAP: Dict[str, str] = {
    "L0": "笔",
    "L1": "线段",
    "L2": "走势段",
    "L3": "更高级走势段",
}

DEFAULT_MACD_TIERS: Dict[str, Tuple[int, int, int]] = {
    "L0": (12, 26, 9),        # 笔：以 L1 基准参数（v6.0 参数档自 L1 起，L0 复用最细档）
    "L1": (12, 26, 9),
    "L2": (60, 130, 45),
    "L3": (300, 650, 225),
}

LEVEL_ORDER = {"L0": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4}


@dataclass(frozen=True)
class Params:
    """全部参数显式列出（v6.0 §1，反幻想 5：不得静默改动）。

    权重和 = 1.10，合成时**必须归一化**（除以 1.10，v6.0 §6.1 / 反幻想 20）。
    """

    operation_level: str = "L1"
    level_period_map: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LEVEL_PERIOD_MAP))
    W_AMP: float = 0.35
    W_SLOPE: float = 0.30
    W_TIME: float = 0.20
    W_CTR: float = 0.25
    EPS: float = 0.05                    # 中性带半宽，仅下侧生效（R<1-EPS 才衰竭）
    MIN_BARS_FOR_FORCE: int = 3          # 段内 K 线少于此值不做力度判定
    MACD_TIERS: Dict[str, Tuple[int, int, int]] = field(
        default_factory=lambda: dict(DEFAULT_MACD_TIERS))
    MACD_WARMUP_MULT: int = 3            # 预热 = max(3×slow, 120) 根
    MACD_EXTRAPOLATE: float = 2.0        # 未完成段面积外推倍数（仅柱高减速时启用）
    MAX_DEPTH: int = 3                   # 区间套最大递归深度
    RETURN_WINDOWS: Tuple[int, ...] = (30, 60, 120)
    RETURN_TO_CENTER_WINDOW: int = 240

    @property
    def weights(self) -> Tuple[float, float, float, float]:
        return (self.W_AMP, self.W_SLOPE, self.W_TIME, self.W_CTR)

    @property
    def weight_sum(self) -> float:
        return self.W_AMP + self.W_SLOPE + self.W_TIME + self.W_CTR

    def macd_params(self, level: str) -> Tuple[int, int, int]:
        """MACD 参数档由比较对所属**走势级别**决定（v6.0 §6.4.1），与 K 线周期无关。"""
        if level in self.MACD_TIERS:
            return self.MACD_TIERS[level]
        k = LEVEL_ORDER.get(level, 1)
        base = self.MACD_TIERS.get("L1", (12, 26, 9))
        m = 5 ** max(0, k - 1)
        return (base[0] * m, base[1] * m, base[2] * m)

    def level_rank(self, level: str) -> int:
        return LEVEL_ORDER.get(level, -1)

    def is_weekly_or_above(self, level: str) -> bool:
        """查 level_period_map 判"周线以上"（§7.2.5 / §2.4）；默认映射全为结构级别，返回 False。"""
        label = self.level_period_map.get(level, "")
        return ("周" in label) or ("月" in label) or ("季" in label) or ("年" in label)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation_level": self.operation_level,
            "level_period_map": dict(self.level_period_map),
            "weights": {"w_amp": self.W_AMP, "w_slope": self.W_SLOPE,
                        "w_time": self.W_TIME, "w_ctr": self.W_CTR,
                        "sum": round(self.weight_sum, 4)},
            "eps": self.EPS,
            "min_bars_for_force": self.MIN_BARS_FOR_FORCE,
            "macd_tiers": {k: list(v) for k, v in self.MACD_TIERS.items()},
            "macd_warmup_mult": self.MACD_WARMUP_MULT,
            "macd_extrapolate": self.MACD_EXTRAPOLATE,
            "max_depth": self.MAX_DEPTH,
            "return_windows": list(self.RETURN_WINDOWS),
            "return_to_center_window": self.RETURN_TO_CENTER_WINDOW,
        }

    def period_label(self, level: str) -> str:
        """级别 → 周期/结构标签一律查表，禁止硬编码（v6.0 §2.4）。"""
        return self.level_period_map.get(level, "未知级别(不在 level_period_map)")


# ---------------------------------------------------------------- 结构对象

@dataclass
class Element:
    """统一构件（BI / SEG / TREND_SEG）。"""

    idx: int
    type: str
    level: str
    direction: str
    start_price: float
    end_price: float
    start_bar: int
    end_bar: int
    start_dt: datetime
    end_dt: datetime
    high: float
    low: float
    completed: bool
    tentative: bool
    child_range: Optional[Tuple[int, int]] = None   # 低一级构件的下标闭区间
    parent_id: Optional[str] = None

    @property
    def amp(self) -> float:
        return abs(self.end_price - self.start_price)

    @property
    def bar_count(self) -> int:
        return abs(self.end_bar - self.start_bar) + 1

    def key(self) -> str:
        return f"{self.type}#{self.idx}"


@dataclass
class ThirdPoint:
    kind: str            # buy3 / sell3
    seg_idx: int         # 构成三类点的那一段（同级元素下标）
    price: float
    edge: float
    bar: int


@dataclass
class Center:
    """中枢（SEG_CENTER 或派生 TREND_CENTER）。"""

    idx: int
    level: str
    direction: str
    zg: float
    zd: float
    gg: float
    dd: float
    start_idx: int
    end_idx: int
    enter_idx: Optional[int]
    leave_idx: Optional[int]
    third_point: Optional[ThirdPoint]
    closed: bool
    confirmed_bar: int
    source: str = "upstream"      # upstream / derived

    @property
    def key(self) -> str:
        return f"{self.level}C#{self.idx}"

    def overlaps_band(self, other: "Center", band: str = "gg") -> bool:
        if band == "gg":
            return not (self.gg < other.dd or other.gg < self.dd)
        return not (self.zg < other.zd or other.zg < self.zd)


@dataclass
class View:
    """某一级别的只读视图：元素序列 + 该级中枢。"""

    name: str
    level: str
    elements: List[Element]
    centers: List[Center]

    def element(self, idx: int) -> Optional[Element]:
        for e in self.elements:
            if e.idx == idx:
                return e
        return None

    def position(self, idx: int) -> int:
        for i, e in enumerate(self.elements):
            if e.idx == idx:
                return i
        return -1


# ---------------------------------------------------------------- 构建

def _scan_extreme(bars, i0: int, i1: int) -> Tuple[float, float]:
    lo_i, hi_i = sorted((max(0, i0), min(len(bars) - 1, i1)))
    hi = max(bars[j].high for j in range(lo_i, hi_i + 1))
    lo = min(bars[j].low for j in range(lo_i, hi_i + 1))
    return hi, lo


def _make_element(d: Dict[str, Any], typ: str, level: str, bars) -> Element:
    s, e = d["start"], d["end"]
    sb, eb = int(s["extreme_src"]), int(e["extreme_src"])
    hi, lo = _scan_extreme(bars, sb, eb)
    return Element(
        idx=int(d["idx"]),
        type=typ,
        level=level,
        direction=d["direction"],
        start_price=float(s["price"]),
        end_price=float(e["price"]),
        start_bar=sb,
        end_bar=eb,
        start_dt=bars[sb].dt,
        end_dt=bars[eb].dt,
        high=hi,
        low=lo,
        completed=not bool(d.get("tentative", True)),
        tentative=bool(d.get("tentative", True)),
    )


def _center_from_pivot(p: Dict[str, Any], elements: List[Element], bars) -> Center:
    ev = p.get("evidence") or {}
    tp_raw = ev.get("third_point")
    tp = None
    if tp_raw:
        bar = int(tp_raw.get("src", -1))
        if 0 <= bar < len(bars):
            tp = ThirdPoint(
                kind="buy3" if tp_raw["kind"] in ("buy3", "三买") else "sell3",
                seg_idx=int(tp_raw["seg"]),
                price=float(tp_raw["price"]),
                edge=float(tp_raw["edge"]),
                bar=bar,
            )
    leave = p.get("leave_seg")
    closed = p.get("state") != "extending" and leave is not None
    cb = p.get("confirmed_at")
    if cb is None:
        end_el = next((x for x in elements if x.idx == int(p["seg_end"])), None)
        cb = end_el.end_bar if end_el is not None else 0
    return Center(
        idx=int(p["idx"]),
        level="L1",
        direction=p["direction"],
        zg=float(p["zg"]),
        zd=float(p["zd"]),
        gg=float(p["gg"]),
        dd=float(p["dd"]),
        start_idx=int(p["seg_start"]),
        end_idx=int(p["seg_end"]),
        enter_idx=(int(p["enter_seg"]) if p.get("enter_seg") is not None else None),
        leave_idx=(int(leave) if leave is not None else None),
        third_point=tp,
        closed=bool(closed),
        confirmed_bar=int(cb),
        source="upstream",
    )


def derive_centers(elements: Sequence[Element], level: str) -> List[Center]:
    """按 M0/中枢口径派生中枢：期初三根连续重叠锁区间，完全离开即封口。

    原文依据：M0 趋势的 a+A+b+B+c 需要 A、B 两个同级别中枢；本系统快照只提供线段
    中枢，走势段中枢与笔级中枢由本函数按**与线段中枢同一规则**派生（不重算线段/笔）。
    封口条件 = 后续元素完全落在 [ZD, ZG] 之外（三类买卖点成立），与 pivot.py 同规则。
    """
    out: List[Center] = []
    n = len(elements)
    s = 1  # 需要进入段
    while s + 2 < n:
        win = elements[s:s + 3]
        zg = min(e.high for e in win)
        zd = max(e.low for e in win)
        if zg <= zd:
            s += 1
            continue
        end = s + 2
        leave = None
        j = s + 3
        while j < n:
            e = elements[j]
            if e.low > zg or e.high < zd:
                leave = j
                break
            end = j
            j += 1
        tp = None
        if leave is not None:
            lv = elements[leave]
            if lv.low > zg:
                tp = ThirdPoint("buy3", lv.idx, lv.low, zg, lv.end_bar)
            else:
                tp = ThirdPoint("sell3", lv.idx, lv.high, zd, lv.end_bar)
        seg = elements[s:end + 1]
        out.append(Center(
            idx=len(out),
            level=level,
            direction=elements[s - 1].direction,
            zg=zg, zd=zd,
            gg=max(e.high for e in seg),
            dd=min(e.low for e in seg),
            start_idx=elements[s].idx,
            end_idx=elements[end].idx,
            enter_idx=elements[s - 1].idx,
            leave_idx=(elements[leave].idx if leave is not None else None),
            third_point=tp,
            closed=leave is not None,
            confirmed_bar=(elements[end].end_bar if leave is not None else elements[-1].end_bar),
            source="derived",
        ))
        s = leave if leave is not None else n
    return out


def build_views(snapshot: Dict[str, Any], bars) -> Dict[str, View]:
    """构建 L0/L1/L2 三个只读视图。"""
    bis_d = snapshot.get("bis") or []
    segs_d = snapshot.get("segments") or []
    rungs_d = snapshot.get("rungs") or []
    pivots_d = snapshot.get("pivots") or []

    v0_elems = [_make_element(d, "BI", "L0", bars) for d in bis_d]
    v1_elems = [_make_element(d, "SEG", "L1", bars) for d in segs_d]
    v2_elems = [_make_element(d, "TREND_SEG", "L2", bars) for d in rungs_d]

    # 低一级构件范围，用于 M2 递归链校验与 M6 区间套
    for d, e in zip(segs_d, v1_elems):
        e.child_range = (int(d["bi_start"]), int(d["bi_end"]))
    for d, e in zip(rungs_d, v2_elems):
        e.child_range = (int(d["seg_start"]), int(d["seg_end"]))

    v0 = View("V0", "L0", v0_elems, derive_centers(v0_elems, "L0"))
    v1 = View("V1", "L1", v1_elems, [_center_from_pivot(p, v1_elems, bars) for p in pivots_d])
    v2 = View("V2", "L2", v2_elems, derive_centers(v2_elems, "L2"))
    return {"L0": v0, "L1": v1, "L2": v2}


def restrict_view(view: View, i0: int, i1: int) -> View:
    """按元素下标闭区间裁剪视图并重建该区间中枢（区间套的"次级别内部视图"）。

    只裁剪已存在的元素，不回看、不重算上游笔/线段/走势段本身。
    """
    elems = [e for e in view.elements if i0 <= e.idx <= i1]
    return View(f"{view.name}[{i0}-{i1}]", view.level, elems, derive_centers(elems, view.level))


# ---------------------------------------------------------------- 因果回放辅助

def growing_copy(el: Element, t: int, bars) -> Element:
    """把未完成元素按"截至第 t 根 K 线"截断为生长段（§6.6：只报已走出的力度）。

    P1 取第 t 根收盘价；H/L 取 [start_bar, t] 的实际极值；T 取已走根数。
    """
    sb = max(0, el.start_bar)
    eb = max(sb, min(int(t), len(bars) - 1))
    hi = max(bars[j].high for j in range(sb, eb + 1))
    lo = min(bars[j].low for j in range(sb, eb + 1))
    return Element(
        idx=el.idx, type=el.type, level=el.level, direction=el.direction,
        start_price=el.start_price, end_price=bars[eb].close,
        start_bar=sb, end_bar=eb, start_dt=bars[sb].dt, end_dt=bars[eb].dt,
        high=hi, low=lo, completed=False, tentative=True,
        child_range=el.child_range, parent_id=el.parent_id,
    )


def element_seg_input(el: Element) -> Dict[str, Any]:
    """v6.0 §6.1 段属性：P0/P1/H/L/T。"""
    return {"idx": el.idx, "direction": el.direction,
            "P0": round(el.start_price, 4), "P1": round(el.end_price, 4),
            "H": round(el.high, 4), "L": round(el.low, 4),
            "T": int(el.bar_count), "start_bar": el.start_bar, "end_bar": el.end_bar,
            "completed": el.completed}


def center_known_bar(view: View, ctr: Center) -> int:
    """中枢对因果回放"已知"的时点 = 封口段（leave）结束的那根 K 线。

    未封口（leave 缺失）返回 -1，表示不可用（§7.2.3 要求"已完成中枢"）。
    """
    if not ctr.closed or ctr.leave_idx is None:
        return -1
    e = view.element(ctr.leave_idx)
    return -1 if e is None else int(e.end_bar)


# ---------------------------------------------------------------- M2 结构校验

def validate_chain(snapshot: Dict[str, Any], views: Dict[str, View]) -> List[Dict[str, Any]]:
    """校验递归链，返回 STRUCTURE_WARNING 列表（不中断，仅暂停对应支的迁移）。"""
    warnings: List[Dict[str, Any]] = []

    def warn(level: str, ref: str, reason: str) -> None:
        warnings.append({
            "event_type": "STRUCTURE_WARNING",
            "level": level,
            "pair": ref,
            "reason": reason,
            "state": "PAUSED",
        })

    bis_n = len(snapshot.get("bis") or [])
    segs_n = len(snapshot.get("segments") or [])
    segs = snapshot.get("segments") or []
    rungs = snapshot.get("rungs") or []

    # 走势段由 ≥3 笔构成；线段由 ≥3 笔构成
    for s in segs:
        if int(s.get("bi_count", 0)) < 3:
            warn("L1", f"SEG#{s['idx']}", f"线段 bi_count={s.get('bi_count')} < 3")
        i0, i1 = int(s.get("bi_start", -1)), int(s.get("bi_end", -1))
        if not (0 <= i0 <= i1 < bis_n):
            warn("L1", f"SEG#{s['idx']}", f"child_range=[{i0},{i1}] 越界（bis={bis_n}）")
    for r in rungs:
        if int(r.get("seg_count", 0)) < 3:
            warn("L2", f"TREND_SEG#{r['idx']}", f"seg_count={r.get('seg_count')} < 3")
        i0, i1 = int(r.get("seg_start", -1)), int(r.get("seg_end", -1))
        if not (0 <= i0 <= i1 < segs_n):
            warn("L2", f"TREND_SEG#{r['idx']}", f"child_range=[{i0},{i1}] 越界（segs={segs_n}）")

    # 高级中枢由 ≥3 个低一级走势段重叠构成
    for lv, v in views.items():
        for c in v.centers:
            n = len([e for e in v.elements if c.start_idx <= e.idx <= c.end_idx])
            if n < 3:
                warn(lv, c.key, f"中枢构成元素 {n} < 3")

    # parent/child 缺失
    for e in views["L1"].elements:
        if e.child_range is None:
            warn("L1", e.key(), "缺少 child_range（无法递归到笔级）")
    for e in views["L2"].elements:
        if e.child_range is None:
            warn("L2", e.key(), "缺少 child_range（无法递归到线段级）")
    return warnings


def data_gaps(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """缺口只记录证据（M2：顺原笔含于该笔；逆势突发缺口可独立成段——上游已处理）。"""
    segs = snapshot.get("segments") or []
    gapped = [s["idx"] for s in segs if s.get("gap")]
    closed = [s["idx"] for s in segs if s.get("gap") and s.get("gap_closed")]
    return {"gap_segments": gapped, "gap_closed_segments": closed, "gap_count": len(gapped)}
