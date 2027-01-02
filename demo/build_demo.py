"""PR4 单页 Demo：新账本（中枢/走势类型/背驰/信号）+ stateAt 回放。

数据来源（唯一）：chanstruct ChanEngine.rebuild 快照，不再引用 divergence_v9。
- 结构：笔 / 线段 / 走势段 / 中枢（L3+L4）
- 走势类型：趋势 10 + 盘整 9（R-TREND/R-TURN）
- 背驰：A3+A4a+A6 新账本（1 条 TREND，含五门与 macd_params）
- 信号：一类 1（S1 顶背驰→一卖，INVALIDATED @8931）+ 二类 0 + 三类 19（17 L3 + 2 L4）

回放语义：`stateAt(cursor)` 只返回 cursor 时点已存在的对象及其当时状态，
依据 born_at / confirmed_at / invalidated_at / expired_at；未完成段显示
bars = cursor - s + 1；页面数字与 JSON 由 selfcheck 断言对齐。

产物：
    out/pr4/chanops_pr4.html
    out/pr4/demo_data.json
    out/pr4/manifest.json

用法：
    python3 demo/build_demo.py --csv _work/sh000001_1m.csv
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chanstruct.config import ChanConfig  # noqa: E402
from chanstruct.engine import ChanEngine  # noqa: E402
from chanstruct.feed import CsvBarFeed  # noqa: E402

TPL = ROOT / "demo" / "template.html"
OUT_DIR = ROOT / "out" / "pr4"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT),
                             capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except Exception:
        return "unknown"


# ---------------------------------------------------------------- stateAt（Python 侧，供自查）
def sig_state_at(x: Dict[str, Any], cursor: int) -> Optional[str]:
    if cursor < x["born_at"]:
        return None
    events = [(x["born_at"], "CANDIDATE")]
    if x.get("confirmed_at") is not None:
        events.append((x["confirmed_at"], "CONFIRMED"))
    if x.get("invalidated_at") is not None:
        events.append((x["invalidated_at"], "INVALIDATED"))
    if x.get("expired_at") is not None:
        events.append((x["expired_at"], "EXPIRED"))
    events.sort(key=lambda e: e[0])
    st = "CANDIDATE"
    for bar, lab in events:
        if bar <= cursor:
            st = lab
    if x.get("state") == "PENDING":
        st = "PENDING"
    # 2027-01-02：未确认即失效的点在失效前同样显示 PENDING
    if (x.get("confirmed_at") is None and cursor >= int(x.get("born_at") or 0)
            and (x.get("invalidated_at") is None or cursor < int(x["invalidated_at"]))):
        st = "PENDING"
    return st


def layer_state_at(o: Dict[str, Any], cursor: int) -> Optional[str]:
    if o["s"] > cursor:
        return None
    if o["e"] > cursor:
        return "FORMING"
    if o["c"] is not None and o["c"] <= cursor:
        return "CONFIRMED"
    return "UNCONFIRMED"


def pivot_state_at(p: Dict[str, Any], cursor: int) -> Optional[str]:
    if p["b"] is None or p["b"] > cursor:
        return None
    if p["state"] == "closed" and p["c"] is not None and p["c"] <= cursor:
        return "CLOSED"
    return "FORMING"


def state_at(cursor: int, layers: Dict[str, List[Dict[str, Any]]],
             pivots: List[Dict[str, Any]],
             signals: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for name in ("bi", "seg", "rung"):
        vis = [o for o in layers[name] if layer_state_at(o, cursor) is not None]
        out[name] = {
            "visible": len(vis),
            "confirmed": sum(1 for o in vis if layer_state_at(o, cursor) == "CONFIRMED"),
            "forming": sum(1 for o in vis if layer_state_at(o, cursor) == "FORMING"),
            "unconfirmed": sum(1 for o in vis if layer_state_at(o, cursor) == "UNCONFIRMED"),
        }
    pv = [p for p in pivots if pivot_state_at(p, cursor) is not None]
    out["pivot"] = {"visible": len(pv),
                    "closed": sum(1 for p in pv if pivot_state_at(p, cursor) == "CLOSED"),
                    "forming": sum(1 for p in pv if pivot_state_at(p, cursor) == "FORMING")}
    sg = [x for x in signals if sig_state_at(x, cursor) is not None]
    dist: Dict[str, int] = {"CANDIDATE": 0, "CONFIRMED": 0, "INVALIDATED": 0,
                            "EXPIRED": 0, "PENDING": 0}
    for x in sg:
        dist[sig_state_at(x, cursor)] += 1
    out["signal"] = {"visible": len(sg), **dist}
    return out


# ---------------------------------------------------------------- 主流程
def main() -> None:
    ap = argparse.ArgumentParser(description="PR4 单页 Demo（新账本 + stateAt）")
    ap.add_argument("--csv", default=str(ROOT / "_work" / "sh000001_1m.csv"))
    ap.add_argument("--symbol", default="sh000001")
    ap.add_argument("--name", default="上证指数")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--start", default="2025-10-30 09:37")
    ap.add_argument("--end", default="2025-11-14 10:37")
    args = ap.parse_args()

    csv_path = Path(args.csv).resolve()
    if not csv_path.exists():
        raise SystemExit(f"找不到 CSV：{csv_path}")

    bars = list(CsvBarFeed(str(csv_path)))
    cfg = ChanConfig()
    eng = ChanEngine(cfg, symbol=args.symbol)
    eng.rebuild(bars)
    snap = eng.snapshot().to_dict()

    bis = snap["bis"]
    segs = snap["segments"]
    rungs = snap["rungs"]
    pivots_raw = snap["pivots"]
    trends = snap["trends"]
    divs = snap["divergences"]
    signals = snap["signals"]

    stamps = [b.dt.strftime("%Y-%m-%d %H:%M") for b in bars]
    times = [b.dt.strftime("%H:%M") for b in bars]
    day_list = sorted({b.dt.date().isoformat() for b in bars})

    def bar_of(x: Any, key: str) -> int:
        v = x.get(key)
        if isinstance(v, dict):
            return int(v["extreme_src"])
        return int(v) if v is not None else -1

    # ---------------- 图层（1m 下标 + 回放字段） ----------------
    bi_layer = [{"i": b["idx"] + 1, "dir": b["direction"],
                 "s": bar_of(b, "start"), "e": bar_of(b, "end"),
                 "sp": round(float(b["start"]["price"]), 2),
                 "ep": round(float(b["end"]["price"]), 2),
                 "b": int(b["born_at"]) if b.get("born_at") is not None else bar_of(b, "start"),
                 "c": b.get("confirmed_at"), "tent": bool(b.get("tentative"))}
                for b in bis]
    seg_layer = [{"i": s["idx"] + 1, "dir": s["direction"], "lv": s.get("level"),
                  "s": bar_of(s, "start"), "e": bar_of(s, "end"),
                  "sp": round(float(s["start"]["price"]), 2),
                  "ep": round(float(s["end"]["price"]), 2),
                  "b": int(s["born_at"]) if s.get("born_at") is not None else bar_of(s, "start"),
                  "c": s.get("confirmed_at"), "tent": bool(s.get("tentative")),
                  "own": s.get("owned_by")} for s in segs]
    rung_layer = [{"i": r["idx"], "dir": r["direction"], "lv": r.get("level"),
                   "s": bar_of(r, "start"), "e": bar_of(r, "end"),
                   "sp": round(float(r["start"]["price"]), 2),
                   "ep": round(float(r["end"]["price"]), 2),
                   "b": int(r["born_at"]) if r.get("born_at") is not None else bar_of(r, "start"),
                   "c": r.get("confirmed_at"), "tent": bool(r.get("tentative")),
                   "cc": r.get("center_count"), "bd": r.get("boundary"),
                   "sub": r.get("sub_of_center")} for r in rungs]

    # ---------------- 中枢（含三类点状态；被剔除的三类点标 REJECTED） ----------------
    third_state: Dict[int, Dict[str, Any]] = {}
    for x in signals:
        if x["class"] != 3:
            continue
        pid = x["source"]["pivot_id"]
        third_state[pid] = {"state": x["state"], "bar": x["bar"], "price": x["price"],
                            "kind": x["kind"], "confirmed_at": x["confirmed_at"],
                            "invalidated_at": x["invalidated_at"],
                            "struct_verdict_bar": x["struct_verdict_bar"],
                            "terminal_bar": x["terminal_bar"],
                            "anchor_level": x["source"].get("anchor_level"),
                            "gap": x["source"].get("gap"),
                            "marginal": x["source"].get("marginal"),
                            "pullback_rung": x["source"].get("pullback_rung"),
                            "seal_owner": x.get("seal_seg_owner")}
    reject_state: Dict[int, Dict[str, Any]] = {}
    for r in snap["signals_report"]["third_point_rejects"]:
        reject_state[int(r["pivot"])] = r

    pivot_list: List[Dict[str, Any]] = []
    for p in pivots_raw:
        a, b = int(p["seg_start"]), min(int(p["seg_end"]), len(segs) - 1)
        tp = p["evidence"].get("third_point") or {}
        pid = p["idx"] + 1                    # 信号侧 source.pivot 是 1-based 展示 id
        st = third_state.get(pid)
        rj = reject_state.get(pid)
        pivot_list.append({
            "i": pid, "lv": p["level"], "up": bool(p.get("level_up")),
            "dir": p["direction"],
            "zg": round(p["zg"], 2), "zd": round(p["zd"], 2),
            "gg": round(p["gg"], 2), "dd": round(p["dd"], 2),
            "s": a, "e": b,
            "sb": bar_of(segs[a], "start"),
            "eb": bar_of(segs[b], "end"),
            "b": int(p["born_at"]) if p.get("born_at") is not None else None,
            "c": p.get("confirmed_at"), "sc": int(p.get("seg_count") or 0),
            "spans": list(p.get("spans_rungs") or []),
            "sub": p.get("sub_of_center"),
            "state": p.get("state"),
            "enter": p.get("enter_seg"), "leave": p.get("leave_seg"),
            "third": ({"kind": tp.get("kind"),
                       "price": round(float(tp["price"]), 2),
                       "src": tp.get("src"), "seg": tp.get("seg"),
                       "rejected": rj is not None,
                       "reason": (rj or {}).get("reason"),
                       "anchor": (st or {}).get("price", round(float(tp["price"]), 2)),
                       "bar": (st or {}).get("bar", tp.get("src")),
                       "anchor_level": (st or {}).get("anchor_level"),
                       "gap": (st or {}).get("gap"),
                       "marginal": (st or {}).get("marginal"),
                       "pullback_rung": (st or {}).get("pullback_rung"),
                       "state": (st or {}).get("state"),
                       "confirmed_at": (st or {}).get("confirmed_at"),
                       "invalidated_at": (st or {}).get("invalidated_at")}
                      if tp else None),
        })

    # ---------------- 走势类型 / 背驰 / 信号 ----------------
    trend_rows = [{"i": t["idx"], "kind": t["kind"], "lv": t["level"], "dir": t["direction"],
                   "pivots": [x + 1 for x in t["pivots"]],
                   "sb": bar_of(t, "start"), "eb": bar_of(t, "end"),
                   "b": t.get("born_at"), "c": t.get("confirmed_at"),
                   "tent": bool(t.get("tentative")),
                   "spans": t.get("evidence", {}).get("seg_spans"),
                   "closed_by_turn": t.get("evidence", {}).get("closed_by_turn")}
                  for t in trends]

    div_rows = []
    for d in divs:
        div_rows.append({k: d.get(k) for k in
                         ("level", "kind", "role", "emits_signal", "direction", "chain",
                          "pivots", "pivot_ids", "b", "b_unit", "b_source", "b_dir",
                          "b_core_pos", "b_gap", "gap_seg", "gap_dir", "enter_seg",
                          "enter_dir", "b_owned_by", "score", "threshold", "state",
                          "new_extreme", "force", "macd_params", "cur_metrics",
                          "ref_metrics", "b_bars", "c_bars", "c", "c_source",
                          "position_bar", "verdict_bar", "rule",
                          "b_window", "c_window", "window_trim")})

    sig_rows = [{"kind": x["kind"], "cls": x["class"], "lv": x["level"],
                 "pivot": (x.get("source") or {}).get("pivot_id"),
                 "dir": x["direction"], "price": round(float(x["price"]), 2),
                 "bar": x["bar"], "position_bar": x["position_bar"],
                 "struct_verdict_bar": x["struct_verdict_bar"],
                 "terminal_bar": x["terminal_bar"],
                 "born_at": x["born_at"], "confirmed_at": x.get("confirmed_at"),
                 "invalidated_at": x.get("invalidated_at"), "expired_at": x.get("expired_at"),
                 "state": x["state"], "emit": bool(x.get("emits_signal")),
                 "macd_params": x.get("macd_params"),
                 "diagnostic_only": x.get("diagnostic_only"),
                 "pan_branch_status": x.get("pan_branch_status"),
                 "pan_branch_verified": x.get("pan_branch_verified"),
                 "gap": x.get("gap"),
                 "src": x.get("source"), "seal_owner": x.get("seal_seg_owner")}
                for x in signals]
    signal_rejects = list(snap["signals_report"]["third_point_rejects"])
    funnel = snap["signals_report"]["funnel"]
    pan_rows = [x for x in sig_rows if x["cls"] == 4]
    pan_by_reason = dict(funnel.get("pan_by_reason") or {})

    # ---------------- 逐段明细（全量 204） ----------------
    seg_rows = [{
        "n": s["idx"] + 1, "dir": s["direction"], "lv": s.get("level"),
        "sb": bar_of(s, "start"), "st": stamps[bar_of(s, "start")],
        "sp": round(float(s["start"]["price"]), 2),
        "eb": bar_of(s, "end"), "et": stamps[bar_of(s, "end")],
        "ep": round(float(s["end"]["price"]), 2),
        "nb": int(s.get("bi_count") or 0), "tent": bool(s.get("tentative")),
        "own": s.get("owned_by"), "c": s.get("confirmed_at"),
    } for s in segs]

    i0 = next((i for i, x in enumerate(stamps) if x >= args.start), 0)
    i1 = next((i for i in range(len(stamps) - 1, -1, -1) if stamps[i] <= args.end), len(bars) - 1)
    win_rows = [r for r in seg_rows if i0 <= r["sb"] <= i1]

    # ---------------- 结构哈希（沿用 PR1/1B 的定义，保证横向可比） ----------------
    def _raw(x: Any) -> Dict[str, Any]:
        return {"s1": int(x["start"]["extreme_src"]), "e1": int(x["end"]["extreme_src"]),
                "sp": float(x["start"]["price"]), "ep": float(x["end"]["price"])}

    canon_layers = {
        "bi": [{"i": b["idx"] + 1, "dir": b["direction"], **_raw(b),
                "c1": b.get("confirmed_at"), "tent": bool(b.get("tentative"))} for b in bis],
        "seg": [{"i": x["idx"] + 1, "dir": x["direction"], **_raw(x),
                 "c1": x.get("confirmed_at"), "tent": bool(x.get("tentative"))} for x in segs],
        "rung": [{"i": r["idx"], "dir": r["direction"], **_raw(r),
                  "c1": r.get("confirmed_at"), "tent": bool(r.get("tentative")),
                  "sub_of_center": r.get("sub_of_center"),
                  "center_count": r.get("center_count"), "boundary": r.get("boundary"),
                  "centerless_reason": r.get("centerless_reason")} for r in rungs],
    }
    canon_pivots = []
    for p in pivots_raw:
        a, b = int(p["seg_start"]), min(int(p["seg_end"]), len(segs) - 1)
        tp = p["evidence"].get("third_point") or {}
        canon_pivots.append({
            "i": p["idx"] + 1, "dir": p["direction"],
            "s1": int(segs[a]["start"]["extreme_src"]), "e1": int(segs[b]["end"]["extreme_src"]),
            "zg": round(p["zg"], 2), "zd": round(p["zd"], 2),
            "gg": round(p["gg"], 2), "dd": round(p["dd"], 2),
            "closed": p.get("leave_seg") is not None,
            "c1": p["confirmed_at"] if p.get("confirmed_at") is not None else p["born_at"],
            "level": p["level"], "seg_count": p["seg_count"], "level_up": p["level_up"],
            "upgraded_from": p.get("upgraded_from"),
            "spans_rungs": list(p.get("spans_rungs") or []),
            "sub_of_center": p.get("sub_of_center"),
            "price_basis": p["evidence"].get("price_basis"),
            "third": ({"kind": tp.get("kind"), "price": round(float(tp["price"]), 2),
                       "src": tp.get("src")} if tp else None)})
    structure_hash = hashlib.sha256(json.dumps(
        {"layers": canon_layers, "pivots": canon_pivots,
         "counts": {"bis": len(bis), "segs": len(segs),
                    "rungs": len(rungs), "pivots": len(canon_pivots)}},
        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    # ---------------- 自查（页面数字必须与 JSON 一致） ----------------
    counts = {
        "bis": len(bi_layer), "bis_confirmed": sum(1 for o in bi_layer if o["c"] is not None),
        "segs": len(seg_layer), "segs_confirmed": sum(1 for o in seg_layer if o["c"] is not None),
        "rungs": len(rung_layer), "pivots": len(pivot_list),
        "pivots_L3": sum(1 for p in pivot_list if p["lv"] == "L3"),
        "pivots_L4": sum(1 for p in pivot_list if p["lv"] == "L4"),
        "third": sum(1 for p in pivot_list if p["third"]),
        "third_kept": sum(1 for p in pivot_list if p["third"] and not p["third"]["rejected"]),
        "third_rejected": sum(1 for p in pivot_list if p["third"] and p["third"]["rejected"]),
        "third_l3": sum(1 for x in sig_rows if x["cls"] == 3 and x["lv"] == "L3"),
        "third_l4": sum(1 for x in sig_rows if x["cls"] == 3 and x["lv"] == "L4"),
        "third_centers": len({x["source"]["pivot_id"] for x in signals if x["class"] == 3}),
        "third_capacity_violations": snap["signals_report"]["funnel"]["g20"],
        "third_confirmed": sum(1 for p in pivot_list if p["third"]
                               and not p["third"]["rejected"] and p["third"]["state"] == "CONFIRMED"),
        "third_invalidated": sum(1 for p in pivot_list if p["third"]
                                 and not p["third"]["rejected"] and p["third"]["state"] == "INVALIDATED"),
        "trends": len(trend_rows),
        "trend": sum(1 for t in trend_rows if t["kind"] == "trend"),
        "consolidation": sum(1 for t in trend_rows if t["kind"] == "consolidation"),
        "trend_L3": sum(1 for t in trend_rows if t["kind"] == "trend" and t["lv"] == "L3"),
        "trend_L4": sum(1 for t in trend_rows if t["kind"] == "trend" and t["lv"] == "L4"),
        "divs": len(div_rows), "div_trend": sum(1 for d in div_rows if d["kind"] == "TREND"),
        "signals": len(sig_rows), "c1": sum(1 for x in sig_rows if x["cls"] == 1),
        "sig_pending": sum(1 for x in sig_rows if x["state"] == "PENDING"),
        "c2": sum(1 for x in sig_rows if x["cls"] == 2),
        "c3": sum(1 for x in sig_rows if x["cls"] == 3),
        "sig_confirmed": sum(1 for x in sig_rows if x["state"] == "CONFIRMED"),
        "sig_invalidated": sum(1 for x in sig_rows if x["state"] == "INVALIDATED"),
        "c1_kinds": ",".join(sorted({x["kind"] for x in sig_rows if x["cls"] == 1})),
        "window_segs": len(win_rows), "seg_rows": len(seg_rows),
        "g4": len(snap["cross_rung_violations"]),
        "g6": len(snap["same_level_overlap_violations"]),
        "g7": len(snap["l3_l4_overlap_violations"]),
        "g8": len(snap["ref_owned_violations"]),
        "g9": len(snap["trend_chain_violations"]),
        "signature_groups": len(snap["signature_groups"]),
        "g19": funnel["g19"], "g20": funnel["g20"], "g21": funnel["g21"],
        "g22": funnel["g22"], "c4": sum(1 for x in sig_rows if x["cls"] == 4),
        "pan_types": funnel.get("pan_types", 0),
        "accepted_pan": funnel.get("accepted_pan", 0),
        "duplicate_third": funnel["duplicate_third"],
        "anchor_not_level_end": funnel["anchor_not_level_end"],
        "buy_born_on_up_trend": funnel["buy_born_on_up_trend"],
        "sell_born_on_down_trend": funnel["sell_born_on_down_trend"],
        "pivots_with_seal": funnel["pivots_with_seal"],
    }
    cursor_list = [14320, 15930, 3500]
    layers_map = {"bi": bi_layer, "seg": seg_layer, "rung": rung_layer}
    snapshots = {str(c): state_at(c, layers_map, pivot_list, sig_rows) for c in cursor_list}

    manifest = {
        "schema_version": "pr4-3",
        "engine_commit": git_commit(),
        "engine_branch": "fix/struct-audit-20261226",
        "config_hash": cfg.hash,
        "spec_version": getattr(cfg, "spec_version", "2.1"),
        "pen_mode": cfg.bi_mode,
        "bar_count": len(bars),
        "days": len(day_list),
        "per_day": 240,
        "range": [stamps[0], stamps[-1]],
        "csv_name": csv_path.name,
        "csv_sha256": sha256_of(csv_path),
        "csv_bytes": csv_path.stat().st_size,
        "structure_hash": structure_hash,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "emits_signal": False,
        "rulings": ["A1 1.4", "A3", "A4a", "A6-R2", "A6-R3", "R-CORE", "R-COVER",
                    "R-EXT", "R-REF", "R-TREND", "R-TURN", "G4–G12",
                    "G19 四字段", "G20 一枢一点+级别端点", "G21 方向"],
    }

    payload = {
        "manifest": manifest,
        "counts": counts,
        "bars": {"dates": day_list, "per_day": 240, "times": times,
                 "o": [round(b.open, 2) for b in bars],
                 "h": [round(b.high, 2) for b in bars],
                 "l": [round(b.low, 2) for b in bars],
                 "c": [round(b.close, 2) for b in bars]},
        "layers": layers_map,
        "pivots": pivot_list,
        "trends": trend_rows,
        "divergences": div_rows,
        "signals": sig_rows,
        "pending": [x for x in sig_rows if x["state"] == "PENDING"],
        "pan": {"rows": pan_rows, "by_reason": pan_by_reason,
                "branch_status": funnel.get("pan_branch_status"),
                "branch_verified": funnel.get("pan_branch_verified"),
                "pan_types": funnel.get("pan_types", 0),
                "accepted_pan": funnel.get("accepted_pan", 0),
                "g22": funnel.get("g22", 0)},
        "signal_rejects": signal_rejects,
        "funnel": funnel,
        "segments": seg_rows,
        "window": [i0, i1], "window_label": [args.start, args.end],
        "snapshots": snapshots, "cursor_list": cursor_list,
        "selfcheck": counts,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html = TPL.read_text(encoding="utf-8").replace(
        "__DATA__", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    html_path = out_dir / "chanops_pr4.html"
    html_path.write_text(html, encoding="utf-8")
    (out_dir / "demo_data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    print(json.dumps({
        "html": str(html_path),
        "html_mb": round(html_path.stat().st_size / 1048576, 2),
        "json_mb": round((out_dir / "demo_data.json").stat().st_size / 1048576, 2),
        "engine_commit": manifest["engine_commit"],
        "counts": counts,
        "structure_hash": structure_hash,
        "window": [i0, i1],
        "snapshots": snapshots,
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
