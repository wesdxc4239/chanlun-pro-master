"""命令行入口：python -m chanbei run --csv ... --out ... --report ..."""
from __future__ import annotations

import argparse
import json
import os
from typing import Optional

from .data import load_csv, load_fixture_any
from .monitor import Monitor
from .structure import build_structure_v8
from .tables import build_result, render_report

SPEC_VERSION = "v8.2"


def run(csv_path: Optional[str] = None, fixture_path: Optional[str] = None,
        out: str = "out/v8_result.json", report: Optional[str] = None,
        level: str = "L1", limit: Optional[int] = None,
        spec_version: str = SPEC_VERSION) -> dict:
    if fixture_path:
        structure = load_fixture_any(fixture_path)
    else:
        bars = load_csv(csv_path, limit=limit)
        structure = build_structure_v8(bars, level=level)

    monitor = Monitor(structure, level=level)
    monitor.run()

    result = build_result(monitor, structure, level, spec_version=spec_version)
    _ensure_dir(out)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    text = render_report(result)
    if report:
        _ensure_dir(report)
        with open(report, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return result


def _ensure_dir(path: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="chanbei", description="缠论背驰监测 v8.0")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("run", help="逐根回放并输出五件套")
    p.add_argument("--csv", help="1 分钟 K 线 CSV")
    p.add_argument("--fixture", help="结构夹具 JSON（v8: bars+bis+g2_centers；v7: bars+bis+centers）")
    p.add_argument("--out", default="out/v8_result.json")
    p.add_argument("--report", default=None)
    p.add_argument("--level", default="L1")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--spec-version", default=SPEC_VERSION)
    args = ap.parse_args(argv)

    if args.cmd == "run":
        if not args.csv and not args.fixture:
            ap.error("需要 --csv 或 --fixture")
        run(csv_path=args.csv, fixture_path=args.fixture, out=args.out,
            report=args.report, level=args.level, limit=args.limit,
            spec_version=args.spec_version)
        return 0
    ap.print_help()
    return 2
