"""v8.0 买卖点命名。

- 一类点只在事件 state == TREND_BC 时命名：up 背驰 -> sell1，down -> buy1；
  price = C 段极值；div_ref 必填；first_class_source=STANDARD_TREND。
- 二类点指向最近一类点，div_ref 必填。
- 三类点：结构源只进 structure_context（div_source=STRUCTURE_ONLY），
  仅当对应中枢派生过已确认 G1 背驰（TREND_BC）才进信号流。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .chain import Chain
from .model import Bar


def first_class(bars: Sequence[Bar], events: Sequence[Dict[str, Any]],
                level: str) -> List[Dict[str, Any]]:
    """一类点：只认 TREND_BC（区间套 CONFIRMED）。"""
    out: List[Dict[str, Any]] = []
    for e in events:
        if e.get("state") != "TREND_BC":
            continue
        direction = str(e["pair"]).rsplit("#", 1)[-1]
        kind = "sell1" if direction == "up" else "buy1"
        lo, hi = int(e["C"][0]), int(e["C"][1])
        if direction == "up":
            price = max(b.h for b in bars[lo:hi + 1])
            edge_txt = "升破"
        else:
            price = min(b.l for b in bars[lo:hi + 1])
            edge_txt = "跌破"
        conf = "HIGH" if e["R"] < 0.9 else "MEDIUM"
        point = {
            "t": e["force_bar"], "ts": e["ts"], "level": level, "kind": kind,
            "price": round(price, 6), "div_ref": e["pair"],
            "first_class_source": "STANDARD_TREND",
            "div_source": "DIVERGENCE", "confidence": conf,
            "falsify": f"R>=1 或 {edge_txt} {round(price, 4)}",
            "nest_R": e.get("nest_R"), "nest_state": e.get("nest_state"),
        }
        if conf != "HIGH":
            point["flags"] = ["BC_WEAK_0_9_1_0"]
        out.append(point)
    return out


def second_class(bars: Sequence[Bar], moves: Sequence[Any],
                 points: List[Dict[str, Any]], level: str) -> List[Dict[str, Any]]:
    """二类点：一类点后首个反向 G2 段不创新（P1-6：用 m1 段，不用单笔）。"""
    out: List[Dict[str, Any]] = []
    firsts = [p for p in points if p["kind"] in ("buy1", "sell1")]
    for p in firsts:
        t0 = p["t"]
        if p["kind"] == "buy1":
            cand = next((m for m in moves if m.start_bar > t0 and m.direction == "down"
                         and m.conf_bar is not None), None)
            if cand is not None and cand.end_px > p["price"]:
                out.append({
                    "t": cand.conf_bar, "ts": bars[cand.conf_bar].ts, "level": level,
                    "kind": "buy2", "price": round(cand.end_px, 6),
                    "div_ref": p["div_ref"], "first_class_source": None,
                    "div_source": "DIVERGENCE", "confidence": "MEDIUM",
                    "falsify": f"跌破 {round(p['price'], 4)}",
                })
        else:
            cand = next((m for m in moves if m.start_bar > t0 and m.direction == "up"
                         and m.conf_bar is not None), None)
            if cand is not None and cand.end_px < p["price"]:
                out.append({
                    "t": cand.conf_bar, "ts": bars[cand.conf_bar].ts, "level": level,
                    "kind": "sell2", "price": round(cand.end_px, 6),
                    "div_ref": p["div_ref"], "first_class_source": None,
                    "div_source": "DIVERGENCE", "confidence": "MEDIUM",
                    "falsify": f"升破 {round(p['price'], 4)}",
                })
    return out


def derived_centers(events: Sequence[Dict[str, Any]], chain: Chain) -> set:
    """由 TREND_BC 事件定位派生过已确认 G1 背驰的 G1 中枢。"""
    ids: set = set()
    for e in events:
        if e.get("state") != "TREND_BC":
            continue
        lo, hi = int(e["C"][0]), int(e["C"][1])
        for c in chain.g1:
            if c.start_bar >= lo and c.end_bar <= hi:
                ids.add(c.idx)
    return ids


def third_class(bars: Sequence[Bar], chain: Chain, derived: set,
                level: str):
    """三类点：结构源 -> context；仅派生过 G1 背驰的中枢进信号流。"""
    signals: List[Dict[str, Any]] = []
    context: List[Dict[str, Any]] = []
    m1 = chain.m1
    for c in chain.g1:
        if c.dep_seg is None or c.dep_seg + 1 >= len(m1):
            continue
        d, r = m1[c.dep_seg], m1[c.dep_seg + 1]
        if r.conf_bar is None:
            continue
        kind: Optional[str] = None
        price: Optional[float] = None
        # P1-6：三类点只要求回抽不重回中枢（r 段），离开段越界仅作上下文。
        if (c.direction == "up" and d.direction == "up"
                and r.direction == "down" and r.low > c.zg):
            kind, price = "buy3", r.low
        elif (c.direction == "down" and d.direction == "down"
              and r.direction == "up" and r.high < c.zd):
            kind, price = "sell3", r.high
        if kind is None:
            continue
        hit = c.idx in derived
        item = {
            "t": r.conf_bar, "ts": bars[r.conf_bar].ts, "level": level,
            "kind": kind, "price": round(price, 6),
            "div_ref": f"{level}:G1:{c.idx}#{d.direction}" if hit else None,
            "first_class_source": None,
            "div_source": "DIVERGENCE" if hit else "STRUCTURE_ONLY",
            "confidence": "MEDIUM" if hit else "LOW",
            "falsify": (f"重回中枢 ZG={round(c.zg, 4)}" if kind == "buy3"
                        else f"重回中枢 ZD={round(c.zd, 4)}"),
            "center_idx": c.idx,
        }
        (signals if hit else context).append(item)
    return signals, context
