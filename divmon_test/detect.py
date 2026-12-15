"""§5/§7/§8 走势类型识别 + 三类背驰定位与判定（v6.0）。

要点（与上一版的差异，均是 v6.0 硬要求）：
- C2 盘整背驰对**常驻**：每个含完整中枢的级别都输出力度监测行（§8.3）；
- 力度用 §6 内核（已归一化的四项，R<1−eps 才衰竭）；
- 趋势背驰 T1–T6：T5 双条件（GG/DD 与 b 极值），T5_PARTIAL 不得命名 CLASS_1、转 C2；
- 盘整情况①/②分界用 ZG/ZD，“创新高”用 GG/DD，不得混用（§7.2.4）；
- 买卖点只是下游命名：一/二/三类点必须有 ref（§10.2）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .contract import Center, Element, Params, View, restrict_view
from .force import Force, MacdSeries, compute_force

LOWER = {"L2": "L1", "L1": "L0", "L0": None}


@dataclass
class DivCase:
    div_id: str
    level: str
    div_type: str                    # TREND / CONSOLIDATION_CASE1 / CONSOLIDATION_CASE2 / SMALL2BIG
    direction: str                   # 背驰段方向：up=顶背驰(卖)，down=底背驰(买)
    state: str                       # WATCH_BC_SEG / CANDIDATE / CONFIRMED / FALSIFIED
    pair: Dict[str, Any]             # bc_seg / cmp_seg / center_ref
    force: Force
    conditions: Dict[str, Any]
    new_high: Dict[str, Any]
    confidence: str
    post_bc_class: str
    flags: List[str]
    reason: str
    invalidation: List[str]
    bar: int
    ts: Any
    points: List[Dict[str, Any]] = field(default_factory=list)
    nested: Optional[Dict[str, Any]] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "div_id": self.div_id, "level": self.level,
            "period_label": self.meta.get("period_label"),
            "div_type": self.div_type, "direction": self.direction,
            "state": self.state, "pair": self.pair,
            "force": self.force.to_dict(), "conditions": self.conditions,
            "new_high": self.new_high, "confidence": self.confidence,
            "post_bc_class": self.post_bc_class, "flags": self.flags,
            "reason": self.reason, "invalidation": self.invalidation,
            "computable_at": self.bar, "ts": self.ts,
            "points": self.points, "nested": self.nested, "meta": self.meta,
        }


# ---------------------------------------------------------------- 走势类型

def trend_groups(view: View, band: str = "zg") -> List[List[Center]]:
    """连续同向且区间不重叠的中枢分组（§5.1 工程约定：重叠用 [ZD,ZG]，不用 GG/DD）。"""
    groups: List[List[Center]] = []
    for c in view.centers:
        if groups:
            prev = groups[-1][-1]
            if c.direction == prev.direction and not c.overlaps_band(prev, band):
                groups[-1].append(c)
                continue
        groups.append([c])
    return [g for g in groups if len(g) >= 2]


def view_trend_state(view: View) -> Dict[str, Any]:
    groups = trend_groups(view, "zg")
    if groups:
        g = groups[-1]
        return {"trend_type": ("TREND_UP" if g[-1].direction == "up" else "TREND_DOWN"),
                "centers": g}
    if view.centers:
        return {"trend_type": "CONSOLIDATION", "centers": view.centers[-1:]}
    return {"trend_type": "IDLE", "centers": []}


# ---------------------------------------------------------------- 工具

def _el(view: View, idx: Optional[int]) -> Optional[Element]:
    return None if idx is None else view.element(idx)


def _first_same_dir_after(view: View, ctr: Center) -> Optional[Element]:
    """中枢结束后第一根同向段（离开段；可按生长中）。"""
    for e in view.elements:
        if e.idx > ctr.end_idx and e.direction == ctr.direction:
            return e
    return None


def _last_same_dir_before(view: View, ctr: Center) -> Optional[Element]:
    """中枢之前最后一根同向段（进入段）。"""
    cand = None
    for e in view.elements:
        if e.idx < ctr.start_idx and e.direction == ctr.direction:
            cand = e
    return cand


def _internal_centers(c: Element, lower: Optional[View]) -> Optional[List[Center]]:
    if lower is None or c.child_range is None:
        return None
    i0, i1 = c.child_range
    return [ct for ct in lower.centers if i0 <= ct.start_idx and ct.end_idx <= i1]


def _breaker(view: View, lower: View, el: Element) -> Optional[View]:
    if el.child_range is None:
        return None
    return restrict_view(lower, *el.child_range)


# ---------------------------------------------------------------- 盘整背驰（C2）

def eval_consolidation(view: View, ctr: Center, params: Params,
                       macd_map: Dict[str, MacdSeries], bars,
                       incomplete: bool = False) -> Optional[DivCase]:
    """围绕单一完整中枢 A：C（中枢后第一同向段）vs A（中枢前第一同向段）。"""
    if not ctr.closed:
        return None
    seg_a = _el(view, ctr.enter_idx) or _last_same_dir_before(view, ctr)
    seg_c = _first_same_dir_after(view, ctr)
    if seg_a is None or seg_c is None:
        return None
    if seg_a.direction != ctr.direction or seg_c.direction != ctr.direction:
        return None

    level = view.level
    macd = macd_map.get(level)
    direction = seg_c.direction
    broke = (seg_c.high > ctr.zg) if direction == "up" else (seg_c.low < ctr.zd)
    case = "CONSOLIDATION_CASE2" if broke else "CONSOLIDATION_CASE1"

    force = compute_force(seg_c, seg_a, ctr, macd, params, level,
                          incomplete_c=not seg_c.completed)
    # 盘整情况①天生不破中枢 → 不可能创新高，豁免创新高校验（§7.2.4）
    new_high = {
        "exceeds_center_gg": (seg_c.high > ctr.gg) if direction == "up" else (seg_c.low < ctr.dd),
        "exceeds_cmp_seg_extreme": ((seg_c.high > seg_a.high) if direction == "up"
                                    else (seg_c.low < seg_a.low)),
        "mode": "NONE",
    }
    flags: List[str] = []
    if case == "CONSOLIDATION_CASE2" and not new_high["exceeds_center_gg"]:
        flags.append("no_center_new_high")

    bar = bars[-1].index if not seg_c.completed else seg_c.end_bar
    ts = (bars[-1].dt if not seg_c.completed else seg_c.end_dt).isoformat()
    points: List[Dict[str, Any]] = []
    reasons: List[str] = []

    if not seg_c.completed:
        state = "CANDIDATE" if force.weak(params.EPS) else "WATCH_BC_SEG"
        reasons.append("背驰段生长中：用已走 K 线算 R_now，未完成不得 CONFIRMED（§6.6）")
    elif force.R is None:
        state = "CANDIDATE"
        reasons.append("力度数据不足，仅候选")
    elif force.force_state == "NEUTRAL":
        state = "CANDIDATE"
        reasons.append("R 落入中性带 [0.95,1)，证据不足，不确认不证伪（§6.2）")
    elif force.weak(params.EPS):
        state = "CONFIRMED"
        if case == "CONSOLIDATION_CASE1":
            reasons.append("情况①：C 不破中枢且力度 C<A → 其后必有回跌/回涨（豁免创新高）")
        else:
            reasons.append("情况②：C 破中枢但力度 C<A → 先出；回抽不回中枢则三类点")
    else:
        state = "FALSIFIED"
        reasons.append(f"R={force.R:.4f} ≥ 1，力度不弱于前段，背驰不成立（§6.2）")

    op_value = "HIGH" if params.is_weekly_or_above(level) else "LOW"
    if state == "CONFIRMED":
        kind = "sell1" if direction == "up" else "buy1"
        src = ("CONSOLIDATION_QUASI" if params.is_weekly_or_above(level)
               else "SUBLEVEL_FROM_CONSOLIDATION")
        points.append({
            "kind": kind, "level": level, "price": round(seg_c.end_price, 4),
            "bar": seg_c.end_bar, "ts": seg_c.end_dt.isoformat(),
            "source": f"盘整背驰 CLASS_1（{case}, {src}）",
            "first_class_source": src, "operation_value": op_value, "bc_ref": None,
        })

    # 情况②后续：回抽段是否重回中枢 → 三类点
    follow = None
    rebound = None
    pos = view.position(seg_c.idx)
    if pos >= 0 and pos + 1 < len(view.elements):
        rebound = view.elements[pos + 1]
    if case == "CONSOLIDATION_CASE2" and rebound is not None and rebound.direction != direction:
        if direction == "up":
            follow = ("CLASS_3_BUY" if rebound.low > ctr.zg
                      else ("BACK_TO_CENTER" if rebound.low >= ctr.zd else "BROKEN_DOWN"))
        else:
            follow = ("CLASS_3_SELL" if rebound.high < ctr.zd
                      else ("BACK_TO_CENTER" if rebound.high <= ctr.zg else "BROKEN_UP"))
    elif case == "CONSOLIDATION_CASE1":
        follow = "EXPECT_PULLBACK_TO_CENTER"
    if follow in ("CLASS_3_BUY", "CLASS_3_SELL"):
        kind = "buy3" if follow == "CLASS_3_BUY" else "sell3"
        points.append({
            "kind": kind, "level": level, "price": round(rebound.end_price, 4),
            "bar": rebound.end_bar, "ts": rebound.end_dt.isoformat(),
            "source": f"盘整情况②回抽不重回中枢 → CLASS_3（center_ref={ctr.key}）",
            "center_ref": ctr.key, "div_source": f"{level}:CONS:{seg_a.idx}-{seg_c.idx}@{ctr.idx}",
        })

    if not seg_c.completed or rebound is None:
        post = "PENDING"
    elif follow in ("BACK_TO_CENTER", "EXPECT_PULLBACK_TO_CENTER"):
        post = "CENTER_EXPAND_POSSIBLE"
    elif ((direction == "up" and rebound.low <= ctr.zg)
          or (direction == "down" and rebound.high >= ctr.zd)):
        post = "CENTER_EXPAND_POSSIBLE"
    else:
        post = "LARGER_CONSOLIDATION_OR_REVERSE"

    div_id = f"{level}:CONS:{seg_a.idx}-{seg_c.idx}@{ctr.idx}"
    for p in points:
        if p["kind"] in ("buy1", "sell1"):
            p["bc_ref"] = div_id
    return DivCase(
        div_id=div_id, level=level, div_type=case, direction=direction,
        state=state, pair={"bc_seg": seg_c.idx, "cmp_seg": seg_a.idx, "center_ref": ctr.idx},
        force=force,
        conditions={"form": "F1_A_CENTER", "broke_center": broke, "follow": follow,
                    "case": case, "incomplete": not seg_c.completed},
        new_high=new_high, confidence=("MEDIUM" if not seg_c.completed else "HIGH"),
        post_bc_class=post, flags=flags, reason="；".join(reasons),
        invalidation=[
            f"若 R 回升至 ≥1，背驰不成立（§6.2）",
            f"情况①失效：C 反向突破中枢 [{ctr.zd:.4f}, {ctr.zg:.4f}]",
        ],
        bar=bar, ts=ts, points=points,
        meta={"period_label": params.period_label(level), "center": ctr.key,
              "zg": ctr.zg, "zd": ctr.zd, "gg": ctr.gg, "dd": ctr.dd,
              "bc_start_bar": seg_c.start_bar, "bc_end_bar": seg_c.end_bar,
              "bc_completed": seg_c.completed},
    )


# ---------------------------------------------------------------- 趋势背驰（C1）

def eval_trend(view: View, group: List[Center], params: Params,
               macd_map: Dict[str, MacdSeries], bars,
               lower_view_factory) -> Optional[DivCase]:
    """a+A+b+B+c：c vs b，T1–T6。不满足 T5 时降级为围绕 B 的 C2（§7.1.1）。"""
    A, B = group[-2], group[-1]
    if not (A.closed and B.closed):
        return None
    seg_b = _first_same_dir_after(view, A)
    seg_c = _first_same_dir_after(view, B)
    if seg_b is None or seg_c is None:
        return None
    if seg_b.direction != B.direction or seg_c.direction != B.direction:
        return None

    level = view.level
    macd = macd_map.get(level)
    direction = seg_c.direction
    lower = lower_view_factory(seg_c)
    inner = _internal_centers(seg_c, lower)
    incomplete = not seg_c.completed

    # T5 双条件（§7.1.1）
    if direction == "up":
        c1 = seg_c.high > B.gg
        c2 = seg_c.high > seg_b.high
    else:
        c1 = seg_c.low < B.dd
        c2 = seg_c.low < seg_b.low
    t5_mode = ("BOTH" if (c1 and c2) else
               "CENTER_ONLY" if (c1 and not c2) else
               "CMP_ONLY" if (not c1 and c2) else "NONE")
    # T3：c 含对 B 的三类点
    t3 = bool(B.third_point is not None and B.third_point.seg_idx == seg_c.idx)
    t6 = None if inner is None else (len(inner) >= 2)

    force = compute_force(seg_c, seg_b, B, macd, params, level, incomplete_c=incomplete)
    flags: List[str] = []
    if t5_mode == "CENTER_ONLY":
        flags.append("T5_PARTIAL")
        flags.append("NEW_HIGH_VS_CENTER_ONLY")
    elif t5_mode in ("CMP_ONLY", "NONE"):
        flags.append("T5_FAIL")
    if t6 is False and t3:
        flags.append("T3_ONLY")

    # T5 不满足（含只破 GG 未创 b 新极值的 PARTIAL）→ 降级围绕 B 的 C2（§7.1.1 / 行170）
    if t5_mode in ("CENTER_ONLY", "CMP_ONLY", "NONE"):
        downgraded = eval_consolidation(view, B, params, macd_map, bars, incomplete)
        if downgraded is not None:
            for f in flags:
                if f in ("T5_FAIL", "T5_PARTIAL"):
                    downgraded.flags.append(f)
            downgraded.conditions["downgraded_from"] = (
                "TREND_T5_PARTIAL" if t5_mode == "CENTER_ONLY" else "TREND_T5_FAIL")
            downgraded.reason = "趋势 T5 未达双条件 → 按第37课转 C2 盘整背驰；" + downgraded.reason
        return downgraded

    t1 = True   # group 已保证 A、B 同向且 [ZD,ZG] 不重叠
    t2 = True   # 单视图下 c 与 b 同级（SAME_LEVEL）；T2 由 T3 体现（行168"也就是说"）
    t4 = True   # level(b) ≤ level(c)：同视图相等
    ok_structural = t1 and t2 and t3 and t5_mode == "BOTH" and t4
    if t3 is False:
        flags.append("T3_MISSING")

    bar = bars[-1].index if incomplete else seg_c.end_bar
    ts = (bars[-1].dt if incomplete else seg_c.end_dt).isoformat()
    points: List[Dict[str, Any]] = []
    reasons: List[str] = []

    if incomplete:
        state = "CANDIDATE" if force.weak(params.EPS) else "WATCH_BC_SEG"
        reasons.append("c 生长中：R_now，不 CONFIRMED（§6.6）")
    elif force.R is None:
        state = "CANDIDATE"; reasons.append("力度数据不足")
    elif force.force_state == "NEUTRAL":
        state = "CANDIDATE"; reasons.append("R 中性带，证据不足（§6.2）")
    elif not ok_structural:
        state = "FALSIFIED"
        reasons.append("结构硬条件不满足（T3 缺失），不得命名一类")
    elif force.weak(params.EPS):
        state = "CONFIRMED"
        reasons.append(f"趋势背驰：R={force.R:.4f}<1−eps，c 较 b 衰竭（§7.1.3）")
    else:
        state = "FALSIFIED"
        reasons.append(f"R={force.R:.4f} ≥ 1，力度不弱于前段")

    if state == "CONFIRMED":
        kind = "sell1" if direction == "up" else "buy1"
        points.append({
            "kind": kind, "level": level, "price": round(seg_c.end_price, 4),
            "bar": seg_c.end_bar, "ts": seg_c.end_dt.isoformat(),
            "source": "趋势背驰 CLASS_1（TREND_BC）",
            "first_class_source": "TREND_BC", "operation_value": "HIGH" if level == "L2" else "MEDIUM",
            "bc_ref": f"{level}:TREND:{seg_b.idx}-{seg_c.idx}@{B.idx}",
        })

    rebound = None
    pos = view.position(seg_c.idx)
    if pos >= 0 and pos + 1 < len(view.elements):
        rebound = view.elements[pos + 1]
    if not seg_c.completed or rebound is None:
        post = "PENDING"
    elif ((direction == "up" and rebound.low <= B.zg) or (direction == "down" and rebound.high >= B.zd)):
        post = "CENTER_EXPAND_POSSIBLE"
    else:
        post = "LARGER_CONSOLIDATION_OR_REVERSE"

    div_id = f"{level}:TREND:{seg_b.idx}-{seg_c.idx}@{B.idx}"
    return DivCase(
        div_id=div_id, level=level, div_type="TREND", direction=direction, state=state,
        pair={"bc_seg": seg_c.idx, "cmp_seg": seg_b.idx, "center_ref": B.idx},
        force=force,
        conditions={"T1": t1, "T2_via_T3": t2, "T3": t3, "T4": t4,
                    "T5": t5_mode, "T6": t6, "compare_mode": "SAME_LEVEL"},
        new_high={"mode": t5_mode, "exceeds_center_gg": c1, "exceeds_cmp_seg_extreme": c2},
        confidence=("LOW" if t6 is False else "HIGH"), post_bc_class=post,
        flags=flags, reason="；".join(reasons), invalidation=[
            f"若 R 回升至 ≥1 或 c 再创新高而面积不缩，背驰不成立",
            f"趋势背驰预期至少回 B 中枢 [{B.zd:.4f}, {B.zg:.4f}]",
        ],
        bar=bar, ts=ts, points=points,
        meta={"period_label": params.period_label(level),
              "A": A.key, "B": B.key, "B_zg": B.zg, "B_zd": B.zd, "B_gg": B.gg, "B_dd": B.dd,
              "bc_start_bar": seg_c.start_bar, "bc_end_bar": seg_c.end_bar,
              "bc_completed": seg_c.completed, "inner_center_count": (None if inner is None else len(inner))},
    )


# ---------------------------------------------------------------- 区间套（§9.1）

def refine(case: DivCase, views: Dict[str, View], params: Params,
           macd_map: Dict[str, MacdSeries], bars) -> Dict[str, Any]:
    layers: List[Dict[str, Any]] = []
    if case.state != "CONFIRMED":
        return {"layers": layers, "status": "NOT_CONFIRMED", "contraction_reached_min": False}

    cur, view = case, views[case.level]
    depth, streak = 0, 0
    status = "RANGE_CONTRACTED"
    while True:
        if cur.force.R is not None and cur.force.R >= 1.0 - params.EPS:
            layers.append({"level": cur.level, "pair": cur.pair, "R": round(cur.force.R, 6),
                           "state": cur.state, "status": "BC_FALSIFIED",
                           "note": "力度大于前段，背驰段不成立（第61课）"})
            status = "BC_FALSIFIED"; break
        if depth >= params.MAX_DEPTH:
            status = "MAX_DEPTH"; break
        lower_lv = LOWER.get(view.level)
        if lower_lv is None:
            status = "MIN_LEVEL"; break
        c = view.element(cur.pair["bc_seg"])
        if c is None or c.child_range is None:
            status = "RANGE_CONTRACTED"; break
        sub = restrict_view(views[lower_lv], *c.child_range)

        def factory(el: Element, _lv: str = LOWER.get(lower_lv)) -> Optional[View]:
            if _lv is None or el.child_range is None:
                return None
            return restrict_view(views[_lv], *el.child_range)

        sub_case: Optional[DivCase] = None
        if cur.div_type == "TREND":
            groups = trend_groups(sub, "zg")
            if groups:
                sub_case = eval_trend(sub, groups[-1], params, macd_map, bars, factory)
        elif sub.centers:
            sub_case = eval_consolidation(sub, sub.centers[-1], params, macd_map, bars)

        if sub_case is None:
            layers.append({"level": lower_lv, "pair": None, "R": None, "state": "IDLE",
                           "status": "RANGE_CONTRACTED",
                           "note": "次级别无中枢/无背驰且力度未放大 → 区间收缩到当前段"})
            status = "RANGE_CONTRACTED"; break
        layers.append({"level": lower_lv, "pair": sub_case.pair,
                       "R": (None if sub_case.force.R is None else round(sub_case.force.R, 6)),
                       "state": sub_case.state,
                       "status": ("SUBLEVEL_BC" if sub_case.state == "CONFIRMED"
                                  else ("BC_FALSIFIED" if sub_case.state == "FALSIFIED"
                                        else "RANGE_CONTRACTED")),
                       "note": sub_case.reason})
        if sub_case.state == "CONFIRMED":
            depth += 1; cur = sub_case; view = sub; streak = 0; continue
        if sub_case.state == "FALSIFIED" and sub_case.force.R is not None \
                and sub_case.force.R >= 1.0 - params.EPS:
            status = "BC_FALSIFIED"; break
        streak += 1
        if streak >= 2:
            status = "TWO_FALSIFIED"; break
        status = "RANGE_CONTRACTED"; break

    return {"layers": layers, "status": status,
            "contraction_reached_min": status in ("MAX_DEPTH", "MIN_LEVEL", "TWO_FALSIFIED"),
            "note": "区间套定位的是区间不是唯一点——级别不是无限可分的（第27课）"}


# ---------------------------------------------------------------- 二类点（§10.2）

def class2_points(view: View, cases: List[DivCase], bars) -> List[Dict[str, Any]]:
    """一买/一卖之后，次级别回抽不创新低/新高 → 二类点（不必以一买为前提的第二种来源另行标注）。"""
    out: List[Dict[str, Any]] = []
    for case in cases:
        if case.state != "CONFIRMED" or case.div_type == "SMALL2BIG":
            continue
        c = view.element(case.pair["bc_seg"])
        if c is None or not c.completed:
            continue
        pos = view.position(c.idx)
        if pos < 0 or pos + 2 >= len(view.elements):
            continue
        d = view.elements[pos + 2]     # 中间隔一个反向段
        if d.direction != c.direction or not d.completed:
            continue
        if c.direction == "down" and not (d.low > c.low):
            continue
        if c.direction == "up" and not (d.high < c.high):
            continue
        kind = "buy2" if c.direction == "down" else "sell2"
        out.append({
            "kind": kind, "level": view.level, "price": round(d.end_price, 4),
            "bar": d.end_bar, "ts": d.end_dt.isoformat(),
            "source": f"一{'买' if kind == 'buy2' else '卖'}后回抽不创新{'低' if kind == 'buy2' else '高'}",
            "class1_ref": case.div_id, "pair": {"class1": c.idx, "class2": d.idx},
        })
    return out


def third_point_structural(view: View) -> List[Dict[str, Any]]:
    """中枢封口结构三类点（div_source=STRUCTURE_ONLY，与背驰来源的三类点分开标注）。"""
    out: List[Dict[str, Any]] = []
    for ctr in view.centers:
        tp = ctr.third_point
        if tp is None:
            continue
        out.append({
            "kind": tp.kind, "level": view.level, "price": round(tp.price, 4),
            "bar": tp.bar, "ts": None,
            "source": f"中枢封口结构三类点（{ctr.key}）",
            "center_ref": ctr.key, "div_source": "STRUCTURE_ONLY",
        })
    return out
