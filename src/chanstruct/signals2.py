"""PR2 信号层重建（S1-R2，2026-12-29）：按新背驰账本 + 三类点重建 signals[]。

规则（S1-R2 裁定）：
- 一类点：只由 `kind=TREND` 且 `state=CONFIRMED` 的背驰产生；
  **上行趋势顶背驰 → S1（一卖）**、**下行趋势底背驰 → B1（一买）**，禁止反号（G21）；
  锚点 = c 段的 `e/ep` 端点（不是 `s/sp`），`anchor_price` 严格等于该端点价；
  `confirmed_at` = 源段 c 段的 `c1`（不是 `e+1`）；
  失效 = 严格越过锚点价（顶背驰看 `high > anchor`），不再用「跌破 b 端」那套买点失效。
- 二类点：继承一类点 level/方向；**删除 ATR 门**，gap 仅作 `diagnostic_only`；
  父一类点已失效（INVALIDATED）时不出二类点。
- 三类点：按新账本中枢的 `third_point` 重算，端点按级别取：
  **L3 = 线段端点、L4 = rung 端点**（G20），混用记 `anchor_not_level_end`；
  L4 回抽 rung 重新进入中枢区间 → `pullback_reentered`，剔除；
  去重键 = `pivot_id`（每中枢 ≤1 条），重复进 `duplicate_third`。
- 四字段（G19，A4b-① 拆两条）：
  a) `position_bar == born_at == struct_verdict_bar`（结构成立 bar：一类点 = `c.e`）；
  b) `confirmed_at == 源段 c1` 且 `born_at <= confirmed_at <= terminal_bar`（状态机终态 bar）；
  游标语义 `< born 不可见 / [born, confirmed) CANDIDATE / [confirmed, terminal) CONFIRMED / >= terminal 终态`。
- `emits_signal=False`（A5 裁定：G18 是必要条件非自动触发，等 T1 复审；不翻开关）：只做账本与状态，不产生交易指令。
- G24（A5 裁定）：三类点/PAN 的失效判定不得读 ATR/tolerance 参数，维持 ε=0 严格比较；
  三类点终态与 `terminal_bar` 必须等于按严格式独立复算的结果。

旧 51 条流式信号（`signals.py` 产出）整表归档 `deprecated`，不混入本账本。
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .config import ChanConfig
from .types import Bar, Pivot, Rung, Segment

TICK = 0.01
HORIZON = 480                     # 失效观察窗口（bar）：从 confirmed_at 起算
MARGINAL_GAP_RATIO = 0.001        # 回抽离中枢边缘 < 0.1% 只标 marginal，不剔除


# ---------------------------------------------------------------- 基础工具
def _resolve(bars: Sequence[Bar], born: int, confirmed_at: int,
             bullish: bool, invalid_line: float) -> Dict[str, Any]:
    """四字段状态机：确认点由源结构给定，失效只在其后扫描。

    - `confirmed_at` 来自源段/源 rung 的 `c1`，不在此处推断；
    - 失效：买点 `low < invalid_line`，卖点 `high > invalid_line`（严格越界）；
    - `terminal_bar` 为终态判定 bar（失效那根；未失效则观察窗末根）。
    """
    if confirmed_at < born:
        raise ValueError(f"confirmed_at({confirmed_at}) < born_at({born})")
    last = len(bars) - 1
    stop = min(last, confirmed_at + HORIZON)
    for j in range(confirmed_at + 1, stop + 1):
        b = bars[j]
        if (b.low < invalid_line) if bullish else (b.high > invalid_line):
            return {"state": "INVALIDATED", "invalidated_at": j,
                    "expired_at": None, "terminal_bar": j}
    return {"state": "CONFIRMED", "invalidated_at": None,
            "expired_at": None, "terminal_bar": stop}


def _finalize(rec: Dict[str, Any], bars: Sequence[Bar], born: int,
              confirmed_at: int, bullish: bool, invalid_line: float) -> Dict[str, Any]:
    """四字段落盘：`position_bar = born_at = struct_verdict_bar`，`terminal_bar` 单独命名。"""
    st = _resolve(bars, born, confirmed_at, bullish, invalid_line)
    rec.update({"position_bar": born, "born_at": born,
                "struct_verdict_bar": born, "confirmed_at": confirmed_at,
                "invalidated_at": st["invalidated_at"], "expired_at": st["expired_at"],
                "terminal_bar": st["terminal_bar"], "state": st["state"]})
    return rec


PENDING_INVALID_REASON = "未确认即失效"


def _finalize_pending(rec: Dict[str, Any], bars: Sequence[Bar], born: int,
                      rung_conf: Optional[int], bullish: bool,
                      zg: float, zd: float) -> Dict[str, Any]:
    """PENDING 到期重判（2027-01-02 发起人裁定，按字面实现）。

    1) 走势段确认前（`j < rung_conf`），只要出现回到中枢的 K 线——三买 `low <= ZD`、
       三卖 `high >= ZG`——即 `INVALIDATED`，`terminal_bar` = 第一根这样的 K 线，
       原因标「未确认即失效」；
    2) 否则走势段在第 X 根确认 → `CONFIRMED`，`confirmed_at = X`，之后交回 A5 严格式
       （`buy3 low < ZG` / `sell3 high > ZD`）继续观察；
    3) 两者都没发生 → 保持 `PENDING`（确认前不产生信号）。

    注：本函数「确认前回中枢」与 A5 已签严格式是两套判据，A5 严格式不动。
    """
    last = len(bars) - 1
    stop = last if rung_conf is None else min(last, int(rung_conf) - 1)
    for j in range(born + 1, stop + 1):
        b = bars[j]
        if (b.low <= zd) if bullish else (b.high >= zg):
            rec.update({"position_bar": born, "born_at": born, "struct_verdict_bar": born,
                        "confirmed_at": None, "invalidated_at": j, "expired_at": None,
                        "terminal_bar": j, "state": "INVALIDATED",
                        "state_reason": PENDING_INVALID_REASON})
            return rec
    if rung_conf is not None:
        # 走势段确认 → CONFIRMED，之后交回 A5 严格式：三买 `low < ZG`、三卖 `high > ZD`。
        rec = _finalize(rec, bars, born, int(rung_conf), bullish,
                        zg if bullish else zd)
        rec["state_reason"] = "走势段确认后转 CONFIRMED/失效（A5 严格式）"
        return rec
    rec.update({"position_bar": born, "born_at": born, "struct_verdict_bar": born,
                "confirmed_at": None, "invalidated_at": None, "expired_at": None,
                "terminal_bar": None, "state": "PENDING",
                "state_reason": "回抽走势段未确认且未回中枢"})
    return rec


# ---------------------------------------------------------------- 一类点
def first_class(div: Dict[str, Any], segs: Sequence[Segment],
                bars: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    """TREND 背驰 → 一类点：顶背驰出 S1、底背驰出 B1；锚点取 c 段 e/ep。"""
    if div.get("kind") != "TREND" or div.get("state") != "CONFIRMED":
        return None
    trend_up = div["direction"] == "up"
    bullish = not trend_up                      # 顶背驰 → 卖点；底背驰 → 买点（G21）
    seg_idx = div.get("c_seg")
    if seg_idx is None or not (0 <= seg_idx < len(segs)):
        return None
    seg = segs[seg_idx]
    if (seg.direction == "up") != trend_up:
        return None                             # c 段方向必须与趋势同向
    end = seg.end                               # c 段 e/ep 端点（不是 s/sp）
    confirmed = seg.confirmed_at
    if confirmed is None:
        return None
    rec = {
        "kind": "buy1" if bullish else "sell1",
        "class": 1,
        "level": div["level"],
        "direction": "up" if bullish else "down",
        "price": round(float(end.price), 2),
        "bar": int(end.extreme_src),
        "emits_signal": False,
        "macd_params": list(div.get("macd_params") or []),
        "source": {
            "divergence": {"level": div["level"], "b": div["b"], "c": div.get("c"),
                           "chain": div["chain"], "score": div.get("score"),
                           "trend_direction": div["direction"]},
            "seg": seg_idx,
            "anchor_endpoint": "e",
            "confirmed_at": int(confirmed),
        },
    }
    return _finalize(rec, bars, int(end.extreme_src), int(confirmed), bullish, float(end.price))


# ---------------------------------------------------------------- 二类点
def second_class(sig1: Dict[str, Any], bars: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    """一类点后的第一次回抽不破一类点。

    - 父一类点已失效 → 不出二类点（`parent_invalidated`）；
    - **不再用 ATR 门槛**：`gap` 只作 `diagnostic_only` 记录，不参与取舍。
    """
    if sig1.get("state") == "INVALIDATED":
        return None                              # 父 S1/B1 已失效：二类点不成立
    bullish = sig1["direction"] == "up"
    bar = sig1["bar"]
    last = len(bars) - 1
    stop = min(last - 1, bar + HORIZON)
    j = bar + 1
    swing = None
    while j <= stop:
        if bullish:
            if bars[j].high >= bars[j - 1].high and bars[j].high >= bars[j + 1].high:
                swing = j
                break
        else:
            if bars[j].low <= bars[j - 1].low and bars[j].low <= bars[j + 1].low:
                swing = j
                break
        j += 1
    if swing is None:
        return None
    k = swing + 1
    ref_bar = None
    while k <= stop:
        if bullish:
            if bars[k].low <= bars[k - 1].low and bars[k].low <= bars[k + 1].low:
                if bars[k].low > sig1["price"]:
                    ref_bar = k
                    break
        else:
            if bars[k].high >= bars[k - 1].high and bars[k].high >= bars[k + 1].high:
                if bars[k].high < sig1["price"]:
                    ref_bar = k
                    break
        if (bars[k].low < sig1["price"]) if bullish else (bars[k].high > sig1["price"]):
            return None                          # 破了一类点：无二类点
        k += 1
    if ref_bar is None:
        return None
    price = bars[ref_bar].low if bullish else bars[ref_bar].high
    gap = abs(price - sig1["price"])
    rec = {
        "kind": "buy2" if bullish else "sell2",
        "class": 2,
        "level": sig1["level"],
        "direction": sig1["direction"],
        "price": round(float(price), 2),
        "bar": ref_bar,
        "emits_signal": False,
        "diagnostic_only": True,
        "gap": {"value": round(gap, 4), "tick": TICK,
                "note": "ATR 门已删除，gap 仅诊断"},
        "source": {"first_class": {"bar": sig1["bar"], "price": sig1["price"]},
                   "swing_bar": swing,
                   "confirmed_at": ref_bar},
    }
    return _finalize(rec, bars, ref_bar, ref_bar, bullish, float(sig1["price"]))


# ---------------------------------------------------------------- 三类点
def _rung_of_seg(rungs: Sequence[Rung], seg_idx: int) -> Optional[Rung]:
    for r in rungs:
        if r.seg_start <= seg_idx <= r.seg_end:
            return r
    return None


def _rung_anchor(rungs: Sequence[Rung], p: Pivot, bullish: bool) -> Dict[str, Any]:
    """L4 三类点：端点必须落在 rung 上（G20）。

    取法：从「包含中枢末段 seg_end 的 rung」起找第一条同离开方向的 rung D，
    其终点越过中枢边界（买三 `> ZG`、卖三 `< ZD`）即离开段；
    回抽 = D+1 条反向 rung，锚点取其终点端点。
    """
    edge = p.zg if bullish else p.zd
    depart_dir = "up" if bullish else "down"
    r0 = _rung_of_seg(rungs, int(p.seg_end))
    if r0 is None:
        return {"keep": False, "reason": "rung_missing"}
    dep = None
    for r in rungs:
        if r.idx < r0.idx or r.direction != depart_dir:
            continue
        if (r.end.price > p.zg) if bullish else (r.end.price < p.zd):
            dep = r
            break
    if dep is None:
        return {"keep": False, "reason": "no_departure_rung"}
    pull = next((r for r in rungs if r.idx == dep.idx + 1), None)
    if pull is None:
        return {"keep": False, "reason": "no_pullback_rung"}
    if pull.direction != ("down" if bullish else "up"):
        return {"keep": False, "reason": "pullback_dir_mismatch"}
    end_price = float(pull.end.price)
    reentered = (end_price <= edge) if bullish else (end_price >= edge)
    gap = (end_price - edge) if bullish else (edge - end_price)
    out = {
        "keep": not reentered,
        "reason": "pullback_reentered" if reentered else None,
        "anchor": {"bar": int(pull.end.extreme_src), "price": end_price},
        "anchor_level": "rung",
        "anchor_is_level_end": True,
        "depart_rung": dep.idx,
        "pullback_rung": pull.idx,
        "pullback_dir": pull.direction,
        "pullback_confirmed_at": pull.confirmed_at,
        "gap": gap,
        "marginal": bool(not reentered and gap / max(edge, 1e-9) < MARGINAL_GAP_RATIO),
    }
    if pull.confirmed_at is None:
        out.update({"keep": False, "reason": "pullback_rung_unconfirmed"})
    return out


def _seg_anchor(segs: Sequence[Segment], p: Pivot, tp: Dict[str, Any],
                bullish: bool) -> Dict[str, Any]:
    """L3 三类点：端点必须落在封口（回抽）线段的端点上（G20）。"""
    seg_idx = tp.get("seg")
    if seg_idx is None or not (0 <= seg_idx < len(segs)):
        return {"keep": False, "reason": "seal_seg 缺失"}
    seg = segs[seg_idx]
    end = seg.end
    want_dir = "down" if bullish else "up"        # 回抽段方向必须与离开方向相反
    out = {
        "keep": True,
        "reason": None,
        "anchor": {"bar": int(end.extreme_src), "price": float(end.price)},
        "anchor_level": "seg",
        "anchor_is_level_end": int(end.extreme_src) in
                               (int(seg.start.extreme_src), int(seg.end.extreme_src)),
        "seal_seg": seg_idx,
        "seal_seg_dir": seg.direction,
        "pullback_confirmed_at": seg.confirmed_at,
        "gap": (float(end.price) - p.zg) if bullish else (p.zd - float(end.price)),
    }
    if seg.direction != want_dir:
        out.update({"keep": False, "reason": "封口段方向未与离开方向相反"})
    elif abs(float(end.price) - float(tp.get("price", 0.0))) > 1e-6:
        out.update({"keep": False, "reason": "price 与封口段端点不符"})
    elif abs(float(tp.get("edge", p.zg if bullish else p.zd)) -
             float(p.zg if bullish else p.zd)) > 1e-6:
        out.update({"keep": False, "reason": "edge 与中枢 ZG/ZD 不符"})
    elif seg.confirmed_at is None:
        out.update({"keep": False, "reason": "seal_seg_unconfirmed"})
    out["marginal"] = bool(out["keep"] and out["gap"] / max(p.zg if bullish else p.zd, 1e-9)
                           < MARGINAL_GAP_RATIO)
    return out


def third_class(pivots: Sequence[Pivot], segs: Sequence[Segment],
                bars: Sequence[Bar], rungs: Sequence[Rung] = ()) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    keep: List[Dict[str, Any]] = []
    for p in pivots:
        tp = (p.evidence or {}).get("third_point")
        if not tp:
            continue
        kind = tp.get("kind")
        bullish = kind == "buy3"
        edge = float(p.zg if bullish else p.zd)
        row: Dict[str, Any] = {"pivot": p.idx + 1, "pivot_id": p.idx + 1,
                               "level": p.level, "kind": kind,
                               "seal_seg": tp.get("seg"), "tp_price": tp.get("price"),
                               "edge": edge, "keep": True, "reason": None}
        if p.level == "L3":
            info = _seg_anchor(segs, p, tp, bullish)
        else:
            info = _rung_anchor(rungs, p, bullish)
        row.update({k: v for k, v in info.items() if k not in ("keep", "reason")})
        row.update({"keep": info["keep"], "reason": info["reason"]})
        if not info["keep"]:
            rows.append(row)
            continue
        anchor = info["anchor"]
        # 确认时点不得早于「回抽次级别走势」的确认 bar：取封口段所在走势段的 confirmed_at
        # 与源段 c1 的较大者；走势段尚未确认 → 该点记 PENDING（不并入 CONFIRMED）。
        conf = int(info["pullback_confirmed_at"])
        seal_idx = info.get("seal_seg", tp.get("seg"))
        pending = False
        rung_conf = None
        if seal_idx is not None:
            for r in rungs:
                if r.seg_start <= seal_idx <= r.seg_end:
                    if r.confirmed_at is None:
                        pending = True
                    else:
                        rung_conf = int(r.confirmed_at)
                        conf = max(conf, rung_conf)
                    break
        rec = {
            "kind": kind,
            "class": 3,
            "level": p.level,
            "direction": "up" if bullish else "down",
            "price": round(anchor["price"], 2),
            "bar": anchor["bar"],
            "emits_signal": False,
            "seal_seg_owner": (p.evidence or {}).get("seal_seg_owner"),
            "source": {"pivot": p.idx + 1, "pivot_id": p.idx + 1,
                       "anchor_level": info["anchor_level"],
                       "anchor_is_level_end": info["anchor_is_level_end"],
                       "seal_seg": info.get("seal_seg", tp.get("seg")),
                       "depart_rung": info.get("depart_rung"),
                       "pullback_rung": info.get("pullback_rung"),
                       "edge": edge,
                       "gap": round(info["gap"], 4),
                       "marginal": info.get("marginal", False),
                       "confirmed_at": None if pending else conf},
        }
        if pending:
            # 回抽走势段尚未确认 → PENDING 到期重判（2027-01-02 裁定）。
            rec = _finalize_pending(rec, bars, int(anchor["bar"]), rung_conf,
                                    bullish, float(p.zg), float(p.zd))
        else:
            rec = _finalize(rec, bars, anchor["bar"], conf, bullish, edge)
        keep.append(rec)
        row["signal"] = {"kind": rec["kind"], "bar": rec["bar"],
                         "price": rec["price"], "state": rec["state"]}
        rows.append(row)
    return {"review": rows, "signals": keep}


# ---------------------------------------------------------------- A4b-②：PAN（tier=4 watch）
PAN_VALID_BARS = 240


def _next_center_bar(pivots: Sequence[Pivot], segs: Sequence[Segment],
                     level: str, after: int) -> Optional[int]:
    """下一同级中枢的起始 bar（用于 valid_bars 提前截断）。"""
    best = None
    for p in pivots:
        if p.level != level:
            continue
        b0 = int(min(segs[int(p.seg_start)].start.extreme_src,
                     segs[int(p.seg_start)].end.extreme_src))
        if b0 > after and (best is None or b0 < best):
            best = b0
    return best


def pan_watch(div: Dict[str, Any], pivots: Sequence[Pivot],
              segs: Sequence[Segment], bars: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    """盘整背驰 → `tier=4 / role=watch` 入账；**永不产生一类点**。

    四字段与四态照走；失效 = 价格回到 C 的 `[zd, zg]` 区间内（严格比较）；
    有效窗 = `min(confirmed+240, 下一同级中枢起始 bar, 末根)`。
    """
    if div.get("kind") != "PAN" or div.get("state") != "CONFIRMED":
        return None
    if div.get("tier") != 4 or div.get("role") != "watch":
        return None
    center = div.get("center") or {}
    zg, zd = center.get("zg"), center.get("zd")
    if zg is None or zd is None:
        return None
    up = div["direction"] == "up"
    b_win = div.get("b_window") or []
    if len(b_win) != 2:
        return None
    src_seg = div.get("b_seg")
    if src_seg is None or not (0 <= src_seg < len(segs)):
        return None
    confirmed = segs[src_seg].confirmed_at
    if confirmed is None:
        return None
    price = float(div["cur_metrics"]["hi" if up else "lo"])
    born = int(b_win[1])
    last = len(bars) - 1
    nxt = _next_center_bar(pivots, segs, div["level"], born)
    stop = min(last, confirmed + PAN_VALID_BARS, (nxt - 1) if nxt else last)
    invalid_at = None
    for j in range(int(confirmed) + 1, stop + 1):
        # 勘误版：同一根 K 的区间必须**同时**越出上下沿（low < zg 且 high > zd）才算进入中枢内部；
        # 只擦碰 zd 或 zg 单侧边界不算失效（严格比较）。
        if bars[j].low < zg and bars[j].high > zd:
            invalid_at = j
            break
    terminal = invalid_at if invalid_at is not None else stop
    rec = {
        "kind": "pan_watch",
        "class": 4,
        "tier": 4,
        "role": "watch",
        "priority_rank": 4,                  # TREND > SECOND > THIRD > PAN（只登记不接线）
        "level": div["level"],
        "direction": "up" if up else "down",
        "price": round(price, 2),
        "bar": born,
        "emits_signal": False,
        "valid_bars": PAN_VALID_BARS,
        "pan_branch_status": "UNVERIFIED",      # K2 分支未经真实样本验证
        "pan_branch_verified": False,
        "macd_params": list(div.get("macd_params") or []),
        "center": {"C": center.get("C"), "zg": round(float(zg), 2),
                   "zd": round(float(zd), 2)},
        "source": {"divergence": {"level": div["level"], "kind": "PAN",
                                  "b": div.get("b"), "a": div.get("a"),
                                  "chain": div.get("chain")},
                   "b_seg": src_seg, "b_window": list(b_win),
                   "confirmed_at": int(confirmed)},
    }
    rec = _finalize(rec, bars, born, int(confirmed), up, float(zg if up else zd))
    rec.update({"state": ("INVALIDATED" if invalid_at is not None else "CONFIRMED"),
                "invalidated_at": invalid_at, "terminal_bar": int(terminal)})
    return rec


def dedupe_pan(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """G22 去重键 = `(level, PAN, b 锚点)`；重复进 `duplicate_pan`。"""
    keep: List[Dict[str, Any]] = []
    dup: List[Dict[str, Any]] = []
    seen: Dict[Any, Dict[str, Any]] = {}
    for r in rows:
        key = (r["level"], "PAN", int(r["bar"]))
        if key in seen:
            dup.append({"pivot_key": list(key), "bar": r["bar"],
                        "first_bar": seen[key]["bar"]})
            continue
        seen[key] = r
        keep.append(r)
    return {"signals": keep, "duplicate_pan": dup}


def assert_pan_ledger(signals: Sequence[Dict[str, Any]],
                      pan_divs: Sequence[Dict[str, Any]],
                      funnel: Dict[str, Any],
                      rejects: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """G22：tier=4 无一类点衍生、emits_signal 仍 false、PAN 漏斗与 div_rejects 双向对账。"""
    bad: List[Dict[str, Any]] = []
    pan_rows = [x for x in signals if x.get("tier") == 4]
    for x in pan_rows:
        if x.get("kind") != "pan_watch":
            bad.append({"rule": "G22", "reason": "tier=4 非 pan_watch", "bar": x.get("bar")})
        if x.get("class") == 1 or x.get("kind") in ("buy1", "sell1"):
            bad.append({"rule": "G22", "reason": "PAN 衍生一类点", "bar": x.get("bar")})
        if x.get("emits_signal") is not False:
            bad.append({"rule": "G22", "reason": "PAN 翻了 emits_signal", "bar": x.get("bar")})
        if x["struct_verdict_bar"] != x["bar"]:
            bad.append({"rule": "G22", "reason": "struct_verdict_bar≠锚点", "bar": x.get("bar")})
        if x.get("pan_branch_status") not in ("UNVERIFIED", "VERIFIED"):
            bad.append({"rule": "G22", "reason": "PAN 缺 K 分支状态", "bar": x.get("bar")})
        if not isinstance(x.get("pan_branch_verified"), bool):
            bad.append({"rule": "G22", "reason": "PAN 缺分支验证位", "bar": x.get("bar")})
    # 一类点不得来自 PAN
    for x in signals:
        if x.get("class") == 1 and (x.get("source") or {}).get("divergence", {}).get("kind") == "PAN":
            bad.append({"rule": "G22", "reason": "一类点源为 PAN", "bar": x.get("bar")})
    # 双向对账：PAN 链数 = 接受数 + 各原因码拒数；且每个 PAN 拒都有原因码
    pan_rej = [r for r in rejects
               if (r.get("kind") or (r.get("c_anchor") or {}).get("kind")) == "PAN"]
    family = {"no_center", "still_in_center", "no_new_extreme", "not_in_chain",
              "force_fail_gate", "macd_undefined", "no_departure_window"}
    for r in pan_rej:
        if not r.get("reason"):
            bad.append({"rule": "G22", "reason": "PAN 拒因缺原因码"})
        elif r["reason"] not in family:
            bad.append({"rule": "G22", "reason": "PAN 拒因不在原因码族",
                        "code": r["reason"]})
    pan_by = dict(funnel.get("pan_by_reason") or {})
    counted: Dict[str, int] = {}
    for r in pan_rej:
        counted[r["reason"]] = counted.get(r["reason"], 0) + 1
    if pan_by != counted:
        bad.append({"rule": "G22", "reason": "pan_by_reason 与 div_rejects 不一致",
                    "funnel": pan_by, "rejects": counted})
    if sum(pan_by.values()) != len(pan_rej):
        bad.append({"rule": "G22", "reason": "PAN 原因码计数 ≠ PAN 拒数",
                    "code_sum": sum(pan_by.values()), "pan_rejects": len(pan_rej)})
    if funnel.get("pan_types", 0) != funnel.get("accepted_pan", 0) + len(pan_rej):
        bad.append({"rule": "G22", "reason": "pan_types ≠ accepted_pan + 拒数",
                    "pan_types": funnel.get("pan_types"),
                    "accepted_pan": funnel.get("accepted_pan"),
                    "rejects": len(pan_rej)})
    if funnel.get("accepted_pan", 0) != len(pan_divs):
        bad.append({"rule": "G22", "reason": "accepted_pan ≠ PAN 账本条数",
                    "accepted_pan": funnel.get("accepted_pan"),
                    "divs": len(pan_divs)})
    if len(pan_rows) != len(pan_divs):
        bad.append({"rule": "G22", "reason": "tier=4 行数 ≠ 接受 PAN 数",
                    "rows": len(pan_rows), "divs": len(pan_divs)})
    if bad:
        raise ValueError(f"G22 PAN 账本违规 {len(bad)} 条: {bad[:3]}")
    return bad


# ---------------------------------------------------------------- G19 四字段（两条断言）
def assert_four_fields(signals: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """G19 拆两条（A4b-①）：

    - G19-a：`position_bar == born_at == struct_verdict_bar`（结构成立 bar）；
    - G19-b：`confirmed_at == 源段 c1` 且 `born_at <= confirmed_at <= terminal_bar`（终态 bar）。

    违反即抛错（不许静默）。`struct_verdict_bar` 与 `terminal_bar` 命名分立，
    前者是结构判定点，后者是状态机终态点。
    """
    bad_a: List[Dict[str, Any]] = []
    bad_b: List[Dict[str, Any]] = []
    for x in signals:
        pos, born = x["position_bar"], x["born_at"]
        svb, term = x.get("struct_verdict_bar"), x.get("terminal_bar")
        conf = x.get("confirmed_at")
        src_conf = (x.get("source") or {}).get("confirmed_at")
        if not (pos == born == svb):
            bad_a.append({"kind": x["kind"], "bar": x["bar"], "rule": "G19-a",
                          "field": "position_bar==born_at==struct_verdict_bar",
                          "position_bar": pos, "born_at": born,
                          "struct_verdict_bar": svb})
        if (conf is None and x.get("state") == "INVALIDATED"
                and x.get("state_reason") == PENDING_INVALID_REASON):
            # 2027-01-02 裁定：确认前回中枢 → INVALIDATED，confirmed_at 允许为空，
            # 但源段 c1 也必须为空（PENDING 分支写入）且 terminal 不早于 born。
            if src_conf is not None or term is None or term < born:
                bad_b.append({"kind": x["kind"], "bar": x["bar"], "rule": "G19-b",
                              "field": "未确认即失效：src_conf 应为空且 terminal>=born",
                              "confirmed_at": conf, "source_confirmed_at": src_conf,
                              "terminal_bar": term})
            continue
        if conf is None or src_conf is None or conf != src_conf:
            if x.get("state") != "PENDING":
                bad_b.append({"kind": x["kind"], "bar": x["bar"], "rule": "G19-b",
                              "field": "confirmed_at!=源段 c1", "confirmed_at": conf,
                              "source_confirmed_at": src_conf})
        if x.get("state") == "PENDING":
            # P47/P28 型：回抽走势段未确认 → 四字段只填定位三项，确认/终态留空
            if conf is not None or term is not None:
                bad_b.append({"kind": x["kind"], "bar": x["bar"], "rule": "G19-b",
                              "field": "PENDING 必须 confirmed_at/terminal_bar 为空",
                              "confirmed_at": conf, "terminal_bar": term})
            continue
        if conf is None or term is None or not (born <= conf <= term):
            bad_b.append({"kind": x["kind"], "bar": x["bar"], "rule": "G19-b",
                          "field": "born<=confirmed<=terminal_bar", "born_at": born,
                          "confirmed_at": conf, "terminal_bar": term})
    if bad_a or bad_b:
        raise ValueError(f"G19 违规 a={len(bad_a)} b={len(bad_b)}: "
                         f"{(bad_a + bad_b)[:3]}")
    return {"g19a": bad_a, "g19b": bad_b}


# ---------------------------------------------------------------- G20 一枢一点 + 级别端点
def assert_third_level_anchor(rows: Sequence[Dict[str, Any]],
                              pivots_with_seal: int) -> List[Dict[str, Any]]:
    """G20：三类点锚点必须落在自身级别的端点上（L3=线段、L4=rung），
    且每中枢 ≤1 条、总数 ≤ 有封口的中枢数；违反即抛错。"""
    bad: List[Dict[str, Any]] = []
    seen: Dict[int, Dict[str, Any]] = {}
    for r in rows:
        pid = int(r["source"]["pivot_id"])
        if not r["source"].get("anchor_is_level_end"):
            bad.append({"rule": "G20", "reason": "anchor_not_level_end",
                        "pivot": pid, "level": r["level"], "bar": r["bar"]})
        if pid in seen:
            bad.append({"rule": "G20", "reason": "每中枢 ≤1 条三类点",
                        "pivot": pid, "first": seen[pid]["bar"], "dup": r["bar"]})
        else:
            seen[pid] = r
    if len(rows) > pivots_with_seal:
        bad.append({"rule": "G20", "reason": "third_points > pivots_with_seal",
                    "third": len(rows), "pivots_with_seal": pivots_with_seal})
    if bad:
        raise ValueError(f"G20 三类点端点/容量违规 {len(bad)} 条: {bad[:3]}")
    return bad


# ---------------------------------------------------------------- G21 方向
def assert_direction(signals: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """G21：上行趋势顶背驰只出 S1、下行趋势底背驰只出 B1，禁止反号。"""
    bad: List[Dict[str, Any]] = []
    for x in signals:
        if x["class"] != 1:
            continue
        trend_dir = (x.get("source") or {}).get("divergence", {}).get("trend_direction")
        want = "sell1" if trend_dir == "up" else "buy1"
        if x["kind"] != want:
            bad.append({"rule": "G21", "reason": "一类点方向反号",
                        "trend_direction": trend_dir, "kind": x["kind"],
                        "want": want, "bar": x["bar"]})
        if x["kind"] == "buy1" and trend_dir == "up":
            bad.append({"rule": "G21", "reason": "buy_born_on_up_trend", "bar": x["bar"]})
        if x["kind"] == "sell1" and trend_dir == "down":
            bad.append({"rule": "G21", "reason": "sell_born_on_down_trend", "bar": x["bar"]})
    if bad:
        raise ValueError(f"G21 方向违规 {len(bad)} 条: {bad[:3]}")
    return bad


# ---------------------------------------------------------------- G24 失效判定不读容差
# A5 裁定（2026-12-29，A5_SIGNED）：三类点/PAN 的 INVALIDATED 维持 ε=0 严格比较，
# 不引入 ATR / 百分比容差带；0.05×ATR14 只在回测报告里登记为「最大安全上界」。
STRICT_ONLY_FUNCS = ("_resolve", "third_class", "pan_watch")
_TOLERANCE_PAT = ("atr", "tolerance")


def _identifiers(node: ast.AST):
    """收集函数体内出现的标识符：变量名 / 属性名 / 形参名 / 关键字名。"""
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            yield n.id
        elif isinstance(n, ast.Attribute):
            yield n.attr
        elif isinstance(n, ast.arg):
            yield n.arg
        elif isinstance(n, ast.keyword) and n.arg:
            yield n.arg


def assert_strict_invalidation(signals: Sequence[Dict[str, Any]],
                               bars: Optional[Sequence[Bar]] = None,
                               source_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """G24：失效判定不得读 ATR/tolerance 参数，且三类点终态须由 ε=0 严格式复算一致。

    1) 静态：`_resolve` / `third_class` / `pan_watch` 的源码标识符集合中
       不得出现 `atr*` 或 `tolerance`（AST 扫描，不看注释/字符串）；
    2) 运行时：每条三类点的 `state` / `terminal_bar` 必须等于按
       买点 `low < edge`、卖点 `high > edge` 严格式独立复算的结果。
    违反即抛错（不许静默）。
    """
    path = Path(source_path or __file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad: List[Dict[str, Any]] = []
    seen_fn = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name not in STRICT_ONLY_FUNCS:
            continue
        seen_fn.add(node.name)
        hits = sorted({i for i in _identifiers(node)
                       if any(p in i.lower() for p in _TOLERANCE_PAT)})
        if hits:
            bad.append({"rule": "G24", "reason": "失效判定读了容差参数",
                        "func": node.name, "idents": hits})
    for name in STRICT_ONLY_FUNCS:
        if name not in seen_fn:
            bad.append({"rule": "G24", "reason": "待扫函数缺失", "func": name})
    if bars is not None:
        last = len(bars) - 1
        for x in signals:
            if x.get("class") != 3 or x.get("state") == "PENDING":
                continue
            if (x.get("state") == "INVALIDATED"
                    and x.get("state_reason") == PENDING_INVALID_REASON):
                # 2027-01-02 裁定：确认前回中枢失效，走的是 ZD/ZG 宽松式，
                # 不在 A5 严格式（确认后 edge 越界）复算范围内。
                continue
            bullish = x["kind"] == "buy3"
            edge = float(x["source"]["edge"])
            conf = int(x["confirmed_at"])
            stop = min(last, conf + HORIZON)
            hit = None
            for j in range(conf + 1, stop + 1):
                if (bars[j].low < edge) if bullish else (bars[j].high > edge):
                    hit = j
                    break
            want_state = "INVALIDATED" if hit is not None else "CONFIRMED"
            want_term = hit if hit is not None else stop
            if x.get("state") != want_state or x.get("terminal_bar") != want_term:
                bad.append({"rule": "G24", "reason": "三类点终态非严格式复算结果",
                            "pivot": x["source"]["pivot_id"], "bar": x["bar"],
                            "state": x.get("state"), "want_state": want_state,
                            "terminal_bar": x.get("terminal_bar"), "want_terminal": want_term})
    if bad:
        raise ValueError(f"G24 失效判定违规 {len(bad)} 条: {bad[:3]}")
    return bad


# ---------------------------------------------------------------- 三类点去重（pivot_id）
def dedupe_third(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """去重键 = `pivot_id`：每中枢只留第一条，其余进 `duplicate_third`。"""
    seen: Dict[int, Dict[str, Any]] = {}
    keep: List[Dict[str, Any]] = []
    dup: List[Dict[str, Any]] = []
    for r in rows:
        pid = int(r["source"]["pivot_id"])
        if pid in seen:
            dup.append({"pivot_id": pid, "kept_bar": seen[pid]["bar"], "dup_bar": r["bar"]})
        else:
            seen[pid] = r
            keep.append(r)
    return {"signals": keep, "duplicate_third": dup}


# ---------------------------------------------------------------- 主入口
def build_signals(cfg: ChanConfig, divergences: Sequence[Dict[str, Any]],
                  pivots: Sequence[Pivot], segs: Sequence[Segment],
                  bars: Sequence[Bar], rungs: Sequence[Rung] = (),
                  div_report: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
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
    third = third_class(pivots, segs, bars, rungs)
    deduped = dedupe_third(third["signals"])
    # A4b-②：PAN → tier=4 watch（永不产生一类点；不翻 emits_signal）
    pan_rows = [r for r in (pan_watch(d, pivots, segs, bars) for d in divergences) if r]
    pan_dd = dedupe_pan(pan_rows)
    pan_divs = [d for d in divergences if d.get("kind") == "PAN"]
    pivots_with_seal = sum(1 for p in pivots if (p.evidence or {}).get("third_point"))
    anchor_violations = assert_third_level_anchor(deduped["signals"], pivots_with_seal)
    signals = sorted(first + second + deduped["signals"] + pan_dd["signals"],
                     key=lambda x: (x["bar"], x["class"], x["kind"]))
    four_violations = assert_four_fields(signals)
    direction_violations = assert_direction(signals)
    _funnel = (div_report or {}).get("funnel") or {}
    _rejects = (div_report or {}).get("rejects") or []
    pan_violations = assert_pan_ledger(signals, pan_divs, _funnel, _rejects)
    # G24（A5 裁定）：三类/PAN 失效判定不读 ATR/tolerance，且三类点终态由严格式复算一致。
    strict_violations = assert_strict_invalidation(signals, bars)
    counts = {
        "c1": len(first), "c2": len(second), "c3": len(deduped["signals"]),
        "c4": len(pan_dd["signals"]), "pan": len(pan_dd["signals"]),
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
        "third_point_rejects": [r for r in third["review"] if not r["keep"]],
        "duplicate_third": deduped["duplicate_third"],
        "duplicate_pan": pan_dd["duplicate_pan"],
        "pan_rows": pan_dd["signals"],
        "counts": counts,
        "state_distribution": states,
        "funnel": {
            "trend_confirmed": sum(1 for d in divergences
                                   if d.get("kind") == "TREND"
                                   and d.get("state") == "CONFIRMED"),
            "first_class_dropped": sum(1 for d in divergences
                                       if d.get("kind") == "TREND") - len(first),
            "third_total": len(third["review"]),
            "third_kept": len(deduped["signals"]),
            "third_dropped": len(third["review"]) - len(deduped["signals"]),
            "third_l3": sum(1 for x in deduped["signals"] if x["level"] == "L3"),
            "third_l4": sum(1 for x in deduped["signals"] if x["level"] == "L4"),
            "third_centers": len({int(x["source"]["pivot_id"])
                                  for x in deduped["signals"]}),
            "pivots_with_seal": pivots_with_seal,
            "duplicate_third": len(deduped["duplicate_third"]),
            "four_field_violations": len(four_violations["g19a"]) + len(four_violations["g19b"]),
            "anchor_not_level_end": sum(1 for r in third["review"]
                                        if r.get("anchor_is_level_end") is False),
            "direction_violations": len(direction_violations),
            "g19": len(four_violations["g19a"]) + len(four_violations["g19b"]),
            "g19a": len(four_violations["g19a"]),
            "g19b": len(four_violations["g19b"]),
            "g20": len(anchor_violations),
            "g21": len(direction_violations),
            "g22": len(pan_violations),
            "g24": len(strict_violations),
            "pan_types": _funnel.get("pan_types", 0),
            "accepted_pan": _funnel.get("accepted_pan", 0),
            "pan_by_reason": dict(_funnel.get("pan_by_reason") or {}),
            "pan_rows": len(pan_dd["signals"]),
            "pan_branch_status": "UNVERIFIED",
            "pan_branch_verified": False,
            "duplicate_pan": len(pan_dd["duplicate_pan"]),
            "buy_born_on_up_trend": sum(
                1 for x in signals
                if (x.get("source") or {}).get("divergence", {}).get("trend_direction") == "up"
                and x["kind"] == "buy1"),
            "sell_born_on_down_trend": sum(
                1 for x in signals
                if (x.get("source") or {}).get("divergence", {}).get("trend_direction") == "down"
                and x["kind"] == "sell1"),
        },
        "config_hash": cfg.hash,
    }
