# -*- coding: utf-8 -*-
"""系统层审核断言：对 chanstruct 代码库 + sh000001_1m.csv 复算，核对 demo 派生链。

运行： python tools/system_audit.py [--repo REPO] [--source DEMO_JSON] [--out OUT_TXT]
输出： PASS/FAIL 列表 + 汇总；同时写 OUT（默认 docs/audit/chanops_20261226/system_audit_baseline.txt）
每条 FAIL 都对应修复方案里的一个 ID（CHK-xxx）。

入仓说明：断言体与 docs/audit/chanops_20261226/01_方案与审核/system_audit.py 一致，
仅把原脚本的相对定位（BASE/repo/chanstruct-main、BASE/source/demo_data.json）改为命令行路径参数。
"""
from __future__ import annotations

import argparse
import collections
import io
import json
import re
import sys
import time
from pathlib import Path

_DEFAULT_REPO = Path(__file__).resolve().parent.parent
_ap = argparse.ArgumentParser(description="chanstruct 系统层审核断言（65 项 CHK）")
_ap.add_argument("--repo", default=str(_DEFAULT_REPO), help="仓库根（默认：本脚本上一级目录）")
_ap.add_argument("--source", default=None,
                 help="被审 demo_data.json（默认：<repo>/docs/audit/chanops_20261226/data/demo_data.json）")
_ap.add_argument("--out", default=None,
                 help="输出 txt（默认：<repo>/docs/audit/chanops_20261226/system_audit_baseline.txt）")
_args = _ap.parse_args()

REPO = Path(_args.repo).resolve()
DEMO = Path(_args.source).resolve() if _args.source else (
    REPO / "docs" / "audit" / "chanops_20261226" / "data" / "demo_data.json")
OUT = Path(_args.out).resolve() if _args.out else (
    REPO / "docs" / "audit" / "chanops_20261226" / "system_audit_baseline.txt")
sys.path.insert(0, str(REPO / "src"))

from chanstruct.config import ChanConfig  # noqa: E402
from chanstruct.engine import ChanEngine  # noqa: E402
from chanstruct.feed import CsvBarFeed  # noqa: E402
from chanstruct.level_chain import build_level_chain  # noqa: E402
from chanstruct.segment import SegmentBuilder  # noqa: E402
# audit-only：v9 自 A5 裁定起为 LEGACY_ONLY（原地保留，仅供审计与证据复现），
# 生产主链禁止引用；本行保留用于 CHK-005/006/041 的 legacy 复现核对。
from chanstruct import divergence_v9 as v9  # noqa: E402  audit-only
from chanstruct import v9_guard  # noqa: E402
from chanstruct.types import Pivot  # noqa: E402
from dataclasses import fields as dc_fields  # noqa: E402

demo = json.load(open(DEMO, encoding="utf-8"))
bars = list(CsvBarFeed(str(REPO / "_work" / "sh000001_1m.csv")))
cfg = ChanConfig()
eng = ChanEngine(cfg, symbol="sh000001")
snap = eng.rebuild(bars)
segs = eng.segments.segments            # confirmed
cur_seg = eng.segments.current()
all_segs = segs + ([cur_seg] if cur_seg else [])
rungs = eng.rungs.rungs
pivs = eng.pivots.pivots
bis = eng.bi.bis
DP = demo["panels"][2]["pivots"]
DDIV = demo["divergences"]
DTP = demo["third_points"]

checks = []


def check(code, ok, expected, actual, detail=""):
    checks.append((code, bool(ok), expected, actual, detail))


def na(code, expected, actual, detail=""):
    """登记「不适用」：不计通过也不计失败，单独计数（2027-01-02 审计三分类裁定）。"""
    checks.append((code, None, expected, actual, detail))


def find_block(src, name):
    """返回 name 函数/类的源码块（按缩进截取），用于静态检查。"""
    m = re.search(r"^(\s*)(?:class |def )" + re.escape(name) + r"\b", src, re.M)
    if not m:
        return ""
    start = m.start()
    lines = src[start:].splitlines()
    base = len(m.group(1))
    out = [lines[0]]
    for ln in lines[1:]:
        if ln.strip() and (len(ln) - len(ln.lstrip())) <= base and not ln.lstrip().startswith(("#", '"""', "'''")):
            break
        out.append(ln)
    return "\n".join(out)


# ============================================================ A. 来源与一致性
check("CHK-001", snap.config_hash == demo["meta"]["config_hash"],
      "引擎 config_hash == demo.meta.config_hash", f"{snap.config_hash} vs {demo['meta']['config_hash']}",
      "同一 ChanConfig 默认值；config_hash 未带口径版本号")
check("CHK-002",
      len(snap.bis) == 1536 and len(all_segs) == 204 and len(pivs) == 30 and len(rungs) == 32,
      "bis=1536 segs=204 pivots=30 rungs=32（Q-01 唯一基线，2026-12-31）",
      f"bis={len(snap.bis)} segs={len(all_segs)} pivots={len(pivs)} rungs={len(rungs)}")
# Q-01（2026-12-31）：demo 源 docs/audit/** 冻结不可改（26 中枢/25 三类点为旧基线），
# 核对基准改为 PivotBuilder 30 / 19；旧「demo == PivotBuilder」相等判据作废。
check("CHK-003", len(pivs) == 30 and len(DP) == 26,
      "中枢数以 PivotBuilder 30 为准（Q-01 唯一基线）；冻结 demo 26 只作历史对照",
      f"PivotBuilder={len(pivs)} 冻结demo={len(DP)}",
      "Q-01/A1：L4 去重与按 rung 重建后 26→30；demo 为 12-26 旧基线证据，不参与对账")
# TP count
piv_tp = {p.idx: p.evidence["third_point"] for p in pivs if p.evidence.get("third_point")}
tp_signals = [s for s in snap.signals if s["class"] == 3]
check("CHK-004", len(piv_tp) == 24 and len(tp_signals) == 19 and len(DTP) == 25,
      "三类点：Pivot 证据 24 条、入账 19 条（Q-01）；冻结 demo 25 只作历史对照",
      f"piv_tp={len(piv_tp)} 入账={len(tp_signals)} 冻结demo={len(DTP)}",
      "Q-01/A5：L4 按 rung 重算后有 24 个中枢挂三类点证据，其中 5 条回抽重入剔除；"
      "入账 19 条与信号账本一致")
# v9 replay on PivotBuilder centers
parts = v9.parts_from_segments(all_segs, bars)
cs = [v9.CenterV9(idx=p.idx, level="SL2", level_num=2, part_level_num=1, part_kind=v9.SEG,
                  direction=p.direction, seg_start=p.seg_start, seg_end=p.seg_end,
                  start_bar=all_segs[p.seg_start].start.extreme_src,
                  end_bar=all_segs[p.seg_end].end.extreme_src,
                  zg=p.zg, zd=p.zd, gg=p.gg, dd=p.dd, enter_seg=p.enter_seg,
                  leave_seg=p.leave_seg, open_bar=None, close_bar=p.confirmed_at,
                  state="离开") for p in pivs]
rep = v9.detect_divergences(cs, [], parts, eng.macd)
check("CHK-005", len(rep) == len(DDIV) == 5 and all(x.kind == "CONSOLIDATION" for x in rep),
      "PivotBuilder 中枢 + v9.detect_divergences → 精确复现 demo 5 条",
      f"replicated={len(rep)} kinds={collections.Counter(x.kind for x in rep)}")

# A5 裁定（A5_SIGNED §7.2/§7.3，2026-12-30）：主链中枢只用 PivotBuilder；扫描改为
# 全 src/ 树动态遍历（v9_guard，rglob，不做包名枚举），v9 中枢数差异只作审计登记。
v9_scan = v9_guard.scan_v9_refs(REPO)
v9_cs = v9.build_centers(parts)      # audit-only：登记差异，不作判据
check("CHK-006", v9_guard.main_chain_ok(REPO)
      and getattr(v9, "LEGACY_ONLY", None) is True
      and v9.build_centers.legacy_only is True and v9.build_trends.legacy_only is True,
      "主链只用 PivotBuilder（src/ 全树 0 处引用 v9.build_centers/build_trends；v9=LEGACY_ONLY）",
      f"src_files={v9_scan['files']} {v9_scan['files_by_dir']} "
      f"hits={v9_scan['hit_count']} {v9_scan['hits'][:3]} "
      f"v9_centers={len(v9_cs)} vs PivotBuilder={len(pivs)}（仅审计登记）",
      "A5 §7.2/§7.3：扫描范围 = Path('src').rglob('*.py')，自动覆盖 chanbei 与未来新增目录；"
      "旧判据「中枢数相等」作废——两套算法封口顺序不同，编号不可互换")

# ============================================================ B. 线段层
seg_breaks = [(a.idx, b.idx, a.end.extreme_src, b.start.extreme_src)
              for a, b in zip(segs, segs[1:]) if a.end.extreme_src != b.start.extreme_src]
check("CHK-010", not seg_breaks, "线段链断点=0", f"breaks={len(seg_breaks)} {seg_breaks[:3]}",
      "segment._drain：_leading_spike 使 cur_start+=1，跳过连接笔，上一段终点与下一段起点之间留空")
seg_same = [a.idx for a, b in zip(segs, segs[1:]) if a.direction == b.direction]
check("CHK-011", not seg_same, "相邻线段同向=0", f"same={len(seg_same)} {seg_same[:6]}",
      "同上：跳 1 笔后段方向奇偶翻转，和上一段同向")
check("CHK-012", all(s.bi_count >= 3 for s in segs), "每段>=3笔", f"min={min(s.bi_count for s in segs)}")
bad_biconf = [(b.idx, b.confirmed_at, b.end.extreme_src) for b in bis
              if b.confirmed_at is not None and b.confirmed_at < b.end.extreme_src]
check("CHK-013", not bad_biconf, "笔 confirmed_at >= end.extreme_src（确认时点不早于端点）",
      f"violations={len(bad_biconf)} {bad_biconf[:3]}",
      "BiBuilder._relink_prev_end 事后改上一笔 end 但不更新 confirmed_at（例：bi104 conf=1262, end.src=1264）")
bad_segconf = [(s.idx, s.confirmed_at, s.end.extreme_src) for s in segs
               if s.confirmed_at is not None and s.confirmed_at < s.end.extreme_src]
check("CHK-014", not bad_segconf, "线段 confirmed_at >= end.extreme_src", f"violations={len(bad_segconf)}")

# ============================================================ C. 走势段 / 高一级
rung_chain_bad = [(a.idx, b.idx) for a, b in zip(rungs, rungs[1:]) if b.seg_start != a.seg_end + 1]
rung_same = [a.idx for a, b in zip(rungs, rungs[1:]) if a.direction == b.direction]
check("CHK-020", not rung_chain_bad and not rung_same and all(r.seg_count >= 3 for r in rungs),
      "走势段首尾相接+方向交替+每段>=3线段", f"breaks={len(rung_chain_bad)} same={len(rung_same)}")
check("CHK-021", all(r.confirmed_at is not None for r in rungs if not r.tentative),
      "非 tent 走势段必须有 confirmed_at", f"missing={sum(1 for r in rungs if not r.tentative and r.confirmed_at is None)}/{sum(1 for r in rungs if not r.tentative)}",
      "RungBuilder.rebuild 全部写 confirmed_at=None；confirmed 语义只落在 cut.status")
bad_state = [r.idx for r in rungs if r.state == "未确认" and not r.tentative]
check("CHK-022", not bad_state, "state=未确认 仅限 tentative 段",
      f"未确认但 tentative=False: {len(bad_state)} {bad_state}",
      "Rung.state 由 cut.status 决定、tentative 只看最后一段，两套确认语义混用")
check("CHK-023", rungs[-1].seg_end < len(segs),
      "rung 不应引用未确认线段", f"last rung seg_end={rungs[-1].seg_end} confirmed_segs={len(segs)}",
      "Engine.snapshot 把 current() tent 段拼进 rung_segs 再 RungBuilder.rebuild，pivots 却只用 confirmed 段")

# 高一级（无 snapshot 字段；两条路径结果不同）
snap_has_upper = "upper" in snap.to_dict()
check("CHK-024", snap_has_upper, "StructureSnapshot 含 upper（高一级走势段）", f"keys={list(snap.to_dict().keys())}",
      "高一级走势段不在系统快照/引擎内，由 _work/make_struct_report.py 事后用 level_chain 拼装")
lc = build_level_chain(eng.inclusion.merged, eng.bi.bis, segs, rungs)
# 高一级走势段只走引擎唯一 Builder，审查脚本不得自行拼装第二条路径。
from chanstruct.level_chain import build_upper  # noqa: E402
up_objs = build_upper(rungs)
check("CHK-025", len(lc["upper"]) == len(up_objs) == 2,
      "day: level_chain.upper 与唯一 Builder（build_upper）数量一致=2",
      f"level_chain.upper={len(lc['upper'])} builder={len(up_objs)}",
      "两处都调用 build_upper；不再有“报告脚本另拼一条路径”")
cov_end = up_objs[-1].end.extreme_src if up_objs else None
check("CHK-026", cov_end is not None and cov_end >= rungs[-1].end.extreme_src,
      "高一级走势段覆盖到最后一个走势段终点",
      f"upper_end={cov_end} last_rung_end={rungs[-1].end.extreme_src} uncovered_ratio={(rungs[-1].end.extreme_src - (cov_end or 0))/rungs[-1].end.extreme_src:.1%}",
      "build_upper 显式补一根覆盖到末段的尾段，且只允许最后一根 tentative")

# ============================================================ D. 中枢与嵌套
piv_not_in_rung = [p.idx for p in pivs if not any(r.seg_start <= p.seg_start and p.seg_end <= r.seg_end for r in rungs)]
g4_v = snap.cross_rung_violations
check("CHK-030", not g4_v,
      "G4：非升级中枢核心+延伸 ⊆ 单一走势段；升级中枢可跨段",
      f"violations={len(g4_v)} {g4_v[:3]}",
      "REBASELINE A1-1.4-20261229：默认 center⊆rung，唯一例外 level_up 且 seg_count>=9；"
      "rung1(sample_start)/tentative_tail 不参与违规")
rung_bad = [r.idx for r in rungs
            if not (r.center_count >= 1 or r.covered_by
                    or r.boundary in ("sample_start", "tentative_tail"))]
check("CHK-031", not g4_v and not rung_bad,
      "G4 + 走势段不变量：center_count>=1 或 covered_by 非空 或边界豁免",
      f"violations={len(g4_v)} rung_without_center={rung_bad}",
      "REBASELINE PR1.5-1B-6-20261229：sub_of_center 口径废弃，改 covered_by（1..2 成员）；"
      "rung1 center_count=0(boundary=sample_start, counted=false)")
piv_field_bad = []
for p in pivs:
    ev = p.evidence
    if abs(min(ev["range_hi"]) - p.zg) > 1e-6 or abs(max(ev["range_lo"]) - p.zd) > 1e-6:
        piv_field_bad.append((p.idx, round(p.zg, 2)))
    if ev.get("price_basis") != "range":
        piv_field_bad.append(("basis", p.idx))
    if "struct_hi" not in ev or "g" not in ev:
        piv_field_bad.append(("struct", p.idx))
check("CHK-032", not piv_field_bad,
      "Pivot.zg/zd == range_hi/range_lo（区间极值，同源）",
      f"mismatch={len(piv_field_bad)} {piv_field_bad}",
      "A2：zg/zd/gg/dd 全用原始K high/low；struct_hi/lo（旧 g/d）只作锚点/方向/展示，禁止与 range 混比")
# leave_seg semantic
leave_first = [p.idx for p in pivs if p.leave_seg is not None and p.evidence.get("third_point", {}).get("seg") != p.leave_seg]
check("CHK-033", not leave_first, "每条封口中枢 leave_seg == third_point.seg",
      f"violations={len(leave_first)}",
      "事实如此（tests/test_pivot.py 锁定）；说明 leave_seg 的真实语义=三类点封口/回抽段")
leave_bad = [p.idx for p in pivs
             if p.leave_seg is not None and not p.evidence.get("third_point")]
check("CHK-034", not leave_bad, "state 两态不变量：leave_seg ⇒ third_point（0 违反）",
      f"violations={len(leave_bad)} {leave_bad[:6]}",
      "2026-12-31 发起人裁定 A：state 只保留「延伸/破坏」，离开是事件；"
      "旧「leave_seg 必须沿自身方向越界」判据作废（leave_seg 语义=三类点封口/回抽段）")
# level vocabulary
lv_names = {p.level for p in pivs} | {r.level for r in rungs} | {s.level for s in segs}
check("CHK-035", lv_names <= {"L1", "L2", "L3", "L4"} and "L4" in lv_names,
      "统一级别枚举（口径 §0.2：L1 笔/L2 线段/L3 走势段/L4 高一级）",
      f"engine level strings={sorted(lv_names)}",
      "A1：线段中枢 L3，seg_count>=9 升级 L4；走势段 L3；周期名只作显示")

# ============================================================ E. 背驰 / 买卖点
led = snap.divergences
led_bad = [d for d in led if d.get("kind") not in ("TREND", "PAN")]
check("CHK-040", not led_bad and len(led) <= 19 and len(rep) == 5,
      "背驰账本按 A3+A6 重建（≤19 条），v9 的 5 条只作 legacy 归档比对",
      f"engine ledger={len(led)} (TREND={sum(1 for d in led if d['kind']=='TREND')}, "
      f"PAN={sum(1 for d in led if d['kind']=='PAN')}) vs legacy v9={len(rep)}",
      "REBASELINE PR2-A-20261229：旧 97 条（divergence.py 线段级口径）整体归档 deprecated，不再与 v9 的 5 条逐条比对")
v9_bad = []
for d in DDIV:
    c = pivs[d["center"] - 1]
    b = d["back"]
    beyond = (b["ep"] > c.zg) if d["dir"] == "up" else (b["ep"] < c.zd)
    if not beyond:
        v9_bad.append(d["i"])
check("CHK-041", len(v9_bad) == 2,
      "v9 legacy 结构门差异登记：2/5 不越界（LEGACY_ONLY，不作主链判据）",
      f"legacy_violations={len(v9_bad)}/5 {v9_bad}",
      "A5：v9 已标 LEGACY_ONLY，仅作证据复现；差异数写死为 2，主链以 PivotBuilder/chanbei 为准")
gate_fail = [d["i"] for d in DDIV if (d["r_area"] is not None and d["r_area"] > 1.0) or (d["macd_half_ok"] is False)]
check("CHK-042", len(gate_fail) == 4 and all(d["state"] == "CONFIRMED" for d in DDIV),
      "v9 legacy CONFIRMED 未过 MACD 门登记：4/5（LEGACY_ONLY，不作主链判据）",
      f"legacy_gate_fail={len(gate_fail)}/5 {gate_fail}",
      "A5：v9 仅判 confirm_bar 是否存在，DIF/DEA 不参与；差异数写死为 4，主链五门见 CHK-045/046")
# invalidation
inv_bad = []
for d in DDIV:
    v = d["verdict1"]
    if d["dir"] == "down":
        hit = next((i for i in range(v, len(bars)) if bars[i].low < d["price"]), None)
    else:
        hit = next((i for i in range(v, len(bars)) if bars[i].high > d["price"]), None)
    if hit is not None:
        inv_bad.append((d["i"], hit, None if hit is None else hit - v))
check("CHK-043", len(inv_bad) == 5,
      "v9 legacy 无失效状态机登记：5/5 事后越过失效价仍 CONFIRMED（LEGACY_ONLY）",
      f"legacy_invalidated_but_CONFIRMED={len(inv_bad)}/5 {inv_bad}",
      "A5：v9 无状态机/持久化，invalidation 只是字符串；差异数写死为 5，主链见 CHK-043 对应 G19 四字段")
dup = []
for d in DDIV:
    b = d["back"]
    same = [t for t in DTP if b["s1"] <= t["src1"] <= b["e1"]]
    if same:
        dup.append((d["i"], same[0]["i"], same[0]["src1"]))
check("CHK-044", len(dup) == 5,
      "v9 legacy 背驰与三类点同锚回抽段登记：5/5（LEGACY_ONLY）",
      f"legacy_duplicated_with_third_point={len(dup)}/5 {dup}",
      "A5：v9 与三类点读同一个 leave_seg 且无互斥表；差异数写死为 5，主链见 S1-R2 去重键")
# engine's own signal layer
sig_kinds = collections.Counter(s['kind'] for s in snap.signals)
tp_n = len(piv_tp)
sig_rep = snap.signals_report
sfun = sig_rep["funnel"]
kept = sig_kinds.get("buy3", 0) + sig_kinds.get("sell3", 0)
check("CHK-045", kept == sfun["third_kept"] and kept + sfun["third_dropped"] == tp_n,
      "三类点：保留数 = buy3+sell3，保留+剔除 = 三类点总数（S1-R2：L4 回抽重入剔除）",
      f"buy3+sell3={kept} kept={sfun['third_kept']} dropped={sfun['third_dropped']} of {tp_n}; "
      f"signals={dict(sig_kinds)}",
      "REBASELINE PR2-S1R2-20261229：L4 三类点改按 rung 端点重算，回抽重入中枢的 5 条进 "
      "signal_rejects(pullback_reentered)，不再一枢一条机械外推")
check("CHK-080", sfun["g19"] == 0,
      "G19 四字段：position_bar==born_at、confirmed_at==源段 c1、born<=confirmed<=verdict",
      f"g19={sfun['g19']}",
      "REBASELINE PR2-S1R2：违反即抛 ValueError；funnel.g19 记录违例条数")
check("CHK-081", sfun["g20"] == 0 and sfun["duplicate_third"] == 0
      and sfun["anchor_not_level_end"] == 0,
      "G20 一枢一点 + 锚点级别端点（L3 线段 / L4 rung）",
      f"g20={sfun['g20']} dup={sfun['duplicate_third']} anchor_not_level_end={sfun['anchor_not_level_end']} "
      f"third={kept} pivots_with_seal={sfun['pivots_with_seal']}",
      "REBASELINE PR2-S1R2：去重键改 pivot_id；L4 三类点混用线段端点即 anchor_not_level_end")
check("CHK-082", sfun["g21"] == 0 and sfun["buy_born_on_up_trend"] == 0
      and sfun["sell_born_on_down_trend"] == 0,
      "G21 方向：上行趋势顶背驰只出 S1、下行底背驰只出 B1",
      f"g21={sfun['g21']} buy_on_up={sfun['buy_born_on_up_trend']} "
      f"sell_on_down={sfun['sell_born_on_down_trend']}",
      "REBASELINE PR2-S1R2：禁止反号；funnel 计数必须为 0")
check("CHK-083", sfun["g22"] == 0 and sfun["pan_rows"] == sfun["accepted_pan"]
      and sfun["duplicate_pan"] == 0
      and all(x.get("tier") == 4 and x.get("emits_signal") is False
              for x in snap.signals if x.get("tier") == 4),
      "G22 PAN tier=4：无一类点衍生、emits_signal 仍 false、漏斗与 div_rejects 双向对账",
      f"g22={sfun['g22']} pan_rows={sfun['pan_rows']} accepted_pan={sfun['accepted_pan']} "
      f"pan_types={sfun['pan_types']} by_reason={sfun['pan_by_reason']} "
      f"dup={sfun['duplicate_pan']}",
      "REBASELINE PR2-A4B2：PAN 只入 tier=4 watch；原因码族 no_center/still_in_center/"
      "no_new_extreme/not_in_chain/force_fail_gate/macd_undefined/no_departure_window")
check("CHK-084", sfun.get("pan_branch_status") in ("UNVERIFIED", "VERIFIED")
      and isinstance(sfun.get("pan_branch_verified"), bool),
      "PAN K2 分支状态字段存在（pan_branch_status / pan_branch_verified）",
      f"status={sfun.get('pan_branch_status')} verified={sfun.get('pan_branch_verified')}",
      "A4b-②B：K2 分支标 UNVERIFIED，首条真实 K2 走通后再翻 true")
v9_scan_full = v9_guard.scan_v9_refs(REPO)
check("CHK-085", v9_guard.main_chain_ok(REPO),
      "G25 单列：src/ 全树 0 处引用 v9 构建器（AST + 变异双红）",
      f"src_files={v9_scan_full['files']} {v9_scan_full['files_by_dir']} "
      f"hits={v9_scan_full['hit_count']}",
      "D-3（2026-12-31）：与 CHK-006 同源（共用 v9_guard.main_chain_ok），差异="
      "CHK-006 另验主链 PivotBuilder + LEGACY_ONLY 标志；G25 另有 "
      "tests/invariants/test_legacy_v9.py 两条 tmp_path 变异双红")
engine_trend_div = [d for d in snap.divergences if d["kind"] == "TREND"]
leave_hit = sum(1 for d in engine_trend_div
                if d.get("c_source") in ("depart_seg", "last_absorbed"))
check("CHK-046", leave_hit == len(engine_trend_div),
      "每条 TREND 背驰的 c 必须取 B 的引用位（depart_seg / last_absorbed）",
      f"on_ref_slot={leave_hit}/{len(engine_trend_div)}",
      "REBASELINE PR2-A-20261229：A6 候选序 depart_seg→last_absorbed；禁止 _same_dir_ref/跨段拼/用 a 代 b")
# trend relation
rel_zd = collections.Counter()
for a, b in zip(pivs, pivs[1:]):
    rel_zd["up" if b.zd > a.zg else "down" if b.zg < a.zd else "overlap"] += 1
rel_v9 = collections.Counter(v9.center_relation(a, b) for a, b in zip(cs, cs[1:]))
trend_cnt = sum(1 for t in snap.trends if t["kind"] == "trend")  # R-TREND：真趋势链数
check("CHK-047", trend_cnt > 0 or all(v == "overlap" for v in rel_zd.values()),
      "按口径 D4（ZD/ZG 分离）至少形成 1 条多中枢趋势",
      f"ZD/ZG sep={dict(rel_zd)} but trends: engine multi-center=0/total26, v9 relation={dict(rel_v9)}",
      "engine trend._bands_overlap 与 v9 center_relation 都用 [DD,GG] 判分离；D4 要求 [ZD,ZG]；26 个中枢被压成 26 条单中枢盘整")

# ============================================================ F. 状态 / 回放 / 接口
sig_fields = set()
if snap.signals:
    sig_fields = set(snap.signals[0].keys())
check("CHK-050", {"state", "invalidated_at"} <= sig_fields,
      "信号对象含 state / invalidated_at / 失效价",
      f"signal fields={sorted(sig_fields)}",
      "Signal 只有 kind/price/bar/confidence/evidence；无状态机")
_sd0 = snap.to_dict()
_future_guard = False
try:
    snap.state_at(snap.cursor + 1)
except ValueError:
    _future_guard = True
_view0 = snap.state_at(snap.cursor)
check("CHK-051", {"as_of", "cursor"} <= set(_sd0)
      and _sd0["cursor"] == _sd0["bar_count"] - 1
      and _sd0["as_of"] == _sd0["last_dt"]
      and _future_guard
      and _view0["cursor"] == _sd0["cursor"]
      and len(_view0["signals"]) == len(snap.signals),
      "快照带 as_of/cursor，state_at(cursor) 时点回放不泄漏未来",
      f"cursor={_sd0['cursor']} as_of={_sd0['as_of']} future_guard={_future_guard} "
      f"signals@cursor={len(_view0['signals'])}/{len(snap.signals)}",
      "CHK-051 修复（2026-12-31）：引擎自带 stateAt；cursor 越界抛 ValueError；"
      "回放对象按 start/end/born/confirmed 与四字段事件截断，结论时点由快照给出")

# state_dict / load_state
sd = eng.state_dict()
js = json.dumps(sd)
t0 = time.time()
e2 = ChanEngine.load_state(sd)
dt_load = time.time() - t0
src_engine = (REPO / "src" / "chanstruct" / "engine.py").read_text(encoding="utf-8")
blk = find_block(src_engine, "load_state")
uses_snapshot = "state[\"snapshot\"]" in blk or "state['snapshot']" in blk
check("CHK-052", uses_snapshot,
      "load_state 使用 state['snapshot']（或增量事件）恢复，不重放全量 bars",
      f"state={len(js)/1e6:.1f}MB bars={len(sd['bars'])} load={dt_load:.2f}s uses_state_snapshot={uses_snapshot}",
      "2026-12-31 修复：load_state 直接消费 state['snapshot']（不逐根 update），"
      "snapshot() 原样还原；恢复后再来新 bar 才物化重放。find_block 支持缩进方法块")

# static gates & packaging
src_dir = REPO / "src"
call_sites = []
for f in src_dir.rglob("*.py"):
    txt = f.read_text(encoding="utf-8")
    for m in re.finditer(r"assert_level_contract\s*\(", txt):
        line = txt[:m.start()].count("\n") + 1
        if not txt.splitlines()[line - 1].lstrip().startswith("def "):
            call_sites.append(f"{f.name}:{line}")
check("CHK-053", bool(call_sites), "生产链路调用 assert_level_contract（级别契约门）",
      f"call_sites={call_sites}",
      "2026-12-31 修复：新增 src/chanstruct/level_contract.py（笔 level=null / 中枢=构件+1 / "
      "走势=所含最高中枢；走势段标签属 A8 只查合法性），在 engine.snapshot() 出口执行，"
      "跨级不一致抛 ValueError；反例见 tests/invariants/test_level_contract.py")
lc_src = (src_dir / "chanstruct" / "level_chain.py").read_text(encoding="utf-8")
hard_ok = lc_src.count('"ok": True')
check("CHK-054", hard_ok == 0, "不变量结果必须由实算得出",
      f"level_chain 硬编码 'ok': True 次数={hard_ok}",
      "2026-12-31 修复：四条 invariants 改为按实算填 ok/missing（本样本 "
      "checked=1535/203/32/5，missing 全 0）；level_chain 算法未动（A1 仅审计）")
demo_builder = list(REPO.rglob("build_demo.py"))
check("CHK-055", bool(demo_builder), "仓库内含 demo 构建脚本（build_demo.py）",
      f"found={[str(p.relative_to(REPO)) for p in demo_builder]}",
      "zip 交付只有 html+json；demo 由外部未入库脚本生成，无法审计/复跑/回归")
chanbei_imports = sum(1 for f in (src_dir / "chanbei").glob("*.py")
                      if "chanstruct" in f.read_text(encoding="utf-8"))
na("CHK-056", "不适用：chanbei 为独立 v8 内核，不在结构基线范围内",
   f"chanbei files importing chanstruct={chanbei_imports}",
   "2027-01-02 发起人裁定：维持「不适用」，不计失败；chanstruct 结构基线只覆盖 src/chanstruct。"
   "复核条件：若 chanbei 改为复用 chanstruct 结构层，本条自动恢复为可判")
cli_src = (src_dir / "chanstruct" / "cli.py").read_text(encoding="utf-8")
check("CHK-057", ("或 .html" not in cli_src) and (".html" in cli_src)
      and ("build_demo.py" in cli_src) and ("write_html" not in cli_src),
      "chanstruct run 诚实化：--out 只写 JSON，*.html 显式报错并指向 demo/build_demo.py",
      f"help_html_claim={'或 .html' in cli_src} error_branch={'.html' in cli_src} "
      f"points_to_demo={'build_demo.py' in cli_src} write_html={'write_html' in cli_src}",
      "2026-12-31 采「诚实化」方案：不实现第二套 HTML（页面统一走 demo/build_demo.py + demo/template.html）")
cfg_fields = {f.name for f in dc_fields(ChanConfig)}
check("CHK-058", any("version" in x or "spec" in x for x in cfg_fields),
      "ChanConfig 带口径版本/schema 版本字段（防止口径漂移）",
      f"fields_with_version={[x for x in cfg_fields if 'version' in x or 'spec' in x]}",
      "config_hash 只哈希参数值；口径改版后旧 config 哈希不变，无法识别输出对应哪版口径")

# ============================================================ G. 口径一致（静态）
pivot_src = (src_dir / "chanstruct" / "pivot.py").read_text(encoding="utf-8")
rungs_src = (src_dir / "chanstruct" / "rungs.py").read_text(encoding="utf-8")
check("CHK-059", "3-3 分组" not in rungs_src and "end = j + 2" not in rungs_src,
      "rungs.py 停用 3+3 机械插点（口径 v2.1 §4.4）",
      f"3-3 present={'3-3 分组' in rungs_src}, block present={'end = j + 2' in rungs_src}",
      "_split_pivots L211-217 仍按 3 段一组机械切分；口径已明确停用并以特征序列分型为唯一切点")
check("CHK-060", "if zg > zd and" not in pivot_src,
      "PivotBuilder 允许零宽中枢 zd<=zg（口径 §5.1 / P0）",
      f"rejects_equal={'if zg > zd and' in pivot_src}",
      "2026-12-31 修复：pivot.py:272 改 `zg >= zd`；零宽 fixture 见 "
      "tests/unit/structure/test_zero_width_pivot.py（旧实现 0 中枢 / 新实现 1 中枢，"
      "并含 ZG<ZD 仍须拒绝的反例）；本样本零宽 0 个，账本 30 不变")
check("CHK-061", "forced" in rungs_src or "audit_events" in rungs_src,
      "rungs._normalize 的强制覆盖/同向合并写入 audit_events",
      f"has_forced_flag={'forced' in rungs_src} has_audit_events={'audit_events' in rungs_src}",
      "_normalize L318-321 直接改 start/i0/direction（按净价重算方向），静默覆盖特征序列结果，无事件可追溯")
test_rungs = (REPO / "tests" / "test_rungs.py").read_text(encoding="utf-8")
check("CHK-062", 'p0["seg_start"] < rs[0]["seg_end"] < p0["seg_end"]' not in test_rungs,
      "回归基线不锁定「中枢横跨走势段」单一旧方言（按 pen_mode 分档断言）",
      f"test_rungs locks single cross-rung={'p0[\"seg_start\"] < rs[0][\"seg_end\"] < p0[\"seg_end\"]' in test_rungs}",
      "C 表 2026-12-31：跨段关系改为分档断言（old 跨段=True / new 不跨段），"
      "不再把单一写法写成全局方言")

# ============================================================ F. A1 / A2（2026-12-28）
up_centers = [p for p in pivs if p.level_up]
check("CHK-063",
      len(up_centers) == 7 and all(
          p.seg_count >= 9 and p.level == "L4" and p.upgraded_from == "L3"
          and p.upgrade_rule == "seg_count>=9" for p in up_centers),
      "A1：任何中枢 seg_count>=9 都升级 L4（单对象，去重后共 7 个）",
      f"upgraded={[(p.idx + 1, p.seg_count) for p in up_centers]}",
      "REBASELINE A1-1.4-20261229 / PR1.5-1B-6：P44/P49/P58 与 P20/P4/P24、P34 与 P5 "
      "均为同一中枢被建两次，删除后 L4 10→7、总账 35→30")
g4 = snap.cross_rung_violations
check("CHK-064",
      len(g4) == 0,
      "A1/G4：按段内重建 + 去重后 cross_rung_violations = 0",
      f"violations={len(g4)} centers={[v['center'] for v in g4]}",
      "REBASELINE A1-1.4-20261229 / PR1.5-1B-5：16 个未升级跨段按 rung 切片重建；"
      "7 个升级中枢保持单对象；rung1 记 sample_start 不计数")
check("CHK-065",
      all(p.evidence.get("price_basis") == "range" for p in pivs),
      "A2：全部中枢判定价源 = range（原始K high/low）",
      f"bases={sorted({p.evidence.get('price_basis') for p in pivs})}",
      "struct_hi/lo 仅锚点/方向/展示；同一判定两端必须同为 range")
# ---- PR1.5-1B-5（2026-12-29 裁定）：G6 / owned_by / dedupe
g6 = snap.same_level_overlap_violations
check("CHK-066", len(g6) == 0,
      "G6：同级别中枢线段区间 [c0,c1] 不相交（边界相接允许）",
      f"same_level_overlap_violations={len(g6)} {g6[:3]}",
      "REBASELINE PR1.5-1B-5：同一中枢被建两次已删除（P44/P49/P58）；"
      "合法关系只保留 sub_of_center / seq / extend / extend_upgrade")
counted = [p for p in pivs if p.sub_of_center is None]
l4_ids = {p.idx + 1 for p in counted if p.level_up}
owned_bad, owner_seen = [], {}
for i, s in enumerate(all_segs):
    ob = getattr(s, "owned_by", None)
    if ob is None:
        continue
    if i in owner_seen:
        owned_bad.append(("dup", i, owner_seen[i], ob))
    owner_seen[i] = ob
    if ob not in l4_ids:
        owned_bad.append(("no_l4", i, ob))
for p in counted:
    if not p.level_up:
        continue
    close = p.evidence.get("close_seg", p.seg_end)
    for i in range(p.seg_start, close + 1):
        if owner_seen.get(i) != p.idx + 1:
            owned_bad.append(("miss", i, p.idx + 1))
check("CHK-067", not owned_bad,
      "R-COVER：L4 吸收段 owned_by 唯一且覆盖核心+延伸（不含进入段）",
      f"owned_segs={len(owner_seen)} l4={sorted(l4_ids)} bad={owned_bad[:5]}",
      "REBASELINE PR1.5-1B-5：enter 可为 owned 段，但不得算作本中枢吸收段")
sub_bad = [(p.idx + 1, p.sub_of_center) for p in pivs
           if p.sub_of_center is not None and p.sub_of_center not in l4_ids]
sub_bad += [("rung", r.idx, r.sub_of_center) for r in rungs
            if r.sub_of_center is not None and r.sub_of_center not in l4_ids]
check("CHK-068", not sub_bad,
      "sub_of_center 必须指向存在的 L4",
      f"bad={sub_bad}",
      "REBASELINE PR1.5-1B-5：删除 P44/P49/P58 后 R7→4 R21→20 R27→24")
spans_bad = [p.idx + 1 for p in counted if p.level_up and p.spans_rungs
             and p.spans_rungs != list(range(p.spans_rungs[0], p.spans_rungs[-1] + 1))]
dedupe = {e.get("removed"): e for e in snap.dedupe_events if e.get("removed")}
check("CHK-069",
      not spans_bad and "P34" in dedupe and "P44" in dedupe and
      dedupe["P34"]["kept"] == "P5"
      and dedupe["P34"]["reason"] == "duplicate_core_shift+cross_level"
      and dedupe["P34"]["core_removed"] == [34, 36]
      and dedupe["P34"]["core_kept"] == [35, 37]
      and dedupe["P34"]["same_zg_zd"] == [3838.47, 3813.33]
      and len(counted) == 30,
      "L4 spans 连续 + dedupe.removed(P34, kept=P5) + 账本 30（23 L3 + 7 L4）",
      f"spans_bad={spans_bad} dedupe={sorted(k for k in dedupe if k)} "
      f"counted={len(counted)} l3={sum(1 for p in counted if p.level == 'L3')}",
      "REBASELINE PR1.5-1B-6-20261229：P34 为跨级重复（L3 伪装），删除后 31→30，"
      "差额=P46（R29 自由段仅 seg180，181-184 已 owned by P26）")
# ---- PR1.5-1B-6（P-1/P-2/P-3）：段级 R-COVER / G7 / 同签名扫描
g7 = snap.l3_l4_overlap_violations
check("CHK-070", len(g7) == 0 and not [p for p in pivs if p.sub_of_center is not None],
      "G7：L3 与 L4 线段区间不相交，且 L3 不吸收 owned 段",
      f"l3_l4_overlap_violations={len(g7)} {g7[:3]}",
      "REBASELINE PR1.5-1B-6：L3 只在 free 段重建；sub_of_center 口径废弃，改 covered_by")
cover_bad = []
for r in rungs:
    if not (0 <= len(r.covered_by) <= 2):
        cover_bad.append((r.idx, "member_count", r.covered_by))
    for cid in r.covered_by:
        if cid not in l4_ids:
            cover_bad.append((r.idx, "missing_l4", cid))
        elif not any(getattr(all_segs[i], "owned_by", None) == cid
                     for i in range(r.seg_start, min(r.seg_end, len(all_segs) - 1) + 1)):
            cover_bad.append((r.idx, "no_owned_seg", cid))
covered_rungs = [r.idx for r in rungs if r.center_count == 0 and r.covered_by]
check("CHK-071", not cover_bad and len(covered_rungs) == 12,
      "P-1：covered_by 只指向真实占用本段线段的 L4，覆盖 rung 12 条",
      f"covered={covered_rungs} bad={cover_bad[:5]}",
      "REBASELINE PR1.5-1B-6：不变量改为 center_count>=1 OR covered_by 非空 OR 边界")
g8 = snap.ref_owned_violations
tc = snap.trend_chain_violations
tl = snap.trends_by_level
g9 = snap.chain_membership_violations
mem = snap.chain_membership
check("CHK-076", len(g9) == 0 and mem["membership_conflicts"] == 0 and not mem["missing"]
      and len(snap.trends) == 19
      and len(snap.chain_turns) >= 1
      and all(t["kept_by"] == "prev" for t in snap.chain_turns),
      "G9（R-TURN）：链成员互斥、每中枢恰属 1 链、转折中枢归前链",
      f"chain_violations={len(g9)} conflicts={mem['membership_conflicts']} "
      f"missing={mem['missing']} chains={len(snap.trends)} "
      f"turns={[t['turn_center'] for t in snap.chain_turns]}",
      "REBASELINE PR1.5-1B-9-20261229：前链优先（左→右贪心），取消长链优先")
check("CHK-075", len(tc) == 0 and set(tl) == {"L3", "L4"}
      and sum(1 for t in snap.trends if t["kind"] == "trend") == 10
      and sum(1 for t in snap.trends if t["kind"] == "consolidation") == 9
      and sum(len(t["pivots"]) for t in snap.trends) == len(pivs),
      "R-TREND：趋势链同级/相邻/分离/同向，级别隔离，30 中枢全部归链",
      f"trend_chain_violations={len(tc)} switch={snap.trend_reject_stats} "
      f"L3={len(tl['L3'])} L4={len(tl['L4'])}",
      "REBASELINE PR1.5-1B-8-20261229：方向改取分离方向（sep_up/sep_dn），"
      "enter 方向只作 strict_a_match 诊断；L4 夹在两 L3 之间不得跨级成链")
check("CHK-073", len(g8) == 0 and snap.ref_owned_count >= 3,
      "G8（R-REF）：封口/进入/离开段只读引用，owner 与全局 owned_by 一致",
      f"ref_owned_violations={len(g8)} ref_owned_count={snap.ref_owned_count} {g8[:2]}",
      "REBASELINE PR1.5-1B-7-20261229：引用不进 seg_count/GG/DD，不写 owned_by，不产生 dedupe 事件")
seal_refs = [p for p in pivs if p.evidence.get("seal_seg_owner")]
check("CHK-074", len([p for p in pivs if p.evidence.get("third_point")]) == 24
      and len(seal_refs) == 3 and all(
          (p.evidence.get("third_point") or {}).get("seg") + 1 == p.evidence["seal_seg_owner"]["seg"]
          for p in seal_refs),
      "R-REF：seal_seg_owner 字段扫描（3 个）逐个确认三类点；全账本三类点 24",
      f"tp={len([p for p in pivs if p.evidence.get('third_point')])} "
      f"seal_owners={[(p.idx + 1, p.evidence['seal_seg_owner']['seg']) for p in seal_refs]}",
      "REBASELINE PR1.5-1B-7：P22 sell3@153 恢复（段属 P23）；P33/P4 同型确认")
check("CHK-072", snap.signature_groups == [],
      "P-3：按 (round(zg,2), round(zd,2)) 分组后无重复签名",
      f"signature_groups_duplicated={len(snap.signature_groups)} "
      f"{snap.signature_groups[:2]}",
      "REBASELINE PR1.5-1B-6：同签名（同 level 或跨 level）必须全部复核")


# ============================================================ 输出
lines = []
passed = failed = not_applicable = 0
for code, ok, exp, act, detail in checks:
    tag = "PASS" if ok is True else ("N/A" if ok is None else "FAIL")
    if ok is True:
        passed += 1
    elif ok is None:
        not_applicable += 1
    else:
        failed += 1
    lines.append(f"[{tag}] {code}  {exp} | {act}" + (f" | {detail}" if detail else ""))
lines.append("")
lines.append(f"SUMMARY: {len(checks)} checks, PASS {passed}, FAIL {failed}, NA {not_applicable}")
lines.append("FAIL codes: " + (" ".join(c for c, ok, *_ in checks if ok is False) or "(none)"))
lines.append("NA codes: " + (" ".join(c for c, ok, *_ in checks if ok is None) or "(none)"))
text = "\n".join(lines) + "\n"
io.open(OUT, "w", encoding="utf-8", newline="\n").write(text)
sys.stdout.reconfigure(encoding="utf-8")
print(text)
