"""G2 次级别预警流（与 G1 事件流物理隔离，只进 alerts）。

口径（v8.0 §9 / 表4）：
- 父级 = 已存在的 G1 背驰事件；父级窗口 = 事件 C 段起点 lo 到当前逐根 t（批量取末根）；
- 次级别入场 = G2 笔类中枢 open_bar<=t 且 start_bar>=lo 且 end_bar<=t；
- 内部背驰 = 中枢内同向 c笔 vs b笔：r_amp<1、r_slope<1、R<1-EPS；
- force_bar = c 笔末端，confirm_bar=null；一个笔类中枢实例最多一条，先到先发；
- parent_state：t<=parent.force_bar → PRE_WARNING，否则取父级事件状态；
- sampled_state 只记录父级逐根瞬时判据。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List

from .force import EPS
from .levelguard import compare_force
from .model import Structure

Triple = Dict[str, Any]


def _sampled(rows_by_pair: Dict[str, List[Triple]], pair: str, t: int) -> str:
    rows = rows_by_pair.get(pair) or []
    state = "IN_CENTER"
    for r in rows:
        if r["t"] > t:
            break
        state = r["state"]
    return state


def g2_alerts(structure: Structure, chain: Any, events: List[Triple],
              rows: List[Triple], bars: List[Any]) -> List[Triple]:
    if not events or chain is None:
        return []
    n = len(bars)
    rows_by_pair: Dict[str, List[Triple]] = defaultdict(list)
    for r in rows:
        rows_by_pair[r["pair"]].append(r)
    for v in rows_by_pair.values():
        v.sort(key=lambda x: x["t"])

    # parent 名与方向以事件里的为准
    alerts: List[Triple] = []
    seen = set()
    for ev in sorted(events, key=lambda e: e["t"]):
        parent = ev["pair"]
        direction = parent.split("#")[-1]
        lo = int(ev["C"][0])
        parent_force = int(ev["force_bar"])
        # 预警窗口 = 父级逐根行的实际区间（lo 到该 pair 的最后一根），
        # 而不是整份样本末尾；否则会把事件窗口之外的 G2 中枢误算进来。
        wins = rows_by_pair.get(parent) or []
        hi_t = int(wins[-1]["t"]) if wins else n - 1
        for c in chain.g2:
            # P1-6：去重键改为 (parent, center)，同一子结构可被多个父级引用
            key = (parent, c.idx)
            if key in seen:
                continue
            if c.open_bar is None or c.open_bar > hi_t:
                continue
            if c.start_bar < lo or c.end_bar > hi_t:
                continue
            same = [b for b in structure.bis[c.seg_start:c.seg_end + 1]
                    if b.direction == direction]
            if len(same) < 2:
                continue
            tail, base = same[-1], same[-2]
            f = compare_force(tail, base, c, kind="G3_INNER")
            if not (f.r_amp < 1.0 and f.r_slope < 1.0 and f.R < 1.0 - EPS):
                continue
            t = int(tail.end_bar)
            if t < 0 or t >= n:
                continue
            seen.add(key)
            parent_state = "PRE_WARNING" if t <= parent_force else ev["state"]
            band = max(float(c.zg) - float(c.zd), 1e-9)
            if direction == "up":
                c_pen = max(0.0, float(tail.high) - float(c.zg))
                b_pen = max(0.0, float(base.high) - float(c.zg))
            else:
                c_pen = max(0.0, float(c.zd) - float(tail.low))
                b_pen = max(0.0, float(c.zd) - float(base.low))
            alerts.append({
                "t": t, "ts": bars[t].ts,
                "pair": f"G2:C{c.idx}#{direction}",
                "granularity": "G2", "level": None, "state": "ALERT",
                "R": f.R, "force_bar": t, "confirm_bar": None,
                "parent": parent, "parent_state": parent_state,
                "sampled_state": _sampled(rows_by_pair, parent, t),
                "trigger": {"inner_center": c.idx,
                            "c_pen": round(c_pen, 2), "b_pen": round(b_pen, 2),
                            "center_bar": [c.start_bar, c.end_bar],
                            "band": round(band, 4)},
            })
    alerts.sort(key=lambda a: (a["t"], a["pair"]))
    return alerts
