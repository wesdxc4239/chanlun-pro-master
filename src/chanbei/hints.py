"""G3-3K 类背驰（笔以下级别，只进 hints context）。

按审计清单 2026-11-30 P1-6 修正：
- 门控要求越出类中枢的 gg/dd（不再只越过 ZG/ZD；3K 重叠区极窄，后者几乎恒成立），
  未越出记 IN_CLASS_CENTER；
- force_bar 取极值发生的那一根（ext_t），不再取扫描末端 t；
- 力度判定走 v8.1 的 R（位置项不进 R，证伪双条件）；
- 一个 3K 类中枢实例最多一条；不命名背驰/买卖点，不进 events / alerts。

原因码：NO_A_SEG / NO_OVERLAP / IN_CLASS_CENTER / NO_DEPARTURE。
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Tuple

from .force import _dir, classify, weak
from .levelguard import compare_force
from .model import Bar, Structure

MAX_SCAN = 240
MIN_BARS = 3


def line_no_center_hints(m1: List[Any], g2: List[Any],
                         bars: List[Bar]) -> List[Dict[str, Any]]:
    """图例 7：线段类走势无中枢时，离开线段 vs 前一同向线段。"""
    out: List[Dict[str, Any]] = []
    for i in range(1, len(m1)):
        leave = m1[i]
        j = i - 1
        while j >= 0 and _dir(m1[j]) != _dir(leave):
            j -= 1
        if j < 0:
            continue
        entry = m1[j]
        # 有中枢则归 monitor/alerts，不在无中枢通道重复
        if any(int(c.end_bar) >= entry.start_bar
               and int(c.start_bar) <= leave.end_bar for c in g2):
            continue
        f = compare_force(leave, entry, None, kind="G2_LINE_NO_CENTER")
        if not weak(f):
            continue
        new_ext = ((leave.high > entry.high) if _dir(leave) == "up"
                   else (leave.low < entry.low))
        if not new_ext:
            continue
        out.append({
            "t": leave.end_bar, "ts": bars[leave.end_bar].ts,
            "pair": f"G2:{j}-{i}#{_dir(leave)}",
            "granularity": "G2", "level": None, "state": "LINE_BC",
            "R": f.R, "force_bar": leave.end_bar, "confirm_bar": None,
            "center": None, "C": [leave.start_bar, leave.end_bar],
            "A": [entry.start_bar, entry.end_bar],
            "entry_rule": "PREV_SAME_DIR_LINE",
            "comparison_levels": {"leave": ["G2", "G2"]}})
    return out


def g3k_hints(structure: Structure,
              bars: List[Bar]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    merged = structure.merged
    reasons: Counter = Counter()
    hints: List[Dict[str, Any]] = []
    if len(merged) < 3:
        return hints, dict(reasons)

    for i in range(len(merged) - 2):
        tri = merged[i:i + 3]
        zg = min(m.high for m in tri)
        zd = max(m.low for m in tri)
        if zg <= zd:
            reasons["NO_OVERLAP"] += 1
            continue
        if i == 0:
            reasons["NO_A_SEG"] += 1
            continue

        gg = max(m.high for m in tri)
        dd = min(m.low for m in tri)

        def pick_a(direction: str):
            # 3K 中枢前、与离开段同向的最近一根合并 K
            for j in range(i - 1, 0, -1):
                cur, prev = merged[j], merged[j - 1]
                d = ("up" if (cur.high > prev.high and cur.low > prev.low)
                     else "down" if (cur.high < prev.high and cur.low < prev.low)
                     else None)
                if d == direction:
                    return cur
            return None

        a_up, a_down = pick_a("up"), pick_a("down")
        lo = merged[i + 2].src_end
        hi_px = lo_px = None
        hi_t = lo_t = lo
        gated_seen = False
        emitted = False

        for t in range(lo + MIN_BARS, min(lo + MAX_SCAN, len(bars))):
            if hi_px is None or bars[t].h > hi_px:
                hi_px, hi_t = bars[t].h, t
            if lo_px is None or bars[t].l < lo_px:
                lo_px, lo_t = bars[t].l, t
            up = (hi_px - zg) > (zg - lo_px)
            ext_px = hi_px if up else lo_px
            ext_t = hi_t if up else lo_t
            # P1-6：门控越出 gg/dd；3K 重叠区太窄，只破 ZG/ZD 不算离开
            gated = (hi_px > gg) if up else (lo_px < dd)
            if gated:
                gated_seen = True
            a = a_up if up else a_down
            if a is None:
                reasons["NO_A_SEG"] += 1
                continue
            A = {"start_bar": a.src_start, "end_bar": a.src_end,
                 "start_px": bars[a.src_start].c, "end_px": bars[a.src_end].c,
                 "high": a.high, "low": a.low,
                 "granularity": "K", "level": "K"}
            T_A = max(A["end_bar"] - A["start_bar"], 1)
            leg = {"start_bar": lo, "end_bar": t,
                   "start_px": bars[lo].c, "end_px": ext_px,
                   "high": max(bars[lo].c, ext_px),
                   "low": min(bars[lo].c, ext_px),
                   "direction": "up" if up else "down",
                   "granularity": "K", "level": "K"}
            f = compare_force(leg, A, {"zg": zg, "zd": zd}, kind="K_LEAVE_VS_ENTRY")
            progress = (t - lo) / T_A
            if classify(f, progress, gated) != "WEAKENING":
                continue
            direction = "up" if up else "down"
            hints.append({
                "t": t, "ts": bars[t].ts,
                "pair": f"G3K:{i}#{direction}",
                "granularity": "G3K", "level": None, "state": "G3K_BC",
                "R": f.R, "force_bar": ext_t, "confirm_bar": None,
                "center": {"zg": round(zg, 4), "zd": round(zd, 4),
                           "gg": round(gg, 4), "dd": round(dd, 4),
                           "bar": [tri[0].src_start, tri[2].src_end]},
                "A": [A["start_bar"], A["end_bar"]], "C": [lo, t],
                "progress": round(progress, 2),
                "r_amp": f.r_amp, "r_slope": f.r_slope,
            })
            emitted = True
            break
        if not emitted:
            reasons["IN_CLASS_CENTER" if not gated_seen else "NO_DEPARTURE"] += 1
    return hints, dict(reasons)
