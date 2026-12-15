"""回退后几何结构度量：笔/线段/走势段/高一级 + 各级中枢 + 连续性/覆盖/段长分布。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chanstruct.config import ChanConfig  # noqa: E402
from chanstruct.engine import ChanEngine  # noqa: E402
from chanstruct.feed import CsvBarFeed  # noqa: E402
from chanstruct.level_chain import build_level_chain  # noqa: E402

CSV = ROOT / "_work" / "sh000001_1m.csv"
bars = list(CsvBarFeed(str(CSV)))
eng = ChanEngine(ChanConfig())
snap = eng.rebuild(bars)

segs = eng.segments.segments
rungs = eng.rungs.rungs
bis = eng.bi.bis
pivots = eng.pivots.pivots


def bars_of(part) -> int:
    return abs(part.end.extreme_src - part.start.extreme_src) + 1


def conn(seq, gap_fn):
    breaks = [a.idx for a, b in zip(seq, seq[1:]) if gap_fn(a, b)]
    same = [a.idx for a, b in zip(seq, seq[1:]) if a.direction == b.direction]
    return breaks, same


seg_breaks = [a.idx for a, b in zip(segs, segs[1:])
              if a.end.extreme_src != b.start.extreme_src]
seg_same = [a.idx for a, b in zip(segs, segs[1:]) if a.direction == b.direction]
rung_breaks = [a.idx for a, b in zip(rungs, rungs[1:])
               if b.seg_start != a.seg_end + 1]
rung_same = [a.idx for a, b in zip(rungs, rungs[1:]) if a.direction == b.direction]
rung_price_break = [a.idx for a, b in zip(rungs, rungs[1:])
                    if abs(b.start.price - a.end.price) > 1e-9]

seg_lens = [bars_of(s) for s in segs]
rung_lens = [bars_of(r) for r in rungs]

out = {
    "bars": len(bars),
    "counts": {
        "笔": len(bis), "线段": len(segs), "走势段": len(rungs),
        "线段中枢": len(pivots),
    },
    "segment_continuity": {"断点": len(seg_breaks), "样本": seg_breaks[:12],
                           "同向相邻": len(seg_same), "同向样本": seg_same[:12]},
    "rung_continuity": {"seg不接": len(rung_breaks), "样本": rung_breaks[:12],
                        "同向相邻": len(rung_same), "同向样本": rung_same[:12],
                        "端点价格不接": len(rung_price_break)},
    "coverage": {
        "线段覆盖bar": [segs[0].start.extreme_src, segs[-1].end.extreme_src],
        "走势段覆盖线段": [rungs[0].seg_start, rungs[-1].seg_end] if rungs else None,
        "线段总数-1": len(segs) - 1,
        "首段缺失线段数": rungs[0].seg_start if rungs else None,
    },
    "segment_len": {"min": min(seg_lens), "p50": median(seg_lens), "max": max(seg_lens),
                    "倍差": round(max(seg_lens) / max(1, min(seg_lens)), 2)},
    "rung_len": {"min": min(rung_lens), "p50": median(rung_lens), "max": max(rung_lens),
                 "倍差": round(max(rung_lens) / max(1, min(rung_lens)), 2)},
    "seg_detail": [{"idx": s.idx, "dir": s.direction,
                    "sb": s.start.extreme_src, "eb": s.end.extreme_src,
                    "sp": round(s.start.price, 2), "ep": round(s.end.price, 2),
                    "bis": s.bi_count, "case": s.case}
                   for s in segs],
    "rung_detail": [{"idx": r.idx, "dir": r.direction,
                     "seg": [r.seg_start, r.seg_end],
                     "sb": r.start.extreme_src, "eb": r.end.extreme_src,
                     "sp": round(r.start.price, 2), "ep": round(r.end.price, 2),
                     "bars": bars_of(r), "tentative": r.tentative,
                     "state": r.state}
                    for r in rungs],
    "pivot_detail": [{"idx": p.idx, "seg": [p.seg_start, p.seg_end],
                      "zg": round(p.zg, 2), "zd": round(p.zd, 2),
                      "gg": round(p.gg, 2), "dd": round(p.dd, 2),
                      "state": p.state} for p in pivots],
}

try:
    lc = build_level_chain(eng.inclusion.merged, bis, segs, rungs)
    out["level_chain"] = {"ok": True, "counts": lc["counts"]}
    uppers = lc["upper"]
    out["upper_detail"] = [{"idx": s.idx, "dir": s.direction,
                            "sb": s.start.extreme_src, "eb": s.end.extreme_src,
                            "sp": round(s.start.price, 2),
                            "ep": round(s.end.price, 2)} for s in uppers]
    out["upper_continuity"] = {
        "断点": len([1 for a, b in zip(uppers, uppers[1:])
                     if a.end.extreme_src != b.start.extreme_src]),
        "同向相邻": len([1 for a, b in zip(uppers, uppers[1:])
                         if a.direction == b.direction]),
    }
except Exception as exc:  # noqa: BLE001
    out["level_chain"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

(ROOT / "_work" / "struct_metrics.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

print("counts", out["counts"])
print("seg continuity", out["segment_continuity"])
print("rung continuity", out["rung_continuity"])
print("coverage", out["coverage"])
print("seg len", out["segment_len"], "rung len", out["rung_len"])
print("level_chain", out["level_chain"])
print("rungs", [(d["idx"], d["dir"], d["seg"], d["bars"], d["tentative"])
                for d in out["rung_detail"]])
