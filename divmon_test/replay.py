"""逐根因果回放（"当下是否存在背驰"）+ 走势形成时批量判定（各级别买卖点）。

两条线，互不替代：
A. 批量线（各级别走势形成时）：对每个**已完成**中枢做 C2（盘整对）常驻判定，
   对每组同向不重叠中枢做 C1（趋势对）判定；买卖点是其下游命名。
B. 逐根线（每个当下）：按 K 线时间顺序，对每个级别"最后一个已知完整中枢"的
   背驰段（正在生长）逐根计算 R_now，维护 WATCH→CANDIDATE→CONFIRMED/FALSIFIED 状态机。

无未来函数（【工程约定】）：结构由 ChanEngine 确定性复放生成；逐根回放时只用
`end_bar ≤ t` 的已完成构件 + 起点已出现的生长构件（§4.2"只用 ≤ 当前时刻"）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .contract import (Center, Element, Params, View, center_known_bar,
                       growing_copy, restrict_view)
from .detect import (DivCase, class2_points, eval_consolidation, eval_trend,
                     refine, third_point_structural, trend_groups)
from .force import MacdSeries, compute_force


# ---------------------------------------------------------------- A. 批量线

def batch_cases(views: Dict[str, View], params: Params,
                macd_map: Dict[str, MacdSeries], bars,
                levels=("L1", "L2")) -> List[DivCase]:
    """对已完成结构做 C1 + C2 判定（走势形成时的"事后确定"判定）。"""
    by_id: Dict[str, DivCase] = {}
    for lv in levels:
        view = views[lv]
        lower_lv = {"L2": "L1", "L1": "L0"}.get(lv)

        def factory(el: Element, _l=lower_lv) -> Optional[View]:
            if _l is None or el.child_range is None:
                return None
            return restrict_view(views[_l], *el.child_range)

        # C1 趋势对
        for g in trend_groups(view, "zg"):
            case = eval_trend(view, g, params, macd_map, bars, factory)
            if case is not None:
                by_id[case.div_id] = case
        # C2 盘整对（常驻：每个完整中枢都输出一行）
        for ctr in view.centers:
            if not ctr.closed:
                continue
            case = eval_consolidation(view, ctr, params, macd_map, bars)
            if case is not None and case.div_id not in by_id:
                by_id[case.div_id] = case
    return list(by_id.values())


def force_rows(cases: List[DivCase]) -> List[Dict[str, Any]]:
    """§13.1 主输出：每个比较对一行（即使断言全灭也必须非空，逐条写跳过/结论）。"""
    rows: List[Dict[str, Any]] = []
    for c in cases:
        f = c.force
        rows.append({
            "level": c.level,
            "pair_type": ("C1" if c.div_type == "TREND" else "C2"),
            "pair_mode": "PERSISTENT",
            "consolidation_form": c.conditions.get("form"),
            "div_id": c.div_id,
            "segment_pair": {
                "bc_seg_id": c.pair["bc_seg"], "cmp_seg_id": c.pair["cmp_seg"],
                "bc_interval": [f.seg_c.get("start_bar"), f.seg_c.get("end_bar")],
                "cmp_interval": [f.seg_b.get("start_bar"), f.seg_b.get("end_bar")],
            },
            "structure": {
                "trend_type": ("TREND" if c.div_type == "TREND" else "CONSOLIDATION"),
                "center_ref": c.pair["center_ref"],
                "zg": c.meta.get("zg", c.meta.get("B_zg")),
                "zd": c.meta.get("zd", c.meta.get("B_zd")),
                "gg": c.meta.get("gg", c.meta.get("B_gg")),
                "dd": c.meta.get("dd", c.meta.get("B_dd")),
            },
            "force": f.to_dict(),
            "force_input": {"seg_c": f.seg_c, "seg_b": f.seg_b},
            "macd": f.macd,
            "force_state": f.force_state,
            "compare_mode": c.conditions.get("compare_mode", "SAME_LEVEL"),
            "incomplete": f.seg_c.get("completed") is False,
            "new_high": c.new_high,
            "div_state": c.state,
            "bc_type": c.div_type,
            "confidence": c.confidence,
            "post_bc_class": c.post_bc_class,
            "flags": c.flags,
            "note": c.reason,
        })
    return rows


# ---------------------------------------------------------------- B. 逐根线

def _known_centers(view: View, t: int) -> List[Center]:
    out = []
    for c in view.centers:
        kb = center_known_bar(view, c)
        if 0 <= kb <= t:
            out.append(c)
    return out


def _live_pair(view: View, ctr: Center) -> Optional[Dict[str, Any]]:
    """返回该中枢的 C2 比较对（cmp=进入段，bc=中枢后第一同向段，可为生长中）。"""
    seg_a = view.element(ctr.enter_idx) if ctr.enter_idx is not None else None
    if seg_a is None:
        before = [e for e in view.elements if e.idx < ctr.start_idx and e.direction == ctr.direction]
        seg_a = before[-1] if before else None
    seg_c = None
    for e in view.elements:
        if e.idx > ctr.end_idx and e.direction == ctr.direction:
            seg_c = e
            break
    if seg_a is None or seg_c is None:
        return None
    # 与批量线一致：围绕同一中枢的前后两段必须同向（否则不构成该方向的盘整背驰）
    if seg_a.direction != ctr.direction or seg_c.direction != ctr.direction:
        return None
    return {"seg_a": seg_a, "seg_c": seg_c}


def live_timeline(views: Dict[str, View], params: Params,
                  macd_map: Dict[str, MacdSeries], bars,
                  levels=("L1", "L2")) -> Dict[str, Any]:
    """逐根回放：对每个级别、每个当下，测最后一个已知完整中枢的背驰段力度。"""
    timeline: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    states: Dict[str, Dict[str, Any]] = {}
    n = len(bars)

    def emit(t, ev_type, level, div_type, state, pair, force, note=""):
        events.append({
            "bar": t, "ts": bars[t].dt.isoformat(), "event_type": ev_type,
            "level": level, "div_type": div_type, "state": state, "pair": pair,
            "R": (None if force is None or force.R is None else round(force.R, 6)),
            "r_amp": (None if force is None or force.r_amp is None else round(force.r_amp, 6)),
            "r_slope": (None if force is None or force.r_slope is None else round(force.r_slope, 6)),
            "r_time": (None if force is None or force.r_time is None else round(force.r_time, 6)),
            "r_ctr": (None if force is None or force.r_ctr is None else round(force.r_ctr, 6)),
            "note": note,
        })

    for t in range(n):
        for lv in levels:
            view = views[lv]
            centers = _known_centers(view, t)
            if not centers:
                continue
            ctr = centers[-1]
            lp = _live_pair(view, ctr)
            if lp is None:
                continue
            seg_a, seg_c = lp["seg_a"], lp["seg_c"]
            if seg_c.start_bar > t:
                # 离开段尚未开始
                key = f"{lv}:{ctr.idx}:WAIT"
                if states.get(key) != "WATCH_FIRST_SEG":
                    states[key] = "WATCH_FIRST_SEG"
                    emit(t, "WATCH_FIRST_SEG", lv, "CONSOLIDATION", "WATCH_BC_SEG",
                         {"cmp_seg": seg_a.idx, "center_ref": ctr.idx}, None,
                         "中枢已完成，背驰段尚未走出")
                continue

            incomplete = seg_c.end_bar > t
            # 该 C2 比较对已封口后不再逐根重复记录（避免同一完成段刷屏）
            if not incomplete and t > seg_c.end_bar:
                continue
            seg_c_t = growing_copy(seg_c, t, bars) if incomplete else seg_c
            force = compute_force(seg_c_t, seg_a, ctr, macd_map.get(lv), params, lv,
                                  incomplete_c=incomplete)
            key = f"{lv}:{ctr.idx}:{seg_c.idx}"
            st = states.setdefault(key, {"state": "WATCH_BC_SEG", "cand": False,
                                         "confirmed": False, "falsified": False})
            t_expected = max(seg_a.bar_count, 1)
            progress = round(min(1.0, seg_c_t.bar_count / t_expected), 4)

            row = {
                "bar": t, "ts": bars[t].dt.isoformat(), "level": lv,
                "div_id": f"{lv}:CONS:{seg_a.idx}-{seg_c.idx}@{ctr.idx}",
                "bc_seg": seg_c.idx, "cmp_seg": seg_a.idx, "center_ref": ctr.idx,
                "direction": seg_c.direction, "T_now": seg_c_t.bar_count,
                "progress": progress, "incomplete": incomplete,
                "R_now": (None if force.R is None else round(force.R, 6)),
                "r_amp": (None if force.r_amp is None else round(force.r_amp, 6)),
                "r_slope": (None if force.r_slope is None else round(force.r_slope, 6)),
                "r_time": (None if force.r_time is None else round(force.r_time, 6)),
                "r_ctr": (None if force.r_ctr is None else round(force.r_ctr, 6)),
                "force_state": force.force_state, "div_state": st["state"],
            }
            timeline.append(row)

            pair = {"bc_seg": seg_c.idx, "cmp_seg": seg_a.idx, "center_ref": ctr.idx}
            if force.conflict and not st.get("conflict_emitted"):
                st["conflict_emitted"] = True
                emit(t, "CONFLICT_WARNING", lv, "CONSOLIDATION", st["state"], pair, force,
                     "几何与 MACD 方向不一致，以几何为准（§2.5）")

            if incomplete:
                # 生长段：progress<0.3 只报数值不发预警（§6.6）
                if force.weak(params.EPS) and progress >= 0.3 and not st["cand"]:
                    st["cand"] = True
                    st["state"] = "CANDIDATE"
                    row["div_state"] = "CANDIDATE"
                    emit(t, "BC_CANDIDATE", lv, "CONSOLIDATION", "CANDIDATE", pair, force,
                         f"生长段 R_now={force.R:.4f}<1−eps，候选（progress={progress}）")
            else:
                if force.R is not None and force.weak(params.EPS) and not st["confirmed"]:
                    st["confirmed"] = True
                    st["state"] = "CONFIRMED"
                    row["div_state"] = "CONFIRMED"
                    emit(t, "BC_CONFIRMED", lv, "CONSOLIDATION", "CONFIRMED", pair, force,
                         f"背驰段完成，R_final={force.R:.4f}<1−eps")
                elif force.R is not None and force.R >= 1.0 and not st["falsified"]:
                    st["falsified"] = True
                    st["state"] = "FALSIFIED"
                    row["div_state"] = "FALSIFIED"
                    emit(t, "BC_FALSIFIED", lv, "CONSOLIDATION", "FALSIFIED", pair, force,
                         f"背驰段完成，R={force.R:.4f}≥1，背驰不成立（§6.2）")

    return {"timeline": timeline, "events": events,
            "live_states": states, "n_bars": n}


# ---------------------------------------------------------------- 汇总

def all_points(views: Dict[str, View], cases: List[DivCase], params: Params,
               bars) -> List[Dict[str, Any]]:
    """买卖点 = 背驰判定下游命名（一/二类来自背驰；三类分背驰源与结构源）。"""
    pts: List[Dict[str, Any]] = []
    for c in cases:
        for p in c.points:
            q = dict(p)
            q.setdefault("div_type", c.div_type)
            q.setdefault("div_id", c.div_id)
            q.setdefault("state", c.state)
            q["ts"] = q.get("ts") or c.ts
            pts.append(q)
    for lv in ("L2", "L1"):
        pts.extend(class2_points(views[lv],
                                 [c for c in cases if c.level == lv], bars))
        for p in third_point_structural(views[lv]):
            e = views[lv].element(0)
            p["ts"] = (bars[p["bar"]].dt.isoformat()
                       if p.get("bar") is not None and 0 <= p["bar"] < len(bars) else None)
            pts.append(p)
    # 去重
    seen, out = set(), []
    for p in pts:
        k = (p["kind"], p["level"], p.get("bar"), round(float(p.get("price") or 0), 2))
        if k in seen:
            continue
        seen.add(k)
        out.append(p)
    out.sort(key=lambda x: (x.get("bar") if x.get("bar") is not None else 0, x["level"], x["kind"]))
    return out
