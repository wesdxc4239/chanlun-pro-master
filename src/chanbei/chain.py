"""v8.0 结构链：G2 笔中枢 -> m1 走势段 -> G1 走势段中枢 -> m2。

与 structure.py 的 `_try_form/_on_bi` 同构，只是把「笔」换成「move」，
因此同一套重叠/离开判定可以递归到走势段级别。
时间语义（v8 §1.2/§1.3）：
- 中枢 open_bar = 第 3 段的 conf_bar（三段重叠成立、可用于实时比较）
- 中枢 close_conf_bar = 离开段的 conf_bar；confirm_bar 引用同一值
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional

from .model import Center, Structure


@dataclass
class Move:
    idx: int
    direction: str
    start_bar: int
    end_bar: int
    start_px: float
    end_px: float
    high: float
    low: float
    conf_bar: Optional[int]
    granularity: str
    level: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return {"idx": self.idx, "dir": self.direction,
                "start_bar": self.start_bar, "end_bar": self.end_bar,
                "start_px": round(self.start_px, 6),
                "end_px": round(self.end_px, 6),
                "high": round(self.high, 6), "low": round(self.low, 6),
                "conf_bar": self.conf_bar, "granularity": self.granularity,
                "level": self.level}


@dataclass
class Chain:
    g2: List[Center]
    m1: List[Move]
    g1: List[Center]
    m2: List[Move]

    def to_dict(self) -> Dict[str, Any]:
        return {"g2": [c.to_dict() for c in self.g2],
                "m1": [m.to_dict() for m in self.m1],
                "g1": [c.to_dict() for c in self.g1],
                "m2": [m.to_dict() for m in self.m2]}


def moves_between(centers: List[Center],
                  bars: Optional[List[Any]] = None) -> List[Move]:
    """相邻中枢之间的走势段：起点 = 前中枢末段终点，终点 = 后中枢首段起点。

    段 high/low 取区间内原始 K 线极值 + 两端点价，不再把相邻中枢的 gg/dd
    包络进来：中枢是构件，走势段只反映自身价格区间，避免中枢噪音污染
    GG/DD（用户 2026-12-04 口径）。
    审计 P2-5：端点价相等时不再强制归 up，沿用前一段方向。
    """
    out: List[Move] = []
    for k in range(len(centers) - 1):
        a, b = centers[k], centers[k + 1]
        p0, p1 = a.end_px, b.start_px
        if p1 > p0:
            d = "up"
        elif p1 < p0:
            d = "down"
        else:
            d = out[-1].direction if out else "up"
        hi, lo = max(p0, p1), min(p0, p1)
        if bars is not None:
            s, e = min(a.end_bar, b.start_bar), max(a.end_bar, b.start_bar)
            s, e = max(0, s), min(e, len(bars) - 1)
            if s <= e:
                hi = max([hi] + [x.h for x in bars[s:e + 1]])
                lo = min([lo] + [x.l for x in bars[s:e + 1]])
        out.append(Move(
            idx=k, direction=d,
            start_bar=a.end_bar, end_bar=b.start_bar,
            start_px=p0, end_px=p1,
            high=hi, low=lo,
            conf_bar=None, granularity="G2", level=None))
    return out


def build_centers_from_moves(moves: List[Move], min_seg: int = 3,
                             level: Optional[str] = "L1",
                             granularity: str = "G1",
                             max_segments: Optional[int] = None) -> List[Center]:
    """三连续 move 重叠成中枢，与官方 engine.build_centers 逐行等价。

    离开段同时作为下一中枢的首段（i = j + 1），不额外跳过。
    v8.2：线段及以上级别若中枢内线段数达到 max_segments（默认 9），
    强制切割、下一段自动接算；笔类中枢调用时不传该参数（不升级）。
    """
    out: List[Center] = []
    i, n = 0, len(moves)
    while i + min_seg - 1 < n:
        grp = moves[i:i + min_seg]
        zg = min(m.high for m in grp)
        zd = max(m.low for m in grp)
        if zg <= zd:
            i += 1
            continue
        j = i + min_seg - 1
        gg = max(m.high for m in grp)
        dd = min(m.low for m in grp)
        while j + 1 < n:
            if max_segments and (j - i + 1) >= max_segments:
                break
            s = moves[j + 1]
            # 审计 P2-2：延伸要求严格正重叠，触碰（宽度 0）不再并入，
            # 避免价格贴着中枢边界反复触碰导致中枢无限生长。
            if s.low < zg and s.high > zd:
                gg = max(gg, s.high)
                dd = min(dd, s.low)
                j += 1
            else:
                break
        dep = moves[j + 1] if j + 1 < n else None
        center = Center(
            idx=len(out), level=level,
            direction=moves[max(i - 1, 0)].direction,
            seg_start=i, seg_end=j,
            start_bar=moves[i].start_bar, end_bar=moves[j].end_bar,
            zg=zg, zd=zd, gg=gg, dd=dd,
            enter_seg=max(i - 1, 0),
            dep_seg=(j + 1 if dep is not None else None),
            close_conf_bar=(dep.conf_bar if dep is not None else None),
            granularity=granularity,
            open_bar=(moves[i + min_seg - 1].conf_bar
                      if i + min_seg - 1 < n else None),
            start_px=moves[i].start_px, end_px=moves[j].end_px)
        if max_segments and (j - i + 1) >= max_segments:
            center.upgraded = True
            center.split_bar = moves[j].end_bar
        if gg > max(m.high for m in grp) or dd < min(m.low for m in grp):
            center.expanded = True
        out.append(center)
        i = j + 1
    return out


def build_chain(structure: Structure) -> Chain:
    """v8 结构链：由 bis 同口径重建 G2，再递归 m1 -> G1 -> m2。"""
    bis = structure.bis

    # 1) G2 笔类中枢：官方 build_centers(bis)
    bis_moves = [Move(idx=b.idx, direction=b.direction,
                      start_bar=b.start_bar, end_bar=b.end_bar,
                      start_px=b.start_px, end_px=b.end_px,
                      high=b.high, low=b.low, conf_bar=b.conf_bar,
                      granularity="G2", level=None) for b in bis]
    g2 = build_centers_from_moves(bis_moves, min_seg=3, level=None,
                                  granularity="G2")
    for c in g2:
        c.granularity = "G2"
        c.level = None
        c.open_bar = (bis_moves[c.seg_start + 2].conf_bar
                      if c.seg_start + 2 < len(bis_moves) else None)

    # 2) m1 = 连接相邻 G2 中枢；conf_bar = 后一中枢 open_bar
    m1 = moves_between(g2, structure.bars)
    for i, m in enumerate(m1):
        m.conf_bar = g2[i + 1].open_bar
        m.granularity = "G2"
        m.level = None

    # 3) G1 走势段中枢：官方 build_centers(m1)
    g1 = build_centers_from_moves(m1, min_seg=3, level="L1", granularity="G1",
                                  max_segments=9)
    for c in g1:
        c.granularity = "G1"
        c.open_bar = m1[c.seg_start + 2].conf_bar if c.seg_start + 2 < len(m1) else None

    # 4) m2 = 连接相邻 G1 中枢；末条 conf_bar 为 None
    m2 = moves_between(g1, structure.bars)
    for i, m in enumerate(m2):
        m.conf_bar = g1[i + 1].open_bar if i + 1 < len(g1) else None
        m.granularity = "G1"
        m.level = "L1"

    ch = Chain(g2=g2, m1=m1, g1=g1, m2=m2)
    ch.bis = bis  # 分类器/区间套需要回看笔
    return ch
