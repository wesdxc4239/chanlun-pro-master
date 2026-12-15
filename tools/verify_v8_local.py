# -*- coding: utf-8 -*-
"""v8.0 本地验收器（校验层 C）。

以官方 verify_v8.py 为骨架，支持 --fixture/--golden，并补齐漏洞：
  H1  事件键集合一致；事件流只含 G1
  H2  公共行 R 误差<1e-4、state 一致
  H3  不丢 pair，每 pair 行数差<=2
  H4  区间套字段齐全；nest_dir 同向；nest_contained；无锚时 nest_R=null
  H4b state 与 nest_state/checks/g2_and 必须自洽（AND 不可被 OR 冒充）
  H5  force_bar 必填且 force_bar<=confirm_bar（confirm=null 合法）
  H6  同一 pair 最多一个 TREND_BC/CONSOLIDATION_BC/BC_CANDIDATE
  H7  C 终点为窗口内趋势极值（用 fixture bars）
  H8  无 G2/G3 事件；nest_level != G3
  H9  alerts 次级别预警流单列：键集/字段/粒度/parent_state/密度
  H10 hints 3K 类背驰单列：键集/字段/3K中枢 zg>zd/不得混入 events、alerts
  L1  事件时点 |dt|<=2 告警，>2 FAIL
  密度 G1 事件 <=1/交易日且非 0
  D   信号流 STRUCTURE_ONLY 占比 <=50%
  E   五件套齐备（带 table1..diagnostics 时）
  P   前缀一致性（--prefix-csv，随机 30 个截断点）

用法：
  python tools/verify_v8_local.py --fixture F --golden G [--prefix-csv CSV] cand.json
  python tools/verify_v8_local.py --official cand.json   # 额外直调 ref/verify_v8.py
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOL = 1e-4
MAX_DT = 2
MAX_ROW_DIFF = 2
BC_STATES = ("TREND_BC", "CONSOLIDATION_BC", "BC_CANDIDATE")
NEST_STATES = ("CONFIRMED", "PARTIAL_NEST", "NO_INNER_ANCHOR")
PREFIX_CUTS = 30
PREFIX_SEED = 20261129


class Report:
    def __init__(self) -> None:
        self.items = []          # (code, ok, msg, warn)
        self.fails = 0
        self.warns = 0

    def gate(self, code: str, ok: bool, msg: str = "", warn: bool = False) -> None:
        self.items.append((code, bool(ok), msg, warn))
        if not ok:
            if warn:
                self.warns += 1
            else:
                self.fails += 1

    def warn(self, code: str, msg: str) -> None:
        self.items.append((code, True, msg, True))
        self.warns += 1

    def dump(self, info: dict) -> None:
        for code, ok, msg, warn in self.items:
            tag = "WARN" if (warn and ok) else ("PASS" if ok else "FAIL")
            print(f"[{tag}] {code}" + (f"  {msg}" if msg else ""))
        print("统计 " + json.dumps(info, ensure_ascii=False))


def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _payload(doc: dict):
    """兼容 series/events 与生产五件套 table1/table2。"""
    series = doc.get("series")
    if series is None:
        series = doc.get("table1", [])
    events = doc.get("events")
    if events is None:
        events = doc.get("table2", [])
    return series, events


def _dir_of(pair: str) -> str:
    return str(pair).rsplit("#", 1)[-1]


def _days(fixture: dict | None, cand: dict, gold_series: list) -> float:
    """v8.0 §11 定稿：分母统一 bars/240（缺 fixture 时回退 series/240）。"""
    if fixture and fixture.get("bars"):
        return max(len(fixture["bars"]) / 240.0, 1e-9)
    meta = cand.get("meta") or {}
    if meta.get("days"):
        return max(float(meta["days"]), 1e-9)
    return max(len(gold_series) / 240.0, 1e-9)


def check(cand: dict, gold: dict, fixture: dict | None,
          rep: Report) -> dict:
    cs, cs_ev = _payload(cand)
    gs, gs_ev = _payload(gold)

    # ---------------------------------------------------------------- H1
    gp = {(e["pair"], e["state"]) for e in gs_ev}
    cp = {(e["pair"], e["state"]) for e in cs_ev}
    non_g1 = [e["pair"] for e in cs_ev if str(e["pair"]).split(":")[0] != "G1"]
    if gp == cp and not non_g1:
        rep.gate("H1", True, f"事件键 {len(cp)} 个，全部 G1")
    else:
        detail = []
        if gp - cp:
            detail.append(f"缺 {sorted(gp - cp)}")
        if cp - gp:
            detail.append(f"多 {sorted(cp - gp)}")
        if non_g1:
            detail.append(f"非 G1 粒度 {non_g1}")
        rep.gate("H1", False, "；".join(detail))

    # ---------------------------------------------------------------- H2
    gm = {(r["t"], r["pair"]): r for r in gs}
    cm = {(r["t"], r["pair"]): r for r in cs}
    bad_r = bad_s = 0
    max_dr = 0.0
    for key in set(gm) & set(cm):
        a, b = gm[key], cm[key]
        if a["R"] is None or b["R"] is None:
            if a["R"] != b["R"]:
                bad_r += 1
        else:
            dr = abs(float(a["R"]) - float(b["R"]))
            max_dr = max(max_dr, dr)
            if dr > TOL:
                bad_r += 1
        if a["state"] != b["state"]:
            bad_s += 1
    rep.gate("H2", bad_r == 0 and bad_s == 0,
             f"公共行 {len(set(gm) & set(cm))}，max|dR|={max_dr:.2e}，"
             f"R超差 {bad_r}，state 差 {bad_s}")

    # ---------------------------------------------------------------- H3
    gc, cc = defaultdict(int), defaultdict(int)
    for r in gs:
        gc[r["pair"]] += 1
    for r in cs:
        cc[r["pair"]] += 1
    lost = sorted(set(gc) - set(cc))
    extra = sorted(set(cc) - set(gc))
    row_bad = [(k, gc[k], cc[k]) for k in set(gc) & set(cc)
               if abs(gc[k] - cc[k]) > MAX_ROW_DIFF]
    rep.gate("H3", not lost and not extra and not row_bad,
             f"pair {len(cc)}，丢 {lost}，多 {extra}，行数超差 {row_bad}")

    # ---------------------------------------------------------------- H4
    need = {"nest_level", "nest_R", "nest_state", "nest_dir", "nest_contained"}
    h4 = []
    for e in cs_ev:
        pair = e["pair"]
        miss = need - set(e.keys())
        if miss:
            h4.append(f"{pair} 缺 {sorted(miss)}")
            continue
        if e["nest_state"] not in NEST_STATES:
            h4.append(f"{pair} 非法 nest_state={e['nest_state']}")
        if e["nest_state"] == "NO_INNER_ANCHOR":
            if e["nest_R"] is not None:
                h4.append(f"{pair} 无锚却给 nest_R={e['nest_R']}")
            if e["nest_contained"]:
                h4.append(f"{pair} 无锚却 nest_contained=True")
        else:
            if e["nest_dir"] != _dir_of(pair):
                h4.append(f"{pair} nest_dir={e['nest_dir']} 与方向不一致")
            if not e["nest_contained"]:
                h4.append(f"{pair} 子背驰段未落入父区间")
    rep.gate("H4", not h4, "；".join(h4) or f"{len(cs_ev)} 条事件区间套字段合规")

    # ---------------------------------------------------------------- H4b
    h4b = []
    for e in cs_ev:
        pair = e["pair"]
        st, ns = e.get("state"), e.get("nest_state")
        if st == "TREND_BC" and ns != "CONFIRMED":
            h4b.append(f"{pair} TREND_BC 但 nest_state={ns}")
        if st == "BC_CANDIDATE" and ns == "CONFIRMED":
            h4b.append(f"{pair} BC_CANDIDATE 却 nest CONFIRMED")
        checks = e.get("checks")
        if isinstance(checks, dict) and checks:
            all_true = all(bool(v) for v in checks.values())
            if all_true != (ns == "CONFIRMED"):
                h4b.append(f"{pair} checks 全真={all_true} 与 nest_state={ns} 矛盾")
            for node in e.get("nest_path") or []:
                if "g2_and" in node and bool(node["g2_and"]) != all_true:
                    h4b.append(f"{pair} nest_path.g2_and={node['g2_and']} 与 "
                               f"checks 全真={all_true} 矛盾")
    rep.gate("H4b", not h4b, "；".join(h4b) or "state/nest_state/checks 自洽")

    # ---------------------------------------------------------------- H5
    h5 = []
    for e in cs_ev:
        fb, cb = e.get("force_bar"), e.get("confirm_bar")
        if fb is None:
            h5.append(f"{e['pair']} 缺 force_bar")
        if fb is not None and cb is not None and cb < fb:
            h5.append(f"{e['pair']} confirm {cb} < force {fb}")
    rep.gate("H5", not h5, "；".join(h5) or "force_bar 齐备且不晚于 confirm_bar")

    # ---------------------------------------------------------------- H6
    cnt = defaultdict(int)
    for e in cs_ev:
        if e.get("state") in BC_STATES:
            cnt[e["pair"]] += 1
    dup = {k: v for k, v in cnt.items() if v > 1}
    rep.gate("H6", not dup, f"重复背驰点 {dup}" if dup else "单实例唯一")

    # ---------------------------------------------------------------- H7
    if fixture is None:
        rep.warn("H7", "未提供 fixture，跳过 C 终点极值校验")
    else:
        bars = fixture["bars"]
        h7 = []
        for e in cs_ev:
            c0, c1 = (e.get("C") or [None, None])[:2]
            if c0 is None or c1 is None:
                h7.append(f"{e['pair']} 缺 C 区间")
                continue
            d = _dir_of(e["pair"])
            vals = [bars[t]["h" if d == "up" else "l"] for t in range(c0, c1 + 1)]
            target = max(vals) if d == "up" else min(vals)
            actual = bars[c1]["h" if d == "up" else "l"]
            if abs(target - actual) > 1e-6:
                h7.append(f"{e['pair']} C 终点 t={c1} 非窗口极值")
        rep.gate("H7", not h7, "；".join(h7) or "C 终点均为窗口趋势极值")

    # ---------------------------------------------------------------- H8
    h8 = []
    for e in cs_ev:
        if str(e["pair"]).split(":")[0] != "G1":
            h8.append(f"事件混入非 G1：{e['pair']}")
        if e.get("nest_level") == "G3":
            h8.append(f"G1→G3 跳级：{e['pair']}")
    rep.gate("H8", not h8, "；".join(h8) or "事件仅 G1，区间套未直连 G3")

    # ---------------------------------------------------------------- H9
    ca = cand.get("alerts")
    ga = gold.get("alerts", [])
    ev_keys = {e["pair"] for e in cs_ev}
    ev_by_pair = {e["pair"]: e for e in cs_ev}
    need_a = {"pair", "t", "force_bar", "confirm_bar", "granularity", "level",
              "state", "R", "parent", "parent_state", "sampled_state", "trigger"}
    h9 = []
    if not isinstance(ca, list):
        h9.append("缺 alerts 数组（次级别预警流未单列）")
        ca = []
    else:
        gkey = {(a["pair"], a["t"]) for a in ga}
        ckey = {(a["pair"], a["t"]) for a in ca}
        if gkey != ckey:
            h9.append(f"预警键缺 {sorted(gkey - ckey)} 多 {sorted(ckey - gkey)}")
        for a in ca:
            miss = need_a - set(a.keys())
            if miss:
                h9.append(f"{a.get('pair')} 缺字段 {sorted(miss)}")
                continue
            if (a["granularity"] != "G2" or a["level"] is not None
                    or a["state"] != "ALERT"):
                h9.append(f"预警粒度/状态非法：{a['pair']} "
                          f"{a['granularity']}/{a['state']}")
            if a["force_bar"] != a["t"] or a["confirm_bar"] is not None:
                h9.append(f"预警时间语义错：{a['pair']}")
            if a["pair"] in ev_keys:
                h9.append(f"预警混入 G1 事件流：{a['pair']}")
            if a["parent"] not in ev_by_pair:
                h9.append(f"预警父级不存在：{a['parent']}")
                continue
            pe = ev_by_pair[a["parent"]]
            want = "PRE_WARNING" if a["t"] <= pe["force_bar"] else pe["state"]
            if a["parent_state"] != want:
                h9.append(f"parent_state 错：{a['pair']} "
                          f"{a['parent_state']} 应为 {want}")
    days = _days(fixture, cand, gs)
    adens = len(ca) / days
    if not ca:
        h9.append("次级别预警 alerts 为空（预警通道空转）")
    if adens > 10:
        h9.append(f"次级别预警 {adens:.3f}/日 > 10（噪声）")
    per_inst: dict = {}
    for a in ca:
        per_inst[a.get("parent")] = per_inst.get(a.get("parent"), 0) + 1
    ev_inst = {e["pair"] for e in cs_ev}
    gap = sorted(p for p in ev_inst if per_inst.get(p, 0) == 0)
    if gap:
        h9.append(f"次级别预警未覆盖 G1 实例：{gap}（每个实例至少 1 条）")
    rep.gate("H9", not h9, "；".join(h9[:5]) or
             f"{len(ca)} 条预警，键集/粒度/parent_state 合规，"
             f"{adens:.3f}/日，每实例 {per_inst}")

    # ---------------------------------------------------------------- H10
    ch = cand.get("hints")
    gh = gold.get("hints", [])
    need_h = {"pair", "t", "force_bar", "confirm_bar", "granularity", "level",
              "state", "R", "center", "A", "C", "progress"}
    alert_pairs = {a["pair"] for a in ca}
    h10 = []
    if not isinstance(ch, list):
        h10.append("缺 hints 数组（3K 类背驰未单列）")
        ch = []
    else:
        ghkey = {(h["pair"], h["t"]) for h in gh}
        chkey = {(h["pair"], h["t"]) for h in ch}
        if ghkey != chkey:
            h10.append(f"3K 键缺 {sorted(ghkey - chkey)[:5]} "
                       f"多 {sorted(chkey - ghkey)[:5]}")
        for h in ch:
            miss = need_h - set(h.keys())
            if miss:
                h10.append(f"{h.get('pair')} 缺字段 {sorted(miss)}")
                continue
            if (h["granularity"] != "G3K" or h["level"] is not None
                    or h["state"] != "G3K_BC"):
                h10.append(f"3K 粒度/状态非法：{h['pair']} "
                           f"{h['granularity']}/{h['state']}")
            if h["force_bar"] != h["t"] or h["confirm_bar"] is not None:
                h10.append(f"3K 时间语义错：{h['pair']}")
            ctr = h["center"]
            if not (ctr["zg"] > ctr["zd"]):
                h10.append(f"3K 重叠区不成立（zg<=zd）：{h['pair']}")
            if h["pair"] in ev_keys or h["pair"] in alert_pairs:
                h10.append(f"3K 类背驰混入信号流：{h['pair']}")
    hdens = len(ch) / days
    if hdens > 50:
        h10.append(f"3K 类背驰 {hdens:.3f}/日 > 50（笔以下级别噪声）")
    if hdens == 0:
        h10.append("3K 类背驰 0 条（笔以下级别通道空转）")
    rep.gate("H10", not h10, "；".join(h10[:5]) or
             f"{len(ch)} 条 3K 类背驰，键集/3K中枢合规，{hdens:.3f}/日")

    # ---------------------------------------------------------------- L1
    gtime, ctime = defaultdict(list), defaultdict(list)
    for e in gs_ev:
        gtime[(e["pair"], e["state"])].append(e["t"])
    for e in cs_ev:
        ctime[(e["pair"], e["state"])].append(e["t"])
    shifts = []
    for k in set(gtime) & set(ctime):
        shifts += [b - a for a, b in zip(gtime[k], ctime[k])]
    if shifts:
        mx = max(abs(x) for x in shifts)
        if mx > MAX_DT:
            rep.gate("L1", False, f"时点偏差 {mx} > {MAX_DT}")
        elif mx > 0:
            rep.gate("L1", True, f"时点平移 {sorted(set(shifts))} 根（口径差）", warn=True)
        else:
            rep.gate("L1", True, "事件时点零偏差")
    else:
        rep.gate("L1", True, "无同键事件可比")

    # ---------------------------------------------------------------- 密度
    n_ev = sum(1 for e in cs_ev if e.get("state") in BC_STATES)
    dens = n_ev / days
    ok = (dens <= 1.0) and n_ev > 0
    rep.gate("密度", ok, f"{n_ev} 条 / {days:.2f} 交易日 = {dens:.4f}/日")

    # ---------------------------------------------------------------- D
    pts = cand.get("points")
    if pts is None:
        pts = cand.get("table3")
    if pts is None:
        pts = cand.get("signals")
    if pts is None:
        rep.warn("D", "candidate 无 points/signals 字段，跳过结构源占比")
    else:
        if not pts:
            ratio = 0.0
        else:
            ratio = sum(1 for p in pts if p.get("div_source") == "STRUCTURE_ONLY") / len(pts)
        rep.gate("D", ratio <= 0.5, f"信号流 STRUCTURE_ONLY 占比 {ratio:.3f}")

    # ---------------------------------------------------------------- E
    five = ("table1", "table2", "table3", "now", "diagnostics")
    if any(k in cand for k in five):
        miss = [k for k in five if k not in cand]
        ok = not miss and bool((cand.get("now") or {}).get("levels"))
        rep.gate("E", ok, f"缺 {miss}" if miss else "五件套齐备")
    else:
        rep.warn("E", "candidate 为 series/events 精简格式，跳过五件套完整性")

    return dict(series=len(cs), events=len(cs_ev), alerts=len(ca),
                hints=len(ch), days=round(days, 2), density=round(dens, 4),
                alert_density=round(adens, 3), hint_density=round(hdens, 3),
                alerts_per_instance=per_inst,
                pairs=len(cc), max_dR=round(max_dr, 8))


def check_prefix(csv_path: str, rep: Report) -> str:
    """前缀一致性：structure(bars[:t]) 与全量在 open_bar < t 条件下逐键一致。

    bars[:t] 的最后一根是 t-1，因此「t 时刻已可用」等价于 open_bar < t。
    只比形成期几何（idx/seg_start/zg/zd/open_bar）：end_bar/seg_end/gg/dd/end_px
    会随生长追加，属于归档字段，不参与前缀比较（规范 B 只要求对象 id 序列一致）。
    """
    if not os.path.exists(csv_path):
        rep.gate("P", False, f"CSV 不存在：{csv_path}")
        return "missing"
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from chanbei.chain import build_chain          # noqa: E402
    from chanbei.data import load_csv              # noqa: E402
    from chanbei.structure import build_structure_v8  # noqa: E402

    bars = load_csv(csv_path)
    full = build_chain(build_structure_v8(bars))
    rnd = random.Random(PREFIX_SEED)
    cuts = sorted(rnd.sample(range(300, len(bars)), PREFIX_CUTS))

    def key(c):
        return (c.idx, c.seg_start, round(c.zg, 6), round(c.zd, 6), c.open_bar)

    def usable(cs, t):
        return [key(c) for c in cs
                if c.open_bar is not None and c.open_bar < t]

    problems = []
    for t in cuts:
        part = build_chain(build_structure_v8(bars[:t]))
        for name, fc, pc in (("G2", full.g2, part.g2), ("G1", full.g1, part.g1)):
            a, b = usable(fc, t), usable(pc, t)
            if a != b:
                first = next((x for i, x in enumerate(a)
                              if i >= len(b) or x != b[i]), None)
                problems.append(f"t={t} {name} n={len(a)}/{len(b)} 首差 {first}")
    rep.gate("P", not problems,
             "；".join(problems[:3]) if problems
             else f"前缀 {len(cuts)}/{len(cuts)} 截断点 G1/G2 一致")
    return f"{len(cuts) - len(problems)}/{len(cuts)}"


def run_official(candidate: str, rep: Report) -> None:
    """直调官方 ref/verify_v8.py（不重复实现），样例对齐 ref fixture/golden。"""
    verifier = os.path.join(ROOT, "ref", "verify_v8.py")
    fx = os.path.join(ROOT, "ref", "fixture_v8.json")
    gold = os.path.join(ROOT, "ref", "golden_v8.json")
    missing = [p for p in (verifier, fx, gold) if not os.path.exists(p)]
    if missing:
        rep.warn("官方", f"缺少 {missing}，跳过官方复验")
        return
    # 官方验收器只认 series/events：先把 table1/table2 或已是 series/events 的候选归一。
    cand = _load(candidate)
    series, events = _payload(cand)
    normalized = {"series": series, "events": events,
                  "alerts": cand.get("alerts", []),
                  "hints": cand.get("hints", [])}
    fd, tmp = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(normalized, fh, ensure_ascii=False)
        cmd = [sys.executable, verifier, "--fixture", fx, "--golden", gold, tmp]
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    out = (proc.stdout or "") + (proc.stderr or "")
    print("\n---- 官方 ref/verify_v8.py ----")
    print(out.rstrip())
    print("-------------------------------")
    rep.gate("官方", proc.returncode == 0,
             "ref/verify_v8.py PASS" if proc.returncode == 0 else "ref/verify_v8.py FAIL")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="verify_v8_local",
                                 description="v8.0 本地验收器")
    ap.add_argument("candidate")
    ap.add_argument("--fixture", default=None)
    ap.add_argument("--golden", default=None)
    ap.add_argument("--prefix-csv", default=None)
    ap.add_argument("--official", action="store_true",
                    help="额外直调 ref/verify_v8.py（用 ref fixture/golden）")
    args = ap.parse_args(argv)

    if not args.golden:
        ap.error("必须提供 --golden")
    gold = _load(args.golden)
    cand = _load(args.candidate)
    fixture = _load(args.fixture) if args.fixture else None

    rep = Report()
    info = check(cand, gold, fixture, rep)
    if args.prefix_csv:
        info["prefix"] = check_prefix(args.prefix_csv, rep)
    if args.official:
        run_official(args.candidate, rep)
    info["candidate"] = os.path.basename(args.candidate)
    rep.dump(info)
    if rep.fails:
        print(f"\n结果: FAIL（{rep.fails} 项，warn {rep.warns}）")
        return 1
    print(f"\n结果: PASS（warn {rep.warns}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
