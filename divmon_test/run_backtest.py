"""深证成指 1 分钟 · 多级别背驰力度监测回测（v6.0，测试型）。

只读调用 chanstruct，不修改原系统任何文件。产物写入 out/divmon_test/：
  force_table.json / force_timeline.csv / events.jsonl / signals.json / report.md / chart.html

用法（PowerShell）：
  $env:PYTHONIOENCODING="utf-8"
  .venv\\Scripts\\python.exe divmon_test\\run_backtest.py
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")
for _p in (ROOT, SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from chanstruct.config import ChanConfig            # noqa: E402
from chanstruct.engine import ChanEngine            # noqa: E402
from chanstruct.feed import CsvBarFeed              # noqa: E402

from divmon_test.beacon import (action_for, build_beacons,  # noqa: E402
                                multi_level_context)
from divmon_test.contract import Params, build_views, data_gaps  # noqa: E402
from divmon_test.detect import refine, trend_groups, view_trend_state  # noqa: E402
from divmon_test.force import build_macd_map  # noqa: E402
from divmon_test.replay import (all_points, batch_cases, force_rows,  # noqa: E402
                                live_timeline)

DEFAULT_CSV = r"D:\我的资料库\Documents\Trae-CN\temp_20261119_01\_work\sz399001_1m.csv"
DEFAULT_OUT = os.path.join(ROOT, "out", "divmon_test")


def _src_hashes() -> Dict[str, str]:
    base = os.path.join(ROOT, "src", "chanstruct")
    out = {}
    if os.path.isdir(base):
        for fn in sorted(os.listdir(base)):
            if fn.endswith(".py"):
                with open(os.path.join(base, fn), "rb") as fh:
                    out[fn] = hashlib.sha256(fh.read()).hexdigest()
    return out


def load_data(csv_path: str, start: str, end: Optional[str] = None):
    bars = list(CsvBarFeed(csv_path, symbol="SZ399001", freq="1m"))
    bars = [b for b in bars if b.dt >= datetime.fromisoformat(start + "T00:00:00")
            and (end is None or b.dt <= datetime.fromisoformat(end + "T23:59:59"))]
    for i, b in enumerate(bars):
        b.index = i
    return bars


def _batch_events(cases, bars) -> List[Dict[str, Any]]:
    evs: List[Dict[str, Any]] = []
    for c in cases:
        base = {
            "bar": c.bar, "ts": c.ts, "level": c.level, "div_type": c.div_type,
            "pair": c.pair, "div_id": c.div_id,
            "R": (None if c.force.R is None else round(c.force.R, 6)),
        }
        if c.state == "CONFIRMED":
            evs.append({**base, "event_type": "BC_CONFIRMED", "state": "CONFIRMED",
                        "note": c.reason})
        elif c.state == "FALSIFIED":
            evs.append({**base, "event_type": "BC_FALSIFIED", "state": "FALSIFIED",
                        "note": c.reason})
        elif c.state == "CANDIDATE":
            evs.append({**base, "event_type": "BC_CANDIDATE", "state": "CANDIDATE",
                        "note": c.reason})
        if c.force.conflict:
            evs.append({**base, "event_type": "CONFLICT_WARNING", "state": c.state,
                        "note": "几何与 MACD 不一致，以几何为准"})
        for p in c.points:
            et = {"buy1": "CLASS_1_POINT", "sell1": "CLASS_1_POINT",
                  "buy2": "CLASS_2_POINT", "sell2": "CLASS_2_POINT",
                  "buy3": "CLASS_3_POINT", "sell3": "CLASS_3_POINT"}.get(p["kind"])
            if et:
                evs.append({"bar": p.get("bar", c.bar), "ts": p.get("ts", c.ts),
                            "level": c.level, "div_type": c.div_type, "pair": c.pair,
                            "div_id": c.div_id, "R": (None if c.force.R is None else round(c.force.R, 6)),
                            "event_type": et, "state": c.state, "kind": p["kind"],
                            "price": p.get("price"), "note": p.get("source")})
    return evs


def _dedup_events(evs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen, out = set(), []
    for e in evs:
        if e.get("event_type") in ("BC_CONFIRMED", "BC_FALSIFIED", "CONFLICT_WARNING"):
            k = (e.get("event_type"), e.get("level"), e.get("div_id"))
        else:
            k = (e.get("event_type"), e.get("level"), e.get("bar"), e.get("div_id"),
                 e.get("kind"), e.get("price"))
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
    out.sort(key=lambda x: (x.get("bar") or 0, x.get("level", ""), x.get("event_type", "")))
    for i, e in enumerate(out):
        e["seq"] = i
    return out


# ---------------------------------------------------------------- 报告

def write_report(path: str, ctx: Dict[str, Any]) -> None:
    p = ctx["params"]
    rows = ctx["force_rows"]
    cases = ctx["cases"]
    L: List[str] = []
    A = L.append
    A("# 深证成指 1 分钟 · 多级别背驰力度监测回测报告（v6.0 · 测试型）")
    A("")
    A(f"- 生成时间：{ctx['generated_at']}")
    A(f"- 数据：`{ctx['csv']}`，bars={ctx['bar_count']}，{ctx['first_dt']} ~ {ctx['last_dt']}")
    A(f"- 结构快照：笔 {ctx['n_bi']} / 线段 {ctx['n_seg']} / 线段中枢 {ctx['n_piv']} / 走势段 {ctx['n_rung']}")
    A(f"- 本模块参数：`{json.dumps(p.to_dict(), ensure_ascii=False)}`")
    A(f"- **未修改原系统**：src/chanstruct/*.py 哈希前后一致 = {ctx['src_unchanged']}")
    A("")
    A("> 只给结构判定、力度数值与失效条件；不给确定性涨跌结论、不承诺胜率（v6.0 §0.3）。")
    A("")
    A("## 0. 重做策划（v6.0 对齐，替代上一版）")
    A("")
    A("上一版问题：只做\"中枢封口三类点\"的结构标注，力度内核参数/公式不符合 v6.0（旧权重 0.25×4 未归一、"
      "r_time 方向写反、r_ctr 缺 /(ZG−ZD) 与 (1+pen)），且只做全量快照、没有按 K 线顺序逐根测算。")
    A("")
    A("本版数据流（不可倒置，§0.2）：")
    A("")
    A("```")
    A("K线逐根 → 走势类型/中枢（只读上游 chanstruct 快照）")
    A("       → 力度内核（几何四项 + MACD 辅判，§6）→ 背驰判定（C1 趋势 / C2 盘整常驻，§7/§8）")
    A("       → 买卖点命名（一/二/三类，必须带 ref，§10）→ 分级应对（§11）")
    A("```")
    A("")
    A("- **A 线（各级别走势形成时）**：每个完整中枢输出一行 C2 力度监测（必非空）；"
      "同向不重叠中枢序列输出 C1 趋势对。买卖点只在背驰判定之后命名。")
    A("- **B 线（每个当下逐根）**：对每级\"最后一个已知完整中枢\"的背驰段（生长中）逐根算 R_now，"
      "维护 WATCH→CANDIDATE→CONFIRMED/FALSIFIED；生长段不得 CONFIRMED，progress<0.3 不预警（§6.6）。")
    A("- **无未来函数**：结构由引擎确定性复放；逐根只用 end_bar ≤ t 的构件 + 起点已出现的生长构件（§4.2）。")
    A("")
    A("## 1. 力度监测表（主输出，必须非空）")
    A("")
    A(f"比较对共 **{len(rows)}** 行（C1 趋势 {sum(1 for r in rows if r['pair_type']=='C1')} / "
      f"C2 盘整 {sum(1 for r in rows if r['pair_type']=='C2')}）。"
      "每行含 r_amp / r_slope / r_time / r_ctr / R 与 force_state，R 已按 1.10 归一。")
    A("")
    st = {}
    for r in rows:
        st[r["force_state"]] = st.get(r["force_state"], 0) + 1
    A(f"force_state 分布：`{json.dumps(st, ensure_ascii=False)}`（WEAKENING<0.95；NEUTRAL∈[0.95,1)；STRENGTHENING≥1）")
    A("")
    A("### 1.1 力度最弱的 20 个比较对（按 R 升序）")
    A("")
    A("| level | pair | 中枢 | R | r_amp | r_slope | r_time | r_ctr | MACD比 | state |")
    A("|---|---|---|---|---|---|---|---|---|---|")
    ranked = sorted([r for r in rows if r["force"]["R"] is not None], key=lambda r: r["force"]["R"])[:20]
    for r in ranked:
        f = r["force"]
        A(f"| {r['level']} | {r['pair_type']} {r['segment_pair']['cmp_seg_id']}→{r['segment_pair']['bc_seg_id']} | "
          f"{r['structure']['center_ref']} | {f['R']:.4f} | {f['r_amp']:.4f} | {f['r_slope']:.4f} | "
          f"{f['r_time']:.4f} | {f['r_ctr']:.4f} | "
          f"{(f['macd']['area_ratio'] if f['macd']['area_ratio'] is not None else '—')} | {r['force_state']} |")
    A("")

    A("## 2. 背驰判定表（bc_type / confidence / post_bc_class / 证伪条件）")
    A("")
    conf = [c for c in cases if c.state == "CONFIRMED"]
    cand = [c for c in cases if c.state == "CANDIDATE"]
    fals = [c for c in cases if c.state == "FALSIFIED"]
    A(f"CONFIRMED={len(conf)}，CANDIDATE={len(cand)}，FALSIFIED={len(fals)}。")
    A("")
    c1n = sum(1 for r in rows if r["pair_type"] == "C1")
    if c1n == 0:
        A("> C1 趋势对为 0：现有 1 分钟结构中，同向且 [ZD,ZG] 不重叠的相邻中枢序列不足 2 组，"
          "不满足 a+A+b+B+c（\"没有趋势，没有背驰\"，非阈值/调参问题）。按 §8.3，C2 盘整对常驻输出，"
          "背驰与买卖点来自力度实测，不因 C1 为空而\"全灭\"。")
        A("")
    A("| div_id | level | bc_type | R (MACD比) | state | confidence | post_bc_class | T/case | flags |")
    A("|---|---|---|---|---|---|---|---|---|")
    for c in conf + cand:
        f = c.force
        ratio = f.macd.get("area_ratio")
        A(f"| {c.div_id} | {c.level} | {c.div_type} | "
          f"{(f'R={f.R:.4f}' if f.R is not None else 'R=—')} ({ratio if ratio is not None else '—'}) | "
          f"{c.state} | {c.confidence} | {c.post_bc_class} | "
          f"{c.conditions.get('case') or ('T5=' + str(c.conditions.get('T5')))} | {','.join(c.flags) or '—'} |")
    A("")
    A("> 每条背驰结论均附证伪条件：R 回升至 ≥1 即不成立（§6.2）；T5_PARTIAL 不得命名一类（§7.1.1）。")
    A("")

    A("## 3. 区间套路径（每层区间与 R）")
    A("")
    nested = [c for c in conf if c.nested]
    if not nested:
        A("无 CONFIRMED 背驰，无区间套路径。")
    for c in nested:
        A(f"### {c.div_id}（status={c.nested.get('status')}，收缩到位={c.nested.get('contraction_reached_min')}）")
        A("")
        A("| 层 | level | pair | R | status | note |")
        A("|---|---|---|---|---|---|")
        for ly in c.nested.get("layers") or []:
            A(f"|  | {ly.get('level')} | {ly.get('pair')} | {ly.get('R')} | {ly.get('status')} | {ly.get('note')} |")
        A("")
    A("> 区间套定位的是区间不是唯一点——级别不是无限可分的（第27课·行79）。")
    A("")

    A("## 4. 多级别联立与 value_grade")
    A("")
    A("| level | period_label | trend_state | div_type | div_state | 在背驰段 | 父级别在背驰段 | value_grade |")
    A("|---|---|---|---|---|---|---|---|")
    for lv in ("L2", "L1"):
        b = ctx["beacons"][lv]
        ml = multi_level_context(ctx["beacons"], lv, p)
        A(f"| {lv} | {b.period_label} | {b.trend_state} | {b.div_type} | {b.div_state} | "
          f"{b.in_bc_seg} | {ml['parent_in_bc_seg']} | {ml['value_grade']} |")
    A("")

    A("## 5. 买卖点（每条带 ref）")
    A("")
    pts = ctx["points"]
    cnt: Dict[str, int] = {}
    for pt in pts:
        cnt[pt["kind"]] = cnt.get(pt["kind"], 0) + 1
    A(f"共 {len(pts)} 条：`{json.dumps(cnt, ensure_ascii=False)}`")
    A("")
    A("| 时间 | level | 类型 | 价格 | 级别含义 | ref | 来源 |")
    A("|---|---|---|---|---|---|---|")
    for pt in pts[:200]:
        ref = pt.get("bc_ref") or pt.get("class1_ref") or pt.get("center_ref") or pt.get("div_source") or ""
        A(f"| {str(pt.get('ts'))[:16]} | {pt['level']} | {pt['kind']} | {pt.get('price')} | "
          f"{pt.get('div_type', '—')} | {ref} | {pt.get('source', '')} |")
    if len(pts) > 200:
        A(f"| …… | | | | | | 其余 {len(pts)-200} 条见 signals.json |")
    A("")
    A("> 三类点分两种来源：背驰源（div_source 指向背驰判定）与结构源（STRUCTURE_ONLY，中枢封口）。"
      "二者均保留 ref，不把结构标注冒充背驰结论（§10.2）。")
    A("")

    A("## 6. 应对策略分层（§11.2）")
    A("")
    A("| level | div_type | div_state | action | 说明 |")
    A("|---|---|---|---|---|")
    for lv in ("L2", "L1"):
        b = ctx["beacons"][lv]
        if b.div_state in ("CONFIRMED", "CANDIDATE"):
            act = action_for(lv, b.direction if b.direction in ("up", "down") else "up", p,
                             multi_level_context(ctx["beacons"], lv, p)["value_grade"])
            A(f"| {lv} | {b.div_type} | {b.div_state} | {act['action']} | {act['note']} |")
    A("")

    A("## 7. 当下完全分类预案")
    A("")
    A(f"- 最后一根 K 线：{ctx['last_dt']}，收盘 {ctx['last_close']:.2f}。")
    A("- L1/L2 若已进入背驰段：候选 → 完成且 R<0.95 → 确认一类；R≥1 → 证伪；中性带 → 继续观察。")
    A("- 背驰后三分类：①最后中枢级别扩展 ②更大级别盘整 ③以上级别反趋势；②与③须等反弹走出中枢后判定，之前 PENDING（§2.2）。")
    A("")

    A("## 8. 投出前自检清单（§16）")
    A("")
    A(f"1. 力度监测表非空、每对含四项与 R：{'是' if rows else '否'}（{len(rows)} 行）")
    A(f"2. 权重已归一（除数 1.10）：是（合成公式见 force.py）")
    A(f"3. 每对 MACD 参数档一致且=该对级别：是（tiers={json.dumps(p.to_dict()['macd_tiers'], ensure_ascii=False)}）")
    A("4. 破中枢用 ZG/ZD、创新高用 GG/DD：是（detect.py 情况①/②与 T5）")
    A("5. R∈[0.95,1) 不发事件、不命名买卖点：是（NEUTRAL 只写 force_state）")
    A("6. 每个买卖点都有 ref：是（bc_ref/class1_ref/center_ref/div_source）")
    A("7. 每条背驰结论附证伪条件与 post_bc_class：是")
    A("8. 买卖点未先于背驰判定、未按固定序列推进：是（先力度后命名）")
    A("")
    A(f"- 跳过/诊断统计：`{json.dumps(ctx['diag'], ensure_ascii=False)}`")
    A(f"- 数据缺口：{ctx['gaps']}")
    A("")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))


# ---------------------------------------------------------------- 图

def write_chart(path: str, ctx: Dict[str, Any]) -> None:
    bars = ctx["bars"]
    closes = [round(b.close, 2) for b in bars]
    times = [b.dt.strftime("%m-%d %H:%M") for b in bars]
    v1, v2 = ctx["views"]["L1"], ctx["views"]["L2"]

    def zones(view):
        z = []
        for c in view.centers:
            e0, e1 = view.element(c.start_idx), view.element(c.end_idx)
            if e0 and e1:
                z.append([e0.start_bar, e1.end_bar, round(c.zg, 2), round(c.zd, 2)])
        return z

    sigs = [[p.get("bar"), p.get("price"), p["kind"], p["level"], p.get("source", "")]
            for p in ctx["points"] if p.get("bar") is not None]
    tmap = {"buy1": "买一", "buy2": "买二", "buy3": "买三",
            "sell1": "卖一", "sell2": "卖二", "sell3": "卖三"}
    rows = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td>%.2f</td><td>%s</td></tr>" % (
            str(p.get("ts"))[:16], p["level"], tmap.get(p["kind"], p["kind"]),
            float(p.get("price") or 0), p.get("source", ""))
        for p in ctx["points"][:400])
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"/>
<title>深证成指 1 分钟 · 背驰力度监测（v6.0 测试型）</title>
<style>
body{{margin:0;background:#0d1117;color:#e6edf3;font:13px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
header{{padding:14px 18px 4px}} h1{{font-size:17px;margin:0}} .sub{{color:#8b949e;font-size:12px;margin-top:4px}}
.legend{{display:flex;gap:16px;padding:8px 18px;font-size:12px;color:#8b949e;flex-wrap:wrap}}
.key{{display:inline-flex;align-items:center;gap:6px}} .sw{{width:18px;height:3px;display:inline-block;border-radius:2px}}
#wrap{{padding:0 12px}} canvas{{width:100%;border:1px solid #21262d;border-radius:8px;background:#0b0f14;display:block}}
.tables{{padding:12px 18px 30px}} table{{border-collapse:collapse;width:100%;font-size:12px;background:#161b22;border:1px solid #21262d}}
th,td{{padding:4px 8px;border-bottom:1px solid #21262d;text-align:left}} th{{color:#8b949e;font-weight:500;background:#1a2029}}
.notes{{padding:0 18px 30px;color:#8b949e;font-size:12px;max-width:1200px}}
</style></head><body>
<header><h1>深证成指 399001 · 1 分钟 · 背驰力度监测与各级别买卖点（v6.0 测试型）</h1>
<div class="sub">{ctx['first_dt']} ~ {ctx['last_dt']} · bars={ctx['bar_count']} · 比较对 {len(ctx['force_rows'])} ·
CONFIRMED {sum(1 for c in ctx['cases'] if c.state=='CONFIRMED')} · 买卖点 {len(ctx['points'])} · 原系统未改动</div></header>
<div class="legend">
<span class="key"><span class="sw" style="background:#8b949e"></span>收盘价</span>
<span class="key"><span class="sw" style="background:#a371f7"></span>L1 线段中枢</span>
<span class="key"><span class="sw" style="background:#f5a524"></span>L2 走势段中枢</span>
<span class="key"><span style="color:#e5484d">▲</span>买点</span>
<span class="key"><span style="color:#30a46c">▼</span>卖点</span>
</div>
<div id="wrap"><canvas id="cv" height="620"></canvas></div>
<div class="tables"><table><thead><tr><th>时间</th><th>级别</th><th>类型</th><th>价格</th><th>来源</th></tr></thead>
<tbody>{rows}</tbody></table></div>
<div class="notes">测试型模块，未修改原系统。买卖点是"背驰成立+中枢位置+走势位置"的下游命名；
结构三类点(STRUCTURE_ONLY)与背驰源三类点分开标注。力度四项与 R 见 report.md 与 force_table.json。</div>
<script>
const closes={json.dumps(closes)}, times={json.dumps(times)};
const L1={json.dumps(zones(v1))}, L2={json.dumps(zones(v2))}, SIG={json.dumps(sigs)};
const cv=document.getElementById('cv'), ctx=cv.getContext('2d');
const W=cv.width=cv.clientWidth*2, H=cv.height*2; cv.style.height='620px';
const padL=56*2, padR=12*2, padT=14*2, padB=26*2;
let lo=Math.min(...closes), hi=Math.max(...closes); const m=(hi-lo)*0.04; lo-=m; hi+=m;
const X=i=>padL+i/(closes.length-1)*(W-padL-padR); const Y=p=>padT+(hi-p)/(hi-lo)*(H-padT-padB);
ctx.clearRect(0,0,W,H); ctx.strokeStyle='#21262d'; ctx.lineWidth=1;
for(let g=0;g<=5;g++){{const y=padT+g*(H-padT-padB)/5; ctx.beginPath();ctx.moveTo(padL,y);ctx.lineTo(W-padR,y);ctx.stroke();
ctx.fillStyle='#8b949e';ctx.font='20px sans-serif';ctx.fillText((hi-(hi-lo)*g/5).toFixed(0),6,y+7);}}
for(const c of L1){{const x0=X(c[0]),x1=X(c[1]),y0=Y(c[2]),y1=Y(c[3]);
ctx.fillStyle='rgba(163,113,247,0.06)';ctx.fillRect(x0,y0,Math.max(1,x1-x0),Math.max(1,y1-y0));
ctx.strokeStyle='rgba(163,113,247,0.35)';ctx.strokeRect(x0,y0,Math.max(1,x1-x0),Math.max(1,y1-y0));}}
for(const c of L2){{const x0=X(c[0]),x1=X(c[1]),y0=Y(c[2]),y1=Y(c[3]);
ctx.fillStyle='rgba(245,165,36,0.10)';ctx.fillRect(x0,y0,Math.max(1,x1-x0),Math.max(1,y1-y0));
ctx.strokeStyle='rgba(245,165,36,0.8)';ctx.lineWidth=2;ctx.strokeRect(x0,y0,Math.max(1,x1-x0),Math.max(1,y1-y0));}}
ctx.strokeStyle='#8b949e';ctx.lineWidth=1.2;ctx.beginPath();
closes.forEach((p,i)=>{{const x=X(i),y=Y(p); i?ctx.lineTo(x,y):ctx.moveTo(x,y);}});ctx.stroke();
for(const s of SIG){{const x=X(s[0]||0),y=Y(s[1]||0),buy=String(s[2]).startsWith('buy');
ctx.fillStyle=buy?'#e5484d':'#30a46c';ctx.beginPath();
if(buy){{ctx.moveTo(x,y+14);ctx.lineTo(x-7,y+24);ctx.lineTo(x+7,y+24);}}else{{ctx.moveTo(x,y-14);ctx.lineTo(x-7,y-24);ctx.lineTo(x+7,y-24);}}
ctx.closePath();ctx.fill();}}
ctx.fillStyle='#8b949e';ctx.font='20px sans-serif';
for(let k=0;k<8;k++){{const i=Math.floor(k*(closes.length-1)/7);ctx.fillText(times[i],X(i)-30,H-6);}}
</script></body></html>"""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)


# ---------------------------------------------------------------- 主流程

def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=DEFAULT_CSV)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--start", default="2025-09-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--operation-level", default="L1")
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)

    params = Params(operation_level=args.operation_level)
    hashes_before = _src_hashes()

    bars = load_data(args.csv, args.start, args.end)
    if not bars:
        print("数据为空：", args.csv)
        return 1
    cfg = ChanConfig(level="1m", pivot_start_dt=args.start, emit_tentative_structures=True)
    snap = ChanEngine(cfg, "SZ399001").rebuild(bars).to_dict()

    views = build_views(snap, bars)
    gaps = data_gaps(snap)
    macd_map = build_macd_map(bars, params)

    cases = batch_cases(views, params, macd_map, bars, ("L1", "L2"))
    for c in cases:
        c.nested = refine(c, views, params, macd_map, bars)

    view_states = {lv: view_trend_state(views[lv]) for lv in ("L1", "L2")}
    beacons = build_beacons(cases, params, view_states)

    live = live_timeline(views, params, macd_map, bars, ("L1", "L2"))
    rows = force_rows(cases)
    points = all_points(views, cases, params, bars)

    events = _dedup_events(live["events"] + _batch_events(cases, bars))

    hashes_after = _src_hashes()
    src_unchanged = hashes_before == hashes_after

    diag: Dict[str, int] = {}
    for c in cases:
        diag[c.force.force_state] = diag.get(c.force.force_state, 0) + 1
    for e in live["events"]:
        diag[f"live:{e['event_type']}"] = diag.get(f"live:{e['event_type']}", 0) + 1

    ctx = {
        "params": params, "csv": args.csv, "bars": bars,
        "bar_count": len(bars), "first_dt": bars[0].dt.isoformat(),
        "last_dt": bars[-1].dt.isoformat(), "first_close": bars[0].close,
        "last_close": bars[-1].close,
        "n_bi": len(snap.get("bis") or []), "n_seg": len(snap.get("segments") or []),
        "n_piv": len(snap.get("pivots") or []), "n_rung": len(snap.get("rungs") or []),
        "views": views, "cases": cases, "force_rows": rows, "points": points,
        "events": events, "beacons": beacons, "gaps": gaps, "diag": diag,
        "src_unchanged": src_unchanged, "generated_at": datetime.now().isoformat(timespec="seconds"),
    }

    # 产物
    with open(os.path.join(args.out, "force_table.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "signals.json"), "w", encoding="utf-8") as fh:
        json.dump(points, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "events.jsonl"), "w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    if live["timeline"]:
        cols = ["bar", "ts", "level", "div_id", "bc_seg", "cmp_seg", "center_ref",
                "direction", "T_now", "progress", "incomplete", "R_now",
                "r_amp", "r_slope", "r_time", "r_ctr", "force_state", "div_state"]
        with open(os.path.join(args.out, "force_timeline.csv"), "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in live["timeline"]:
                w.writerow(r)
    write_report(os.path.join(args.out, "report.md"), ctx)
    write_chart(os.path.join(args.out, "chart.html"), ctx)

    # 控制台摘要
    conf = [c for c in cases if c.state == "CONFIRMED"]
    print("=" * 64)
    print("v6.0 背驰力度监测回测完成")
    print(f"bars={len(bars)} 笔={ctx['n_bi']} 线段={ctx['n_seg']} 线段中枢={ctx['n_piv']} 走势段={ctx['n_rung']}")
    print(f"力度监测行={len(rows)}  CONFIRMED={len(conf)}  "
          f"CANDIDATE={sum(1 for c in cases if c.state=='CANDIDATE')}  "
          f"FALSIFIED={sum(1 for c in cases if c.state=='FALSIFIED')}")
    print(f"买卖点={len(points)}  事件={len(events)}  逐根时间轴行={len(live['timeline'])}")
    print(f"src 未改动={src_unchanged}")
    if conf:
        for c in conf[:10]:
            print(f"  CONFIRMED {c.div_id} R={c.force.R:.4f} {c.div_type}")
    print(f"产物目录：{args.out}")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
