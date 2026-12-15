# -*- coding: utf-8 -*-
"""v8.0 夹具生成：真实 1 分钟 CSV -> v7 结构 -> v8 结构链 -> fixture_v8.json。

字段严格按《v8_设计文档》§2：bars 只留 i/ts/o/h/l/c；bis 取 Bi.to_dict 的
idx/dir/start_bar/end_bar/start_px/end_px/high/low/conf_bar；g2/g1 中枢带
start_px/end_px/zg/zd/gg/dd/open_bar/confirm_bar/close_conf_bar/granularity/level。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chanbei.chain import build_chain                              # noqa: E402
from chanbei.data import load_csv                                  # noqa: E402
from chanbei.structure import build_structure                      # noqa: E402

CSV = ROOT / "_work" / "sh999999_1m.csv"
OUT = ROOT / "tests" / "fixtures" / "fixture_v8.json"
PARAMS = {"eps": 0.05,
          "weights": {"w_amp": 0.45, "w_slope": 0.35, "w_ctr": 0.20},
          "min_progress": 0.3,
          "min_bars": 3}

BI_KEYS = ("idx", "dir", "start_bar", "end_bar", "start_px", "end_px",
           "high", "low", "conf_bar")


def center_row(c, level):
    """中枢落盘字段：确认时刻统一为 close_conf_bar（离开段 conf_bar）。"""
    return {"idx": c.idx, "seg_start": c.seg_start, "seg_end": c.seg_end,
            "start_bar": c.start_bar, "end_bar": c.end_bar,
            "start_px": round(c.start_px, 6), "end_px": round(c.end_px, 6),
            "zg": round(c.zg, 6), "zd": round(c.zd, 6),
            "gg": round(c.gg, 6), "dd": round(c.dd, 6),
            "open_bar": c.open_bar,
            "confirm_bar": c.close_conf_bar,
            "close_conf_bar": c.close_conf_bar,
            "granularity": c.granularity,
            "level": level}


def main() -> None:
    bars = load_csv(str(CSV))
    st = build_structure(bars, level="L1")
    ch = build_chain(st)

    fixture = {
        "meta": {"symbol": "SH000001", "period": "1m", "bars": len(bars),
                 "source": "self-built fixture v8",
                 "operation_level": "L1", "alert_level": "G2",
                 "hint_level": "G3K",
                 "hint_min_c_merged": 3},
        "bars": [{"i": b.i, "ts": b.ts, "o": b.o, "h": b.h,
                  "l": b.l, "c": b.c} for b in bars],
        "bis": [{k: b.to_dict()[k] for k in BI_KEYS} for b in st.bis],
        "merged": [{"idx": m.index, "high": m.high,
                    "low": m.low,
                    "src_start": m.src_start, "src_end": m.src_end,
                    "direction": m.direction,
                    "sealed_at": m.sealed_at} for m in st.merged],
        "g2_centers": [center_row(c, None) for c in ch.g2],
        "g1_centers": [center_row(c, "L1") for c in ch.g1],
        "params": PARAMS,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(fixture, fh, ensure_ascii=False)

    settled = [c for c in ch.g1 if c.close_conf_bar is not None]
    print(f"fixture -> {OUT}")
    print(f"bars {len(bars)}  bis {len(st.bis)}  G2 {len(ch.g2)}  "
          f"G1 {len(ch.g1)}  G1 settled {len(settled)}  m2 {len(ch.m2)}")
    print("G1 direction:", dict(Counter(c.direction for c in ch.g1)))


if __name__ == "__main__":
    main()
