"""第 6 层：第 1 级走势段（由线段与线段中枢构建，唯一口径）。

走势段口径（按用户最新确认重写）：
0. 第一段走势段的起点统一取"第一个走势极值的线段特征序列分型"的极值点：该极值必须
   高于（顶分型）或低于（底分型）其之前全部线段的高点/低点，之前不能存在更高或更低
   价格的走势；不满足则继续向后扫描下一个分型（日线与 1 分钟同口径）；分型之前的
   线段只作引导，不构成走势段；
1. 把线段作为走势段的特征序列元素，先划出线段特征序列分型，形成待确认点；
2. 相邻顶底分型的第二特征序列元素极值相连：底分型取第二元素最低点为端点，
   顶分型取第二元素最高点为端点，由此构成走势段，必须涨跌交替、不得断连；
3. 切点只取线段特征序列分型极值；9 段只作级别升级的触发/校验，不作切分依据
   （口径 A0，2026-12-19）。不得按固定段数机械切分；
4. 末段保留 tentative，其余段一律已确认；不再用“端点极值外推”制造空段；
5. 每段至少三条线段，且段内至少存在连续三条有重叠区间的线段；不满足者并入前一段。
   不允许同向相邻或断连；
6. 确认语义单一：`tentative=True` ⇔ `state="未确认"`；已确认段必须有
   `confirmed_at >= 端点 bar`（确认时点不早于端点，回放不得用未来数据）；
7. `_normalize` 只允许“并入前一段 / 尾段闭合 / 同向合并”三类强制操作，且每次
   改写都写入 `audit_events`（rule id / before / after / reason）；起点或方向若
   无法由特征序列结果保持，直接报错，不得静默改写。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .config import ChanConfig
from .gates import AuditLog, StructureGateError
from .segment import SegmentBuilder
from .types import Bi, Pivot, Rung, Segment

RUNG_MERGE = "RUNG_MERGE"
"""短段并入前一段（改写前段终点）。"""
RUNG_TAIL_CLOSE = "RUNG_TAIL_CLOSE"
"""尾段闭合（把剩余线段并入末段）。"""
RUNG_SAME_DIR_MERGE = "RUNG_SAME_DIR_MERGE"
"""同向相邻段合并。"""
RUNG_NORMALIZE_FORBIDDEN = "RUNG_NORMALIZE_FORBIDDEN"
"""`_normalize` 被迫改起点/方向时的阻断事件。"""


class RungBuilder:
    """把线段与线段中枢批量组合成第 1 级走势段。"""

    def __init__(self, cfg: ChanConfig, level: str = "L3", bars: Optional[Sequence] = None,
                 audit: Optional[AuditLog] = None):
        self.cfg = cfg
        self.level = level
        self.bars = bars
        self.segments: List[Segment] = []
        self.pivots: List[Pivot] = []
        self.rungs: List[Rung] = []
        self.audit = audit if audit is not None else AuditLog()
        self._seen_events: set = set()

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

        raw = self._normalize(raw)
        if not raw:
            return self.rungs

        for k, r in enumerate(raw):
            is_last = k == len(raw) - 1
            r["pivot"] = self._primary(r)
            r["cut"] = self._cut(r, is_last)
            end_seg = self.segments[r["i1"]]
            # 确认时点 = 封闭该走势段的线段确认时点；不得早于端点 bar。
            confirmed_at = None
            if not is_last:
                base = end_seg.confirmed_at
                if base is None:
                    base = end_seg.end.extreme_src
                confirmed_at = max(base, end_seg.end.extreme_src)
            self.rungs.append(Rung(
                idx=k + 1,
                direction=r["direction"],
                start=r["start"],
                end=r["end"],
                seg_start=r["i0"],
                seg_end=r["i1"],
                level="L3",
                pivot=r["pivot"],
                kind=r["kind"],
                state="未确认" if is_last else "已确认",
                cut=r["cut"],
                extended=False,
                born_at=self.segments[r["i0"]].start.extreme_src,
                confirmed_at=confirmed_at,
                tentative=is_last,
                evidence={"rule": r["kind"], "split": r["split"],
                          "cut_status": r["cut"]["status"]},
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
        sb = SegmentBuilder(self.cfg, level="seg2", bars=self.bars, standardize_first=False)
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
        sb = SegmentBuilder(self.cfg, level="seg2", bars=self.bars, standardize_first=False)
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
            sb2 = SegmentBuilder(self.cfg, level="seg2", bars=self.bars,
                                 standardize_first=False)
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

    # ---------------- 归一化（只允许三类强制，且必须留痕） ----------------
    def _normalize(self, raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not raw:
            return raw
        # 1) 最小构成：不足三条线段 / 无连续三条重叠的段并入前一段（改写前段终点）。
        merged: List[Dict[str, Any]] = []
        for r in raw:
            if merged and not self._rung_ok(r):
                prev = merged[-1]
                want = "up" if r["end"].price > prev["start"].price else "down"
                if want != prev["direction"]:
                    # 并入会翻转前段方向：不得静默改写，保留短段并留痕（unresolved）。
                    self._audit_unresolved(r, "短段并入前一段会翻转方向，保留为独立短段")
                    merged.append(r)
                    continue
                before = self._snap(prev)
                prev["i1"] = r["i1"]
                prev["end"] = r["end"]
                self._apply_direction(prev, "短段不满足最小构成，并入前一段")
                self._audit(RUNG_MERGE, prev, before,
                            "短段不满足最小构成（>=3 线段且存在连续三重叠），并入前一段")
                continue
            merged.append(r)
        # 2) 尾段闭合：只延伸到方向不翻转的最后一条线段；剩余不足一段的尾巴留痕不归属。
        last_seg = len(self.segments) - 1
        if merged and merged[-1]["i1"] < last_seg:
            last = merged[-1]
            j = last["i1"]
            for cand in range(last_seg, last["i1"], -1):
                want = ("up" if self.segments[cand].end.price > last["start"].price
                        else "down")
                if want == last["direction"]:
                    j = cand
                    break
            if j > last["i1"]:
                before = self._snap(last)
                last["i1"] = j
                last["end"] = self.segments[j].end
                self._apply_direction(last, "尾段闭合")
                self._audit(RUNG_TAIL_CLOSE, last, before,
                            "剩余线段不足以独立成段，并入末段以覆盖到最后一条可闭合线段")
            if last["i1"] < last_seg:
                self._audit_unresolved(last, "尾部线段并入末段会翻转方向，"
                                             "保留为未归属尾段（不改方向/起点）")
        # 3) 同向相邻：合并（不改起点，只延后终点）。
        alt: List[Dict[str, Any]] = []
        for r in merged:
            if alt and alt[-1]["direction"] == r["direction"]:
                before = self._snap(alt[-1])
                alt[-1]["i1"] = r["i1"]
                alt[-1]["end"] = r["end"]
                self._apply_direction(alt[-1], "同向相邻合并")
                self._audit(RUNG_SAME_DIR_MERGE, alt[-1], before,
                            "相邻两段同向，合并为一段")
            else:
                alt.append(r)
        # 4) 链校验：起点必须就是前一段终点；不允许用“覆盖起点”来修补。
        for k in range(1, len(alt)):
            prev, cur = alt[k - 1], alt[k]
            if (cur["i0"] != prev["i1"] + 1
                    or cur["start"].extreme_src != prev["end"].extreme_src
                    or cur["start"].price != prev["end"].price):
                self._block(cur, "走势段链不连续：起点/下标与上一段终点不一致，"
                                 "禁止在归一化中改写起点")
        # 5) 方向校验：方向只能由端点价推出，且必须交替；不一致即报错，不静默改写。
        for k, r in enumerate(alt):
            want = "up" if r["end"].price > r["start"].price else "down"
            if r["direction"] != want:
                self._block(r, f"方向与端点价不一致：记录 {r['direction']}，端点价应为 {want}")
            if k and alt[k - 1]["direction"] == r["direction"]:
                self._block(r, "相邻走势段同向，未合并即违反涨跌交替")
        return alt

    # ---------------- 归一化辅助 ----------------
    @staticmethod
    def _snap(r: Dict[str, Any]) -> Dict[str, Any]:
        return {"i0": r["i0"], "i1": r["i1"],
                "start": r["start"].extreme_src, "end": r["end"].extreme_src,
                "start_price": r["start"].price, "end_price": r["end"].price,
                "direction": r["direction"]}

    def _apply_direction(self, r: Dict[str, Any], reason: str) -> None:
        """合并/延伸后重算方向；若与既有方向冲突则阻断（不得静默改方向）。"""
        want = "up" if r["end"].price > r["start"].price else "down"
        if r["direction"] != want:
            self._block(r, f"{reason}导致方向翻转（{r['direction']} -> {want}）")
        r["direction"] = want

    def _audit(self, code: str, r: Dict[str, Any], before: Dict[str, Any],
               reason: str) -> None:
        """强制改写留痕：rule id / before / after / reason。"""
        after = self._snap(r)
        key = (code, before["i0"], before["i1"], after["i1"], after["direction"])
        if key in self._seen_events:
            return
        self._seen_events.add(key)
        self.audit.record(code, level="L3", object_id=before["i0"],
                          bar=after["end"], action="forced_merge",
                          detail={"rule": code, "before": before,
                                  "after": after, "reason": reason})

    def _audit_unresolved(self, r: Dict[str, Any], reason: str) -> None:
        """无法在不改方向/起点的前提下归并的尾巴：只留痕，不阻断、不隐藏。"""
        key = ("RUNG_UNRESOLVED", r["i0"], r["i1"], reason)
        if key in self._seen_events:
            return
        self._seen_events.add(key)
        self.audit.record("RUNG_UNRESOLVED", level="L3", object_id=r["i0"],
                          bar=r["end"].extreme_src, action="unresolved",
                          detail={"rule": "RUNG_UNRESOLVED", "rung": self._snap(r),
                                  "reason": reason})

    def _block(self, r: Dict[str, Any], reason: str) -> None:
        detail = {"rule": RUNG_NORMALIZE_FORBIDDEN, "rung": self._snap(r),
                  "reason": reason}
        self.audit.record(RUNG_NORMALIZE_FORBIDDEN, level="L3",
                          object_id=r["i0"], bar=r["start"].extreme_src,
                          action="blocked", detail=detail)
        raise StructureGateError(RUNG_NORMALIZE_FORBIDDEN, reason, detail)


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
