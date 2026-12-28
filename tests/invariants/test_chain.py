"""PR1 结构不变量：线段链连续（CHK-010/011）与笔/线段时间戳（CHK-013/014）。

本文件只断言**不变量**，不锁死任何数值型基线：
- 线段链：不丢笔、不重叠、端点价相等、方向交替、每段 >= 3 笔、端点价 == 底层笔端点价；
- 时间戳：任何笔/线段 `confirmed_at >= end.extreme_src`（确认时点不得早于端点出现）。

每条不变量都配「应当失败」的反例（`test_*_counterexample*`）：把修复关掉后同一断言必须变红，
否则说明断言本身没有判别力。
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import pytest

from chanstruct.bi import BiBuilder
from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.gates import (
    BI_ENDPOINT_MOVED,
    G1_SEGMENT_CHAIN,
    AuditLog,
    StructureGateError,
    check_segment_chain,
)
from chanstruct.segment import SegmentBuilder
from chanstruct.types import Bar, Bi, Endpoint, Segment

ROOT = Path(__file__).resolve().parents[2]
CSV_DIR = ROOT / "_work"
CSVS = ["sh000001_1m", "sh999999_2015", "sh999999_full", "sz399001_full"]

DT0 = datetime(2026, 1, 1, 9, 30)


# ------------------------------------------------------------------ 数据与缓存
@lru_cache(maxsize=None)
def _rebuild(name: str) -> Tuple[Tuple[Bar, ...], ChanEngine]:
    """全量复放一次并按名称缓存（多个测试共用，避免重复 1.4s 级重建）。"""
    bars = tuple(CsvBarFeed(str(CSV_DIR / f"{name}.csv")))
    eng = ChanEngine(ChanConfig(), symbol=name)
    eng.rebuild(list(bars))
    return bars, eng


def _bars(name: str) -> List[Bar]:
    return list(_rebuild(name)[0])


def _engine(name: str) -> ChanEngine:
    return _rebuild(name)[1]


# ------------------------------------------------------------------ 不变量
def chain_problems(segs: Sequence[Segment], bis: Sequence[Bi]) -> List[str]:
    """线段链不变量；返回问题列表，空列表表示全部满足。

    `segs` 为空视为「无可校验对象」（窗口内尚未确认出任何线段，全部仍在未确认尾段），
    返回空列表；调用方若要断言「必须有线段」应自行断言。
    """
    problems: List[str] = []
    if not segs:
        return problems
    # 2026-12-26 裁定 R2：首段标准化允许跳过引导笔（跳过量必须是偶数）。
    # 除该情形外，首段仍必须从引导序列极值起算，不得从反向笔中间起算。
    if segs[0].bi_start % 2 != 0:
        problems.append(f"seg[0].bi_start={segs[0].bi_start} 不是偶数（未对齐引导笔）")
    for seg in segs:
        if seg.bi_count < 3:
            problems.append(f"seg{seg.idx} bi_count={seg.bi_count} < 3")
        if seg.bi_end < seg.bi_start:
            problems.append(f"seg{seg.idx} bi_end={seg.bi_end} < bi_start={seg.bi_start}")
        elif (seg.bi_end - seg.bi_start) % 2 != 0:
            problems.append(f"seg{seg.idx} 跨 {seg.bi_end - seg.bi_start + 1} 笔（应为奇数笔）")
        if seg.start.price != bis[seg.bi_start].start.price:
            problems.append(f"seg{seg.idx} start.price={seg.start.price} != bi{seg.bi_start}.start")
        if seg.end.price != bis[seg.bi_end].end.price:
            problems.append(f"seg{seg.idx} end.price={seg.end.price} != bi{seg.bi_end}.end")
    for prev, cur in zip(segs, segs[1:]):
        if cur.bi_start != prev.bi_end + 1:
            problems.append(f"seg{prev.idx}->seg{cur.idx} 断链：{prev.bi_end}+1 != {cur.bi_start}")
        if cur.start.price != prev.end.price:
            problems.append(
                f"seg{prev.idx}->seg{cur.idx} 端点价不等：{prev.end.price} != {cur.start.price}")
        if cur.direction == prev.direction:
            problems.append(f"seg{prev.idx}->seg{cur.idx} 同向相邻：{prev.direction}")
    return problems


def timestamp_problems(bis: Sequence[Bi], segs: Sequence[Segment]) -> List[str]:
    """确认时点不早于端点（CHK-013/014）。"""
    problems: List[str] = []
    for b in bis:
        if b.confirmed_at is None:
            problems.append(f"bi{b.idx} confirmed_at=None")
        elif b.confirmed_at < b.end.extreme_src:
            problems.append(f"bi{b.idx} confirmed_at={b.confirmed_at} < end.extreme_src={b.end.extreme_src}")
    for s in segs:
        if s.confirmed_at is None:
            problems.append(f"seg{s.idx} confirmed_at=None")
        elif s.confirmed_at < s.end.extreme_src:
            problems.append(
                f"seg{s.idx} confirmed_at={s.confirmed_at} < end.extreme_src={s.end.extreme_src}")
    return problems


FUZZ_WINDOW = 1200
"""fuzz 窗口长度：结构是因果的，局部窗口足以覆盖一次扰动的影响域，且使 90 组可在秒级跑完。"""


@lru_cache(maxsize=None)
def _window(group: int) -> Tuple[Bar, ...]:
    """按组号取一段起点随机的连续窗口（与扰动种子解耦，保证两类 fuzz 用的是同一批数据）。"""
    rng = random.Random(2000 + group)
    bars = _rebuild("sh000001_1m")[0]
    start = rng.randrange(0, len(bars) - FUZZ_WINDOW)
    return bars[start:start + FUZZ_WINDOW]


def mutated_window(kind: str, seed: int, bars: Sequence[Bar]) -> List[Bar]:
    """对一段 bar 做单点扰动：删 1 根 / 复制 1 根 / 抬高开盘。

    扰动点固定落在窗口后 20%：结构是因果的，落在这里才能真的改变末段/未确认尾段，
    否则（中部单点扰动）结构几乎不动，fuzz 会退化成空跑（见 test_fuzz_mutations_are_consequential）。
    """
    rng = random.Random(seed)
    out = list(bars)
    i = rng.randrange(int(len(out) * 0.8), len(out) - 1)
    if kind == "delete":
        del out[i]
    elif kind == "duplicate":
        out.insert(i, Bar(dt=out[i].dt, open=out[i].open, high=out[i].high,
                          low=out[i].low, close=out[i].close, volume=out[i].volume))
    elif kind == "raise_open":
        b = out[i]
        out[i] = Bar(dt=b.dt, open=b.high, high=b.high, low=b.low,
                     close=max(b.close, b.low), volume=b.volume)
    else:
        raise AssertionError(f"未知扰动: {kind}")
    for j, b in enumerate(out):
        b.index = j
    return out


def structure_signature(eng: ChanEngine) -> Tuple[Any, ...]:
    """结构指纹：只取结构层（笔/线段）端点，不含时间戳与 open/close 派生量。"""
    return (
        tuple((b.direction, b.start.m_idx, b.start.price, b.end.m_idx, b.end.price)
              for b in eng.bi.bis),
        tuple((s.direction, s.bi_start, s.bi_end, s.end.price) for s in eng.segments.segments),
    )


@lru_cache(maxsize=None)
def _fuzz_engine(kind: str, group: int) -> ChanEngine:
    bars = mutated_window(kind, seed=3000 + group, bars=_window(group))
    eng = ChanEngine(ChanConfig(), symbol=f"fuzz-{kind}-{group}")
    eng.rebuild(bars)
    return eng


# ------------------------------------------------------------------ 4 个 CSV 全量
@pytest.mark.parametrize("name", CSVS)
def test_segment_chain_invariants(name):
    eng = _engine(name)
    segs = eng.segments.segments
    assert segs, f"{name} 没有产出线段"
    assert chain_problems(segs, eng.bi.bis) == []


@pytest.mark.parametrize("name", CSVS)
def test_confirmed_at_not_before_endpoint(name):
    eng = _engine(name)
    assert timestamp_problems(eng.bi.bis, eng.segments.segments) == []


# ------------------------------------------------------------------ fuzz
@pytest.mark.parametrize("kind", ["delete", "duplicate", "raise_open"])
@pytest.mark.parametrize("group", range(34))
def test_fuzz_chain_invariants(kind, group):
    """扰动后链与时间戳不变量仍成立（链连续性由切分路径保证，不依赖数据规整）。

    少数窗口（本次 2/90）在 1200 根内一段都没确认，此时链断言为空转，时间戳断言仍然生效；
    fuzz 是否真的动到结构由 `test_fuzz_mutations_are_consequential` 单独兜底。
    """
    eng = _fuzz_engine(kind, group)
    assert chain_problems(eng.segments.segments, eng.bi.bis) == []
    assert timestamp_problems(eng.bi.bis, eng.segments.segments) == []
    # PR1.5-1A：走势段时间戳/状态/账本与未确认线段引用同样保持 0 违规。
    segs = eng.segments.segments
    for r in eng.rungs.rungs:
        assert r.tentative == (r.state == "未确认"), f"R{r.idx} state/tentative 不一致"
        if not r.tentative:
            assert r.confirmed_at is not None and r.confirmed_at >= r.end.extreme_src
        assert r.seg_end < len(segs), f"R{r.idx} 引用未确认线段"
    for a, b in zip(eng.rungs.rungs, eng.rungs.rungs[1:]):
        assert b.seg_start == a.seg_end + 1 and b.start.price == a.end.price
        assert a.direction != b.direction


def test_fuzz_mutations_are_consequential():
    """fuzz 自检：扰动必须真的动到结构（否则是空跑），而抬高开盘必须完全不动结构。

    - 删/复制 1 根：至少一组改变笔/线段序列 —— 证明后续断言有判别力；
    - 抬高开盘：30 组结构指纹与基准完全一致 —— 结构层只吃 high/low，open 不得进入结构。
    """
    changed = {"delete": 0, "duplicate": 0, "raise_open": 0}
    for group in range(34):
        base = ChanEngine(ChanConfig(), symbol=f"base-{group}")
        base.rebuild(list(_window(group)))
        sig = structure_signature(base)
        for kind in changed:
            if structure_signature(_fuzz_engine(kind, group)) != sig:
                changed[kind] += 1
    assert changed["delete"] >= 1, "删除 1 根 K 线未改变任何一组结构，fuzz 无判别力"
    assert changed["duplicate"] >= 1, "复制 1 根 K 线未改变任何一组结构，fuzz 无判别力"
    assert changed["raise_open"] == 0, f"抬高开盘污染了结构层（{changed['raise_open']}/30）"


# ------------------------------------------------------------------ 门禁
def ep(kind: str, src: int, price: float) -> Endpoint:
    return Endpoint(kind=kind, m_idx=src, src_idx=src, dt=DT0 + timedelta(minutes=src),
                    price=price, extreme_src=src, extreme_dt=DT0 + timedelta(minutes=src))


def fake_seg(idx: int, direction: str, bi_start: int, bi_end: int,
             start_price: float, end_price: float) -> Segment:
    return Segment(
        idx=idx, direction=direction,
        start=ep("bottom" if direction == "up" else "top", bi_start, start_price),
        end=ep("top" if direction == "up" else "bottom", bi_end, end_price),
        bi_start=bi_start, bi_end=bi_end, bi_count=bi_end - bi_start + 1,
        case="case1", level="1m", confirmed_at=bi_end + 5, tentative=False,
    )


def test_gate_accepts_valid_chain():
    prev = fake_seg(0, "up", 0, 4, 10.0, 20.0)
    cur = fake_seg(1, "down", 5, 9, 20.0, 12.0)
    audit = AuditLog()
    check_segment_chain(prev, None, audit)
    check_segment_chain(cur, prev, audit)
    assert audit.events == []


@pytest.mark.parametrize("broken, needle", [
    (fake_seg(1, "down", 6, 9, 20.0, 12.0), "bi_start"),
    (fake_seg(1, "down", 5, 9, 20.5, 12.0), "start.price"),
    (fake_seg(1, "up", 5, 9, 20.0, 22.0), "同向"),
    (fake_seg(1, "down", 5, 6, 20.0, 12.0), "bi_count"),
])
def test_gate_rejects_broken_chain(broken, needle):
    """四类违规必须抛 StructureGateError，并留下 G1 事件（不得静默通过）。"""
    prev = fake_seg(0, "up", 0, 4, 10.0, 20.0)
    audit = AuditLog()
    with pytest.raises(StructureGateError) as ei:
        check_segment_chain(broken, prev, audit)
    assert ei.value.code == G1_SEGMENT_CHAIN
    assert needle in str(ei.value)
    assert len(audit.events) == 1
    ev = audit.events[0]
    assert ev["code"] == G1_SEGMENT_CHAIN and ev["action"] == "blocked"
    assert set(ev) == {"code", "level", "object", "bar", "action", "detail"}
    assert ev["detail"]["problems"]


def test_gate_wired_into_segment_builder(monkeypatch):
    """门禁确实接在 _make 之后：人为错位一笔即阻断，事件写入引擎同款 AuditLog。"""
    orig_make = SegmentBuilder._make
    calls = {"n": 0}

    def corrupt(self, s, e, case, meta=None, tentative=False):
        seg = orig_make(self, s, e, case=case, meta=meta, tentative=tentative)
        calls["n"] += 1
        if calls["n"] == 2:          # 第二段起点跳 1 笔 → 与上一段断链
            seg.bi_start = seg.bi_start + 1
        return seg

    monkeypatch.setattr(SegmentBuilder, "_make", corrupt)
    audit = AuditLog()
    builder = SegmentBuilder(ChanConfig(), "1m", _bars("sh000001_1m"), audit=audit)
    with pytest.raises(StructureGateError) as ei:
        for b in _rebuild("sh000001_1m")[1].bi.bis:
            builder.feed(b)
    assert calls["n"] >= 2, "样例数据未走到第二段，门禁未被触发"
    assert ei.value.code == G1_SEGMENT_CHAIN
    assert audit.events and audit.events[-1]["code"] == G1_SEGMENT_CHAIN
    assert audit.events[-1]["action"] == "blocked"
    assert builder.audit is audit


# ------------------------------------------------------------------ 时间戳（PR1-2）
def test_bi_endpoint_moved_events_are_recorded_and_monotonic():
    eng = _engine("sh000001_1m")
    moves = [e for e in eng.audit_events if e["code"] == BI_ENDPOINT_MOVED]
    assert moves, "样例数据应产生 BI_ENDPOINT_MOVED（端点重锚）事件"
    for ev in moves:
        assert ev["action"] == "endpoint_moved"
        assert ev["detail"]["which"] in {"end", "start"}
        d = ev["detail"]
        assert d["confirmed_at_after"] is not None
        if d["confirmed_at_before"] is not None:
            assert d["confirmed_at_after"] >= d["confirmed_at_before"], "confirmed_at 只许顺延"
        assert d["confirmed_at_after"] >= d["to"]["extreme_src"], "改后仍早于新端点"
        assert ev["bar"] == d["to"]["extreme_src"]


def test_state_dict_exports_audit_events():
    eng = _engine("sh000001_1m")
    state = eng.state_dict()
    assert "audit_events" in state
    assert state["audit_events"] == eng.audit_events
    assert not [e for e in eng.audit_events if e["code"] == G1_SEGMENT_CHAIN], \
        "样本数据不应触发线段链门（触发即结构已坏）"


def test_timestamp_counterexample_without_fix(monkeypatch):
    """反例：把 PR1-2 的时间戳同步关掉，同一断言必须变红（全样本改前 14 例）。"""
    monkeypatch.setattr(BiBuilder, "_moved", lambda *a, **k: None)
    bars = _bars("sh000001_1m")[:6000]
    eng = ChanEngine(ChanConfig(), symbol="no-fix")
    eng.rebuild(bars)
    problems = timestamp_problems(eng.bi.bis, eng.segments.segments)
    assert problems, "关掉时间戳同步后仍无违例，说明该断言没有判别力"
    assert [e for e in eng.audit_events if e["code"] == BI_ENDPOINT_MOVED] == []
