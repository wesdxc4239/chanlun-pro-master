# -*- coding: utf-8 -*-
"""A5c 零漂移对照：72f2a19 vs dc85b20 两棵树的 demo 重建逐字段比较（只读）。

前置：
    python demo/build_demo.py --out-dir /tmp/a5c_out_prev   # 72f2a19
    python demo/build_demo.py --out-dir /tmp/a5c_out_new    # dc85b20

用法：
    python tests/verify/a5c_ledger_diff.py PREV_DIR NEW_DIR

与 a5b_ledger_diff.py 区别：本轮要求 funnel 键集也完全相等（不新增 g24）。
退出码 0 表示全等。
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
    pm, pd = load(sys.argv[1])
    nm, nd = load(sys.argv[2])
    ok = True
    print("hash prev:", pm["structure_hash"])
    print("hash new :", nm["structure_hash"])
    ok &= pm["structure_hash"] == nm["structure_hash"]
    print("hash_equal", pm["structure_hash"] == nm["structure_hash"])

    cp = {k: pd["counts"][k] for k in COUNT_KEYS}
    cn = {k: nd["counts"][k] for k in COUNT_KEYS}
    print("counts prev:", cp)
    print("counts new :", cn)
    ok &= cp == cn

    tp, tn = thirds(pd), thirds(nd)
    print(f"third points prev={len(tp)} new={len(tn)} equal={tp == tn} "
          f"CONF={sum(1 for x in tn if x['state']=='CONFIRMED')} "
          f"INV={sum(1 for x in tn if x['state']=='INVALIDATED')}")
    ok &= tp == tn and len(tn) == 19

    sp, sn = signals(pd), signals(nd)
    print(f"signals prev={len(sp)} new={len(sn)} equal={sp == sn} "
          f"C/I={nd['counts']['sig_confirmed']}/{nd['counts']['sig_invalidated']}")
    print("S1:", [x for x in sn if x["cls"] == 1])
    print("emits all false:", all(x["emit"] is False for x in sn))
    ok &= sp == sn and len(sn) == 20 and all(x["emit"] is False for x in sn)

    fp, fn = pd["funnel"], nd["funnel"]
    print("funnel key sets equal:", set(fp) == set(fn),
          "values equal:", {k: fp[k] for k in fp} == {k: fn[k] for k in fn})
    print("g19-g22:", [fn.get(k) for k in ("g19", "g20", "g21", "g22")], "g24:", fn.get("g24"))
    ok &= set(fp) == set(fn) and {k: fp[k] for k in fp} == {k: fn[k] for k in fn}

    flags = [(k, x[k]) for x in nd["signals"] for k in ("actionable", "signal_ready") if k in x]
    print("actionable/signal_ready hits:", len(flags))
    ok &= not flags
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
