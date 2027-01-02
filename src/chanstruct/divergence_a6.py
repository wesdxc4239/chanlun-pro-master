"""PR2-A：背驰重建（A3 + A6 终裁，2026-12-29）。

**旧 97 条整体归档 deprecated**（由 `divergence.py` 的线段级旧口径产出），不进本账本、
不作账本数、不得写成 97+15=112。

新账本从 19 条走势类型（10 TREND + 9 PAN）重建：

- **A3 层级**：L3 的 a/b/c 用线段，L4 用走势段（rung）；两级独立、不跨级比较；
- **A6 比较对象**：趋势链取末两中枢 A、B，`b=pick_departure(A,dir)`、
  `c=pick_departure(B,dir)`，候选序 `depart_seg` → `last_absorbed`；
  禁止 `_same_dir_ref` 当 b、禁止跨段拼、禁止用 a 代 b；
- **G10 修订**：删掉「b/c 首尾相接」（b 是 A→B 连接段，中间隔着 B，本就不相邻），
  改为校验 b 是 A→B 连接段、c 是 B 离开段、A/B 同链相邻、b/c 同向同级同链、
  b 在 c 前、b≠c；c 可为 `last_absorbed`；
- **new_extreme 必需**（range 口径）：up `c.hi > b.hi`、down `c.lo < b.lo`，
  失败**真删**（不进 `divergences[]`、不进信号），只在 `div_rejects[]` 记原因与 c 锚点；
- **引用角色**：b/c 落在 L4 吸收段时允许（`b_owned_by`），但落在 L4 **核心**内则
  reject `b_owned_by_core`（防 P34/P44 型重复对象复发）；
- **L4 独立成账**：`level=L4`，去重键含 level，不替代 L3；
- **PAN 只诊断**：`kind=PAN`、`role=diagnostic`，比 b（离开）vs a（进入），
  A4 签字前不产生买卖点、不进 signals；
- **G11 容量**：每趋势链 ≤1 TREND、每盘整链 ≤1 PAN、合计 ≤19、
  `legacy_v9_97_in_ledger == 0`。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import ChanConfig
from .divergence import BaseScorer
from .macd import Macd
from .types import Bar, Pivot, Segment, Trend

WEIGHTS = {"amplitude": 0.4, "area": 0.4, "slope": 0.2}
OPPOSITE = {"up": "down", "down": "up"}
MAX_TOTAL = 19
MAX_TREND = 10
MAX_TREND_L4 = 3


# ---------------------------------------------------------------- 单位与度量
def _metrics(unit: Dict[str, Any], macd: Macd, bars: Sequence[Bar]) -> Dict[str, float]:
    i0, i1 = unit["bars"]
    lo, hi = min(i0, i1), max(i0, i1)
    duration = max(1, hi - lo + 1)
    rlo = min(bars[j].low for j in range(lo, hi + 1))
    rhi = max(bars[j].high for j in range(lo, hi + 1))
    amp = rhi - rlo
    return {"amplitude": amp, "duration": float(duration),
            "area": macd.abs_area(lo, hi), "slope": amp / duration,
            "hi": rhi, "lo": rlo}


def _unit_seg(idx: int, segments: Sequence[Segment]) -> Dict[str, Any]:
    s = segments[idx]
    i0, i1 = sorted((s.start.extreme_src, s.end.extreme_src))
    return {"type": "seg", "idx": idx, "span": [idx, idx], "bars": [i0, i1],
            "direction": s.direction, "level": "L3"}


def _unit_rung(rung: Any, segments: Sequence[Segment]) -> Dict[str, Any]:
    s0, s1 = segments[rung.seg_start], segments[rung.seg_end]
    i0 = min(s0.start.extreme_src, s0.end.extreme_src)
    i1 = max(s1.start.extreme_src, s1.end.extreme_src)
    return {"type": "rung", "idx": rung.idx, "span": [rung.seg_start, rung.seg_end],
            "bars": [i0, i1], "direction": rung.direction, "level": "L4"}


def pivot_bounds(pivot: Pivot, segments: Sequence[Segment]) -> Tuple[int, int]:
    """中枢在 bar 轴上的边界：`s1` = 首段起点、`e1` = 末段终点（与页面 canon 一致）。"""
    s1 = int(segments[pivot.seg_start].start.extreme_src)
    e1 = int(segments[pivot.seg_end].end.extreme_src)
    return s1, e1


def pick_departure(pivot: Pivot, direction: str,
                   segments: Sequence[Segment]) -> Tuple[Optional[int], str]:
    """A6 候选序：`depart_seg`（leave_seg）→ `last_absorbed`（seg_end）。

    返回 (线段下标, 来源)；来源 ∈ {"depart_seg","last_absorbed","missing"}。
    仅用于 **c**（A6-R2 第 4 条：c 不变）。
    """
    for src, idx in (("depart_seg", getattr(pivot, "leave_seg", None)),
                     ("last_absorbed", pivot.seg_end)):
        if idx is None or not (0 <= idx < len(segments)):
            continue
        if segments[idx].direction == direction:
            return idx, src
    return None, "missing"


# ---------------------------------------------------------------- A4a（MACD 力度门）
MACD_PARAMS_BY_LEVEL = {"L3": (12, 26, 9), "L4": (300, 650, 225)}
"""A4a：按级别选参，单一时序——**原始 1m 收盘价**上算 EMA/DIF/DEA，不重采样、
不用包含处理后的 K 线、不建第二套。HIST = 2*(DIF-DEA)。"""

FORCE_GATES = ("r_amp", "r_slope", "r_area", "r_dif", "r_dea")
FORCE_EPS = 1e-6
FORCE_THRESHOLDS: Dict[str, Dict[str, float]] = {}


def macd_for_level(level: str, bars: Sequence[Bar], cache: Dict[str, Any]) -> Any:
    from .macd import Macd

    if level not in cache:
        m = Macd(*MACD_PARAMS_BY_LEVEL[level])
        m.compute(list(bars))
        cache[level] = m
    return cache[level]


def same_dir_stats(macd: Any, i0: int, i1: int, direction: str) -> Dict[str, Any]:
    """同向取值：area=Σ|HIST|（仅同向柱）、peak_dif/peak_dea=同向 max|DIF/DEA|。

    禁止 `abs(sum(HIST))`、禁止把反向柱计入。分母由 bars==0 触发 None。
    """
    sign = 1 if direction == "up" else -1
    lo, hi = min(i0, i1), max(i0, i1)
    hi = min(hi, len(macd.hist) - 1)
    area = 0.0
    peak_dif = peak_dea = 0.0
    n = 0
    prev = None
    crosses = 0
    for j in range(lo, hi + 1):
        h = macd.hist[j]
        s = 1 if h > 0 else (-1 if h < 0 else 0)
        if s != 0:
            if prev is not None and s != prev:
                crosses += 1
            prev = s
        if s == sign:
            area += abs(h)
            peak_dif = max(peak_dif, abs(macd.dif[j]))
            peak_dea = max(peak_dea, abs(macd.dea[j]))
            n += 1
    return {"area": area, "peak_dif": peak_dif, "peak_dea": peak_dea,
            "bars": n, "cross": crosses, "len": hi - lo + 1, "span": [lo, hi]}


def _ratio(a: float, b: float) -> Optional[float]:
    if b is None or abs(b) <= FORCE_EPS:
        return None
    return a / b


def force_gates(level: str, cur: Dict[str, float], ref: Dict[str, float],
                cur_s: Dict[str, Any], ref_s: Dict[str, Any],
                thresholds: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """五门全 required：r_amp/r_slope/r_area/r_dif/r_dea，默认阈值 1.0。

    任一门 None（分母 ≤1e-6 或该 span 无同向柱/同向 DIF/DEA）→ FAIL `macd_undefined`。
    """
    th = {k: 1.0 for k in FORCE_GATES}
    th.update(thresholds or {})
    r = {
        "r_amp": _ratio(cur["amplitude"], ref["amplitude"]),
        "r_slope": _ratio(cur["slope"], ref["slope"]),
        "r_area": (_ratio(cur_s["area"], ref_s["area"])
                   if cur_s["bars"] and ref_s["bars"] else None),
        "r_dif": (_ratio(cur_s["peak_dif"], ref_s["peak_dif"])
                  if cur_s["bars"] and ref_s["bars"] else None),
        "r_dea": (_ratio(cur_s["peak_dea"], ref_s["peak_dea"])
                  if cur_s["bars"] and ref_s["bars"] else None),
    }
    gates = {}
    for k in FORCE_GATES:
        v = r[k]
        if v is None:
            gates[k] = {"ok": False, "value": None, "reason": "macd_undefined"}
        else:
            gates[k] = {"ok": v < th[k], "value": round(v, 4), "threshold": th[k]}
    fails = [k for k in FORCE_GATES if not gates[k]["ok"]]
    return {"params": MACD_PARAMS_BY_LEVEL[level], "ratios": r, "gates": gates,
            "fails": fails, "pass": not fails,
            "len_ratio": (round(cur_s["len"] / ref_s["len"], 4) if ref_s["len"] else None),
            "cross_b": ref_s["cross"], "cross_c": cur_s["cross"],
            "area_b": round(ref_s["area"], 4), "area_c": round(cur_s["area"], 4)}


def pick_b(A: Pivot, B: Pivot, direction: str, segments: Sequence[Segment],
           cfg: ChanConfig) -> Dict[str, Any]:
    """A6-R2（2026-12-29）：b 按 `B.enter_seg` 方向分流，**不再**从 A 取。

    1) `B.enter_seg.dir == T.dir` → b = B.enter_seg，gap=0，`b_source="B.enter_seg"`；
       该段不合规 → 直接 reject，**不得退回 A.last_absorbed**；
    2) 反向（回抽进入）→ b = B.enter_seg 紧前一段，须同向、首尾相接、gap 段反向、
       且 b 是 A 的引用位；`b_gap="enter_pullback"`，gap=1；紧前段不合规 → b_missing，
       **不继续往前找**（禁止 gap>1）；
    3) `B.enter_seg is None`（边界）→ b = B 核心前最后一条同向段（须 A 引用位），
       gap=0，`b_source="boundary_last_leg"`；无 → b_missing。
    """
    e = B.enter_seg
    eps = 1e-9
    if e is None or not (0 <= e < len(segments)):
        for j in (B.seg_start - 1, B.seg_start - 2):
            if (0 <= j < len(segments) and segments[j].direction == direction
                    and j in (getattr(A, "leave_seg", None), A.seg_end)):
                return {"status": "ok", "seg": j, "source": "boundary_last_leg",
                        "gap": 0, "gap_seg": None}
        return {"status": "reject", "reason": "b_missing",
                "detail": "boundary: B.enter_seg 缺失且核心前无合规同向段"}
    if segments[e].direction == direction:
        return {"status": "ok", "seg": e, "source": "B.enter_seg",
                "gap": 0, "gap_seg": None}
    b = e - 1
    if not (0 <= b < len(segments)):
        return {"status": "reject", "reason": "b_missing",
                "detail": "enter_pullback: 紧前段不存在"}
    if segments[b].direction != direction:
        return {"status": "reject", "reason": "b_missing",
                "detail": "enter_pullback: 紧前段方向不符（gap>1 禁止继续往前找）"}
    if abs(segments[b].end.price - segments[e].start.price) > eps:
        return {"status": "reject", "reason": "b_missing",
                "detail": "enter_pullback: b.end 与 gap.start 不相接"}
    if abs(segments[e].end.price - segments[B.seg_start].start.price) > eps:
        return {"status": "reject", "reason": "b_missing",
                "detail": "enter_pullback: gap.end 不等于 B 起点"}
    if b not in (getattr(A, "leave_seg", None), A.seg_end):
        return {"status": "reject", "reason": "b_missing",
                "detail": "enter_pullback: b 不是 A 的引用位"}
    return {"status": "ok", "seg": b, "source": "enter_pullback",
            "gap": 1, "gap_seg": e}


def b_core_pos(A: Pivot, b_seg: int, cfg: ChanConfig) -> str:
    """A6-R3：b 相对 A 核心的位置 ∈ {before, core_first, core_middle, core_last, after}。

    核心 = A 的期初三段 `[seg_start, seg_start+min-1]`；`last_absorbed = A.seg_end`
    在 A 有延伸时**晚于**核心末段，此时取核心末段作 b 必须改取 last_absorbed。
    """
    core_hi = min(A.seg_start + cfg.pivot_min_segments - 1, A.seg_end)
    if b_seg < A.seg_start:
        return "before"
    if b_seg == A.seg_start:
        return "core_first"
    if b_seg < core_hi:
        return "core_middle"
    if b_seg == core_hi:
        return "core_last"
    return "after"


def _seg_range(seg: Segment, bars: Optional[Sequence[Bar]]) -> Tuple[Optional[float], Optional[float]]:
    if bars is None:
        return None, None
    i0, i1 = sorted((seg.start.extreme_src, seg.end.extreme_src))
    if not (0 <= i0 <= i1 < len(bars)):
        return None, None
    return (max(bars[j].high for j in range(i0, i1 + 1)),
            min(bars[j].low for j in range(i0, i1 + 1)))


def g12_violations(A: Pivot, B: Pivot, b_seg: int, gap_seg: Optional[int],
                   direction: str, segments: Sequence[Segment],
                   cfg: ChanConfig, bars: Optional[Sequence[Bar]] = None
                   ) -> List[Dict[str, Any]]:
    """G12 `b_is_last_trend_leg`：b 是进入 B 前最后一条趋势方向段。

    - b 与 B 之间不得夹同向段；gap ≤ 1；gap 段必须是 B.enter_seg 且反向；
    - b 必须是 B.enter_seg 或 A 的引用位（depart_seg / last_absorbed）；
    - **A6-R3**：`core_first` / `core_middle`（严格内部）一律拒（`b_in_A_core`）；
      `core_last` 允许，但须 `b == A.last_absorbed`（有延伸必须取 last_absorbed，
      否则 `b_not_last_absorbed`）且**同向越界**（up `range_hi>A.zg` / down
      `range_lo<A.zd`，否则 `b_not_breakout`）。
    """
    out: List[Dict[str, Any]] = []
    pos = b_core_pos(A, b_seg, cfg)
    tag = {"rule": "G12", "b": b_seg, "gap_seg": gap_seg, "b_core_pos": pos}
    # 1) 核心位置：core_first / core_middle 一律拒；core_last 须 last_absorbed + 越界
    if pos in ("core_first", "core_middle"):
        out.append({**tag, "code": "b_in_A_core",
                    "reason": f"b 在 A 核心内（{pos}）"})
    elif pos == "core_last":
        if b_seg != A.seg_end:
            out.append({**tag, "code": "b_not_last_absorbed",
                        "reason": "A 有延伸时 b 必须取 last_absorbed"})
        hi, lo = _seg_range(segments[b_seg], bars)
        if hi is not None:
            if direction == "up" and not hi > A.zg:
                out.append({**tag, "code": "b_not_breakout",
                            "reason": f"向上未越 A.ZG（range_hi={round(hi, 2)} <= {round(A.zg, 2)}）"})
            if direction == "down" and not lo < A.zd:
                out.append({**tag, "code": "b_not_breakout",
                            "reason": f"向下未越 A.ZD（range_lo={round(lo, 2)} >= {round(A.zd, 2)}）"})
    # 2) 引用位
    if b_seg != B.enter_seg and b_seg not in (getattr(A, "leave_seg", None), A.seg_end):
        out.append({**tag, "code": "b_not_A_ref",
                    "reason": "b 不在 A 引用位（也非 B.enter_seg）"})
    # 3) gap 规则
    if gap_seg is not None:
        if gap_seg != B.enter_seg:
            out.append({**tag, "code": "gap_not_enter",
                        "reason": "gap 段不是 B.enter_seg"})
        if gap_seg - b_seg != 1:
            out.append({**tag, "code": "gap_gt1", "reason": f"gap={gap_seg - b_seg} > 1"})
        if segments[gap_seg].direction == direction:
            out.append({**tag, "code": "gap_same_dir",
                        "reason": "gap 段方向与趋势同向"})
    # 4) b 与 B 之间不得夹同向段
    stop = gap_seg if gap_seg is not None else min(B.seg_start, len(segments))
    for j in range(b_seg + 1, stop):
        if segments[j].direction == direction:
            out.append({**tag, "code": "b_between_same_dir",
                        "reason": "b 与 B 之间夹同向段"})
            break
    return out


# ---------------------------------------------------------------- 主构建
def build_divergences(
    cfg: ChanConfig,
    trends: Sequence[Trend],
    pivots: Sequence[Pivot],
    segments: Sequence[Segment],
    rungs: Sequence[Any],
    macd: Macd,
    bars: Sequence[Bar],
    scorer: Optional[BaseScorer] = None,
) -> Dict[str, Any]:
    scorer = scorer or BaseScorer()
    by_id = {p.idx: p for p in pivots}
    rung_of_seg: Dict[int, Any] = {}
    for r in rungs:
        for i in range(r.seg_start, r.seg_end + 1):
            rung_of_seg.setdefault(i, r)

    def unit_of(seg_idx: Optional[int], level: str) -> Optional[Dict[str, Any]]:
        if seg_idx is None:
            return None
        if level == "L3":
            return _unit_seg(seg_idx, segments)
        r = rung_of_seg.get(seg_idx)
        return _unit_rung(r, segments) if r is not None else None

    def owner_core(seg_idx: int) -> Optional[int]:
        """该线段若被 L4 拥有且落在其核心 3 段内 → 返回 owner id。"""
        oid = getattr(segments[seg_idx], "owned_by", None)
        if oid is None:
            return None
        o = by_id.get(oid - 1)
        if o is None or o.level != "L4":
            return None
        core_end = o.seg_start + cfg.pivot_min_segments - 1
        return oid if o.seg_start <= seg_idx <= core_end else None

    ledger: List[Dict[str, Any]] = []
    rejects: List[Dict[str, Any]] = []
    macd_cache: Dict[str, Any] = {}
    funnel = {"trend_types": 0, "pan_types": 0, "not_in_chain": 0, "b_missing": 0,
              "a_missing": 0, "c_invalid": 0, "b_eq_c": 0, "no_new_extreme": 0,
              "not_weaker": 0, "force_fail_gate": 0, "b_owned_by_core": 0, "gate_violation": 0,
              "g12_rejected": 0, "gap_invalid": 0,
              "b_core_before": 0, "b_core_core_first": 0, "b_core_core_middle": 0,
              "b_core_core_last": 0, "b_core_after": 0,
              "b_gap0": 0, "b_gap1_enter_pullback": 0,
              "no_departure_window": 0,
              "no_center": 0, "still_in_center": 0, "macd_undefined": 0,
              "accepted_trend": 0, "accepted_pan": 0}
    gate: List[Dict[str, Any]] = []
    seen: set = set()
    funnel["pan_by_reason"] = {}

    def pan_bump(code: str) -> None:
        """PAN 原因码计数（G22 与 div_rejects 双向对账用；与 TREND 计数分开记）。"""
        funnel[code] = funnel.get(code, 0) + 1
        funnel["pan_by_reason"][code] = funnel["pan_by_reason"].get(code, 0) + 1

    for t in trends:
        ms = [by_id[i] for i in t.pivots if i in by_id]
        if t.kind == "trend":
            funnel["trend_types"] += 1
            if len(ms) != len(t.pivots) or len(ms) < 2:
                funnel["not_in_chain"] += 1
                continue
            A, B = ms[-2], ms[-1]
            b_pick = pick_b(A, B, t.direction, segments, cfg)
            if b_pick["status"] != "ok":
                funnel["b_missing"] += 1
                funnel["gap_invalid"] += 1
                rejects.append({"reason": b_pick["reason"], "chain": t.idx,
                                "level": t.level, "kind": "TREND",
                                "pivots": [p.idx + 1 for p in ms],
                                "detail": b_pick.get("detail"),
                                "B_enter": B.enter_seg,
                                "enter_dir": (segments[B.enter_seg].direction
                                              if B.enter_seg is not None
                                              and B.enter_seg < len(segments) else None)})
                continue
            b_seg, b_src = b_pick["seg"], b_pick["source"]
            c_seg, c_src = pick_departure(B, t.direction, segments)
            a_seg = None
            kind, role, ref_dir = "TREND", "signal", t.direction
        else:
            funnel["pan_types"] += 1
            if len(ms) != len(t.pivots) or len(ms) != 1:
                pan_bump("not_in_chain")
                rejects.append({"reason": "not_in_chain", "chain": t.idx, "level": t.level,
                                "kind": "PAN", "pivots": [p.idx + 1 for p in ms],
                                "detail": "中枢链不完整（非单中枢）"})
                continue
            A = B = ms[0]
            # A4b-② P-B0：C 存在且未被后续同级别中枢完全覆盖（覆盖 → 该中枢不成 C）
            cover = next((p for p in pivots
                          if p.level == B.level and p.idx > B.idx
                          and p.zd <= B.zd and B.zg <= p.zg and p.idx in by_id), None)
            if cover is not None:
                pan_bump("no_center")
                rejects.append({"reason": "no_center", "chain": t.idx, "level": t.level,
                                "kind": "PAN", "pivots": [p.idx + 1 for p in ms],
                                "detail": "center_covered", "C": B.idx + 1,
                                "covered_by": cover.idx + 1,
                                "zg": round(B.zg, 2), "zd": round(B.zd, 2)})
                continue
            b_seg, b_src = pick_departure(B, t.direction, segments)
            a_seg, c_src = pick_departure(B, OPPOSITE[t.direction], segments)
            c_seg = None
            kind, role, ref_dir = "PAN", "watch", t.direction

        if b_seg is None:
            # A4b-②：PAN 的「无离开段」= 价格仍在 C 内 → still_in_center
            code = "still_in_center" if kind == "PAN" else "b_missing"
            (pan_bump(code) if kind == "PAN" else funnel.__setitem__(
                "b_missing", funnel["b_missing"] + 1))
            rejects.append({"reason": code, "chain": t.idx, "level": t.level,
                            "kind": kind, "pivots": [p.idx + 1 for p in ms],
                            "detail": ("C 无同向离开段" if kind == "PAN" else None)})
            continue
        if kind == "PAN" and a_seg is None:
            # A4b-②：无反向离开段 → 无法同链比较
            pan_bump("not_in_chain")
            rejects.append({"reason": "not_in_chain", "chain": t.idx, "level": t.level,
                            "kind": kind, "pivots": [p.idx + 1 for p in ms],
                            "detail": "C 无反向离开段（a 缺失）"})
            continue
        b_u = unit_of(b_seg, t.level)
        ref_seg = c_seg if kind == "TREND" else a_seg
        r_u = unit_of(ref_seg, t.level)
        if b_u is None or r_u is None:
            funnel["c_invalid"] += 1
            rejects.append({"reason": "c_invalid", "chain": t.idx, "level": t.level,
                            "kind": kind, "b": b_seg, "c": ref_seg})
            continue
        if b_u["type"] == "rung" and r_u["type"] == "rung" and b_u["idx"] == r_u["idx"]:
            code = "not_in_chain" if kind == "PAN" else "b_eq_c"
            (pan_bump(code) if kind == "PAN" else funnel.__setitem__(
                "b_eq_c", funnel["b_eq_c"] + 1))
            rejects.append({"reason": code, "chain": t.idx, "level": t.level,
                            "kind": kind, "unit": b_u["idx"],
                            "anchor": {"b": b_seg, "ref": ref_seg},
                            "detail": ("a/b 落在同一 rung 单元" if kind == "PAN" else None)})
            continue
        if b_u["type"] == "seg" and r_u["type"] == "seg" and b_u["idx"] == r_u["idx"]:
            code = "not_in_chain" if kind == "PAN" else "b_eq_c"
            (pan_bump(code) if kind == "PAN" else funnel.__setitem__(
                "b_eq_c", funnel["b_eq_c"] + 1))
            rejects.append({"reason": code, "chain": t.idx, "level": t.level,
                            "kind": kind, "anchor": {"b": b_seg, "ref": ref_seg},
                            "detail": ("a/b 同一线段" if kind == "PAN" else None)})
            continue
        core = owner_core(b_seg)
        if core is not None:
            code = "still_in_center" if kind == "PAN" else "b_owned_by_core"
            (pan_bump(code) if kind == "PAN" else funnel.__setitem__(
                "b_owned_by_core", funnel["b_owned_by_core"] + 1))
            rejects.append({"reason": code, "chain": t.idx,
                            "level": t.level, "kind": kind, "b": b_seg,
                            "b_owned_by": core,
                            "anchor": {"c" if kind == "TREND" else "a": ref_seg},
                            "detail": ("b 属于 C 核心段" if kind == "PAN" else None)})
            continue

        # A4b-②（2026-12-29，勘误版）PAN 结构门，顺序固定 P-B0 → P-B1 → P-B3 → P-B2 → P-B4
        # 先确认进入段 a 存在（P-B3），再按 a/b 方向关系分 K1/K2（P-B2）；门编号不重排、原因码不变。
        # 不产生一类点，只入 tier=4 watch 账。
        pan_gates: Dict[str, Any] = {}
        if kind == "PAN":
            def _px(u: Dict[str, Any]) -> Dict[str, float]:
                b0, b1 = min(u["bars"]), max(u["bars"])
                seg = bars[b0:b1 + 1]
                return {"hi": max(float(x.high) for x in seg),
                        "lo": min(float(x.low) for x in seg),
                        "t0": b0, "t1": b1}

            bp, ap = _px(b_u), _px(r_u)
            up = ref_dir == "up"
            want = "up" if up else "down"
            # 「是否离开中枢」口径（2027-01-02 裁定，代码不改）：「在中枢内」判据固定
            # `[ZD, ZG]`、ε=0（严格比较，无容差带）。用线段端点价（`s.low/high`）与用逐根
            # K 线 `min(low)/max(high)` 两种算法在「是否离开中枢」上等价：线段端点必是其
            # 内部 K 线极值之一，取并区间不改变与 `[ZD, ZG]` 的相交/越界结论。
            b_side = ("up" if bp["hi"] > B.zg else
                      ("down" if bp["lo"] < B.zd else None))
            a_side = ("up" if ap["hi"] > B.zg else
                      ("down" if ap["lo"] < B.zd else None))
            pan_gates = {
                "P-B0": {"pass": True, "C": B.idx + 1,
                         "zg": round(B.zg, 2), "zd": round(B.zd, 2)},
                "P-B1": {"pass": b_side == want, "b_side": b_side, "want": want},
            }
            if b_side != want:
                # b 未同向越出 C（或未越界）→ 价格仍在中枢内
                pan_bump("still_in_center")
                rejects.append({"reason": "still_in_center", "chain": t.idx,
                                "level": t.level, "kind": "PAN", "b": b_seg,
                                "b_side": b_side, "want": want,
                                "zg": round(B.zg, 2), "zd": round(B.zd, 2),
                                "pan_gates": pan_gates})
                continue
            # P-B3：a 与 b 同链 —— 二者都是 C 的离开段（同一条中枢链），且不是同一条
            pb3 = (a_seg != b_seg)
            pan_gates["P-B3"] = {"pass": pb3, "a_side": a_side, "b_side": b_side,
                                 "a_seg": a_seg, "b_seg": b_seg}
            if not pb3:
                pan_bump("not_in_chain")
                rejects.append({"reason": "not_in_chain", "chain": t.idx,
                                "level": t.level, "kind": "PAN", "b": b_seg,
                                "a": a_seg, "a_side": a_side, "b_side": b_side,
                                "detail": "a/b 不同链或同一条", "pan_gates": pan_gates})
                continue
            # P-B2：K1 = range 新极值；K2 = 反向离开（b.dir != a.dir，不要求新极值）
            # K2 分支未经真实样本验证 → 标 UNVERIFIED（保留分支，首条真实 K2 走通后再翻 true）
            k1 = (bp["hi"] > ap["hi"]) if up else (bp["lo"] < ap["lo"])
            k2 = (segments[b_seg].direction != segments[a_seg].direction)
            pan_gates["P-B2"] = {"pass": bool(k1 or k2), "k1": bool(k1), "k2": bool(k2),
                                 "k2_rule": "b.dir != a.dir",
                                 "k2_status": "UNVERIFIED",
                                 "b_dir": segments[b_seg].direction,
                                 "a_dir": segments[a_seg].direction,
                                 "path": "K1" if k1 else ("K2" if k2 else None),
                                 "b_hi": round(bp["hi"], 2), "b_lo": round(bp["lo"], 2),
                                 "a_hi": round(ap["hi"], 2), "a_lo": round(ap["lo"], 2)}
            if not pan_gates["P-B2"]["pass"]:
                pan_bump("no_new_extreme")
                rejects.append({"reason": "no_new_extreme", "chain": t.idx,
                                "level": t.level, "kind": "PAN", "b": b_seg,
                                "a": a_seg, "direction": ref_dir,
                                "cur_hi": round(bp["hi"], 2), "cur_lo": round(bp["lo"], 2),
                                "ref_hi": round(ap["hi"], 2), "ref_lo": round(ap["lo"], 2),
                                "pan_gates": pan_gates, "bars": list(b_u["bars"])})
                continue

        # G12（A6-R2）：b 必须是进入 B 前最后一条趋势方向段
        if kind == "TREND":
            g12 = g12_violations(A, B, b_seg, b_pick["gap_seg"], t.direction,
                                 segments, cfg, bars)
            pos = b_core_pos(A, b_seg, cfg)
            funnel[f"b_core_{pos}"] = funnel.get(f"b_core_{pos}", 0) + 1
            if g12:
                funnel["g12_rejected"] += 1
                rejects.append({"reason": g12[0].get("code", "g12_b_not_last_leg"),
                                "chain": t.idx, "level": t.level, "kind": kind,
                                "detail": g12[0]["reason"], "b": b_seg,
                                "b_core_pos": pos,
                                "gap_seg": b_pick["gap_seg"]})
                continue

        # A4b-①（2026-12-29）：b/c 窗口不得包含 B 的中枢震荡区。
        # 只裁力度度量窗口（amplitude/slope/area/dif/dea），结构锚点（position/verdict）不变。
        s1, e1 = pivot_bounds(B, segments)
        if (kind == "TREND" and r_u["type"] == "seg"
                and c_seg is not None and c_seg == B.seg_end):
            # L3：c 本身就是 B 的最后一条被吸收段（last_absorbed 引用位），
            # 此时 e1 == c 的终点，若不回退会把 c 裁成 0 长度
            e1 = min(e1, int(min(r_u["bars"])))
        b_win = [min(b_u["bars"]), max(b_u["bars"])]
        window_trim: Dict[str, Any] = {
            "b": {"before": list(b_win), "bound_s1": s1,
                  "b_seg_end": int(segments[b_seg].end.extreme_src), "applied": False},
            "c": None}
        # b 段本身不得伸进 B：段终点越过 B.s1 **且** 度量窗口横跨 B.s1 才截断
        # （段终点 ≤ B.s1 时窗口虽长于段，也不属于「伸入 B 内部」；PAN 的 b 在 B 之后，不受影响）
        # 【A4b-① 裁定 2 正式补充】b 一律按「段窗口」判定，不按单元窗口强裁：
        #   以 b 段的实际终点 `b_seg_end` 与 B.s1 比较，且要求度量窗口真的横跨 B.s1，
        #   两个条件同时成立才截断；单按单元窗口（rung/中枢跨度）会把 b 裁穿、把 PAN 裁反。
        if kind == "PAN":
            # A4b-②：PAN 的 b 窗口不得包含 C 的震荡区 → 起点裁到 C.e1（a 窗口不裁）
            window_trim["b"].update({"bound_e1": e1, "mode": "pan_clip_start"})
            if b_win[0] < e1:
                window_trim["b"].update({"applied": True, "after": [e1, b_win[1]],
                                         "clipped_bars": e1 - b_win[0],
                                         "degenerate": bool(b_win[1] - e1 + 1 <= 1)})
                b_win = [e1, b_win[1]]
            else:
                window_trim["b"]["after"] = list(b_win)
            if b_win[1] - b_win[0] + 1 <= 1:
                pan_bump("no_departure_window")
                rejects.append({"reason": "no_departure_window",
                                "c_anchor": {"level": t.level, "kind": kind,
                                             "b": b_u["idx"], "cur": b_u["idx"],
                                             "ref": r_u["idx"], "chain": t.idx},
                                "direction": ref_dir,
                                "b_before": window_trim["b"]["before"],
                                "b_after": list(b_win), "bound_e1": e1,
                                "pan_gates": pan_gates, "window_trim": window_trim})
                continue
        elif (window_trim["b"]["b_seg_end"] > s1
              and b_win[0] < s1 < b_win[1]):
            window_trim["b"].update({"applied": True, "after": [b_win[0], s1],
                                     "clipped_bars": b_win[1] - s1})
            b_win = [b_win[0], s1]
        else:
            window_trim["b"]["after"] = list(b_win)
        c_win = None
        if kind == "TREND":
            c_win = [min(r_u["bars"]), max(r_u["bars"])]
            window_trim["c"] = {"before": list(c_win), "bound_e1": e1, "applied": False}
            if c_win[0] < e1:
                window_trim["c"].update({"applied": True, "after": [e1, c_win[1]],
                                         "clipped_bars": e1 - c_win[0],
                                         "degenerate": bool(c_win[1] - e1 + 1 <= 1)})
                c_win = [e1, c_win[1]]
            else:
                window_trim["c"]["after"] = list(c_win)
            # A4b-①b（2026-12-29 裁定）：c 被 B 完全覆盖 → 没有「离开窗口」可比，
            # 显式拒因 `no_departure_window`，直接拒、不进五门、不按退化窗口硬算。
            if c_win[1] - c_win[0] + 1 <= 1:
                funnel["no_departure_window"] += 1
                rejects.append({"reason": "no_departure_window",
                                "c_anchor": {"level": t.level, "kind": kind,
                                             "b": b_u["idx"], "cur": r_u["idx"],
                                             "ref": ref_u["idx"], "chain": t.idx},
                                "direction": ref_dir,
                                "c_before": window_trim["c"]["before"],
                                "c_after": list(c_win), "bound_e1": e1,
                                "window_trim": window_trim})
                continue
        b_u_m = dict(b_u, bars=list(b_win))
        r_u_m = dict(r_u, bars=list(c_win) if c_win is not None else list(r_u["bars"]))
        # 比较方向：TREND 比 c/b（c=离开段、b=进入段）；PAN 比 b/a
        cur_u, ref_u = (r_u_m, b_u_m) if kind == "TREND" else (b_u_m, r_u_m)
        mlv = macd_for_level(t.level, bars, macd_cache)
        cm, rm = _metrics(cur_u, mlv, bars), _metrics(ref_u, mlv, bars)
        score = scorer.score(cm, rm)
        anchor = {"level": t.level, "kind": kind, "b": b_u["idx"],
                  "cur": cur_u["idx"], "ref": ref_u["idx"], "chain": t.idx}
        # new_extreme 必需（range 口径）：cur 必须创新极值且力度更弱
        # PAN 的新极值/反向离开已由 P-B2 判定（K1/K2），此处只对 TREND 复用
        ok_ext = True if kind == "PAN" else (
            (cm["hi"] > rm["hi"]) if ref_dir == "up" else (cm["lo"] < rm["lo"]))
        if not ok_ext:
            funnel["no_new_extreme"] += 1
            rejects.append({"reason": "no_new_extreme", "c_anchor": anchor,
                            "cur_hi": round(cm["hi"], 2), "cur_lo": round(cm["lo"], 2),
                            "ref_hi": round(rm["hi"], 2), "ref_lo": round(rm["lo"], 2),
                            "direction": ref_dir, "bars": cur_u["bars"]})
            continue
        key = (t.level, kind, cur_u["idx"], ref_u["idx"])
        if key in seen:
            funnel["gate_violation"] += 1
            gate.append({"rule": "G11", "reason": "去重键重复（含 level）",
                         "key": list(key)})
            continue
        seen.add(key)

        # A4a 五门（全 required；任一门 ≥1 或 None 即拒）
        cur_s = same_dir_stats(mlv, cur_u["bars"][0], cur_u["bars"][1], ref_dir)
        ref_s = same_dir_stats(mlv, ref_u["bars"][0], ref_u["bars"][1], ref_dir)
        fg = force_gates(t.level, cm, rm, cur_s, ref_s,
                         FORCE_THRESHOLDS.get(t.level))
        if not fg["pass"]:
            (pan_bump("force_fail_gate") if kind == "PAN"
             else funnel.__setitem__("force_fail_gate", funnel["force_fail_gate"] + 1))
            rejects.append({"reason": "force_fail_gate", "c_anchor": anchor,
                            "force_fail_gate": fg["fails"],
                            "ratios": {k: (None if v is None else round(v, 4))
                                       for k, v in fg["ratios"].items()},
                            "gates": fg["gates"],
                            "weighted_score": round(score, 4),
                            "area_b": fg["area_b"], "area_c": fg["area_c"],
                            "len_ratio": fg["len_ratio"],
                            "cross_b": fg["cross_b"], "cross_c": fg["cross_c"],
                            "macd_params": fg["params"],
                            "window_trim": window_trim,
                            "pan_gates": (pan_gates or None) if kind == "PAN" else None})
            continue


        g10 = (_g10_trend(t, A, B, b_seg, ref_seg, b_u, r_u, segments)
               if kind == "TREND" else _g10_pan(t, B, b_seg, a_seg, b_u, r_u, segments))
        if g10:
            funnel["gate_violation"] += len(g10)
            gate.extend(g10)
            continue

        span_cur, span_ref = b_u["span"], r_u["span"]
        rec = {
            "level": t.level,
            "kind": kind,
            "role": role,
            "emits_signal": False,          # A4 未签：本轮不产生买卖点
            "direction": ref_dir,
            "chain": t.idx,
            "pivots": [p.idx + 1 for p in ms],
            "pivot_ids": [p.idx for p in ms],
            "b": b_u["idx"], "b_unit": b_u["type"],
            "b_seg": b_seg, "b_span": span_cur, "b_source": b_src,
            "b_window": list(b_win), "c_window": (list(c_win) if c_win else None),
            "window_trim": window_trim,
            "pan_gates": (pan_gates or None) if kind == "PAN" else None,
            "b_dir": segments[b_seg].direction,
            "b_core_pos": (b_core_pos(A, b_seg, cfg) if kind == "TREND" else None),
            "b_gap": (b_pick["gap"] if kind == "TREND" else None),
            "gap_seg": (b_pick["gap_seg"] if kind == "TREND" else None),
            "gap_dir": (segments[b_pick["gap_seg"]].direction
                        if kind == "TREND" and b_pick["gap_seg"] is not None else None),
            "enter_seg": (B.enter_seg if kind == "TREND" else None),
            "enter_dir": (segments[B.enter_seg].direction
                          if kind == "TREND" and B.enter_seg is not None
                          and B.enter_seg < len(segments) else None),
            "score": round(score, 4),
            "threshold": cfg.divergence_threshold,
            "state": "CONFIRMED",
            "new_extreme": {"pass": True,
                            "cur_hi": round(cm["hi"], 2), "cur_lo": round(cm["lo"], 2),
                            "ref_hi": round(rm["hi"], 2), "ref_lo": round(rm["lo"], 2)},
            "b_owned_by": getattr(segments[b_seg], "owned_by", None),
            "force": {"pass": True, "gates": fg["gates"],
                      "ratios": {k: (None if v is None else round(v, 4))
                                 for k, v in fg["ratios"].items()},
                      "area_b": fg["area_b"], "area_c": fg["area_c"],
                      "len_ratio": fg["len_ratio"],
                      "cross_b": fg["cross_b"], "cross_c": fg["cross_c"]},
            "macd_params": fg["params"],
            "cur_metrics": {k: round(v, 4) for k, v in cm.items()},
            "ref_metrics": {k: round(v, 4) for k, v in rm.items()},
            "b_bars": list(b_u["bars"]),
            "b_bars_used": list(b_win),
            "position_bar": int(b_u["bars"][1]),
            "verdict_bar": int(max(b_u["bars"][1], r_u["bars"][1])),
            "config_hash": cfg.hash,
        }
        if kind == "TREND":
            rec.update({"c": r_u["idx"], "c_unit": r_u["type"], "c_seg": ref_seg,
                        "c_span": span_ref, "c_source": c_src,
                        "c_owned_by": getattr(segments[ref_seg], "owned_by", None),
                        "c_bars": list(r_u["bars"]),
                        "c_bars_used": (list(c_win) if c_win else list(r_u["bars"])),
                        "anchor_span": span_ref,
                        "rule": "a+A+b+B+c，c 弱于 b（A6：b/c 各取所属中枢离开段）"})
        else:
            rec.update({"a": r_u["idx"], "a_unit": r_u["type"], "a_seg": ref_seg,
                        "a_span": span_ref, "a_source": c_src,
                        "a_owned_by": getattr(segments[ref_seg], "owned_by", None),
                        "a_bars": list(r_u["bars"]),
                        "anchor_span": span_cur,
                        "rule": "a+C+b，b 弱于 a（盘整背驰）；P-B0..P-B4，tier=4 watch，不产生一类点"})
            rec.update({"tier": 4, "pan_gates": pan_gates, "valid_bars": 240,
                        "pan_branch_status": "UNVERIFIED", "pan_branch_verified": False,
                        "center": {"C": B.idx + 1, "zg": round(B.zg, 2),
                                   "zd": round(B.zd, 2),
                                   "e1": e1, "s1": s1}})
        ledger.append(rec)
        if kind == "TREND":
            funnel["b_gap1_enter_pullback" if b_pick["gap"] == 1 else "b_gap0"] += 1
        funnel["accepted_trend" if kind == "TREND" else "accepted_pan"] += 1

    # ---- nested：L4 的 c 内包含 L3 背驰（只诊断，不合并计数）
    l3 = [d for d in ledger if d["level"] == "L3"]
    for d in ledger:
        if d["level"] != "L4":
            continue
        a0, a1 = d["c_span"]
        inner = [x for x in l3 if a0 <= x["c"] <= a1]
        if inner:
            d["nested"] = [{"level": "L3", "kind": x["kind"], "c": x["c"]} for x in inner]
    nested = [{"l4_c": d["c"], "c_span": d["c_span"],
               "l3": [x["c"] for x in d["nested"]]}
              for d in ledger if d["level"] == "L4" and d.get("nested")]

    # ---- 级别一致性（a/b/c/背驰四级一致）
    lvl_viol = []
    for d in ledger:
        want = "seg" if d["level"] == "L3" else "rung"
        if d["b_unit"] != want:
            lvl_viol.append({"div": d["b"], "level": d["level"], "reason": "b 单位与级别不符"})
        ref_unit = d.get("c_unit") if d["kind"] == "TREND" else d.get("a_unit")
        if ref_unit != want:
            lvl_viol.append({"div": d["b"], "level": d["level"], "reason": "参照单位与级别不符"})
    cross = [{"level": d["level"], "b": d["b"], "ref": d.get("c", d.get("a")),
              "reason": "b/参照不同级"}
             for d in ledger
             if d["level"] != ("L3" if d["b_unit"] == "seg" else "L4")]

    # ---- G11 容量
    cap: List[Dict[str, Any]] = []
    per_chain: Dict[Tuple[int, str], int] = {}
    for d in ledger:
        per_chain[(d["chain"], d["kind"])] = per_chain.get((d["chain"], d["kind"]), 0) + 1
    for (ch, kd), n in per_chain.items():
        if n > 1:
            cap.append({"rule": "G11", "reason": f"每链 ≤1 {kd}", "chain": ch, "n": n})
    total = len(ledger)
    if total > MAX_TOTAL:
        cap.append({"rule": "G11", "reason": f"总数 {total} > {MAX_TOTAL}"})
    n_trend = sum(1 for d in ledger if d["kind"] == "TREND")
    n_l4_trend = sum(1 for d in ledger if d["kind"] == "TREND" and d["level"] == "L4")
    if n_trend > MAX_TREND:
        cap.append({"rule": "G11", "reason": f"TREND {n_trend} > {MAX_TREND}"})
    if n_l4_trend > MAX_TREND_L4:
        cap.append({"rule": "G11", "reason": f"L4 TREND {n_l4_trend} > {MAX_TREND_L4}"})

    ledger.sort(key=lambda d: (d["anchor_span"][1], d["level"], d["kind"]))
    return {
        "divergences": ledger,
        "rejects": rejects,
        "funnel": funnel,
        "gate_violations": gate,
        "capacity_violations": cap,
        "level_violations": lvl_viol,
        "cross_level_compare": cross,
        "nested": nested,
        "by_level": {lv: [d for d in ledger if d["level"] == lv] for lv in ("L3", "L4")},
        "by_kind": {kd: [d for d in ledger if d["kind"] == kd] for kd in ("TREND", "PAN")},
    }


def _g10_trend(t: Trend, A: Pivot, B: Pivot, b_seg: int, c_seg: int,
               b_u: Dict[str, Any], c_u: Dict[str, Any],
               segments: Sequence[Segment]) -> List[Dict[str, Any]]:
    """G10（修订）：b 是 A→B 连接段、c 是 B 离开段、A/B 同链相邻、b/c 同向同级、
    b 在 c 前、b≠c；c 可为 last_absorbed。**不校验首尾相接**（b 中间隔着 B）。"""
    out: List[Dict[str, Any]] = []
    tag = {"rule": "G10", "chain": t.idx, "kind": "TREND", "level": t.level,
           "b": b_u["idx"], "c": c_u["idx"]}
    if b_u["idx"] == c_u["idx"] and b_u["type"] == c_u["type"]:
        out.append({**tag, "reason": "b == c"})
    if b_u["span"][1] >= c_u["span"][0]:
        out.append({**tag, "reason": "b 不在 c 之前"})
    if b_u["level"] != c_u["level"] or b_u["level"] != t.level:
        out.append({**tag, "reason": "b/c 与背驰级别不一致"})
    if segments[b_seg].direction != segments[c_seg].direction:
        out.append({**tag, "reason": "b/c 不同向"})
    elif segments[b_seg].direction != t.direction:
        out.append({**tag, "reason": "b/c 方向与趋势方向不一致"})
    if B.seg_start <= A.seg_end:
        out.append({**tag, "reason": "A/B 不相邻"})
    # b 的位置由 G12 判定（A6-R2：enter_seg 分流），G10 只查"不越过 B 起点"
    if b_seg > B.seg_start:
        out.append({**tag, "reason": "b 越过 B 起点（不是 A→B 连接段）"})
    # c 是 B 的离开段，或 B 的 last_absorbed
    if c_seg != getattr(B, "leave_seg", None) and c_seg != B.seg_end:
        out.append({**tag, "reason": "c 不是 B 的离开段（也非 last_absorbed）"})
    return out


def _g10_pan(t: Trend, C: Pivot, b_seg: int, a_seg: int,
             b_u: Dict[str, Any], a_u: Dict[str, Any],
             segments: Sequence[Segment]) -> List[Dict[str, Any]]:
    """PAN：b 是 C 的离开段，a 是 C 的进入侧（反方向），a 在 b 前，a≠b。"""
    out: List[Dict[str, Any]] = []
    tag = {"rule": "G10", "chain": t.idx, "kind": "PAN", "level": t.level,
           "b": b_u["idx"], "a": a_u["idx"]}
    if a_u["idx"] == b_u["idx"] and a_u["type"] == b_u["type"]:
        out.append({**tag, "reason": "a == b"})
    if a_u["span"][1] >= b_u["span"][0]:
        out.append({**tag, "reason": "a 不在 b 之前"})
    if a_u["level"] != b_u["level"] or b_u["level"] != t.level:
        out.append({**tag, "reason": "a/b 与背驰级别不一致"})
    if segments[a_seg].direction == segments[b_seg].direction:
        out.append({**tag, "reason": "a/b 同向（盘整背驰须反向进入）"})
    if segments[b_seg].direction != t.direction:
        out.append({**tag, "reason": "b 方向与链方向不一致"})
    if b_u["span"][0] < C.seg_end:
        out.append({**tag, "reason": "b 不是 C 的离开段"})
    return out


def legacy_guard(ledger: Sequence[Dict[str, Any]]) -> int:
    """G11：旧 v9/97 条口径的条目不得出现在账本里。"""
    return sum(1 for d in ledger
               if d.get("kind") in ("trend", "consolidation", "quasi"))
