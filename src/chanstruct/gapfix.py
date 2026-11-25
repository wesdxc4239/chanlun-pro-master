"""人工校验口径修正（batch 复核层）。

三处口径都要求"看到后续笔之后才能定稿"，而引擎的流式结构必须即时产出，因此不放进
SegmentBuilder 的在线路径，改为在整段数据复算后做一次批量校正，再用校正结果重建
线段 → 线段中枢 → 走势段，保证下游图层与校正后的笔/线段一致。

口径来源（用户逐条确认）：
1. 起点选取：A0 = 第一根K线；第一段线段的起点取"第一个成立的特征序列分型的第二元素
   极值"，即段内同向笔起点里最极端的那个（上证 2025-09-01 09:52 的 3853.66）。
2. 线段被笔破坏：线段分型的第二特征元素极值被后续同向一笔突破时，原线段延续，终点
   改到该笔终点（上证 09-17 13:34→09-18 09:35 的段，因 09-18 09:49→10:27 这一笔
   创出 3899.96 而延伸到 10:27）。突破幅度在 segment_end_tie_ratio 内视为同一极值，不算破坏。
3. K线缺口：与笔同向 -> 折算 1 根K线（在笔层 _span_ok 计入）；与笔反向 -> 缺口本身
   折算为一笔反向笔；与线段反向且缺口空间包含最后一个中枢区间 -> 可折算为一条线段。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .config import ChanConfig
from .types import Bar, Bi, Endpoint, Segment


# ---------------------------------------------------------------- 缺口识别
def no_overlap_gaps(bars: Sequence[Bar], min_ratio: float = 0.0) -> List[Dict[str, Any]]:
    """相邻两根K线价格区间无重叠（且相对幅度 >= min_ratio）即缺口；默认不按幅度筛选。"""
    out: List[Dict[str, Any]] = []
    for i in range(1, len(bars)):
        p, c = bars[i - 1], bars[i]
        if c.low > p.high and p.high > 0 and (c.low - p.high) / p.high >= min_ratio:
            out.append(dict(i=i, dir="up", lo=p.high, hi=c.low,
                            mag=(c.low - p.high) / p.high, prev_dt=p.dt, cur_dt=c.dt))
        elif c.high < p.low and p.low > 0 and (p.low - c.high) / p.low >= min_ratio:
            out.append(dict(i=i, dir="down", lo=c.high, hi=p.low,
                            mag=(p.low - c.high) / p.low, prev_dt=p.dt, cur_dt=c.dt))
    return out


def _ep(kind: str, i: int, bars: Sequence[Bar]) -> Endpoint:
    b = bars[i]
    return Endpoint(
        kind=kind,
        m_idx=i,
        src_idx=i,
        dt=b.dt,
        price=b.high if kind == "top" else b.low,
        extreme_src=i,
        extreme_dt=b.dt,
    )


def _mk(direction: str, start: Endpoint, end: Endpoint, template: Bi, note: Dict[str, Any]) -> Bi:
    return Bi(
        idx=0,
        direction=direction,
        start=start,
        end=end,
        merged_span=abs(end.m_idx - start.m_idx) + 1,
        raw_span=abs(end.extreme_src - start.extreme_src) + 1,
        rule=template.rule,
        born_at=end.extreme_src,
        confirmed_at=end.extreme_src,
        tentative=False,
        extended=False,
        standardized=False,
        evidence={"gap_split": note, "config_hash": (template.evidence or {}).get("config_hash")},
    )


def _fx_at(fractals: Optional[Sequence[Any]], src: int, kind: str):
    """按极值K线位置与顶/底取 K 线分型。"""
    for fx in fractals or []:
        if fx.extreme_src == src and fx.kind == kind:
            return fx
    return None


def _bi_struct_ok(bi: Bi, fractals: Optional[Sequence[Any]]) -> bool:
    """口径：原笔自身必须满足笔结构——两端分别是顶/底K线分型，且两分型之间有独立K线。"""
    if fractals is None:
        return True
    s_kind = "bottom" if bi.direction == "up" else "top"
    e_kind = "top" if bi.direction == "up" else "bottom"
    f0 = _fx_at(fractals, bi.start.extreme_src, s_kind)
    f1 = _fx_at(fractals, bi.end.extreme_src, e_kind)
    if f0 is None or f1 is None:
        return False
    # bar_indices = [left.src_start, left.src_end, mid.src_start, mid.src_end, right.src_start, right.src_end]
    return f0.bar_indices[-1] < f1.bar_indices[0]


def split_gap_bis(bars: Sequence[Bar], bis: Sequence[Bi], min_ratio: float = 0.0,
                  fractals: Optional[Sequence[Any]] = None) -> tuple:
    """口径 3b：与笔反向的缺口折算为一笔反向笔，终点在缺口形成的最低价（向上缺口取最高价）。

    准入收紧（人工校验口径）：只有同时满足下列两条才拆出反向笔，否则该缺口按实体K线计——
    1. 原笔自身满足笔结构（两端为顶/底K线分型，且分型之间存在独立K线）；
    2. 反向缺口区间破坏了该笔在缺口之前最后一个K线分型的三元素价格区间
       （上涨笔取向下缺口跌破分型最低点，下跌笔镜像）。

    返回 (新的笔序列, 事件列表, 准入缺口K线集合)。
    """
    gaps = no_overlap_gaps(bars, min_ratio)
    out: List[Bi] = []
    events: List[Dict[str, Any]] = []
    qual: set = set()
    for bi in bis:
        if not _bi_struct_ok(bi, fractals):
            out.append(bi)
            continue
        a0, a1 = sorted((bi.start.extreme_src, bi.end.extreme_src))
        inner = [g for g in gaps if a0 < g["i"] <= a1 and g["dir"] != bi.direction]
        if not inner:
            out.append(bi)
            continue
        up = bi.direction == "up"
        cur_src = a0
        pts: List[Endpoint] = [bi.start]
        used: List[Dict[str, Any]] = []
        for g in inner:
            gi = g["i"]
            if gi <= cur_src:
                continue
            need = "top" if up else "bottom"
            fx = None
            for f in fractals or []:
                if f.kind != need or not (cur_src < f.extreme_src < gi):
                    continue
                if fx is None or f.extreme_src > fx.extreme_src:
                    fx = f
            if fx is None:
                continue
            band_lo = min(fx.evidence["lows"])
            band_hi = max(fx.evidence["highs"])
            broke = (g["lo"] < band_lo) if up else (g["hi"] > band_hi)
            if not broke:
                continue
            qual.add(gi)
            pre = _ep(need, fx.extreme_src, bars)
            best, j = gi, gi
            if up:
                while j < a1:
                    if bars[j].low < bars[best].low:
                        best = j
                    if bars[j].high > pre.price:
                        break
                    j += 1
                ge = _ep("bottom", best, bars)
            else:
                while j < a1:
                    if bars[j].high > bars[best].high:
                        best = j
                    if bars[j].low < pre.price:
                        break
                    j += 1
                ge = _ep("top", best, bars)
            pts.append(pre)
            pts.append(ge)
            used.append(g)
            cur_src = best
        pts.append(bi.end)

        # 去掉重复端点、合并同向端点（取更极端者），保证笔的方向严格交替
        clean: List[Endpoint] = [pts[0]]
        for p in pts[1:]:
            if p.extreme_src == clean[-1].extreme_src:
                continue
            if p.kind == clean[-1].kind:
                if (p.price >= clean[-1].price) if p.kind == "top" else (p.price <= clean[-1].price):
                    clean[-1] = p
                continue
            clean.append(p)
        if len(clean) < 3:
            out.append(bi)
            continue

        for s, e in zip(clean, clean[1:]):
            d = "up" if s.kind == "bottom" else "down"
            nb = _mk(d, s, e, bi, dict(
                bars=[g["i"] for g in used], bi=bi.idx, pieces=len(clean) - 1,
                gap_dirs=[g["dir"] for g in used],
            ))
            out.append(nb)
        events.append(dict(
            bi=bi.idx, direction=bi.direction,
            old=[bi.start.price, bi.end.price],
            gaps=[dict(bar=g["i"], dir=g["dir"], lo=g["lo"], hi=g["hi"], mag=g["mag"]) for g in used],
            absorbed=len([g for g in inner if g["i"] in qual]) - len(used),
            pieces=[(p[0].price, p[1].price) for p in zip(clean, clean[1:])],
        ))
    for k, b in enumerate(out):
        b.idx = k
    return out, events, qual


# ---------------------------------------------------------------- 口径 1
def rebase_first_segment(bis: Sequence[Bi], segs: List[Segment], cfg: ChanConfig) -> List[Dict[str, Any]]:
    """第一段线段起点回锚到段内同向笔起点里的最极端处（特征序列分型第二元素极值）。"""
    events: List[Dict[str, Any]] = []
    if not segs:
        return events
    seg = segs[0]
    s = seg.bi_start
    up = seg.direction == "up"
    best: Optional[int] = None
    for i in range(s, seg.bi_end + 1):
        if (i - s) % 2 != 0:
            continue
        if i == s:
            continue
        if seg.bi_end - i + 1 < 3:      # 回锚后段内仍需至少三笔
            continue
        px = bis[i].start.price
        if best is None or ((px < bis[best].start.price) if up else (px > bis[best].start.price)):
            best = i
    if best is None:
        return events
    px = bis[best].start.price
    if (px >= seg.start.price) if up else (px <= seg.start.price):
        return events
    events.append(dict(seg=seg.idx, old_bi=seg.bi_start, new_bi=best,
                       old_dt=str(seg.start.dt), old_price=seg.start.price,
                       new_dt=str(bis[best].start.dt), new_price=px))
    seg.start = bis[best].start
    seg.bi_start = best
    seg.bi_count = seg.bi_end - best + 1
    seg.born_at = bis[best].born_at
    seg.evidence["rebase_start"] = {"bi": best, "price": px}
    return events


# ---------------------------------------------------------------- 口径 2
def extend_on_break(bis: Sequence[Bi], segs: List[Segment], cfg: ChanConfig) -> List[Dict[str, Any]]:
    """相邻线段交界处：只允许“相邻反向线段中紧跟交界的第一根反向笔”突破前段端点。

    人工校验口径：被笔破坏只针对相邻反向线段里的反向笔（即交界后第一根同向前段方向的笔）
    突破第二特征元素极值才生效，后续任意一笔的突破都不算延伸依据。
    突破幅度需超过 segment_end_tie_ratio（同一极值区域内不算破坏）。延伸后前后两段
    都必须仍有至少三笔，否则不延伸（避免把后段压成不足三笔的残段）。
    """
    events: List[Dict[str, Any]] = []
    tol_r = cfg.segment_end_tie_ratio
    i = 0
    while i < len(segs) - 1:
        a, b = segs[i], segs[i + 1]
        if a.tentative or b.tentative or b.bi_start != a.bi_end + 1:
            i += 1
            continue
        up = a.direction == "up"
        tol = abs(a.start.price) * tol_r
        j = a.bi_end + 2          # 交界后第一根同向前段方向的笔（相邻反向线段里的反向笔）
        if j > b.bi_end:
            i += 1
            continue
        px = bis[j].end.price
        broke = (px > a.end.price + tol) if up else (px < a.end.price - tol)
        best = j if broke else None
        if best is None or best - a.bi_start + 1 < 3 or b.bi_end - best < 3:
            i += 1
            continue
        events.append(dict(
            seg=a.idx, next_seg=b.idx, direction=a.direction,
            old_end=[str(a.end.dt), a.end.price], new_end=[str(bis[best].end.dt), bis[best].end.price],
            break_bi=best, old_next_bis=[b.bi_start, b.bi_end], new_next_bis=[best + 1, b.bi_end],
        ))
        a.end = bis[best].end
        a.bi_end = best
        a.bi_count = best - a.bi_start + 1
        a.evidence["extended_to_bi"] = best
        b.start = bis[best].end
        b.bi_start = best + 1
        b.bi_count = b.bi_end - best
        b.evidence["start_from_bi"] = best + 1
        i += 1
    return events


def remaining_breaks(bis: Sequence[Bi], segs: Sequence[Segment], cfg: ChanConfig) -> List[Dict[str, Any]]:
    """校正后仍存在的“交界后第一根反向笔突破前段端点”情形，供如实披露。"""
    out: List[Dict[str, Any]] = []
    tol_r = cfg.segment_end_tie_ratio
    for i in range(len(segs) - 1):
        a, b = segs[i], segs[i + 1]
        up = a.direction == "up"
        tol = abs(a.start.price) * tol_r
        j = a.bi_end + 2
        if j > b.bi_end:
            continue
        px = bis[j].end.price
        if (px > a.end.price + tol) if up else (px < a.end.price - tol):
            out.append(dict(seg=a.idx, bi=j, price=px, end=a.end.price))
    return out


# ---------------------------------------------------------------- 口径 2（笔破坏分型）
def broken_ends(bis: Sequence[Bi], cfg: ChanConfig) -> Dict[int, Dict[str, Any]]:
    """标出"线段终结分型被反向序列第二元素突破"的候选端点。

    口径（用户确认）：线段出现特征序列分型而终结后，在反向特征序列分型尚未出现时，
    若原线段第二特征序列分型元素的极值被某个反向特征序列分型的第二特征序列元素突破，
    则该分型被破坏、原线段不算结束，需延续到下一个特征序列分型才可终结。

    实现：对每个笔端点 e，取其后同向笔构成反向特征序列（原始元素，不做包含合并），
    **首个**成立的分型即定夺：
      - 延续型分型（向上段找顶、向下段找底）：第二元素越过 e 的终点则记破坏；
      - 反转型分型（向上段找底、向下段找顶）：说明"反向特征序列分型已出现"，
        前置条件不成立，立即终止，不再判破坏。
    不合并是因为合并会吞掉真实极值（10-22 的 3916.29、11-10 的 3990.84 都会被并掉）。
    """
    from .inclusion import is_contained
    from .segment import _fe

    tol_r = cfg.segment_end_tie_ratio
    out: Dict[int, Dict[str, Any]] = {}
    for e in range(1, len(bis) - 4):
        up = bis[e].direction == "up"
        end_px = bis[e].end.price
        tol = abs(bis[e].start.price) * tol_r
        seq = [_fe(bis[i], k) for k, i in enumerate(range(e + 2, min(len(bis), e + 13), 2))]
        if len(seq) < 3:
            continue
        for i in range(1, len(seq) - 1):
            a, b, c = seq[i - 1], seq[i], seq[i + 1]
            if is_contained(a.high, a.low, b.high, b.low) or is_contained(b.high, b.low, c.high, c.low):
                continue
            top = b.high > a.high and b.high > c.high
            bot = b.low < a.low and b.low < c.low
            if not (top or bot):
                continue
            if up:
                if top:
                    if b.high > end_px + tol:
                        out[e] = dict(
                            bi=e,
                            direction="up",
                            old_end=[str(bis[e].end.dt), end_px],
                            breaker_bi=b.bi_idx,
                            breaker_px=b.high,
                            reverse_fx=[a.bi_idx, b.bi_idx, c.bi_idx],
                        )
                    break
                break
            if bot:
                if b.low < end_px - tol:
                    out[e] = dict(
                        bi=e,
                        direction="down",
                        old_end=[str(bis[e].end.dt), end_px],
                        breaker_bi=b.bi_idx,
                        breaker_px=b.low,
                        reverse_fx=[a.bi_idx, b.bi_idx, c.bi_idx],
                    )
                break
            break
    return out


def build_extension_report(base_segs: Sequence[Segment], new_segs: Sequence[Segment],
                           broken: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """比较启用"禁止被破坏端点"前后的线段，给出因分型被破坏而延续的清单。"""
    by_start = {s.bi_start: s for s in new_segs}
    out: List[Dict[str, Any]] = []
    for ba in base_segs:
        na = by_start.get(ba.bi_start)
        if na is None or na.bi_end <= ba.bi_end:
            continue
        info = broken.get(ba.bi_end, {})
        out.append(dict(
            seg=ba.idx,
            direction=ba.direction,
            old_start_bi=ba.bi_start,
            old_bi=ba.bi_end,
            new_bi=na.bi_end,
            old_end=[str(ba.end.dt), ba.end.price],
            new_end=[str(na.end.dt), na.end.price],
            breaker_bi=info.get("breaker_bi"),
            breaker_px=info.get("breaker_px"),
            reverse_fx=info.get("reverse_fx"),
        ))
    return out


# ---------------------------------------------------------------- 口径 3c
def detect_gap_segments(bars: Sequence[Bar], segs: Sequence[Segment], pivots: Sequence[Any],
                        min_ratio: float = 0.0) -> List[Dict[str, Any]]:
    """口径 3c 探测：缺口与所在线段反向，且缺口空间包含该线段之前最后一个中枢区间。

    满足时该缺口可折算为一条线段；本数据若未触发则返回空列表。
    """
    out: List[Dict[str, Any]] = []
    for g in no_overlap_gaps(bars, min_ratio):
        seg = None
        for s in segs:
            if s.start.extreme_src <= g["i"] - 1 <= s.end.extreme_src:
                seg = s
                break
        if seg is None or g["dir"] == seg.direction:
            continue
        before = [p for p in pivots if p.seg_end < seg.idx]
        if not before:
            continue
        p = before[-1]
        if g["lo"] <= p.zd and g["hi"] >= p.zg:
            out.append(dict(gap_bar=g["i"], gap_dir=g["dir"], gap=[g["lo"], g["hi"]],
                            seg=seg.idx, pivot=p.idx, zone=[p.zd, p.zg]))
    for k, x in enumerate(out):
        x["idx"] = k
    return out


# ---------------------------------------------------------------- 缺口分类统计
def classify_gaps(bars: Sequence[Bar], bis: Sequence[Bi], segs: Sequence[Segment],
                  pivots: Sequence[Any], min_ratio: float = 0.0,
                  qual_rev: Optional[set] = None) -> Dict[str, Any]:
    """按三类口径给全部缺口归类，供报告计数（不改变结构，只做统计）。

    1. 与所在笔同向 -> 折算 1 根实体K线；
    2. 与所在笔反向且通过准入（原笔满足笔结构 + 缺口破坏最后一个K线分型区间）
       -> 折算 1 笔反向笔（若同时满足口径 3 则归入线段）；未通过准入的反向缺口按实体K线计；
    3. 与所在线段反向且缺口空间包含最后一个中枢区间 -> 折算 1 条线段；
    其余（缺口不在任何笔的端点区间内）-> 按一笔处理（已体现在笔的边界上）。
    """
    gaps = no_overlap_gaps(bars, min_ratio)
    seg_hits = {(x["gap_bar"], x["seg"]) for x in
                detect_gap_segments(bars, segs, pivots, min_ratio)} if segs else set()
    kline, reverse, segment, other = [], [], [], []
    for g in gaps:
        owner = None
        for b in bis:
            a0, a1 = sorted((b.start.extreme_src, b.end.extreme_src))
            if a0 < g["i"] <= a1:
                owner = b
                break
        if owner is None:
            other.append(dict(bar=g["i"], dir=g["dir"], mag=g["mag"]))
            continue
        if g["dir"] == owner.direction:
            kline.append(dict(bar=g["i"], dir=g["dir"], mag=g["mag"], bi=owner.idx))
            continue
        seg = next((s for s in segs if s.start.extreme_src < g["i"] <= s.end.extreme_src), None)
        hit = seg is not None and (g["i"], seg.idx) in seg_hits
        if hit:
            segment.append(dict(bar=g["i"], dir=g["dir"], mag=g["mag"], bi=owner.idx, seg=seg.idx))
        elif qual_rev is not None and g["i"] in qual_rev:
            reverse.append(dict(bar=g["i"], dir=g["dir"], mag=g["mag"], bi=owner.idx))
        else:
            kline.append(dict(bar=g["i"], dir=g["dir"], mag=g["mag"], bi=owner.idx, fallback=True))
    return dict(total=len(gaps), kline=kline, reverse=reverse, segment=segment, other=other)


# ---------------------------------------------------------------- 汇总复算
def recalibrate(bars: Sequence[Bar], cfg: ChanConfig) -> Dict[str, Any]:
    """按三处校验口径重算：笔（缺口 3a/3b）→ 线段（起点回锚、被笔破坏后延伸）→ 中枢 → 走势段。"""
    from .engine import ChanEngine
    from .pivot import PivotBuilder
    from .rungs import RungBuilder
    from .segment import SegmentBuilder

    eng = ChanEngine(cfg, "")
    eng.rebuild(bars)
    base_bis = list(eng.bi.bis)
    cur_bi = eng.bi.current()

    if cfg.gap_enabled:
        bis, split_events, qual_rev = split_gap_bis(
            bars, base_bis, cfg.gap_min_ratio, eng.fractals.fractals)
    else:
        bis, split_events, qual_rev = list(base_bis), [], set()
    if cur_bi is not None:
        cur_bi.idx = len(bis)
        bis.append(cur_bi)

    sb = SegmentBuilder(cfg, cfg.level, bars)
    for b in bis:
        sb.feed(b)
    segs = list(sb.segments)
    cur_seg = sb.current()

    # 用户 2026-11 口径：取消"笔破坏分型 -> 原线段延续"通道，线段只由特征序列分型决定。
    extend_events: list = []
    leftover: list = []

    rebase_events = rebase_first_segment(bis, segs, cfg)

    pb = PivotBuilder(cfg, cfg.level, bars)
    for s in segs:
        pb.feed(s)
    pivots = list(pb.pivots)

    gap_seg_hits = (detect_gap_segments(bars, segs, pivots, cfg.gap_min_ratio)
                    if cfg.gap_enabled else [])
    gap_classes = (classify_gaps(bars, base_bis, segs, pivots, cfg.gap_min_ratio, qual_rev)
                   if cfg.gap_enabled else dict(total=0, kline=[], reverse=[], segment=[], other=[]))

    segs_out = list(segs)
    if cur_seg is not None:
        cur_seg.idx = len(segs_out)
        segs_out.append(cur_seg)
        # 尾部闭合（用户 2026-11 口径）：末段终点由"顶/底特征序列分型终结于第二特征序列
        # 元素极值"定死；其后的剩余笔按同一套线段判定逐段续接为 pending 线段（与上一段反向、
        # 三笔以上、端点为同向推进极值），直到笔被覆盖到最后，保证不留断连。
        k_end = len(bis) - 1
        while segs_out[-1].bi_end < k_end:
            s2 = segs_out[-1].bi_end + 1
            if s2 + 2 > k_end or bis[s2].direction == segs_out[-1].direction:
                break
            k = sb._pending_end(s2, bis[s2].direction == "up")
            if k is None or k > k_end or k < s2 + 2:
                break
            nxt = sb._make(s2, k, case="pending", tentative=True)
            nxt.idx = len(segs_out)
            segs_out.append(nxt)
    rb = RungBuilder(cfg, cfg.level, bars)
    rungs = rb.rebuild(segs_out, pivots)

    return dict(
        bars=bars, bis=bis, segments=segs_out, pivots=pivots, rungs=rungs,
        fixes=dict(
            gaps=no_overlap_gaps(bars, cfg.gap_min_ratio) if cfg.gap_enabled else [],
            split_bis=split_events, rebase=rebase_events, extend=extend_events,
            leftover=leftover, gap_segment_hits=gap_seg_hits, gap_classes=gap_classes,
            qual_rev=sorted(qual_rev),
            assisted=[b.idx for b in base_bis if b.raw_span < 5],
        ),
    )

