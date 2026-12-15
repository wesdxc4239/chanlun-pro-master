"""数据入口：CSV 1 分钟行情、上游结构夹具。"""
from __future__ import annotations

import csv
import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from .model import Bar, Bi, Center, MergedBar, Structure
from .structure import merge_bars
from .structure import StructureBuilder


def load_csv(path: str, limit: Optional[int] = None) -> List[Bar]:
    bars: List[Bar] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            keys = {k.lower().strip(): v for k, v in row.items() if k}
            ts = (keys.get("dt") or keys.get("ts") or keys.get("datetime")
                  or keys.get("time") or "").strip()
            if not ts:
                continue
            ts = _norm_ts(ts)
            i = len(bars)
            bars.append(Bar(
                i=i, ts=ts,
                o=float(keys.get("open") or keys.get("o") or 0),
                h=float(keys.get("high") or keys.get("h") or 0),
                l=float(keys.get("low") or keys.get("l") or 0),
                c=float(keys.get("close") or keys.get("c") or 0),
                v=float(keys.get("volume") or keys.get("v") or 0),
            ))
            if limit and len(bars) >= limit:
                break
    return bars


def _norm_ts(s: str) -> str:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S",
                "%Y/%m/%d %H:%M", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).isoformat(sep=" ")
        except ValueError:
            continue
    return s


def load_fixture(path: str) -> Structure:
    """加载上游结构夹具：bars + bis + centers（字段 conf_bar / close_conf_bar）。

    缺少 conf_bar 的笔、缺少 close_conf_bar 的中枢直接拒绝并记入 _rejected。
    """
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    raw_bars = d.get("bars") or []
    bars = [_bar(x, i) for i, x in enumerate(raw_bars)]
    level = d.get("level", "L1")

    builder = StructureBuilder(level=level)
    for b in bars:
        builder.feed(b)
    s = builder.s
    s.bars = bars

    rejected: List[Dict[str, Any]] = []
    bis: List[Bi] = []
    for x in d.get("bis") or []:
        conf = x.get("conf_bar", x.get("confirm_bar"))
        if conf is None:
            rejected.append({"type": "bi", "idx": x.get("idx"), "reason": "NO_CONF_BAR"})
            continue
        if int(conf) <= int(x["end_bar"]):
            rejected.append({"type": "bi", "idx": x.get("idx"),
                             "reason": "CONF_BAR_NOT_AFTER_END"})
            continue
        bis.append(Bi(idx=x.get("idx", len(bis)), level=x.get("level", level),
                       direction=x.get("dir", x.get("direction", "up")),
                       start_bar=int(x["start_bar"]), end_bar=int(x["end_bar"]),
                       start_px=float(x["start_px"]), end_px=float(x["end_px"]),
                       conf_bar=int(conf),
                       seg_high=x.get("high"), seg_low=x.get("low")))
    s.bis = bis

    centers: List[Center] = []
    for x in d.get("centers") or []:
        close = x.get("close_conf_bar", x.get("confirm_bar"))
        if close is None:
            rejected.append({"type": "center", "idx": x.get("idx"),
                             "reason": "NO_CLOSE_CONF_BAR"})
            continue
        if int(close) < int(x["end_bar"]):
            rejected.append({"type": "center", "idx": x.get("idx"),
                             "reason": "CLOSE_CONF_BAR_BEFORE_END"})
            continue
        centers.append(Center(
            idx=x.get("idx", len(centers)), level=x.get("level", level),
            direction=x.get("direction", "up"),
            seg_start=int(x.get("seg_start", 0)), seg_end=int(x.get("seg_end", 0)),
            start_bar=int(x["start_bar"]), end_bar=int(x["end_bar"]),
            zg=float(x["zg"]), zd=float(x["zd"]),
            gg=float(x.get("gg", x["zg"])), dd=float(x.get("dd", x["zd"])),
            enter_seg=x.get("enter_seg", x.get("seg_start", 1) - 1),
            dep_seg=x.get("dep_seg"), close_conf_bar=int(close)))
    s.centers = centers
    s._rejected = rejected  # type: ignore[attr-defined]
    return s


def load_fixture_v8(path: str) -> Structure:
    """加载 v8 夹具（bars + bis + g2_centers），重建 Structure 供 Monitor 使用。

    g1/m1/m2 不直接读入，由 `chain.build_chain` 从 g2 递归得出，保证与夹具同源。
    """
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    bars = [_bar(x, i) for i, x in enumerate(d.get("bars") or [])]
    level = (d.get("meta") or {}).get("level") or "L1"
    period = (d.get("meta") or {}).get("period") or "1m"
    s = Structure(level=level, bars=bars, period=period)

    bis: List[Bi] = []
    for x in d.get("bis") or []:
        conf = x.get("conf_bar", x.get("confirm_bar"))
        if conf is None:
            continue
        bis.append(Bi(idx=int(x.get("idx", len(bis))), level=level,
                      direction=x.get("dir", x.get("direction", "up")),
                      start_bar=int(x["start_bar"]), end_bar=int(x["end_bar"]),
                      start_px=float(x["start_px"]), end_px=float(x["end_px"]),
                      conf_bar=int(conf),
                      seg_high=x.get("high"), seg_low=x.get("low")))
    s.bis = bis

    raw_centers = d.get("g2_centers") or []
    centers: List[Center] = []
    if raw_centers and "seg_start" in raw_centers[0]:
        for x in raw_centers:
            s0 = int(x.get("seg_start", 1))
            direction = bis[s0 - 1].direction if 0 < s0 <= len(bis) else "up"
            close = x.get("close_conf_bar", x.get("confirm_bar"))
            centers.append(Center(
                idx=int(x.get("idx", len(centers))), level=level,
                direction=direction, seg_start=s0, seg_end=int(x["seg_end"]),
                start_bar=int(x["start_bar"]), end_bar=int(x["end_bar"]),
                zg=float(x["zg"]), zd=float(x["zd"]),
                gg=float(x.get("gg", x["zg"])), dd=float(x.get("dd", x["zd"])),
                enter_seg=s0 - 1, dep_seg=None,
                close_conf_bar=None if close is None else int(close),
                granularity="G2",
                open_bar=None if x.get("open_bar") is None else int(x["open_bar"]),
                start_px=float(x.get("start_px", 0.0)),
                end_px=float(x.get("end_px", 0.0))))
    elif raw_centers:
        # 官方 fixture 的 g2_centers 不含 seg_start/seg_end：由 bis 同口径重建
        from .chain import Move, build_centers_from_moves
        moves = [Move(idx=b.idx, direction=b.direction,
                      start_bar=b.start_bar, end_bar=b.end_bar,
                      start_px=b.start_px, end_px=b.end_px,
                      high=b.high, low=b.low, conf_bar=b.conf_bar,
                      granularity="G2", level=None) for b in bis]
        centers = build_centers_from_moves(moves, min_seg=3, level=level,
                                           granularity="G2")
    s.centers = centers
    if d.get("merged"):
        s.merged = [
            MergedBar(index=int(m.get("idx", i)), high=float(m["high"]),
                      low=float(m["low"]), src_start=int(m["src_start"]),
                      src_end=int(m["src_end"]), high_src=int(m["src_start"]),
                      low_src=int(m["src_start"]),
                      direction=m.get("direction", "none"),
                      sealed_at=None if m.get("sealed_at") is None else int(m["sealed_at"]))
            for i, m in enumerate(d.get("merged") or [])
        ]
    else:
        # 官方 fixture 不带 merged：按同一包含处理口径重建
        s.merged = merge_bars(bars)
    return s


def load_fixture_any(path: str) -> Structure:
    """自动识别 v8（g2_centers）与 v7（centers）夹具。"""
    with open(path, "r", encoding="utf-8") as fh:
        keys = json.load(fh)
    if "g2_centers" in keys or "g1_centers" in keys:
        return load_fixture_v8(path)
    return load_fixture(path)


def _bar(x: Dict[str, Any], i: int) -> Bar:
    return Bar(i=i, ts=_norm_ts(str(x.get("ts", x.get("dt", "")))),
               o=float(x.get("o", x.get("open", 0))),
               h=float(x.get("h", x.get("high", 0))),
               l=float(x.get("l", x.get("low", 0))),
               c=float(x.get("c", x.get("close", 0))),
               v=float(x.get("v", x.get("volume", 0))))
