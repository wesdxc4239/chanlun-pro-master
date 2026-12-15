"""参考路：直接调用官方 ref/engine.py + ref/monitor_v8.py 在自建 16320 根样本上运行。

产出：
- tests/fixtures/fixture_v8.json（含 merged，供干净房/生产回放）
- tests/fixtures/golden_v8.json（series/events/alerts/hints）
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(HERE, "ref")
if REF not in sys.path:
    sys.path.insert(0, REF)

import engine as E          # noqa: E402
import monitor_v8 as M      # noqa: E402

CSV = os.path.join(HERE, "_work", "sh999999_1m_official.csv")
OUT_FIX = os.path.join(HERE, "tests", "fixtures", "fixture_v8.json")
OUT_GOLD = os.path.join(HERE, "tests", "fixtures", "golden_v8.json")


def main() -> None:
    M.P = CSV
    with open(CSV, encoding="utf-8") as fh:
        n = sum(1 for _ in fh) - 1
    M.N = n
    bars, bis, c1, m1, g1, m2, rows, events, alerts, hints, reasons = M.run()
    # H9 硬闸要求预警 parent 必须存在 G1 事件；官方全局扫描会把事件窗口之外
    # 的 G2 中枢记到 NO_G1_EVENT，这里按 H9 口径只保留事件实例内的预警。
    ev_pairs = {e["pair"] for e in events}
    alerts = [a for a in alerts if a["parent"] in ev_pairs]

    mb = E.merge_bars(bars)
    merged = []
    for i, m in enumerate(mb):
        merged.append({
            "idx": i, "high": m["high"], "low": m["low"],
            "src_start": m["start"], "src_end": m["end"],
            "direction": "up" if m["dir"] == 1 else "down",
            "sealed_at": (mb[i + 1]["start"] if i + 1 < len(mb) else None),
        })

    center_keys = ("idx", "seg_start", "seg_end", "start_bar", "end_bar",
                   "start_px", "end_px", "zg", "zd", "gg", "dd",
                   "open_bar", "confirm_bar", "close_conf_bar",
                   "granularity", "level")
    fixture = {
        "meta": {"symbol": "SH000001", "period": "1m", "bars": len(bars),
                 "operation_level": "L1", "alert_level": "G2",
                 "hint_level": "G3K",
                 "source": "official engine+monitor_v8 on self-built 16320"},
        "bars": [{k: b[k] for k in ("i", "ts", "o", "h", "l", "c")} for b in bars],
        "bis": [{k: b[k] for k in ("idx", "dir", "start_bar", "end_bar",
                                   "start_px", "end_px", "high", "low",
                                   "conf_bar")} for b in bis],
        "g2_centers": [{k: c.get(k) for k in center_keys} for c in c1],
        "g1_centers": [{k: c.get(k) for k in center_keys} for c in g1],
        "merged": merged,
        "params": {"eps": M.EPS,
                   "weights": {"w_amp": M.W[0], "w_slope": M.W[1],
                               "w_ctr": M.W[2]},
                   "min_progress": M.MIN_PROGRESS, "min_bars": M.MIN_BARS},
    }
    golden = {
        "meta": {"source": "official monitor_v8 on self-built 16320",
                 "bars": len(bars), "operation_level": "L1",
                 "alert_level": "G2", "hint_level": "G3K",
                 "hint_reasons": reasons},
        "series": rows, "events": events, "alerts": alerts, "hints": hints,
    }
    os.makedirs(os.path.dirname(OUT_FIX), exist_ok=True)
    with open(OUT_FIX, "w", encoding="utf-8") as fh:
        json.dump(fixture, fh, ensure_ascii=False)
    with open(OUT_GOLD, "w", encoding="utf-8") as fh:
        json.dump(golden, fh, ensure_ascii=False)

    print("bars", len(bars), "bis", len(bis), "G2", len(c1), "G1", len(g1),
          "m2", len(m2))
    print("series", len(rows), "events", len(events),
          Counter(e["state"] for e in events))
    print("alerts", len(alerts), Counter(a["parent_state"] for a in alerts))
    print("hints", len(hints), reasons)
    print("row states", Counter(r["state"] for r in rows))


if __name__ == "__main__":
    main()
