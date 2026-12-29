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
from chanstruct.level_chain import (apply_center_layout, assert_no_l3_l4_overlap,
                                    assert_no_ref_owned_violation, assert_no_same_level_overlap,
                                    l3_l4_overlaps, ref_owned_violations,
                                    rung_center_problems, same_level_overlaps)
from chanstruct.pivot import PivotBuilder, center_level
from chanstruct.rung_centers import apply_rung_diag, assign_owned, resolve_duplicates

ROOT = Path(__file__).resolve().parents[2]

UPGRADES = {4: 15, 5: 12, 7: 13, 20: 18, 23: 10, 24: 12, 26: 9}
COUNTED = 30          # 7 升级 + 23 段内重建 L3（P34/P46 均按 R-COVER 段级丢弃）
L3_COUNT, L4_COUNT = 23, 7
SUB_CENTERS = 0       # 1B-6 起 L3 不得落在 L4 内（G7），sub_of_center 恒为 None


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
    # 被删对象不得再出现在账本里（P34/P44/P46/P49/P58 编号空缺）
    ids = {x.idx + 1 for x in eng.pivots.pivots}
    assert not (ids & {34, 44, 46, 49, 58})
    assert all(x.sub_of_center is None for x in eng.pivots.pivots)


def test_dedupe_events_and_owned_by():
    """R-CORE/R-COVER：删除写审计事件；L4 吸收段 owned_by 唯一且不覆盖进入段。"""
    eng = _eng()
    evs = {e.get("removed") or e.get("legacy_id"): e for e in eng.snapshot().dedupe_events}
    p34 = next(e for e in eng.snapshot().dedupe_events if e.get("removed") == "P34")
    assert p34["kept"] == "P5" and p34["reason"] == "duplicate_core_shift+cross_level"
    assert p34["core_removed"] == [34, 36] and p34["core_kept"] == [35, 37]
    assert p34["same_zg_zd"] == [3838.47, 3813.33]
    assert p34["rule"] == "R-CORE/R-COVER"
    # 历史幻影 P44 仍被识别（保留 P20），不静默
    p44 = next(e for e in eng.snapshot().dedupe_events if e.get("removed") == "P44")
    assert p44["kept"] == "P20" and p44["reason"] == "duplicate_core_shift"
    # P46 被 R-COVER 段级判定丢弃，留痕
    assert any(e.get("legacy_id") == "P46" and e["event"] == "center.dropped"
               for e in eng.snapshot().dedupe_events)
    codes = [e["code"] for e in eng.audit_events]
    assert codes.count("dedupe.removed") == 2 and codes.count("center.dropped") >= 1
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


def test_g6_g7_zero_and_covered_by():
    eng = _eng()
    snap = eng.snapshot()
    assert same_level_overlaps(eng.pivots.pivots) == []
    assert snap.same_level_overlap_violations == []
    assert l3_l4_overlaps(eng.pivots.pivots, eng.segments.segments) == []
    assert snap.l3_l4_overlap_violations == []
    # P-3：同签名分组为 0
    assert snap.signature_groups == []
    l4 = {p.idx + 1 for p in _counted(eng) if p.level_up}
    segs = eng.segments.segments
    for r in eng.rungs.rungs:
        assert 0 <= len(r.covered_by) <= 2
        assert set(r.covered_by) <= l4
        for cid in r.covered_by:
            assert any(segs[i].owned_by == cid
                       for i in range(r.seg_start, r.seg_end + 1)), \
                f"R{r.idx} 的 covered_by={cid} 在本段没有任何 owned 段"
        assert r.sub_of_center is None
    for p in _counted(eng):
        if p.level_up:
            sp = p.spans_rungs
            assert sp == list(range(sp[0], sp[-1] + 1)), f"P{p.idx+1} spans 不连续"


def test_g4_zero_and_no_sub_center():
    eng = _eng()
    assert eng.cross_rung_violations == []
    counted = _counted(eng)
    for p in counted:
        if p.level_up:
            assert len(p.spans_rungs) >= 2
            continue
        assert any(r.seg_start <= p.seg_start and p.seg_end <= r.seg_end
                   for r in eng.rungs.rungs), f"P{p.idx+1} 核心+延伸未落在单一走势段"
    assert not [p for p in eng.pivots.pivots if p.sub_of_center is not None]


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
        assert (r.center_count >= 1 or r.covered_by
                or r.boundary in ("sample_start", "tentative_tail")), f"R{r.idx} 无中枢且无豁免"
    assert rung_center_problems(eng.rungs.rungs) == []
    # 覆盖 rung：0 自有中枢且 covered_by 有 1..2 个成员
    covered = [r for r in eng.rungs.rungs if r.center_count == 0 and r.covered_by]
    assert len(covered) == 12
    assert all(1 <= len(r.covered_by) <= 2 for r in covered)
    r8 = next(r for r in eng.rungs.rungs if r.idx == 8)
    assert r8.center_count == 0 and r8.covered_by == [4, 5]
    r29 = next(r for r in eng.rungs.rungs if r.idx == 29)
    assert r29.center_count == 0 and r29.covered_by == [26]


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
    """center_count=0 时：covered_by 非空或 sample_start/tentative_tail 才豁免。"""
    rungs = [SimpleNamespace(idx=1, center_count=0, covered_by=[], boundary="sample_start"),
             SimpleNamespace(idx=2, center_count=0, covered_by=[], boundary=None),
             SimpleNamespace(idx=3, center_count=0, covered_by=[4], boundary=None),
             SimpleNamespace(idx=4, center_count=0, covered_by=[], boundary="tentative_tail"),
             SimpleNamespace(idx=5, center_count=1, covered_by=[], boundary=None)]
    assert rung_center_problems(rungs) == [2]


# ---------------------------------------------------------------- 1B-6 合成用例
def _mk_pivot(idx, s0, s1, enter, zg, zd, *, level_up=False, seg_count=None,
              direction="up"):
    """合成中枢：吸收范围 = [s0, s1]（evidence.close_seg = s1，不含进入段）。"""
    return SimpleNamespace(
        idx=idx, seg_start=s0, seg_end=s1, enter_seg=enter, zg=zg, zd=zd,
        gg=zg, dd=zd, direction=direction, level="L4" if level_up else "L3",
        level_up=level_up,
        seg_count=(s1 - s0 + 1) if seg_count is None else seg_count,
        sub_of_center=None, spans_rungs=[], leave_seg=None,
        born_at=0, confirmed_at=None, tentative=False,
        evidence={"close_seg": s1})


def _mk_rung(idx, s0, s1, direction):
    return SimpleNamespace(idx=idx, seg_start=s0, seg_end=s1, direction=direction,
                           sub_of_center=None, covered_by=[], center_count=0,
                           boundary=None, centerless_reason=None, boundary_overlap=None,
                           evidence={}, tentative=False)


def test_synthetic_duplicate_core_shift_single_l4():
    """用例 1：seg128 包住 [3997.67, 4007.19] 的 9 段 rung → 只出 1 个 L4。"""
    rung = _mk_rung(21, 126, 134, "up")
    a = _mk_pivot(43, 126, 134, 125, 4007.19, 3997.67, level_up=True, seg_count=9)
    b = _mk_pivot(19, 127, 144, 126, 4007.19, 3997.67, level_up=True, seg_count=18)
    kept, events = resolve_duplicates([a, b], [rung])
    assert [p.idx for p in kept] == [19]
    assert events[0]["removed"] == "P44" and events[0]["kept"] == "P20"
    assert events[0]["reason"] == "duplicate_core_shift"


def test_synthetic_same_rung_double_core_single_center():
    """同一 rung 两个候选核心（一个被另一个吞掉）→ 只出 1 个。"""
    rung = _mk_rung(9, 40, 56, "up")
    a = _mk_pivot(5, 50, 62, 49, 3800.0, 3790.0, level_up=True, seg_count=13)
    b = _mk_pivot(7, 46, 62, 45, 3800.0, 3790.0, level_up=True, seg_count=17)
    kept, events = resolve_duplicates([a, b], [rung])
    assert len(kept) == 1 and events[0]["reason"] == "duplicate_owned_range"
    c = _mk_pivot(9, 70, 78, 69, 3810.0, 3800.0, level_up=True, seg_count=9)
    kept2, events2 = resolve_duplicates([a, b, c], [rung])
    assert len(kept2) == 2 and len(events2) == 1


def test_synthetic_p4_seven_seg_rung_split_by_two_l4():
    """P-4：7 段 rung、前 3 个起点核心同区间、左右两个 L4 切分覆盖。

    → 只保留与 rung 同向 enter 的 L4；rung covered_by=[左L4,右L4]、自有 L3=0。
    再人为塞入与 L4 相交的 L3 → G7 FAIL。
    """
    rung = _mk_rung(5, 10, 16, "up")
    # 同区间的两个候选：a 的核心首段就是 b 的进入段（P34/P44 型幻影）
    a = _mk_pivot(0, 10, 13, 9, 100.0, 90.0, level_up=True, seg_count=9,
                  direction="down")                                # enter 反向 → 该删
    left = _mk_pivot(3, 11, 13, 10, 100.0, 90.0, level_up=True, seg_count=9,
                     direction="up")                               # enter 同向 → 保留
    # 左 L4 吃掉 11-13，右 L4 吃掉 14-16
    right = _mk_pivot(4, 14, 16, 13, 200.0, 180.0, level_up=True, seg_count=9)
    segs = [SimpleNamespace(idx=i, owned_by=None) for i in range(0, 20)]
    assign_owned(segs, [left, right])
    # free 段：10（11-13 被 left 占、14-16 被 right 占）→ 不足 3 根 → 自有 L3=0
    assert [s.idx for s in segs if s.owned_by is None and 10 <= s.idx <= 16] == [10]
    diag = {5: {"center_count": 0}}
    apply_rung_diag([rung], diag, segs)
    assert rung.center_count == 0
    assert rung.covered_by == [4, 5]
    assert rung_center_problems([rung]) == []
    # 同区间两候选：与 rung 同向 enter 的 L4 才是合法对象（a 为幻影）
    kept, events = resolve_duplicates([a, left], [rung])
    assert [p.idx for p in kept] == [3]
    assert events[0]["reason"] == "duplicate_core_shift"
    # 人为塞入与 left 相交的 L3 → G7 FAIL
    bad = _mk_pivot(9, 12, 15, 11, 100.0, 90.0)
    v = l3_l4_overlaps([left, right, bad], segs)
    assert v and v[0]["rule"] == "G7"
    with pytest.raises(StructureGateError):
        assert_no_l3_l4_overlap([left, right, bad], segs)
    # 不相交的 L3 合法
    ok = _mk_pivot(9, 5, 9, 4, 100.0, 90.0)
    assert assert_no_l3_l4_overlap([left, right, ok], segs) == []


def test_synthetic_l4_covers_two_rungs_zero_own_centers():
    """L4 覆盖 2 个 rung → 被覆盖 rung 0 自有中枢、covered_by 记录。"""
    rungs = [_mk_rung(1, 0, 10, "up"), _mk_rung(2, 11, 20, "down")]
    u = _mk_pivot(0, 2, 19, 1, 100.0, 90.0, level_up=True, seg_count=18)
    segs = [SimpleNamespace(idx=i, owned_by=None) for i in range(0, 21)]
    assign_owned(segs, [u])
    assert apply_center_layout([u], rungs) == []
    apply_rung_diag(rungs, {1: {"center_count": 0}, 2: {"center_count": 0}}, segs)
    assert [r.covered_by for r in rungs] == [[1], [1]]
    assert rung_center_problems(rungs) == []


def test_synthetic_g6_same_level_overlap_fails():
    """G6：人为塞两个同级相交 → FAIL（阻断）；边界相接不算违规。"""
    a = _mk_pivot(0, 127, 144, 126, 4007.19, 3997.67, level_up=True, seg_count=18)
    b = _mk_pivot(1, 126, 134, 125, 4007.19, 3997.67, level_up=True, seg_count=9)
    v = same_level_overlaps([a, b])
    assert len(v) == 1 and v[0]["rule"] == "G6"
    with pytest.raises(StructureGateError):
        assert_no_same_level_overlap([a, b])
    c = _mk_pivot(2, 145, 160, 144, 4007.19, 3997.67, level_up=True, seg_count=16)
    assert assert_no_same_level_overlap([a, c]) == []
    # 跨级相交由 G7 管（见 test_synthetic_p4_seven_seg_rung_split_by_two_l4）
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


# ---------------------------------------------------------------- 1B-7 R-REF 合成用例
def _mk_seg(idx, high, low, direction):
    from datetime import datetime
    pt = SimpleNamespace(dt=datetime(2025, 1, 1), extreme_dt=datetime(2025, 1, 1),
                         extreme_src=idx, price=(high + low) / 2)
    return SimpleNamespace(idx=idx, high=high, low=low, direction=direction,
                           start=pt, end=pt, owned_by=None)


def test_ref_owned_p22_type_seal_is_readonly():
    """P22 型：封口段（seg153）属 P23 → 三类点照常恢复，引用只读。"""
    eng = _eng()
    p22 = next(p for p in eng.pivots.pivots if p.idx + 1 == 22)
    tp = p22.evidence["third_point"]
    assert tp["kind"] == "sell3" and tp["seg"] == 152
    assert p22.evidence["seal_seg_owner"] == {"seg": 153, "center_id": 23, "level": "L4"}
    assert p22.evidence["depart_seg_owner"] == {"seg": 153, "center_id": 23, "level": "L4"}
    # 引用不进 seg_count / GG / DD，也不写 owned_by
    segs = eng.segments.segments
    assert p22.seg_count == 4 and p22.evidence["close_seg"] == p22.seg_end == 151
    assert p22.gg == max(s.high for s in segs[148:152])
    assert p22.dd == min(s.low for s in segs[148:152])
    assert segs[152].owned_by == 23
    assert eng.snapshot().ref_owned_violations == []
    assert eng.snapshot().ref_owned_count >= 3


def test_counter_a_extension_seg_counted_breaks_g7():
    """反例 A：把第 5 段（owned）算进 seg_span → G7 FAIL。"""
    segs = [_mk_seg(i, 200.0, 190.0, "up") for i in range(0, 12)]
    for i in range(5, 12):
        segs[i].owned_by = 1
    l4 = _mk_pivot(0, 4, 10, 3, 199.0, 191.0, level_up=True, seg_count=7)
    l3 = _mk_pivot(1, 2, 5, 1, 200.0, 190.0)          # 吸收到 5 = owned 段
    v = l3_l4_overlaps([l4, l3], segs)
    assert v and v[0]["rule"] == "G7"
    with pytest.raises(StructureGateError):
        assert_no_l3_l4_overlap([l4, l3], segs)
    assert assert_no_l3_l4_overlap([l4], segs) == []


def test_counter_b_seal_back_inside_does_not_close():
    """反例 B：封口段回到区间内 → 不封口（相交即延伸，不能当离开段）。"""
    from chanstruct.rung_centers import _seal_on_departure
    cfg = ChanConfig()
    segs = [_mk_seg(i, 100.0, 90.0, "up") for i in range(0, 6)]
    segs[4] = _mk_seg(4, 96.0, 94.0, "down")           # 回到 [ZD,ZG] 内
    p = _mk_pivot(0, 0, 3, None, 100.0, 90.0)
    p.evidence = {"close_seg": None}
    out = _seal_on_departure(cfg, None, p, segs, 3, {}, 0)
    assert out is None and p.evidence.get("third_point") is None
    assert p.seg_end == 3                              # 未被吞入
    assert p.evidence.get("extension_blocked_by_rung_boundary") == {"seg": 5}


def test_counter_c_owned_extension_blocked_and_truncated():
    """反例 C：延伸途中下一条与区间重叠且 owned → 截断，记 extension_blocked_by_owner。"""
    from chanstruct.rung_centers import _seal_on_departure
    cfg = ChanConfig()
    segs = [_mk_seg(i, 100.0, 90.0, "up") for i in range(0, 6)]
    segs[4] = _mk_seg(4, 101.0, 91.0, "up")            # 与区间重叠
    segs[4].owned_by = 7
    p = _mk_pivot(0, 0, 3, None, 100.0, 90.0)
    p.evidence = {"close_seg": None}
    out = _seal_on_departure(cfg, None, p, segs, 3, {4: 7}, 0)
    assert out is None and p.seg_end == 3              # 截断在最后一条自由段
    assert p.evidence["extension_blocked_by_owner"] == {"seg": 5, "center_id": 7, "level": "L4"}
    assert p.evidence.get("third_point") is None
    assert segs[4].owned_by == 7                       # 引用段不被改写


# ---------------------------------------------------------------- 1B-8 R-TREND 合成用例
def test_rtrend_chain_ignores_enter_direction():
    """两中枢同级相邻同向分离但 enter 方向相反 → 必须成趋势（不得用 center.direction 门控）。"""
    from chanstruct.trend import decompose, trend_chain_violations
    a = _mk_pivot(0, 10, 12, 9, 100.0, 90.0, direction="up")
    b = _mk_pivot(1, 14, 16, 13, 120.0, 110.0, direction="down")   # 分离 up，enter 相反
    segs = [SimpleNamespace(start=None, end=None) for _ in range(40)]
    ts = decompose([a, b], segs, ChanConfig(), "1m")
    tr = [t for t in ts if t.kind == "trend"]
    assert len(tr) == 1 and tr[0].direction == "up" and tr[0].pivots == [0, 1]
    assert tr[0].evidence["strict_a_match"] is True
    assert tr[0].evidence["b_depart_match"] is False      # 只作诊断，不作门
    assert trend_chain_violations(ts, [a, b]) == []


def test_rtrend_overlap_is_consolidation():
    """两中枢区间重叠 → 各自盘整，不成链；链断言不报违规。"""
    from chanstruct.trend import decompose, trend_chain_violations
    a = _mk_pivot(0, 10, 12, 9, 100.0, 90.0)
    b = _mk_pivot(1, 14, 16, 13, 105.0, 95.0)             # 与 a 重叠
    segs = [SimpleNamespace(start=None, end=None) for _ in range(40)]
    ts = decompose([a, b], segs, ChanConfig(), "1m")
    assert all(t.kind == "consolidation" for t in ts) and len(ts) == 2
    assert trend_chain_violations(ts, [a, b]) == []


def test_rtrend_l4_between_l3_blocks_chain():
    """L4 夹在两个 L3 之间 → L3 不得跨 L4 成链（级别隔离）。"""
    from chanstruct.trend import decompose, trend_chain_violations
    a = _mk_pivot(0, 10, 12, 9, 100.0, 90.0, direction="up")
    big = _mk_pivot(1, 14, 24, 13, 130.0, 95.0, level_up=True, seg_count=11,
                    direction="up")
    c = _mk_pivot(2, 26, 28, 25, 160.0, 150.0, direction="up")
    segs = [SimpleNamespace(start=None, end=None) for _ in range(40)]
    ts = decompose([a, big, c], segs, ChanConfig(), "1m")
    assert [t.kind for t in ts] == ["consolidation", "consolidation",
                                    "consolidation"], [t.to_dict() for t in ts]
    assert {t.level for t in ts} == {"L3", "L4"}
    assert trend_chain_violations(ts, [a, big, c]) == []


def test_rtrend_engine_counts_and_chain_gate():
    """真实样本：trend_chain_violations=0，L3/L4 分开成链，盘整/趋势/无 三类计数。"""
    eng = _eng()
    snap = eng.snapshot()
    assert snap.trend_chain_violations == []
    lv = {t["level"] for t in snap.trends}
    assert lv == {"L3", "L4"}
    assert all(len(v) >= 1 for v in snap.trends_by_level.values())
    trends = [t for t in snap.trends if t["kind"] == "trend"]
    assert len(trends) == 10 and all(len(t["pivots"]) >= 2 for t in trends)
    cons = [t for t in snap.trends if t["kind"] == "consolidation"]
    assert len(cons) == 9 and all(len(t["pivots"]) == 1 for t in cons)
    # 每个中枢恰属一条链，无「无中枢」遗漏
    assert sum(len(t["pivots"]) for t in snap.trends) == len(snap.pivots) == 30
    # 旧口径（enter 方向）会拒掉的 12 对中有成链的
    assert snap.trend_reject_stats.get("direction_legacy", 0) >= 1
    assert all(t["direction"] in ("up", "down") for t in trends)


# ---------------------------------------------------------------- 1B-9 R-TURN 合成用例
def test_rturn_turn_center_belongs_to_prev_chain():
    """① sep(c1,c2)=up、sep(c2,c3)=down → [c1,c2] up 趋势 + c3 盘整。"""
    from chanstruct.trend import assert_chain_gate, decompose
    c1 = _mk_pivot(0, 10, 12, 9, 100.0, 90.0)
    c2 = _mk_pivot(1, 14, 16, 13, 120.0, 110.0)
    c3 = _mk_pivot(2, 18, 20, 17, 100.0, 90.0)          # 回到 c1 区间（down 分离）
    segs = [SimpleNamespace(start=None, end=None) for _ in range(40)]
    ts = decompose([c1, c2, c3], segs, ChanConfig(), "1m")
    assert [(t.kind, t.direction, t.pivots) for t in ts] == \
        [("trend", "up", [0, 1]), ("consolidation", "down", [2])]
    assert ts[0].evidence["closed_by_turn"] is True
    gate = assert_chain_gate(ts, [c1, c2, c3])
    assert gate["violations"] == []
    assert gate["membership"]["membership_conflicts"] == 0
    turn = gate["turns"][0]
    assert turn["turn_center"] == "P2" and turn["kept_by"] == "prev"
    assert turn["prev_chain"]["len"] == 2 and turn["was_conflict"] is True


def test_rturn_next_chain_after_turn_forms_own_trend():
    """② 再加 sep(c3,c4)=down → [c3,c4] 独立 down 趋势，不共用 c2。"""
    from chanstruct.trend import decompose
    c1 = _mk_pivot(0, 10, 12, 9, 100.0, 90.0)
    c2 = _mk_pivot(1, 14, 16, 13, 120.0, 110.0)
    c3 = _mk_pivot(2, 18, 20, 17, 100.0, 90.0)
    c4 = _mk_pivot(3, 22, 24, 21, 80.0, 70.0)
    segs = [SimpleNamespace(start=None, end=None) for _ in range(40)]
    ts = decompose([c1, c2, c3, c4], segs, ChanConfig(), "1m")
    assert [(t.kind, t.direction, t.pivots) for t in ts] == \
        [("trend", "up", [0, 1]), ("trend", "down", [2, 3])]
    flat = [p for t in ts for p in t.pivots]
    assert len(flat) == len(set(flat)) == 4          # 成员互斥


def test_rturn_overlap_splits_chains():
    """③ up / overlap / down → 两条不相交链，中间重叠对不成链。"""
    from chanstruct.trend import decompose
    c1 = _mk_pivot(0, 10, 12, 9, 100.0, 90.0)
    c2 = _mk_pivot(1, 14, 16, 13, 120.0, 110.0)
    c3 = _mk_pivot(2, 18, 20, 17, 115.0, 105.0)         # 与 c2 重叠
    c4 = _mk_pivot(3, 22, 24, 21, 80.0, 70.0)
    segs = [SimpleNamespace(start=None, end=None) for _ in range(40)]
    ts = decompose([c1, c2, c3, c4], segs, ChanConfig(), "1m")
    assert [(t.kind, t.direction, t.pivots) for t in ts] == \
        [("trend", "up", [0, 1]), ("trend", "down", [2, 3])]


def test_rturn_duplicate_membership_breaks_g9():
    """④ 人为把 c2 塞进两条链 → G9 FAIL（成员互斥）。"""
    from chanstruct.trend import chain_membership, chain_gate_violations
    from chanstruct.types import Trend
    c1 = _mk_pivot(0, 10, 12, 9, 100.0, 90.0)
    c2 = _mk_pivot(1, 14, 16, 13, 120.0, 110.0)
    c3 = _mk_pivot(2, 18, 20, 17, 100.0, 90.0)
    t1 = Trend(idx=0, kind="trend", direction="up", level="L3", pivots=[0, 1])
    t2 = Trend(idx=1, kind="trend", direction="down", level="L3", pivots=[1, 2])
    mem = chain_membership([t1, t2], [c1, c2, c3])
    v = chain_gate_violations([t1, t2], [c1, c2, c3], mem)
    assert mem["membership_conflicts"] == 1
    assert any(x["reason"] == "同一中枢属于多条链" for x in v)
    with pytest.raises(StructureGateError):
        from chanstruct.trend import assert_chain_gate
        assert_chain_gate([t1, t2], [c1, c2, c3])


def test_rturn_engine_chain_gate():
    """真实样本：G9=0、成员互斥、19 条链、P28 为转折末中枢且 closed_by_turn。"""
    eng = _eng()
    snap = eng.snapshot()
    assert snap.chain_membership_violations == []
    assert snap.chain_membership["membership_conflicts"] == 0
    assert snap.chain_membership["missing"] == []
    assert len(snap.trends) == 19
    assert sum(1 for t in snap.trends if t["kind"] == "trend") == 10
    assert sum(1 for t in snap.trends if t["kind"] == "consolidation") == 9
    turns = {t["turn_center"]: t for t in snap.chain_turns}
    assert "P28" in turns
    assert turns["P28"]["prev_chain"]["dir"] == "up" and turns["P28"]["prev_chain"]["len"] == 2
    assert turns["P28"]["next_chain_kind"] == "consolidation"
    assert turns["P28"]["kept_by"] == "prev"
    for t in snap.trends:
        assert len(t["pivots"]) == len(set(t["pivots"]))
