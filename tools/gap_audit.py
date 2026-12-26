"""缺口口径 v1.0 全量盘点：D-GAP-3 两档 × 4 个 CSV，输出分类计数与样本明细。

    PYTHONPATH=src python3 tools/gap_audit.py --out /tmp/gap_audit.json

只读引擎输出，不改结构、不改金标。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(repo: Path, csv: Path):
    sys.path.insert(0, str(repo / "src"))
    for m in [x for x in list(sys.modules) if x.startswith("chanstruct")]:
        del sys.modules[m]
    from chanstruct.config import ChanConfig
    from chanstruct.engine import ChanEngine
    from chanstruct.feed import CsvBarFeed

    bars = list(CsvBarFeed(str(csv)))
    out = []
    for enabled in (False, True):
        eng = ChanEngine(ChanConfig(gap_enabled=enabled))
        eng.rebuild(bars)
        rep = eng.gap_report()
        out.append({
            "gap_enabled": enabled,
            "counts": {"bis": len(eng.bi.bis), "segments": len(eng.segments.segments),
                       "rungs": len(eng.rungs.rungs), "pivots": len(eng.pivots.pivots)},
            "gap_counts": rep.counts,
            "absorbed": len(rep.absorbed),
            "gaps": [g.to_dict() for g in rep.gaps],
        })
    return {"csv": csv.name, "bars": len(bars), "runs": out,
            "dt": [bars[0].dt.isoformat(), bars[-1].dt.isoformat()]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    repo = Path(args.repo)
    csvs = sorted((repo / "_work").glob("*.csv"))
    data = [run(repo, c) for c in csvs]
    payload = {"repo": str(repo), "runs": data}
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print("wrote", args.out)
    for d in data:
        for r in d["runs"]:
            print(d["csv"], d["bars"], "enabled=", r["gap_enabled"], r["counts"],
                  r["gap_counts"], "absorbed=", r["absorbed"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
