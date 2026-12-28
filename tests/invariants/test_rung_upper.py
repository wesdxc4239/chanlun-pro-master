"""PR1.5-1A 结构不变量：走势段时间戳/状态、upper 单源覆盖、价源单源、级别枚举。

本文件只断言不变量，不锁任何数值基线；每条不变量都配一个「应当失败」的反例，
反例失败即说明断言本身有判别力（而不是空转）。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Sequence

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.gates import StructureGateError
from chanstruct.level_chain import build_level_chain, build_upper
from chanstruct.rungs import RungBuilder
from chanstruct.segment import SegmentBuilder
from chanstruct.spec import LEVEL_ALIAS, Level, resolve_level
from chanstruct.types import Bi, Endpoint

ROOT = Path(__file__).resolve().parents[2]
CSVS = ["sh000001_1m", "sh999999_2015", "sh999999_full", "sz399001_full"]
DT0 = datetime(2026, 1, 1, 9, 30)


# ------------------------------------------------------------------ 数据
@lru_cache(maxsize=None)
def _engine(name: str) -> ChanEngine:
    bars = list(CsvBarFeed(str(ROOT / "_work" / f"{name}.csv")))
    eng = ChanEngine(ChanConfig(), symbol=name)
    eng.rebuild(bars)
    return eng


def _snap(name: str) -> dict:
    return _engine(name).snapshot().to_dict()


# ------------------------------------------------------------------ 不变量
def rung_problems(rungs: Sequence[Any], segs: Sequence[Any]) -> List[str]:
    """走势段时间戳 / 状态 / 账本对齐。"""
    problems: List[str] = []
    if not rungs:
        return ["未产出走势段"]
    for r in rungs:
        if r.tentative != (r.state == "未确认"):
            problems.append(f"R{r.idx} tentative={r.tentative} 与 state={r.state} 不一致")
        if r.tentative and r.confirmed_at is not None:
            problems.append(f"R{r.idx} tentative 但 confirmed_at={r.confirmed_at}")
        if not r.tentative:
            if r.confirmed_at is None:
                problems.append(f"R{r.idx} 已确认但 confirmed_at=None")
            elif r.confirmed_at < r.end.extreme_src:
                problems.append(
                    f"R{r.idx} confirmed_at={r.confirmed_at} < end={r.end.extreme_src}")
        if r.seg_end >= len(segs):
            problems.append(f"R{r.idx} seg_end={r.seg_end} 引用未确认线段（共 {len(segs)}）")
        if r.seg_end - r.seg_start + 1 < 3:
            problems.append(f"R{r.idx} 只有 {r.seg_end - r.seg_start + 1} 条线段")
    tent = [r.idx for r in rungs if r.tentative]
    if tent and tent != [rungs[-1].idx]:
        problems.append(f"tentative 不是唯一末段：{tent}")
    for a, b in zip(rungs, rungs[1:]):
        if b.seg_start != a.seg_end + 1:
            problems.append(f"R{a.idx}->R{b.idx} 断链：{a.seg_end}+1 != {b.seg_start}")
        if b.start.price != a.end.price:
            problems.append(f"R{a.idx}->R{b.idx} 端点价不等")
        if a.direction == b.direction:
            problems.append(f"R{a.idx}->R{b.idx} 同向")
    return problems


def upper_problems(upper: Sequence[Any], rungs: Sequence[Any]) -> List[str]:
    """upper 覆盖、唯一 tentative、链连续、涨跌交替。"""
    problems: List[str] = []
    if not upper:
        return ["upper 为空"]
    tent = [i for i, u in enumerate(upper) if u.tentative]
    if len(tent) > 1:
        problems.append(f"upper 有多根 tentative：{tent}")
    if tent and tent[0] != len(upper) - 1:
        problems.append(f"tentative 不是最后一根：{tent}")
    if upper[-1].end.extreme_src < rungs[-1].end.extreme_src:
        problems.append(
            f"upper 未覆盖到最后一个走势段：{upper[-1].end.extreme_src} < "
            f"{rungs[-1].end.extreme_src}")
    for a, b in zip(upper, upper[1:]):
        if b.start.extreme_src != a.end.extreme_src:
            problems.append(f"upper {a.idx}->{b.idx} 断链")
        if b.start.price != a.end.price:
            problems.append(f"upper {a.idx}->{b.idx} 端点价不等")
        if a.direction == b.direction:
            problems.append(f"upper {a.idx}->{b.idx} 同向")
    return problems


def price_source_problems(upper: Sequence[Any], rungs: Sequence[Any]) -> List[str]:
    """upper 端点价/位置必须直接取走势段端点，不得重算。"""
    anchors = set()
    for r in rungs:
        anchors.add((r.start.extreme_src, r.start.price))
        anchors.add((r.end.extreme_src, r.end.price))
    problems: List[str] = []
    for u in upper:
        for ep in (u.start, u.end):
            if (ep.extreme_src, ep.price) not in anchors:
                problems.append(
                    f"upper{u.idx} 端点 ({ep.extreme_src}, {ep.price}) 不在走势段端点上")
    return problems


# ------------------------------------------------------------------ 4 个 CSV
@pytest.mark.parametrize("name", CSVS)
def test_rung_timestamp_state_and_ledger(name):
    eng = _engine(name)
    segs = eng.segments.segments
    assert rung_problems(eng.rungs.rungs, segs) == []


@pytest.mark.parametrize("name", CSVS)
def test_pivots_and_rungs_eat_confirmed_segments_only(name):
    eng = _engine(name)
    segs = eng.segments.segments
    assert all(not s.tentative for s in segs)
    assert all(p.seg_end < len(segs) for p in eng.pivots.pivots), "中枢引用了未确认线段"
    assert eng.rungs.rungs[-1].seg_end < len(segs), "走势段引用了未确认线段"


@pytest.mark.parametrize("name", CSVS)
def test_upper_covered_and_single_source(name):
    eng = _engine(name)
    rungs = eng.rungs.rungs
    upper = build_upper(rungs)
    assert upper_problems(upper, rungs) == []
    assert price_source_problems(upper, rungs) == []


def test_upper_is_produced_by_single_builder():
    """快照 / level_chain 两条路径必须同一函数、同一结果。"""
    eng = _engine("sh000001_1m")
    snap = eng.snapshot().to_dict()
    rungs = eng.rungs.rungs
    direct = [u.to_dict() for u in build_upper(rungs)]
    lc = build_level_chain(eng.inclusion.merged, eng.bi.bis,
                           eng.segments.segments, rungs)
    assert snap["upper"] == direct
    assert [u.to_dict() for u in lc["upper"]] == direct


def test_levels_use_ports_enum():
    """结构层统一 L1–L4；周期名只作显示，不得出现在结构对象上。

    A1（2026-12-28）：线段中枢 = 构件+1 = L3，延伸 seg_count>=9 升级为 L4。
    """
    eng = _engine("sh000001_1m")
    snap = eng.snapshot().to_dict()
    assert {s["level"] for s in snap["segments"]} == {"L2"}
    assert {p["level"] for p in snap["pivots"]} <= {"L3", "L4"}
    assert {r["level"] for r in snap["rungs"]} == {"L3"}
    assert {u["level"] for u in snap["upper"]} == {"L4"}
    for legacy in ("1m", "第1级", "SL2"):
        assert isinstance(resolve_level(legacy), Level), f"别名表缺 {legacy}"
    assert LEVEL_ALIAS["1m"] is Level.L2
    assert LEVEL_ALIAS["第1级"] is Level.L3


def test_rung_time_anchor_is_primary_key():
    """AUD-04：对外以 st/et 时间锚点为主键，且与端点极值K线时间一致。"""
    eng = _engine("sh000001_1m")
    snap = eng.snapshot().to_dict()
    rows = snap["rungs"]
    assert all("st" in r and "et" in r for r in rows)
    stamps = [r["st"] for r in rows]
    assert stamps == sorted(stamps) and len(set(stamps)) == len(stamps)
    for r in rows:
        assert r["st"] == r["start"]["extreme_dt"]
        assert r["et"] == r["end"]["extreme_dt"]


# ------------------------------------------------------------------ 反例（应当失败）
def test_upper_coverage_counterexample():
    """只取闭合段 + current()（旧拼装方式）会停在约 80%，覆盖断言必须能抓出来。"""
    eng = _engine("sh000001_1m")
    rungs = eng.rungs.rungs
    builder = SegmentBuilder(ChanConfig(), "L4", standardize_first=False)
    for i, r in enumerate(rungs):
        builder.feed(Bi(idx=i, direction=r.direction, start=r.start, end=r.end,
                        merged_span=max(1, r.seg_count), raw_span=max(1, r.seg_count),
                        rule="level:走势段", born_at=r.born_at,
                        confirmed_at=r.confirmed_at, tentative=r.tentative))
    legacy = list(builder.segments)
    cur = builder.current()
    if cur is not None:
        legacy.append(cur)
    assert legacy[-1].end.extreme_src < rungs[-1].end.extreme_src
    assert upper_problems(legacy, rungs), "覆盖断言对 80% 截断无判别力"


def test_rung_state_counterexample():
    ep = Endpoint(kind="top", m_idx=5, src_idx=5, dt=DT0,
                  price=10.0, extreme_src=5, extreme_dt=DT0)
    bad = SimpleNamespace(idx=1, direction="up", start=ep, end=ep,
                          seg_start=0, seg_end=2, tentative=True,
                          state="已确认", confirmed_at=None)
    assert rung_problems([bad], [1, 2, 3])


def test_price_source_counterexample():
    eng = _engine("sh000001_1m")
    rungs = eng.rungs.rungs
    upper = build_upper(rungs)
    assert price_source_problems(upper, rungs) == []
    # 换成一份“重算过”的端点（不改原走势段对象），价源断言必须抓出来
    upper[0].start = Endpoint("top", 0, 0, DT0,
                              upper[0].start.price + 1.0,
                              upper[0].start.extreme_src,
                              upper[0].start.extreme_dt)
    assert price_source_problems(upper, rungs)


# ------------------------------------------------------------------ _normalize 硬约束
def _seg(idx: int, direction: str, p0: float, p1: float,
         s0: int, s1: int) -> Any:
    return SimpleNamespace(
        idx=idx, direction=direction,
        start=Endpoint("bottom" if direction == "up" else "top", s0, s0, DT0, p0, s0, DT0),
        end=Endpoint("top" if direction == "up" else "bottom", s1, s1, DT0, p1, s1, DT0),
        bi_start=idx, bi_end=idx, bi_count=1,
    )


def _builder(segs: List[Any]) -> RungBuilder:
    cfg = ChanConfig()
    b = RungBuilder(cfg, "L3")
    b.segments = segs
    b.pivots = []
    return b


def test_normalize_rejects_start_rewrite():
    """起点对不上前一段终点：必须报错并写 blocked 事件，不许覆盖起点修补。"""
    segs = [_seg(i, "up" if i % 2 == 0 else "down", 10.0, 11.0, i, i)
            for i in range(8)]
    b = _builder(segs)
    raw = [dict(direction="up", start=segs[0].start, end=segs[2].end, i0=0, i1=2,
                kind="feature", extended=False, split=False),
           dict(direction="down", start=segs[4].start, end=segs[7].end, i0=5, i1=7,
                kind="feature", extended=False, split=False)]
    with pytest.raises(StructureGateError) as ei:
        b._normalize(raw)
    assert ei.value.code == "RUNG_NORMALIZE_FORBIDDEN"
    ev = b.audit.events[-1]
    assert ev["action"] == "blocked" and "起点" in ev["detail"]["reason"]


def test_normalize_forced_merge_is_audited():
    """并入短段属于允许的强制操作，但必须留 rule id / before / after / reason。"""
    segs = [_seg(i, "up" if i % 2 == 0 else "down", 20.0 - i, 19.0 - i, i, i)
            for i in range(8)]
    b = _builder(segs)
    raw = [dict(direction="down", start=segs[0].start, end=segs[4].end, i0=0, i1=4,
                kind="feature", extended=False, split=False),
           dict(direction="down", start=segs[5].start, end=segs[5].end, i0=5, i1=5,
                kind="feature", extended=False, split=False)]
    out = b._normalize(raw)
    assert len(out) == 1
    ev = next(e for e in b.audit.events if e["code"] == "RUNG_MERGE")
    assert ev["detail"]["rule"] == "RUNG_MERGE"
    assert ev["detail"]["before"]["i1"] == 4
    assert ev["detail"]["after"]["i1"] == 5
    assert ev["detail"]["reason"]
