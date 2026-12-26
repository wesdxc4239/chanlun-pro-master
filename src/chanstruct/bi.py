"""第 3 层：笔（老笔/新笔、同向分型顺延、链接分型回溯标准化、用笔状态机）。

口径（A/B/C 三条）：

A. 同向分型顺延
   一笔从顶分型最高点（或底分型最低点）起，到反向分型结束；端点之间要满足构成一笔所需的
   间隔K线（新笔允许包含于顶/底的K线计入，老笔要求独立的非包含K线）。
   出现反向分型后、新的反向笔结构尚未成立又出现一个反向分型时，本笔终点顺移到后一个反向
   分型的顶/底；只有新笔真的产生，原笔才结束，否则原笔暂定延伸。

B. 链接分型（回溯标准化）
   上涨笔成立时，在"同时满足前一段下跌笔结构与本段上涨笔结构"的底分型里取更低的那个作为
   链接分型；下跌笔对称地取更高的顶分型。链接分型是相邻两笔共用的端点，改它时前一笔的
   终点要同步跟过去。

C. 用笔状态机
   任何时刻处于（方向, 构造中/延伸中）四种状态之一，连接关系固定为：
       (上,延伸) -> (上,构造)
       (下,延伸) -> (下,构造)
       (上,构造) -> (上,延伸) | (下,延伸)
       (下,构造) -> (下,延伸) | (上,延伸)
   "延伸中"= 本笔终点已定并在顺延；"构造中"= 反向分型已出现、本笔终点冻结，正在等反向笔成立。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import ChanConfig
from .gates import AuditLog, record_bi_endpoint_moved
from .types import Bi, Endpoint, Fractal

PHASE_CONSTRUCT = "construct"
PHASE_EXTEND = "extend"

# 2026-12-26 口径《K 线缺口处理口径 · AI 指令 v1.0》：
# 缺口成笔的幅度阈值（旧 R3 的 0.5%）整体作废。缺口只按「包含处理后相邻合并K线
# 严格无重叠」判定，分类为 S/K/R 三档（见 src/chanstruct/gap.py），笔层只承接
# K 类的 span bonus；R/S 的结构折算按 gap.py 的分类结果处理，不再用幅度放行。

_ALLOWED: Dict[Tuple[str, str], Tuple[Tuple[str, str], ...]] = {
    ("up", PHASE_CONSTRUCT): (("up", PHASE_EXTEND), ("down", PHASE_EXTEND)),
    ("up", PHASE_EXTEND): (("up", PHASE_CONSTRUCT),),
    ("down", PHASE_CONSTRUCT): (("down", PHASE_EXTEND), ("up", PHASE_EXTEND)),
    ("down", PHASE_EXTEND): (("down", PHASE_CONSTRUCT),),
}


def _price_ok(a: Fractal, b: Fractal) -> bool:
    """顶必须严格高于底。"""
    if a.kind == "top":
        return a.price > b.price
    return b.price > a.price


def _span_ok(a: Fractal, b: Fractal, cfg: ChanConfig, bonus: int = 0,
             gap_pen: bool = False) -> bool:
    if gap_pen:
        # R 类缺口笔：缺口两端相邻，缺口本身即一笔，不受 5 根K线/最小间隔限制。
        return True
    if cfg.bi_mode == "old":
        # 老笔：端点之间必须是独立的缠论K线（合并后的K线）
        return (b.m_idx - a.m_idx + 1) >= 5
    # 新笔：顶分型最高K与底分型最低K之间（不含端点）至少 3 根原始K线。
    # 原实现用合并K线的封存位置 src_idx 计算，会放过 3K 成笔（09-02 11:04→11:06
    # 极值仅隔 2 根K，却因合并K覆盖更宽而通过）。按裁定 R3' 改为按极值原始K计。
    return (b.extreme_src - a.extreme_src + 1) >= 5


def can_form(a: Fractal, b: Fractal, cfg: ChanConfig, bonus: int = 0,
             gap_pen: bool = False) -> bool:
    """a、b 能否构成一笔（方向由 a.kind 决定）。bonus = 同向缺口（K 类）折算的K线根数。

    gap_pen=True 表示 R 类缺口笔：缺口本身即一笔，豁免「相邻分型不共用K」与最小K线数，
    但方向/价格条件仍须成立。
    """
    if a.kind == b.kind:
        return False
    if a.m_idx >= b.m_idx:
        return False
    # 两端分型不能共用K线：中心间隔 1 时顶的右臂就是底的左臂，同一转折的两支不构成一笔。
    if (b.m_idx - a.m_idx) < cfg.bi_min_fx_gap and not gap_pen:
        return False
    if cfg.bi_price_strict and not _price_ok(a, b):
        return False
    return _span_ok(a, b, cfg, bonus, gap_pen)


def _more_extreme(new: Fractal, old: Fractal) -> bool:
    return new.price > old.price if new.kind == "top" else new.price < old.price


class BiBuilder:
    def __init__(self, cfg: ChanConfig, bars: Optional[Sequence] = None,
                 audit: Optional[AuditLog] = None):
        self.cfg = cfg
        self.bars = bars
        self.bis: List[Bi] = []
        self.audit = audit

        self.start_fx: Optional[Fractal] = None
        self.end_fx: Optional[Fractal] = None
        self.prev_start_fx: Optional[Fractal] = None   # 上一笔的起点（校验链接分型另一侧）
        self.start_pool: List[Fractal] = []           # 起点一侧出现过的同向分型（B 的候选）
        self.end_pool: List[Fractal] = []             # 终点一侧出现过的同向分型（A 的顺延链）
        self.seen: List[Fractal] = []                 # 已确认的全部同级别分型（重取起点时从中筛选）

        self.direction: Optional[str] = None
        self.phase: str = PHASE_CONSTRUCT
        self.transitions: List[Dict[str, str]] = []
        self._gap_list: List[tuple] = []              # (bar_index, direction) 显著缺口
        self._gap_scanned = 0

    # ---------------- 缺口折算（口径 3a） ----------------
    def _gaps(self) -> List[tuple]:
        """增量扫描显著缺口；缺口按"下一根与上一根无价格重叠且幅度达阈值"识别。"""
        ratio = self.cfg.gap_min_ratio
        if not self.cfg.gap_enabled or self.bars is None:
            return self._gap_list
        bars = self.bars
        i = max(1, self._gap_scanned)
        while i < len(bars):
            p, c = bars[i - 1], bars[i]
            if c.low > p.high and p.high > 0 and (c.low - p.high) / p.high >= ratio:
                self._gap_list.append((i, "up"))
            elif c.high < p.low and p.low > 0 and (p.low - c.high) / p.low >= ratio:
                self._gap_list.append((i, "down"))
            i += 1
        self._gap_scanned = max(self._gap_scanned, len(bars))
        return self._gap_list

    def _bonus(self, a: Fractal, b: Fractal) -> int:
        """两端点之间与本笔同向的显著缺口数（每个折算 1 根K线）。"""
        if not self.cfg.gap_enabled or self.bars is None:
            return 0
        want = "up" if a.kind == "bottom" else "down"
        lo, hi = sorted((a.src_idx, b.src_idx))
        return sum(1 for (i, d) in self._gaps() if d == want and lo < i <= hi)

    def _can(self, a: Fractal, b: Fractal) -> bool:
        return can_form(a, b, self.cfg, self._bonus(a, b), self._gap_pen(a, b))

    def _strict_gap_at(self, i: int) -> Optional[str]:
        """第 i 根与第 i-1 根原始K严格无重叠时的缺口方向，否则 None。不看幅度。"""
        if self.bars is None or i <= 0 or i >= len(self.bars):
            return None
        p, c = self.bars[i - 1], self.bars[i]
        if c.low > p.high:
            return "up"
        if c.high < p.low:
            return "down"
        return None

    def _prev_bi_dir_at(self, fx: Fractal) -> Optional[str]:
        """以 fx 为终点的那一笔的方向（缺口前的一整笔）。"""
        if (self.end_fx is not None and self.start_fx is not None
                and self.end_fx.m_idx == fx.m_idx):
            return "down" if self.start_fx.kind == "top" else "up"
        for bi in reversed(self.bis):
            if bi.end.m_idx == fx.m_idx:
                return bi.direction
            if bi.end.m_idx < fx.m_idx:
                break
        return None

    def _prev_pen_end_fx(self, fx: Fractal) -> Optional[Fractal]:
        """以 fx 为终点的那一笔的终点分型（用于缺口接缝判定）。"""
        if (self.end_fx is not None and self.start_fx is not None
                and self.end_fx.m_idx == fx.m_idx):
            return self.end_fx
        for bi in reversed(self.bis):
            if bi.end.m_idx == fx.m_idx:
                return bi.end
            if bi.end.m_idx < fx.m_idx:
                break
        return None

    def _prev_pen_is_gap(self) -> bool:
        """上一笔是否是 R 缺口笔（禁止缺口笔连环插笔）。"""
        if getattr(self, "_checking_gap", False):
            # 递归保护：正在判定缺口笔时只回看已确认的笔，避免自递归。
            return bool(self.bis and self.bis[-1].is_gap_pen)
        if self.end_fx is not None and self.start_fx is not None:
            self._checking_gap = True
            try:
                return self._gap_pen(self.start_fx, self.end_fx)
            finally:
                self._checking_gap = False
        return bool(self.bis and self.bis[-1].is_gap_pen)

    def _pen_before_prev(self, end_fx: Fractal):
        """「前一笔」再往前的那一笔（其终点即缺口前的同向极值参照）。"""
        prev_start = None
        if (self.end_fx is not None and self.start_fx is not None
                and self.end_fx.m_idx == end_fx.m_idx):
            prev_start = self.start_fx
        else:
            for bi in reversed(self.bis):
                if bi.end.m_idx == end_fx.m_idx:
                    prev_start = bi.start
                    break
                if bi.end.m_idx < end_fx.m_idx:
                    break
        if prev_start is None:
            return None
        if (self.end_fx is not None and self.start_fx is not None
                and self.end_fx.m_idx == prev_start.m_idx):
            return None
        for bi in reversed(self.bis):
            if bi.end.m_idx == prev_start.m_idx:
                return bi
            if bi.end.m_idx < prev_start.m_idx:
                break
        return None

    def _gap_pen(self, a: Fractal, b: Fractal) -> bool:
        """R 类缺口笔（2026-12-27 裁定，解决 C-02）。

        1) 缺口 = a 的极值 K 与下一根原始K严格无重叠（不看幅度）；
        2) 缺口方向 = 本笔方向；且与缺口前一整笔方向相反（否则是 K/S，不成缺口笔）；
        3) 终点 b 是缺口之后、反向笔成立之前的同向极值（向下取最低 low / 向上取最高 high）。
        """
        if self.bars is None or a.kind == b.kind:
            return False
        i = a.extreme_src + 1
        gap_dir = self._strict_gap_at(i)
        if gap_dir is None:
            return False
        bi_dir = "down" if a.kind == "top" else "up"
        if bi_dir != gap_dir:
            return False
        prev_dir = self._prev_bi_dir_at(a)
        if prev_dir is None or prev_dir == gap_dir:
            return False
        # 2026-12-27 裁定 R7：缺口成笔只发生在「笔接缝」上。
        # 近端 K 必须正好是前一笔终点的下一根（缺口紧接前一笔终点、中间无普通K），
        # 且前一笔本身不能是缺口笔（否则会连环插笔，09-02 曾出现 4 根连续缺口笔）。
        prev_end = self._prev_pen_end_fx(a)
        if prev_end is None or prev_end.extreme_src != a.extreme_src:
            return False
        if self._prev_pen_is_gap():
            return False
        # 2026-12-27 裁定 R8：缺口后同向极值必须突破「前一笔之前的同向极值」
        # （向上缺口要新高、向下缺口要新低），否则不成笔，只记 kind=R。
        # 依据发起人「不是所有 K 线缺口都能成笔」。
        prior = self._pen_before_prev(a)
        if prior is None:
            return False
        if gap_dir == "down":
            if round(b.price, 4) >= round(prior.end.price, 4):
                return False
        else:
            if round(b.price, 4) <= round(prior.end.price, 4):
                return False
        if gap_dir == "down":
            if b.kind != "bottom":
                return False
            lo = min(self.bars[k].low for k in range(i, b.extreme_src + 1))
            return round(b.price, 4) <= round(lo, 4)
        if b.kind != "top":
            return False
        hi = max(self.bars[k].high for k in range(i, b.extreme_src + 1))
        return round(b.price, 4) >= round(hi, 4)

    # ---------------- 状态机 ----------------
    def _enter(self, direction: str, phase: str, reason: str, dt: str) -> None:
        if self.direction is not None:
            prev = (self.direction, self.phase)
            if (direction, phase) != prev and (direction, phase) not in _ALLOWED[prev]:
                raise AssertionError(f"非法的用笔状态连接：{prev} -> {(direction, phase)}（{reason}）")
        if self.direction != direction or self.phase != phase:
            self.transitions.append({
                "from": f"{self.direction}/{self.phase}" if self.direction else "-",
                "to": f"{direction}/{phase}",
                "reason": reason,
                "dt": dt,
            })
        self.direction, self.phase = direction, phase

    def state(self) -> Dict[str, Any]:
        label = {"up": "向上", "down": "向下"}.get(self.direction or "", "-")
        return {
            "direction": self.direction,
            "phase": self.phase,
            "label": f"{label}{'延伸中' if self.phase == PHASE_EXTEND else '构造中'}",
            "start": self.start_fx.to_dict() if self.start_fx else None,
            "end": self.end_fx.to_dict() if self.end_fx else None,
            "end_candidates": [f.dt.date().isoformat() for f in self.end_pool],
            "last_transitions": self.transitions[-6:],
        }

    # ---------------- 端点选择（B） ----------------
    def _pick_start(self, end: Fractal) -> Fractal:
        """链接分型：两侧结构都成立的前提下取更低的底 / 更高的顶。"""
        best = self.start_fx
        for cand in self.start_pool:
            if cand.m_idx >= end.m_idx:
                continue
            if not self._can(cand, end):
                continue
            if self.prev_start_fx is not None and not self._can(self.prev_start_fx, cand):
                continue
            if best is None or _more_extreme(cand, best):
                best = cand
        return best or self.start_fx

    def _pick_end(self, start: Fractal, next_fx: Fractal) -> Fractal:
        """终点：在两侧结构都成立的分型里，沿推进方向取最极端的一个（顶取更高、底取更低）。"""
        best = None
        for cand in self.end_pool:
            if not self._can(start, cand):
                continue
            if not self._can(cand, next_fx):
                continue
            if best is None or _more_extreme(cand, best):
                best = cand
        if best is not None and self._gap_pen(start, best):
            # 记录「本笔是 R 缺口笔」，供 _make 打标（_make 时状态已推进，无法重算）。
            self._gap_pair = (start.m_idx, best.m_idx)
        return best or self.end_fx

    # ---------------- 端点同步 ----------------
    def _moved(self, bi: Bi, which: str, old_ep: Endpoint, fx: Fractal, reason: str) -> None:
        """端点被改写到 `fx` 后，同步 `confirmed_at` 并记 BI_ENDPOINT_MOVED 事件。

        `confirmed_at` 的语义是「不再可能被改写」，端点挪到更晚的分型之后，原值就早于
        新端点的可见时点（CHK-013：bi104 conf=1262 而 end 在 1264）。因此取
        `max(旧值, fx.confirmed_at/fx.born_at)`——只顺延，绝不回退（回退会把已经可见的
        笔重新标成未确认，等于伪造更早的可见性）。
        """
        stamp = fx.confirmed_at if fx.confirmed_at is not None else fx.born_at
        old_conf = bi.confirmed_at
        new_conf = old_conf
        if stamp is not None and (new_conf is None or stamp > new_conf):
            new_conf = stamp
        bi.confirmed_at = new_conf
        # 端点被改写后必须重算缺口笔标记：改点可能让一笔变成「1 根K的缺口笔」
        # （bi927 11-04 15:00 -> 11-05 09:31 就是 repick 把终点挪到跳空低点造成的），
        # 标记不刷新会被 3K 检查误判为真 3K 笔。
        bi.is_gap_pen = self._is_struct_gap_pen(bi.start, bi.end)
        record_bi_endpoint_moved(
            self.audit, bi_idx=bi.idx, which=which,
            old=old_ep.to_dict(), new=fx.to_endpoint().to_dict(),
            old_confirmed_at=old_conf, new_confirmed_at=new_conf, reason=reason,
        )

    def _relink_prev_end(self, fx: Fractal) -> None:
        """起点改到 fx 时，上一笔的终点同步跟过去（两笔共用一个端点）。"""
        if not self.bis:
            return
        bi = self.bis[-1]
        if bi.end.kind != fx.kind:
            return
        old_ep = bi.end
        bi.end = fx.to_endpoint()
        bi.merged_span = fx.m_idx - bi.start.m_idx + 1
        bi.raw_span = fx.extreme_src - bi.start.extreme_src + 1
        bi.evidence["end_moved_to"] = fx.dt.date().isoformat()
        if old_ep.m_idx != fx.m_idx or old_ep.price != fx.price:
            self._moved(bi, "end", old_ep, fx, "relink_prev_end")
        self._repick_prev_start(bi)

    def _repick_prev_start(self, bi: Bi) -> None:
        """终点重锚后回头重取起点。

        终点被顺延到更远的反向分型之后，端点之间的区间变长了，原来因为间隔不够而
        当不了起点的同向分型现在可能成立（上证 2020-04-20 的顶：下跌笔终点从 04-16
        顺延到 04-28 之后，它离终点已经够成笔，且比原起点 04-10 更高）。只挪终点不重取
        起点，会在这一笔内部留下高于起点的高点，与"笔从底走到顶"的直观不符。

        新起点必须同时能与上一笔的起点成笔，保证相邻两笔仍然共用端点。
        """
        if len(self.bis) < 2:
            return
        prev = self.bis[-2]
        lo = prev.start
        cands = [f for f in self.seen
                 if f.kind == bi.start.kind
                 and lo.m_idx < f.m_idx < bi.end.m_idx
                 and self._can(f, bi.end)
                 and self._can(prev.start, f)]
        if not cands:
            return
        best = cands[0]
        for f in cands[1:]:
            if _more_extreme(f, best):
                best = f
        if best.m_idx == bi.start.m_idx:
            return
        old_start, old_prev_end = bi.start, prev.end
        bi.start = best.to_endpoint()
        bi.merged_span = bi.end.m_idx - best.m_idx + 1
        bi.raw_span = bi.end.extreme_src - best.extreme_src + 1
        bi.evidence["start_moved_to"] = best.dt.date().isoformat()
        prev.end = best.to_endpoint()
        prev.merged_span = best.m_idx - prev.start.m_idx + 1
        prev.raw_span = best.extreme_src - prev.start.extreme_src + 1
        prev.evidence["end_moved_to"] = best.dt.date().isoformat()
        # 两笔端点都挪到了 best：两笔的 confirmed_at 都要顺延到 best 可见的那根 bar。
        self._moved(bi, "start", old_start, best, "repick_prev_start")
        self._moved(prev, "end", old_prev_end, best, "repick_prev_start")

    # ---------------- 成笔 ----------------
    def _is_struct_gap_pen(self, start: Fractal, end: Fractal) -> bool:
        """结构打标：起点 K 的下一位有同向严格缺口、且本笔短于最小K线数 -> R 缺口笔。

        只按几何判定，不依赖构造时的状态（`_gap_pen` 需要前一笔信息，`_make` 时已推进）。
        """
        if self.bars is None:
            return False
        g = self._strict_gap_at(start.extreme_src + 1)
        if g is None:
            return False
        if ("down" if start.kind == "top" else "up") != g:
            return False
        return (end.extreme_src - start.extreme_src + 1) < 5

    def _make(self, start: Fractal, end: Fractal, confirmed_at: int) -> Bi:
        return Bi(
            idx=len(self.bis),
            direction="down" if start.kind == "top" else "up",
            start=start.to_endpoint(),
            end=end.to_endpoint(),
            merged_span=end.m_idx - start.m_idx + 1,
            raw_span=end.extreme_src - start.extreme_src + 1,
            rule=self.cfg.bi_mode,
            born_at=end.born_at,
            confirmed_at=confirmed_at,
            tentative=False,
            extended=len(self.end_pool) > 1,
            standardized=False,
            is_gap_pen=self._is_struct_gap_pen(start, end),
            pending_chain=[
                {"m_idx": f.m_idx, "dt": f.dt.date().isoformat(), "price": f.price, "kind": f.kind}
                for f in self.end_pool
            ],
            evidence={
                "rule": "老笔: 端点间合并K线>=5" if self.cfg.bi_mode == "old" else "新笔: 端点间原始K线>=5",
                "merged_span": end.m_idx - start.m_idx + 1,
                "raw_span": end.extreme_src - start.extreme_src + 1,
                "merged_bars": [start.m_idx, end.m_idx],
                "src_bars": [start.extreme_src, end.extreme_src],
                "start_kind": start.kind,
                "start_candidates": [f.dt.date().isoformat() for f in self.start_pool],
                "end_candidates": [f.dt.date().isoformat() for f in self.end_pool],
                "config_hash": self.cfg.hash,
            },
        )

    # ---------------- 流式入口 ----------------
    def feed(self, fx: Fractal, bar_index: int) -> List[Bi]:
        out: List[Bi] = []
        if fx.tentative:
            return out
        self.seen.append(fx)
        day = fx.dt.date().isoformat()

        if self.start_fx is None:
            self.start_fx = fx
            self.prev_start_fx = None
            self.start_pool = [fx]
            self.end_pool = []
            self.end_fx = None
            self._enter("down" if fx.kind == "top" else "up", PHASE_CONSTRUCT, "首分型定起点", day)
            return out

        cur_dir = self.direction or ("down" if self.start_fx.kind == "top" else "up")

        # ---- 起点一侧的同向分型 ----
        if fx.kind == self.start_fx.kind:
            self.start_pool.append(fx)
            # 起点顺延：更极端的同向分型可以顶替起点。反向笔还没成立时也允许挪，
            # 只要挪过去之后本笔仍然成立（起点在终点之前、且与终点够成笔）。
            if _more_extreme(fx, self.start_fx) and (
                self.prev_start_fx is None or self._can(self.prev_start_fx, fx)
            ):
                if self.end_fx is None:
                    self.start_fx = fx
                    self._relink_prev_end(fx)
                elif fx.m_idx < self.end_fx.m_idx and self._can(fx, self.end_fx):
                    self.start_fx = fx
                    self._relink_prev_end(fx)
            if self.end_fx is None:
                return out
            if not self._can(self.end_fx, fx):
                # 反向笔还不成立（间隔K线不够）：本笔终点冻结，暂定延伸，等更远的同向分型
                self._enter(cur_dir, PHASE_CONSTRUCT, "反向笔未成立，本笔暂定延伸", day)
                return out
            # 反向笔成立 → 前一笔定稿
            self._finalize(fx, bar_index, day, out)
            return out

        # ---- 终点一侧的反向分型 ----
        if self.end_fx is None:
            if self._can(self.start_fx, fx):
                self.end_fx = fx
                self.end_pool = [fx]
                self._enter(cur_dir, PHASE_EXTEND, "反向分型成笔", day)
            else:
                self.end_pool.append(fx)
            return out

        self.end_pool.append(fx)
        if _more_extreme(fx, self.end_fx) and self._can(self.start_fx, fx):
            # 同向分型顺延：本笔终点移到更极端的反向分型
            self.end_fx = fx
            self._enter(cur_dir, PHASE_EXTEND, "同向分型顺延", day)
        else:
            self._enter(cur_dir, PHASE_CONSTRUCT, "反向分型更弱，终点冻结", day)
        return out

    def _finalize(self, next_fx: Fractal, bar_index: int, day: str, out: List[Bi]) -> None:
        """反向笔成立：前一笔定稿（终点按推进方向取值），并切换到新的一笔。"""
        if self.phase == PHASE_EXTEND:
            self._enter(self.direction, PHASE_CONSTRUCT, "定稿前冻结终点", day)
        end = self._pick_end(self.start_fx, next_fx)
        start = self._pick_start(end)
        bi = self._make(start, end, bar_index)
        bi.standardized = start.m_idx != self.start_fx.m_idx
        if bi.standardized:
            self._relink_prev_end(start)   # 必须在入链前改上一笔，保证两笔共用端点
        self.bis.append(bi)
        out.append(bi)
        self.prev_start_fx = start
        self.start_fx = end
        self.start_pool = [end]
        self.end_fx = next_fx
        self.end_pool = [next_fx]
        self._enter("down" if end.kind == "top" else "up", PHASE_EXTEND, "新笔成立", day)

    # ---------------- 查询 ----------------
    def current(self) -> Optional[Bi]:
        if self.start_fx is None or self.end_fx is None:
            return None
        return Bi(
            idx=len(self.bis),
            direction="down" if self.start_fx.kind == "top" else "up",
            start=self.start_fx.to_endpoint(),
            end=self.end_fx.to_endpoint(),
            merged_span=self.end_fx.m_idx - self.start_fx.m_idx + 1,
            raw_span=self.end_fx.extreme_src - self.start_fx.extreme_src + 1,
            rule=self.cfg.bi_mode,
            born_at=self.end_fx.born_at,
            confirmed_at=None,
            tentative=True,
            extended=len(self.end_pool) > 1,
            pending_chain=[
                {"m_idx": f.m_idx, "dt": f.dt.date().isoformat(), "price": f.price, "kind": f.kind}
                for f in self.end_pool
            ],
            evidence={"rule": "tentative", "state": self.state()["label"], "config_hash": self.cfg.hash},
        )

    def confirmed(self) -> List[Bi]:
        return [b for b in self.bis if not b.tentative]


def build_bis(fractals: Sequence[Fractal], cfg: ChanConfig, bars: Optional[Sequence] = None) -> List[Bi]:
    """全量入口：把分型序列一次性喂入同一状态机（与流式完全一致的等价实现）。"""
    builder = BiBuilder(cfg, bars)
    for fx in fractals:
        builder.feed(fx, fx.confirmed_at if fx.confirmed_at is not None else fx.born_at)
    return builder.confirmed()
