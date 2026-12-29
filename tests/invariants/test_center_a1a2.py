"""PR1.5-1B：A1（中枢升级/段内重建/G4）与 A2（range 价源）不变量。

发起人编号为 1 起；`seg_count = 期初3段 + 延伸吸收段`（不含封口段）。
1.4（2026-12-29）：rung 1 是样本起点边界（counted=false），
enter_seg 可跨 rung，核心+延伸必须 ⊆ 本段；7 个升级中枢不重建。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import pytest

from chanstruct.config import ChanConfig
from chanstruct.divergence import BaseScorer
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.level_chain import rung_center_problems
from chanstruct.pivot import PivotBuilder, center_level

ROOT = Path(__file__).resolve().parents[2]

UPGRADES = {4: 15, 5: 12, 7: 13, 20: 18, 23: 10, 24: 12, 26: 9,
            44: 9, 49: 11, 58: 9}
COUNTED = 35          # 10 升级 + 25 段内重建 L3
L3_COUNT, L4_COUNT = 25, 10
SUB_CENTERS = 10      # 落在升级中枢范围内、标记不计数


@lru_cache(maxsize=None)
def _eng() -> ChanEngine:
    bars = list(CsvBarFeed(str(ROOT / "_work/sh000001_1m.csv")))
    eng = ChanEngine(ChanConfig())
    eng.rebuild(bars)
    return eng


def _counted(eng):
    return [p for p in eng.pivots.pivots if p.sub_of_center is None]


def test_upgrades_stay_single_object():
    eng = _eng()
    counted = _counted(eng)
    ups = {p.idx + 1: p.seg_count for p in counted if p.level_up}
    assert ups == UPGRADES
    assert len(counted) == COUNTED
    assert sum(p.level == "L3" for p in counted) == L3_COUNT
    assert sum(p.level == "L4" for p in counted) == L4_COUNT
    assert len(eng.pivots.pivots) - len(counted) == SUB_CENTERS
    assert all(p.upgraded_from == "L3" and p.upgrade_rule == "seg_count>=9"
               for p in counted if p.level_up)
    # 统一升级只改级别/归属，id 与四值不变（P44/P49/P58 为 1B-2 的段内中枢）
    frozen = {44: (4007.19, 3997.67, 4024.94, 3938.23),
              49: (3870.27, 3863.37, 3899.96, 3838.65),
              58: (3881.93, 3873.01, 3890.72, 3816.58)}
    for cid, vals in frozen.items():
        p = next(x for x in eng.pivots.pivots if x.idx + 1 == cid)
        assert p.level == "L4" and p.sub_of_center is None
        assert (round(p.zg, 2), round(p.zd, 2), round(p.gg, 2), round(p.dd, 2)) == vals


def test_g4_zero_and_sub_of_center():
    eng = _eng()
    assert eng.cross_rung_violations == []
    counted = _counted(eng)
    for p in counted:
        if p.level_up:
            assert len(p.spans_rungs) >= 2
            continue
        assert any(r.seg_start <= p.seg_start and p.seg_end <= r.seg_end
                   for r in eng.rungs.rungs), f"P{p.idx+1} 核心+延伸未落在单一走势段"
    # sub 中枢整段落在某个升级中枢范围内
    ups = [p for p in counted if p.level_up]
    for p in eng.pivots.pivots:
        if p.sub_of_center is None:
            continue
        assert any(p.seg_start >= u.seg_start and p.seg_end <= u.seg_end for u in ups)
        assert p.idx + 1 != p.sub_of_center


def test_rung1_boundary_sample_start():
    eng = _eng()
    r1 = eng.rungs.rungs[0]
    assert r1.center_count == 0
    assert r1.boundary == "sample_start"
    assert r1.centerless_reason == "no_enter_segment"
    assert r1.boundary_overlap == {"segs": [0, 1, 2], "zg": 3879.05,
                                   "zd": 3861.54, "counted": False}
    assert all(r.to_dict()["boundary_overlap"] is None for r in eng.rungs.rungs[1:])


def test_rung_center_invariant():
    eng = _eng()
    for r in eng.rungs.rungs:
        assert (r.center_count >= 1 or r.sub_of_center is not None
                or r.boundary in ("sample_start", "tentative_tail")), f"R{r.idx} 无中枢且无豁免"
    assert rung_center_problems(eng.rungs.rungs) == []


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


def test_rung_without_center_or_boundary_is_flagged():
    """center_count=0 时：sub_of_center 或 sample_start/tentative_tail 才豁免。"""
    rungs = [SimpleNamespace(idx=1, center_count=0, sub_of_center=None, boundary="sample_start"),
             SimpleNamespace(idx=2, center_count=0, sub_of_center=None, boundary=None),
             SimpleNamespace(idx=3, center_count=0, sub_of_center=4, boundary=None),
             SimpleNamespace(idx=4, center_count=0, sub_of_center=None, boundary="tentative_tail"),
             SimpleNamespace(idx=5, center_count=1, sub_of_center=None, boundary=None)]
    assert rung_center_problems(rungs) == [2]


def test_a2_range_and_struct_fields():
    eng = _eng()
    bars = eng.bars
    segs = eng.segments.segments
    changed = set()
    for p in eng.pivots.pivots:
        ev = p.evidence
        assert ev["price_basis"] == "range"
        assert ev["g"] == ev["struct_hi"] and ev["d"] == ev["struct_lo"]
        core_hi = [max(bars[j].high for j in range(min(s.start.extreme_src, s.end.extreme_src),
                                                   max(s.start.extreme_src, s.end.extreme_src) + 1))
                   for s in segs[p.seg_start:p.seg_start + 3]]
        core_lo = [min(bars[j].low for j in range(min(s.start.extreme_src, s.end.extreme_src),
                                                  max(s.start.extreme_src, s.end.extreme_src) + 1))
                   for s in segs[p.seg_start:p.seg_start + 3]]
        assert abs(p.zg - min(core_hi)) < 1e-9
        assert abs(p.zd - max(core_lo)) < 1e-9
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
        if (abs(min(x.high for x in segs[p.seg_start:p.seg_start + 3]) - p.zg) > 1e-9
                or abs(sgg - p.gg) > 1e-9 or abs(sdd - p.dd) > 1e-9):
            changed.add(p.idx + 1)
    assert changed, "range 与 struct 至少应有一处差异，否则 A2 无判别力"


def test_a2_divergence_amp_uses_range():
    eng = _eng()
    scorer = BaseScorer()
    bars = eng.bars
    for seg in eng.segments.segments:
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
