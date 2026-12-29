"""PR2 信号层重建（2026-12-29）：按新背驰账本 + 三类点重建 signals[]。

规则：
- 一类点：只由 `kind=TREND` 且 `state=CONFIRMED` 的背驰产生，level 继承背驰 level；
- 二类点：继承一类点 level/方向，锚点为第一次回抽不破一类点的位置，
  `gap >= max(tick, k*ATR)`；无一类点则无二类点；
- 三类点：按新账本中枢的 `third_point` 重新校验（range 口径、`seal_seg_owner`
  允许 owned 引用），逐条给保留/剔除原因；
- 状态机 `CANDIDATE → CONFIRMED → INVALIDATED / EXPIRED`，
  每条记录 `bar / price / born_at / confirmed_at / invalidated_at / expired_at`；
- `emits_signal=False`（A4b/A5 未签）：只做账本与状态，不产生交易指令。

旧 51 条流式信号（`signals.py` 产出）整表归档 `deprecated`，不混入本账本。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .config import ChanConfig
from .types import Bar, Pivot, Segment

ATR_N = 14
GAP_K = 1.0
TICK = 0.01
HORIZON = 480                     # 二/三类点状态机的最大观察窗口（bar）
LEVEL_MACD = {"L3": (12, 26, 9), "L4": (300, 650, 225)}


# ---------------------------------------------------------------- 基础工具
def atr(bars: Sequence[Bar], i: int, n: int = ATR_N) -> float:
    lo = max(1, i - n + 1)
    if i < 1:
        return 0.0
    acc = 0.0
    cnt = 0
    for j in range(lo, i + 1):
        pc = bars[j - 1].close
        acc += max(bars[j].high - bars[j].low, abs(bars[j].high - pc), abs(bars[j].low - pc))
        cnt += 1
    return acc / max(1, cnt)


def _extreme(bars: Sequence[Bar], i0: int, i1: int, want_high: bool):
    lo, hi = min(i0, i1), max(i0, i1)
    hi = min(hi, len(bars) - 1)
    best = None
    for j in range(lo, hi + 1):
        v = bars[j].high if want_high else bars[j].low
        if best is None or (v > best[0] if want_high else v < best[0]):
            best = (v, j)
    return best


def _state(bars: Sequence[Bar], bar: int, up: bool,
           confirm_line: Optional[float], invalid_line: Optional[float]) -> Dict[str, Any]:
    """状态机：越 `confirm_line` 确认、破 `invalid_line` 失效（确认后仍可失效）。

    返回 {state, confirmed_at, invalidated_at, expired_at}；
    state ∈ {CONFIRMED, INVALIDATED, CANDIDATE, EXPIRED}。
    """
    last = len(bars) - 1
    stop = min(last, bar + HORIZON)
    confirmed_at = invalidated_at = None
    for j in range(bar + 1, stop + 1):
        b = bars[j]
        if confirm_line is not None and confirmed_at is None:
            if (b.close > confirm_line) if up else (b.close < confirm_line):
                confirmed_at = j
        if invalid_line is not None and invalidated_at is None:
            if (b.low < invalid_line) if up else (b.high > invalid_line):
                invalidated_at = j
    if invalidated_at is not None:
        state = "INVALIDATED"
    elif confirmed_at is not None:
        state = "CONFIRMED"
    elif stop >= last:
        state = "EXPIRED"
    else:
        state = "CANDIDATE"
    return {"state": state, "confirmed_at": confirmed_at,
            "invalidated_at": invalidated_at,
            "expired_at": stop if state == "EXPIRED" else None}


# ---------------------------------------------------------------- 一类点
def first_class(div: Dict[str, Any], segs: Sequence[Segment],
                bars: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    if div.get("kind") != "TREND" or div.get("state") != "CONFIRMED":
        return None
    up = div["direction"] == "up"                       # 底背驰 → 买点
    i0, i1 = div["c_bars"] if div.get("c_bars") else div["b_bars"]
    ext = _extreme(bars, i0, i1, want_high=not up)
    if ext is None:
        return None
    price, pos = ext
    verdict = int(div.get("verdict_bar", pos))
    born = max(verdict, pos)          # 背驰成立前"一类点"不可观测；born_at 不得早于 position
    need = max(TICK, GAP_K * atr(bars, pos))
    st = _state(bars, born, up, price + need if up else price - need, price)
    return {
        "kind": "buy1" if up else "sell1",
        "class": 1,
        "level": div["level"],
        "direction": "up" if up else "down",
        "price": round(price, 2),
        "bar": pos,
        "position_bar": pos,
        "verdict_bar": verdict,
        "born_at": born,
        "confirmed_at": st["confirmed_at"],
        "invalidated_at": st["invalidated_at"],
        "expired_at": st["expired_at"],
        "state": st["state"],
        "trigger": {"need": round(need, 4), "atr": round(atr(bars, pos), 4)},
        "emits_signal": False,
        "source": {"divergence": {"level": div["level"], "b": div["b"],
                                  "c": div.get("c"), "chain": div["chain"],
                                  "score": div.get("score")}},
    }


# ---------------------------------------------------------------- 二类点
def second_class(sig1: Dict[str, Any], bars: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    """第一次回抽不破一类点的位置；gap >= max(tick, k*ATR)。"""
    up = sig1["direction"] == "up"
    bar = sig1["bar"]
    last = len(bars) - 1
    stop = min(last - 1, bar + HORIZON)
    # 1) 一类点后的第一段推进：找局部高（买点）
    j = bar + 1
    hi_bar = None
    while j <= stop:
        if up:
            if bars[j].high >= bars[j - 1].high and bars[j].high >= bars[j + 1].high:
                hi_bar = j
                break
        else:
            if bars[j].low <= bars[j - 1].low and bars[j].low <= bars[j + 1].low:
                hi_bar = j
                break
        j += 1
    if hi_bar is None:
        return None
    # 2) 回抽段终点（买点看低点，卖点看高点），不破一类点
    k = hi_bar + 1
    ref_bar = None
    while k <= stop:
        if up:
            if bars[k].low <= bars[k - 1].low and bars[k].low <= bars[k + 1].low:
                if bars[k].low > sig1["price"]:
                    ref_bar = k
                    break
        else:
            if bars[k].high >= bars[k - 1].high and bars[k].high >= bars[k + 1].high:
                if bars[k].high < sig1["price"]:
                    ref_bar = k
                    break
        if (bars[k].low < sig1["price"]) if up else (bars[k].high > sig1["price"]):
            return None                              # 破了一类点：无二类点
        k += 1
    if ref_bar is None:
        return None
    price = bars[ref_bar].low if up else bars[ref_bar].high
    gap = abs(price - sig1["price"])
    need = max(TICK, GAP_K * atr(bars, ref_bar))
    if gap < need:
        return None
    parent_conf = sig1.get("confirmed_at")
    born = max(ref_bar, int(sig1["born_at"]),
               int(parent_conf) if parent_conf is not None else 0)
    st = _state(bars, born, up,
                bars[hi_bar].high if up else bars[hi_bar].low, sig1["price"])
    return {
        "kind": "buy2" if up else "sell2",
        "class": 2,
        "level": sig1["level"],
        "direction": sig1["direction"],
        "price": round(price, 2),
        "bar": ref_bar,
        "position_bar": ref_bar,
        "verdict_bar": int(sig1["verdict_bar"]),
        "born_at": born,
        "confirmed_at": st["confirmed_at"],
        "invalidated_at": st["invalidated_at"],
        "expired_at": st["expired_at"],
        "state": st["state"],
        "emits_signal": False,
        "gap": {"value": round(gap, 4), "need": round(need, 4),
                "atr": round(atr(bars, ref_bar), 4), "k": GAP_K, "tick": TICK},
        "source": {"first_class": {"bar": sig1["bar"], "price": sig1["price"]},
                   "swing_high_bar": hi_bar},
    }


# ---------------------------------------------------------------- 三类点
def third_class(pivots: Sequence[Pivot], segs: Sequence[Segment],
                bars: Sequence[Bar]) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    keep: List[Dict[str, Any]] = []
    for p in pivots:
        tp = (p.evidence or {}).get("third_point")
        if not tp:
            continue
        seg_idx = tp.get("seg")
        kind = tp.get("kind")
        up = kind == "buy3"
        row = {"pivot": p.idx + 1, "level": p.level, "kind": kind,
               "seg": seg_idx, "price": tp.get("price"),
               "edge": tp.get("edge") if "edge" in tp else (p.zg if up else p.zd),
               "keep": True, "reason": None}
        if seg_idx is None or not (0 <= seg_idx < len(segs)):
            row.update({"keep": False, "reason": "seal_seg 缺失"})
            rows.append(row)
            continue
        seg = segs[seg_idx]
        ext = _extreme(bars, seg.start.extreme_src, seg.end.extreme_src, want_high=not up)
        row["range_extreme"] = round(ext[0], 2) if ext else None
        if ext is None or abs(ext[0] - float(tp.get("price", 0))) > 1e-6:
            row.update({"keep": False, "reason": "price 与封口段 range 极值不符"})
        elif (seg.direction == "up") == up:
            row.update({"keep": False, "reason": "封口段方向未与离开方向相反"})
        elif not (tp.get("edge") is None or abs(float(tp["edge"]) -
                  (p.zg if up else p.zd)) <= 1e-6):
            row.update({"keep": False, "reason": "edge 与中枢 ZG/ZD 不符"})
        owner = getattr(seg, "owned_by", None)
        row["seal_seg_owner"] = owner
        row["owned_ref_ok"] = True if owner is not None else None
        if row["keep"]:
            price, pos = ext
            edge = p.zg if up else p.zd
            lo_b, hi_b = sorted((seg.start.extreme_src, seg.end.extreme_src))
            verdict = max(lo_b, hi_b)     # 离开段走完才判得出三类点
            born = max(verdict, pos)
            st = _state(bars, born, up, price, edge)
            rec = {
                "kind": kind,
                "class": 3, "level": p.level,
                "direction": "up" if up else "down",
                "price": round(price, 2), "bar": pos,
                "position_bar": pos, "verdict_bar": verdict, "born_at": born,
                "confirmed_at": st["confirmed_at"],
                "invalidated_at": st["invalidated_at"],
                "expired_at": st["expired_at"],
                "state": st["state"],
                "emits_signal": False,
                "seal_seg_owner": owner,
                "source": {"pivot": p.idx + 1, "seal_seg": seg_idx,
                           "edge": p.zg if up else p.zd},
            }
            keep.append(rec)
            row["signal"] = {"kind": rec["kind"], "bar": pos,
                             "price": rec["price"], "state": rec["state"]}
        rows.append(row)
    return {"review": rows, "signals": keep}


# ---------------------------------------------------------------- 时间语义断言
def assert_time_order(signals: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """恒等式：`confirmed_at >= verdict_bar`、`born_at >= position_bar`、
    `confirmed_at >= born_at`；违反即抛错（不许静默）。"""
    bad: List[Dict[str, Any]] = []
    for x in signals:
        pos, vb = x["position_bar"], x["verdict_bar"]
        born, conf = x["born_at"], x.get("confirmed_at")
        if born < pos:
            bad.append({"kind": x["kind"], "bar": x["bar"], "field": "born_at<position_bar",
                        "position_bar": pos, "born_at": born})
        if conf is not None:
            if conf < vb:
                bad.append({"kind": x["kind"], "bar": x["bar"], "field": "confirmed_at<verdict_bar",
                            "verdict_bar": vb, "confirmed_at": conf})
            if conf < born:
                bad.append({"kind": x["kind"], "bar": x["bar"], "field": "confirmed_at<born_at",
                            "born_at": born, "confirmed_at": conf})
    if bad:
        raise ValueError(f"信号时间语义倒挂 {len(bad)} 条: {bad[:3]}")
    return bad


# ---------------------------------------------------------------- 容量断言（G11 同类）
def assert_third_capacity(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """每个中枢最多 1 条三类点信号（封口唯一）。

    同一中枢出现第 2 条即结构错误：抛 `ValueError`，不静默、不自行取舍。
    """
    seen: Dict[int, Dict[str, Any]] = {}
    bad: List[Dict[str, Any]] = []
    for r in rows:
        pid = int(r["source"]["pivot"])
        if pid in seen:
            bad.append({"pivot": pid,
                        "first": {"kind": seen[pid]["kind"], "bar": seen[pid]["bar"]},
                        "dup": {"kind": r["kind"], "bar": r["bar"]},
                        "rule": "每中枢 ≤1 条三类点（封口唯一）"})
        else:
            seen[pid] = r
    if bad:
        raise ValueError(f"三类点容量违规：{len(bad)} 个中枢出现多条信号 {bad[:3]}")
    return bad


# ---------------------------------------------------------------- 主入口
def build_signals(cfg: ChanConfig, divergences: Sequence[Dict[str, Any]],
                  pivots: Sequence[Pivot], segs: Sequence[Segment],
                  bars: Sequence[Bar]) -> Dict[str, Any]:
    first: List[Dict[str, Any]] = []
    for d in divergences:
        s = first_class(d, segs, bars)
        if s is not None:
            first.append(s)
    second: List[Dict[str, Any]] = []
    for s in first:
        s2 = second_class(s, bars)
        if s2 is not None:
            second.append(s2)
    third = third_class(pivots, segs, bars)
    third_capacity_violations = assert_third_capacity(third["signals"])
    signals = sorted(first + second + third["signals"],
                     key=lambda x: (x["bar"], x["class"], x["kind"]))
    time_order_violations = assert_time_order(signals)
    counts = {
        "c1": len(first), "c2": len(second), "c3": len(third["signals"]),
        "buy1": sum(1 for x in signals if x["kind"] == "buy1"),
        "sell1": sum(1 for x in signals if x["kind"] == "sell1"),
        "buy2": sum(1 for x in signals if x["kind"] == "buy2"),
        "sell2": sum(1 for x in signals if x["kind"] == "sell2"),
        "buy3": sum(1 for x in signals if x["kind"] == "buy3"),
        "sell3": sum(1 for x in signals if x["kind"] == "sell3"),
    }
    states: Dict[str, int] = {}
    for x in signals:
        states[x["state"]] = states.get(x["state"], 0) + 1
    return {
        "signals": signals,
        "third_point_review": third["review"],
        "counts": counts,
        "state_distribution": states,
        "funnel": {
            "trend_confirmed": sum(1 for d in divergences
                                   if d.get("kind") == "TREND"
                                   and d.get("state") == "CONFIRMED"),
            "first_class_dropped": sum(1 for d in divergences
                                       if d.get("kind") == "TREND") - len(first),
            "third_total": len(third["review"]),
            "third_kept": len(third["signals"]),
            "third_dropped": len(third["review"]) - len(third["signals"]),
            "time_order_violations": len(time_order_violations),
            "third_capacity_violations": len(third_capacity_violations),
            "third_centers": len({int(x["source"]["pivot"]) for x in third["signals"]}),
        },
        "config_hash": cfg.hash,
    }
