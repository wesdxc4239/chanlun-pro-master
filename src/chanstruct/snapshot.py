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

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "level": self.level,
            "config_hash": self.config_hash,
            "bar_count": self.bar_count,
            "last_dt": self.last_dt,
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
        }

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
