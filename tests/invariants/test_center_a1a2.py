"""PR1.5-1B：A1（中枢升级/跨段/G4）与 A2（range 价源）不变量。

发起人编号为 1 起；`seg_count = 期初3段 + 延伸吸收段`（不含封口段）。
"跨段" 指进入段→离开段覆盖多个走势段（不是核心三段的切穿）。
"""
from __future__ import annotations

from functools import lru_cache
from types import SimpleNamespace

import pytest

from chanstruct.config import ChanConfig
from chanstruct.divergence import BaseScorer
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.level_chain import rung_center_problems
from chanstruct.pivot import PivotBuilder, center_level
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 发起人 §1 给的清单（1 起）
UPGRADES = {4: 15, 5: 12, 7: 13, 20: 18, 23: 10, 24: 12, 26: 9}
CROSS = {1, 2, 3, 9, 10, 12, 13, 14, 15, 17, 18, 19, 21, 25, 27, 28}
SAME = {6, 8, 11, 16, 22, 29}
CHANGED_4V = {4, 6, 7, 8, 9, 19, 21, 23, 27}


@lru_cache(maxsize=None)
def _eng() -> ChanEngine:
    bars = list(CsvBarFeed(str(ROOT / "_work/sh000001_1m.csv")))
    eng = ChanEngine(ChanConfig())
    eng.rebuild(bars)
    return eng


def _classify(eng):
    up, cross, same = {}, set(), set()
    for p in eng.pivots.pivots:
        i = p.idx + 1
        if p.level_up:
            up[i] = p.seg_count
        elif len(p.spans_rungs) > 1:
            cross.add(i)
        else:
            same.add(i)
    return up, cross, same


def test_founder_ids_aligned():
    """发起人 7 升级 / 16 跨段 / 6 同段与当前引擎逐条一致，编号 1 起。"""
    up, cross, same = _classify(_eng())
    assert up == UPGRADES
    assert cross == CROSS
    assert same == SAME
    assert len(_eng().pivots.pivots) == 29


def test_g4_xor_and_sub_of_center():
    eng = _eng()
    vs = eng.cross_rung_violations
    assert {v["center"] for v in vs} == CROSS, "G4 违规必须正好是 16 个未升级跨段中枢"
    rung = {r.idx: r for r in eng.rungs.rungs}
    for p in eng.pivots.pivots:
        if not p.level_up:
            continue
        assert len(p.spans_rungs) >= 2, f"P{p.idx+1} 已升级但只在一段内"
        for rid in p.spans_rungs:
            assert p.idx + 1 in rung[rid].evidence["sub_of_centers"]
            assert rung[rid].sub_of_center is not None
    # 未升级中枢不得给走势段打 sub_of_center
    up_ids = {p.idx + 1 for p in eng.pivots.pivots if p.level_up}
    for r in eng.rungs.rungs:
        for cid in r.evidence.get("sub_of_centers", []):
            assert cid in up_ids


def test_upgrade_counts_single_object():
    """升级中枢只有一个对象：总数 29 = L3 + L4，不存在同 id 重复计数。"""
    eng = _eng()
    ps = eng.pivots.pivots
    l3 = [p for p in ps if p.level == "L3"]
    l4 = [p for p in ps if p.level == "L4"]
    assert len(l3) + len(l4) == len(ps) == 29
    assert {p.idx for p in l4} == {i - 1 for i in UPGRADES}
    assert all(p.upgraded_from == "L3" and p.upgrade_rule == "seg_count>=9" for p in l4)
    assert all(p.upgraded_from is None for p in l3)


def test_level_boundary_8_9_10():
    """合成：8 段不升级 L3；9/10 段升级 L4（seg_count>=9）。"""
    def mk(n):
        return SimpleNamespace(seg_start=0, seg_end=n - 1, level="L3",
                               evidence={"close_seg": n - 1, "level_source": "L2"},
                               level_up=False, upgraded_from=None, upgrade_rule=None,
                               seg_count=0)

    b = PivotBuilder(ChanConfig())
    out = {}
    for n in (8, 9, 10):
        p = mk(n)
        b._refresh_upgrade(p)
        out[n] = (p.seg_count, p.level, p.level_up, p.upgraded_from, p.upgrade_rule)
    assert out[8] == (8, "L3", False, None, None)
    assert out[9] == (9, "L4", True, "L3", "seg_count>=9")
    assert out[10] == (10, "L4", True, "L3", "seg_count>=9")
    assert center_level("L2") == "L3" and center_level("30m") == "30m"


def test_rung_without_center_or_upgrade_is_flagged():
    """0 中枢 rung：sub_of_center=null 时必须自带线级中枢，否则报出。"""
    rungs = [SimpleNamespace(idx=1, seg_start=0, seg_end=4, sub_of_center=None),
             SimpleNamespace(idx=2, seg_start=5, seg_end=9, sub_of_center=4)]
    ctrs = [{"i0": 6, "i2": 8}]
    assert rung_center_problems(rungs, ctrs) == [1]
    rungs[0].sub_of_center = 3          # 被升级中枢跨过 -> 豁免
    assert rung_center_problems(rungs, ctrs) == []


def test_a2_range_and_struct_fields():
    eng = _eng()
    bars = eng.bars
    segs = eng.segments.segments
    changed = set()
    for p in eng.pivots.pivots:
        ev = p.evidence
        assert ev["price_basis"] == "range"
        assert ev["g"] == ev["struct_hi"] and ev["d"] == ev["struct_lo"]
        core = segs[p.seg_start:p.seg_start + 3]
        assert abs(p.zg - min(ev["range_hi"])) < 1e-9
        assert abs(p.zd - max(ev["range_lo"])) < 1e-9
        close = ev.get("close_seg", p.seg_end)
        all_hi, all_lo = [], []
        for i in range(p.seg_start, close + 1):
            s = segs[i]
            a, bb = sorted((s.start.extreme_src, s.end.extreme_src))
            all_hi.append(max(bars[j].high for j in range(a, bb + 1)))
            all_lo.append(min(bars[j].low for j in range(a, bb + 1)))
        assert abs(p.gg - max(all_hi)) < 1e-9
        assert abs(p.dd - min(all_lo)) < 1e-9
        sgg = max(x.high for x in segs[p.seg_start:close + 1])
        sdd = min(x.low for x in segs[p.seg_start:close + 1])
        if (abs(min(x.high for x in core) - p.zg) > 1e-9
                or abs(max(x.low for x in core) - p.zd) > 1e-9
                or abs(sgg - p.gg) > 1e-9 or abs(sdd - p.dd) > 1e-9):
            changed.add(p.idx + 1)
    assert changed == CHANGED_4V, f"四值变化中枢应为 {sorted(CHANGED_4V)}，实测 {sorted(changed)}"


def test_a2_divergence_amp_uses_range():
    eng = _eng()
    scorer = BaseScorer()
    segs = eng.segments.segments
    bars = eng.bars
    for seg in segs:
        a, b = sorted((seg.start.extreme_src, seg.end.extreme_src))
        rng = max(bars[j].high for j in range(a, b + 1)) - \
            min(bars[j].low for j in range(a, b + 1))
        if abs(rng - seg.amplitude) > 1e-9:
            m = scorer.metrics(seg, eng.macd, bars)
            assert m["price_basis"] == "range"
            assert abs(m["amplitude"] - rng) < 1e-9
            m_struct = scorer.metrics(seg, eng.macd, None)
            assert abs(m_struct["amplitude"] - seg.amplitude) < 1e-9
            return
    pytest.skip("本样本所有线段 range 与 struct 幅度一致，无判别样本")
