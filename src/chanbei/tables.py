"""v8.0 输出契约：表1 逐根 / 表2 G1 事件 / 表3 买卖点 / 当下行 / 诊断。"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict

from .alerts import g2_alerts
from .hints import g3k_hints, line_no_center_hints
from .model import Structure
from .monitor import Monitor
from .points import derived_centers, first_class, second_class, third_class

BARS_PER_DAY = {"1m": 240, "5m": 48, "15m": 16, "30m": 8,
                "60m": 4, "1h": 4, "1d": 1, "d": 1}


def bars_per_day(period: str) -> int:
    """P2-5：交易日分母随周期变化，不再固定 240。"""
    return BARS_PER_DAY.get(str(period).lower(), 240)


def finalize(monitor: Monitor, structure: Structure, level: str) -> None:
    if monitor.chain is None:
        monitor.run()
    bars = monitor.bars
    points = first_class(bars, monitor.events, level)
    points += second_class(bars, monitor.chain.m1, points, level)
    derived = derived_centers(monitor.events, monitor.chain)
    signals, context = third_class(bars, monitor.chain, derived, level)
    points += signals
    points.sort(key=lambda p: p["t"])
    monitor.points.extend(points)
    monitor.structure_context.extend(context)
    monitor.alerts = g2_alerts(structure, monitor.chain, monitor.events,
                               monitor.rows, bars)
    monitor.hints, monitor.hint_reasons = g3k_hints(structure, bars)
    monitor.line_hints = line_no_center_hints(monitor.chain.m1,
                                              monitor.chain.g2, bars)


def build_result(monitor: Monitor, structure: Structure, level: str,
                 spec_version: str = "v8.2") -> Dict[str, Any]:
    finalize(monitor, structure, level)
    bars = monitor.bars
    chain = monitor.chain
    days = sorted({b.ts[:10] for b in bars})
    n_days = (len(bars) / bars_per_day(structure.period)) if bars else 0.0
    events = monitor.events
    points = monitor.points
    ctx = monitor.structure_context

    diag = monitor.diagnostics()
    diag["table1_rows"] = len(monitor.rows)
    diag["table1_expected"] = len(bars)
    diag["bis"] = len(structure.bis)
    diag["g2_centers"] = len(chain.g2) if chain is not None else 0
    diag["g1_centers"] = len(chain.g1) if chain is not None else 0
    diag["events"] = len(events)
    diag["points"] = len(points)
    diag["structure_only"] = len(ctx)
    struct_only_in_flow = sum(1 for p in points
                              if p.get("div_source") == "STRUCTURE_ONLY")
    diag["structure_only_ratio_in_signals"] = (
        struct_only_in_flow / len(points) if points else 0.0)
    diag["g1_event_density_per_day"] = round(len(events) / n_days, 4) if n_days else 0.0
    diag["alerts"] = len(monitor.alerts)
    diag["alert_density_per_day"] = (round(len(monitor.alerts) / n_days, 4)
                                     if n_days else 0.0)
    diag["alerts_per_instance"] = dict(Counter(a["parent"] for a in monitor.alerts))
    diag["hints"] = len(monitor.hints)
    diag["hint_density_per_day"] = (round(len(monitor.hints) / n_days, 4)
                                    if n_days else 0.0)
    diag["hint_reasons"] = dict(monitor.hint_reasons)
    diag["days"] = round(n_days, 2)
    diag["trading_days"] = round(n_days, 2)
    diag["calendar_days"] = len(days)
    diag["events_by_state"] = dict(Counter(e["state"] for e in events))
    diag["points_by_kind"] = dict(Counter(p["kind"] for p in points))
    diag["row_state_counts"] = dict(Counter(r["state"] for r in monitor.rows))

    # 兼容旧诊断键
    weakening_rows = sum(1 for r in monitor.rows if r["state"] == "WEAKENING")
    diag["weakening_density_per_day"] = (round(weakening_rows / n_days, 4)
                                         if n_days else 0.0)
    diag["centers"] = diag["g2_centers"]

    return {
        "meta": {
            "spec": spec_version,
            "level": level,
            "bars": len(bars),
            "days": round(n_days, 2),
            "period": structure.period,
            "trading_days": round(n_days, 2),
            "calendar_days": len(days),
            "range": [bars[0].ts, bars[-1].ts] if bars else None,
            "formula": "R = 0.5625*r_amp + 0.4375*r_slope",
            "conlinearity": "r_slope = r_amp * T_b / T_c；r_ctr 仅诊断不进 R",
            "macd_relation": "A",
            "macd_role": "CONFIRM_OR_DOWNGRADE",
            "macd_rule": ("R 为主判据；MACD 面积比<1 确认并标 HIGH；"
                          ">=1 降级并标 LOW（TREND_BC 降为 BC_CANDIDATE）；"
                          "不可用时置信度 MEDIUM，不改变判据"),
            "level_map": {"K": "3K类走势", "G3": "笔", "G2": "线段",
                          "G1": "走势段", "L2": "高一级走势段",
                          "L3": "再高一级走势段"},
            "level_guard": "compare_force 强制左右同级别，跨级抛 LevelMismatch",
            "compare_rules": {
                "3K": "3K 中枢前后同向 K 线走势",
                "笔": "离开笔 vs 中枢内最后一个同向笔",
                "线段": "离开线段 vs 中枢内最后一个同向线段 + 进入线段",
                "走势段": "离开走势段 vs 中枢内最后一个同向走势段 + 进入走势段",
                "区间套内部": ("同级别间的区间套内部比较：离开段最后两个"
                               "同向次级别结构（笔对笔 / 线段对线段）"),
                "背驰段": "从最后一个中枢的终结段起点到当前同向极值点",
                "进段": "有前中枢取前中枢离开段起点->最后中枢起点；"
                        "单中枢取走势起点->中枢起点；反向允许但须同级别",
                "趋势分流": "相邻中枢 A/B 的 GG/DD 无重叠且对 B 有三类买卖点"
                            "->趋势；否则盘整；中枢 GG/DD 按构成走势区间计算",
                "serial_gate": ("串行过关：三类点后>三类点前；离开段>中枢内同向"
                                "走势；离开段<进入段。严格比较，不加 EPS、"
                                "不放宽 >=1"),
            },
            "l2_summary": (monitor.higher.summary()
                           if monitor.higher is not None else None),
            "pool_rows": {"TREND": diag.get("POOL_TREND", 0),
                          "CONSOLIDATION": diag.get("POOL_CONSOLIDATION", 0)},
            "operation_level": level,
            "alert_level": "G2",
            "hint_level": "G3K",
            "hint_reasons": dict(monitor.hint_reasons),
        },
        "hints": monitor.hints,
        "line_hints": monitor.line_hints,
        "table1": monitor.rows,
        "table2": events,
        "table3": points,
        "alerts": monitor.alerts,
        "structure_context": ctx,
        "now": monitor.now(),
        "diagnostics": diag,
    }


def render_report(result: Dict[str, Any]) -> str:
    m, d = result["meta"], result["diagnostics"]
    rows, events, points = result["table1"], result["table2"], result["table3"]
    now = result["now"]
    lines = [
        f"缠论背驰监测 {m['spec']}  level={m['level']}  bars={m['bars']}  "
        f"days={m['days']}（bars/240）",
        f"range: {m['range']}",
        f"公式: {m['formula']}   （{m['conlinearity']}）",
        "",
        f"【表1】逐根 G1 行 {len(rows)} 行（期望 {d['table1_expected']}）"
        f"  状态分布: {d['row_state_counts']}",
        f"【表2】G1 背驰事件 {len(events)} 条  分布: {d['events_by_state']}",
    ]
    for e in events:
        lines.append(
            f"  t={e['t']} {e['pair']} {e['state']} R={e['R']} "
            f"nest={e['nest_state']} nest_R={e['nest_R']} "
            f"confirm_bar={e['confirm_bar']} checks={e['checks']} "
            f"C={e['C']} A={e['A']}")
    lines.append(f"【表0】3K 类背驰 hints {len(result['hints'])} 条  "
                 f"原因码: {d.get('hint_reasons')}")
    for h in result["hints"][:5]:
        lines.append(f"  t={h['t']} {h['pair']} R={h['R']} "
                     f"center={h['center']} A={h['A']} C={h['C']} "
                     f"progress={h['progress']}")
    lines.append(f"【表3】买卖点 {len(points)} 条  分类: {d['points_by_kind']}")
    for p in points:
        lines.append(f"  t={p['t']} {p['kind']} price={p['price']} "
                     f"div_ref={p.get('div_ref')} conf={p.get('confidence')}")
    lines.append(f"【表4】次级别预警 alerts {len(result['alerts'])} 条  "
                 f"密度 {d['alert_density_per_day']}/日")
    for a in result["alerts"][:5]:
        lines.append(f"  t={a['t']} {a['pair']} R={a['R']} "
                     f"parent={a['parent']} parent_state={a['parent_state']} "
                     f"sampled={a['sampled_state']}")
    lines.append("【当下行】")
    lines.append(f"  ts={now.get('ts')} operation_level={now.get('operation_level')} "
                 f"alert_level={now.get('alert_level')}")
    for lv in now.get("levels", []):
        lines.append(
            f"  {lv.get('granularity')}/{lv.get('level')} center={lv.get('center')} "
            f"pair={lv.get('pair')} progress={lv.get('progress')} "
            f"r_slope={lv.get('r_slope')} state={lv.get('state')}")
        lines.append(f"    下一确认: {lv.get('next')}   证伪: {lv.get('falsify')}")
    lines += [
        "【诊断】",
        f"  结构: bis={d['bis']} G2={d['g2_centers']} G1={d['g1_centers']}",
        f"  计数: IN_CENTER={d['IN_CENTER']} LEFT={d['LEFT']} "
        f"NO_CENTER={d['NO_CENTER']} NO_COMPARE_SEG={d['NO_COMPARE_SEG']} "
        f"NO_INNER_ANCHOR={d['NO_INNER_ANCHOR']} "
        f"NO_INNER_CENTER={d['NO_INNER_CENTER']} "
        f"INNER_SEG_TOO_FEW={d['INNER_SEG_TOO_FEW']} "
        f"NO_DEPARTURE={d['NO_DEPARTURE']}",
        f"  事件密度: {d['g1_event_density_per_day']} 条/交易日 "
        f"（days={d['days']}，bars/240；日历 {d['calendar_days']} 日）",
        f"  预警密度: {d['alert_density_per_day']}/日  "
        f"每实例: {d['alerts_per_instance']}；"
        f"3K hints 密度: {d['hint_density_per_day']}/日",
        f"  结构源: {d['structure_only']} 条；信号流结构源占比: "
        f"{d['structure_only_ratio_in_signals']}",
    ]
    return "\n".join(lines)
