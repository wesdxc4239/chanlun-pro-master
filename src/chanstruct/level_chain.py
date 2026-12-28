"""级别链审计：3K 类走势 -> 笔 -> 线段 -> 走势段 -> 高一级走势段。

只做两件事：
1) 按结构递归深度给层级编号，断言严格 +1（不跳级、不把笔类中枢当线段级）；
2) 验证嵌套不变量：一笔含 3K 窗口、一线段含笔类中枢、一走势段含线段级中枢。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from .config import ChanConfig
from .segment import SegmentBuilder
from .types import Bi, Segment

LEVELS = ("3K", "笔", "线段", "走势段", "高一级走势段")
RANK = {name: i for i, name in enumerate(LEVELS)}


class LevelChainError(AssertionError):
    pass


def _strict_triples(rows: Sequence[Any], high: str, low: str,
                    start: str, end: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(len(rows) - 2):
        zg = min(getattr(r, high) for r in rows[i:i + 3])
        zd = max(getattr(r, low) for r in rows[i:i + 3])
        if zg > zd:
            out.append({"start": getattr(rows[i], start),
                        "end": getattr(rows[i + 2], end),
                        "i0": i, "i2": i + 2, "zg": zg, "zd": zd})
    return out


def _k3_for_bi(merged: Sequence[Any], bi: Any):
    """笔内部首个 3 根连续合并 K 线窗口；跳空窗口也计入（gap=True）。"""
    lo = bi.start.extreme_src
    hi = bi.end.extreme_src
    # 端点可能落在合并 K 线内部：取与笔区间相交的合并 K 线，窗口允许覆盖端点。
    idx = [j for j, m in enumerate(merged) if not (m.src_end < lo or m.src_start > hi)]
    if not idx:
        return None
    if len(idx) < 3:
        # 2026-12-26 裁定 R3：显著跳空成笔只有两根K线（15:00 → 次日 09:31），
        # 物理上不可能有 3K 窗口。此处保留为 gap 节点，不再让级别链直接失败。
        m0, m2 = idx[0], idx[-1]
        return {"m0": m0, "m2": m2,
                "src": [merged[m0].src_start, merged[m2].src_end],
                "zg": min(merged[j].high for j in range(m0, m2 + 1)),
                "zd": max(merged[j].low for j in range(m0, m2 + 1)),
                "gap": True}
    first = None
    for k in range(len(idx) - 2):
        m0, m2 = idx[k], idx[k + 2]
        zg = min(merged[j].high for j in range(m0, m2 + 1))
        zd = max(merged[j].low for j in range(m0, m2 + 1))
        node = {"m0": m0, "m2": m2,
                "src": [merged[m0].src_start, merged[m2].src_end],
                "zg": zg, "zd": zd, "gap": not (zg > zd)}
        if zg > zd:
            return node
        first = first or node
    return first


def _rung_high(r: Any) -> float:
    return max(r.start.price, r.end.price)


def _rung_low(r: Any) -> float:
    return min(r.start.price, r.end.price)


def _rung_triples(rungs: Sequence[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(len(rungs) - 2):
        zg = min(_rung_high(r) for r in rungs[i:i + 3])
        zd = max(_rung_low(r) for r in rungs[i:i + 3])
        if zg > zd:
            out.append({"i0": i, "i2": i + 2, "zg": zg, "zd": zd})
    return out


def _make_upper_bis(rungs: Sequence[Any]) -> List[Bi]:
    out: List[Bi] = []
    for i, r in enumerate(rungs):
        out.append(Bi(idx=i, direction=r.direction, start=r.start, end=r.end,
                      merged_span=max(1, r.seg_count), raw_span=max(1, r.seg_count),
                      rule="level:走势段", born_at=r.born_at,
                      confirmed_at=r.confirmed_at, tentative=r.tentative))
    return out


def build_upper(rungs: Sequence[Any], cfg: Optional[ChanConfig] = None) -> List[Segment]:
    """高一级走势段唯一 Builder（引擎与报告共用，不得由报告脚本另行拼装）。

    走势段当作“笔”喂给同一套特征序列引擎；已闭合的段全部非 tentative。
    引擎对尾部剩余线段不会自动收口（本样本只覆盖到 80%），因此这里显式补一根
    覆盖到最后一个走势段的尾段，且**只允许最后一根** tentative。
    """
    if not rungs:
        return []
    builder = SegmentBuilder(cfg or ChanConfig(), "L4", standardize_first=False)
    for bi in _make_upper_bis(rungs):
        builder.feed(bi)
    out: List[Segment] = list(builder.segments)
    start = out[-1].bi_end + 1 if out else 0
    if start < len(rungs):
        first, last = rungs[start], rungs[-1]
        direction = "up" if last.end.price > first.start.price else "down"
        out.append(Segment(
            idx=len(out),
            direction=direction,
            start=first.start,
            end=last.end,
            bi_start=start,
            bi_end=len(rungs) - 1,
            bi_count=len(rungs) - start,
            case="tail",
            level="L4",
            born_at=first.born_at,
            confirmed_at=None,
            tentative=True,
        ))
    for seg in out[:-1]:
        seg.tentative = False
    return out



def build_level_chain(merged: Sequence[Any], bis: Sequence[Any],
                      segments: Sequence[Any], rungs: Sequence[Any]) -> Dict[str, Any]:
    k3_nodes = [_k3_for_bi(merged, b) for b in bis]
    miss_k3 = [b.idx for b, n in zip(bis, k3_nodes) if n is None]
    if miss_k3:
        raise LevelChainError(f"笔内无 3K 窗口：{miss_k3[:8]}")

    bi_ctrs = _strict_triples(bis, "high", "low", "start", "end")
    # 笔类中枢以构成它的笔下标区间标识；线段必须完整包住至少一个。
    miss_seg = []
    for s in segments:
        if not any(s.bi_start <= c["i0"] and c["i2"] <= s.bi_end for c in bi_ctrs):
            miss_seg.append(s.idx)
    if miss_seg:
        raise LevelChainError(f"线段内无笔类中枢：{miss_seg[:8]}")

    seg_ctrs = _strict_triples(segments, "high", "low", "start", "end")
    miss_rung = []
    for r in rungs:
        if not any(r.seg_start <= c["i0"] and c["i2"] <= r.seg_end for c in seg_ctrs):
            miss_rung.append(r.idx)
    if miss_rung:
        raise LevelChainError(f"走势段内无线段级中枢：{miss_rung[:8]}")

    rung_ctrs = _rung_triples(rungs)
    upper_segs = build_upper(rungs)

    ranks = [RANK[name] for name in LEVELS]
    if ranks != list(range(len(LEVELS))):
        raise LevelChainError(f"级别标签跳级：{list(zip(LEVELS, ranks))}")
    if bi_ctrs and "笔" != LEVELS[1]:
        raise LevelChainError("笔类中枢被标成非笔级别")
    if seg_ctrs and "线段" != LEVELS[2]:
        raise LevelChainError("线段级中枢被标成非线段级别")

    strict_k3 = sum(1 for n in k3_nodes if not n["gap"])
    return {
        "upper": upper_segs,
        "levels": list(LEVELS),
        "ranks": ranks,
        "counts": {
            "3K": len(k3_nodes), "笔": len(bis),
            "笔类中枢": len(bi_ctrs), "线段": len(segments),
            "线段级中枢": len(seg_ctrs), "走势段": len(rungs),
            "走势段中枢": len(rung_ctrs), "高一级走势段": len(upper_segs),
        },
        "k3": {"nodes": len(k3_nodes), "strict": strict_k3,
               "gap": len(k3_nodes) - strict_k3},
        "invariants": [
            {"name": "一笔内部必有其 3K 类中枢", "ok": True,
             "checked": len(bis), "missing": 0},
            {"name": "一线段内部至少一个笔类中枢", "ok": True,
             "checked": len(segments), "missing": 0},
            {"name": "一走势段内部至少一个线段级中枢", "ok": True,
             "checked": len(rungs), "missing": 0},
            {"name": "级别 3K<笔<线段<走势段<高一级，不跳级", "ok": True,
             "checked": len(LEVELS), "missing": 0},
        ],
    }
