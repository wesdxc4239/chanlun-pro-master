# -*- coding: utf-8 -*-
"""A5c 只读算术核对：报告 §1.5.1 的 P30 数字与 0.3574% 档翻转集合。

用法：
    python tests/verify/a5c_arith_check.py REPO [DEMO_JSON]

口径（与 signals2.HORIZON / G24 严格式一致）：
- 观察窗 = 从 confirmed_at 起 HORIZON=480 根，上限 min(末根, confirmed_at+HORIZON)；
- sell3 穿透 d = high - edge（edge=ZD），buy3 穿透 d = edge - low（edge=ZG）；
- 容差 ε 档：失效条件 d > ε，ε = 0.003574 * edge（0.3574% 档）；
- 窗内首次命中 bar 即新 terminal；永不命中 → CONFIRMED，terminal = 窗末。

只读，不写账本、不改实现。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HORIZON = 480
EPS = 0.003574


def load_signals(repo: Path, demo_json: str | None):
    if demo_json:
        data = json.loads(Path(demo_json).read_text(encoding="utf-8"))
        rows = []
        for x in data["signals"]:
            if x["cls"] != 3:
                continue
            rows.append({"pivot_id": x["src"]["pivot_id"], "kind": x["kind"],
                         "bar": x["bar"], "edge": float(x["source_edge"]) if "source_edge" in x
                         else float(x["src"]["edge"]),
                         "conf": int(x["confirmed_at"]), "state": x["state"],
                         "terminal": int(x["terminal_bar"])})
        return rows
    sys.path.insert(0, str(repo / "src"))
    from chanstruct.config import ChanConfig
    from chanstruct.engine import ChanEngine
    from chanstruct.feed import CsvBarFeed

    bars = list(CsvBarFeed(str(repo / "_work" / "sh000001_1m.csv")))
    snap = ChanEngine(ChanConfig()).rebuild(bars)
    rows = [{"pivot_id": x["source"]["pivot_id"], "kind": x["kind"], "bar": x["bar"],
             "edge": float(x["source"]["edge"]), "conf": int(x["confirmed_at"]),
             "state": x["state"], "terminal": int(x["terminal_bar"])}
            for x in snap.signals if x.get("class") == 3]
    return bars, rows


def main() -> int:
    repo = Path(sys.argv[1])
    demo = sys.argv[2] if len(sys.argv) > 2 else None
    if demo:
        data = json.loads(Path(demo).read_text(encoding="utf-8"))
        bars = data["bars"]
        rows = load_signals(repo, demo)
        lows = bars["l"]
        highs = bars["h"]
    else:
        bars, rows = load_signals(repo, None)
        lows = [b.low for b in bars]
        highs = [b.high for b in bars]
    last = len(lows) - 1

    # ---- P30 显式核对 ----
    p30 = next(r for r in rows if r["pivot_id"] == 30)
    edge = p30["edge"]
    stop = min(last, p30["conf"] + HORIZON)
    first = next((j for j in range(p30["conf"] + 1, stop + 1) if highs[j] > edge), None)
    max_pen = max(highs[j] - edge for j in range(p30["conf"] + 1, stop + 1))
    print(f"P30 kind={p30['kind']} bar={p30['bar']} edge={edge:.6f} conf={p30['conf']} "
          f"stop={stop} state={p30['state']} terminal={p30['terminal']}")
    print(f"first_cross={first} pen={highs[first]-edge:.4f} "
          f"({(highs[first]-edge)/edge*100:.5f}%) max_pen={max_pen:.4f} "
          f"({max_pen/edge*100:.5f}%)")
    thr = EPS * edge
    print(f"eps={EPS*100:.4f}% threshold={thr:.4f} max<thr={max_pen < thr}")

    # ---- 0.3574% 档全量翻转 ----
    rescued, delayed, unchanged = [], [], []
    for r in rows:
        edge = r["edge"]
        stop = min(last, r["conf"] + HORIZON)
        hit = None
        for j in range(r["conf"] + 1, stop + 1):
            d = (highs[j] - edge) if r["kind"] == "sell3" else (edge - lows[j])
            if d > EPS * edge:
                hit = j
                break
        new_state = "INVALIDATED" if hit is not None else "CONFIRMED"
        new_term = hit if hit is not None else stop
        if r["state"] == "INVALIDATED" and new_state == "CONFIRMED":
            rescued.append((r["pivot_id"], new_term))
        elif r["state"] == "INVALIDATED" and new_term > r["terminal"]:
            delayed.append((r["pivot_id"], r["terminal"], new_term, new_term - r["terminal"]))
        else:
            unchanged.append((r["pivot_id"], r["state"], r["terminal"], new_state, new_term))
    print("rescued:", rescued)
    print("delayed:", delayed, "sum_delay=", sum(x[3] for x in delayed))
    print("unchanged:", unchanged)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
