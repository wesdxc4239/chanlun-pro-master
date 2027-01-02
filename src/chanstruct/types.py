"""结构对象模型。

统一约定（缠论结构会被后续K线改写，这是能否实盘的分水岭）：
- born_at      : 结构第一次可被观察到的最小级别K线索引（bar.index）
- confirmed_at : 结构不再可能被改写时的K线索引；None 表示仍未确认
- tentative    : True 表示未确认，可被后续K线改写

只有 tentative=False 的结构允许参与信号输出。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


def _dt(v: Optional[datetime]) -> Optional[str]:
    return v.isoformat() if isinstance(v, datetime) else v


@dataclass
class Bar:
    """上游最小级别K线。只做数据承载，不含任何缠论语义。"""

    dt: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    symbol: str = ""
    freq: str = "1m"
    index: int = -1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "dt": _dt(self.dt),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "symbol": self.symbol,
            "freq": self.freq,
        }


@dataclass
class MergedBar:
    """包含处理后的K线。只保留 high/low（以及溯源信息）。

    成交量/开/收/MACD 一律不合并：指标永远用原始 Bar 序列计算。
    """

    index: int                      # 在合并序列中的下标
    high: float
    low: float
    dt: datetime                    # 合并组内最后一根原始K线的 datetime
    src_start: int                  # 合并组首根原始K线 index
    src_end: int                    # 合并组末根原始K线 index
    high_src: int                   # 贡献 high 的原始K线 index
    low_src: int                    # 贡献 low 的原始K线 index
    direction: str = "none"         # 处理该合并组时使用的方向: up/down/none
    sealed_at: Optional[int] = None  # 该合并K线不再变化时的原始K线 index
    group_size: int = 1

    @property
    def sealed(self) -> bool:
        return self.sealed_at is not None

    @property
    def high_src_dt(self) -> datetime:
        return self.dt

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "high": self.high,
            "low": self.low,
            "dt": _dt(self.dt),
            "src_start": self.src_start,
            "src_end": self.src_end,
            "high_src": self.high_src,
            "low_src": self.low_src,
            "direction": self.direction,
            "sealed_at": self.sealed_at,
            "group_size": self.group_size,
        }


@dataclass
class Endpoint:
    """笔/线段的端点。同时保留"分型中心"和"极值原始K线"两个坐标：

    - m_idx / dt / src_idx   : 分型中心（合并K线的下标/时间/原始K线）
    - price / extreme_src / extreme_dt : 该分型真正取到的极值价与对应原始K线
    两者可能不同（包含处理后极值可能落在更早的原始K线上，例如规格里"底分型在 07-21，
    实际低点在 07-20"）。
    """

    kind: str
    m_idx: int
    src_idx: int
    dt: datetime
    price: float
    extreme_src: int
    extreme_dt: datetime

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "m_idx": self.m_idx,
            "src_idx": self.src_idx,
            "dt": _dt(self.dt),
            "price": self.price,
            "extreme_src": self.extreme_src,
            "extreme_dt": _dt(self.extreme_dt),
        }


@dataclass
class Fractal:
    """K线分型（由无包含关系的三根合并K线构成）。"""

    kind: str                       # 'top' | 'bottom'
    m_idx: int
    dt: datetime
    src_idx: int
    src_start: int                  # 分型中心那根合并K线覆盖的首根原始K线
    price: float
    extreme_src: int
    extreme_dt: datetime
    bar_indices: List[int] = field(default_factory=list)  # 三根合并K线覆盖的原始K线
    born_at: int = -1
    confirmed_at: Optional[int] = None
    tentative: bool = True
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_endpoint(self) -> Endpoint:
        return Endpoint(
            kind=self.kind,
            m_idx=self.m_idx,
            src_idx=self.src_idx,
            dt=self.dt,
            price=self.price,
            extreme_src=self.extreme_src,
            extreme_dt=self.extreme_dt,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "m_idx": self.m_idx,
            "dt": _dt(self.dt),
            "src_idx": self.src_idx,
            "src_start": self.src_start,
            "price": self.price,
            "extreme_src": self.extreme_src,
            "extreme_dt": _dt(self.extreme_dt),
            "bar_indices": list(self.bar_indices),
            "born_at": self.born_at,
            "confirmed_at": self.confirmed_at,
            "tentative": self.tentative,
            "evidence": self.evidence,
        }


@dataclass
class Bi:
    """笔。"""

    idx: int
    direction: str                   # 'up' | 'down'
    start: Endpoint
    end: Endpoint
    merged_span: int                 # 端点间合并K线根数（含端点，老笔口径）
    raw_span: int                    # 端点间原始K线根数（含端点，新笔口径）
    rule: str                        # 'old' | 'new'
    born_at: int = -1
    confirmed_at: Optional[int] = None
    tentative: bool = True
    extended: bool = False           # 是否发生过同向顺延
    standardized: bool = False       # 是否发生过回溯标准化
    is_gap_pen: bool = False         # R 类缺口笔（缺口本身成笔，豁免最小间隔）
    pending_chain: List[Dict[str, Any]] = field(default_factory=list)
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def high(self) -> float:
        return max(self.start.price, self.end.price)

    @property
    def low(self) -> float:
        return min(self.start.price, self.end.price)

    @property
    def amplitude(self) -> float:
        return abs(self.end.price - self.start.price)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx,
            "direction": self.direction,
            "start": self.start.to_dict(),
            "end": self.end.to_dict(),
            "merged_span": self.merged_span,
            "raw_span": self.raw_span,
            "rule": self.rule,
            "born_at": self.born_at,
            "confirmed_at": self.confirmed_at,
            "tentative": self.tentative,
            "extended": self.extended,
            "standardized": self.standardized,
            "is_gap_pen": self.is_gap_pen,
            "pending_chain": self.pending_chain,
            "evidence": self.evidence,
        }


@dataclass
class FeatureElement:
    """特征序列元素 = 与所判线段反向的一笔。"""

    idx: int
    bi_idx: int
    direction: str
    high: float
    low: float
    src: List[int] = field(default_factory=list)

    @property
    def span(self) -> float:
        return self.high - self.low

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx,
            "bi_idx": self.bi_idx,
            "direction": self.direction,
            "high": self.high,
            "low": self.low,
            "src": list(self.src),
        }


@dataclass
class Segment:
    """线段。"""

    idx: int
    direction: str
    start: Endpoint
    end: Endpoint
    bi_start: int                    # 起始笔在 bis 中的下标
    bi_end: int                      # 结束笔在 bis 中的下标
    bi_count: int
    case: str = ""                   # 'case1' 无缺口 / 'case2' 有缺口 / 'break2' 笔破坏
    level: str = "1m"                # 该线段作为"走势"所处的级别
    gap: bool = False
    gap_closed: bool = False
    born_at: int = -1
    confirmed_at: Optional[int] = None
    tentative: bool = True
    owned_by: Optional[int] = None
    """R-COVER（2026-12-29）：被哪个 L4（升级中枢）吸收，存该中枢编号（1 起）。

    只有升级中枢的核心+延伸（不含进入段）会占用线段；段内重建不得回退进已占用段。
    """
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def high(self) -> float:
        return max(self.start.price, self.end.price)

    @property
    def low(self) -> float:
        return min(self.start.price, self.end.price)

    @property
    def amplitude(self) -> float:
        return abs(self.end.price - self.start.price)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx,
            "direction": self.direction,
            "start": self.start.to_dict(),
            "end": self.end.to_dict(),
            "bi_start": self.bi_start,
            "bi_end": self.bi_end,
            "bi_count": self.bi_count,
            "case": self.case,
            "level": self.level,
            "gap": self.gap,
            "gap_closed": self.gap_closed,
            "born_at": self.born_at,
            "confirmed_at": self.confirmed_at,
            "tentative": self.tentative,
            "owned_by": self.owned_by,
            "evidence": self.evidence,
        }


@dataclass
class Pivot:
    """中枢。中枢区间与波动区间分开存储。"""

    idx: int
    direction: str                   # 'up' | 'down'
    zg: float                        # min(g1,g2,g3)
    zd: float                        # max(d1,d2,d3)
    gg: float                        # 波动区间上沿
    dd: float                        # 波动区间下沿
    seg_start: int                   # 构成中枢的第一段（线段下标）
    seg_end: int                     # 当前最后一段
    enter_seg: Optional[int] = None  # 进入段（不计入线段计数）
    leave_seg: Optional[int] = None  # 离开段
    state: str = "extending"         # extending / expanded / newborn
    level: str = "1m"
    born_at: int = -1
    confirmed_at: Optional[int] = None
    tentative: bool = True
    evidence: Dict[str, Any] = field(default_factory=dict)
    # ---- A1（2026-12-28 修订）：中枢升级与走势段归属 ----
    seg_count: int = 0
    """中枢段数 = 期初 3 段 + 延伸吸收段，不含封口段。"""
    level_up: bool = False
    """延伸 seg_count >= 9 时升级。"""
    upgraded_from: Optional[str] = None
    upgrade_rule: Optional[str] = None
    spans_rungs: List[int] = field(default_factory=list)
    """中枢影响的走势段（进入段→离开段覆盖的 rung idx，1 起）。"""
    sub_of_center: Optional[int] = None
    """按段内重建后，若本中枢整段落在某个升级中枢范围内，记录该升级中枢 id（不计入总数）。"""
    # ---- 2026-12-31 裁定（state 两态补充）：结局正交字段，只加字段不改账本 ----
    outcome: str = "none"
    """none（未封口）/ trend_continue（已离开且无走势级别延续定理二重叠）/ expansion（与后续同级别中枢波动区间重叠）。"""
    covered_by: Optional[int] = None
    """outcome=expansion 时，指向覆盖本中枢的后续同级别中枢（展示 id = idx + 1）。"""
    reentered_departures: List[Dict[str, Any]] = field(default_factory=list)
    """离开段之后、下一个同级别中枢开始之前，与 [zd, zg] 重叠的线段诊断；**不入 leave_seg**。"""
    lv_up_candidate: bool = False
    """seg_count>=9 但不满足第 20 课走势级别延续定理二（波动区间不重叠）：仅标记，不改 level_up、不入账。"""

    def contains(self, price: float) -> bool:
        return self.zd <= price <= self.zg

    def overlaps(self, high: float, low: float) -> bool:
        return not (high < self.zd or low > self.zg)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx,
            "direction": self.direction,
            "zg": self.zg,
            "zd": self.zd,
            "gg": self.gg,
            "dd": self.dd,
            "seg_start": self.seg_start,
            "seg_end": self.seg_end,
            "enter_seg": self.enter_seg,
            "leave_seg": self.leave_seg,
            "state": self.state,
            "level": self.level,
            "born_at": self.born_at,
            "confirmed_at": self.confirmed_at,
            "tentative": self.tentative,
            "seg_count": self.seg_count,
            "level_up": self.level_up,
            "upgraded_from": self.upgraded_from,
            "upgrade_rule": self.upgrade_rule,
            "spans_rungs": list(self.spans_rungs),
            "sub_of_center": self.sub_of_center,
            "outcome": self.outcome,
            "covered_by": self.covered_by,
            "reentered_departures": list(self.reentered_departures),
            "lv_up_candidate": self.lv_up_candidate,
            "evidence": self.evidence,
        }

    @property
    def high(self) -> float:
        """区间极值上沿（range：原始K high），不是线段端点价。"""
        return self.gg

    @property
    def low(self) -> float:
        """区间极值下沿（range：原始K low），不是线段端点价。"""
        return self.dd


@dataclass
class Rung:
    """第 1 级走势段（由线段及其中枢递归得到的一层）。

    切点只取线段特征序列分型极值（口径 A0：9 段不作切分依据）；线段中枢可以横跨
    多个走势段。`tentative=True` ⇔ `state="未确认"`，其余段必须带
    `confirmed_at >= 端点 bar`。对外主键是 start/end 的时间锚点（见 st/et）。
    """

    idx: int                         # 1 起的走势段编号
    direction: str                   # 'up' | 'down'
    start: Endpoint
    end: Endpoint
    seg_start: int                   # 首根线段下标
    seg_end: int                     # 末根线段下标
    level: str = "L3"
    pivot: Optional[int] = None      # 主要对应的线段中枢编号（可跨段共用）
    kind: str = "feature"            # feature / split / simple
    state: str = "未确认"             # 已确认 / 未确认
    cut: Dict[str, Any] = field(default_factory=dict)
    extended: bool = False
    born_at: int = -1
    confirmed_at: Optional[int] = None
    tentative: bool = True
    sub_of_center: Optional[int] = None
    """1B-6 起废弃：L3 不得落在 L4 内（G7），该字段恒为 None，仅保留 JSON 兼容。"""
    covered_by: List[int] = field(default_factory=list)
    """被哪些 L4 占用了本走势段内的线段（1..2 个编号，升序）。"""
    center_count: int = 0
    """本走势段内按段内重建得到的、计入账本的线段中枢数。"""
    boundary: Optional[str] = None
    """数据边界：sample_start（样本起点，无进入段）/ tentative_tail（未确认尾段）。"""
    centerless_reason: Optional[str] = None
    boundary_overlap: Optional[Dict[str, Any]] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def seg_count(self) -> int:
        return self.seg_end - self.seg_start + 1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx,
            "direction": self.direction,
            "start": self.start.to_dict(),
            "end": self.end.to_dict(),
            "seg_start": self.seg_start,
            "seg_end": self.seg_end,
            "seg_count": self.seg_count,
            # AUD-04：对外主键用时间锚点 st/et（取极值所在K线时间）；
            # seg_start/seg_end 仅作内部调试下标。
            "st": _dt(self.start.extreme_dt),
            "et": _dt(self.end.extreme_dt),
            "level": self.level,
            "pivot": self.pivot,
            "kind": self.kind,
            "state": self.state,
            "cut": self.cut,
            "extended": self.extended,
            "born_at": self.born_at,
            "confirmed_at": self.confirmed_at,
            "tentative": self.tentative,
            "sub_of_center": self.sub_of_center,
            "covered_by": list(self.covered_by),
            "center_count": self.center_count,
            "boundary": self.boundary,
            "centerless_reason": self.centerless_reason,
            "boundary_overlap": self.boundary_overlap,
            "evidence": self.evidence,
        }


@dataclass
class Trend:
    """走势类型：趋势（>=2 个同向中枢且波动区间无重叠）/ 盘整（1 个中枢）。"""

    idx: int
    kind: str                        # 'trend' | 'consolidation'
    direction: str
    level: str
    pivots: List[int] = field(default_factory=list)
    start: Optional[Endpoint] = None
    end: Optional[Endpoint] = None
    born_at: int = -1
    confirmed_at: Optional[int] = None
    tentative: bool = True
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "idx": self.idx,
            "kind": self.kind,
            "direction": self.direction,
            "level": self.level,
            "pivots": list(self.pivots),
            "start": self.start.to_dict() if self.start else None,
            "end": self.end.to_dict() if self.end else None,
            "born_at": self.born_at,
            "confirmed_at": self.confirmed_at,
            "tentative": self.tentative,
            "evidence": self.evidence,
        }


@dataclass
class Signal:
    """买卖点信号。必须携带级别标注与结构证据。"""

    dt: datetime
    symbol: str
    kind: str                        # 'buy1'|'buy2'|'buy3'|'sell1'|'sell2'|'sell3'
    level: str
    direction: str                   # 'up' (买) | 'down' (卖)
    price: float
    bar_index: int
    confidence: float
    evidence: Dict[str, Any] = field(default_factory=dict)
    born_at: int = -1
    confirmed_at: Optional[int] = None
    tentative: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dt": _dt(self.dt),
            "symbol": self.symbol,
            "kind": self.kind,
            "level": self.level,
            "direction": self.direction,
            "price": self.price,
            "bar_index": self.bar_index,
            "confidence": self.confidence,
            "evidence": self.evidence,
            "born_at": self.born_at,
            "confirmed_at": self.confirmed_at,
            "tentative": self.tentative,
        }
