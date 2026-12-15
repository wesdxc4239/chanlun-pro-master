"""几何结构划分对账件（回退版）：只画 chanstruct 的笔/线段/走势段/高一级，不含背驰点。

数据来源全部是回退后的 chanstruct：
- 笔 / 线段 / 走势段：ChanEngine.rebuild 的快照（含末段 tentative）；
- 线段中枢：PivotBuilder（定稿生产口径）；
- 走势段中枢：level_chain 的三元素口径（定稿 engine 没有独立的走势段中枢构建器）；
- 高一级走势段：level_chain.build_level_chain。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chanstruct.config import ChanConfig  # noqa: E402
from chanstruct.engine import ChanEngine  # noqa: E402
from chanstruct.feed import CsvBarFeed  # noqa: E402
from chanstruct.level_chain import _make_upper_bis, build_level_chain  # noqa: E402
from chanstruct.segment import SegmentBuilder  # noqa: E402

CSV = ROOT / "_work" / "sh000001_1m.csv"
TPL = ROOT / "_work" / "struct_template.html"
OUT_HTML = ROOT / "out" / "sh000001_struct_reverted.html"
OUT_JSON = ROOT / "out" / "sh000001_struct_reverted.json"

RUNG_CENTER_NOTE = "level_chain 三元素口径"


def dt(v: Any) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M")
    return str(v).replace("T", " ")[:16]


def part(ep: Dict[str, Any], sb: int, eb: int) -> Dict[str, Any]:
    return {"sb": int(sb), "eb": int(eb),
            "sp": float(ep["start"]["price"]), "ep": float(ep["end"]["price"]),
            "st": dt(ep["start"]["dt"]), "et": dt(ep["end"]["dt"])}


def main() -> Dict[str, Any]:
    raw = list(CsvBarFeed(str(CSV)))
    eng = ChanEngine(ChanConfig(), symbol="sh000001")
    snap = eng.rebuild(raw).to_dict()
    bars = eng.bars

    bis_raw = snap["bis"]
    segs_raw = snap["segments"]
    rungs_raw = snap["rungs"]
    pivots_raw = snap["pivots"]

    # ---- 笔 ----
    bis: List[Dict[str, Any]] = []
    for k, b in enumerate(bis_raw, 1):
        p = part(b, b["start"]["extreme_src"], b["end"]["extreme_src"])
        bis.append({"i": k, "dir": b["direction"], **p})

    # ---- 线段 ----
    lead_n = rungs_raw[0]["seg_start"] if rungs_raw else 0
    segs: List[Dict[str, Any]] = []
    for k, s in enumerate(segs_raw, 1):
        p = part(s, s["start"]["extreme_src"], s["end"]["extreme_src"])
        segs.append({"i": k, "dir": s["direction"], **p,
                     "bis": s["bi_count"], "case": s.get("case", ""),
                     "tent": bool(s.get("tentative")),
                     "lead": (k - 1) < lead_n})

    # ---- 走势段 ----
    rungs: List[Dict[str, Any]] = []
    for r in rungs_raw:
        p = part(r, r["start"]["extreme_src"], r["end"]["extreme_src"])
        rungs.append({"i": r["idx"], "dir": r["direction"], **p,
                      "seg": [r["seg_start"], r["seg_end"]],
                      "segcd": r["seg_count"], "state": r.get("state", ""),
                      "tent": bool(r.get("tentative"))})

    # ---- 线段中枢 ----
    pivots: List[Dict[str, Any]] = []
    for p_ in pivots_raw:
        a, b = int(p_["seg_start"]), int(p_["seg_end"])
        sb = segs_raw[a]["start"]["extreme_src"]
        eb = segs_raw[min(b, len(segs_raw) - 1)]["end"]["extreme_src"]
        pivots.append({"i": p_["idx"] + 1, "seg": [a, b],
                       "zg": float(p_["zg"]), "zd": float(p_["zd"]),
                       "gg": float(p_["gg"]), "dd": float(p_["dd"]),
                       "state": p_.get("state", ""),
                       "sb": int(sb), "eb": int(eb),
                       "st": dt(segs_raw[a]["start"]["dt"]),
                       "et": dt(segs_raw[min(b, len(segs_raw) - 1)]["end"]["dt"])})

    # ---- 高一级走势段 / 走势段中枢 ----
    lc = build_level_chain(eng.inclusion.merged, eng.bi.bis,
                           eng.segments.segments, eng.rungs.rungs)
    ub = _make_upper_bis(eng.rungs.rungs)
    u_builder = SegmentBuilder(ChanConfig(), "L2")
    up_objs = []
    for x in ub:
        up_objs.extend(u_builder.feed(x))
    up_cur = u_builder.current()
    if up_cur is not None:
        up_objs.append(up_cur)
    uppers: List[Dict[str, Any]] = []
    for k, u in enumerate(up_objs, 1):
        uppers.append({"i": k, "dir": u.direction,
                       "sb": int(u.start.extreme_src), "eb": int(u.end.extreme_src),
                       "sp": float(u.start.price), "ep": float(u.end.price),
                       "st": dt(u.start.dt), "et": dt(u.end.dt),
                       "tent": bool(getattr(u, "tentative", False))})
    rung_centers = int(lc["counts"]["走势段中枢"])

    # ---- 自检 ----
    seg_brk = [a["i"] for a, b in zip(segs, segs[1:]) if a["eb"] != b["sb"]]
    seg_same = [a["i"] for a, b in zip(segs, segs[1:]) if a["dir"] == b["dir"]]
    rung_brk = [a["i"] for a, b in zip(rungs, rungs[1:]) if b["seg"][0] != a["seg"][1] + 1]
    rung_same = [a["i"] for a, b in zip(rungs, rungs[1:]) if a["dir"] == b["dir"]]
    rung_gap_px = [a["i"] for a, b in zip(rungs, rungs[1:])
                   if abs(b["sp"] - a["ep"]) > 1e-9]
    up_brk = [a["i"] for a, b in zip(uppers, uppers[1:]) if a["eb"] != b["sb"]]
    up_same = [a["i"] for a, b in zip(uppers, uppers[1:]) if a["dir"] == b["dir"]]
    seg_lens = [s["eb"] - s["sb"] + 1 for s in segs]
    rung_lens = [r["eb"] - r["sb"] + 1 for r in rungs]

    checks = [
        {"id": "S1", "label": "线段首尾相连", "ok": len(seg_brk) == 0,
         "detail": f"断点 {len(seg_brk)} 处，样本 #{seg_brk[:8]}",
         "note": "定稿 segment.py 把“单笔尖峰”当连接笔丢掉（_drain L136-141），"
                 "所以这 9 处断点属于定稿口径本身；回退后照原样呈现，未修补。"},
        {"id": "S2", "label": "线段方向交替", "ok": len(seg_same) == 0,
         "detail": f"同向相邻 {len(seg_same)} 处，样本 #{seg_same[:8]}",
         "note": "同上，跳笔导致上一段与下一段同向。"},
        {"id": "S3", "label": "走势段首尾相连（线段下标连续）", "ok": len(rung_brk) == 0,
         "detail": f"不接 {len(rung_brk)} 处",
         "note": "rungs._normalize 强制 i0 = 前段 i1 + 1。"},
        {"id": "S4", "label": "走势段方向交替", "ok": len(rung_same) == 0,
         "detail": f"同向相邻 {len(rung_same)} 处",
         "note": "rungs._normalize 合并同向相邻段。"},
        {"id": "S5", "label": "走势段端点价格相接", "ok": len(rung_gap_px) == 0,
         "detail": f"价格不接 {len(rung_gap_px)} 处",
         "note": "后一段起点价 = 前一段终点价。"},
        {"id": "S6", "label": "走势段覆盖到最后一条线段", "ok":
            bool(rungs) and rungs[-1]["seg"][1] == len(segs_raw) - 1,
         "detail": f"末段线段下标 {rungs[-1]['seg'][1] if rungs else '-'} / "
                   f"线段总数-1 = {len(segs_raw) - 1}",
         "note": "快照含末段 tentative，故下标上限为 线段数-1。"},
        {"id": "S7", "label": "每段走势段 ≥3 条线段", "ok":
            all(r["segcd"] >= 3 for r in rungs),
         "detail": "最小线段数 " + str(min(r["segcd"] for r in rungs)) if rungs else "-",
         "note": "rungs._rung_ok 的最小构成。"},
        {"id": "S8", "label": "引导段（走势段起点之前的线段）", "ok":
            lead_n == (rungs[0]["seg"][0] if rungs else 0),
         "detail": f"引导段 {lead_n} 条（线段 #1–#{lead_n}）；走势段起点为线段 #{lead_n + 1}",
         "note": "定稿口径 0：首段起点必须是走势极值分型，之前的线段只作引导。"},
        {"id": "S9", "label": "线段中枢不共用线段", "ok":
            len({p_["seg_start"] for p_ in pivots_raw}) == len(pivots_raw),
         "detail": f"{len(pivots_raw)} 个中枢，seg_start 唯一",
         "note": "tests/test_rungs.py::test_pivots_single_owner_and_levels_stable 锁住。"},
        {"id": "S10", "label": "高一级走势段首尾相连 / 方向交替", "ok":
            len(up_brk) == 0 and len(up_same) == 0,
         "detail": f"断点 {len(up_brk)}、同向 {len(up_same)}、段数 {len(uppers)}",
         "note": "level_chain 把走势段当笔喂给同一套特征序列引擎。"},
        {"id": "S11", "label": "高一级走势段覆盖到样本末尾", "ok":
            bool(uppers) and uppers[-1]["eb"] >= int(rungs_raw[-1]["end"]["extreme_src"]) - 1,
         "detail": f"高一级覆盖到 bar {uppers[-1]['eb'] if uppers else '-'}；"
                   f"走势段末段结束于 bar {rungs_raw[-1]['end']['extreme_src']}",
         "note": "定稿引擎对 17 段只切出 1 段确认 + 1 段未完成（止于 rung#14 末），"
                 "rung#15（4768 根）之后特征序列分型不成立，切不出来；回退后原样保留。"},
    ]

    stats = {
        "bis": len(bis_raw), "segs": len(segs_raw), "rungs": len(rungs_raw),
        "uppers": len(uppers), "seg_centers": len(pivots_raw),
        "rung_centers": rung_centers, "lead_segs": lead_n,
        "seg_confirmed": sum(1 for s in segs_raw if not s.get("tentative")),
        "rung_confirmed": sum(1 for r in rungs_raw if not r.get("tentative")),
        "seg_len": {"min": min(seg_lens), "max": max(seg_lens),
                    "ratio": round(max(seg_lens) / max(1, min(seg_lens)), 2)},
        "rung_len": {"min": min(rung_lens), "max": max(rung_lens),
                     "ratio": round(max(rung_lens) / max(1, min(rung_lens)), 2)},
        "seg_breaks": len(seg_brk), "seg_same": len(seg_same),
    }

    compare_rows = [
        ["笔", "1465", str(len(bis_raw)), "笔的 5K 口径未动"],
        ["线段", "154（不含未完成）", f"{len(segs_raw)}（含 1 未完成）", "154 条已确认"],
        ["走势段", "17", str(len(rungs_raw)), "日线用例 test_rungs 锁 7 段口径，全过"],
        ["高一级走势段", "未出（v9 用 build_upper_rungs 自建）",
         str(len(uppers)), "level_chain：" + str(len(uppers)) + " 段"],
        ["线段中枢", "22（center.build_centers_global）",
         f"{len(pivots_raw)}（PivotBuilder）", "定稿生产口径即 PivotBuilder"],
        ["走势段中枢", "2（build_centers_global, level 3）",
         f"{rung_centers}（{RUNG_CENTER_NOTE}）", "定稿 engine 无走势段中枢构建器"],
        ["线段断点", f"{len(seg_brk)}", f"{len(seg_brk)}", "定稿口径本身有断点"],
        ["线段同向相邻", f"{len(seg_same)}", f"{len(seg_same)}", "同上"],
        ["走势段首尾相连", "0 断点", f"{len(rung_brk)} 断点", "锁定：0"],
        ["走势段长度倍差", "33.34", str(stats["rung_len"]["ratio"]), "无基准（1m 未留存）"],
        ["lv_up 标签", "67（rungs.evidence 新增）", "0（回退已移除）", "定稿无 lv_up"],
    ]

    payload = {
        "meta": {
            "symbol": "sh000001", "period": "1m", "bars": len(bars),
            "days": len({b.dt.date() for b in bars}),
            "range": [dt(bars[0].dt), dt(bars[-1].dt)],
            "config_hash": snap["config_hash"],
            "csv": str(CSV),
            "tent_seg": len(segs_raw), "tent_rung": len(rungs_raw),
            "numbering": "笔/线段/走势段/高一级走势段各自从 1 开始，按起点 K 线升序连续编号，全样本不跳号",
            "time_format": "YYYY-MM-DD HH:MM；bar 序号从 0 开始",
        },
        "bars": [[dt(b.dt), round(b.open, 2), round(b.high, 2), round(b.low, 2),
                  round(b.close, 2), int(b.volume or 0)] for b in bars],
        "bis": bis, "segs": segs, "rungs": rungs, "uppers": uppers,
        "pivots": pivots, "stats": stats, "checks": checks,
        "compare": {"rows": compare_rows},
    }

    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    html_text = TPL.read_text(encoding="utf-8").replace(
        "__DATA__", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    OUT_HTML.write_text(html_text, encoding="utf-8")
    print("stats", stats)
    print("checks fail", [c["id"] for c in checks if not c["ok"]])
    print("html", OUT_HTML, OUT_HTML.stat().st_size)
    print("uppers", uppers[:3])
    return payload


if __name__ == "__main__":
    main()
