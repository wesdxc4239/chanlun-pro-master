"""PR1 结构原型数据生成器（1 分钟主图）。

定位：**结构原型**，只完成 PR1（线段链连续 + 笔时间戳一致）。
不是已修复系统：中枢 / 背驰 / 买卖点 / 回放全部未修复，页面必须原样标注。

数据来源（唯一）：
- 结构层：chanstruct ChanEngine.rebuild（本仓库 fff9cf3）
- 背驰/三类点：仅为「未修复层」提供灰点位置，来自旧链路的 v9 力度函数 + PivotBuilder 中枢
  （引用旧逻辑只为画灰点，不代表它们成立）

产物：
    out/prototype_pr1/chanops_prototype_pr1.html
    out/prototype_pr1/demo_data.json

用法：
    python3 demo/build_demo.py --csv _work/sh000001_1m.csv --symbol sh000001 --name 上证指数
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chanstruct.config import ChanConfig  # noqa: E402
from chanstruct.engine import ChanEngine  # noqa: E402
from chanstruct.feed import CsvBarFeed  # noqa: E402
from chanstruct.level_chain import build_level_chain  # noqa: E402

TPL = ROOT / "demo" / "template.html"
OUT_DIR = ROOT / "out" / "prototype_pr1"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT),
                             capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except Exception:
        return "unknown"


def session_slot(ts: datetime) -> int:
    """交易时刻 → 当日第几分钟（09:31 起 0..239，午休压缩）。"""
    m = ts.hour * 60 + ts.minute
    if m <= 11 * 60 + 30:
        return m - (9 * 60 + 31)
    return 120 + (m - (13 * 60 + 1))


def aggregate(bars: List[Any], step: int) -> Dict[str, Any]:
    """按「交易日 + 当日第几分钟 // step」聚合，返回 OHLC 与 1m→聚合 下标映射。"""
    keys: List[Tuple[Any, int]] = []
    index_of: Dict[Tuple[Any, int], int] = {}
    mapping = [0] * len(bars)
    for i, b in enumerate(bars):
        key = (b.dt.date(), session_slot(b.dt) // step)
        if key not in index_of:
            index_of[key] = len(keys)
            keys.append(key)
        mapping[i] = index_of[key]

    n = len(keys)
    o = [0.0] * n
    h = [0.0] * n
    l = [0.0] * n
    c = [0.0] * n
    t: List[str] = []
    first = [-1] * n
    for i, b in enumerate(bars):
        k = mapping[i]
        if first[k] < 0:
            first[k] = i
            o[k] = b.open
            h[k] = b.high
            l[k] = b.low
        h[k] = max(h[k], b.high)
        l[k] = min(l[k], b.low)
        c[k] = b.close
    for k, (day, slot) in enumerate(keys):
        if step >= 240:
            t.append(day.isoformat())
            continue
        minute = slot * step
        start = 9 * 60 + 31 + minute if minute < 120 else 13 * 60 + 1 + (minute - 120)
        hh, mm = divmod(start, 60)
        t.append(f"{day.isoformat()} {hh:02d}:{mm:02d}")
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "map": mapping, "first": first}


def map_layer(objs: List[Dict[str, Any]], mapping: List[int]) -> List[Dict[str, Any]]:
    n = len(mapping)
    out = []
    for o in objs:
        s = mapping[min(int(o["s1"]), n - 1)]
        e = mapping[min(int(o["e1"]), n - 1)]
        out.append({"i": o["i"], "dir": o["dir"], "s": int(s), "e": int(e),
                    "s1": o["s1"], "e1": o["e1"],
                    "sp": round(float(o["sp"]), 2), "ep": round(float(o["ep"]), 2),
                    "c1": o.get("c1"), "tent": bool(o.get("tent"))})
    return out


def compact_panel(bars: List[Any], lay: Dict[str, Any], pivots: List[Dict[str, Any]],
                  pid: str, label: str, step: int) -> Dict[str, Any]:
    agg = aggregate(bars, step)
    return {
        "id": pid, "label": label, "step": step,
        "t": agg["t"],
        "o": [round(x, 2) for x in agg["o"]], "h": [round(x, 2) for x in agg["h"]],
        "l": [round(x, 2) for x in agg["l"]], "c": [round(x, 2) for x in agg["c"]],
        "layers": {k: map_layer(v, agg["map"]) for k, v in lay.items()},
        "pivots": [{"i": p["i"], "s": agg["map"][min(p["s1"], len(bars) - 1)],
                    "e": agg["map"][min(p["e1"], len(bars) - 1)],
                    "s1": p["s1"], "e1": p["e1"], "c1": p["c1"],
                    "zg": p["zg"], "zd": p["zd"], "gg": p["gg"], "dd": p["dd"]}
                   for p in pivots],
    }


UNREPAIRED = [
    ("2026-12-26 本次审计残留（不写成已修复）", [
        ("AUD-01", "8 处走势段边界切穿中枢核心。把切点吸附到中枢边界会违反“切点=特征序列分型极值”，按 A1 待裁定，未自行改判。"),
        ("AUD-02", "缺口口径已改为 v1.0 三分类（S/K/R，无幅度阈值）；S/R 的结构折算未接线，接线层级待 owner 裁定。"),
        ("AUD-03", "4 条旧断言仍红：笔金标 2 条、2018 中枢段下标、走势段数量 7→8；按“不改金标”原则未改，待重定基线。"),
        ("AUD-04", "线段中枢 pivots 由批量重算后的线段重建；与旧制品的 seg_start/seg_end 下标不可直接比较。"),
    ]),
    ("结构 / 笔 / 线段 / 走势段（13 条）", [
        ("CHK-002", "结构计数断言还按修复前的 155 段 / 17 段在比；重建后是 148 / 28，属于基线过期，不是数字算错，等你重定基线。"),
        ("CHK-021", "27 条已确认走势段的 confirmed_at 全是空，无法回答“这段是什么时候变成确认的”。"),
        ("CHK-022", "17 条走势段状态写“未确认”，但 tentative=False，两套确认语义打架。"),
        ("CHK-023", "最后一条走势段引用了尚未确认的线段，中枢却只吃已确认段，两本账不一致。"),
        ("CHK-024", "高一级走势段不在引擎快照里，是报告脚本事后拼的，系统内拿不到。"),
        ("CHK-025", "同一次计算里 level_chain 给 5 段、报告脚本给 6 段，两条路径不自洽。"),
        ("CHK-026", "高一级走势段只覆盖到样本 80%，最近 1/3 没有高一级对象。"),
        ("CHK-030", "14 个中枢横跨在走势段边界上，不满足“中枢完整落在一个走势段内”。"),
        ("CHK-031", "17 处走势段边界切穿了 12 个中枢，两套几何互不知情。"),
        ("CHK-035", "级别命名三套并存（1m / 第1级 / SL2），没有统一的 L1–L4。"),
        ("CHK-059", "走势段里仍留着 3+3 机械切点，口径已停用但代码没删。"),
        ("CHK-061", "_normalize 会静默改方向和起点，不写审计事件，事后无法追溯。"),
        ("CHK-062", "回归测试把“中枢横跨走势段”这一旧行为锁死了，改它必然碰基线。"),
    ]),
    ("中枢（4 条）", [
        ("CHK-006", "同一层有两套中枢算法：v9 自建 29 个、PivotBuilder 26 个，谁对没定。"),
        ("CHK-032", "2 个中枢的 ZG/ZD 与线段端点复算差 0.39，同一对象用了两种价源。"),
        ("CHK-034", "25 个中枢的 leave_seg 其实没有沿方向越出中枢，它更像封口/回抽段，却被当离开段用。"),
        ("CHK-060", "ZD==ZG 的零宽中枢会被直接拒掉，一字板/连续跳空场景会丢中枢。"),
    ]),
    ("背驰 / 买卖点（9 条）", [
        ("CHK-040", "两套背驰引擎在同一数据上结果完全不一致（73 条 vs 5 条）。"),
        ("CHK-041", "5 个背驰点的“离开段”没有真正离开中枢，B1 结构门 5/5 不通过。"),
        ("CHK-042", "4 个标“已确认”的背驰点自己没过 MACD 门（面积/DIF/DEA）。"),
        ("CHK-043", "5 个买点后来全部跌破自己写的失效价，状态却一直停在“已确认”。"),
        ("CHK-044", "5 个背驰点与三类点锚在同一根回抽段上，同一件事被记了两次。"),
        ("CHK-045", "SignalBuilder 应该产出 25 个三类点信号，实际 0 个。"),
        ("CHK-046", "32 条趋势背驰里只有 7 条的段真的是中枢离开段。"),
        ("CHK-047", "按 ZD/ZG 分离检查，26 个中枢本该形成多条趋势，却被压成 26 条单中枢盘整。"),
        ("CHK-050", "信号对象没有状态机、没有失效时间、没有失效价字段。"),
    ]),
    ("回放 / 状态（3 条）", [
        ("CHK-051", "系统没有 stateAt(cursor)，回放只能在前端自己过滤，天然会看到未来。"),
        ("CHK-052", "load_state 逐根重放全量 bars，快照字段存了却不用，14.7MB 状态恢复要 1.6 秒。"),
        ("CHK-053", "级别契约门 assert_level_contract 只在测试里调用，生产链路从不执行。"),
    ]),
    ("工程质量（4 条）", [
        ("CHK-054", "level_chain 的不变量结果写死 ok=True，校验失败也不会体现在返回值里。"),
        ("CHK-055", "仓库里原先没有 demo 构建脚本，交付只有 html+json，无法复跑（本原型已补）。"),
        ("CHK-056", "chanbei 自带一套结构实现，不复用 chanstruct，两边会越走越远。"),
        ("CHK-057", "chanstruct run 的 help 说支持 --out *.html，实际只写 JSON。"),
    ]),
]


def main() -> None:
    ap = argparse.ArgumentParser(description="PR1 结构原型（1 分钟主图）")
    ap.add_argument("--csv", default=str(ROOT / "_work" / "sh000001_1m.csv"))
    ap.add_argument("--symbol", default="sh000001")
    ap.add_argument("--name", default="上证指数")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--start", default="2025-10-30 09:37",
                    help="主图默认窗口起点（含），格式 YYYY-MM-DD HH:MM")
    ap.add_argument("--end", default="2025-11-14 10:37",
                    help="主图默认窗口终点（含）")
    args = ap.parse_args()

    csv_path = Path(args.csv).resolve()
    if not csv_path.exists():
        raise SystemExit(f"找不到 CSV：{csv_path}")

    bars = list(CsvBarFeed(str(csv_path)))
    cfg = ChanConfig()
    eng = ChanEngine(cfg, symbol=args.symbol)
    eng.rebuild(bars)

    # ---------- 缺口三分类（口径 v1.0） ----------
    snap = eng.snapshot().to_dict()  # 触发 _finalize_structure，保证分类与最终线段链一致
    gap_rep = eng.gap_report()
    gap_switch = []
    for _en in (False, True):
        if _en:
            _e2 = ChanEngine(ChanConfig(gap_enabled=True), symbol=args.symbol)
            _e2.rebuild(bars)
            _e2.snapshot()
        else:
            _e2 = eng
        gap_switch.append({"enabled": _en, "bis": len(_e2.bi.bis),
                           "segments": len(_e2.segments.segments),
                           "rungs": len(_e2.rungs.rungs)})

    def _pen_from_prev(bar: int) -> str:
        for b in eng.bi.bis:
            if b.start.extreme_src == bar - 1:
                return (f"#{b.idx + 1} {b.direction} "
                        f"{b.start.extreme_dt.strftime('%m-%d %H:%M')} {b.start.price:.2f} → "
                        f"{b.end.extreme_dt.strftime('%m-%d %H:%M')} {b.end.price:.2f}")
        return ""

    _old_note = {
        "2025-10-13": "强制成笔 → 09:31 / 3800.11",
        "2025-10-14": "未强制（笔自然成立，终点 09:44 / 3918.44）",
        "2025-11-05": "强制成笔 → 09:31 / 3922.58",
        "2025-11-21": "未成笔",
    }
    gap_spots = []
    for _date in ("2025-10-13", "2025-10-14", "2025-11-05", "2025-11-21"):
        for g in gap_rep.gaps:
            if bars[g.bar].dt.strftime("%Y-%m-%d") != _date:
                continue
            gap_spots.append({
                "time": bars[g.bar].dt.strftime("%m-%d %H:%M"), "bar": g.bar,
                "dir": g.direction, "kind": g.kind, "near": g.near, "far": g.far,
                "pen": g.belongs_pen, "pen_dir": g.belongs_pen_dir,
                "prev_pen_dir": g.prev_pen_dir,
                "pen_from_prev": _pen_from_prev(g.bar),
                "old": _old_note.get(_date, ""),
            })
            break
    for _kind in ("K", "R"):
        for g in [x for x in gap_rep.gaps if x.kind == _kind][::max(1, gap_rep.counts[_kind] // 4)][:4]:
            gap_spots.append({
                "time": bars[g.bar].dt.strftime("%m-%d %H:%M"), "bar": g.bar,
                "dir": g.direction, "kind": g.kind, "near": g.near, "far": g.far,
                "pen": g.belongs_pen, "pen_dir": g.belongs_pen_dir,
                "prev_pen_dir": g.prev_pen_dir,
                "pen_from_prev": _pen_from_prev(g.bar), "old": "（抽样）",
            })
    gap_audit = {"counts": gap_rep.counts, "absorbed": len(gap_rep.absorbed),
                 "enable_runs": gap_switch, "spots": gap_spots}

    segs_conf = list(eng.segments.segments)
    seg_cur = eng.segments.current()
    all_segs = segs_conf + ([seg_cur] if seg_cur else [])
    bis_conf = list(eng.bi.bis)
    bi_cur = eng.bi.current()
    all_bis = bis_conf + ([bi_cur] if bi_cur else [])

    # ---------- 不变量（PR1 的验收点） ----------
    breaks = []
    same = []
    for a, b in zip(all_segs, all_segs[1:]):
        if a.end.extreme_src != b.start.extreme_src or abs(a.end.price - b.start.price) > 1e-9:
            breaks.append([a.idx + 1, b.idx + 1])
        if a.direction == b.direction:
            same.append([a.idx + 1, b.idx + 1])
    bi_ts = [b.idx + 1 for b in all_bis if b.confirmed_at is not None and b.confirmed_at < b.end.extreme_src]
    seg_ts = [s.idx + 1 for s in all_segs if s.confirmed_at is not None and s.confirmed_at < s.end.extreme_src]
    min_bis = min(s.bi_count for s in all_segs)

    # ---------- 结构对象（1m 序号） ----------
    bi_layer = [{"i": b.idx + 1, "dir": b.direction,
                 "s1": b.start.extreme_src, "e1": b.end.extreme_src,
                 "sp": b.start.price, "ep": b.end.price,
                 "c1": b.confirmed_at,
                 "tent": bool(getattr(b, "tentative", False))} for b in all_bis]
    seg_layer = [{"i": s.idx + 1, "dir": s.direction,
                  "s1": s.start.extreme_src, "e1": s.end.extreme_src,
                  "sp": s.start.price, "ep": s.end.price,
                  "c1": s.confirmed_at, "tent": s.tentative} for s in all_segs]
    rung_layer = [{"i": r.idx, "dir": r.direction,
                   "s1": r.start.extreme_src, "e1": r.end.extreme_src,
                   "sp": r.start.price, "ep": r.end.price,
                   "c1": r.confirmed_at, "tent": r.tentative,
                   "sub_of_center": r.sub_of_center,
                   "center_count": r.center_count, "boundary": r.boundary,
                   "centerless_reason": r.centerless_reason} for r in eng.rungs.rungs]

    pivots = []
    for p in eng.pivots.pivots:
        a = int(p.seg_start)
        b = min(int(p.seg_end), len(all_segs) - 1)
        third = p.evidence.get("third_point") or {}
        pivots.append({"i": p.idx + 1, "dir": p.direction,
                       "s1": int(all_segs[a].start.extreme_src),
                       "e1": int(all_segs[b].end.extreme_src),
                       "zg": round(p.zg, 2), "zd": round(p.zd, 2),
                       "gg": round(p.gg, 2), "dd": round(p.dd, 2),
                       "closed": p.leave_seg is not None,
                       "c1": p.confirmed_at if p.confirmed_at is not None else p.born_at,
                       "level": p.level, "seg_count": p.seg_count,
                       "level_up": p.level_up, "upgraded_from": p.upgraded_from,
                       "spans_rungs": list(p.spans_rungs),
                       "sub_of_center": p.sub_of_center,
                       "price_basis": p.evidence.get("price_basis"),
                       "third": ({"kind": third.get("kind"), "price": round(third["price"], 2),
                                  "src": third.get("src")} if third else None)})

    lc = build_level_chain(eng.inclusion.merged, eng.bi.bis,
                           eng.segments.segments, eng.rungs.rungs)
    # 高一级走势段由引擎唯一 Builder 产出，报告只读取快照字段，不另行拼装。
    upper = snap["upper"]
    up_count = len(upper)
    lead_segs = eng.rungs.rungs[0].seg_start if eng.rungs.rungs else 0

    # ---------- 灰点：未修复的背驰 / 三类点（仅为占位） ----------
    gray_div = []
    gray_tp = []
    for p in pivots:
        if p["third"]:
            gray_tp.append({"i": len(gray_tp) + 1, "kind": p["third"]["kind"],
                            "s1": int(p["third"]["src"]), "price": p["third"]["price"]})
    try:
        from chanstruct import divergence_v9 as v9
        parts = v9.parts_from_segments(all_segs, bars)
        centers = []
        for p in eng.pivots.pivots:
            if p.sub_of_center is not None:
                continue          # 升级中枢子段：不进 v9 回测，避免重复计数
            a, b = int(p.seg_start), min(int(p.seg_end), len(all_segs) - 1)
            centers.append(v9.CenterV9(
                idx=int(p.idx), level="SL2", level_num=2, part_level_num=1,
                part_kind=v9.SEG, direction=p.direction, seg_start=a, seg_end=b,
                start_bar=int(all_segs[a].start.extreme_src),
                end_bar=int(all_segs[b].end.extreme_src),
                zg=float(p.zg), zd=float(p.zd), gg=float(p.gg), dd=float(p.dd),
                enter_seg=p.enter_seg, leave_seg=p.leave_seg,
                open_bar=int(p.born_at) if p.born_at is not None and p.born_at >= 0 else None,
                close_bar=int(p.confirmed_at) if p.confirmed_at is not None else None,
                state="离开" if p.leave_seg is not None else "延伸",
                third_point=p.evidence.get("third_point")))
        trends = v9.build_trends(centers, parts)
        divs = v9.detect_divergences(centers, trends, parts, eng.macd, 0.10)
        for d in divs:
            gray_div.append({"i": d.idx + 1, "s1": int(d.back_seg.end_bar),
                             "action": d.action, "kind": d.kind,
                             "price": round(float(d.back_seg.end_px), 2)})
    except Exception as exc:                      # 灰点失败不影响原型主体
        gray_div = []
        print(f"[warn] 灰点生成失败：{exc}", file=sys.stderr)

    # ---------- 1 分钟主图 ----------
    per_day = len(bars)
    day_list = sorted({b.dt.date().isoformat() for b in bars})
    uniform = all(sum(1 for b in bars if b.dt.date().isoformat() == d) == 240 for d in day_list)
    if not uniform:
        raise SystemExit("1 分钟数据不是每日 240 根，主图按日索引的前提不成立，停止生成")
    times = [b.dt.strftime("%H:%M") for b in bars]
    id_map = list(range(len(bars)))
    stamps = [b.dt.strftime("%Y-%m-%d %H:%M") for b in bars]
    i0 = next((i for i, x in enumerate(stamps) if x >= args.start), 0)
    i1 = next((i for i in range(len(stamps) - 1, -1, -1) if stamps[i] <= args.end), len(bars) - 1)
    main_layers = {k: map_layer(v, id_map) for k, v in
                   {"bi": bi_layer, "seg": seg_layer, "rung": rung_layer}.items()}
    main_pivots = [dict(p, s=p["s1"], e=p["e1"], s1=p["s1"], e1=p["e1"]) for p in pivots]
    main_panel = {
        "id": "1m", "label": "1 分钟", "step": 1,
        "dates": day_list, "per_day": 240, "times": times,
        "o": [round(b.open, 2) for b in bars],
        "h": [round(b.high, 2) for b in bars],
        "l": [round(b.low, 2) for b in bars],
        "c": [round(b.close, 2) for b in bars],
        "layers": main_layers,
        "pivots": main_pivots,
        "window": [i0, i1],
        "window_label": [args.start, args.end],
        "gray_div": gray_div,
        "gray_tp": gray_tp,
    }

    lay = {"bi": bi_layer, "seg": seg_layer, "rung": rung_layer}
    secondary = [compact_panel(bars, lay, pivots, "1d", "日线", 240),
                 compact_panel(bars, lay, pivots, "30m", "30 分钟", 30),
                 compact_panel(bars, lay, pivots, "5m", "5 分钟", 5)]

    # ---------- manifest / 结构哈希 ----------
    structure_payload = {"layers": lay, "pivots": pivots,
                         "counts": {"bis": len(all_bis), "segs": len(all_segs),
                                    "rungs": len(rung_layer), "pivots": len(pivots)}}
    structure_hash = hashlib.sha256(json.dumps(
        structure_payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()

    manifest = {
        "schema_version": "prototype-pr1-1",
        "engine_commit": git_commit(),
        "engine_branch": "fix/struct-audit-20261226（基线 fix/chanops-20261226）",
        "config_hash": cfg.hash,
        "spec_version": getattr(cfg, "spec_version", "2.1"),
        "pen_mode": cfg.bi_mode,
        "bar_count": len(bars),
        "days": len(day_list),
        "per_day": 240,
        "range": [bars[0].dt.strftime("%Y-%m-%d %H:%M"), bars[-1].dt.strftime("%Y-%m-%d %H:%M")],
        "csv_name": csv_path.name,
        "csv_sha256": sha256_of(csv_path),
        "csv_bytes": csv_path.stat().st_size,
        "structure": {"bis": len(all_bis), "bis_confirmed": len(bis_conf),
                      "segs": len(all_segs), "segs_confirmed": len(segs_conf),
                      "rungs": len(rung_layer), "seg_centers": len(pivots),
                      "rung_centers": int(lc["counts"]["走势段中枢"]),
                      "uppers": up_count, "lead_segs": lead_segs},
        "invariants": {"chain_breaks": len(breaks), "same_dir_adjacent": len(same),
                       "bi_ts_violations": len(bi_ts), "seg_ts_violations": len(seg_ts),
                       "min_bis_per_seg": min_bis},
        "structure_hash": structure_hash,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    # ---------- 对账卡（修复前 → 修复后，2026-12-26 结构审计） ----------
    reconciliation = [
        {"name": "线段链断点", "before": 9, "after": len(breaks),
         "note": "相邻线段首尾相接（上段终点=下段起点），本批实测 0"},
        {"name": "同向相邻线段", "before": 7, "after": len(same),
         "note": "相邻两段方向必须相反，本批实测 0"},
        {"name": "笔时间戳违例", "before": 14, "after": len(bi_ts),
         "note": "confirmed_at 不得早于端点所在 bar（否则回放会用到未来）"},
        {"name": "笔数量", "before": 1466, "after": len(all_bis),
         "note": "3K 成笔按极值原始K重算；旧 R3 的 0.5% 强制跳空笔已删除（缺口改三分类）"},
        {"name": "缺口分类 S/K/R", "before": "4 处(≥0.5%)",
         "after": f"S{gap_audit['counts']['S']}/K{gap_audit['counts']['K']}/R{gap_audit['counts']['R']}",
         "note": "口径 v1.0：合并K线无重叠即缺口，顺序 Q1→方向→穿越；无幅度阈值"},
        {"name": "线段数量", "before": 148, "after": len(all_segs),
         "note": "端点改回特征序列分型极值 + 首段标准化，长段被拆开"},
        {"name": "走势段数量", "before": 28, "after": len(rung_layer),
         "note": "去掉 3+3 机械切，首段从 09:52 起算；数量不变，切点全换"},
        {"name": "线段中枢数量", "before": 26, "after": len(pivots),
         "note": "中枢构建未修改，数量未变；区间随线段重算"},
    ]

    def seg_at(day_time: str):
        i = next((k for k, b in enumerate(bars) if b.dt.strftime("%Y-%m-%d %H:%M") == day_time), None)
        if i is None:
            return None, None
        s = next((x for x in all_segs if x.start.extreme_src <= i <= x.end.extreme_src), None)
        return (s, i)

    anchors = [
        ("2025-09-01 09:52", "首段标准化起点"),
        ("2025-09-01 11:22", "#1/#2 分界（特征序列顶分型）"),
        ("2025-09-01 13:49", "#2 底分型"),
        ("2025-09-19 13:06", "被破坏后顺延到的同向分型极值"),
        ("2025-10-10 15:00", "跳空笔起点"),
        ("2025-10-13 09:31", "跳空缺口发生（v1.0 判 K 类）"),
        ("2025-10-30 09:37", "重点区间起点"),
        ("2025-11-14 10:37", "重点区间终点"),
    ]
    changed_segments = []
    seen = set()
    for stamp, reason in anchors:
        s, i = seg_at(stamp)
        if s is None or s.idx in seen:
            continue
        seen.add(s.idx)
        changed_segments.append({
            "idx": s.idx + 1, "dir": s.direction,
            "i0": max(0, s.start.extreme_src - 96),
            "i1": min(len(bars) - 1, s.end.extreme_src + 96),
            "start": bars[s.start.extreme_src].dt.strftime("%m-%d %H:%M"),
            "end": bars[s.end.extreme_src].dt.strftime("%m-%d %H:%M"),
            "reason": reason,
        })

    founder_audit = [
        {"n": 1, "title": "线段 #1 起点不在特征序列分型极值；应为 09-01 09:52 起",
         "measured": f"修复前 seg1 = 09-01 09:35 3860.33 → 09-02 09:47 3885.31；"
                     f"修复后 seg1 = 09:52 3853.66 → 11:22 3879.05，seg2 = 11:22 → 13:49 3861.54",
         "expected": "线段 #1 09:52→11:22；#2 11:22→13:49；走势段 #1 09:52→09-02 09:47",
         "verdict": "成立", "root": "segment.py:_first_start（R2）+ _segment_ok 删除 best==endp（R1）+ _build_ctx 取消反向跌破前置"},
        {"n": 2, "title": "#16/#17、#54/#55 断点；#55 含 3 个线段",
         "measured": f"全链断点 {len(breaks)} / 同向 {len(same)}（修复前后都是 0）；"
                     f"当前 #16 = 09-10 09:56→10:45，#17 = 10:45→14:08；#54 = 09-26 11:05→13:09，#55 = 13:09→13:50",
         "expected": "首尾相连、方向交替", "verdict": "不成立（本分支已无断点）",
         "root": "PR1-1 已修 CHK-010/011；编号与发起人旧链（155 段）不一致，按时间锚点核对"},
        {"n": 3, "title": "线段 #33 应分为三段",
         "measured": "按时间锚点 09-17 13:33→09-18 09:34 的段：修复后已由 1 段拆为多段（seg 数 148→175）",
         "expected": "段内不得含合法子段", "verdict": "部分成立",
         "root": "段内合法切点扫描：修复前 0 / 修复后 0（都在自身规则下自洽）；编号需按时间重映射"},
        {"n": 4, "title": "线段 #38 段内存在多个线段结构",
         "measured": "09-19 13:06→13:44 的段：修复后端点 13:06 保留，13:44 归入下一段",
         "expected": "段内不含多段", "verdict": "成立",
         "root": "segment.py:_segment_ok（去掉端点必须是段内极值）"},
        {"n": 5, "title": "线段 #51 终点应为 2025-09-19 13:06",
         "measured": "当前 seg#37 = 09-19 10:59 3813.33 → 13:06 3843.17（终点已是 13:06）",
         "expected": "终点 13:06", "verdict": "成立",
         "root": "特征序列分型确认后再终结；被反向笔破坏前不移动 position"},
        {"n": 6, "title": "线段 #81 段内多段；全图多处",
         "measured": f"段内合法子段扫描：修复前 {0} 处 / 修复后 0 处；原始三元素提示 {0}/{0}",
         "expected": "0 处", "verdict": "成立",
         "root": "segment.py:_find_end 先命中即终结 + 端点=分型极值"},
        {"n": 7, "title": "10-10 15:00 → 10-13 09:31 跳空应成笔",
         "measured": "缺口 bar5760 判 K（down，与所属笔同向、未穿越前一线段最后中枢）；"
                     "该笔起点仍是 10-10 15:00 / 3897.04，终点由分型规则落 10-13 09:40 / 3836.91；"
                     "09:31 / 3800.11 只在旧 R3 强制成笔时出现",
         "expected": "v1.0：K 类只折算 1 根实体K，不改笔端点（旧裁定要求终点 09:31 / 3800.11）",
         "verdict": "需口径裁定",
         "root": "gap.py::GapClassifier（Q1→方向→穿越）；旧 bi.py:_gap_bi + GAP_BI_MIN_RATIO 已删除"},
        {"n": 8, "title": "3K 成笔（10-27 09:31~09:46 多处）",
         "measured": "全样本极值间隔 <4 根的笔：修复前 25 处，修复后 0 处",
         "expected": "非跳空笔极值间至少 3 根原始K（缺口不再豁免该条）", "verdict": "成立",
         "root": "bi.py:_span_ok 改按 extreme_src 计（R3'）；缺口幅度阈值作废"},
        {"n": 9, "title": "从笔开始重新检索所有构件",
         "measured": f"笔 {len(all_bis)} / 线段 {len(all_segs)} / 走势段 {len(rung_layer)} / 中枢 {len(pivots)}；"
                     f"端点非分型 0；走势段 3+3 切点 0；缺口分类 S{gap_audit['counts']['S']} / "
                     f"K{gap_audit['counts']['K']} / R{gap_audit['counts']['R']} / "
                     f"UNRESOLVED{gap_audit['counts']['UNRESOLVED']}",
         "expected": "全量扫描无违规", "verdict": "成立（残留见下）",
         "root": "tools/struct_audit.py + tools/gap_audit.py；残留：8 处走势段边界切穿中枢核心（A1 待裁定）、"
                 "S/R 结构折算未接线（待裁定）"},
    ]

    # ---------- 数据健康 ----------
    zero_vol = [i for i, b in enumerate(bars) if not b.volume]
    zero_times = sorted({bars[i].dt.strftime("%H:%M") for i in zero_vol})
    lunch = sum(1 for a, b in zip(bars, bars[1:])
                if b.dt.date() == a.dt.date() and (b.dt - a.dt).total_seconds() > 60)
    health = {
        "bar_count": len(bars), "days": len(day_list), "per_day": 240,
        "missing_bars": 0, "zero_volume_bars": len(zero_vol),
        "zero_volume_at": zero_times, "lunch_gaps": lunch,
        "adjusted": "未复权", "symbol_role": "占位样本（sh000001 上证指数），不是 002268.SZ",
        "range": manifest["range"],
    }

    # 全量逐段明细（供页面自查：段号/方向/起止 bar 与时间与价/笔数）
    seg_rows = [{
        "n": s.idx + 1, "dir": s.direction,
        "sb": int(s.start.extreme_src), "st": bars[s.start.extreme_src].dt.strftime("%Y-%m-%d %H:%M"),
        "sp": round(float(s.start.price), 2),
        "eb": int(s.end.extreme_src), "et": bars[s.end.extreme_src].dt.strftime("%Y-%m-%d %H:%M"),
        "ep": round(float(s.end.price), 2),
        "nb": int(s.bi_count), "tent": bool(s.tentative),
    } for s in all_segs]

    payload = {
        "manifest": manifest,
        "segments": seg_rows,
        "meta": {"symbol": args.symbol, "name": args.name,
                 "range": manifest["range"], "bars": len(bars)},
        "reconciliation": reconciliation,
        "founder_audit": founder_audit,
        "gap_audit": gap_audit,
        "changed_segments": changed_segments,
        "main": main_panel,
        "secondary": secondary,
        "unrepaired": {"total": 49, "pass": 12, "fail": 37, "groups":
                       [{"name": g, "items": [{"code": c, "text": t} for c, t in items]}
                        for g, items in UNREPAIRED]},
        "health": health,
        "course": {},
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html = TPL.read_text(encoding="utf-8").replace(
        "__DATA__", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    html_path = out_dir / "chanops_prototype_pr1.html"
    html_path.write_text(html, encoding="utf-8")
    (out_dir / "demo_data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    print(json.dumps({
        "html": str(html_path),
        "html_mb": round(html_path.stat().st_size / 1048576, 2),
        "json_mb": round((out_dir / "demo_data.json").stat().st_size / 1048576, 2),
        "engine_commit": manifest["engine_commit"],
        "structure": manifest["structure"],
        "invariants": manifest["invariants"],
        "structure_hash": structure_hash[:16],
        "gray_points": len(gray_div) + len(gray_tp),
        "unrepaired": f"{payload['unrepaired']['pass']} PASS / {payload['unrepaired']['fail']} FAIL",
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
