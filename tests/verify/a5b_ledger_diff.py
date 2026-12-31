# -*- coding: utf-8 -*-
"""A5-b 独立校验：改前/改后账本逐字段对照（只读）。

前置（两个干净检出分别跑 demo 重建）：
    python demo/build_demo.py --out-dir /tmp/a5v_out_base     # d2e1712
    python demo/build_demo.py --out-dir /tmp/a5v_out_after    # 72f2a19

用法：
    python tests/verify/a5b_ledger_diff.py BASE_DIR AFTER_DIR

对照项：structure_hash、counts、19 条三类点 (pivot_id, kind, bar, price, state,
terminal_bar)、20 条信号、state 分布、funnel 公共键、emits_signal、开关字段。
退出码 0 表示账本零漂移（唯一允许差异：after 的 funnel 新增 g24=0）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

COUNT_KEYS = ["bis", "bis_confirmed", "segs", "segs_confirmed", "rungs",
              "pivots", "trends", "signals", "sig_confirmed", "sig_invalidated",
              "third", "third_kept"]


def load(d: str):
    root = Path(d)
    return (json.loads((root / "manifest.json").read_text(encoding="utf-8")),
            json.loads((root / "demo_data.json").read_text(encoding="utf-8")))


def thirds(data):
    return [{"pivot_id": x["src"]["pivot_id"], "kind": x["kind"], "bar": x["bar"],
             "price": round(x["price"], 2), "state": x["state"],
             "terminal_bar": x["terminal_bar"]}
            for x in data["signals"] if x["cls"] == 3]


def signals(data):
    keys = ["cls", "kind", "bar", "price", "state", "confirmed_at", "terminal_bar", "emit"]
    return [{k: x.get(k) for k in keys} for x in data["signals"]]


def main() -> int:
    bm, bd = load(sys.argv[1])
    am, ad = load(sys.argv[2])
    ok = True
    print("structure_hash base :", bm["structure_hash"])
    print("structure_hash after:", am["structure_hash"])
    ok &= bm["structure_hash"] == am["structure_hash"]
    print("hash_equal", bm["structure_hash"] == am["structure_hash"])

    cb = {k: bd["counts"][k] for k in COUNT_KEYS}
    ca = {k: ad["counts"][k] for k in COUNT_KEYS}
    print("counts base :", cb)
    print("counts after:", ca)
    ok &= cb == ca

    tb, ta = thirds(bd), thirds(ad)
    print(f"third points base={len(tb)} after={len(ta)} equal={tb == ta}")
    inv = sum(1 for x in ta if x["state"] == "INVALIDATED")
    conf = sum(1 for x in ta if x["state"] == "CONFIRMED")
    print(f"third state CONF={conf} INV={inv}")
    ok &= tb == ta and len(ta) == 19 and (conf, inv) == (9, 10)

    sb, sa = signals(bd), signals(ad)
    print(f"signals base={len(sb)} after={len(sa)} equal={sb == sa}")
    print("signal state C/I", ad["counts"]["sig_confirmed"], ad["counts"]["sig_invalidated"])
    print("S1:", [x for x in sa if x["cls"] == 1])
    print("emits all false:", all(x["emit"] is False for x in sa))
    ok &= sb == sa and len(sa) == 20 and all(x["emit"] is False for x in sa)
    ok &= (ad["counts"]["sig_confirmed"], ad["counts"]["sig_invalidated"]) == (9, 11)

    fb, fa = bd["funnel"], ad["funnel"]
    extra, missing = sorted(set(fa) - set(fb)), sorted(set(fb) - set(fa))
    common_equal = all(fb[k] == fa[k] for k in fb)
    print("funnel extra after:", extra, "missing:", missing, "common equal:", common_equal)
    print("g19-g22 base:", [fb.get(k) for k in ("g19", "g20", "g21", "g22")],
          "after:", [fa.get(k) for k in ("g19", "g20", "g21", "g22")],
          "g24:", fa.get("g24"))
    ok &= extra == ["g24"] and missing == [] and common_equal and fa.get("g24") == 0

    flag_hits = [(k, x[k]) for x in ad["signals"] for k in ("actionable", "signal_ready") if k in x]
    print("actionable/signal_ready key hits:", len(flag_hits))
    ok &= not flag_hits

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
