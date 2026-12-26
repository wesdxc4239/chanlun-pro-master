"""结构门禁与结构事件（PR1）：每层对象产出后校验不变量，失败抛错并写 audit_events。

约定：
- 门禁只做「校验 + 记录」，不改对象、不改结构算法；
- 违反即 `StructureGateError`，绝不静默通过（不吞异常、不降级）；
- `AuditLog.events` 的元素形状固定为
  `{code, level, object, bar, action, detail}`，供引擎导出与后续审计消费。

两类事件共用同一容器：
- 阻断型（`action="blocked"`）：门禁失败，异常同时抛出，上游派生必须停止；
- 留痕型（`action` 非 blocked）：结构合法但发生过改写，例如笔端点重锚
  `BI_ENDPOINT_MOVED`（PR1-2），只记录不阻断。

PR1 落地线段链门（G1）与笔端点重锚事件；其余层（走势段/中枢/upper）按方案在后续 PR 接入。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

G1_SEGMENT_CHAIN = "G1_SEGMENT_CHAIN"
"""线段链门：首尾相接、端点价相等、方向交替、每段 >= 3 笔。"""

BI_ENDPOINT_MOVED = "BI_ENDPOINT_MOVED"
"""笔端点重锚：`_relink_prev_end` / `_repick_prev_start` 改写了笔的端点，需留痕。"""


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


def record_bi_endpoint_moved(audit: Optional[AuditLog], *, bi_idx: int, which: str,
                             old: Dict[str, Any], new: Dict[str, Any],
                             old_confirmed_at: Optional[int],
                             new_confirmed_at: Optional[int], reason: str
                             ) -> Optional[Dict[str, Any]]:
    """记录笔端点重锚（BI_ENDPOINT_MOVED），不阻断。

    `which` 只能是 `end`（`_relink_prev_end` 改上一笔终点）或 `start`
    （`_repick_prev_start` 同时改本笔起点与上一笔终点）。
    `bar` 取新端点的原始 K 线下标，便于按时间线回放核对。
    """
    if audit is None:
        return None
    return audit.record(
        BI_ENDPOINT_MOVED, level="L1", object_id=bi_idx,
        bar=new.get("extreme_src"), action="endpoint_moved",
        detail={
            "which": which,
            "reason": reason,
            "from": {"m_idx": old.get("m_idx"), "price": old.get("price"),
                     "extreme_src": old.get("extreme_src")},
            "to": {"m_idx": new.get("m_idx"), "price": new.get("price"),
                   "extreme_src": new.get("extreme_src")},
            "confirmed_at_before": old_confirmed_at,
            "confirmed_at_after": new_confirmed_at,
        },
    )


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
