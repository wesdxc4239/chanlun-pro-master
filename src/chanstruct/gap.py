"""K 线缺口三分类（S / K / R）——口径《K 线缺口处理口径 · AI 指令 v1.0》落地。

要点（原文 §1/§2/§4）：
- 判缺口只看包含处理后的相邻合并 K 线：`prev.high < cur.low`（向上）/
  `prev.low > cur.high`（向下）；相邻相等不算，大实体 K 线不是缺口。
- 三分类互斥穷尽，顺序固定 Q1 -> 方向 -> 穿越；不得自创第四类。
- 分类只依赖缺口发生当时已知的信息；`as_of` 截断后结果必须与全量一致（因果性）。
- 纯函数：不读全局状态、不改任何结构；同输入重跑字节级一致（幂等）。

本模块只做「判定 + 分类 + 审计记录」，不改笔/线段。结构折算（S 的 3 个 0 向量笔、
R 的虚拟缺口笔）以 `synthetic` 描述输出；是否接入主链由调用方决定（见
docs/spec/gap_rules.md「接线状态」）。
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

GAP_KINDS = ("S", "K", "R", "INSIGNIFICANT", "UNRESOLVED")

RULE_ID = "v2.1-1.4"


# ------------------------------------------------------------------ 基础判定
def q1_direction(prev_high: float, prev_low: float,
                 cur_high: float, cur_low: float) -> Optional[str]:
    """Q1：相邻两根合并 K 线是否构成缺口，返回缺口方向或 None。"""
    if prev_high < cur_low:
        return "up"
    if prev_low > cur_high:
        return "down"
    return None


def gap_band(direction: str, prev_high: float, prev_low: float,
             cur_high: float, cur_low: float) -> Tuple[float, float, float]:
    """返回 (band_lo, band_hi, far)。near 由调用方按方向取。"""
    if direction == "up":
        return prev_high, cur_low, cur_low
    return cur_high, prev_low, cur_high


def near_price(direction: str, prev_high: float, prev_low: float) -> float:
    return prev_high if direction == "up" else prev_low


def crosses_center(direction: str, prev_high: float, prev_low: float,
                   cur_high: float, cur_low: float,
                   zd: float, zg: float) -> bool:
    """穿越判定（原文 §1-6）：必须穿越 [ZD, ZG]，只穿越 GG/DD 不算。"""
    if direction == "up":
        return prev_high <= zg and cur_low > zg
    return prev_low >= zd and cur_high < zd


# ------------------------------------------------------------------ 数据对象
@dataclass
class Gap:
    id: str
    bar: int                      # 缺口后一根原始 K 线下标
    direction: str                # up / down
    band: List[float]
    near: float
    far: float
    kind: str
    belongs_pen: Optional[str] = None
    belongs_pen_dir: Optional[str] = None
    prev_pen: Optional[str] = None
    prev_pen_dir: Optional[str] = None
    crosses_center: Optional[Dict[str, Any]] = None
    crossed_center: bool = False
    synthetic: Optional[Dict[str, Any]] = None
    evidence: Dict[str, Any] = field(default_factory=dict)
    filled: Dict[str, Any] = field(default_factory=lambda: {"bar": None, "class": None})
    events: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "bar": self.bar,
            "direction": self.direction,
            "band": self.band,
            "near": self.near,
            "far": self.far,
            "kind": self.kind,
            "belongs_pen": self.belongs_pen,
            "crosses_center": self.crosses_center,
            "crossed_center": self.crossed_center,
            "synthetic": self.synthetic,
            "evidence": self.evidence,
            "filled": self.filled,
            "events": list(self.events),
        }


@dataclass
class GapReport:
    gaps: List[Gap] = field(default_factory=list)
    absorbed: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def counts(self) -> Dict[str, int]:
        out = {k: 0 for k in GAP_KINDS}
        for g in self.gaps:
            out[g.kind] = out.get(g.kind, 0) + 1
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {
            "counts": self.counts,
            "gaps": [g.to_dict() for g in self.gaps],
            "absorbed": list(self.absorbed),
        }


# ------------------------------------------------------------------ 分类器
class GapClassifier:
    """缺口分类器（纯函数、支持 as_of、幂等）。

    入参一律用最小结构，便于合成用例直接构造：

    - merged: 合并 K 线序列，需有 high / low / src_start / src_end。
    - pens:   笔序列，每项含 idx / direction / start_src / end_src。
    - centers: 中枢序列，每项含 id / zd / zg / confirmed_at（缺省用 born_at）。
    - segments: 线段序列，每项含 idx / bi_start / bi_end / start_src / end_src。
    - raw_bars: 原始 K 线（只用于识别「包含合并后缺口消失」），可缺省。
    """

    def __init__(self, merged: Sequence[Any], cfg: Any,
                 pens: Optional[Sequence[Any]] = None,
                 centers: Optional[Sequence[Any]] = None,
                 segments: Optional[Sequence[Any]] = None,
                 raw_bars: Optional[Sequence[Any]] = None):
        self.merged = list(merged)
        self.cfg = cfg
        self.pens = list(pens or [])
        self.centers = list(centers or [])
        self.segments = list(segments or [])
        self.raw_bars = list(raw_bars or [])
        # 预排序索引：避免每次查询 O(n) 扫描（16k 根样本有上千处缺口）
        self._pens_by_start = sorted(
            (self._get(p, "start_src"), self._get(p, "end_src"), p)
            for p in self.pens if self._get(p, "start_src") is not None
        )
        self._pens_by_idx = {self._get(p, "idx"): p for p in self.pens}
        self._pens_by_end = {}
        for p in self.pens:
            e = self._get(p, "end_src")
            if e is not None:
                self._pens_by_end.setdefault(e, p)
        self._pen_starts = [x[0] for x in self._pens_by_start]
        self._centers_sorted = sorted(
            (self._get(c, "confirmed_at") if self._get(c, "confirmed_at") is not None
             else (self._get(c, "born_at") if self._get(c, "born_at") is not None else -1),
             self._get(c, "idx", -1), c)
            for c in self.centers
        )

    # ---------------- 上下文查询 ----------------
    @staticmethod
    def _get(obj: Any, name: str, default: Any = None) -> Any:
        if isinstance(obj, dict):
            return obj.get(name, default)
        return getattr(obj, name, default)

    def _pen_at(self, bar: int, as_of: Optional[int]) -> Optional[Any]:
        """缺口后 K 线所属的笔；落在两笔交界时取更晚开始的那一笔（§4-1）。"""
        pos = bisect_right(self._pen_starts, bar)
        for k in range(pos - 1, -1, -1):
            s, e, p = self._pens_by_start[k]
            if as_of is not None and s > as_of:
                continue
            if e is not None and bar <= e:
                return p
        return None

    def _prev_pen(self, pen: Any) -> Optional[Any]:
        return self._pens_by_idx.get(self._get(pen, "idx", -10**9) - 1)

    def _pen_before_gap(self, bar: int, as_of: Optional[int]) -> Optional[Any]:
        """「所属笔」= 缺口前的一整笔（2026-12-27 裁定，取代「包含缺口后一根K的笔」）。

        1) 有笔恰好结束在缺口前一根 K -> 取该整笔（笔间缺口，如 10-13：up 笔收在 5759）；
        2) 否则缺口在笔内部 -> 取包含缺口前一根 K 的那一笔（仍在运行的前一笔）。
        """
        prev_bar = bar - 1
        p = self._pens_by_end.get(prev_bar)
        if p is not None and (as_of is None or self._get(p, "start_src", 0) <= as_of):
            return p
        return self._pen_at(prev_bar, as_of)

    def _owning_segment(self, bar: int) -> Optional[Any]:
        best = None
        for s in self.segments:
            a, b = self._get(s, "start_src"), self._get(s, "end_src")
            if a is None or b is None or not (a <= bar <= b):
                continue
            if best is None or a >= self._get(best, "start_src"):
                best = s
        return best

    def _last_center(self, bar: int, seg: Optional[Any],
                     as_of: Optional[int]) -> Optional[Any]:
        """前一线段最后一个中枢（缺口发生时点之前已成立的）。"""
        best = None
        for ref, _, c in self._centers_sorted:
            if ref < 0 or ref > bar:
                break
            if as_of is not None and ref > as_of:
                break
            if seg is not None:
                cs = self._get(c, "seg_start")
                ce = self._get(c, "seg_end")
                si = self._get(seg, "idx")
                if cs is not None and ce is not None and si is not None:
                    if not (cs <= si <= ce + 1):
                        continue
            best = c
        return best

    # ---------------- 主流程 ----------------
    def classify(self, as_of: Optional[int] = None) -> GapReport:
        report = GapReport()
        report.absorbed = self._absorbed(as_of)
        for i in range(1, len(self.merged)):
            prev, cur = self.merged[i - 1], self.merged[i]
            bar = self._get(cur, "src_start")
            if as_of is not None and bar > as_of:
                continue
            d = q1_direction(prev.high, prev.low, cur.high, cur.low)
            if d is None:
                continue
            report.gaps.append(self.classify_one(i, as_of=as_of))
        return report

    def _absorbed(self, as_of: Optional[int]) -> List[Dict[str, Any]]:
        """包含合并后消失的原始缺口：只记 absorbed_by_inclusion，不进入分类。"""
        if not self.raw_bars:
            return []
        merged_of = {}
        for m in self.merged:
            a, b = self._get(m, "src_start"), self._get(m, "src_end")
            if a is None or b is None:
                continue
            for k in range(a, b + 1):
                merged_of[k] = self._get(m, "index", -1)
        out: List[Dict[str, Any]] = []
        for i in range(1, len(self.raw_bars)):
            if as_of is not None and i > as_of:
                break
            p, c = self.raw_bars[i - 1], self.raw_bars[i]
            d = q1_direction(p.high, p.low, c.high, c.low)
            if d is None:
                continue
            mp, mc = merged_of.get(i - 1), merged_of.get(i)
            if mp is not None and mp == mc:
                out.append({"bar": i, "direction": d, "merged": mc,
                            "absorbed_by_inclusion": True,
                            "events": ["gap.absorbed_by_inclusion"]})
        return out

    def classify_one(self, i: int, as_of: Optional[int] = None) -> Gap:
        prev, cur = self.merged[i - 1], self.merged[i]
        bar = self._get(cur, "src_start")
        d = q1_direction(prev.high, prev.low, cur.high, cur.low)
        assert d is not None
        lo, hi, far = gap_band(d, prev.high, prev.low, cur.high, cur.low)
        near = near_price(d, prev.high, prev.low)
        g = Gap(id=f"G-{bar:06d}", bar=bar, direction=d, band=[lo, hi],
                near=near, far=far, kind="UNRESOLVED")
        g.evidence = {
            "prev_bar": self._get(prev, "src_end"),
            "cur_bar": bar,
            "q1": True,
            "rule": RULE_ID,
            "merged_index": [i - 1, i],
        }

        # 幅度门槛：仅当 gap_min_ratio > 0 时降级，不改结构
        ratio = float(self._get(self.cfg, "gap_min_ratio", 0.0) or 0.0)
        if ratio > 0 and near > 0 and (far - near) / near < ratio:
            g.kind = "INSIGNIFICANT"
            g.events.append("gap.insignificant")
            g.evidence["q2"] = None
            g.evidence["q3"] = None
            return g

        pen = self._pen_before_gap(bar, as_of)
        if pen is None:
            g.events.append("gap.unresolved")
            g.evidence["reason"] = "所属笔（缺口前一整笔）不可判"
            return g
        pen_dir = self._get(pen, "direction")
        g.belongs_pen = f"B-{self._get(pen, 'idx', -1) + 1:04d}"   # 1-based，与页面 #编号一致
        g.belongs_pen_dir = pen_dir

        prev_pen = self._prev_pen(pen)
        if prev_pen is not None:
            g.prev_pen = f"B-{self._get(prev_pen, 'idx', -1) + 1:04d}"
            g.prev_pen_dir = self._get(prev_pen, "direction")

        # Q3 的穿越事实先算出来（R 类只记录、不升级，见 D-GAP-1）
        seg = self._owning_segment(bar)
        center = self._last_center(bar, seg, as_of)
        if center is not None:
            zd, zg = self._get(center, "zd"), self._get(center, "zg")
            g.crosses_center = {
                "id": self._get(center, "id", f"P-{self._get(center, 'idx', -1) + 1:02d}"),
                "zd": zd, "zg": zg,
            }
            g.crossed_center = bool(zd is not None and zg is not None and
                                    crosses_center(d, prev.high, prev.low,
                                                   cur.high, cur.low, zd, zg))

        # Q2：方向（先命中先定）
        if pen_dir is not None and d != pen_dir:
            g.kind = "R"
            g.evidence["q2"] = False
            g.evidence["q3"] = g.crossed_center
        else:
            g.evidence["q2"] = True
            g.evidence["q3"] = g.crossed_center
            g.kind = "S" if g.crossed_center else "K"

        # 结构折算描述（不改结构；接线状态见 docs/spec/gap_rules.md）
        if g.kind == "K":
            # 光头光脚实体 K：向上 open=low=near / close=high=far，向下镜像
            g.synthetic = {
                "type": "entity_bar", "count": 1,
                "open": near, "close": far,
                "high": max(near, far), "low": min(near, far),
                "points": [near, far],
            }
        elif g.kind == "S":
            g.synthetic = {"type": "zero_vec_pens", "count": 3,
                           "points": [near, near, far]}
        elif g.kind == "R":
            g.synthetic = {"type": "gap_pen", "count": 1,
                           "points": [near, far], "dir": d}

        if g.crossed_center and g.kind == "R":
            # D-GAP-1 默认：反向 + 穿越仍归 R，只记 crossed_center，不升级为 S
            g.events.append("gap.crossed_center_recorded")
        g.events.append("gap.classified")
        return g


def classify_gaps(merged: Sequence[Any], cfg: Any,
                  pens: Optional[Sequence[Any]] = None,
                  centers: Optional[Sequence[Any]] = None,
                  segments: Optional[Sequence[Any]] = None,
                  raw_bars: Optional[Sequence[Any]] = None,
                  as_of: Optional[int] = None) -> GapReport:
    """便捷入口：等价于 `GapClassifier(...).classify(as_of=as_of)`。"""
    return GapClassifier(merged, cfg, pens, centers, segments, raw_bars).classify(as_of=as_of)
