"""v8.1 逐根监测（按审计清单 2026-11-30 修正）。

相对 v8.0 的判据变化：
- P0-1 位置项退出 R（见 force.py）；这里只消费新的 R。
- P0-2 删除 progress 开关，改用结构成熟度：C 段内长出 G2 笔中枢才进入力度比较，
  未长出 -> C_SEG_INCOMPLETE；progress 仅作诊断。
- P0-3 证伪改为 r_amp>=1 且 r_slope>=1。
- P0-4 门控降为「越过 ZG/ZD」，再按 GG / A 端点分级：
  CONSOLIDATION_IN / CONSOLIDATION_OUT / TREND；不再用 A.high 串联门控。
- P0-5 FALSIFIED 后出现同向新极值可回退；now() 直接复用 run() 的行，保证同源。
- P1-3 C 段内需有 G2 中枢且完成「离开+回抽不重回」才允许 TREND 命名，
  否则 grade 降为 CONSOLIDATION_OUT。
- P1-5 confirm_bar 取反向 m2 的 end_bar（SEG_CONFIRMED），不再取后一中枢 open_bar。
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from .chain import build_chain
from .classify import center_count, classify_pair, segment_pool, third_class_bar
from .context import build_higher_context
from .force import EPS, SegmentView, classify, weak
from .levelguard import compare_force
from .macd import build_macd, macd_block
from .model import Bar, Structure
from .nesting import nest_g2

MIN_BARS = 3
TRIGGER = "R<0.95 & r_amp<1 & r_slope<1"
GRADE_IN = "CONSOLIDATION_IN"
GRADE_OUT = "CONSOLIDATION_OUT"
GRADE_TREND = "TREND"
BRANCH_ACTION = {
    "IN_CENTER": "盘整背驰：等回跌/回抽确认，不破中枢按盘整处理",
    "BREAKOUT_HOLD": "破中枢后背驰：先出；回抽不重回中枢，按次级别三类点回补",
    "BREAKOUT_REENTRY": "破中枢后背驰：已重回中枢，继续盘整",
}


def c_endpoint(bars: List[Bar], lo: int, hi: int, direction: str):
    """B2：窗口内趋势极值段（向上取最高 high，向下取最低 low）。"""
    best_px = -1e18 if direction == "up" else 1e18
    best_t = lo
    for t in range(lo, hi + 1):
        px = bars[t].h if direction == "up" else bars[t].l
        if (direction == "up" and px > best_px) or (direction == "down" and px < best_px):
            best_px, best_t = px, t
    return best_t, best_px


def grade_of(leg: Any, A: Any, last: Any, direction: str, left: bool) -> str:
    """P0-4：把「离开」拆成门控 + 分级，三级都进入力度比较。"""
    if not left:
        return "IN_CENTER"
    if direction == "up":
        over_gg = leg.high > last.gg
        over_a = leg.high > A.high
    else:
        over_gg = leg.low < last.dd
        over_a = leg.low < A.low
    if not over_gg:
        return GRADE_IN
    if not over_a:
        return GRADE_OUT
    return GRADE_TREND


def sublevel_complete_bar(bis: List[Any], center: Any,
                          direction: str) -> Optional[int]:
    """P1-3：G2 中枢出现「次级别离开 + 回抽不重回」的确认时刻。

    向上：某笔 high 越过 ZG，随后反向笔 low 仍 > ZG；
    向下：某笔 low 跌破 ZD，随后反向笔 high 仍 < ZD。
    返回回抽笔的 conf_bar；没有则 None。只看 bis 的确认时刻，调用方再用 t 截断。
    """
    zg, zd = float(center.zg), float(center.zd)
    best: Optional[int] = None
    for i, b in enumerate(bis):
        if b.start_bar < int(center.end_bar):
            continue
        if b.direction != direction:
            continue
        broken = (b.high > zg) if direction == "up" else (b.low < zd)
        if not broken:
            continue
        for b2 in bis[i + 1:]:
            if b2.direction == direction:
                continue
            if b2.conf_bar is None:
                continue
            stay = (b2.low > zg) if direction == "up" else (b2.high < zd)
            if stay:
                t = int(b2.conf_bar)
                best = t if best is None else min(best, t)
            break
    return best


class Monitor:
    def __init__(self, structure: Structure, level: str = "L1", **_legacy: Any):
        self.s = structure
        self.level = level
        self.bars = structure.bars
        self.chain = None
        self.rows: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []
        self.points: List[Dict[str, Any]] = []
        self.structure_context: List[Dict[str, Any]] = []
        self.alerts: List[Dict[str, Any]] = []
        self.hints: List[Dict[str, Any]] = []
        self.line_hints: List[Dict[str, Any]] = []
        self.hint_reasons: Dict[str, int] = {}
        self.confirmed_meta: List[Dict[str, Any]] = []
        self.diag: Counter = Counter()
        self._tc_cache: Dict[Tuple[int, str], Optional[int]] = {}
        self.macd = None
        self.higher = None

    # ------------------------------------------------------------------ 回放
    def run(self) -> None:
        self.chain = build_chain(self.s)
        ch = self.chain
        bars, n = self.bars, len(self.bars)
        g1, m2 = ch.g1, ch.m2
        if not g1:
            self.diag["NO_CENTER"] += n
            return
        self.macd = build_macd(bars, self.level)
        self.higher = build_higher_context(ch, self.s)

        pairs = [(k, g1[k], g1[k + 1])
                 for k in range(min(len(m2), max(len(g1) - 1, 0)))]
        if len(g1) == 1:
            # 图例 5/6/8/9：只有一个中枢的盘整走势，进入段从走势起点算
            pairs.append((0, None, g1[0]))
        for k, prev, last in pairs:
            single = prev is None
            direction = (last.direction or "up") if single else m2[k].direction
            # 进入段：前中枢离开段起点 -> 最后中枢起点（图例 5-8）。
            # 没有前中枢时从走势起点（0）算。级别与离开段 C 同为 G2。
            e0 = 0 if single else int(prev.end_bar)
            e1 = int(last.start_bar)
            if e1 <= e0:
                self.diag["NO_COMPARE_SEG"] += 1
                continue
            eh = max(bars[i].h for i in range(e0, e1 + 1))
            el = min(bars[i].l for i in range(e0, e1 + 1))
            A = SegmentView(
                idx=-1, direction=direction, start_bar=e0, end_bar=e1,
                start_px=(float(prev.end_px) if prev is not None
                          else float(bars[e0].o)),
                end_px=float(last.start_px),
                high=max(eh, float(last.start_px)),
                low=min(el, float(last.start_px)),
                complete=True, granularity="G2", level=None)
            T_A = max(A.end_bar - A.start_bar, 1)
            if abs(A.end_px - A.start_px) < 1e-9:
                self.diag["NO_COMPARE_SEG"] += 1
                continue
            # 背驰段起点（最新口径）：最后一个中枢的「终结段」起点，
            # 即构成该中枢的最后一段 m1 的 start_bar；缺失时回退到中枢 end_bar。
            term_idx = int(last.seg_end) if last.seg_end is not None else -1
            if 0 <= term_idx < len(ch.m1):
                lo = int(ch.m1[term_idx].start_bar)
                c0_px = float(ch.m1[term_idx].start_px)
            else:
                lo = int(last.end_bar)
                c0_px = float(last.end_px)
            # 下一中枢「成立」时刻是 open_bar；close_conf_bar 是更晚的封口时刻，
            # 用它截断会让前缀/全量在未封口段产生分叉（未来信息泄漏）。
            nxt = [g for g in g1[k + 2:] if g.open_bar is not None]
            window_hi = (int(nxt[0].open_bar) - 1) if nxt else n - 1
            if window_hi < lo + MIN_BARS:
                self.diag["NO_COMPARE_SEG"] += 1
                continue

            pair = f"G1:{(prev.idx if prev is not None else 0)}-{last.idx}#{direction}"
            emitted_trend = False
            emitted_cons = False
            terminated = False
            term_ext_t = -1
            # 分类器基座（与 t 无关的部分只算一次）
            base = {"centers": 0 if single else center_count(ch, k, direction),
                    "seg_b": segment_pool(ch.g2, A),
                    "tc_bar": third_class_bar(ch.bis, last, direction)}
            # 中枢内同向走势（比较段）：背驰段起点前最后一个同向 m1。
            # 注意：中枢力度不参与任何背驰比较，这里只取走势。
            int_segs = [m for m in ch.m1
                        if m.direction == direction
                        and int(m.end_bar) <= lo]
            internal_base = int_segs[-1] if int_segs else None
            # 三类点前走势（三段式第一段的参照）
            tc_bar = base["tc_bar"]
            tc_pre = None
            if tc_bar is not None:
                pre_segs = [m for m in ch.m1
                            if m.direction == direction
                            and int(m.end_bar) <= int(tc_bar)]
                tc_pre = pre_segs[-1] if pre_segs else None
            # 结构成熟度：窗口内 G2 中枢形成时刻 / 三类结构完成时刻（P0-2 / P1-3）
            cands = [c for c in ch.g2
                     if c.open_bar is not None
                     and c.start_bar >= lo and c.end_bar <= window_hi]
            mature_t = (min(max(int(c.open_bar), int(c.end_bar)) for c in cands)
                        if cands else None)
            sub_t: Optional[int] = None
            for c in cands:
                tc = self._tc_bar(c, direction)
                if tc is None:
                    continue
                v = max(int(c.open_bar), int(c.end_bar), tc)
                sub_t = v if sub_t is None else min(sub_t, v)

            # B2 端点随 t 递增可增量维护：严格取先出现者，与逐次重扫等价。
            # 中枢尚未成立（open_bar 在未来）时不得提前产行。
            open_t = int(last.open_bar) if last.open_bar is not None else lo
            best_px = -1e18 if direction == "up" else 1e18
            best_t = lo
            broke = reentered = False
            for t in range(max(lo, open_t), window_hi + 1):
                px = bars[t].h if direction == "up" else bars[t].l
                if ((direction == "up" and px > best_px)
                        or (direction == "down" and px < best_px)):
                    best_px, best_t = px, t
                if t < lo + MIN_BARS:
                    continue

                ext_t, ext_px = best_t, best_px
                progress = (ext_t - lo) / T_A
                leg = SegmentView(
                    idx=-1, direction=direction, start_bar=lo, end_bar=ext_t,
                    start_px=c0_px, end_px=ext_px,
                    high=max(c0_px, ext_px), low=min(c0_px, ext_px),
                    complete=False, granularity="G2", level=None)
                left = ((leg.high > last.zg) if direction == "up"
                        else (leg.low < last.zd))
                # 盘整背驰分支：是否破中枢、破后是否重回
                if direction == "up":
                    if not broke and bars[t].h > last.zg:
                        broke = True
                    if broke and bars[t].l < last.zg:
                        reentered = True
                else:
                    if not broke and bars[t].l < last.zd:
                        broke = True
                    if broke and bars[t].h > last.zd:
                        reentered = True
                branch = ("IN_CENTER" if not broke else
                          ("BREAKOUT_REENTRY" if reentered else "BREAKOUT_HOLD"))

                f = compare_force(leg, A, last, kind="G1_LEAVE_VS_ENTRY")
                # 比较段链（串行过关）：
                # 1) 三类点后走势 vs 三类点前走势（若三类点已生成）
                # 2) 背驰段 vs 中枢内同向走势（必须 >1，否则不是离开段）
                # 3) 背驰段 vs 进入段（必须 <1 才算该级背驰；>1 仍在延伸）
                f_int = (compare_force(leg, internal_base, last,
                                       kind="G2_LEAVE_VS_CENTER_SEG")
                         if internal_base is not None else None)
                R_center = f_int.R if f_int is not None else None
                R_tc = None
                tc_stage = None
                if (tc_bar is not None and tc_pre is not None
                        and int(tc_bar) <= ext_t and ext_t > int(tc_bar)):
                    p0 = float(bars[int(tc_bar)].c)
                    post = SegmentView(
                        idx=-1, direction=direction, start_bar=int(tc_bar),
                        end_bar=ext_t, start_px=p0, end_px=ext_px,
                        high=max(p0, ext_px), low=min(p0, ext_px),
                        complete=False, granularity="G2", level=None)
                    f_tc = compare_force(post, tc_pre, last,
                                         kind="G2_TC_BEFORE_AFTER")
                    R_tc = f_tc.R
                    tc_stage = "TC_PASS" if f_tc.R_raw > 1.0 else "TC_STOP"
                stage = self._serial_stage(
                    (f_tc.R_raw if R_tc is not None else None),
                    (f_int.R_raw if f_int is not None else None),
                    f.R_raw)
                center_gate = (f_int is not None and f_int.R_raw > 1.0)
                entry_ok = f.R_raw < 1.0
                serial_ok = stage == "WEAKENING"
                profile = classify_pair(ch, k, leg, ext_t, t, base=base,
                                        entry=A, single=single)
                mblock = macd_block(self.macd, A, leg, self.level)
                # C 段以极值点 ext_t 为终点：成熟度/三类结构也必须落在 C 内
                mature = mature_t is not None and ext_t >= mature_t
                sublevel_ok = sub_t is not None and ext_t >= sub_t
                grade = grade_of(leg, A, last, direction, left)
                if grade == GRADE_TREND and not sublevel_ok:
                    grade = GRADE_OUT
                # 即时路径：c3 内部已背驰且 c3<c1、c<b，按趋势处理
                if profile.trend_ok and profile.fast_inner_bc:
                    grade = GRADE_TREND

                if profile.trend_ok:
                    verdict = classify(f, progress, left, mature)
                    state, reason = verdict["stage"], verdict["judge"]
                    if state == "FALSIFIED":
                        terminated = True
                        term_ext_t = ext_t
                    elif terminated:
                        if ext_t > term_ext_t:
                            terminated = False
                            state, reason = "NEUTRAL", "RESET_AFTER_FALSIFIED"
                            self.diag["FALSIFY_RESET"] += 1
                        else:
                            state, reason = "FALSIFIED", "TERMINAL_AFTER_FALSIFIED"
                            self.diag["TERMINAL_AFTER_FALSIFIED"] += 1
                else:
                    # 未通过趋势前提：只走盘整背驰，允许在 ZG/ZD 内做力度比较
                    if f.T_c >= 3 and f.amp_c > 1e-9 and weak(f):
                        state, reason = "WEAKENING", f"CONSOLIDATION_{branch}"
                    elif f.r_slope_raw < 1.0 - EPS:
                        state, reason = "SPEED_DECAY", "CONSOLIDATION_SPEED_DECAY"
                    elif not broke:
                        state, reason = "IN_CENTER", "INSIDE_CENTER"
                    else:
                        state, reason = "NEUTRAL", "CONSOLIDATION_NOT_WEAK"

                # 串行过关未通过：力度上不构成离开段/仍在延伸，不得命名背驰
                if state == "WEAKENING" and not serial_ok:
                    state, reason = "NEUTRAL", stage

                self.diag[state] += 1
                self.diag["POOL_" + profile.pool] += 1
                if left:
                    self.diag["LEFT"] += 1
                else:
                    self.diag["NO_DEPARTURE"] += 1

                row = {
                    "t": t, "ts": bars[t].ts,
                    "pair": pair, "granularity": "G1", "level": "L1",
                    "open_bar": last.open_bar,
                    "force_bar": t if state == "WEAKENING" else None,
                    "progress": round(progress, 2),
                    "r_amp": f.r_amp, "r_slope": f.r_slope,
                    "r_ctr": f.r_ctr, "R": f.R,
                    "left": bool(left), "grade": grade,
                    "mature": bool(mature), "sublevel_ok": bool(sublevel_ok),
                    "pool": profile.pool, "trend_ok": profile.trend_ok,
                    "branch": branch, "reentered": bool(reentered),
            "branch_action": BRANCH_ACTION.get(branch),
                    "preconditions": profile.to_dict(),
                    "macd_area_b": mblock.get("area_b"),
                    "macd_area_c": mblock.get("area_c"),
                    "macd_ratio": mblock.get("ratio"),
                    "macd_available": mblock.get("available"),
                    "macd_weak": (mblock.get("ratio") is not None
                                  and mblock.get("ratio") < 1.0),
                    "macd_conflict": (state == "WEAKENING"
                                      and mblock.get("ratio") is not None
                                      and mblock.get("ratio") >= 1.0),
                    "macd_confidence": (
                        "HIGH" if (mblock.get("available")
                                   and mblock.get("ratio") is not None
                                   and mblock.get("ratio") < 1.0)
                        else "LOW" if (mblock.get("available")
                                       and mblock.get("ratio") is not None
                                       and mblock.get("ratio") >= 1.0)
                        else "MEDIUM"),
                    "macd_role": "CONFIRM_OR_DOWNGRADE",
                    "state": state,
                    "nest_R": None, "nest_state": None,
                    "R_tc": R_tc, "tc_stage": tc_stage,
                    "R_center_seg": R_center, "R_entry": f.R,
                    "R_center_gate_ok": bool(center_gate),
                    "R_entry_ok": bool(entry_ok),
                    "dual_ratio_ok": bool(serial_ok),
                    "serial_stage": stage,
                    "reason": reason,
                }

                if state == "WEAKENING" and not terminated:
                    if profile.trend_ok and not emitted_trend:
                        emitted_trend = True
                        hard_ok = (profile.c_has_third_class_B
                                   and (profile.inner_centers >= 2
                                        or profile.fast_inner_bc))
                        nd = nest_g2(self.s.bis, ch.g2, ch.m1, A, leg,
                                     direction, t, hard_ok=hard_ok)
                        if nd["nest_state"] == "NO_INNER_ANCHOR":
                            self.diag["NO_INNER_ANCHOR"] += 1
                        if nd["reason"]:
                            self.diag[nd["reason"]] += 1
                        confirm, confirm_kind = self._rev_confirm(
                            ch.m1, int(last.dep_seg or last.seg_end),
                            direction, t)
                        nd.update({
                            "R_entry": f.R, "R_center_seg": R_center,
                            "R_tc": R_tc, "tc_stage": tc_stage,
                            "R_center_gate_ok": True, "R_entry_ok": True,
                            "dual_ratio_ok": True, "serial_stage": stage})
                        ev_state = ("TREND_BC"
                                    if (profile.fast_inner_bc
                                        or (nd["nest_state"] == "CONFIRMED"
                                            and grade == GRADE_TREND
                                            and sublevel_ok and hard_ok))
                                    else "BC_CANDIDATE")
                        row["nest_R"] = nd["nest_R"]
                        row["nest_state"] = nd["nest_state"]
                        row["R_inner"] = nd.get("nest_R")
                        self.events.append(self._event(
                            t, pair, direction, f, progress, nd, confirm,
                            confirm_kind, grade, sublevel_ok, ev_state,
                            profile, mblock, branch, reentered,
                            C=[lo, ext_t], A=[A.start_bar, A.end_bar]))
                    elif not profile.trend_ok and not emitted_cons:
                        emitted_cons = True
                        nd = nest_g2(self.s.bis, ch.g2, ch.m1, A, leg,
                                     direction, t)
                        confirm, confirm_kind = self._rev_confirm(
                            ch.m1, int(last.dep_seg or last.seg_end),
                            direction, t)
                        nd.update({
                            "R_entry": f.R, "R_center_seg": R_center,
                            "R_tc": R_tc, "tc_stage": tc_stage,
                            "R_center_gate_ok": True, "R_entry_ok": True,
                            "dual_ratio_ok": True, "serial_stage": stage})
                        row["nest_R"] = nd.get("nest_R")
                        row["nest_state"] = nd.get("nest_state")
                        row["R_inner"] = nd.get("nest_R")
                        self.events.append(self._event(
                            t, pair, direction, f, progress, nd, confirm,
                            confirm_kind, grade, sublevel_ok,
                            "CONSOLIDATION_BC", profile, mblock, branch,
                            reentered, C=[lo, ext_t],
                            A=[A.start_bar, A.end_bar]))
                self.rows.append(row)

    @staticmethod
    def _serial_stage(r_tc: Optional[float],
                      r_center: Optional[float],
                      r_entry: Optional[float]) -> str:
        """串行过关（严格比较，不加 EPS、不放宽 >=1）。

        1) 三类点后走势必须 > 三类点前走势，否则停在低级别内部背驰；
        2) 背驰段必须 > 中枢内同向走势，否则该走势不是离开段；
        3) 背驰段 < 进入段才是本级背驰；> 进入段说明仍在延伸。
        """
        if r_tc is not None and not (r_tc > 1.0):
            return "TC_INTERNAL_WEAK"
        if r_center is None or not (r_center > 1.0):
            return "NOT_DEPARTURE_FORCE"
        if r_entry is None or not (r_entry < 1.0):
            return "EXTENDING"
        return "WEAKENING"

    def _tc_bar(self, center: Any, direction: str) -> Optional[int]:
        key = (int(center.idx), direction)
        if key not in self._tc_cache:
            self._tc_cache[key] = sublevel_complete_bar(self.s.bis, center, direction)
        return self._tc_cache[key]

    # ------------------------------------------------------------------ 事件
    @staticmethod
    def _rev_confirm(m2: List[Any], k: int,
                     direction: str, t: int) -> Tuple[Optional[int], Optional[str]]:
        """P1-5：反向走势段完成（end_bar），而不是后一中枢成立（open_bar）。"""
        for j in range(k + 1, len(m2)):
            m = m2[j]
            if (m.direction != direction and m.end_bar is not None
                    and int(m.end_bar) >= t):
                return int(m.end_bar), "SEG_CONFIRMED"
        return None, None

    def _event(self, t: int, pair: str, direction: str, f, progress: float,
               nd: Dict[str, Any], confirm: Optional[int],
               confirm_kind: Optional[str], grade: str, sublevel_ok: bool,
               state: str, profile: Any, macd: Dict[str, Any],
               branch: str, reentered: bool,
               C: List[int], A: List[int]) -> Dict[str, Any]:
        checks = nd.get("checks")
        g2_and = bool(checks) and all(checks.values())
        l2 = self.higher.gate(t, direction) if self.higher is not None else None
        ratio = macd.get("ratio")
        available = bool(macd.get("available"))
        macd_confirm = available and ratio is not None and ratio < 1.0
        macd_downgrade = available and ratio is not None and ratio >= 1.0
        downgraded = False
        if state == "TREND_BC" and macd_downgrade:
            state = "BC_CANDIDATE"
            downgraded = True
        confidence = ("HIGH" if macd_confirm else
                      "LOW" if macd_downgrade else "MEDIUM")
        return {
            "t": t, "force_bar": t, "confirm_bar": confirm,
            "confirm_kind": confirm_kind,
            "ts": self.bars[t].ts, "pair": pair,
            "structure_verified": confirm is not None,
            "state": state,
            "pool": profile.pool, "trend_ok": profile.trend_ok,
            "preconditions": profile.to_dict(),
            "fast_path": bool(profile.fast_inner_bc),
            "entry_rule": profile.entry_rule,
            "R_entry": nd.get("R_entry", f.R),
            "R_inner": nd.get("nest_R"),
            "R_center_seg": nd.get("R_center_seg"),
            "R_tc": nd.get("R_tc"),
            "tc_stage": nd.get("tc_stage"),
            "serial_stage": nd.get("serial_stage"),
            "R_center_gate_ok": nd.get("R_center_gate_ok"),
            "R_entry_ok": nd.get("R_entry_ok"),
            "dual_ratio_ok": nd.get("dual_ratio_ok"),
            "comparison_levels": nd.get("cmp_levels"),
            "branch": branch, "reentered": bool(reentered),
            "branch_action": BRANCH_ACTION.get(branch),
            "R": f.R, "progress": round(progress, 2), "trigger": TRIGGER,
            "grade": grade, "sublevel_ok": bool(sublevel_ok),
            "level_match": bool(profile.ab_same_level),
            "macd": macd,
            "macd_area_b": macd.get("area_b"),
            "macd_area_c": macd.get("area_c"),
            "macd_ratio": macd.get("ratio"),
            "macd_available": macd.get("available"),
            "macd_weak": (macd.get("ratio") is not None
                          and macd.get("ratio") < 1.0),
            "macd_conflict": (macd.get("ratio") is not None
                              and macd.get("ratio") >= 1.0),
            "macd_confirm": bool(macd_confirm),
            "macd_downgrade": bool(macd_downgrade),
            "macd_downgraded": bool(downgraded),
            "macd_confidence": confidence,
            "confidence": confidence,
            "macd_role": "CONFIRM_OR_DOWNGRADE",
            "l2_context": l2,
            "nest_level": nd["nest_level"], "nest_R": nd["nest_R"],
            "nest_state": nd["nest_state"], "nest_dir": nd["nest_dir"],
            "nest_contained": nd["nest_contained"], "reason": nd["reason"],
            "missing": nd.get("missing") or [],
            "checks": checks, "C": C, "A": A,
            "nest_path": [{"level": "G2", "C": nd.get("tail_bar"),
                           "R": nd["nest_R"], "state": nd["nest_state"],
                           "cmp_prev_line": nd.get("cmp_prev_line"),
                           "cmp_g1_ref": nd.get("cmp_g1_ref"),
                           "missing": nd.get("missing") or [],
                           "g2_and": g2_and}],
        }

    # ------------------------------------------------------------------ 当下
    def _active_windows(self) -> List[int]:
        if self.chain is None:
            self.chain = build_chain(self.s)
        g1, m2 = self.chain.g1, self.chain.m2
        last_t = len(self.bars) - 1
        active: List[int] = []
        for k in range(len(m2)):
            if k + 1 >= len(g1):
                continue
            lo = g1[k + 1].end_bar
            nxt = [g for g in g1[k + 2:] if g.close_conf_bar is not None]
            window_hi = nxt[0].end_bar if nxt else last_t
            if lo + MIN_BARS <= last_t <= window_hi:
                active.append(k)
        return active

    def now(self) -> Dict[str, Any]:
        """P0-5：与 run() 同一状态机——直接读取末根已有的逐根行。"""
        if not self.bars:
            return {"ts": None, "operation_level": self.level,
                    "alert_level": "NONE", "levels": []}
        if self.chain is None or not self.rows:
            self.run()
        t = len(self.bars) - 1
        ts = self.bars[t].ts
        ch = self.chain
        if not ch.g1:
            return {"ts": ts, "operation_level": self.level, "alert_level": "NONE",
                    "levels": [{"granularity": "G1", "level": self.level,
                                "center": None, "pair": None, "progress": None,
                                "r_slope": None, "state": "NO_CENTER",
                                "next": "等 G1 走势段中枢形成",
                                "falsify": "无比较对，不判定", "reason": "NO_CENTER"}]}

        last_rows = {r["pair"]: r for r in self.rows if r["t"] == t}
        levels: List[Dict[str, Any]] = []
        for k in self._active_windows():
            A, last = ch.m2[k], ch.g1[k + 1]
            pair = f"G1:{ch.g1[k].idx}-{last.idx}#{A.direction}"
            row = last_rows.get(pair)
            if row is None:
                continue
            ctx = self.higher.gate(t, A.direction) if self.higher is not None else None
            levels.append({
                "granularity": "G1", "level": self.level, "center": last.key,
                "pair": pair,
                "progress": row["progress"],
                "r_slope": row["r_slope"],
                "R": row["R"],
                "grade": row["grade"],
                "pool": row.get("pool"),
                "branch": row.get("branch"),
                "branch_action": BRANCH_ACTION.get(row.get("branch")),
                "trend_ok": row.get("trend_ok"),
                "macd_ratio": row.get("macd_ratio"),
                "state": row["state"],
                "next": self._next_hint(row["state"], row["progress"],
                                        A.direction, row.get("pool")),
                "falsify": self._falsify(A.direction, last, A),
                "reason": row["reason"],
                "l2_context": ctx,
            })
        if not levels:
            return {"ts": ts, "operation_level": self.level, "alert_level": "NONE",
                    "levels": [{"granularity": "G1", "level": self.level,
                                "center": None, "pair": None, "progress": None,
                                "r_slope": None, "state": "NO_COMPARE_SEG",
                                "next": "等进入段/背驰段确认",
                                "falsify": "无比较对，不判定",
                                "reason": "NO_COMPARE_SEG"}]}
        alert = "OBSERVE"
        if any(lv["state"] == "WEAKENING" for lv in levels):
            alert = "ALERT"
        elif any(lv["state"] == "SPEED_DECAY" for lv in levels):
            alert = "WATCH"
        return {"ts": ts, "operation_level": self.level,
                "alert_level": alert, "levels": levels,
                "l2_summary": (self.higher.summary()
                               if self.higher is not None else None),
                "macd_role": "CONFIRM_OR_DOWNGRADE"}

    @staticmethod
    def _next_hint(state: str, progress: Optional[float], direction: str,
                   pool: Optional[str] = None) -> str:
        if state == "C_SEG_INCOMPLETE":
            return "等 C 段内形成 G2 笔中枢"
        if state == "IN_CENTER":
            return ("等向上越过中枢 ZG" if direction == "up"
                    else "等向下跌破中枢 ZD")
        if state == "FALSIFIED":
            return "等新极值/新比较对重置评估"
        if state == "SPEED_DECAY":
            return "等 R<0.95 后确认背驰"
        if state == "WEAKENING":
            if pool == "CONSOLIDATION":
                return "盘整背驰：看是否重回中枢；不重回可按三类点处理"
            return "等反向 G1 走势段确认（confirm_bar）"
        if state == "NO_COMPARE":
            return "比较段退化，等待新比较对"
        return "等 r_amp<1 且 r_slope<1 且 R<0.95"

    @staticmethod
    def _falsify(direction: str, last: Any, A: Any) -> str:
        if direction == "up":
            return f"r_amp>=1 且 r_slope>=1，或升破 {round(last.gg, 4)}"
        return f"r_amp>=1 且 r_slope>=1，或跌破 {round(last.dd, 4)}"

    # ------------------------------------------------------------------ 诊断
    def diagnostics(self) -> Dict[str, Any]:
        d = dict(self.diag)
        for key in ("IN_CENTER", "LEFT", "NO_CENTER", "NO_COMPARE_SEG",
                    "C_SEG_INCOMPLETE", "NO_COMPARE",
                    "NO_INNER_ANCHOR", "NO_INNER_CENTER", "INNER_SEG_TOO_FEW",
                    "NO_PREV_LINE", "NO_G1_REF",
                    "NO_DEPARTURE", "FALSIFIED", "WEAKENING",
                    "SPEED_DECAY", "NEUTRAL", "FALSIFY_RESET",
                    "POOL_TREND", "POOL_CONSOLIDATION"):
            d.setdefault(key, 0)
        d["rows"] = len(self.rows)
        d["events"] = len(self.events)
        d["events_by_state"] = dict(Counter(e["state"] for e in self.events))
        d["points"] = len(self.points)
        d["structure_only"] = len(self.structure_context)
        d["row_reasons"] = dict(Counter(r["reason"] for r in self.rows if r.get("reason")))
        return d
