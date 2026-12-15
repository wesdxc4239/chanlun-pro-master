"""各层级独立背驰点：3K / 笔 / 笔类中枢 / 线段 / 线段中枢 / 走势段 / 走势段中枢 / 高一级。

每层只用同级别对象比较（compare_force 会拦截跨级），并给出确认 K 线。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from .chain import Move, build_centers_from_moves
from .classify import tc_internal_ratio
from .force import _get, weak
from .levelguard import compare_force

LEVEL_ORDER = ("3K", "笔", "笔类中枢", "线段", "线段中枢",
               "走势段", "走势段中枢", "高一级走势段")


@dataclass
class LevelSeries:
    key: str
    granularity: str
    moves: List[Move]
    centers: List[Any]
    points: List[Dict[str, Any]]
    stats: Dict[str, Any]


def _dir(o: Any) -> str:
    return str(_get(o, "direction") or _get(o, "dir") or "up")


def _conf(o: Any) -> Optional[int]:
    c = _get(o, "conf_bar")
    if c is None:
        c = _get(o, "confirmed_at")
    return None if c is None else int(c)


def _move(idx: int, direction: str, start_bar: int, end_bar: int,
          start_px: float, end_px: float, high: float, low: float,
          conf_bar: Optional[int], g: str) -> Move:
    return Move(idx=idx, direction=direction, start_bar=start_bar, end_bar=end_bar,
                start_px=start_px, end_px=end_px, high=high, low=low,
                conf_bar=conf_bar, granularity=g, level=None)


def _bi_moves(bis: Sequence[Any]) -> List[Move]:
    out: List[Move] = []
    for b in bis:
        sb = int(getattr(b, "start_bar", b.start.extreme_src))
        eb = int(getattr(b, "end_bar", b.end.extreme_src))
        spx = float(getattr(b, "start_px", b.start.price))
        epx = float(getattr(b, "end_px", b.end.price))
        conf = getattr(b, "conf_bar", getattr(b, "confirmed_at", None))
        out.append(_move(b.idx, b.direction, sb, eb, spx, epx,
                         b.high, b.low, conf, "G3"))
    return out


def _seg_moves(segs: Sequence[Any]) -> List[Move]:
    return [_move(s.idx, s.direction, s.start.extreme_src, s.end.extreme_src,
                  s.start.price, s.end.price, s.high, s.low,
                  s.confirmed_at, "G2") for s in segs]


def _rung_moves(rungs: Sequence[Any]) -> List[Move]:
    return [_move(r.idx - 1, r.direction, r.start.extreme_src, r.end.extreme_src,
                  r.start.price, r.end.price, max(r.start.price, r.end.price),
                  min(r.start.price, r.end.price), r.confirmed_at, "G1")
            for r in rungs]


def _upper_moves(upper: Sequence[Any]) -> List[Move]:
    return [_move(i, s.direction, s.start.extreme_src, s.end.extreme_src,
                  s.start.price, s.end.price, s.high, s.low,
                  s.confirmed_at, "L2") for i, s in enumerate(upper)]


def _k3_nodes_from_bis(merged: Sequence[Any], bis: Sequence[Any]) -> List[Dict[str, Any]]:
    """每个笔取内部首个 3K 窗口；窗口不跨笔合并，避免未来笔把它长大。"""
    out: List[Dict[str, Any]] = []
    for b in bis:
        lo = int(getattr(b, "start_bar", b.start.extreme_src))
        hi = int(getattr(b, "end_bar", b.end.extreme_src))
        bconf = getattr(b, "confirmed_at", getattr(b, "conf_bar", None))
        idx = [j for j, m in enumerate(merged)
               if not (m.src_end < lo or m.src_start > hi)]
        if len(idx) < 3:
            continue
        node = None
        for k in range(len(idx) - 2):
            m0, m2 = idx[k], idx[k + 2]
            zg = min(float(merged[j].high) for j in range(m0, m2 + 1))
            zd = max(float(merged[j].low) for j in range(m0, m2 + 1))
            sealed = merged[m2].sealed_at
            if bconf is not None:
                sealed = max(sealed or 0, int(bconf))
            cand = {"start_bar": int(merged[m0].src_start),
                    "end_bar": int(merged[m2].src_end), "zg": zg, "zd": zd,
                    "confirm_bar": sealed, "gap": not (zg > zd)}
            if zg > zd:
                node = cand
                break
            node = node or cand
        if node is not None:
            out.append(node)
    return out


def _class_moves(centers: Sequence[Dict[str, Any]]) -> List[Move]:
    cs = centers
    out: List[Move] = []
    for i in range(len(cs) - 1):
        a, b = cs[i], cs[i + 1]
        pa = (a["zg"] + a["zd"]) / 2
        pb = (b["zg"] + b["zd"]) / 2
        d = "up" if pb > pa else ("down" if pb < pa else
                                  (out[-1].direction if out else "up"))
        out.append(_move(i, d, a["end_bar"], b["start_bar"], pa, pb,
                         max(a["zg"], b["zg"]), min(a["zd"], b["zd"]),
                         b["confirm_bar"], "K"))
    return out


def _max_conf(objs: Sequence[Any]) -> Optional[int]:
    vals = [_conf(o) for o in objs if _conf(o) is not None]
    return max(vals) if vals else None


def _point(level: str, source: str, direction: str, ext_px: float,
           confirm: Optional[int], dep: Any, internal: Any, entry: Any,
           center: Any, f_inner: Any, f_entry: Any,
           r_tc: Optional[float] = None, state: Optional[str] = None) -> Dict[str, Any]:
    return {
        "level": level, "source": source, "direction": direction,
        "state": state or ("CONFIRMED" if confirm is not None else "CANDIDATE"),
        "extreme": round(float(ext_px), 4), "confirm_bar": confirm,
        "back_seg": [int(_get(dep, "start_bar")), int(_get(dep, "end_bar"))],
        "entry_seg": ([int(_get(entry, "start_bar")), int(_get(entry, "end_bar"))]
                      if entry is not None else None),
        "center_seg": ([int(_get(internal, "start_bar")),
                        int(_get(internal, "end_bar"))]
                       if internal is not None else None),
        "center": (int(_get(center, "idx")) if center is not None else None),
        "R_center_seg": (round(f_inner.R, 4) if f_inner is not None else None),
        "R_entry": (round(f_entry.R, 4) if f_entry is not None else None),
        "r_amp": round(f_entry.r_amp, 4), "r_slope": round(f_entry.r_slope, 4),
        "R_tc": round(r_tc, 4) if r_tc is not None else None,
        "lookahead": False,
    }


def _move_points(moves: List[Move], level: str, g: str,
                 stats: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    same3 = new_ext = inner_weak = both_weak = 0
    for i in range(2, len(moves), 2):
        a, b, c = moves[i - 2], moves[i - 1], moves[i]
        if a.direction != c.direction:
            continue
        same3 += 1
        up = c.direction == "up"
        if not ((up and c.high > a.high) or (not up and c.low < a.low)):
            continue
        new_ext += 1
        f_in = compare_force(c, a, None, kind=f"{level}_MOVE_INNER")
        f_en = compare_force(c, b, None, kind=f"{level}_MOVE_ENTRY")
        wi, we = weak(f_in), weak(f_en)
        if not wi and not we:
            continue
        inner_weak += int(wi)
        both_weak += int(wi and we)
        # 只有双分量同时走弱才算确认；单边走弱先记候选，避免把延伸当背驰。
        confirm = _max_conf([a, b, c])
        state = "CONFIRMED" if (wi and we and confirm is not None) else "CANDIDATE"
        out.append(_point(level, "走势", c.direction,
                          c.high if up else c.low, confirm, c, a, b, None,
                          f_in, f_en, state=state))
    stats.update(same3=same3, new_extreme=new_ext, inner_weak=inner_weak,
                 both_weak=both_weak)
    return out


def _entry_move(moves: List[Move], prev_dep: Optional[Move],
                center: Any, g: str) -> Optional[Move]:
    start = int(prev_dep.start_bar) if prev_dep is not None else int(moves[0].start_bar)
    end = int(_get(center, "start_bar"))
    part = [m for m in moves if m.start_bar >= start and m.end_bar <= end]
    if not part:
        return None
    d = _dir(center)
    return _move(-2, d, start, end, part[0].start_px, float(_get(center, "start_px")),
                 max(m.high for m in part), min(m.low for m in part),
                 max((m.conf_bar or 0) for m in part) or None, g)


def _center_points(moves: List[Move], centers: List[Any], level: str, g: str,
                   stats: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    no_dep = no_internal = gate = entry_gate = 0
    for c in centers:
        dep_i = int(_get(c, "seg_end")) + 1
        if dep_i >= len(moves):
            no_dep += 1
            continue
        dep = moves[dep_i]
        d = _dir(c)
        if dep.direction != d:
            no_dep += 1
            continue
        s0, s1 = int(_get(c, "seg_start")), int(_get(c, "seg_end"))
        same = [m for m in moves[s0:s1 + 1] if m.direction == d]
        if not same:
            no_internal += 1
            continue
        internal = same[-1]
        prev_dep = None
        idx = int(_get(c, "idx"))
        if idx > 0 and centers[idx - 1].seg_end + 1 < len(moves):
            prev_dep = moves[centers[idx - 1].seg_end + 1]
        entry = _entry_move(moves, prev_dep, c, g)
        if entry is None:
            no_internal += 1
            continue
        f_c = compare_force(dep, internal, c, kind=f"{level}_CENTER_GATE")
        if not (f_c.R_raw > 1.0):
            gate += 1
            continue
        f_e = compare_force(dep, entry, c, kind=f"{level}_ENTRY")
        if not (f_e.R_raw < 1.0):
            entry_gate += 1
            continue
        tc = tc_internal_ratio(moves, c, d, _conf(dep))
        confirm = _max_conf([dep, internal, entry])
        state = "CONFIRMED" if (weak(f_e) and confirm is not None) else "CANDIDATE"
        out.append(_point(level, "中枢", d,
                          dep.high if d == "up" else dep.low, confirm,
                          dep, internal, entry, c, f_c, f_e,
                          (tc["R"] if tc else None), state=state))
    stats.update(no_departure=no_dep, no_internal=no_internal,
                 center_gate=gate, entry_gate=entry_gate)
    return out


def _zero_reason(series: LevelSeries) -> str:
    if not series.moves:
        return "该层未产出走势对象（0 条）"
    if series.stats.get("kind") == "center" and series.centers and not series.points:
        s = series.stats
        why = []
        if s.get("no_departure"):
            why.append(f"{s['no_departure']} 个无离开段")
        if s.get("no_internal"):
            why.append(f"{s['no_internal']} 个无中枢内同向段")
        if s.get("center_gate"):
            why.append(f"{s['center_gate']} 个离开段未强于中枢内同向段")
        if s.get("entry_gate"):
            why.append(f"{s['entry_gate']} 个进入段未走弱（延伸）")
        return "；".join(why) or "中枢/走势结构不足，未形成同级别比较"
    if not series.points:
        s = series.stats
        if not s.get("same3"):
            return "无同向三连走势"
        if not s.get("new_extreme"):
            return "同向三连走势未创新极值"
        if not s.get("inner_weak"):
            return "后段力度不小于前同向段"
        return "后段/进入段未同时走弱"
    return ""


def build_level_series(merged: Sequence[Any], bis: Sequence[Any],
                       segments: Sequence[Any], rungs: Sequence[Any],
                       upper: Sequence[Any]) -> List[LevelSeries]:
    out: List[LevelSeries] = []

    # 1) 3K 类走势：3K 类中枢合并后的 K 线走势，仅做走势对走势比较。
    k_centers = _k3_nodes_from_bis(merged, bis)
    k_moves = _class_moves(k_centers)
    k_stats: Dict[str, Any] = {}
    k_pts = _move_points(k_moves, "3K", "K", k_stats)
    out.append(LevelSeries("3K", "K", k_moves, k_centers, k_pts, k_stats))

    # 2) 笔 + 3) 笔类中枢
    bi_moves = _bi_moves(bis)
    bi_ctrs = build_centers_from_moves(bi_moves, min_seg=3, level="G3",
                                       granularity="G3")
    s2: Dict[str, Any] = {}
    out.append(LevelSeries("笔", "G3", bi_moves, bi_ctrs,
                           _move_points(bi_moves, "笔", "G3", s2), s2))
    s3: Dict[str, Any] = {}
    out.append(LevelSeries("笔类中枢", "G3", bi_moves, bi_ctrs,
                           _center_points(bi_moves, bi_ctrs, "笔类中枢", "G3", s3), s3))

    # 4) 线段 + 5) 线段中枢
    seg_moves = _seg_moves(segments)
    seg_ctrs = build_centers_from_moves(seg_moves, min_seg=3, level="G2",
                                        granularity="G2")
    s4: Dict[str, Any] = {}
    out.append(LevelSeries("线段", "G2", seg_moves, seg_ctrs,
                           _move_points(seg_moves, "线段", "G2", s4), s4))
    s5: Dict[str, Any] = {}
    out.append(LevelSeries("线段中枢", "G2", seg_moves, seg_ctrs,
                           _center_points(seg_moves, seg_ctrs, "线段中枢", "G2", s5), s5))

    # 6) 走势段 + 7) 走势段中枢
    r_moves = _rung_moves(rungs)
    r_ctrs = build_centers_from_moves(r_moves, min_seg=3, level="G1",
                                      granularity="G1")
    s6: Dict[str, Any] = {}
    out.append(LevelSeries("走势段", "G1", r_moves, r_ctrs,
                           _move_points(r_moves, "走势段", "G1", s6), s6))
    s7: Dict[str, Any] = {}
    out.append(LevelSeries("走势段中枢", "G1", r_moves, r_ctrs,
                           _center_points(r_moves, r_ctrs, "走势段中枢", "G1", s7), s7))

    # 8) 高一级走势段：低一级走势段 -> 高级别笔 -> 高级别线段
    up_moves = _upper_moves(upper)
    s8: Dict[str, Any] = {}
    out.append(LevelSeries("高一级走势段", "L2", up_moves, [],
                           _move_points(up_moves, "高一级走势段", "L2", s8), s8))
    for s in out:
        s.stats["kind"] = "center" if s.key in ("笔类中枢", "线段中枢", "走势段中枢") else "move"
        s.stats["zero_reason"] = _zero_reason(s)
        s.stats["points"] = len(s.points)
        s.stats["confirmed"] = sum(1 for p in s.points if p["state"] == "CONFIRMED")
        s.stats["candidate"] = sum(1 for p in s.points if p["state"] == "CANDIDATE")
        s.stats["moves"] = len(s.moves)
        s.stats["centers"] = len(s.centers)
    return out
