"""结构审计：对 2026-12-26 发起人九条纠错做逐条实测与全量扫描。

只读引擎输出，不改任何结构。可在修复前/修复后两个工作树上分别运行：

    PYTHONPATH=src python3 tools/struct_audit.py --repo /tmp/before --out /tmp/before.json
    PYTHONPATH=src python3 tools/struct_audit.py --repo .          --out /tmp/after.json
"""
from __future__ import annotations

import argparse
import json
import sys
from bisect import bisect_left
from pathlib import Path


def load(repo: Path):
    sys.path.insert(0, str(repo / "src"))
    for m in list(sys.modules):
        if m.startswith("chanstruct"):
            del sys.modules[m]
    from chanstruct.config import ChanConfig
    from chanstruct.engine import ChanEngine
    from chanstruct.feed import CsvBarFeed

    bars = list(CsvBarFeed(str(repo / "_work" / "sh000001_1m.csv")))
    eng = ChanEngine(ChanConfig())
    eng.rebuild(bars)
    return bars, eng


def raw_feature_fractals(bis, s: int, e: int, up: bool):
    """独立扫描 [s,e] 内的原始三元素特征序列分型（不做包含合并）。

    返回 [(k, high, low)]，k 为候选端点笔下标。用于判断“一段内含多段”。
    """
    out = []
    for k in range(s + 2, e, 2):
        idx = (k - s) // 2
        # 元素 = 与线段反向的笔：s+1, s+3, ...
        pos = s + 1 + 2 * idx
        p1, p2, p3 = pos - 2, pos, pos + 2
        if p1 < s + 1 or p3 >= e + 1 or p3 >= len(bis):
            continue
        a, b, c = bis[p1], bis[p2], bis[p3]
        if up:
            if b.high > a.high and b.high > c.high:
                out.append((k, b.high, b.low))
        else:
            if b.low < a.low and b.low < c.low:
                out.append((k, b.high, b.low))
    return out


def audit(repo: Path) -> dict:
    bars, eng = load(repo)
    bis, segs, rungs, piv = eng.bi.bis, eng.segments.segments, eng.rungs.rungs, eng.pivots.pivots
    t = lambda i: bars[i].dt.strftime("%Y-%m-%d %H:%M")
    idx_of = {b.dt.strftime("%Y-%m-%d %H:%M"): i for i, b in enumerate(bars)}

    def seg_at(day_time):
        i = idx_of[day_time]
        return next((s for s in segs if s.start.extreme_src <= i <= s.end.extreme_src), None)

    def rng(s):
        if s is None:
            return None
        return {"idx": s.idx + 1, "dir": s.direction,
                "start": [s.start.extreme_src, t(s.start.extreme_src), round(s.start.price, 2)],
                "end": [s.end.extreme_src, t(s.end.extreme_src), round(s.end.price, 2)],
                "bi": [s.bi_start, s.bi_end], "bars": s.end.extreme_src - s.start.extreme_src + 1}

    # 1 首段
    first = segs[0]
    first_rung = rungs[0] if rungs else None
    # 2 连续性
    seg_breaks = [a.idx + 1 for a, b in zip(segs, segs[1:])
                  if a.end.extreme_src != b.start.extreme_src or abs(a.end.price - b.start.price) > 1e-9]
    seg_same = [a.idx + 1 for a, b in zip(segs, segs[1:]) if a.direction == b.direction]
    # 3/4/6 一段含多段（两套判据：原始三元素 / 本树自身的合法切点）
    multi = []
    for s in segs:
        fs = raw_feature_fractals(bis, s.bi_start, s.bi_end, s.direction == "up")
        inner = [x for x in fs if s.bi_start + 2 <= x[0] <= s.bi_end - 2]
        if inner:
            multi.append({"seg": s.idx + 1, "bi": [s.bi_start, s.bi_end],
                          "inner": [{"k": k, "bar": bis[k].end.extreme_src,
                                     "time": t(bis[k].end.extreme_src),
                                     "price": round(bis[k].end.price, 2)} for k, _, _ in inner[:6]]})
    sb = eng.segments
    legal_inner = []
    for s in segs:
        up = s.direction == "up"
        hits = []
        for k in range(s.bi_start + 2, s.bi_end - 1, 2):
            ctx = sb._build_ctx(s.bi_start, k, up)
            if ctx is None:
                continue
            c1 = sb._check_case1(ctx)
            c2 = sb._check_case2(ctx) if c1 is None else None
            if c1 is None and c2 is None:
                continue
            if not sb._segment_ok(s.bi_start, k, up):
                continue
            if not sb._next_ok(k, up):
                continue
            hits.append({"k": k, "bar": bis[k].end.extreme_src,
                         "time": t(bis[k].end.extreme_src),
                         "price": round(bis[k].end.price, 2)})
        if hits:
            legal_inner.append({"seg": s.idx + 1, "bi": [s.bi_start, s.bi_end], "hits": hits[:6]})
    # 5 09-19 13:06 附近的段端点
    i_1906 = idx_of["2025-09-19 13:06"]
    near = [rng(s) for s in segs if abs(s.end.extreme_src - i_1906) <= 3]
    # 7 跳空：v1.0 三分类（0.5% 阈值已作废，见 docs/spec/gap_rules.md）
    gap_i = idx_of["2025-10-13 09:31"]
    gap_bi = [{"idx": b.idx, "dir": b.direction,
               "start": [b.start.extreme_src, t(b.start.extreme_src), round(b.start.price, 2)],
               "end": [b.end.extreme_src, t(b.end.extreme_src), round(b.end.price, 2)]}
              for b in bis if b.start.extreme_src <= gap_i <= b.end.extreme_src]
    gap_as_bi = [b["idx"] for b in gap_bi
                 if b["start"][0] == gap_i - 1 and b["end"][0] == gap_i]
    rep = eng.gap_report()
    gap_v1 = {
        "counts": rep.counts,
        "absorbed": len(rep.absorbed),
        "spot_1013": next((g.to_dict() for g in rep.gaps if g.bar == gap_i), None),
        "unresolved": [{"bar": g.bar, "time": t(g.bar), "dir": g.direction}
                       for g in rep.gaps if g.kind == "UNRESOLVED"],
        "old_threshold_spots": [
            {"date": d,
             "gap": next(({"bar": g.bar, "dir": g.direction, "kind": g.kind,
                           "near": round(g.near, 2), "far": round(g.far, 2)}
                          for g in rep.gaps if t(g.bar).startswith(d)), None),
             "pen_from_prev": next((
                 [b.idx, b.direction, t(b.end.extreme_src), round(b.end.price, 2)]
                 for b in bis if b.start.extreme_src + 1 == g.bar), None)}
            for d in ("2025-10-13", "2025-10-14", "2025-11-05", "2025-11-21")
            for g in [next((x for x in rep.gaps if t(x.bar).startswith(d)), None)]
            if g is not None
        ],
    }
    # 8 3K 成笔
    small = [{"idx": b.idx, "dir": b.direction,
              "start": [b.start.extreme_src, t(b.start.extreme_src), round(b.start.price, 2)],
              "end": [b.end.extreme_src, t(b.end.extreme_src), round(b.end.price, 2)],
              "dist": b.end.extreme_src - b.start.extreme_src}
             for b in bis if b.end.extreme_src - b.start.extreme_src < 4]
    # 9b 段起点破位（2026-12-27 硬不变量）：有合法切割点却未切 = 违规
    start_break = []
    for s in segs:
        up = s.direction == "up"
        brk = None
        for i in range(s.start.extreme_src + 1, s.end.extreme_src + 1):
            if (bars[i].low < s.start.price) if up else (bars[i].high > s.start.price):
                brk = i
                break
        if brk is None:
            continue
        cut = None
        for j in range(s.bi_start + 2, s.bi_end + 1, 2):
            if bis[j].end.extreme_src >= brk:
                break
            if j - s.bi_start + 1 < 3:
                continue
            px = bis[j].end.price
            if (px > s.start.price) if up else (px < s.start.price):
                cut = j
                break
        start_break.append({
            "seg": s.idx + 1, "dir": s.direction,
            "start": [s.start.extreme_src, t(s.start.extreme_src), round(s.start.price, 2)],
            "end": [s.end.extreme_src, t(s.end.extreme_src), round(s.end.price, 2)],
            "break": [brk, t(brk), round(bars[brk].low if up else bars[brk].high, 2)],
            "cut_pen": cut,
            "class": "CUT_AVAILABLE" if cut is not None else "NO_CUT_POINT",
        })
    rung_start_break = []
    for r in rungs:
        up = r.direction == "up"
        for i in range(r.start.extreme_src + 1, r.end.extreme_src + 1):
            if (bars[i].low < r.start.price) if up else (bars[i].high > r.start.price):
                rung_start_break.append({
                    "rung": r.idx, "dir": r.direction,
                    "start_price": round(r.start.price, 2),
                    "break": [i, t(i), round(bars[i].low if up else bars[i].high, 2)],
                })
                break
    # 9 全量：端点是否为分型/原始特征序列极值
    fx_bars = {(f.extreme_src, round(f.price, 2)) for f in eng.fractals.fractals}
    endpoint_not_fx = []
    for s in segs:
        for which, ep in (("start", s.start), ("end", s.end)):
            if (ep.extreme_src, round(ep.price, 2)) not in fx_bars:
                endpoint_not_fx.append({"seg": s.idx + 1, "which": which,
                                        "bar": ep.extreme_src, "time": t(ep.extreme_src),
                                        "price": round(ep.price, 2)})
    # 走势段
    rung_breaks = [a.idx for a, b in zip(rungs, rungs[1:]) if b.seg_start != a.seg_end + 1]
    rung_same = [a.idx for a, b in zip(rungs, rungs[1:]) if a.direction == b.direction]
    split3 = [r.idx for r in rungs if r.kind == "split"]
    core_cut = []
    for a, b in zip(rungs, rungs[1:]):
        for p in piv:
            if p.seg_start < b.seg_start <= p.seg_start + 2:
                core_cut.append([a.idx, b.idx, p.idx, p.seg_start])
                break
    return {
        "repo": str(repo),
        "counts": {"bars": len(bars), "bis": len(bis), "segs": len(segs),
                   "rungs": len(rungs), "seg_pivots": len(piv)},
        "first_seg": rng(first), "first_rung": (
            {"idx": first_rung.idx, "dir": first_rung.direction,
             "start": [first_rung.start.extreme_src, t(first_rung.start.extreme_src), round(first_rung.start.price, 2)],
             "end": [first_rung.end.extreme_src, t(first_rung.end.extreme_src), round(first_rung.end.price, 2)],
             "seg": [first_rung.seg_start, first_rung.seg_end]} if first_rung else None),
        "chain": {"seg_breaks": seg_breaks, "seg_same_dir": seg_same,
                  "rung_breaks": rung_breaks, "rung_same_dir": rung_same},
        "seg16_17": [rng(segs[15]), rng(segs[16])],
        "seg54_55": [rng(segs[53]), rng(segs[54])],
        "multi_segment": {"count": len(multi), "sample": multi[:20],
                          "legal_inner_count": len(legal_inner),
                          "legal_inner_sample": legal_inner[:20]},
        "start_break": {"count": len(start_break),
                        "cut_available": sum(1 for x in start_break if x["cut_pen"] is not None),
                        "no_cut_point": sum(1 for x in start_break if x["cut_pen"] is None),
                        "items": start_break,
                        "rung_count": len(rung_start_break),
                        "rung_items": rung_start_break},
        "near_0919_1306": near,
        "gap_bi": {"gap_bar": gap_i, "enclosing_bis": gap_bi,
                   "gap_as_own_bi": gap_as_bi, "v1": gap_v1},
        "small_bis": {"count": len(small), "items": small[:40]},
        "endpoint_not_fractal": {"count": len(endpoint_not_fx), "sample": endpoint_not_fx[:20]},
        "rungs": {"split3": split3, "core_cut": core_cut,
                  "lens": [r.seg_count for r in rungs]},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    out = audit(Path(a.repo).resolve())
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
