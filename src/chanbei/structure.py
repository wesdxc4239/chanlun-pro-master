"""v7.0 结构层：包含处理 -> 分型 -> 笔 -> 中枢 / 类中枢。

时间语义（v7 §1.2/§1.3）：
- 分型 confirm_bar = 右侧合并 K 线 sealed_at（右侧出现才成立）
- 笔   conf_bar    = 终点分型 confirm_bar；笔一经确认不再回溯改写终点
- 中枢 close_conf_bar = 离开段（中枢后第 1 段）的 conf_bar；无离开段为 None
- 类中枢 confirm_bar = 第三根合并 K 线 sealed_at
"""
from __future__ import annotations

from typing import List, Optional, Sequence

from .model import (Bar, Bi, Center, ClassCenter, Fractal, MergedBar,
                    Structure)


def merge_bars(bars: Sequence[Bar]) -> List[MergedBar]:
    """独立包含处理，与官方 engine.merge_bars 逐行等价（用于无 merged 的夹具）。"""
    out: List[MergedBar] = []
    for b in bars:
        if not out:
            out.append(MergedBar(index=0, high=b.h, low=b.l,
                                 src_start=b.i, src_end=b.i,
                                 high_src=b.i, low_src=b.i,
                                 direction="up", sealed_at=None))
            continue
        last = out[-1]
        contained = ((b.h <= last.high and b.l >= last.low)
                     or (b.h >= last.high and b.l <= last.low))
        if contained:
            d = 1 if len(out) < 2 else (1 if last.high >= out[-2].high else -1)
            if d == 1:
                if b.h >= last.high:
                    last.high, last.high_src = b.h, b.i
                if b.l >= last.low:
                    last.low, last.low_src = b.l, b.i
            else:
                if b.h <= last.high:
                    last.high, last.high_src = b.h, b.i
                if b.l <= last.low:
                    last.low, last.low_src = b.l, b.i
            last.src_end = b.i
            last.direction = "up" if d == 1 else "down"
        else:
            d = 1 if b.h > last.high else -1
            out.append(MergedBar(index=len(out), high=b.h, low=b.l,
                                 src_start=b.i, src_end=b.i,
                                 high_src=b.i, low_src=b.i,
                                 direction="up" if d == 1 else "down",
                                 sealed_at=None))
    for k in range(len(out) - 1):
        out[k].sealed_at = out[k + 1].src_start
    return out


MIN_MI_GAP = 4


def build_structure_v8(bars: Sequence[Bar], level: str = "L1",
                       period: str = "1m") -> Structure:
    """纯函数结构层：包含处理 -> 分型 -> 笔，与官方 engine 逐行等价。

    中枢不在此构建；v8 由 chain.build_chain 从 bis 重建 G2/G1。
    审计 P2-5：笔端点时间取合并 K 内真正取到极值的源 K（high_src/low_src）。
    """
    merged = merge_bars(bars)
    fractals: List[Fractal] = []
    for i in range(1, len(merged) - 1):
        a, b, c = merged[i - 1], merged[i], merged[i + 1]
        if b.high > a.high and b.high > c.high:
            kind, price = "top", b.high
            extreme_src = b.high_src
        elif b.low < a.low and b.low < c.low:
            kind, price = "bottom", b.low
            extreme_src = b.low_src
        else:
            continue
        fractals.append(Fractal(kind=kind, m_idx=b.index, price=price,
                                extreme_src=extreme_src,
                                confirm_bar=c.src_end,
                                born_bar=b.src_start))

    bis: List[Bi] = []
    cur: Optional[Fractal] = None
    for f in fractals:
        if cur is None:
            cur = f
            continue
        if f.kind == cur.kind:
            if ((f.kind == "top" and f.price > cur.price)
                    or (f.kind == "bottom" and f.price < cur.price)):
                cur = f
            continue
        ok_gap = (f.m_idx - cur.m_idx) >= MIN_MI_GAP
        ok_px = ((cur.kind == "bottom" and f.price > cur.price)
                 or (cur.kind == "top" and f.price < cur.price))
        if not (ok_gap and ok_px):
            continue
        bis.append(Bi(idx=len(bis), level=level,
                      direction="up" if cur.kind == "bottom" else "down",
                      start_bar=cur.extreme_src, end_bar=f.extreme_src,
                      start_px=cur.price, end_px=f.price,
                      conf_bar=f.confirm_bar,
                      start_fx_m=cur.m_idx, end_fx_m=f.m_idx,
                      seg_high=max(cur.price, f.price),
                      seg_low=min(cur.price, f.price)))
        cur = f

    return Structure(level=level, bars=list(bars), period=period,
                     merged=merged, fractals=fractals, bis=bis, centers=[])


class StructureBuilder:
    def __init__(self, level: str = "L1", bi_mode: str = "new"):
        self.level = level
        self.bi_mode = bi_mode
        self.s = Structure(level=level, bars=[])
        self._start_fx: Optional[Fractal] = None
        self._active_center: Optional[Center] = None
        self._scan_from = 0
        self._cc = ClassCenterBuilder(self.s)

    # ------------------------------------------------------------------ 入口
    def feed(self, bar: Bar) -> None:
        self.s.bars.append(bar)
        self._include(bar)
        self._cc.update()

    def snapshot(self) -> Structure:
        return self.s

    # -------------------------------------------------------------- 包含处理
    def _include(self, bar: Bar) -> None:
        merged = self.s.merged
        if not merged:
            merged.append(self._new_merged(bar, "none"))
            return

        last = merged[-1]
        prev = merged[-2] if len(merged) >= 2 else None
        if prev is None:
            direction = "up"
        elif last.high > prev.high:
            direction = "up"
        elif last.high < prev.high:
            direction = "down"
        else:
            direction = last.direction if last.direction != "none" else "up"

        contained = ((last.high >= bar.h and last.low <= bar.l)
                     or (bar.h >= last.high and bar.l <= last.low))
        if contained:
            last.direction = direction
            if direction == "up":
                if bar.h >= last.high:
                    last.high, last.high_src = bar.h, bar.i
                if bar.l >= last.low:
                    last.low, last.low_src = bar.l, bar.i
            else:
                if bar.h <= last.high:
                    last.high, last.high_src = bar.h, bar.i
                if bar.l <= last.low:
                    last.low, last.low_src = bar.l, bar.i
            last.src_end = bar.i
            last.group_size += 1
            last.sealed_at = None
            return

        # 不包含：上一根合并 K 线在此刻封存
        last.sealed_at = bar.i
        merged.append(self._new_merged(bar, direction))
        self._check_triple(len(merged) - 2)

    def _new_merged(self, bar: Bar, direction: str) -> MergedBar:
        return MergedBar(index=len(self.s.merged), high=bar.h, low=bar.l,
                         src_start=bar.i, src_end=bar.i, high_src=bar.i,
                         low_src=bar.i, direction=direction, sealed_at=None)

    # ------------------------------------------------------------------ 分型
    def _check_triple(self, right_idx: int) -> None:
        merged = self.s.merged
        if right_idx < 2 or right_idx >= len(merged):
            return
        left, mid, right = merged[right_idx - 2], merged[right_idx - 1], merged[right_idx]
        if right.sealed_at is None or not mid.sealed or not left.sealed:
            return
        if (mid.high > left.high and mid.high > right.high
                and mid.low > left.low and mid.low > right.low):
            kind, price, src = "top", mid.high, mid.high_src
        elif (mid.high < left.high and mid.high < right.high
              and mid.low < left.low and mid.low < right.low):
            kind, price, src = "bottom", mid.low, mid.low_src
        else:
            return
        fx = Fractal(kind=kind, m_idx=mid.index, price=price, extreme_src=src,
                     confirm_bar=right.sealed_at, born_bar=mid.src_start)
        self.s.fractals.append(fx)
        self._on_fractal(fx)

    # -------------------------------------------------------------------- 笔
    def _on_fractal(self, fx: Fractal) -> None:
        start = self._start_fx
        if start is None:
            self._start_fx = fx
            return

        if fx.kind == start.kind:
            # 尚无笔时，起点可移到更极端的同向分型；已成笔则冻结，禁止回溯
            if not self.s.bis and _more_extreme(fx, start):
                self._start_fx = fx
            return

        if not self._distance_ok(start, fx):
            return

        direction = "up" if start.kind == "bottom" else "down"
        seg = self.s.bars[start.extreme_src:fx.extreme_src + 1]
        hi = max((x.h for x in seg), default=max(start.price, fx.price))
        lo = min((x.l for x in seg), default=min(start.price, fx.price))
        bi = Bi(idx=len(self.s.bis), level=self.level, direction=direction,
                start_bar=start.extreme_src, end_bar=fx.extreme_src,
                start_px=start.price, end_px=fx.price,
                conf_bar=fx.confirm_bar, tentative=False,
                start_fx_m=start.m_idx, end_fx_m=fx.m_idx,
                seg_high=max(hi, start.price, fx.price),
                seg_low=min(lo, start.price, fx.price))
        self.s.bis.append(bi)
        self.s.active_bi = None
        self._start_fx = fx
        self._on_bi(bi)

    def _distance_ok(self, start: Fractal, end: Fractal) -> bool:
        if end.extreme_src <= start.extreme_src:
            return False
        if self.bi_mode == "new":
            return (end.extreme_src - start.extreme_src + 1) >= 5
        return (end.m_idx - start.m_idx + 1) >= 5

    # ------------------------------------------------------------------ 中枢
    def _on_bi(self, bi: Bi) -> None:
        if self._active_center is None:
            self._try_form()
            return
        c = self._active_center
        if c.overlaps(bi.high, bi.low):
            c.seg_end = bi.idx
            c.end_bar = bi.end_bar
            c.gg = max(c.gg, bi.high)
            c.dd = min(c.dd, bi.low)
            return
        # 离开段：中枢封口；离开段同时作为下一中枢的进入段
        c.dep_seg = bi.idx
        c.close_conf_bar = bi.conf_bar
        self._active_center = None
        self._scan_from = bi.idx + 1
        self._try_form()

    def _try_form(self) -> None:
        while True:
            s = self._scan_from
            if s < 1:                # 需要进入段
                s = 1
                self._scan_from = 1
            if s + 2 >= len(self.s.bis):
                return
            win = self.s.bis[s:s + 3]
            zg = min(b.high for b in win)
            zd = max(b.low for b in win)
            if zg > zd:
                c = Center(idx=len(self.s.centers), level=self.level,
                           direction=self.s.bis[s - 1].direction,
                           seg_start=s, seg_end=s + 2,
                           start_bar=win[0].start_bar, end_bar=win[-1].end_bar,
                           zg=zg, zd=zd,
                           gg=max(b.high for b in win), dd=min(b.low for b in win),
                           enter_seg=s - 1, dep_seg=None, close_conf_bar=None)
                self.s.centers.append(c)
                self._active_center = c
                return
            self._scan_from = s + 1


def _more_extreme(a: Fractal, b: Fractal) -> bool:
    return (a.price > b.price) if a.kind == "top" else (a.price < b.price)


class ClassCenterBuilder:
    """3 根连续合并 K 线重叠 -> 类中枢（L0 锚点）。"""

    def __init__(self, structure: Structure):
        self.s = structure
        self._next_right = 2

    def update(self) -> None:
        merged = self.s.merged
        r = self._next_right
        while r < len(merged):
            right = merged[r]
            if right.sealed_at is None:
                break
            left, mid = merged[r - 2], merged[r - 1]
            zg = min(left.high, mid.high, right.high)
            zd = max(left.low, mid.low, right.low)
            if zg > zd:
                self.s.class_centers.append(ClassCenter(
                    idx=len(self.s.class_centers), start_bar=left.src_start,
                    end_bar=right.src_end, zg=zg, zd=zd,
                    confirm_bar=right.sealed_at, anchor_growing=True))
            r += 1
        self._next_right = r


def build_structure(bars: Sequence[Bar], level: str = "L1",
                    bi_mode: str = "new") -> Structure:
    b = StructureBuilder(level=level, bi_mode=bi_mode)
    for bar in bars:
        b.feed(bar)
    return b.s
