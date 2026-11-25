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
                 forbidden: Optional[Sequence[int]] = None, reverse_scan: bool = False):
        self.cfg = cfg
        self.level = level
        self.bars = bars
        self.bis: List[Bi] = []
        self.segments: List[Segment] = []
        self.cur_start = 0
        self.cur_dir: Optional[str] = None
        # 兼容旧调用签名；新口径不再有“笔破坏禁忌端点”与“校正重建”分叉。
        self.forbidden = set()
        self.reverse_scan = False

    # ---- 对外 ----
    def feed(self, bi: Bi) -> List[Segment]:
        self.bis.append(bi)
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
            if self.cur_dir is None:
                if len(self.bis) < self.cfg.segment_min_bis:
                    break
                self.cur_dir = self.bis[self.cur_start].direction
            found = self._find_end()
            if found is None:
                break
            k, case, meta = found
            seg = self._make(self.cur_start, k, case=case, meta=meta)
            out.append(seg)
            self.segments.append(seg)
            self.cur_start = k + 1
            if self.cur_start >= len(self.bis):
                self.cur_dir = None
                break
            self.cur_dir = self.bis[self.cur_start].direction
        return out

    # ---- 端点搜索 ----
    def _find_end(self):
        """合并序列 + 全部连续三元素扫描，返回 (终点笔下标, case, meta)。"""
        s = self.cur_start
        up = self.cur_dir == "up"
        elems = self._elements(s)
        if len(elems) < 3:
            return None
        for i in range(1, len(elems) - 1):
            x1 = elems[i - 1]
            x2, j = self._merge_23(elems, i, up)
            if j >= len(elems):
                break
            x3 = elems[j]
            hit = (x2.high > x1.high and x2.high > x3.high) if up else (
                x2.low < x1.low and x2.low < x3.low)
            if not hit:
                continue
            k = x2.bi_idx - 1
            if not self._segment_ok(s, k, up):
                continue
            gap = self._gap(x1, x2, up)
            limit = x2.high if up else x2.low
            if not self._reverse_confirm(x2.bi_idx, up, gap, limit):
                continue
            if not self._next_ok(k, up):
                continue
            return k, ("case2" if gap else "case1"), {
                "rule": ("缺口后反向分型确认：严档（三元素两两无包含）" if gap
                         else "无缺口分型直接确认：宽档（仅审二三元素）"),
                "gap": gap,
                "elements": [x1.to_dict(), x2.to_dict(), x3.to_dict()],
                "merged_tail": [x2.to_dict(), x3.to_dict()],
                "confirm_bar": self._confirm_bar(x3),
            }
        return None

    def _elements(self, s: int) -> List[FeatureElement]:
        """本方向的特征序列（与线段反向的笔）。"""
        return [_fe(self.bis[i], k) for k, i in enumerate(range(s + 1, len(self.bis), 2))]

    def _gap(self, e1: FeatureElement, e2: FeatureElement, up: bool) -> bool:
        """特征序列缺口：经典区间不重叠，且必须在元素边界处存在真实的K线缺口。

        Q5 口径：缺口指“相邻两根K线之间存在无交易价格区间”。这里在两个特征元素的
        边界（第一元素末根K线之后、第二元素首根K线之前）各查一对相邻K线；
        若区间带被中间的K线填补，则该处不算缺口，按无缺口（宽档）处理。
        """
        if not _has_gap(e1, e2, up):
            return False
        if not self.bars or not e1.src or not e2.src:
            return True

        def _jump(i: int) -> bool:
            if i < 0 or i + 1 >= len(self.bars):
                return False
            a, b = self.bars[i], self.bars[i + 1]
            return (b.low > a.high) if up else (b.high < a.low)

        return _jump(e1.src[-1]) or _jump(e2.src[0] - 1)

    def _merge_23(self, elems: List[FeatureElement], i: int, up: bool):
        """按口径合并第二、第三元素，直到二者无包含；第一元素不参与。"""
        x2 = elems[i]
        j = i + 1
        while j < len(elems) and is_contained(x2.high, x2.low, elems[j].high, elems[j].low):
            x2 = _merge_pair(x2, elems[j], up)
            j += 1
        return x2, j

    def _reverse_confirm(self, after: int, up: bool, strict: bool, limit: float) -> bool:
        """相邻反向特征序列分型是否成立，且原分型极值在确认前未被原始价格越过。

        after : 候选分型第二元素所在笔；其后的反向笔构成确认序列。
        strict: 缺口后的严档（三元素两两无包含）；否则宽档（只审二、三元素）。
        limit : 候选分型极值。确认完成前若反向原始笔已越过它，该分型作废。

        level="seg2"（走势段层）不做相邻反向分型确认：走势段直接由线段结构特征序列
        分型切分，分型成立即终结，避免反向确认把已经成立的分型误判为不成立而把走势段
        拖长（这正是 09-18→09-23、11-10→11-12 两个走势段未能拆开的直接原因之一）。
        """
        if self.level == "seg2":
            return True
        bis = self.bis
        seq = [_fe(bis[i], k) for k, i in enumerate(range(after + 1, len(bis), 2))]
        if len(seq) < 3:
            return False
        merged = _merge_tracked(seq, up=not up, protect_first=True)
        if len(merged) < 3:
            return False
        for i in range(1, len(merged) - 1):
            a, b, c = merged[i - 1][0], merged[i][0], merged[i + 1][0]
            if is_contained(b.high, b.low, c.high, c.low):
                continue
            if strict and is_contained(a.high, a.low, b.high, b.low):
                continue
            ok = (b.low < a.low and b.low < c.low) if up else (
                b.high > a.high and b.high > c.high)
            if not ok:
                continue
            # 只检查到承载分型极值的那一根原始笔：其后并入的笔属于下一段，不回改本段。
            pos = next((t for t, el in enumerate(seq) if el.bi_idx == b.bi_idx), None)
            if pos is None:
                continue
            # 只检查到“分型中项自身极值”之前：中项本身及其后并入的笔属于反转之后，
            # 不再回改本段端点。
            if up:
                if any(seq[t].high > limit for t in range(pos)):
                    return False
            else:
                if any(seq[t].low < limit for t in range(pos)):
                    return False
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
        ends = [self.bis[i].end.price for i in range(s, k + 1) if (i - s) % 2 == 0]
        best = max(ends) if up else min(ends)
        # 同一高点区域内的两次冲高按“完全同价”视为一个极值（不使用价格容差）
        if best != endp:
            return False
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
