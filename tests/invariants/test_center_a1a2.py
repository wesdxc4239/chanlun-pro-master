"""PR1.5-1B：A1（中枢升级/段内重建/G4）与 A2（range 价源）不变量。

发起人编号为 1 起；`seg_count = 期初3段 + 延伸吸收段`（不含封口段）。
1.4（2026-12-29）：rung 1 是样本起点边界（counted=false），
enter_seg 可跨 rung，核心+延伸必须 ⊆ 本段；7 个升级中枢不重建。
1B-5（2026-12-29 裁定）：P44/P49/P58 与 P20/P4/P24 是同一中枢被建两次，
删除后 L4 10→7、总账 35→32；新增 R-CORE/R-COVER/R-EXT 与 G6。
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
from chanstruct.gates import StructureGateError
from chanstruct.level_chain import (apply_center_layout, assert_no_same_level_overlap,
                                    rung_center_problems, same_level_overlaps)
from chanstruct.pivot import PivotBuilder, center_level
from chanstruct.rung_centers import assign_owned, resolve_duplicates

ROOT = Path(__file__).resolve().parents[2]

UPGRADES = {4: 15, 5: 12, 7: 13, 20: 18, 23: 10, 24: 12, 26: 9}
COUNTED = 32          # 7 升级 + 25 段内重建 L3
L3_COUNT, L4_COUNT = 25, 7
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
    # 去重保留的那一个：id 与四值不变（P20 = 4007.19/3997.67/4034.08/3980.68）
    p20 = next(x for x in eng.pivots.pivots if x.idx + 1 == 20)
    assert p20.level == "L4" and p20.sub_of_center is None
    assert (round(p20.zg, 2), round(p20.zd, 2), round(p20.gg, 2), round(p20.dd, 2)) == \
        (4007.19, 3997.67, 4034.08, 3980.68)
    assert (p20.seg_start, p20.seg_end, p20.enter_seg) == (127, 144, 126)
    # 被删对象不得再出现在账本里
    assert not [x for x in eng.pivots.pivots if x.idx + 1 in (44, 49, 58)]


def test_dedupe_events_and_owned_by():
    """R-CORE/R-COVER：删除写审计事件；L4 吸收段 owned_by 唯一且不覆盖进入段。"""
    eng = _eng()
    evs = {e["removed"]: e for e in eng.snapshot().dedupe_events}
    assert set(evs) == {"P44", "P49", "P58"}
    assert evs["P44"]["kept"] == "P20" and evs["P44"]["reason"] == "duplicate_core_shift"
    assert evs["P44"]["core_removed"] == [127, 129]
    assert evs["P44"]["core_kept"] == [128, 130]
    assert evs["P44"]["same_zg_zd"] == [4007.19, 3997.67]
    assert evs["P44"]["rule"] == "R-CORE/R-COVER"
    assert evs["P49"]["kept"] == "P4" and evs["P58"]["kept"] == "P24"
    # 审计日志里同样有事件，不得静默
    codes = [e["code"] for e in eng.audit_events]
    assert codes.count("dedupe.removed") == 3
    # owned_by 唯一，且等于该 L4 的吸收段数
    segs = eng.segments.segments
    for p in _counted(eng):
        if not p.level_up:
            continue
        close = p.evidence.get("close_seg", p.seg_end)
        owned = [i for i in range(p.seg_start, close + 1) if segs[i].owned_by == p.idx + 1]
        assert len(owned) == p.seg_count == close - p.seg_start + 1
        if p.enter_seg is not None:
            assert segs[p.enter_seg].owned_by != p.idx + 1, "进入段不得算作吸收段"
    owners = {}
    for s in segs:
        if s.owned_by is None:
            continue
        assert s.idx not in owners
        owners[s.idx] = s.owned_by


def test_g6_zero_and_sub_targets_exist():
    eng = _eng()
    assert same_level_overlaps(eng.pivots.pivots) == []
    assert eng.snapshot().same_level_overlap_violations == []
    l4 = {p.idx + 1 for p in _counted(eng) if p.level_up}
    for p in eng.pivots.pivots:
        if p.sub_of_center is not None:
            assert p.sub_of_center in l4
    for r in eng.rungs.rungs:
        if r.sub_of_center is not None:
            assert r.sub_of_center in l4
    for p in _counted(eng):
        if p.level_up:
            sp = p.spans_rungs
            assert sp == list(range(sp[0], sp[-1] + 1)), f"P{p.idx+1} spans 不连续"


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


# ---------------------------------------------------------------- 1B-5 合成用例
def _mk_pivot(idx, s0, s1, enter, zg, zd, *, level_up=False, seg_count=None,
              direction="up"):
    """合成中枢：吸附范围 = [s0, s1]（evidence.close_seg = s1，不含进入段）。"""
    return SimpleNamespace(
        idx=idx, seg_start=s0, seg_end=s1, enter_seg=enter, zg=zg, zd=zd,
        gg=zg, dd=zd, direction=direction, level="L4" if level_up else "L3",
        level_up=level_up,
        seg_count=(s1 - s0 + 1) if seg_count is None else seg_count,
        sub_of_center=None, spans_rungs=[], leave_seg=None,
        evidence={"close_seg": s1})


def _mk_rung(idx, s0, s1, direction):
    return SimpleNamespace(idx=idx, seg_start=s0, seg_end=s1, direction=direction,
                           sub_of_center=None, center_count=0, boundary=None,
                           centerless_reason=None, boundary_overlap=None,
                           evidence={}, tentative=False)


def test_synthetic_duplicate_core_shift_single_l4():
    """用例 1：seg127 包住 [3997.67, 4007.19] 的 9 段 rung → 只出 1 个 L4。"""
    rung = _mk_rung(21, 126, 134, "up")
    a = _mk_pivot(43, 126, 134, 125, 4007.19, 3997.67, level_up=True, seg_count=9)
    b = _mk_pivot(19, 127, 144, 126, 4007.19, 3997.67, level_up=True, seg_count=18)
    kept, events = resolve_duplicates([a, b], [rung])
    assert [p.idx for p in kept] == [19]
    assert events[0]["removed"] == "P44" and events[0]["kept"] == "P20"
    assert events[0]["reason"] == "duplicate_core_shift"
    assert events[0]["core_removed"] == [127, 129]
    assert events[0]["core_kept"] == [128, 130]


def test_synthetic_same_rung_double_core_single_center():
    """用例 3：同一 rung 两个候选核心（一个被另一个吞掉）→ 只出 1 个。"""
    rung = _mk_rung(9, 40, 56, "up")
    a = _mk_pivot(5, 50, 62, 49, 3800.0, 3790.0, level_up=True, seg_count=13)
    b = _mk_pivot(7, 46, 62, 45, 3800.0, 3790.0, level_up=True, seg_count=17)
    kept, events = resolve_duplicates([a, b], [rung])
    assert len(kept) == 1 and events[0]["reason"] == "duplicate_owned_range"
    assert events[0]["removed"] == "P6" and events[0]["kept"] == "P8"
    # 两个不重叠的同级 L4 都保留
    c = _mk_pivot(9, 70, 78, 69, 3810.0, 3800.0, level_up=True, seg_count=9)
    kept2, events2 = resolve_duplicates([a, b, c], [rung])
    assert len(kept2) == 2 and len(events2) == 1


def test_synthetic_l4_covers_two_rungs_zero_own_centers():
    """用例 2：L4 覆盖 2 个 rung → 被覆盖 rung 0 自有中枢、标 sub_of_center。"""
    rungs = [_mk_rung(1, 0, 10, "up"), _mk_rung(2, 11, 20, "down")]
    u = _mk_pivot(0, 2, 19, 1, 100.0, 90.0, level_up=True, seg_count=18)
    assert apply_center_layout([u], rungs) == []
    assert [r.sub_of_center for r in rungs] == [1, 1]
    for r in rungs:
        r.center_count = 0                      # 被完全覆盖：段内重建不出中枢
    assert rung_center_problems(rungs) == []


def test_synthetic_g6_same_level_overlap_fails():
    """用例 4：人为塞两个同级相交 → G6 FAIL（阻断）；边界相接不算违规。"""
    a = _mk_pivot(0, 127, 144, 126, 4007.19, 3997.67, level_up=True, seg_count=18)
    b = _mk_pivot(1, 126, 134, 125, 4007.19, 3997.67, level_up=True, seg_count=9)
    v = same_level_overlaps([a, b])
    assert len(v) == 1 and v[0]["rule"] == "G6"
    with pytest.raises(StructureGateError):
        assert_no_same_level_overlap([a, b])
    # 边界相接（a.e1 == c.s0 - 1，即 c.s0 = a.e1 + 1）允许
    c = _mk_pivot(2, 145, 160, 144, 4007.19, 3997.67, level_up=True, seg_count=16)
    assert assert_no_same_level_overlap([a, c]) == []
    # 不同级别不算 G6（L3 vs L4 允许相邻/重叠，由 sub_of_center 归属）
    d = _mk_pivot(3, 128, 140, 127, 4007.19, 3997.67, level_up=False)
    assert same_level_overlaps([a, d]) == []


def test_synthetic_owned_by_unique():
    """R-COVER：同一线段只能有一个 owner；重叠吸收即报错。"""
    segs = [SimpleNamespace(idx=i, owned_by=None) for i in range(0, 20)]
    a = _mk_pivot(0, 2, 8, 1, 100.0, 90.0, level_up=True, seg_count=7)
    b = _mk_pivot(1, 10, 15, 9, 100.0, 90.0, level_up=True, seg_count=6)
    owners = assign_owned(segs, [a, b])
    assert sorted(owners) == list(range(2, 9)) + list(range(10, 16))
    assert all(segs[i].owned_by == 1 for i in range(2, 9))
    assert all(segs[i].owned_by == 2 for i in range(10, 16))
    assert segs[1].owned_by is None and segs[9].owned_by is None
    c = _mk_pivot(2, 5, 12, 4, 100.0, 90.0, level_up=True, seg_count=8)
    with pytest.raises(StructureGateError):
        assign_owned(segs, [a, c])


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
