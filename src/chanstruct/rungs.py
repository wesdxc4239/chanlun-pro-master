"""第 6 层：第 1 级走势段（由线段与线段中枢构建，唯一口径）。

走势段口径（按用户最新确认重写）：
0. 第一段走势段的起点统一取"第一个走势极值的线段特征序列分型"的极值点：该极值必须
   高于（顶分型）或低于（底分型）其之前全部线段的高点/低点，之前不能存在更高或更低
   价格的走势；不满足则继续向后扫描下一个分型（日线与 1 分钟同口径）；分型之前的
   线段只作引导，不构成走势段；
1. 把线段作为走势段的特征序列元素，先划出线段特征序列分型，形成待确认点；
2. 相邻顶底分型的第二特征序列元素极值相连：底分型取第二元素最低点为端点，
   顶分型取第二元素最高点为端点，由此构成走势段，必须涨跌交替、不得断连；
3. 段内若无连续 9 段及以上线段中枢，该走势段成立；
4. 若有 9 段及以上：以“前一段走势段终点”为锚，取中枢内第一个线段特征序列分型
   作为该中枢第一段终点；若该分型落在第 9 段之后，按 3-3 分组，自上一段走势段
   终点开始作为分组起点，三三一组构成走势段，剩余不足一组计入后续走势段；
5. 末段保留 tentative；不再用“端点极值外推”制造空段；
6. 段内拆分的触发只有两类：一是线段中枢扩展（该中枢自身或相邻同级别中枢达九段及
   以上，即中枢延伸升级），二是中枢内线段达九段及以上；两者都要求中枢核心三条线段
   严格落在段内，拆成 趋势段 / 中枢核心段 / 趋势段。仅“段内存在一个普通中枢”
   不构成拆分理由；
7. 每段至少三条线段，且段内至少存在连续三条有重叠区间的线段；不满足者并入前一段。
   不允许同向相邻或断连。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .config import ChanConfig
from .segment import SegmentBuilder
from .types import Bi, Pivot, Rung, Segment


class RungBuilder:
    """把线段与线段中枢批量组合成第 1 级走势段。"""

    def __init__(self, cfg: ChanConfig, level: str = "1d", bars: Optional[Sequence] = None):
        self.cfg = cfg
        self.level = level
        self.bars = bars
        self.segments: List[Segment] = []
        self.pivots: List[Pivot] = []
        self.rungs: List[Rung] = []

    # ---------------- 对外 ----------------
    def rebuild(self, segments: Sequence[Segment], pivots: Sequence[Pivot]) -> List[Rung]:
        self.segments = list(segments)
        self.pivots = list(pivots)
        self.rungs = []
        n = len(self.segments)
        if n < 3:
            return self.rungs

        # 口径 0（2026-12-26 裁定 R2）：首段走势段从首个可成立走势极值之前的反向极值起算，
        # 不能再把 09-01 09:52→09-02 09:47 的上涨走势整段当作引导丢掉。
        start0 = self._first_fractal_start(n)
        if start0 is None or n - start0 < 3:
            return self.rungs

        raw: List[Dict[str, Any]] = []
        for s in self._feature_rungs(n, start0):
            raw.append(dict(direction=s.direction, start=s.start, end=s.end,
                            i0=s.bi_start + start0, i1=s.bi_end + start0, kind="feature",
                            extended=False, split=False))

        raw = self._split_pivots(raw)
        raw = self._normalize(raw)
        if not raw:
            return self.rungs

        for k, r in enumerate(raw):
            r["pivot"] = self._primary(r)
            r["cut"] = self._cut(r, k == len(raw) - 1)
            r["state"] = "已确认" if r["cut"]["status"] == "confirmed" else "未确认"
            self.rungs.append(Rung(
                idx=k + 1,
                direction=r["direction"],
                start=r["start"],
                end=r["end"],
                seg_start=r["i0"],
                seg_end=r["i1"],
                level="第1级",
                pivot=r["pivot"],
                kind=r["kind"],
                state=r["state"],
                cut=r["cut"],
                extended=False,
                born_at=self.segments[r["i0"]].start.extreme_src,
                confirmed_at=None,
                tentative=(k == len(raw) - 1),
                evidence={"rule": r["kind"], "split": r["split"]},
            ))
        return self.rungs

    # ---------------- 走势段首段起点：第一个线段特征序列分型的极值点 ----------------
    def _first_fractal_start(self, n: int) -> Optional[int]:
        """口径 0：走势段首段起点 = 第一个“走势极值”的线段特征序列分型极值点。

        先决条件：该极值必须是其之前全部线段的极值——顶分型极值高于之前所有线段的
        高点，底分型极值低于之前所有线段的低点；不满足说明此处不是走势极值（之前还
        有更高/更低的价格走势），继续向后扫描下一个线段特征序列分型。分型之前的线段
        只作引导，不构成走势段。
        """
        ps = [Bi(idx=i, direction=self.segments[i].direction,
                 start=self.segments[i].start, end=self.segments[i].end,
                 merged_span=0, raw_span=0, rule="seg",
                 born_at=self.segments[i].born_at,
                 confirmed_at=self.segments[i].confirmed_at,
                 tentative=self.segments[i].tentative)
              for i in range(n)]
        sb = SegmentBuilder(self.cfg, level="seg2", bars=self.bars)
        sb.bis = ps
        up = ps[0].direction == "up"
        elems = sb._elements(0)
        for i in range(1, len(elems) - 1):
            x1 = elems[i - 1]
            x2, j = sb._merge_23(elems, i, up)
            if j >= len(elems):
                break
            x3 = elems[j]
            top = x2.high > x1.high and x2.high > x3.high
            bot = x2.low < x1.low and x2.low < x3.low
            if not (top or bot):
                continue
            mid = x2.bi_idx
            seg = self.segments[mid]
            # 2026-12-26 裁定 R2：首段走势段从“首个可成立走势极值”之前的反向极值起算。
            # 顶分型：极值在下跌段起点（即上涨段终点），首段应从它之前的最低点起算；
            # 底分型：极值就是上涨段起点。原实现取 mid+1，把 09-01 09:52→09-02 09:47
            # 整段上涨走势丢掉，首段变成 09-02 之后。
            if top:
                prior = [self.segments[k].start.price for k in range(mid)]
                if not prior:
                    continue
                low = min(prior)
                idx = next(k for k in range(mid) if self.segments[k].start.price == low)
            else:
                idx = mid
            if idx >= n:
                continue
            p = self.segments[idx].start.price
            prior = self.segments[:mid]
            prior_lo = min(min(s.start.price, s.end.price) for s in prior)
            if bot and p > prior_lo:
                continue
            return idx
        return None

    # ---------------- 走势段主体：线段特征序列分型 ----------------
    def _feature_rungs(self, n: int, start: int = 0) -> List[Segment]:
        """把线段当作“笔”喂给同一套特征序列分型引擎，得到走势段（下标相对 start）。"""
        m = n - start
        ps = [Bi(idx=p, direction=self.segments[start + p].direction,
                 start=self.segments[start + p].start, end=self.segments[start + p].end,
                 merged_span=0, raw_span=0, rule="seg",
                 born_at=self.segments[start + p].born_at,
                 confirmed_at=self.segments[start + p].confirmed_at,
                 tentative=self.segments[start + p].tentative)
              for p in range(m)]
        sb = SegmentBuilder(self.cfg, level="seg2", bars=self.bars)
        out: List[Segment] = []
        for p in ps:
            out.extend(sb.feed(p))
        c = sb.current()
        if c is not None:
            out.append(c)
        # 尾段闭合：pending 段之后仍有线段未被归属时，以其终点为界重启同一套分型引擎继续切分，
        # 保证走势段首尾相连、覆盖到最后一条线段（剩余不足一段的线段由 _normalize 并入末段）。
        i = out[-1].bi_end + 1 if out else 0
        while i < m:
            sub = [Bi(idx=k, direction=ps[j].direction, start=ps[j].start, end=ps[j].end,
                      merged_span=0, raw_span=0, rule="seg",
                      born_at=ps[j].born_at, confirmed_at=ps[j].confirmed_at,
                      tentative=ps[j].tentative)
                   for k, j in enumerate(range(i, m))]
            sb2 = SegmentBuilder(self.cfg, level="seg2", bars=self.bars)
            got: List[Segment] = []
            for b in sub:
                got.extend(sb2.feed(b))
            cc = sb2.current()
            if cc is not None:
                got.append(cc)
            if not got:
                break
            for s in got:
                s.bi_start += i
                s.bi_end += i
                out.append(s)
            if out[-1].bi_end >= m - 1:
                break
            i = out[-1].bi_end + 1
        return out

    # ---------------- 中枢拆解 ----------------
    def _split_pivots(self, raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        # 2026-12-26 裁定 R4：走势段切点只取线段特征序列分型极值，不再做 9 段 3+3
        # 机械分组，也不按中枢核心强拆。原 _split_pivots 的 3-3 分组会产生
        # “3 段一段”的机械切点，且可能把中枢核心切成两半。
        return raw

    def _split_pivots_legacy(self, raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        big = [p for p in self.pivots
               if p.state != "extending" and self._closed_end(p) - p.seg_start + 1 >= 9]
        out: List[Dict[str, Any]] = []
        for r in raw:
            hit = next((p for p in big
                        if min(self._closed_end(p), r["i1"]) - max(p.seg_start, r["i0"]) + 1 >= 9),
                       None)
            if hit is None:
                # 中枢扩展（自身或相邻中枢达九段及以上）且核心严格位于段内：
                # 按“趋势—盘整—趋势”拆开；仅一个普通中枢不拆
                parts = self._split_by_pivot_core(r)
                if parts is None:
                    out.append(r)
                else:
                    out.extend(parts)
                continue
            a, b = hit.seg_start, self._closed_end(hit)
            anchor = r["i0"] - 1              # 前一段走势段终点
            first = self._first_fractal_end(max(a, r["i0"]), min(b, r["i1"]))
            start = anchor + 1
            if first is not None and a + 2 <= first <= a + 8 and first < r["i1"]:
                seg = self._mk_from(start, first, hit.idx)
                if seg is not None:
                    out.append(seg)
                start = first + 1
            # 3-3 分组：剩余不足一组的线段并入本组（11 段 => 3+3+5）
            j = start
            while j <= r["i1"]:
                end = j + 2
                if r["i1"] - end < 3:
                    end = r["i1"]
                seg = self._mk_from(j, end, hit.idx)
                if seg is not None:
                    out.append(seg)
                j = end + 1
        return out

    def _split_by_pivot_core(self, r: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        """段内中枢核心拆分——只在“中枢扩展”语境下触发。

        触发条件仅两类（二者都要求中枢核心三条线段严格落在段内）：
        a) 该中枢自身线段数达九段及以上（中枢延伸升级）；
        b) 该中枢与相邻同级别中枢构成扩展：相邻中枢中存在九段及以上的延伸升级中枢。
        仅“段内存在一个普通中枢”（如 P16，前后中枢均不足九段）不触发拆分。
        拆成 趋势段 / 中枢核心段 / 趋势段，三段还须各自满足最小构成与涨跌交替。
        """
        i0, i1 = r["i0"], r["i1"]
        for p in self.pivots:
            a = p.seg_start
            b = a + 2
            if a <= i0 or b >= i1 or (a - i0) % 2 != 1:
                continue
            if not self._expansion_context(p):
                continue
            segs = [self._mk_from(i0, a - 1, p.idx), self._mk_from(a, b, p.idx),
                    self._mk_from(b + 1, i1, p.idx)]
            if any(s is None for s in segs):
                continue
            if not all(self._rung_ok(s) for s in segs):
                continue
            return segs
        return None

    def _expansion_context(self, p: Pivot) -> bool:
        """中枢扩展：自身或相邻同级别中枢达到九段及以上（延伸升级）。"""
        def n(q: Pivot) -> int:
            return self._closed_end(q) - q.seg_start + 1

        if n(p) >= 9:
            return True
        prev = next((q for q in reversed(self.pivots) if q.idx < p.idx), None)
        nxt = next((q for q in self.pivots if q.idx > p.idx), None)
        return (prev is not None and n(prev) >= 9) or (nxt is not None and n(nxt) >= 9)

    def _first_fractal_end(self, a: int, b: int) -> Optional[int]:
        """中枢内第一个线段特征序列分型的第三元素前一笔（即第一段终点）。"""
        for i in range(a + 1, b):
            x1, x2, x3 = self.segments[i - 1], self.segments[i], self.segments[i + 1]
            h1 = max(x1.start.price, x1.end.price)
            h2 = max(x2.start.price, x2.end.price)
            h3 = max(x3.start.price, x3.end.price)
            l1 = min(x1.start.price, x1.end.price)
            l2 = min(x2.start.price, x2.end.price)
            l3 = min(x3.start.price, x3.end.price)
            if (h2 > h1 and h2 > h3) or (l2 < l1 and l2 < l3):
                return i - 1
        return None

    def _mk_from(self, i0: int, i1: int, pidx: int) -> Optional[Dict[str, Any]]:
        if i0 > i1:
            return None
        s0, s1 = self.segments[i0].start, self.segments[i1].end
        return dict(direction="up" if s1.price > s0.price else "down",
                    start=s0, end=s1, i0=i0, i1=i1, kind="split",
                    extended=False, split=True)

    def _normalize(self, raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not raw:
            return raw
        # 新口径：每段至少三条线段，且段内必须存在连续三条有重叠区间的线段；
        # 不满足的段（不足三条、或三条以上但全程无公共重叠）并入前一段。
        merged: List[Dict[str, Any]] = []
        for r in raw:
            if merged and not self._rung_ok(r):
                prev = merged[-1]
                prev["i1"] = r["i1"]
                prev["end"] = r["end"]
                prev["direction"] = "up" if prev["end"].price > prev["start"].price else "down"
                continue
            merged.append(r)
        # 末段闭合：剩余不足一段的线段并入末段，保证走势段覆盖到最后一条线段
        last_seg = len(self.segments) - 1
        if merged and merged[-1]["i1"] < last_seg:
            last = merged[-1]
            last["i1"] = last_seg
            last["end"] = self.segments[last_seg].end
            last["direction"] = "up" if last["end"].price > last["start"].price else "down"
            if len(merged) >= 2 and merged[-2]["direction"] == last["direction"]:
                prev = merged[-2]
                prev["i1"] = last["i1"]
                prev["end"] = last["end"]
                merged.pop()
        # 同向相邻：合并
        alt: List[Dict[str, Any]] = []
        for r in merged:
            if alt and alt[-1]["direction"] == r["direction"]:
                alt[-1]["i1"] = r["i1"]
                alt[-1]["end"] = r["end"]
            else:
                alt.append(r)
        # 首尾相连：强制用前一段终点覆盖后一段起点
        for k in range(1, len(alt)):
            alt[k]["start"] = alt[k - 1]["end"]
            alt[k]["i0"] = alt[k - 1]["i1"] + 1
        for k in range(1, len(alt)):
            alt[k]["direction"] = "up" if alt[k]["end"].price > alt[k]["start"].price else "down"
        return alt

    # ---------------- 辅助 ----------------
    def _rung_ok(self, r: Dict[str, Any]) -> bool:
        """走势段最小构成：至少三条线段，且存在连续三条有重叠区间的线段。"""
        if r["i1"] - r["i0"] + 1 < 3:
            return False
        for i in range(r["i0"], r["i1"] - 1):
            a, b, c = self.segments[i], self.segments[i + 1], self.segments[i + 2]
            lo = max(min(a.start.price, a.end.price), min(b.start.price, b.end.price),
                     min(c.start.price, c.end.price))
            hi = min(max(a.start.price, a.end.price), max(b.start.price, b.end.price),
                     max(c.start.price, c.end.price))
            if lo < hi:
                return True
        return False

    def _closed_end(self, p: Pivot) -> int:
        if p.state == "extending":
            return len(self.segments) - 1
        return int(p.evidence.get("close_seg", p.seg_end))

    def _primary(self, r: Dict[str, Any]) -> Optional[int]:
        best_ov, best_i = 0, None
        last = len(self.segments) - 1
        for i, p in enumerate(self.pivots):
            pe = self._closed_end(p)
            ov = min(r["i1"], pe) - max(r["i0"], p.seg_start) + 1
            if ov > best_ov:
                best_ov, best_i = ov, i
        return best_i

    def _cut(self, r: Dict[str, Any], is_last: bool) -> Dict[str, Any]:
        if is_last:
            return dict(status="unconfirmed", reason="末段进行中，尚无第1级确认信号", sig=None)
        for p in self.pivots:
            if p.evidence.get("close_seg") != r["i1"]:
                continue
            t = p.evidence.get("third_point")
            if not t:
                continue
            name = "三买" if t["kind"] in ("buy3", "三买") else "三卖"
            return dict(
                status="confirmed",
                kind="buy" if name == "三买" else "sell",
                reason="第1级线段中枢 P%d 的第1级%s %.2f（%s）封口" % (p.idx, name, t["price"], t["dt"]),
                sig="第1级%s %.2f" % (name, t["price"]),
                pivot=p.idx,
            )
        return dict(status="unconfirmed",
                    reason="第1级线段中枢未在本切点封口，未出现第1级三类点", sig=None)
