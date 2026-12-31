"""第 5 层：线段中枢（唯一口径：期初三根连续重叠，延伸至第三类买卖点）。

口径：
- 中枢由**期初连续重叠的三根线段**锁定区间：ZG = min(三者高点)、ZD = max(三者低点)，
  之后区间不再变动。期初由 `ChanConfig.pivot_start_dt` 指定；该日期之前的线段只作
  进入段/预热，不参与中枢形成。
- **延伸**：后续线段仍与中枢区间有重叠，中枢吸收该线段继续延伸，不重算区间。
- **封口**：一旦某线段完全落在中枢区间之外（向上离开则最低点高于 ZG，向下离开则
  最高点低于 ZD），该线段构成第三类买点 / 第三类卖点。中枢结束于该线段之前那一段
  的终点；**中枢终止位置**取封口段里价格最后一次触及上沿/下沿的那根K线（end_mark），
  仅用于画图右边界，不改变判定。
- **下一个中枢**：从构成三类点的那一段开始，重新按"三根重叠"构造同级别中枢。
- **跨段**：一个线段中枢可以横跨多个第 1 级走势段；走势段由特征序列分型切分，
  不要求中枢落在单个走势段内。
- **扩展**：原中枢已结束，但后续走势又回到原中枢区间，相邻中枢区间出现重叠，作为级别升级标注
  （不是同一个中枢继续吸收线段）。相邻中枢区间不重叠，则标注为**新生**。
- 中枢级别由构成它的走势（线段）所处级别决定，不按段数升级。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from .config import ChanConfig
from .spec import Level, resolve_level
from .types import Bar, Pivot, Segment

_LEVEL_ORDER = [Level.L1, Level.L2, Level.L3, Level.L4]


def center_level(part_level: str) -> str:
    """中枢级别 = 构件级别 + 1（口径 A8/A1）。

    构件是线段（L2）时中枢为 L3；若传入的是展示用周期名（30m 等，未登记别名），
    保留旧行为原样返回，避免把显示周期误当级别。
    """
    try:
        lv = resolve_level(part_level)
    except ValueError:
        return part_level
    i = _LEVEL_ORDER.index(lv)
    return _LEVEL_ORDER[min(i + 1, len(_LEVEL_ORDER) - 1)].value


def refresh_upgrade(p: Pivot) -> None:
    """A1：seg_count = 期初 3 段 + 延伸吸收段（不含封口段）；>=9 升级 L4。

    升级不改区间公式：ZG/ZD 仍由期初 3 段 range 锁定，GG/DD 取全部吸收段 range。
    升级中枢是**单个对象**，只是 level 从 L3 变为 L4，不复制、不在两处计数。
    """
    closed = p.evidence.get("close_seg")
    end = closed if closed is not None else p.seg_end
    p.seg_count = end - p.seg_start + 1
    base = center_level(p.evidence.get("level_source", p.level))
    p.level_up = p.seg_count >= 9
    p.level = "L4" if p.level_up else base
    p.upgraded_from = base if p.level_up else None
    p.upgrade_rule = "seg_count>=9" if p.level_up else None


class PivotBuilder:
    def __init__(self, cfg: ChanConfig, level: str = "1m", bars: Optional[Sequence[Bar]] = None):
        self.cfg = cfg
        self.level = level
        self.bars = bars
        self.segments: List[Segment] = []
        self.pivots: List[Pivot] = []

        self._active: Optional[Pivot] = None
        self._scan_from = 0
        if cfg.pivot_start_dt:
            try:
                self._start_dt: Optional[datetime] = datetime.fromisoformat(cfg.pivot_start_dt)
            except ValueError as exc:
                raise ValueError(
                    f"pivot_start_dt={cfg.pivot_start_dt!r} 不是 ISO 日期"
                ) from exc
        else:
            self._start_dt = None

        self.counts: Dict[str, int] = {
            "formed": 0, "extended": 0, "closed": 0,
            "buy3": 0, "sell3": 0, "expanded": 0, "newborn": 0,
        }

    # ---------------- 对外 ----------------
    @classmethod
    def rebuild(cls, cfg: ChanConfig, level: str, bars: Optional[Sequence[Bar]],
                segments: Sequence[Segment]) -> List[Pivot]:
        """用给定线段序列全量重建中枢（按 rung 切片时传入该段切片）。"""
        pb = cls(cfg, level, bars)
        for s in segments:
            pb.feed(s)
        return pb.pivots

    def feed(self, seg: Segment) -> List[Pivot]:
        self.segments.append(seg)
        idx = len(self.segments) - 1

        if self._active is None:
            p = self._try_form(self._scan_from)
            if p is not None:
                self._link_previous(p)
            return [p] if p is not None else []

        p = self._active
        if self._overlaps(p, seg):
            self._on_extend(p, idx)
            return [p]

        # 该线段完全在中枢区间之外：三类点成立，中枢封口于上一段终点
        prev = p
        self._on_close(prev, idx)
        self._active = None
        self._scan_from = idx
        new = self._try_form(idx)
        if new is not None:
            self._link(prev, new)
        else:
            self._pending_prev = prev
        return [prev] + ([new] if new is not None else [])

    # ---------------- 延伸 / 封口 ----------------
    def _on_extend(self, p: Pivot, idx: int) -> None:
        """延伸：线段与中枢区间重叠，并入中枢。"""
        p.seg_end = idx
        self._track_band(p, idx)
        p.state = "extending"
        self._refresh_upgrade(p)
        p.evidence.setdefault("extend_segs", []).append(idx)
        p.evidence.setdefault("state_path", []).append({
            "seg": idx, "dt": self.segments[idx].end.dt.date().isoformat(),
            "event": "延伸", "state": p.state, "reason": "线段与中枢区间重叠",
        })
        self.counts["extended"] += 1

    def _on_close(self, p: Pivot, idx: int) -> None:
        """封口：该线段完全在区间之外，终点构成第三类买卖点，中枢结束于上一段终点。

        三类点取该线段的**真实极值**（回抽段的最低点 / 反抽段的最高点），而不是线段端点：
        线段端点受笔的成立条件约束，可能不是区间内的绝对极值（上证 2024-05-20 的
        3174.27 就没能成为笔端点，笔顺延到了 05-22 的 3166.92）。
        """
        seg = self.segments[idx]
        hi, hi_dt, hi_src = self._ext(seg, True)
        lo, lo_dt, lo_src = self._ext(seg, False)
        if lo > p.zg:
            kind, price, dt, src, edge = "buy3", lo, lo_dt, lo_src, p.zg
        else:
            kind, price, dt, src, edge = "sell3", hi, hi_dt, hi_src, p.zd

        p.seg_end = idx - 1
        p.leave_seg = idx
        p.confirmed_at = self.segments[idx - 1].end.extreme_src
        p.tentative = False
        p.state = "closed"
        p.evidence["third_point"] = {
            "kind": kind,
            "seg": idx,
            "price": price,
            "edge": edge,
            "gap": abs(price - edge),
            "dt": dt.date().isoformat(),
            "src": src,
        }
        p.evidence["close_seg"] = idx - 1
        p.evidence["close_dt"] = self.segments[idx - 1].end.dt.date().isoformat()
        self._refresh_upgrade(p)
        # 仅用于图形标注：最后一段（封口段）里价格最后一次触及上沿/下沿的那根K线。
        # 不参与判定，中枢的封口线段、区间、段数与三类点都不变。
        p.evidence["end_mark"] = self._end_mark(self.segments[idx - 1], edge, kind == "buy3")
        p.evidence["state_path"] = p.evidence.get("state_path", []) + [{
            "seg": idx, "dt": dt.date().isoformat(),
            "event": "封口", "state": p.state,
            "reason": f"{kind} 成立，中枢结束于上一段终点",
        }]
        self.counts["closed"] += 1
        self.counts[kind] += 1

    # ---------------- 相邻中枢 ----------------
    def _link_previous(self, new: Pivot) -> None:
        prev = self._pending_prev if getattr(self, "_pending_prev", None) is not None else None
        if prev is None and len(self.pivots) >= 2:
            cand = self.pivots[-2]
            if cand.evidence.get("next_pivot") is None:
                prev = cand
        if prev is not None:
            self._link(prev, new)
        self._pending_prev = None

    def _link(self, prev: Pivot, new: Pivot) -> None:
        overlap = not (new.zd > prev.zg or new.zg < prev.zd)
        prev.state = "expanded" if overlap else "newborn"
        prev.evidence["next_pivot"] = new.idx
        prev.evidence["adjacent_overlap"] = overlap
        prev.evidence["state_path"] = prev.evidence.get("state_path", []) + [{
            "seg": new.seg_start,
            "dt": self.segments[new.seg_start].start.dt.date().isoformat(),
            "event": "扩展" if overlap else "新生",
            "state": prev.state,
            "reason": "相邻中枢区间重叠，级别升级" if overlap else "相邻中枢区间不重叠",
        }]
        if overlap:
            prev.evidence["level_action"] = "级别升级（与后一中枢区间重叠）"
        self.counts["expanded" if overlap else "newborn"] += 1
        self._pending_prev = None

    # ---------------- 构建 ----------------
    def _ext(self, seg: Segment, want_high: bool):
        """线段真实极值（含线段内部的K线，不只看端点）：返回 (价格, 时间, 原始K线下标)。

        线段端点受笔成立条件约束，未必是该段内的绝对极值（例如回抽段的最高点落在
        一根没能成为笔端点的K线上）。中枢的重叠判定、波动区间与三类点都按真实极值算。
        """
        i0, i1 = sorted((seg.start.extreme_src, seg.end.extreme_src))
        if self.bars is not None and 0 <= i0 <= i1 < len(self.bars):
            best = None
            for j in range(i0, i1 + 1):
                b = self.bars[j]
                v = b.high if want_high else b.low
                if best is None or (v > best[0] if want_high else v < best[0]):
                    best = (v, b.dt, j)
            if best is not None:
                return best
        ep = seg.end
        return (seg.high if want_high else seg.low), (ep.extreme_dt or ep.dt), ep.extreme_src

    def _end_mark(self, seg: Segment, edge_price: float, up: bool) -> Dict[str, Any]:
        """图形标注：最后一段里价格**最后一次**触及上沿（up）或下沿的那根K线。

        这就是中枢的终止位置：三类点形成前，价格与上沿/下沿最后一次重合处。
        只影响画图时中枢矩形右边界的位置，不改变判定：封口线段、中枢区间、
        段数与三类点都按 `_on_close` 的结果，与这里无关。
        """
        i0, i1 = sorted((seg.start.extreme_src, seg.end.extreme_src))
        if self.bars is not None and 0 <= i0 <= i1 < len(self.bars):
            last = None
            for j in range(i0, i1 + 1):
                b = self.bars[j]
                if (b.high >= edge_price) if up else (b.low <= edge_price):
                    last = j
            if last is not None:
                b = self.bars[last]
                return {"dt": b.dt.date().isoformat(), "src": last,
                        "edge": "ZG" if up else "ZD", "edge_price": edge_price}
        ep = seg.end
        return {"dt": (ep.extreme_dt or ep.dt).date().isoformat(), "src": ep.extreme_src,
                "edge": "ZG" if up else "ZD", "edge_price": edge_price}

    def _overlaps(self, p: Pivot, seg: Segment) -> bool:
        hi = self._ext(seg, True)[0]
        lo = self._ext(seg, False)[0]
        return not (hi < p.zd or lo > p.zg)

    def _track_band(self, p: Pivot, idx: int) -> None:
        seg = self.segments[idx]
        p.gg = max(p.gg, self._ext(seg, True)[0])
        p.dd = min(p.dd, self._ext(seg, False)[0])

    def _try_form(self, start: int) -> Optional[Pivot]:
        s = start
        need = self.cfg.pivot_min_segments
        while s + need - 1 < len(self.segments):
            # 期初之前（如 2014 年预热数据）的线段只作进入段/预热，不参与中枢形成
            if self._start_dt is not None and self.segments[s].start.dt < self._start_dt:
                s += 1
                continue
            win = self.segments[s:s + need]
            zg = min(self._ext(x, True)[0] for x in win)
            zd = max(self._ext(x, False)[0] for x in win)
            enter = s - 1 if s - 1 >= 0 else None
            if zg >= zd and (enter is not None or not self.cfg.pivot_require_enter):
                return self._create(s, zd, zg)
            s += 1
        self._scan_from = s
        return None

    def _create(self, s: int, zd: float, zg: float) -> Pivot:
        win = self.segments[s:s + self.cfg.pivot_min_segments]
        enter = s - 1 if s - 1 >= 0 else None
        direction = self.segments[enter].direction if enter is not None else win[0].direction
        gg = max(self._ext(x, True)[0] for x in win)
        dd = min(self._ext(x, False)[0] for x in win)
        base_level = center_level(win[0].level)
        p = Pivot(
            idx=len(self.pivots),
            direction=direction,
            zg=zg,
            zd=zd,
            gg=gg,
            dd=dd,
            seg_start=s,
            seg_end=s + self.cfg.pivot_min_segments - 1,
            enter_seg=enter,
            level=base_level,
            state="extending",
            born_at=win[-1].start.extreme_src,
            confirmed_at=None,
            tentative=True,
            evidence={
                "rule": "中枢 = 期初三根连续重叠；ZG=min(range_hi)，ZD=max(range_lo)；"
                        "三类点出现即结束于三类点之前那一段的终点，终止位置取最后一次触及上/下沿的K线",
                "segments": [s + i for i in range(self.cfg.pivot_min_segments)],
                # A2：range = 原始K线 high/low；struct = 线段端点价（仅锚点/方向/展示）。
                "range_hi": [self._ext(x, True)[0] for x in win],
                "range_lo": [self._ext(x, False)[0] for x in win],
                "struct_hi": [x.high for x in win],
                "struct_lo": [x.low for x in win],
                # 旧名别名，保留一版供下游读取；下一 PR 删除。
                "g": [x.high for x in win],
                "d": [x.low for x in win],
                "price_basis": "range",
                "enter_seg": enter,
                "level_rule": "中枢级别 = 构件级别 + 1；延伸 seg_count>=9 升级 L4",
                "level_source": win[0].level,
                "state_path": [{
                    "seg": s + self.cfg.pivot_min_segments - 1,
                    "dt": win[-1].end.dt.date().isoformat(),
                    "event": "形成", "state": "extending", "reason": "期初三根连续线段重叠",
                }],
                "config_hash": self.cfg.hash,
            },
        )
        self.pivots.append(p)
        self._active = p
        self._scan_from = s
        self.counts["formed"] += 1
        self._refresh_upgrade(p)
        return p

    def _refresh_upgrade(self, p: Pivot) -> None:
        refresh_upgrade(p)

    # ---------------- 查询 ----------------
    def current(self) -> Optional[Pivot]:
        return self._active
