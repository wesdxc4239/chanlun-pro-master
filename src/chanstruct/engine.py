"""ChanEngine：把七层链路串起来，只暴露 update(bar) / rebuild(bars) / snapshot()。

设计要点：
- 核心引擎不感知行情源与下单层（BarFeed / SignalSink 是边界接口）；
- 增量 update 与全量 rebuild 必须等价：rebuild 用同一状态机对 bars 做确定性复放，
  单元测试另外用独立实现（process_inclusion_batch / detect_fractals）校验前两层；
- 只有 confirmed 结构会进入信号层。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .bi import BiBuilder, build_bis
from .config import ChanConfig
from .divergence import Divergence, DivergenceDetector
from .divergence_a6 import build_divergences, legacy_guard
from .fractal import FractalDetector, detect_fractals
from .gates import AuditLog, StructureGateError
from .inclusion import InclusionProcessor, process_inclusion_batch
from .level_chain import (apply_center_layout, assert_no_l3_l4_overlap,
                          assert_no_ref_owned_violation, assert_no_same_level_overlap,
                          build_upper, signature_groups)
from .level_contract import assert_level_contract
from .rung_centers import (DEDUPE_REMOVED, apply_rung_diag,
                           rebuild_centers_by_rung)
from .macd import Macd
from .outcome import annotate_outcomes, assert_outcome_contract
from .pivot import PivotBuilder
from .rungs import RungBuilder
from .segment import SegmentBuilder
from .signals import SignalBuilder
from .signals2 import build_signals
from .snapshot import StructureSnapshot
from .trend import (assert_chain_gate, chain_cross_rung, chain_head_reversals, decompose,
                    trend_chain_violations, trend_pair_diagnostics)
from .types import Bar, Signal


def lift_pivot_confirm(pivots, rungs) -> int:
    """Q-02 路径 1：中枢确认时刻 = max(封口段 c1, 所在走势段确认 bar)。

    只后移、不前移；未封口（`leave_seg is None`）、走势段未确认、`leave_seg` 不在任何
    走势段内的一律保持原值。不改区间 / 级别 / 段数 / 账本成员。返回后移的中枢个数。
    """
    moved = 0
    for p in pivots:
        if p.leave_seg is None:
            continue
        for r in rungs:
            if r.seg_start <= p.leave_seg <= r.seg_end:
                if r.confirmed_at is not None and (p.confirmed_at is None
                                                   or int(r.confirmed_at) > p.confirmed_at):
                    p.confirmed_at = int(r.confirmed_at)
                    moved += 1
                break
    return moved


class ChanEngine:
    def __init__(self, config: Optional[ChanConfig] = None, symbol: str = "", sink=None):
        self.cfg = config or ChanConfig()
        self.symbol = symbol
        self.sink = sink
        self.bars: List[Bar] = []
        self._restored_snapshot: Optional[Dict[str, Any]] = None
        self.macd = Macd(self.cfg.macd_fast, self.cfg.macd_slow, self.cfg.macd_signal)
        self.audit = AuditLog()
        self.inclusion = InclusionProcessor(self.cfg)
        self.fractals = FractalDetector(self.cfg, self.bars)
        self.bi = BiBuilder(self.cfg, self.bars, audit=self.audit)
        # 级别用统一枚举（笔 L1 / 线段 L2 / 走势段 L3 / 高一级 L4）；
        # `cfg.level` 只是显示周期（1m/5m/30m/日），不参与结构级别判定。
        self.segments = SegmentBuilder(self.cfg, "L2", self.bars, audit=self.audit)
        self.pivots = PivotBuilder(self.cfg, "L2", self.bars)
        self.rungs = RungBuilder(self.cfg, "L3", self.bars, audit=self.audit)
        self.trends: List = []
        self.divergences: List[Divergence] = []
        self.cross_rung_violations: List[Dict[str, Any]] = []
        self.same_level_overlap_violations: List[Dict[str, Any]] = []
        self.l3_l4_overlap_violations: List[Dict[str, Any]] = []
        self.signature_groups: List[Dict[str, Any]] = []
        self.dedupe_events: List[Dict[str, Any]] = []
        self.rung_center_diag: Dict[int, Dict[str, Any]] = {}
        self.signals = SignalBuilder(self.cfg, symbol, self.cfg.level)

    @property
    def audit_events(self) -> List[Dict[str, Any]]:
        """结构事件（PR1）：线段链门 G1 的阻断记录 + 笔端点重锚 BI_ENDPOINT_MOVED。

        门禁类事件为空表示无违规；BI 事件正常存在（端点重锚是合法结构行为）。
        """
        return self.audit.to_list()

    # ---- 增量 ----
    def update(self, bar: Bar) -> List[Signal]:
        if self._restored_snapshot is not None:
            # 恢复态后又来新 bar：一次性物化（重放已有 bars），再走增量，保证等价。
            bars = list(self.bars)
            self._restored_snapshot = None
            self.__init__(self.cfg, self.symbol, self.sink)
            for b in bars:
                self.update(b)
        bar.index = len(self.bars)
        self.bars.append(bar)
        self.macd.update(bar)
        emitted: List[Signal] = []

        sealed = self.inclusion.feed(bar)
        if sealed is None:
            return emitted

        new_bis = []
        added = self.fractals.check(self.inclusion.merged, sealed.index)
        for fx in added:
            new_bis.extend(self.bi.feed(fx, bar.index))

        for b in new_bis:
            for seg in self.segments.feed(b):
                emitted.extend(self._on_segment(seg))
        return emitted

    def _on_segment(self, seg) -> List[Signal]:
        out: List[Signal] = []
        changed = self.pivots.feed(seg)
        if changed:
            self.trends = decompose(self.pivots.pivots, self.pivots.segments, self.cfg, self.cfg.level)

        div = self.divergence_detect(seg.idx)
        if div is not None:
            self.divergences.append(div)
        for sig in self.signals.on_segment(seg.idx, seg, div, self.bars):
            out.append(sig)
        for p in changed:
            if p.state == "newborn" and p.evidence.get("third_point"):
                for sig in self.signals.on_pivot_newborn(p, seg, self.bars):
                    out.append(sig)
        for sig in out:
            if self.sink is not None:
                self.sink.push(sig)
        return out

    def divergence_detect(self, seg_idx: int) -> Optional[Divergence]:
        return DivergenceDetector(self.cfg, self.cfg.level).detect(
            seg_idx, self.segments.segments, self.pivots.pivots, self.macd, self.bars
        )

    # ---- 缺口（口径 v1.0：三分类 S/K/R，只读分类，不改结构） ----
    def gap_report(self):
        """对当前结构做缺口三分类；结果缓存在 bar 数不变时（幂等、可重放）。"""
        from .gap import GapClassifier

        key = (len(self.bars), len(self.bi.bis), len(self.segments.segments),
               len(self.pivots.pivots), self.cfg.gap_min_ratio)
        cached = getattr(self, "_gap_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        clf = GapClassifier(
            self.inclusion.merged, self.cfg,
            pens=[{"idx": b.idx, "direction": b.direction,
                   "start_src": b.start.extreme_src,
                   "end_src": b.end.extreme_src} for b in self.bi.bis],
            centers=[{"idx": p.idx, "id": f"P-{p.idx + 1:02d}", "zd": p.zd, "zg": p.zg,
                      "seg_start": p.seg_start, "seg_end": p.seg_end,
                      "confirmed_at": p.confirmed_at if p.confirmed_at is not None else p.born_at}
                     for p in self.pivots.pivots],
            segments=[{"idx": s.idx, "bi_start": s.bi_start, "bi_end": s.bi_end,
                       "start_src": s.start.extreme_src, "end_src": s.end.extreme_src}
                      for s in self.segments.segments],
            raw_bars=self.bars,
        )
        report = clf.classify()
        self._gap_cache = (key, report)
        return report

    # ---- 全量 ----
    def rebuild(self, bars: Sequence[Bar]) -> StructureSnapshot:
        """确定性复放：与逐 bar update 完全等价（等价性由 tests 保证）。"""
        self.__init__(self.cfg, self.symbol, self.sink)  # type: ignore[misc]
        for bar in bars:
            self.update(bar)
        return self.snapshot()

    def _finalize_structure(self) -> None:
        """全量复放结束后，用完整笔序列重算线段链并重建线段中枢。

        流式 feed 会在“下一段尚未成立”时提前锁定端点；批量重算把 `_next_ok` 放到
        完整笔序列上评估，消除“一段内含多段”的流式残留（本样本 193→175 段，
        段内合法切点从 1 降到 0）。端点仍只落在历史 bar 上，position 不回退。
        """
        if not self.segments.bis:
            return
        self.segments.recompute()
        pb = PivotBuilder(self.cfg, "L2", self.bars)
        for seg in self.segments.segments:
            pb.feed(seg)
        self.pivots = pb

    def run(self, bars: Iterable[Bar]) -> StructureSnapshot:
        return self.rebuild(list(bars))

    # ---- 快照 ----
    def snapshot(self, include_tentative: Optional[bool] = None) -> StructureSnapshot:
        if self._restored_snapshot is not None:
            # 恢复态：直接还原快照，不重放、不重算（CHK-052）
            return self._snapshot_from_dict(self._restored_snapshot)
        include_tentative = self.cfg.emit_tentative_structures if include_tentative is None else include_tentative
        # 快照前用完整笔序列重算线段链（幂等）：消除流式提前锁定造成的“一段内含多段”。
        self._finalize_structure()
        segs = list(self.segments.segments)
        cur_seg = self.segments.current()
        bis = list(self.bi.bis)
        cur_bi = self.bi.current()

        def keep(obj) -> bool:
            return include_tentative or not obj.tentative

        bis_out = [b.to_dict() for b in bis if keep(b)]
        if cur_bi is not None and include_tentative:
            bis_out.append(cur_bi.to_dict())

        segs_out = [s.to_dict() for s in segs if keep(s)]
        if cur_seg is not None and include_tentative:
            segs_out.append(cur_seg.to_dict())

        # 第 1 级走势段：只吃已确认线段（与中枢同一本账），未确认尾段不进走势段层。
        self.rungs.rebuild(list(segs), self.pivots.pivots)
        # A1 1.4：按 rung 切片重建非升级中枢（7 个升级中枢保持单对象），
        # enter_seg 可借前一段，核心+延伸必须 ⊆ rung；rung1 记 sample_start 边界。
        # PR1.5-1B-5：同一中枢被建两次（P44/P20、P49/P4、P58/P24）只保留一个，
        # 删除写 dedupe.removed 事件；L4 吸收段标 owned_by。
        (self.pivots.pivots, self.rung_center_diag,
         self.dedupe_events) = rebuild_centers_by_rung(
            self.cfg, self.bars, segs, self.rungs.rungs, self.pivots.pivots)
        # Q-02 路径 1（2027-01-02 发起人裁定）：中枢层确认时刻
        # = max(封口段 c1, 所在走势段确认 bar)，只后移、不改区间/级别/段数与账本成员。
        lift_pivot_confirm(self.pivots.pivots, self.rungs.rungs)
        # 审计只记一次：重复 snapshot 不得把同一事件写多遍。
        seen = {(e.get("detail") or {}).get("audit_key")
                for e in self.audit.events if e["code"] in (DEDUPE_REMOVED, "center.rebuilt",
                                                            "center.dropped", "center.invalid")}
        for ev in self.dedupe_events:
            raw = (ev.get("event"), ev.get("removed") or ev.get("legacy_id"),
                   tuple(ev.get("old_span") or ev.get("removed_core") or ()))
            key = "|".join(str(x) for x in raw)
            if key in seen:
                continue
            ev["audit_key"] = key
            self.audit.record(ev["event"],
                              level="L4" if ev.get("removed") else "L3",
                              object_id=ev.get("removed") or ev.get("legacy_id"),
                              action=ev["event"], detail=ev)
            seen.add(key)
        # 中枢账本变了：走势段的 primary/cut 必须用最终中枢重算（切点本身不动）。
        self.rungs.rebuild(list(segs), self.pivots.pivots)
        # A1 + G4：回填中枢 spans_rungs / 走势段 sub_of_center，记录跨段违规（不挪切点）。
        self.cross_rung_violations = apply_center_layout(self.pivots.pivots, self.rungs.rungs)
        # 2026-12-31 裁定：中枢结局正交字段（outcome/covered_by/reentered_departures/
        # lv_up_candidate）只加字段，不改 state / level_up / 账本；守卫不一致即阻断。
        self.pivot_outcome_report = annotate_outcomes(self.pivots.pivots, segs)
        assert_outcome_contract(self.pivots.pivots, segs)
        apply_rung_diag(self.rungs.rungs, self.rung_center_diag, segs)
        # G6（2026-12-29）：同级别中枢 [c0,c1] 不得相交（边界相接允许），违反即阻断。
        self.same_level_overlap_violations = assert_no_same_level_overlap(
            self.pivots.pivots, self.audit)
        # G7（P-2）：L3 与 L4 线段区间不得相交，L3 不得吸收 owned 段，违反即阻断。
        self.l3_l4_overlap_violations = assert_no_l3_l4_overlap(
            self.pivots.pivots, segs, self.audit)
        # G8（R-REF）：封口/进入/离开段只读引用，不得写 owned_by、不得进 seg_count。
        self.ref_owned_violations = assert_no_ref_owned_violation(
            self.pivots.pivots, segs, self.bars, self.audit)
        self.ref_owned_count = sum(
            1 for p in self.pivots.pivots
            for k in ("enter_seg_owner", "depart_seg_owner", "seal_seg_owner")
            if p.evidence.get(k) is not None)
        # P-3：同签名（ZG/ZD 相同）分组复核。
        self.signature_groups = signature_groups(self.pivots.pivots)
        # 中枢账本已按段内重建：趋势/背驰必须用最终中枢重算，避免引用旧 id。
        # 三类点信号本轮不重发（属 PR2 信号层），只在报告里给影响。
        self.trends = decompose(self.pivots.pivots, self.pivots.segments,
                                self.cfg, self.cfg.level)
        # R-TREND：趋势链断言（同级/相邻/分离/同向），诊断与 reject 统计只读
        self.trend_chain_violations = trend_chain_violations(self.trends, self.pivots.pivots)
        self.trend_diagnostics = trend_pair_diagnostics(self.pivots.pivots)
        # R-TURN：链归属（前链优先）+ G9 阻断 + 跨 rung 诊断
        gate = assert_chain_gate(self.trends, self.pivots.pivots)
        self.chain_membership = gate["membership"]
        self.chain_turns = gate["turns"]
        self.chain_membership_violations = gate["violations"]
        self.chain_cross_rung = chain_cross_rung(self.trends, self.pivots.pivots,
                                                 self.rungs.rungs)
        self.chain_head_reversals = chain_head_reversals(self.pivots.pivots, self.trends)
        # PR2-A（A3+A6 终裁）：背驰按 19 条走势类型重建，旧 97 条归档 deprecated。
        div_rep = build_divergences(self.cfg, self.trends, self.pivots.pivots,
                                    segs, self.rungs.rungs, self.macd, self.bars)
        self.divergence_report = div_rep
        if div_rep["gate_violations"]:
            raise StructureGateError("G10_DIV", "背驰结构门违规",
                                     {"first": div_rep["gate_violations"][0]})
        if div_rep["capacity_violations"] or legacy_guard(div_rep["divergences"]):
            raise StructureGateError("G11_DIV", "背驰容量门违规",
                                     {"first": (div_rep["capacity_violations"] or [
                                         {"rule": "G11", "reason": "legacy 进入账本"}])[0]})
        # PR2 信号层：按新背驰账本 + 三类点重建 signals（旧流式 51 条归档 deprecated）。
        self.signals_report = build_signals(self.cfg, div_rep["divergences"],
                                            self.pivots.pivots, segs, self.bars,
                                            self.rungs.rungs,
                                            div_report=div_rep)
        # 高一级走势段：与 level_chain 共用唯一 Builder，不在报告脚本里另行拼装。
        upper = build_upper(self.rungs.rungs)
        gaps_out = [g.to_dict() for g in self.gap_report().gaps]

        return StructureSnapshot(
            symbol=self.symbol,
            level=self.cfg.level,
            config_hash=self.cfg.hash,
            bar_count=len(self.bars),
            last_dt=self.bars[-1].dt.isoformat() if self.bars else None,
            cursor=len(self.bars) - 1,
            as_of=self.bars[-1].dt.isoformat() if self.bars else None,
            merged=[m.to_dict() for m in self.inclusion.merged],
            fractals=[f.to_dict() for f in self.fractals.fractals],
            bis=bis_out,
            segments=segs_out,
            pivots=[p.to_dict() for p in self.pivots.pivots],
            rungs=[r.to_dict() for r in self.rungs.rungs],
            upper=[u.to_dict() for u in upper],
            cross_rung_violations=list(self.cross_rung_violations),
            same_level_overlap_violations=list(self.same_level_overlap_violations),
            l3_l4_overlap_violations=list(self.l3_l4_overlap_violations),
            ref_owned_violations=list(self.ref_owned_violations),
            ref_owned_count=self.ref_owned_count,
            trend_chain_violations=list(self.trend_chain_violations),
            trend_reject_stats=dict(self.trend_diagnostics["trend_reject_stats"]),
            chain_turns=list(self.chain_turns),
            chain_membership=dict(self.chain_membership),
            chain_membership_violations=list(self.chain_membership_violations),
            chain_cross_rung=list(self.chain_cross_rung),
            chain_head_reversals=list(self.chain_head_reversals),
            trends_by_level={lv: [t.to_dict() for t in self.trends if t.level == lv]
                             for lv in ("L3", "L4")},
            signature_groups=list(self.signature_groups),
            dedupe_events=list(self.dedupe_events),
            trends=[t.to_dict() for t in self.trends],
            divergences=list(self.divergence_report["divergences"]),
            divergence_report={k: v for k, v in self.divergence_report.items()
                               if k != "divergences"},
            signals=list(self.signals_report["signals"]),
            signals_report={k: v for k, v in self.signals_report.items()
                            if k != "signals"},
            gaps=gaps_out,
            bars=[b.to_dict() for b in self.bars],
            level_contract=assert_level_contract(
                list(self.bi.bis), segs, self.pivots.pivots,
                self.rungs.rungs, self.trends),
        )

    # ---- 断点续算 ----
    @staticmethod
    def _snapshot_from_dict(d: Dict[str, Any]) -> StructureSnapshot:
        from dataclasses import fields as _fields

        names = {f.name for f in _fields(StructureSnapshot)}
        return StructureSnapshot(**{k: v for k, v in d.items() if k in names})

    def state_dict(self) -> Dict[str, Any]:
        return {
            "config": self.cfg.to_dict(),
            "symbol": self.symbol,
            "bars": [b.to_dict() for b in self.bars],
            "snapshot": self.snapshot().to_dict(),
            "audit_events": self.audit_events,
        }

    @classmethod
    def load_state(cls, state: Dict[str, Any], sink=None) -> "ChanEngine":
        """从 `state['snapshot']` 直接恢复，不逐根 `update` 重放 bars（CHK-052）。

        等价性：`snapshot()` 原样返回该快照（账本/四字段/信号逐键一致）；
        若恢复后还要继续喂新 bar，`update()` 会先物化（重放已存 bars）再增量，语义不变。
        缺 `snapshot` 直接报错，不静默回退到逐根重放。
        """
        from .feed import parse_dt

        if "snapshot" not in state:
            raise ValueError("load_state 需要 state['snapshot']（不允许静默重放全量 bars）")
        snap = state["snapshot"]
        if not isinstance(snap, dict):
            raise ValueError("load_state 需要 state['snapshot']（不允许静默重放全量 bars）")
        engine = cls(ChanConfig.from_dict(state["config"]), state.get("symbol", ""), sink)
        bars: List[Bar] = []
        for i, row in enumerate(state["bars"]):
            bar = Bar(
                dt=parse_dt(row["dt"]),
                open=row["open"],
                high=row["high"],
                low=row["low"],
                close=row["close"],
                volume=row.get("volume", 0.0),
                symbol=row.get("symbol", ""),
                freq=row.get("freq", "1m"),
            )
            bar.index = i
            bars.append(bar)
        engine.bars = bars
        for b in bars:
            engine.macd.update(b)
        engine._restored_snapshot = snap
        return engine


def compute_layers_batch(bars: Sequence[Bar], cfg: ChanConfig) -> Tuple[List, List, List]:
    """独立实现的前三层（包含处理 / 分型 / 笔），用于与流式结果做等价性校验。"""
    for i, bar in enumerate(bars):
        bar.index = i
    merged = process_inclusion_batch(bars, cfg)
    fractals = detect_fractals(merged, bars, cfg)
    bis = build_bis(fractals, cfg, bars)
    return merged, fractals, bis
