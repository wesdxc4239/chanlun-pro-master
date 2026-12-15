# -*- coding: utf-8 -*-
"""v8.0 干净房候选：只读 fixture_v8.json，独立复现 golden_v8。

约束：
- 不 import chanbei / reference_v8 / monitor_v8，只用标准库 + fixture（bars / bis / params）。
- G2 不由 fixture 现成中枢直接取用，而是从 bis 按官方 `engine.build_centers` 重建：
  三连续段重叠成中枢（zg=min(high)、zd=max(low)，须 zg>zd），后续段与 [zd,zg]
  有交集则并入延伸，离开段同时作为下一中枢的首段（i = j + 1）。
- m1 = 相邻 G2 中枢连接段，m1[i].conf_bar = g2[i+1].open_bar；再以同一
  `build_centers` 递推 G1，m2[i].conf_bar = g1[i+1].open_bar（末条 None）。
- 口径按《v8 设计文档》§4-§6：
  R = 0.45*r_amp + 0.35*r_slope + 0.20*r_ctr，T = end_bar - start_bar；
  weak = both_weaker and R < 1-eps；progress<0.3 -> IN_CENTER；
  0.3<=progress<1: r_slope>=1 FALSIFIED / <0.95 SPEED_DECAY / 否则 NEUTRAL；
  progress>=1: R>=1 FALSIFIED / weak WEAKENING / 否则 NEUTRAL。
- 事件 confirm_bar：同方向段之后的第一个反向 m2 且 conf_bar>=t。
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "fixture_v8.json")
OUT = os.path.join(ROOT, "out", "v8_candidate.json")

EPS = 0.05
W_AMP, W_SLOPE, W_CTR = 0.45, 0.35, 0.20
MIN_PROGRESS = 0.3
MIN_BARS = 3
MAX_SCAN = 240
MIN_SEG = 3


def load_fixture(path: str = FIX) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def pen(high: float, low: float, zg: float, zd: float) -> float:
    """中枢穿透度：高点越过 ZG 优先，其次低点跌破 ZD，否则 0。"""
    band = zg - zd
    if band <= 0:
        return 0.0
    if high > zg:
        return (high - zg) / band
    if low < zd:
        return (zd - low) / band
    return 0.0


def force(seg: dict, base: dict, center: dict) -> dict:
    """v8 三分量力度比（不含独立耗时项）。"""
    amp_b = abs(base["end_px"] - base["start_px"])
    amp_c = abs(seg["end_px"] - seg["start_px"])
    t_b = max(base["end_bar"] - base["start_bar"], 1)
    t_c = max(seg["end_bar"] - seg["start_bar"], 1)
    if amp_b > 1e-9:
        r_amp = amp_c / amp_b
        r_slope = (amp_c / t_c) / (amp_b / t_b)
    else:
        r_amp = r_slope = 1.0
    r_ctr = ((1 + pen(seg["high"], seg["low"], center["zg"], center["zd"]))
             / (1 + pen(base["high"], base["low"], center["zg"], center["zd"])))
    R = W_AMP * r_amp + W_SLOPE * r_slope + W_CTR * r_ctr
    return {"R": round(R, 4), "r_amp": round(r_amp, 4),
            "r_slope": round(r_slope, 4), "r_ctr": round(r_ctr, 4),
            "both_weaker": (r_amp < 1 and r_slope < 1)}


def weak(f: dict) -> bool:
    return bool(f["both_weaker"]) and f["R"] < 1 - EPS


def judge(f: dict, progress: float, left: bool) -> str:
    if not left or progress < MIN_PROGRESS:
        return "IN_CENTER"
    if progress < 1.0:
        if f["r_slope"] >= 1.0:
            return "FALSIFIED"
        if f["r_slope"] < 1 - EPS:
            return "SPEED_DECAY"
        return "NEUTRAL"
    if f["R"] >= 1.0:
        return "FALSIFIED"
    return "WEAKENING" if weak(f) else "NEUTRAL"


def c_endpoint(bars: list, lo: int, hi: int, direction: str):
    """B2：窗口内趋势极值（up 取最高 high，down 取最低 low）。"""
    best_px = -1e18 if direction == "up" else 1e18
    best_t = lo
    for t in range(lo, hi + 1):
        px = bars[t]["h"] if direction == "up" else bars[t]["l"]
        if (direction == "up" and px > best_px) or (direction == "down" and px < best_px):
            best_px, best_t = px, t
    return best_t, best_px


def moves_between(centers: list) -> list:
    """相邻中枢之间的走势段：起点=前中枢末段终点，终点=后中枢首段起点。"""
    out = []
    for k in range(len(centers) - 1):
        a, b = centers[k], centers[k + 1]
        p0, p1 = a["end_px"], b["start_px"]
        out.append({"idx": k,
                    "dir": "up" if p1 >= p0 else "down",
                    "start_bar": a["end_bar"], "end_bar": b["start_bar"],
                    "start_px": p0, "end_px": p1,
                    "high": max(p0, p1), "low": min(p0, p1)})
    return out


def build_centers(segs: list, min_seg: int = MIN_SEG) -> list:
    """官方 engine.build_centers：三连续段重叠，离开段作为下一中枢首段（i=j+1）。"""
    out = []
    i, n = 0, len(segs)
    while i + min_seg - 1 < n:
        grp = segs[i:i + min_seg]
        zg = min(s["high"] for s in grp)
        zd = max(s["low"] for s in grp)
        if zg <= zd:
            i += 1
            continue
        j = i + min_seg - 1
        gg = max(s["high"] for s in grp)
        dd = min(s["low"] for s in grp)
        while j + 1 < n:
            s = segs[j + 1]
            if s["low"] <= zg and s["high"] >= zd:
                gg = max(gg, s["high"])
                dd = min(dd, s["low"])
                j += 1
            else:
                break
        dep = segs[j + 1] if j + 1 < n else None
        out.append({"idx": len(out), "seg_start": i, "seg_end": j,
                    "start_bar": segs[i]["start_bar"],
                    "end_bar": segs[j]["end_bar"],
                    "zg": zg, "zd": zd, "gg": gg, "dd": dd,
                    "n_seg": j - i + 1,
                    "start_px": segs[i]["start_px"],
                    "end_px": segs[j]["end_px"],
                    "dep_bi": (j + 1 if dep is not None else None),
                    "close_conf_bar": (dep["conf_bar"] if dep is not None else None)})
        i = j + 1
    return out


def build_chain(fx: dict):
    """由 fixture 的 bis 重建 G2/m1/G1/m2（与官方 monitor_v8.build 同口径）。"""
    bars = fx["bars"]
    bis = [{"idx": b.get("idx"), "dir": b["dir"],
            "start_bar": b["start_bar"], "end_bar": b["end_bar"],
            "start_px": b["start_px"], "end_px": b["end_px"],
            "high": b["high"], "low": b["low"],
            "conf_bar": b.get("conf_bar")} for b in fx["bis"]]

    g2 = build_centers(bis)
    for c in g2:
        s0 = c["seg_start"]
        c["open_bar"] = bis[s0 + 2]["conf_bar"] if s0 + 2 < len(bis) else None
        c["confirm_bar"] = c["close_conf_bar"]
        c["granularity"] = "G2"
        c["level"] = None

    m1 = moves_between(g2)
    for i, m in enumerate(m1):
        m["conf_bar"] = g2[i + 1]["open_bar"]
        m["granularity"] = "G2"
        m["level"] = None

    g1 = build_centers(m1)
    for c in g1:
        s0 = c["seg_start"]
        c["open_bar"] = m1[s0 + 2]["conf_bar"] if s0 + 2 < len(m1) else None
        c["confirm_bar"] = c["close_conf_bar"]
        c["granularity"] = "G1"
        c["level"] = "L1"

    m2 = moves_between(g1)
    for i, m in enumerate(m2):
        m["conf_bar"] = g1[i + 1]["open_bar"] if i + 1 < len(g1) else None
        m["granularity"] = "G1"
        m["level"] = "L1"

    return bars, bis, g2, m1, g1, m2


def nest_g2(bis: list, g2: list, m1: list, A: dict, leg: dict,
            direction: str, force_bar: int) -> dict:
    """区间套 G2：内部笔 AND 前同向线段 AND 走势比较段，三者全真才 CONFIRMED。"""
    lo, hi = leg["start_bar"], leg["end_bar"]
    cands = [c for c in g2
             if c["open_bar"] is not None and c["open_bar"] <= force_bar
             and c["start_bar"] >= lo and c["end_bar"] <= hi]
    if not cands:
        return {"nest_level": None, "nest_R": None, "nest_state": "NO_INNER_ANCHOR",
                "nest_dir": None, "nest_contained": False,
                "reason": "NO_INNER_CENTER", "checks": None, "tail_bar": None}

    best = None
    for c in cands:
        same = [b for b in bis[c["seg_start"]:c["seg_end"] + 1] if b["dir"] == direction]
        if len(same) < 2:
            continue
        tail, base = same[-1], same[-2]
        if not (lo <= tail["start_bar"] and tail["end_bar"] <= hi):
            continue
        f_inner = force(tail, base, c)
        if not weak(f_inner):
            continue
        prev_lines = [m for m in m1 if m["dir"] == direction
                      and m["end_bar"] <= tail["start_bar"]]
        if not prev_lines:
            continue
        ref_lines = [m for m in m1 if m["dir"] == direction
                     and m["start_bar"] >= A["start_bar"] and m["end_bar"] <= A["end_bar"]]
        if not ref_lines:
            continue
        f_prev = force(tail, prev_lines[-1], c)
        f_ref = force(tail, ref_lines[-1], c)
        checks = {"inner": weak(f_inner), "prev_line": weak(f_prev),
                  "g1_ref": weak(f_ref)}
        rec = {"nest_level": "G2", "nest_R": f_inner["R"],
               "nest_state": "CONFIRMED" if all(checks.values()) else "PARTIAL_NEST",
               "nest_dir": direction, "nest_contained": True,
               "reason": None, "checks": checks,
               "tail_bar": [tail["start_bar"], tail["end_bar"]]}
        if best is None or tail["end_bar"] > best["tail_bar"][1]:
            best = rec
    if best is None:
        return {"nest_level": None, "nest_R": None, "nest_state": "NO_INNER_ANCHOR",
                "nest_dir": None, "nest_contained": False,
                "reason": "INNER_SEG_TOO_FEW", "checks": None, "tail_bar": None}
    return best


def _merge_bars(bars: list) -> list:
    """包含处理，与官方 engine.merge_bars 逐行等价（干净房自实现）。"""
    out = []
    for b in bars:
        if not out:
            out.append({"high": b["h"], "low": b["l"], "start": b["i"],
                        "end": b["i"], "dir": 1})
            continue
        last = out[-1]
        contained = ((b["h"] <= last["high"] and b["l"] >= last["low"])
                     or (b["h"] >= last["high"] and b["l"] <= last["low"]))
        if contained:
            d = 1 if len(out) < 2 else (1 if last["high"] >= out[-2]["high"] else -1)
            if d == 1:
                last["high"] = max(last["high"], b["h"])
                last["low"] = max(last["low"], b["l"])
            else:
                last["high"] = min(last["high"], b["h"])
                last["low"] = min(last["low"], b["l"])
            last["end"] = b["i"]
        else:
            out.append({"high": b["h"], "low": b["l"], "start": b["i"],
                        "end": b["i"], "dir": 1 if b["h"] > last["high"] else -1})
    return out


def g3k_hints(fx: dict, max_scan: int = MAX_SCAN):
    """3K 类中枢前后 K 线走势类背驰：只进 hints，不进 events / alerts。

    与官方 monitor_v8.g3k_hints 逐行等价：类K线中枢 = 连续 3 根合并 K 的重叠区；
    A 用前一根合并 K 的首末收盘价；C 从中心后第 3 根起逐根生长（running extrema，
    最长 240 根），方向由窗口内高点/低点突破幅度较大者决定，门控同向突破 ZG/ZD。
    """
    bars = fx["bars"]
    merged = _merge_bars(bars)
    reasons: dict = {}
    hints: list = []

    for i in range(len(merged) - 2):
        tri = merged[i:i + 3]
        zg = min(x["high"] for x in tri)
        zd = max(x["low"] for x in tri)
        if zg <= zd:
            reasons["NO_OVERLAP"] = reasons.get("NO_OVERLAP", 0) + 1
            continue
        if i == 0:
            reasons["NO_A_SEG"] = reasons.get("NO_A_SEG", 0) + 1
            continue

        a = merged[i - 1]
        A = {"start_bar": a["start"], "end_bar": a["end"],
             "start_px": bars[a["start"]]["c"], "end_px": bars[a["end"]]["c"],
             "high": a["high"], "low": a["low"]}
        T_A = max(A["end_bar"] - A["start_bar"], 1)
        lo = merged[i + 2]["end"]
        hi_px = lo_px = None
        emitted = False

        for t in range(lo + MIN_BARS, min(lo + max_scan, len(bars))):
            hi_px = bars[t]["h"] if hi_px is None else max(hi_px, bars[t]["h"])
            lo_px = bars[t]["l"] if lo_px is None else min(lo_px, bars[t]["l"])
            up = (hi_px - zg) > (zg - lo_px)
            ext_px = hi_px if up else lo_px
            gated = (hi_px > zg) if up else (lo_px < zd)
            leg = {"start_bar": lo, "end_bar": t,
                   "start_px": bars[lo]["c"], "end_px": ext_px,
                   "high": max(bars[lo]["c"], ext_px),
                   "low": min(bars[lo]["c"], ext_px)}
            f = force(leg, A, {"zg": zg, "zd": zd})
            progress = (t - lo) / T_A
            if judge(f, progress, gated) != "WEAKENING":
                continue
            direction = "up" if up else "down"
            hints.append({
                "t": t, "ts": bars[t]["ts"],
                "pair": f"G3K:{i}#{direction}",
                "granularity": "G3K", "level": None, "state": "G3K_BC",
                "R": f["R"], "force_bar": t, "confirm_bar": None,
                "center": {"zg": round(zg, 4), "zd": round(zd, 4),
                           "bar": [tri[0]["start"], merged[i + 2]["end"]]},
                "A": [A["start_bar"], A["end_bar"]], "C": [lo, t],
                "progress": round(progress, 2),
                "r_amp": f["r_amp"], "r_slope": f["r_slope"],
            })
            emitted = True
            break
        if not emitted:
            reasons["NO_DEPARTURE"] = reasons.get("NO_DEPARTURE", 0) + 1
    return hints, reasons


def _sampled(rows_by_pair: dict, pair: str, t: int) -> str:
    rows = rows_by_pair.get(pair) or []
    state = "IN_CENTER"
    for r in rows:
        if r["t"] > t:
            break
        state = r["state"]
    return state


def g2_alerts(bars: list, bis: list, g2: list, rows: list, events: list) -> list:
    """G2 笔类中枢内同向 tail/base 再背驰：只进 alerts，不进 events。

    事件锚定扫描：父级 C 段起点 lo → 该父级逐根行最后一根 hi_t。
    期间 G2 中枢须 open_bar<=hi_t、lo<=start_bar、end_bar<=hi_t；
    中枢内同向最后两笔力度衰竭，一个中枢实例最多一条；不产生 NO_G1_EVENT。
    """
    if not events:
        return []
    n = len(bars)
    rows_by_pair: dict = {}
    for r in rows:
        rows_by_pair.setdefault(r["pair"], []).append(r)
    for v in rows_by_pair.values():
        v.sort(key=lambda x: x["t"])

    alerts, seen = [], set()
    for ev in sorted(events, key=lambda e: e["t"]):
        parent = ev["pair"]
        direction = parent.split("#")[-1]
        lo = int(ev["C"][0])
        parent_force = int(ev["force_bar"])
        wins = rows_by_pair.get(parent) or []
        hi_t = int(wins[-1]["t"]) if wins else n - 1

        for c in g2:
            if c["idx"] in seen:
                continue
            if c["open_bar"] is None or c["open_bar"] > hi_t:
                continue
            if c["start_bar"] < lo or c["end_bar"] > hi_t:
                continue
            same = [b for b in bis[c["seg_start"]:c["seg_end"] + 1]
                    if b["dir"] == direction]
            if len(same) < 2:
                continue
            tail, base = same[-1], same[-2]
            f = force(tail, base, c)
            if not (f["r_amp"] < 1.0 and f["r_slope"] < 1.0 and f["R"] < 1.0 - EPS):
                continue
            t = int(tail["end_bar"])
            if t < 0 or t >= n:
                continue
            seen.add(c["idx"])
            parent_state = "PRE_WARNING" if t <= parent_force else ev["state"]
            band = max(float(c["zg"]) - float(c["zd"]), 1e-9)
            if direction == "up":
                c_pen = max(0.0, float(tail["high"]) - float(c["zg"]))
                b_pen = max(0.0, float(base["high"]) - float(c["zg"]))
            else:
                c_pen = max(0.0, float(c["zd"]) - float(tail["low"]))
                b_pen = max(0.0, float(c["zd"]) - float(base["low"]))
            alerts.append({
                "t": t, "ts": bars[t]["ts"],
                "pair": f"G2:C{c['idx']}#{direction}",
                "granularity": "G2", "level": None, "state": "ALERT",
                "R": f["R"], "force_bar": t, "confirm_bar": None,
                "parent": parent, "parent_state": parent_state,
                "sampled_state": _sampled(rows_by_pair, parent, t),
                "trigger": {"inner_center": c["idx"],
                            "c_pen": round(c_pen, 2), "b_pen": round(b_pen, 2),
                            "center_bar": [c["start_bar"], c["end_bar"]],
                            "band": round(band, 4)},
            })
    alerts.sort(key=lambda a: (a["t"], a["pair"]))
    return alerts


def run(fx: dict | None = None):
    fx = fx or load_fixture()
    bars, bis, g2, m1, g1, m2 = build_chain(fx)
    n = len(bars)

    rows, events = [], []
    for k in range(len(m2)):
        if k + 1 >= len(g1):
            continue
        A = m2[k]
        last = g1[k + 1]
        if A["conf_bar"] is not None and A["conf_bar"] > n - 1:
            continue
        direction = A["dir"]
        t_a = max(A["end_bar"] - A["start_bar"], 1)
        if abs(A["end_px"] - A["start_px"]) < 1e-9:
            continue
        lo = last["end_bar"]
        later = [g for g in g1[k + 2:] if g["close_conf_bar"] is not None]
        window_hi = later[0]["end_bar"] if later else n - 1
        pair = f"G1:{g1[k]['idx']}-{last['idx']}#{direction}"
        emitted = False

        for t in range(lo + MIN_BARS, window_hi + 1):
            ext_t, ext_px = c_endpoint(bars, lo, t, direction)
            progress = (ext_t - lo) / t_a
            f = None
            leg = None
            if progress < MIN_PROGRESS:
                state = "IN_CENTER"
            else:
                leg = {"start_bar": lo, "end_bar": ext_t,
                       "start_px": last["end_px"], "end_px": ext_px,
                       "high": max(last["end_px"], ext_px),
                       "low": min(last["end_px"], ext_px)}
                left = ((leg["high"] > last["gg"] and leg["high"] > A["high"])
                        if direction == "up"
                        else (leg["low"] < last["dd"] and leg["low"] < A["low"]))
                f = force(leg, A, last)
                state = judge(f, progress, left)

            rows.append({"t": t, "ts": bars[t]["ts"], "pair": pair,
                         "granularity": "G1", "level": "L1",
                         "progress": round(progress, 2),
                         "R": (f["R"] if f else None), "state": state,
                         "force_bar": (t if state == "WEAKENING" else None)})

            if state == "WEAKENING" and not emitted:
                emitted = True
                nd = nest_g2(bis, g2, m1, A, leg, direction, t)
                confirm_bar = None
                for j in range(k + 1, len(m2)):
                    m = m2[j]
                    if (m["dir"] != direction and m["conf_bar"] is not None
                            and m["conf_bar"] >= t):
                        confirm_bar = m["conf_bar"]
                        break
                events.append({
                    "t": t, "force_bar": t, "confirm_bar": confirm_bar,
                    "ts": bars[t]["ts"], "pair": pair,
                    "state": ("TREND_BC" if nd["nest_state"] == "CONFIRMED"
                              else "BC_CANDIDATE"),
                    "R": f["R"], "progress": round(progress, 2),
                    "nest_level": nd["nest_level"], "nest_R": nd["nest_R"],
                    "nest_state": nd["nest_state"], "nest_dir": nd["nest_dir"],
                    "nest_contained": nd["nest_contained"],
                    "reason": nd["reason"], "checks": nd["checks"],
                    "C": [lo, ext_t], "A": [A["start_bar"], A["end_bar"]]})
    return rows, events


def _cmp_stream(gold: list, cand: list, name: str, tol: float = 1e-4) -> float:
    """按 (pair,t) 比对键集、R、state；返回最大 R 误差。"""
    gm = {(x["pair"], x["t"]): x for x in gold}
    cm = {(x["pair"], x["t"]): x for x in cand}
    if set(gm) != set(cm):
        raise AssertionError(f"{name} 键不一致：缺 {len(set(gm)-set(cm))} "
                             f"多 {len(set(cm)-set(gm))}")
    max_r = 0.0
    for key, a in gm.items():
        b = cm[key]
        if a.get("R") is None or b.get("R") is None:
            if a.get("R") != b.get("R"):
                raise AssertionError(f"{name} R 空值不一致 {key}")
        else:
            max_r = max(max_r, abs(float(a["R"]) - float(b["R"])))
        if a.get("state") != b.get("state"):
            raise AssertionError(f"{name} state 不一致 {key}")
    if max_r >= tol:
        raise AssertionError(f"{name} R 最大误差 {max_r}")
    return max_r


def compare(golden_path: str, rows: list, events: list,
            alerts: list | None = None, hints: list | None = None) -> tuple:
    """与 golden 逐键比对；返回 (series, alerts, hints) 三路最大 R 误差。"""
    with open(golden_path, encoding="utf-8") as fh:
        g = json.load(fh)
    gs, ge = g["series"], g["events"]
    if len(gs) != len(rows):
        raise AssertionError(f"series 行数 {len(rows)} != golden {len(gs)}")
    gmap = {(r["t"], r["pair"]): r for r in gs}
    cmap = {(r["t"], r["pair"]): r for r in rows}
    if set(gmap) != set(cmap):
        raise AssertionError(f"series 键不一致：缺 {len(set(gmap)-set(cmap))} "
                             f"多 {len(set(cmap)-set(gmap))}")
    max_r = 0.0
    bad_state = 0
    for key, a in gmap.items():
        b = cmap[key]
        if a["R"] is None or b["R"] is None:
            if a["R"] != b["R"]:
                raise AssertionError(f"R 空值不一致 {key}")
        else:
            max_r = max(max_r, abs(float(a["R"]) - float(b["R"])))
        if a["state"] != b["state"]:
            bad_state += 1
    if max_r >= 1e-4:
        raise AssertionError(f"R 最大误差 {max_r}")
    if bad_state:
        raise AssertionError(f"state 不一致 {bad_state} 行")
    gk = {(e["pair"], e["state"], e["t"]) for e in ge}
    ck = {(e["pair"], e["state"], e["t"]) for e in events}
    if gk != ck:
        raise AssertionError(f"事件不一致：缺 {sorted(gk-ck)} 多 {sorted(ck-gk)}")
    alert_r = _cmp_stream(g.get("alerts", []), alerts or [], "alerts")
    hint_r = _cmp_stream(g.get("hints", []), hints or [], "hints")
    return max_r, alert_r, hint_r


def main() -> int:
    fx = load_fixture()
    rows, events = run(fx)
    alerts = g2_alerts(fx["bars"], _norm_bis(fx), build_chain(fx)[2], rows, events)
    hints, hint_reasons = g3k_hints(fx)
    out = {"meta": {"impl": "candidate_v8 clean-room",
                    "hint_reasons": hint_reasons},
           "series": rows, "events": events,
           "alerts": alerts, "hints": hints}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(f"candidate -> {OUT}")
    print(f"series {len(rows)}  events {len(events)}  "
          f"alerts {len(alerts)}  hints {len(hints)}  "
          f"{dict(Counter(e['state'] for e in events))}")
    print(f"series states {dict(Counter(r['state'] for r in rows))}")

    golden = os.path.join(ROOT, "tests", "fixtures", "golden_v8.json")
    try:
        max_r, alert_r, hint_r = compare(golden, rows, events, alerts, hints)
        print(f"vs golden: PASS  max|dR|={max_r:.2e}  "
              f"alerts max|dR|={alert_r:.2e}  hints max|dR|={hint_r:.2e}  "
              f"键集/state 全等")
    except FileNotFoundError:
        print("vs golden: SKIP（golden 不存在）")
    except AssertionError as exc:
        print(f"vs golden: FAIL  {exc}")
        return 1
    return 0


def _norm_bis(fx: dict) -> list:
    return [{"idx": b.get("idx"), "dir": b["dir"],
             "start_bar": b["start_bar"], "end_bar": b["end_bar"],
             "start_px": b["start_px"], "end_px": b["end_px"],
             "high": b["high"], "low": b["low"],
             "conf_bar": b.get("conf_bar")} for b in fx["bis"]]


if __name__ == "__main__":
    sys.exit(main())
