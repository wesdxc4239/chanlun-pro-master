"""命令行入口：chanstruct run / demo / selftest。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from .config import ChanConfig
from .demo import build_demo_bars, build_wave_bars
from .engine import ChanEngine
from .feed import CsvBarFeed
from .viz import write_html


def cmd_run(args: argparse.Namespace) -> int:
    cfg = ChanConfig.from_yaml(open(args.config, encoding="utf-8").read()) if args.config else ChanConfig()
    bars = list(CsvBarFeed(args.csv, symbol=args.symbol, freq=args.freq))
    snap = ChanEngine(cfg).rebuild(bars)
    if args.out.endswith(".html"):
        write_html(snap, args.out, title=f"{args.symbol or os.path.basename(args.csv)} 缠论结构")
    else:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(snap.to_dict(), fh, ensure_ascii=False, indent=2)
    print(f"config_hash={snap.config_hash} bars={snap.bar_count} bis={len(snap.bis)} "
          f"segments={len(snap.segments)} pivots={len(snap.pivots)} signals={len(snap.signals)}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    os.makedirs(args.out, exist_ok=True)
    cfg = ChanConfig()
    jobs = (
        ("spec_instance", "规格上证笔实例（包含处理/分型/笔）", build_demo_bars()),
        ("segments", "线段层演示（多线段/缺口/待定）", build_wave_bars()),
    )
    for name, title, bars in jobs:
        snap = ChanEngine(cfg).rebuild(bars)
        path = os.path.join(args.out, f"chanstruct_{name}.html")
        write_html(snap, path, title=title)
        print(f"{path}  bars={snap.bar_count} bis={len(snap.bis)} segments={len(snap.segments)}")
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    from .demo import EXPECTED_BI_POINTS
    from .engine import compute_layers_batch

    _, _, bis = compute_layers_batch(build_demo_bars(), ChanConfig())
    got = [(b.start.dt.date().isoformat(), b.end.dt.date().isoformat()) for b in bis]
    ok = got == EXPECTED_BI_POINTS
    print("笔实例复现:", "OK" if ok else f"FAIL\n  got={got}\n  exp={EXPECTED_BI_POINTS}")
    return 0 if ok else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="chanstruct", description="缠论结构分析引擎")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="对 CSV 行情跑全链路并输出快照/HTML")
    p.add_argument("--csv", required=True)
    p.add_argument("--out", required=True, help="输出文件（.json 或 .html）")
    p.add_argument("--config", help="YAML 配置文件")
    p.add_argument("--symbol", default="")
    p.add_argument("--freq", default="1m")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("demo", help="生成内置示例的 HTML 标注图")
    p.add_argument("--out", default="out")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("selftest", help="内置校验（规格上证笔实例）")
    p.set_defaults(func=cmd_selftest)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
