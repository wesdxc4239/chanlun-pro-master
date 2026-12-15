"""v7.0 数据模型：K 线、合并 K 线、分型、笔、中枢、类中枢。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass
class Bar:
    i: int
    ts: str
    o: float
    h: float
    l: float
    c: float
    v: float = 0.0

    @property
    def dt(self) -> datetime:
        return datetime.fromisoformat(self.ts)

    def to_dict(self) -> Dict[str, Any]:
        return {"i": self.i, "ts": self.ts, "o": self.o, "h": self.h,
                "l": self.l, "c": self.c, "v": self.v}


@dataclass
class MergedBar:
    index: int
    high: float
    low: float
    src_start: int
    src_end: int
    high_src: int
    low_src: int
    direction: str = "none"
    sealed_at: Optional[int] = None
    group_size: int = 1

    @property
    def sealed(self) -> bool:
        return self.sealed_at is not None


@dataclass
class Fractal:
    kind: str                  # top / bottom
    m_idx: int
    price: float
    extreme_src: int
    confirm_bar: int
    born_bar: int

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "m_idx": self.m_idx, "price": self.price,
                "extreme_src": self.extreme_src, "confirm_bar": self.confirm_bar}


@dataclass
class Bi:
    idx: int
    level: str
    direction: str             # up / down
    start_bar: int
    end_bar: int
    start_px: float
    end_px: float
    conf_bar: int
    tentative: bool = False
    start_fx_m: int = -1
    end_fx_m: int = -1
    seg_high: Optional[float] = None
    seg_low: Optional[float] = None

    @property
    def high(self) -> float:
        if self.seg_high is not None:
            return self.seg_high
        return max(self.start_px, self.end_px)

    @property
    def low(self) -> float:
        if self.seg_low is not None:
            return self.seg_low
        return min(self.start_px, self.end_px)

    @property
    def amp(self) -> float:
        return abs(self.end_px - self.start_px)

    @property
    def bars(self) -> int:
        return self.end_bar - self.start_bar + 1

    def to_dict(self) -> Dict[str, Any]:
        return {"idx": self.idx, "level": self.level, "dir": self.direction,
                "start_bar": self.start_bar, "end_bar": self.end_bar,
                "start_px": round(self.start_px, 6), "end_px": round(self.end_px, 6),
                "high": round(self.high, 6), "low": round(self.low, 6),
                "conf_bar": self.conf_bar, "tentative": self.tentative}


@dataclass
class Center:
    idx: int
    level: str
    direction: str
    seg_start: int
    seg_end: int
    start_bar: int
    end_bar: int
    zg: float
    zd: float
    gg: float
    dd: float
    enter_seg: Optional[int] = None
    dep_seg: Optional[int] = None
    close_conf_bar: Optional[int] = None
    # v8 增补（带默认值，不破坏 v7 构造）：粒度标签 / 实时可用时刻 / 首末段价格
    granularity: str = "G2"
    open_bar: Optional[int] = None
    start_px: float = 0.0
    end_px: float = 0.0

    @property
    def key(self) -> str:
        return f"C{self.idx}"

    @property
    def closed(self) -> bool:
        return self.close_conf_bar is not None

    def overlaps(self, hi: float, lo: float) -> bool:
        return not (hi < self.zd or lo > self.zg)

    def to_dict(self) -> Dict[str, Any]:
        return {"idx": self.idx, "level": self.level, "direction": self.direction,
                "seg_start": self.seg_start, "seg_end": self.seg_end,
                "start_bar": self.start_bar, "end_bar": self.end_bar,
                "zg": round(self.zg, 6), "zd": round(self.zd, 6),
                "gg": round(self.gg, 6), "dd": round(self.dd, 6),
                "enter_seg": self.enter_seg, "dep_seg": self.dep_seg,
                "close_conf_bar": self.close_conf_bar,
                "granularity": self.granularity, "open_bar": self.open_bar,
                "start_px": round(self.start_px, 6),
                "end_px": round(self.end_px, 6)}


@dataclass
class ClassCenter:
    """3 根合并 K 线重叠的类中枢（L0），用于区间套锚点与终止。"""
    idx: int
    start_bar: int
    end_bar: int
    zg: float
    zd: float
    confirm_bar: Optional[int]
    anchor_growing: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {"idx": self.idx, "start_bar": self.start_bar, "end_bar": self.end_bar,
                "zg": round(self.zg, 6), "zd": round(self.zd, 6),
                "confirm_bar": self.confirm_bar,
                "anchor_growing": self.anchor_growing}


@dataclass
class Structure:
    level: str
    bars: List[Bar]
    period: str = "1m"
    merged: List[MergedBar] = field(default_factory=list)
    fractals: List[Fractal] = field(default_factory=list)
    bis: List[Bi] = field(default_factory=list)
    centers: List[Center] = field(default_factory=list)
    class_centers: List[ClassCenter] = field(default_factory=list)
    active_bi: Optional[Bi] = None

    # ---- causal views ----
    def usable_bis(self, t: int) -> List[Bi]:
        return [b for b in self.bis if b.conf_bar < t]

    def usable_centers(self, t: int) -> List[Center]:
        return [c for c in self.centers if c.close_conf_bar is not None and c.close_conf_bar < t]

    def latest_center(self, t: int) -> Optional[Center]:
        cs = self.usable_centers(t)
        return cs[-1] if cs else None

    def class_centers_in(self, bar_from: int, bar_to: int, t: int) -> List[ClassCenter]:
        return [c for c in self.class_centers
                if c.start_bar >= bar_from and c.start_bar <= bar_to
                and (c.confirm_bar is None or c.confirm_bar <= t)]

    def to_dict(self) -> Dict[str, Any]:
        return {"level": self.level,
                "bis": [b.to_dict() for b in self.bis],
                "centers": [c.to_dict() for c in self.centers],
                "class_centers": [c.to_dict() for c in self.class_centers]}


CONFIG_LEVEL_PERIOD_MAP = {
    "L0": "笔/类中枢",
    "L1": "线段",
    "L2": "走势段",
    "L3": "更高级走势段",
}
