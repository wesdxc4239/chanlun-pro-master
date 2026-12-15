"""v8.1 区间套（G2）：内部笔 + 前同向 G2 尾笔 + 前同向 m2，三者按可得证据 AND。

按审计清单 2026-11-30 P1-1/P1-2 修正：
- 前同向线段：取「前一个同向 G2 笔中枢的 tail 笔」，笔比笔，不再用 m1 段比笔；
- 走势比较段：取「前一个同向 m2（走势段）」，与父 C 段（走势段级）比较，
  不再要求 ref 落在 A 段内部（旧锚点常态为空，导致 AND 恒缺一条）；
- 缺失与否定分离：prev/ref 取不到时写 reason=NO_PREV_LINE / NO_G1_REF，
  不计入 checks 的 False；nest_state 只在可得证据上做 AND；
- 同级别：chain 的构造保证 A（m2）与 last（G1 中枢）均为 G1 级，事件里显式
  输出 level_match=True。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .force import _dir, _get, weak
from .levelguard import compare_force


def _no_anchor(reason: str) -> Dict[str, Any]:
    return {"nest_level": None, "nest_R": None, "nest_state": "NO_INNER_ANCHOR",
            "nest_dir": None, "nest_contained": False, "reason": reason,
            "checks": None, "missing": [], "tail_bar": None, "center_idx": None,
            "cmp_prev_line": None, "cmp_g1_ref": None, "cmp_levels": None}


def _tail_bi(bis: List[Any], center: Any, direction: str) -> Optional[Any]:
    s0 = int(_get(center, "seg_start"))
    s1 = int(_get(center, "seg_end"))
    same = [b for b in bis[s0:s1 + 1] if _dir(b) == direction]
    return same[-1] if same else None


def _center_base_bi(bis: List[Any], center: Any,
                    direction: str) -> Optional[Any]:
    """中枢内比较笔：固定取中枢内最后一个同向笔之前的那个同向笔。

    最新口径删除了「进入段与离开段反向时取中枢内第一个同向笔」；
    无论进入段方向如何，中枢内同向结构一律取最后一个。
    """
    s0 = int(_get(center, "seg_start"))
    s1 = int(_get(center, "seg_end"))
    same = [b for b in bis[s0:s1 + 1] if _dir(b) == direction]
    if len(same) < 2:
        return None
    return same[-2]


def _prev_ref_bi(bis: List[Any], center: Any,
                 direction: str) -> Optional[Any]:
    """前一个中枢的同向参考笔：固定取最后一个同向笔。"""
    s0 = int(_get(center, "seg_start"))
    s1 = int(_get(center, "seg_end"))
    same = [b for b in bis[s0:s1 + 1] if _dir(b) == direction]
    return same[-1] if same else None


def nest_g2(bis: List[Any], g2: List[Any], m1: List[Any], A: Any,
            parent_leg: Any, direction: str, force_bar: int,
            hard_ok: bool = True) -> Dict[str, Any]:
    """G2 区间套：在父 C 段内找最近的同向 G2 中枢做多级比较 AND。"""
    lo = int(_get(parent_leg, "start_bar"))
    hi = int(_get(parent_leg, "end_bar"))
    cands = [c for c in g2
             if _get(c, "open_bar") is not None
             and int(_get(c, "open_bar")) <= force_bar
             and int(_get(c, "start_bar")) >= lo
             and int(_get(c, "end_bar")) <= hi]
    if not cands:
        return _no_anchor("NO_INNER_CENTER")

    best: Optional[Dict[str, Any]] = None
    for c in cands:
        s0 = int(_get(c, "seg_start"))
        s1 = int(_get(c, "seg_end"))
        same = [b for b in bis[s0:s1 + 1] if _dir(b) == direction]
        if len(same) < 2:
            continue
        tail = same[-1]
        base = _center_base_bi(bis, c, direction)
        if base is None:
            continue
        if not (lo <= int(_get(tail, "start_bar"))
                and int(_get(tail, "end_bar")) <= hi):
            continue
        f_inner = compare_force(tail, base, c, kind="G3_INNER")
        if not weak(f_inner):
            continue

        missing: List[str] = []
        checks: Dict[str, bool] = {"inner": True}

        # 中枢内同向比较段：背驰段起点之前最后一个同向 m1
        # （终结段已计入背驰段，这里取它之前的同向段，图例 9-10）
        lo_parent = int(_get(parent_leg, "start_bar"))
        segs = [m for m in m1
                if _dir(m) == direction
                and int(_get(m, "end_bar")) <= lo_parent]
        prev_seg = segs[-1] if segs else None
        f_prev = (compare_force(parent_leg, prev_seg, c,
                                kind="G2_LEAVE_VS_CENTER_SEG")
                  if prev_seg is not None else None)
        if f_prev is None:
            missing.append("NO_PREV_LINE")
        else:
            # 最新口径：前置关——离开段力度必须先大于中枢内同向段，
            # 否则仍属中枢震荡，不进入背驰确认。
            checks["prev_line"] = f_prev.R_raw > 1.0

        # 进入段 A：同为 G2 线段，离开段 vs 进入段（图例 11-14 vs 5-6）
        f_ref = (compare_force(parent_leg, A, c,
                               kind="G2_LEAVE_VS_ENTRY")
                 if A is not None else None)
        if f_ref is None:
            missing.append("NO_G1_REF")
        else:
            checks["g1_ref"] = weak(f_ref)

        # 缺失不等于否定：checks 里只放可得证据；但证据不全时只能判 PARTIAL，
        # 不能凭单条 inner 就 CONFIRMED（数据不足与判据否定分开表达）。
        state = ("CONFIRMED" if (all(checks.values()) and not missing)
                 else "PARTIAL_NEST")
        if not hard_ok:
            state = "PARTIAL_NEST"
            missing = missing + ["TREND_PRECONDITION_FAIL"]
        rec = {"nest_level": "G2", "nest_R": f_inner.R,
               "nest_state": state,
               "nest_dir": direction, "nest_contained": True,
               "reason": "+".join(missing) if missing else None,
               "checks": checks, "missing": missing,
               "tail_bar": [int(_get(tail, "start_bar")), int(_get(tail, "end_bar"))],
               "center_idx": _get(c, "idx"),
               "cmp_prev_line": f_prev.R if f_prev is not None else None,
               "cmp_g1_ref": f_ref.R if f_ref is not None else None,
               "center_gate": (f_prev.R_raw > 1.0
                               if f_prev is not None else None),
               "entry_weak": (weak(f_ref) if f_ref is not None else None),
               "cmp_levels": {"inner": ["G3", "G3"],
                              "prev_line": ["G2", "G2"],
                              "g1_ref": ["G2", "G2"]}}
        if best is None or rec["tail_bar"][1] > best["tail_bar"][1]:
            best = rec
    if best is None:
        return _no_anchor("INNER_SEG_TOO_FEW")
    return best
