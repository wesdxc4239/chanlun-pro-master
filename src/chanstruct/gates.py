"""结构门禁与结构事件（PR1）：每层对象产出后校验不变量，失败抛错并写 audit_events。

约定：
- 门禁只做「校验 + 记录」，不改对象、不改结构算法；
- 违反即 `StructureGateError`，绝不静默通过（不吞异常、不降级）；
- `AuditLog.events` 的元素形状固定为
  `{code, level, object, bar, action, detail}`，供引擎导出与后续审计消费。

PR1 只落地线段链门（G1）；其余层（走势段/中枢/upper）按方案在后续 PR 接入。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

G1_SEGMENT_CHAIN = "G1_SEGMENT_CHAIN"
"""线段链门：首尾相接、端点价相等、方向交替、每段 >= 3 笔。"""


class StructureGateError(RuntimeError):
    """结构不变量失败。异常本身即「阻断上游派生」的信号。"""

    def __init__(self, code: str, message: str, detail: Optional[Dict[str, Any]] = None):
        self.code = code
        self.detail = detail or {}
        super().__init__(f"[{code}] {message}")


class AuditLog:
    """审计事件收集器（纯内存，不落盘）。"""

    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def record(self, code: str, *, level: str, object_id: Any, bar: Optional[int] = None,
               action: str = "blocked", detail: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        event = {
            "code": code,
            "level": level,
            "object": object_id,
            "bar": bar,
            "action": action,
            "detail": detail or {},
        }
        self.events.append(event)
        return event

    def to_list(self) -> List[Dict[str, Any]]:
        return [dict(e) for e in self.events]


def check_segment_chain(seg, prev, audit: Optional[AuditLog] = None) -> None:
    """G1：校验线段链不变量。违反抛 StructureGateError，并（若有 audit）写事件。

    检查项（prev 存在时）：
    1. `seg.bi_start == prev.bi_end + 1`（覆盖不丢笔、不重叠）；
    2. `seg.start.price == prev.end.price`（端点价严格相等，不用容差）；
    3. `seg.direction != prev.direction`（涨跌交替）；
    4. `seg.bi_count >= 3`（任何情况下）。
    """
    problems: List[str] = []
    if seg.bi_count < 3:
        problems.append(f"bi_count={seg.bi_count} < 3")
    if prev is not None:
        if seg.bi_start != prev.bi_end + 1:
            problems.append(f"bi_start={seg.bi_start} != prev.bi_end+1={prev.bi_end + 1}")
        if seg.start.price != prev.end.price:
            problems.append(f"start.price={seg.start.price!r} != prev.end.price={prev.end.price!r}")
        if seg.direction == prev.direction:
            problems.append(f"direction={seg.direction} 与 prev 同向")
    if not problems:
        return
    detail = {
        "problems": problems,
        "seg": {"idx": seg.idx, "bi_start": seg.bi_start, "bi_end": seg.bi_end,
                "direction": seg.direction, "start_price": seg.start.price,
                "end_price": seg.end.price},
        "prev": None if prev is None else {
            "idx": prev.idx, "bi_start": prev.bi_start, "bi_end": prev.bi_end,
            "direction": prev.direction, "end_price": prev.end.price},
    }
    if audit is not None:
        audit.record(G1_SEGMENT_CHAIN, level=seg.level, object_id=seg.idx,
                     bar=seg.start.extreme_src, action="blocked", detail=detail)
    raise StructureGateError(G1_SEGMENT_CHAIN, "; ".join(problems), detail)
