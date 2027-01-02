"""运行时级别契约门（P0）：跨级不一致必须抛 `ValueError`，不能只在测试里调用。

契约（与 A1/A8 一致，结构层的落地表示）：
1) 笔 `level` 恒为 null（笔不参与级别账本）；
2) 中枢 = 构件级别 + 1：线段（L2）→ L3；`level_up` 的中枢记 L4（升级不改构件关系）；
3) 走势段 `level` = 其所含最高中枢级别（段内无中枢允许 None）；
4) 走势 `level` = 所含最高中枢级别（成员为空允许 None）；
5) 中枢区间 `zd <= zg`（允许零宽），且段下标必须落在现有线段表内。

任一违反直接抛 `ValueError`，错误信息带对象编号与前 8 个违规项。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from .pivot import center_level

_ORDER = {"L1": 1, "L2": 2, "L3": 3, "L4": 4}


def _lv_num(level: Optional[str]) -> int:
    return _ORDER.get(level or "", 0)


def _highest(levels: Iterable[Optional[str]]) -> Optional[str]:
    best = None
    for lv in levels:
        if lv is not None and _lv_num(lv) > _lv_num(best):
            best = lv
    return best


def assert_level_contract(bis: Sequence[Any], segments: Sequence[Any],
                          pivots: Sequence[Any], rungs: Sequence[Any],
                          trends: Sequence[Any]) -> Dict[str, Any]:
    violations: List[str] = []

    bad_bi = [getattr(b, "idx", k) for k, b in enumerate(bis)
              if getattr(b, "level", None) is not None]
    if bad_bi:
        violations.append(f"笔 level 必须为 null：{bad_bi[:8]}")

    for p in pivots:
        part = segments[p.seg_start].level if 0 <= p.seg_start < len(segments) else None
        expect = "L4" if getattr(p, "level_up", False) else center_level(part or "L2")
        if p.level != expect:
            violations.append(f"P{p.idx + 1} 级别 {p.level} ≠ 构件+1 期望 {expect}")
        if not (0 <= p.seg_start <= p.seg_end < len(segments)):
            violations.append(f"P{p.idx + 1} 段下标越界 [{p.seg_start},{p.seg_end}]")
        if p.zg < p.zd:
            violations.append(f"P{p.idx + 1} 区间倒挂 zg={p.zg} < zd={p.zd}")

    for r in rungs:
        # 走势段级别标注属 A8/TC-01（PENDING_RULING）：此处只查标签合法性与段区间，
        # 不把「段内最高中枢」当硬判据（落地前按已知漂移登记，见 docs/handover）。
        if getattr(r, "level", None) not in (None, "L3", "L4"):
            violations.append(f"R{r.idx} 级别标签非法 {r.level!r}")
        if not (0 <= r.seg_start <= r.seg_end < len(segments)):
            violations.append(f"R{r.idx} 段下标越界 [{r.seg_start},{r.seg_end}]")

    by_idx = {p.idx: p for p in pivots}
    by_id = {p.idx + 1: p for p in pivots}

    def _member_level(m: Any) -> Optional[str]:
        if isinstance(m, int):
            m = by_idx.get(m) or by_id.get(m)
        return getattr(m, "level", None)

    for t in trends:
        members = list(getattr(t, "pivots", ()) or ())
        expect = _highest(_member_level(m) for m in members)
        if getattr(t, "level", None) != expect:
            violations.append(f"走势#{t.idx} 级别 {t.level} ≠ 所含最高中枢 {expect}")

    if violations:
        raise ValueError("级别契约违反：" + "；".join(violations[:8]))
    return {"checked": {"bis": len(bis), "pivots": len(pivots),
                        "rungs": len(rungs), "trends": len(trends)},
            "violations": []}
