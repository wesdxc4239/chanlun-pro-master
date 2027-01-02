"""StructureSnapshot：中间接口，可导出 parquet / json。

字段说明：
- 所有结构都带 born_at / confirmed_at / tentative；
- config_hash 随快照输出，保证结构可复现。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .types import Bar, Bi, Fractal, MergedBar, Pivot, Segment, Signal, Trend


@dataclass
class StructureSnapshot:
    symbol: str
    level: str
    config_hash: str
    bar_count: int
    last_dt: Optional[str]
    cursor: int = -1
    as_of: Optional[str] = None
    merged: List[Dict[str, Any]] = field(default_factory=list)
    fractals: List[Dict[str, Any]] = field(default_factory=list)
    bis: List[Dict[str, Any]] = field(default_factory=list)
    segments: List[Dict[str, Any]] = field(default_factory=list)
    pivots: List[Dict[str, Any]] = field(default_factory=list)
    rungs: List[Dict[str, Any]] = field(default_factory=list)
    upper: List[Dict[str, Any]] = field(default_factory=list)
    cross_rung_violations: List[Dict[str, Any]] = field(default_factory=list)
    same_level_overlap_violations: List[Dict[str, Any]] = field(default_factory=list)
    l3_l4_overlap_violations: List[Dict[str, Any]] = field(default_factory=list)
    ref_owned_violations: List[Dict[str, Any]] = field(default_factory=list)
    ref_owned_count: int = 0
    trend_chain_violations: List[Dict[str, Any]] = field(default_factory=list)
    trend_reject_stats: Dict[str, int] = field(default_factory=dict)
    trends_by_level: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    chain_turns: List[Dict[str, Any]] = field(default_factory=list)
    chain_membership: Dict[str, Any] = field(default_factory=dict)
    chain_membership_violations: List[Dict[str, Any]] = field(default_factory=list)
    chain_cross_rung: List[Dict[str, Any]] = field(default_factory=list)
    chain_head_reversals: List[Dict[str, Any]] = field(default_factory=list)
    signature_groups: List[Dict[str, Any]] = field(default_factory=list)
    dedupe_events: List[Dict[str, Any]] = field(default_factory=list)
    trends: List[Dict[str, Any]] = field(default_factory=list)
    divergences: List[Dict[str, Any]] = field(default_factory=list)
    divergence_report: Dict[str, Any] = field(default_factory=dict)
    signals: List[Dict[str, Any]] = field(default_factory=list)
    signals_report: Dict[str, Any] = field(default_factory=dict)
    gaps: List[Dict[str, Any]] = field(default_factory=list)
    bars: List[Dict[str, Any]] = field(default_factory=list)
    level_contract: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "level": self.level,
            "config_hash": self.config_hash,
            "bar_count": self.bar_count,
            "last_dt": self.last_dt,
            "cursor": self.cursor,
            "as_of": self.as_of,
            "merged": self.merged,
            "fractals": self.fractals,
            "bis": self.bis,
            "segments": self.segments,
            "pivots": self.pivots,
            "rungs": self.rungs,
            "upper": self.upper,
            "cross_rung_violations": self.cross_rung_violations,
            "same_level_overlap_violations": self.same_level_overlap_violations,
            "l3_l4_overlap_violations": self.l3_l4_overlap_violations,
            "ref_owned_violations": self.ref_owned_violations,
            "ref_owned_count": self.ref_owned_count,
            "trend_chain_violations": self.trend_chain_violations,
            "trend_reject_stats": self.trend_reject_stats,
            "trends_by_level": self.trends_by_level,
            "chain_turns": self.chain_turns,
            "chain_membership": self.chain_membership,
            "chain_membership_violations": self.chain_membership_violations,
            "chain_cross_rung": self.chain_cross_rung,
            "chain_head_reversals": self.chain_head_reversals,
            "signature_groups": self.signature_groups,
            "dedupe_events": self.dedupe_events,
            "trends": self.trends,
            "divergences": self.divergences,
            "divergence_report": self.divergence_report,
            "signals": self.signals,
            "signals_report": self.signals_report,
            "gaps": self.gaps,
            "bars": self.bars,
            "level_contract": self.level_contract,
        }

    def state_at(self, cursor: int) -> Dict[str, Any]:
        """回放视图：只返回 `cursor` 时点已存在/已可判的对象，不读未来。

        - `cursor > self.cursor` 直接抛 `ValueError`（快照之后不可读）；
        - 层级对象按 start/end/confirmed_at 截断；中枢按 born_at/confirmed_at；
        - 信号按四字段事件（born/confirmed/invalidated/expired）推进状态。
        返回字段与全量快照同名，但只含 ≤cursor 的部分；`as_of` 为 cursor 那根 K 的时间。
        """
        if not isinstance(cursor, int) or isinstance(cursor, bool) or cursor < 0:
            raise ValueError(f"cursor 非法：{cursor!r}")
        if cursor > self.cursor:
            raise ValueError(f"cursor({cursor}) 晚于快照时点({self.cursor})：禁止读取未来")

        def layer_state(o: Dict[str, Any]) -> Optional[str]:
            s, e = int(o["start"]["extreme_src"]), int(o["end"]["extreme_src"])
            if s > cursor:
                return None
            if e > cursor:
                return "FORMING"
            c = o.get("confirmed_at")
            return "CONFIRMED" if c is not None and int(c) <= cursor else "UNCONFIRMED"

        layers: Dict[str, List[Dict[str, Any]]] = {}
        for name in ("bis", "segments", "rungs"):
            vis = []
            for o in getattr(self, name):
                st = layer_state(o)
                if st is not None:
                    vis.append(dict(o, state_at=st))
            layers[name] = vis

        pivots = []
        for p in self.pivots:
            b = p.get("born_at")
            if b is None or int(b) > cursor:
                continue
            closed = (p.get("leave_seg") is not None and p.get("confirmed_at") is not None
                      and int(p["confirmed_at"]) <= cursor)
            pivots.append(dict(p, state_at="CLOSED" if closed else "FORMING"))

        signals = []
        for x in self.signals:
            b = x.get("born_at")
            if b is None or int(b) > cursor:
                continue
            events = [(x.get("born_at"), "CANDIDATE"), (x.get("confirmed_at"), "CONFIRMED"),
                      (x.get("invalidated_at"), "INVALIDATED"), (x.get("expired_at"), "EXPIRED")]
            st = "PENDING" if x.get("state") == "PENDING" else "CANDIDATE"
            for bar, lab in sorted((e for e in events if e[0] is not None),
                                   key=lambda e: int(e[0])):
                if int(bar) <= cursor:
                    st = lab
            if x.get("state") == "PENDING":
                st = "PENDING"
            # 2027-01-02 裁定：未确认即失效的点在失效前也应显示 PENDING（不产生信号）
            if (x.get("confirmed_at") is None and cursor >= int(x.get("born_at") or 0)
                    and (x.get("invalidated_at") is None
                         or cursor < int(x["invalidated_at"]))):
                st = "PENDING"
            signals.append(dict(x, state_at=st))

        as_of = self.bars[cursor].get("dt") if 0 <= cursor < len(self.bars) else None
        return {"cursor": cursor, "as_of": as_of, "bars": self.bars[:cursor + 1],
                "bis": layers["bis"], "segments": layers["segments"],
                "rungs": layers["rungs"], "pivots": pivots, "signals": signals}

    def to_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, default=str)

    def to_parquet(self, directory: str) -> Dict[str, str]:
        """把各层结构分别写为 parquet 表；嵌套字段以 JSON 字符串落盘。"""
        import os

        import pandas as pd  # 延迟导入：parquet 是可选能力

        os.makedirs(directory, exist_ok=True)
        payload = self.to_dict()
        tables = {}
        for name in (
            "bars",
            "merged",
            "fractals",
            "bis",
            "segments",
            "pivots",
            "rungs",
            "trends",
            "divergences",
            "signals",
        ):
            rows = payload[name]
            flat = []
            for row in rows:
                flat.append({k: (json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (dict, list)) else v) for k, v in row.items()})
            df = pd.DataFrame(flat)
            path = os.path.join(directory, f"{name}.parquet")
            df.to_parquet(path, index=False)
            tables[name] = path
        meta_path = os.path.join(directory, "meta.json")
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "symbol": self.symbol,
                    "level": self.level,
                    "config_hash": self.config_hash,
                    "bar_count": self.bar_count,
                    "last_dt": self.last_dt,
                },
                fh,
                ensure_ascii=False,
                indent=2,
            )
        tables["meta"] = meta_path
        return tables
