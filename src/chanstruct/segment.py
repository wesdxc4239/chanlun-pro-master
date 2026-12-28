"""第 4 层：特征序列 -> 线段（用户 2026-11 口径）。

口径（用户逐条确认）：
1. 特征序列元素 = 与该线段反向的笔：上涨线段取下跌笔，下跌线段取上涨笔。
   基础扫描 = 合并序列 + 全部连续三元素，逐个三元素判定分型。
2. 上涨线段在本方向特征序列里找顶分型（中项高点高于左右两项），分型成立即把终点定在
   第二特征序列元素极值（合并后承载最高点的那一笔的终点）。下跌线段镜像找底分型。
3. 相邻反向分型确认（缺口决定严宽）：
   - 前一分型第一、第二元素间有缺口 -> 当前相邻反向分型走严档：三元素两两无包含；
   - 无缺口 -> 走宽档：第一元素不参与合并，只审第二、第三元素无包含。
   该包含处理只用于“缺口后确认反向分型”这一步，不传递到后续分型判断。
4. 包含方向：顶分型向上包含（高点取高、低点取高）；底分型向下包含（高点取低、低点取低）。
5. 取消“笔破坏分型 -> 原线段延续”通道：分型满足即终结，不满足则延续。
   分型确认完成前，若反向笔已越过该分型极值（原始价格，不含合并抹平），则该分型作废，
   继续向后寻找；确认完成后出现的更高/更低点属于下一段，不再回改。
6. 段与段严格首尾相连、涨跌交替：下一段永远从上一段终点后的第一笔起算，不跳笔、不留空段。
   端点直接取分型第二特征元素所在笔的终点，不做极值外推、不用容差比对。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import ChanConfig
from .gates import AuditLog, check_segment_chain, check_segment_start_break
from .inclusion import is_contained
from .types import Bar, Bi, FeatureElement, Segment


# ---------------------------------------------------------------- 特征元素
def _fe(bi: Bi, idx: int) -> FeatureElement:
    """把一笔转成特征序列元素（元素区间 = 该笔的高低区间）。"""
    return FeatureElement(
        idx=idx,
        bi_idx=bi.idx,
        direction=bi.direction,
        high=bi.high,
        low=bi.low,
        src=[bi.start.extreme_src, bi.end.extreme_src],
    )


def _merge_pair(a: FeatureElement, b: FeatureElement, up: bool) -> FeatureElement:
    """包含合并。

    up=True  -> 向上包含（顶分型）：高点取高、低点取高；
    up=False -> 向下包含（底分型）：高点取低、低点取低。
    合并后的 bi_idx 取“承载极值”的那一笔，供端点定位与确认边界使用。
    """
    if up:
        high, low = max(a.high, b.high), max(a.low, b.low)
        bi_idx = a.bi_idx if a.high > b.high else b.bi_idx
    else:
        high, low = min(a.high, b.high), min(a.low, b.low)
        bi_idx = a.bi_idx if a.low < b.low else b.bi_idx
    return FeatureElement(
        idx=a.idx,
        bi_idx=bi_idx,
        direction=a.direction,
        high=high,
        low=low,
        src=list(a.src) + list(b.src),
    )


def _merge_tracked(seq: Sequence[FeatureElement], up: bool, protect_first: bool
                   ) -> List[Tuple[FeatureElement, int, int]]:
    """包含处理并记录每个合并元素覆盖的原始下标区间 [start, end]。

    protect_first=True：第一元素不参与合并（无缺口宽档，只合并第二、三及以后）；
    protect_first=False：从第一对开始合并（缺口严档，三元素两两无包含）。
    """
    start = 1 if protect_first else 0
    out: List[Tuple[FeatureElement, int, int]] = [(el, t, t) for t, el in enumerate(seq[:start])]
    for t in range(start, len(seq)):
        out.append((seq[t], t, t))
        while len(out) >= start + 2 and len(out) >= 2 and is_contained(
                out[-2][0].high, out[-2][0].low, out[-1][0].high, out[-1][0].low):
            a, b = out[-2], out[-1]
            out[-2:] = [(_merge_pair(a[0], b[0], up), a[1], b[2])]
    return out


def merge_elements(seq: Sequence[FeatureElement], up: bool,
                   protect_first: bool = False) -> List[FeatureElement]:
    """特征序列包含处理（只返回元素本身）。"""
    return [el for el, _, _ in _merge_tracked(seq, up, protect_first)]


def _has_gap(e1: FeatureElement, e2: FeatureElement, up: bool) -> bool:
    """第一、第二元素区间严格无价格重叠（经典特征序列缺口判据）。"""
    return (e2.low > e1.high) if up else (e2.high < e1.low)


# ---------------------------------------------------------------- 构建器
class SegmentBuilder:
    """流式线段构建：特征序列分型唯一通道。"""

    def __init__(self, cfg: ChanConfig, level: str = "1m", bars: Optional[Sequence[Bar]] = None,
                 forbidden: Optional[Sequence[int]] = None, reverse_scan: bool = False,
                 audit: Optional[AuditLog] = None, standardize_first: bool = True):
        self.cfg = cfg
        self.level = level
        self.bars = bars
        self.bis: List[Bi] = []
        self.segments: List[Segment] = []
        self.audit = audit if audit is not None else AuditLog()
        # 走势段层（level="seg2"）的输入首元已由 _first_fractal_start 选定，
        # 不得在内部再跑一次“首段标准化”，否则会跳过前 1~2 条线段造成断链。
        self.standardize_first = standardize_first
        self.cur_start = 0
        self.cur_dir: Optional[str] = None
        # 兼容旧调用签名；新口径不再有“笔破坏禁忌端点”与“校正重建”分叉。
        self.forbidden = set()
        self.reverse_scan = False

    # ---- 对外 ----
    def feed(self, bi: Bi) -> List[Segment]:
        self.bis.append(bi)
        return self._drain()

    def recompute(self) -> List[Segment]:
        """用当前全部笔重算线段链（批量、带完整前视校验）。

        流式 feed 会在“下一段尚未成立”时提前锁定端点；重算把 `_next_ok` 放到
        完整笔序列上评估，避免 2014-06-16 那种“先锁段、之后永远接不上下段”的死锁。
        端点仍只落在历史 bar 上，position 不回退。
        """
        self.segments = []
        self.cur_start = 0
        self.cur_dir = None
        return self._drain()

    def current(self) -> Optional[Segment]:
        """未确认尾段：最后一个已出现分型的极值，否则最后一个同向推进笔的终点。"""
        if self.cur_dir is None or self.cur_start >= len(self.bis):
            return None
        s = self.cur_start
        up = self.cur_dir == "up"
        k = self._pending_end(s, up)
        if k is None or k <= s:
            return None
        return self._make(s, k, case="pending", tentative=True)

    # ---- 主循环 ----
    def _drain(self) -> List[Segment]:
        out: List[Segment] = []
        while True:
            if not self.segments and len(self.bis) >= 6 and self.standardize_first:
                # 2026-12-26 裁定 R2：首段标准化。首段不得从第 1 笔的起点直接起划，
                # 必须跳过引导笔，让首段起点落在引导序列的极值（本样本 09-01 09:52）。
                first = self._first_start()
                if first and first != self.cur_start:
                    self.cur_start = first
                    self.cur_dir = self.bis[self.cur_start].direction
            if self.cur_dir is None:
                if len(self.bis) < self.cfg.segment_min_bis:
                    break
                self.cur_dir = self.bis[self.cur_start].direction
            found = self._find_end()
            if found is None:
                # 旧实现：孤峰起始笔被当作“连接笔”直接 cur_start += 1 跳过（该笔不属于任何线段，
                # 造成 9 处断链、7 处同向相邻）。现在禁止丢弃：先撤销“让位”再找一次，
                # 让孤峰笔作为本段起点、吞并其后的反向段；仍找不到则保留为未确认尾段。
                up = self.cur_dir == "up"
                if (self.cur_start + 1 < len(self.bis)
                        and self._leading_spike(self.cur_start, up)):
                    found = self._find_end(allow_yield=False)
                if found is None:
                    break
            k, case, meta = found
            seg = self._make(self.cur_start, k, case=case, meta=meta)
            check_segment_chain(seg, self.segments[-1] if self.segments else None, self.audit)
            check_segment_start_break(seg, self.bis, self.bars, self.audit)
            out.append(seg)
            self.segments.append(seg)
            self.cur_start = k + 1
            if self.cur_start >= len(self.bis):
                self.cur_dir = None
                break
            self.cur_dir = self.bis[self.cur_start].direction
        return out

    # ---- 端点搜索 ----
    def _first_start(self) -> int:
        """首段标准化起点：跳过引导笔，取第一个“引导序列极值”的笔起点。

        扫描 s>=2 的同向笔起点，要求该点比它之前的全部笔端点更低（向上段）或更高
        （向下段）。本样本 s=2，即 2025-09-01 09:52 / 3853.66；它之前的 09:35→09:39
        两笔只作引导，不构成线段（裁定 R2）。
        """
        n = len(self.bis)
        for s in range(2, min(n - 2, 16)):
            if s % 2 != 0:
                continue
            p = self.bis[s].start.price
            up = self.bis[s].direction == "up"
            prior = [self.bis[i].start.price for i in range(s)]
            prior += [self.bis[i].end.price for i in range(s)]
            if not prior:
                continue
            if (up and p <= min(prior)) or ((not up) and p >= max(prior)):
                return s
        return 0

    def _find_end(self, allow_yield: bool = True):
        """逐候选端点扫描，返回 (终点笔下标, case, meta)。

        候选端点只取同向笔（与线段方向一致），按时间从早到晚；一旦命中即结束。
        allow_yield=True 时保留原「让位」规则：起始笔是孤峰且紧随其后的反向笔能独立成段，
        则本段让位于它（但若因此找不到端点，_drain 会以 allow_yield=False 重试，
        由孤峰笔作为本段起点，确保不丢笔）。
        """
        s = self.cur_start
        up = self.cur_dir == "up"
        skipped = None   # 因「孤峰让位」跳过的更早合法端点 (k, case, meta)
        for k in range(s + 2, len(self.bis), 2):
            # 2026-12-27 硬规则：段起点一旦被反向破位，必须停在破位前的同向极值，
            # 不得等到特征序列分型（本样本 seg103：10-30 10:35 / 4025.70）。
            # 但若破位之前已有被「孤峰让位」跳过的合法端点，优先用该端点：
            # 否则会把本应独立的内层线段吞进本段（一段含多段）。
            brk = self._start_break_end(s, k, up)
            if brk is not None:
                if (skipped is not None
                        and self.bis[skipped[0]].end.extreme_src < brk[1]["break_bar"]):
                    return skipped
                return brk[0], "break_start", brk[1]
            ctx = self._build_ctx(s, k, up)
            res = self._resolve_end(s, k, up, ctx, k)
            if res is None:
                continue
            # 起始单笔是孤峰时，若紧随其后的反向笔已能独立成段，则本段应让位于它。
            if allow_yield and self._leading_spike(s, up) and self._has_inner_segment(s, res[0], up):
                if skipped is None:
                    skipped = res
                continue
            return res
        if skipped is not None:
            return skipped
        return None

    def _start_break_end(self, s: int, k: int, up: bool):
        """段起点被反向破位 -> 返回 (破位前同向极值笔, meta)；否则 None。

        规则（2026-12-27 发起人硬不变量，一般化，不针对任何段特判）：
        同向段运行中，若反向走势跌破（向上段）/升破（向下段）段起点，本段必须在
        破位前的同向极值处终结，并从该极值起新的一段；不得等特征序列分型。
        只作用于线段层（走势段层 level="seg2" 不动）。
        """
        if self.bars is None or self.level == "seg2":
            return None
        start_bar = self.bis[s].start.extreme_src
        start_px = self.bis[s].start.price
        end_bar = self.bis[k].end.extreme_src
        brk = None
        for i in range(start_bar + 1, min(end_bar, len(self.bars) - 1) + 1):
            b = self.bars[i]
            if (b.low < start_px) if up else (b.high > start_px):
                brk = i
                break
        if brk is None:
            return None
        best = None
        for j in range(s + 2, k + 1, 2):
            if self.bis[j].end.extreme_src >= brk:
                break
            if not self._segment_ok(s, j, up):
                continue
            p = self.bis[j].end.price
            if best is None or ((p > self.bis[best].end.price) if up
                                else (p < self.bis[best].end.price)):
                best = j
        if best is None:
            return None
        meta = {
            "rule": "段起点被反向跌破/升破：在破位前同向极值终结（不待特征序列分型）",
            "case": "break_start",
            "gap": False,
            "gap_closed": False,
            "elements": [],
            "merged_tail": [],
            "confirm_bar": brk,
            "break_bar": brk,
            "start_price": start_px,
            "break_price": self.bars[brk].low if up else self.bars[brk].high,
            "extreme_pen": best,
            "extreme_price": self.bis[best].end.price,
        }
        return best, meta

    def _leading_spike(self, s: int, up: bool) -> bool:
        """起始同向笔是否是孤峰：比随后两条同向笔终点更极端。"""
        if s + 4 >= len(self.bis):
            return False
        p0 = self.bis[s].end.price
        p2 = self.bis[s + 2].end.price
        p4 = self.bis[s + 4].end.price
        return (p0 > p2 and p0 > p4) if up else (p0 < p2 and p0 < p4)

    def _has_inner_segment(self, s: int, e: int, up: bool) -> bool:
        """紧随起始笔之后的反向笔能否独立成段（至少 5 笔，避免把 3 笔回抽当段）。"""
        t = s + 1
        if t + 4 >= e:
            return False
        for u in range(t + 4, e, 2):
            ctx = self._build_ctx(t, u, not up)
            if ctx is None:
                continue
            if self._check_case1(ctx) is not None or self._check_case2(ctx) is not None:
                return True
        return False

    def _elements(self, s: int) -> List[FeatureElement]:
        """本方向的特征序列（与线段反向的笔）。"""
        return [_fe(self.bis[i], k) for k, i in enumerate(range(s + 1, len(self.bis), 2))]

    def _build_ctx(self, s: int, k: int, up: bool) -> Optional[Dict[str, Any]]:
        """候选端点 k 的特征序列上下文。

        e1 / e2 / e3 与 tail 一律保留原始元素；tail 从 e2 起做包含合并得到 merged，
        只用于判定分型。分型中项必须由 e2 自己承载极值，防止并入后面更高的笔把顶点
        凭空抬高（上证 2023-03-07）。
        """
        elems = self._elements(s)
        idx = (k - s) // 2
        if idx < 1 or idx + 1 >= len(elems):
            return None
        e1, e2, e3 = elems[idx - 1], elems[idx], elems[idx + 1]
        tail = elems[idx:]
        # 2026-12-26 裁定 R1：分型只由 e1/e2/e3 与包含合并后的右项判定，取消“反向必须
        # 先跌破中项低点”的前置条件。后者会把 09-01 11:22 的顶分型拖到 09-02 09:47
        # 的新高之后才评估，从而被倒推作废，导致一段吞并多段。
        merged = merge_elements(tail, up)
        middle = merged[0] if merged else e2
        gap = self._gap(e1, e2, up)
        if up:
            closed = (e3.low <= e1.high) if self.cfg.gap_close_rule == "e3_low_le_e1_high" \
                else is_contained(e2.high, e2.low, e3.high, e3.low)
        else:
            closed = (e3.high >= e1.low) if self.cfg.gap_close_rule == "e3_low_le_e1_high" \
                else is_contained(e2.high, e2.low, e3.high, e3.low)
        carrier = middle.bi_idx == e2.bi_idx
        if len(merged) < 2 or not carrier:
            fractal = False
        elif up:
            fractal = (middle.high > e1.high and middle.high > merged[1].high)
        else:
            fractal = (middle.low < e1.low and middle.low < merged[1].low)
        return {
            "s": s, "e": k, "up": up,
            "e1": e1, "e2": e2, "e3": e3, "tail": tail,
            "merged_tail": merged,
            "middle": middle,
            "gap": gap,
            "gap_closed": bool(gap and closed),
            "prefold": bool(gap and not closed),
            "fractal": fractal,
        }

    def _check_case1(self, ctx: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """无缺口：分型成立即终结，只审第二、三元素（中项保持原始区间）。"""
        if ctx is None or ctx["gap"] or not ctx["fractal"]:
            return None
        return self._meta(ctx, "case1", "无缺口：分型成立即终结（仅审第二、三元素）")

    def _check_case2(self, ctx: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """有缺口：需反向特征序列分型确认；缺口未封闭时把中项后的同向笔并入反向序列。"""
        if ctx is None or not ctx["gap"] or not ctx["fractal"]:
            return None
        if not self._reverse_fractal(ctx["e"], ctx["up"], ctx["prefold"]):
            return None
        return self._meta(ctx, "case2", "缺口后反向分型确认（严档：三元素两两无包含）")

    def _check_break2(self, k: int, up: bool, s: int = 0):
        """笔破坏第二条通道：转折点后三笔，第三笔越过第一笔结束位置即确认。

        只在 k 已不是段内同向极值时成立（k 仍创新高/新低说明线段还在延伸）。
        返回 (真实端点笔下标, "break2", meta)；真实端点是 k 之前更极端的同向笔。
        """
        if not self.cfg.segment_allow_break_confirm:
            return None
        if k + 3 >= len(self.bis):
            return None
        a1, a2, a3 = self.bis[k + 1], self.bis[k + 2], self.bis[k + 3]
        want = "down" if up else "up"
        if a1.direction != want or a2.direction != self.bis[k].direction \
                or a3.direction != want:
            return None

        best, best_k = None, None
        for i in range(k, s - 1, -2):
            if i < 0 or self.bis[i].direction != self.bis[k].direction:
                break
            px = self.bis[i].end.price
            if best is None or ((px > best) if up else (px < best)):
                best, best_k = px, i
        if best_k is None or best_k >= k:
            return None
        if not self._segment_ok(s, best_k, up):
            return None

        first_end = a1.end.price
        third_end = a3.end.price
        if not ((third_end < first_end) if up else (third_end > first_end)):
            return None

        cross_bar = None
        if self.bars:
            lo = min(a3.start.extreme_src, a3.end.extreme_src)
            hi = max(a3.start.extreme_src, a3.end.extreme_src)
            for i in range(max(0, lo), min(hi, len(self.bars) - 1) + 1):
                bar = self.bars[i]
                if (bar.low < first_end) if up else (bar.high > first_end):
                    cross_bar = i
                    break
        if cross_bar is None:
            cross_bar = a3.confirmed_at

        meta = {
            "rule": "笔破坏：转折点后三笔，第三笔越过第一笔结束位置",
            "gap": False,
            "elements": [a1.to_dict(), a2.to_dict(), a3.to_dict()],
            "merged_tail": [],
            "confirm_bar": cross_bar,
            "first_leg_end": first_end,
            "cross_bar": cross_bar,
            "third_confirmed_at": a3.confirmed_at,
        }
        return best_k, "break2", meta

    def _resolve_end(self, s: int, k: int, up: bool, ctx, kk: int):
        if not self._segment_ok(s, k, up) or not self._next_ok(k, up):
            return self._check_break2(k, up, s)
        c1 = self._check_case1(ctx)
        if c1 is not None:
            return k, "case1", c1
        c2 = self._check_case2(ctx)
        if c2 is not None:
            return k, "case2", c2
        return self._check_break2(k, up, s)

    def _meta(self, ctx: Dict[str, Any], case: str,
              rule: str) -> Dict[str, Any]:
        return {
            "rule": rule,
            "gap": ctx["gap"],
            "gap_closed": ctx["gap_closed"],
            "prefold": ctx["prefold"],
            "elements": [ctx["e1"].to_dict(), ctx["e2"].to_dict(),
                         ctx["e3"].to_dict()],
            "merged_tail": [el.to_dict() for el in ctx["merged_tail"]],
            "confirm_bar": self._confirm_bar(ctx["e3"]),
            "case": case,
        }

    def _gap(self, e1: FeatureElement, e2: FeatureElement, up: bool) -> bool:
        """特征序列缺口：第一、第二元素价格区间严格不重叠。"""
        return _has_gap(e1, e2, up)

    def _merge_23(self, elems: List[FeatureElement], i: int, up: bool):
        """按口径合并第二、第三元素，直到二者无包含；第一元素不参与。"""
        x2 = elems[i]
        j = i + 1
        while j < len(elems) and is_contained(x2.high, x2.low, elems[j].high, elems[j].low):
            x2 = _merge_pair(x2, elems[j], up)
            j += 1
        return x2, j

    def _reverse_fractal(self, e: int, up: bool, prefold: bool) -> bool:
        """反向特征序列分型是否成立（缺口后的严档确认）。

        e       : 候选端点笔；其后的反向笔构成确认序列。
        prefold : 缺口未封闭时，把中项后的同向笔并入反向序列首元素。
        严档要求三个（合并后的）元素两两无包含；确认前若原始价格已越过端点极值，
        该分型作废。
        """
        if self.level == "seg2":
            return True
        seq = [_fe(self.bis[i], t)
               for t, i in enumerate(range(e + 2, min(len(self.bis), e + 11), 2))]
        if prefold and e + 1 < len(self.bis):
            seq = [_fe(self.bis[e + 1], -1)] + seq
        if len(seq) < 3:
            return False
        merged = _merge_tracked(seq, up=not up, protect_first=True)
        if len(merged) < 3:
            return False
        limit = self.bis[e].end.price
        for i in range(1, len(merged) - 1):
            a, b, c = merged[i - 1][0], merged[i][0], merged[i + 1][0]
            if is_contained(a.high, a.low, b.high, b.low):
                continue
            if is_contained(b.high, b.low, c.high, c.low):
                continue
            ok = (b.low < a.low and b.low < c.low) if up else (
                b.high > a.high and b.high > c.high)
            if not ok:
                continue
            pos = next((t for t, el in enumerate(seq) if el.bi_idx == b.bi_idx), 0)
            if (any(seq[t].high > limit for t in range(pos)) if up
                    else any(seq[t].low < limit for t in range(pos))):
                continue
            return True
        return False

    def _valid_end(self, s: int, k: Optional[int], up: bool) -> bool:
        """段至少三笔、包住同向推进、且端点落在段方向推进侧。"""
        return self._segment_ok(s, k, up)

    def _segment_ok(self, s: int, k: Optional[int], up: bool) -> bool:
        """段的硬校验。

        level="seg2"（走势段层，元素是线段）：按走势段口径，只要端点落在推进侧、
        段内至少存在三条有重叠区间的元素即可，不再要求端点是段内同向元素终点极值，
        也不要求下一段先行成立——走势段由线段结构特征序列分型直接切分。
        其余级别（笔→线段）保持原口径：端点必须是段内同向笔终点极值。
        """
        if k is None or k <= s or (k - s) % 2 != 0:
            return False
        if k - s + 1 < 3:
            return False
        base = self.bis[s].start.price
        endp = self.bis[k].end.price
        if self.level == "seg2":
            if not ((endp > base) if up else (endp < base)):
                return False
            return self._overlap3(s, k)
        # 2026-12-26 裁定 R1：端点必须=特征序列分型极值，不再要求它是段内全部
        # 同向笔终点的极值。原 best==endp 约束会把「起点/终点被后续笔越过但分型
        # 已成立」的合法切点否掉，导致一段吞并多段（07-01 11:22、13:49 等）。
        return (endp > base) if up else (endp < base)

    def _overlap3(self, s: int, k: int) -> bool:
        """段内是否存在连续三条元素价格区间有公共重叠。"""
        for i in range(s, k - 1):
            a, b, c = self.bis[i], self.bis[i + 1], self.bis[i + 2]
            lo = max(a.low, b.low, c.low)
            hi = min(a.high, b.high, c.high)
            if lo < hi:
                return True
        return False

    def _next_ok(self, k: int, up: bool) -> bool:
        """下一段能否真的成立：在反向笔破坏本段端点之前，必须找到可成立的下一段。

        这是“首尾相连、涨跌交替”的必要条件：若下一段无法成立，本段端点实际不存在，
        本段必须继续延伸（不是笔破坏后延续，而是该端点本就不构成线段终点）。

        level="seg2"（走势段层）不做该约束：走势段的下一段由线段特征序列分型自然给出，
        不因下一段内部先行越过端点而否掉已经成立的走势段切点。
        """
        if self.level == "seg2":
            return True
        s = k + 1
        if s + 2 >= len(self.bis):
            return False
        base = self.bis[k].end.price
        nup = not up
        for e in range(s + 2, len(self.bis), 2):
            if nup:
                if self.bis[e - 1].low < base:
                    return False
            else:
                if self.bis[e - 1].high > base:
                    return False
            if self._segment_ok(s, e, nup):
                return True
        return False

    def _pending_end(self, s: int, up: bool) -> Optional[int]:
        """未确认尾段的终点：最后一个已出现分型的极值；没有分型时取最后一个同向推进笔。"""
        elems = self._elements(s)
        last_k: Optional[int] = None
        for i in range(1, len(elems) - 1):
            x1 = elems[i - 1]
            x2, j = self._merge_23(elems, i, up)
            if j >= len(elems):
                break
            x3 = elems[j]
            hit = (x2.high > x1.high and x2.high > x3.high) if up else (
                x2.low < x1.low and x2.low < x3.low)
            if hit:
                k = x2.bi_idx - 1
                if self._segment_ok(s, k, up):
                    last_k = k
        if last_k is not None:
            return last_k
        best: Optional[int] = None
        for k in range(s + 2, len(self.bis), 2):
            if self._segment_ok(s, k, up):
                best = k
        return best

    def _confirm_bar(self, el: FeatureElement) -> Optional[int]:
        if 0 <= el.bi_idx < len(self.bis):
            return self.bis[el.bi_idx].confirmed_at
        return None

    # ---- 产出 ----
    def _make(self, s: int, e: int, case: str, meta: Optional[Dict[str, Any]] = None,
              tentative: bool = False) -> Segment:
        meta = meta or {}
        first, last = self.bis[s], self.bis[e]
        confirmed_at = None if tentative else meta.get("confirm_bar")
        if confirmed_at is None and not tentative:
            confirmed_at = last.confirmed_at if last.confirmed_at is not None else last.born_at
        return Segment(
            idx=len(self.segments),
            direction=first.direction,
            start=first.start,
            end=last.end,
            bi_start=s,
            bi_end=e,
            bi_count=e - s + 1,
            case=case,
            level=self.level,
            gap=bool(meta.get("gap", False)),
            gap_closed=bool(meta.get("gap_closed", False)),
            born_at=first.born_at,
            confirmed_at=confirmed_at,
            tentative=tentative,
            evidence=dict(
                meta,
                bi_range=[s, e],
                src_bars=[first.start.extreme_src, last.end.extreme_src],
                config_hash=self.cfg.hash,
            ),
        )
