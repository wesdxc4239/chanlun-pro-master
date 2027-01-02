"""S1-R2 信号层验收（9 条）：方向 / 锚点 / 确认位 / 游标 / 失效严格 /
一枢一点去重 / L4 端点与回抽重入 / 二类点父失效 / 页面 JS 与 Python 对拍。

裁定要点（2026-12-29）：
- 上行趋势顶背驰 → S1（一卖）、下行底背驰 → B1（一买），禁止反号；
- 一类点锚点 = c 段 `e/ep`（8886 @ 4016.39），`confirmed_at` = 源段 c1（8911）；
- 失效严格越过锚点价（high > 4016.39）→ 8931 @ 4016.70；
- 三类点锚点按级别取端点：L3 线段、L4 rung；L4 回抽重入即剔除。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.signals2 import (_resolve, assert_direction,
                                 assert_third_level_anchor, second_class)

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "_work/sh000001_1m.csv"


@pytest.fixture(scope="module")
def snap():
    return ChanEngine(ChanConfig()).rebuild(list(CsvBarFeed(str(CSV))))


@pytest.fixture(scope="module")
def bars():
    return list(CsvBarFeed(str(CSV)))


def _first(snap):
    first = [s for s in snap.signals if s["class"] == 1]
    assert len(first) == 1
    return first[0]


# ---------------------------------------------------------------- 1. 方向（G21）
def test_direction_top_divergence_is_sell1(snap):
    """上行趋势顶背驰只能出 S1；下行底背驰只能出 B1（禁止反号）。"""
    s = _first(snap)
    assert s["kind"] == "sell1"
    assert s["direction"] == "down"
    assert s["source"]["divergence"]["trend_direction"] == "up"
    f = snap.signals_report["funnel"]
    assert f["buy_born_on_up_trend"] == 0
    assert f["sell_born_on_down_trend"] == 0
    assert f["g21"] == 0
    # 反例：把 sell1 说成生于上行趋势的 buy1 → G21 必须抛错
    bad = {"kind": "buy1", "class": 1, "bar": 8886,
           "source": {"divergence": {"trend_direction": "up"}}}
    with pytest.raises(ValueError):
        assert_direction([bad])
    flipped = {"kind": "sell1", "class": 1, "bar": 8886,
               "source": {"divergence": {"trend_direction": "down"}}}
    with pytest.raises(ValueError):
        assert_direction([flipped])


# ---------------------------------------------------------------- 2. 锚点
def test_anchor_is_c_segment_end(snap, bars):
    """锚点必须是 c 段 e/ep（8886 @ 4016.39），不是 s/sp（8623 / 3983.00）。"""
    s = _first(snap)
    seg = snap.segments[s["source"]["seg"]]
    assert s["bar"] == seg["end"]["extreme_src"] == 8886
    assert seg["start"]["extreme_src"] == 8623
    assert s["price"] == round(float(seg["end"]["price"]), 2) == 4016.39
    assert abs(s["price"] - float(seg["start"]["price"])) > 1.0
    assert abs(bars[s["bar"]].high - float(seg["end"]["price"])) < 1e-6
    # 反例：锚点写成 s/sp → 与端点价不符
    assert s["price"] != round(float(seg["start"]["price"]), 2)


# ---------------------------------------------------------------- 3. 确认位
def test_confirmed_at_is_source_seg_c1(snap):
    """confirmed_at = 源段 c1（8911），不是 e+1（8887）。"""
    s = _first(snap)
    seg = snap.segments[s["source"]["seg"]]
    assert seg["confirmed_at"] == 8911
    assert s["confirmed_at"] == seg["confirmed_at"] == s["source"]["confirmed_at"]
    assert s["confirmed_at"] != s["bar"] + 1
    assert s["position_bar"] == s["born_at"] == 8886
    assert s["struct_verdict_bar"] == 8886          # 结构成立 bar = c.e
    assert s["terminal_bar"] == 8931                # 状态机终态 bar
    assert s["born_at"] <= s["confirmed_at"] <= s["terminal_bar"]
    assert s["terminal_bar"] == s["invalidated_at"] == 8931


# ---------------------------------------------------------------- 4. 游标
def _sig_state_at(x, cursor):
    """与页面 `sigStateAt` 同语义（此处走 demo 的 Python 实现，避免另写一份）。"""
    sys.path.insert(0, str(ROOT / "demo"))
    try:
        from build_demo import sig_state_at  # noqa: PLC0415
    finally:
        sys.path.pop(0)
    return sig_state_at(x, cursor)


def test_cursor_state_semantics(snap):
    """游标：<born 不可见、[born,confirmed) CANDIDATE、[confirmed,verdict) CONFIRMED、>=verdict 终态。"""
    s = _first(snap)
    assert _sig_state_at(s, 8885) is None
    assert _sig_state_at(s, 8886) == "CANDIDATE"
    assert _sig_state_at(s, 8900) == "CANDIDATE"
    assert _sig_state_at(s, 8910) == "CANDIDATE"
    assert _sig_state_at(s, 8911) == "CONFIRMED"
    assert _sig_state_at(s, 8930) == "CONFIRMED"
    assert _sig_state_at(s, 8931) == "INVALIDATED"
    assert _sig_state_at(s, 15930) == "INVALIDATED"
    # 三类点：confirmed_at = 回抽段 c1，确认前只能是 CANDIDATE
    for x in (y for y in snap.signals if y["class"] == 3):
        if x["state"] == "PENDING":
            assert x["confirmed_at"] is None and x["terminal_bar"] is None
            assert x["source"]["confirmed_at"] is None
            continue
        if x["state"] == "INVALIDATED" and x["confirmed_at"] is None:
            # 2027-01-02 裁定「未确认即失效」：确认前回中枢，不含确认位；
            # 失效前游标一律 PENDING（不产生信号），失效后为终态。
            assert x["invalidated_at"] == x["terminal_bar"]
            assert x["terminal_bar"] >= x["born_at"]
            assert _sig_state_at(x, x["born_at"]) == "PENDING"
            assert _sig_state_at(x, x["terminal_bar"] - 1) == "PENDING"
            assert _sig_state_at(x, x["terminal_bar"]) == "INVALIDATED"
            continue
        assert x["confirmed_at"] == x["source"]["confirmed_at"] >= x["born_at"]
        assert _sig_state_at(x, x["confirmed_at"] - 1) in ("CANDIDATE", None)
        assert _sig_state_at(x, x["confirmed_at"]) == "CONFIRMED"


# ---------------------------------------------------------------- 5. 失效严格 >
def test_invalidation_requires_strict_break(snap, bars):
    """失效必须严格越界：high == anchor（8886 高 4016.39）不算失效，8931 才失效。"""
    s = _first(snap)
    price = float(snap.segments[s["source"]["seg"]]["end"]["price"])
    assert bars[8886].high <= price + 1e-9
    assert abs(bars[8886].high - price) < 1e-6
    assert s["invalidated_at"] == 8931
    assert bars[8931].high > price
    # 反例（合成）：高 == 失效价不触发；高 > 失效价触发
    flat = [NS(open=10, high=10.0, low=9.9, close=10.0) for _ in range(8)]
    flat[3] = NS(open=10, high=10.5, low=9.8, close=10.2)      # 恰好等于失效价
    st = _resolve(flat, 0, 1, False, 10.5)
    assert st["state"] == "CONFIRMED" and st["invalidated_at"] is None
    flat[3] = NS(open=10, high=10.51, low=9.8, close=10.2)     # 严格越过
    st2 = _resolve(flat, 0, 1, False, 10.5)
    assert st2["state"] == "INVALIDATED" and st2["invalidated_at"] == 3


# ---------------------------------------------------------------- 6. 一枢一点
def test_one_third_per_pivot(snap):
    """去重键 = pivot_id：19 条 ↔ 19 个中枢，每中枢 ≤1，且 ≤ 有封口中枢数（24）。"""
    rep = snap.signals_report
    third = [x for x in snap.signals if x["class"] == 3]
    pids = [x["source"]["pivot_id"] for x in third]
    assert len(third) == 19
    assert len(pids) == len(set(pids))
    assert rep["funnel"]["pivots_with_seal"] == 24
    assert len(third) <= rep["funnel"]["pivots_with_seal"]
    assert rep["funnel"]["duplicate_third"] == 0
    assert rep["funnel"]["g20"] == 0
    assert rep["third_point_rejects"]  # 5 条剔除有台账
    # 反例：同一 pivot 两条 → G20 抛错
    one = {"kind": "buy3", "level": "L3", "bar": 10,
           "source": {"pivot_id": 7, "anchor_is_level_end": True}}
    dup = {"kind": "sell3", "level": "L3", "bar": 42,
           "source": {"pivot_id": 7, "anchor_is_level_end": True}}
    with pytest.raises(ValueError):
        assert_third_level_anchor([one, dup], 24)
    # 反例：混用级别端点 → anchor_not_level_end
    mixed = {"kind": "sell3", "level": "L4", "bar": 11,
             "source": {"pivot_id": 8, "anchor_is_level_end": False}}
    with pytest.raises(ValueError):
        assert_third_level_anchor([mixed], 24)


# ---------------------------------------------------------------- 7. L4 端点与重入
def test_l4_anchor_rung_and_pullback_reentry(snap):
    """L4 三类点锚点必须落在 rung 端点；回抽重入中枢的 5 条剔除，P7 的 4995 不得出现。"""
    rungs = {r["idx"]: r for r in snap.rungs}
    third = [x for x in snap.signals if x["class"] == 3]
    l4 = {x["source"]["pivot"]: x for x in third if x["level"] == "L4"}
    assert set(l4) == {4, 23}
    p4, p23 = l4[4], l4[23]
    assert (p4["bar"], p4["price"]) == (4531, 3866.11)
    assert (p23["bar"], p23["price"]) == (13714, 3890.72)
    assert p4["source"]["pullback_rung"] == 9 and p4["source"]["depart_rung"] == 8
    assert p23["source"]["pullback_rung"] == 27 and p23["source"]["depart_rung"] == 26
    for x in (p4, p23):
        assert x["source"]["anchor_level"] == "rung"
        assert x["source"]["anchor_is_level_end"] is True
        r = rungs[x["source"]["pullback_rung"]]
        ends = {r["start"]["extreme_src"], r["end"]["extreme_src"]}
        assert x["bar"] in ends                       # 锚点确实是 rung 端点
    assert p4["source"]["marginal"] is True and abs(p4["source"]["gap"] - 1.07) < 0.01
    assert p23["source"]["marginal"] is False
    # 回抽重入 → 剔除（不进账本）
    rejects = {r["pivot"]: r for r in snap.signals_report["third_point_rejects"]}
    assert set(rejects) == {5, 7, 20, 24, 26}
    assert all(r["reason"] == "pullback_reentered" for r in rejects.values())
    assert not any(x["price"] == 3855.04 for x in snap.signals)   # P7 旧锚点不得出现
    assert not any(x["source"]["pivot"] == 7 for x in third)


# ---------------------------------------------------------------- 8. 二类点父失效
def test_second_class_requires_live_parent(snap, bars):
    """父 S1 已在 8931 失效 → 二类点 0 条（不用 ATR 解释）；ATR 门已删除。"""
    s = _first(snap)
    assert s["state"] == "INVALIDATED"
    assert second_class(s, bars) is None
    assert [x for x in snap.signals if x["class"] == 2] == []
    # 反例（合成）：父仍 CONFIRMED 时，gap 很小也必须出二类点（无 ATR 门）
    lump = [NS(open=100.0, high=100.4, low=100.0, close=100.2),
            NS(open=100.2, high=100.8, low=100.2, close=100.6),
            NS(open=100.6, high=101.2, low=100.6, close=101.0),
            NS(open=101.0, high=101.0, low=100.3, close=100.5),
            NS(open=100.5, high=100.5, low=100.05, close=100.2),
            NS(open=100.2, high=100.7, low=100.4, close=100.6)]
    parent = {"kind": "buy1", "class": 1, "level": "L3", "direction": "up",
              "price": 100.0, "bar": 0, "position_bar": 0, "born_at": 0,
              "struct_verdict_bar": 0, "terminal_bar": 5,
              "confirmed_at": 0, "state": "CONFIRMED",
              "source": {"confirmed_at": 0}}
    s2 = second_class(parent, lump)
    assert s2 is not None and s2["class"] == 2
    assert s2["diagnostic_only"] is True
    assert s2["price"] == 100.05 and abs(s2["gap"]["value"] - 0.05) < 1e-9
    assert "need" not in s2["gap"]


# ---------------------------------------------------------------- 9. G19 两条断言
def test_g19_split_two_assertions(snap):
    """G19 拆分：a) position==born==struct_verdict_bar；b) confirmed==源段c1 且 <=terminal_bar。"""
    from chanstruct.signals2 import assert_four_fields

    out = assert_four_fields(snap.signals)
    assert out == {"g19a": [], "g19b": []}
    s = _first(snap)
    assert s["struct_verdict_bar"] == 8886 and s["terminal_bar"] == 8931
    # 反例 a：struct_verdict_bar 与 born_at 不一致
    with pytest.raises(ValueError):
        assert_four_fields([dict(s, struct_verdict_bar=s["born_at"] + 1)])
    # 反例 b：terminal_bar 早于 confirmed_at
    with pytest.raises(ValueError):
        assert_four_fields([dict(s, terminal_bar=s["confirmed_at"] - 1)])
    # 反例 b：confirmed_at 与源段 c1 不一致
    with pytest.raises(ValueError):
        assert_four_fields([dict(s, confirmed_at=s["confirmed_at"] + 1)])


# ---------------------------------------------------------------- 10. 页面 JS 对拍
def test_page_js_matches_python(snap):
    """页面 `sigStateAt`（独立 JS 实现）与 Python 逐游标对拍，防止前端短路。"""
    if shutil.which("node") is None:
        pytest.skip("node 不可用")
    tpl = (ROOT / "demo" / "template.html").read_text(encoding="utf-8")
    m = re.search(r"function sigStateAt\(x,c\)\{[\s\S]*?\n\}", tpl)
    assert m, "模板里找不到 sigStateAt"
    js_fn = m.group(0)
    sigs = [{"born_at": x["born_at"], "confirmed_at": x.get("confirmed_at"),
             "invalidated_at": x.get("invalidated_at"),
             "expired_at": x.get("expired_at"), "state": x["state"]} for x in snap.signals]
    cursors = [8885, 8886, 8900, 8911, 8930, 8931, 14320, 15930, 3500]
    script = (js_fn + "\nconst SIG=" + json.dumps(sigs) +
              ";\nconst C=" + json.dumps(cursors) +
              ";\nconsole.log(JSON.stringify(C.map(c=>SIG.map(x=>sigStateAt(x,c)))));")
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                     encoding="utf-8") as fh:
        fh.write(script)
        path = fh.name
    try:
        out = subprocess.run(["node", path], capture_output=True, text=True,
                             check=True).stdout
    finally:
        Path(path).unlink(missing_ok=True)
    got = json.loads(out)
    want = [[_sig_state_at(x, c) for x in snap.signals] for c in cursors]
    assert got == want
    # 本样本关键点再钉一次
    i = next(k for k, x in enumerate(snap.signals) if x["class"] == 1)
    assert got[cursors.index(8900)][i] == "CANDIDATE"
    assert got[cursors.index(8911)][i] == "CONFIRMED"
    assert got[cursors.index(8930)][i] == "CONFIRMED"
    assert got[cursors.index(8931)][i] == "INVALIDATED"


# ================================================================ A4b-②：PAN tier=4
def _pan_div(up=True, born=100, confirmed=104, zg=110.0, zd=100.0):
    """合成一条已被判定的 PAN 背驰记录（结构门全过）。"""
    return {
        "kind": "PAN", "role": "watch", "tier": 4, "level": "L3",
        "state": "CONFIRMED", "direction": "up" if up else "down",
        "chain": 99, "b": 7, "a": 6, "b_seg": 0, "b_window": [born - 3, born],
        "b_bars": [born - 3, born], "pivots": [1], "pivot_ids": [0],
        "cur_metrics": {"hi": 112.0 if up else 98.0, "lo": 99.0, "amp": 13.0},
        "ref_metrics": {"hi": 111.0, "lo": 100.0, "amp": 11.0},
        "macd_params": (12, 26, 9), "valid_bars": 240, "emits_signal": False,
        "center": {"C": 1, "zg": zg, "zd": zd, "e1": born - 5, "s1": born - 20},
        "position_bar": born, "force": {"ratios": {"r_amp": 0.5, "r_slope": 0.4,
                                                   "r_area": 0.3, "r_dif": 0.6,
                                                   "r_dea": 0.5}},
    }


def _bars_for(n=400, base=100.0, spike=None):
    out = []
    for i in range(n):
        px = base if spike is None or i != spike else 112.0
        out.append(NS(open=px, high=px + 0.5, low=px - 0.5, close=px))
    return out


def test_pan_never_first_class():
    """PAN 永不产生一类点：first_class 对 PAN 记录返回 None。"""
    from chanstruct.signals2 import first_class

    seg = NS(direction="up", confirmed_at=104,
             start=NS(extreme_src=97, price=99.0), end=NS(extreme_src=100, price=112.0))
    assert first_class(_pan_div(up=True), [seg], _bars_for()) is None


def test_pan_watch_tier4_four_fields():
    """PAN 入账：tier=4 / role=watch / emits_signal=False，四字段恒等。"""
    from chanstruct.signals2 import pan_watch

    seg = NS(direction="up", confirmed_at=104,
             start=NS(extreme_src=97, price=99.0), end=NS(extreme_src=100, price=112.0))
    piv = [NS(level="L3", seg_start=0, seg_end=6)]
    r = pan_watch(_pan_div(up=True), piv, [seg], _bars_for())
    assert r is not None
    assert r["tier"] == 4 and r["role"] == "watch" and r["class"] == 4
    assert r["kind"] == "pan_watch" and r["emits_signal"] is False
    assert r["position_bar"] == r["born_at"] == r["struct_verdict_bar"] == 100
    assert r["confirmed_at"] == 104
    assert r["born_at"] <= r["confirmed_at"] <= r["terminal_bar"]
    assert r["price"] == 112.0
    assert r["pan_branch_status"] == "UNVERIFIED" and r["pan_branch_verified"] is False


def test_pan_invalidate_requires_both_bounds():
    """勘误版：失效需同一根 K 同时 low<zg 且 high>zd。
    low==zg 不失效；high==zd 不失效；low<zg 且 high>zd 才失效（严格比较）。"""
    from chanstruct.signals2 import pan_watch

    seg = NS(direction="up", confirmed_at=104,
             start=NS(extreme_src=97, price=99.0), end=NS(extreme_src=100, price=112.0))
    piv = [NS(level="L3", seg_start=0, seg_end=6)]
    bars = _bars_for(base=120.0)                    # 远离中枢（zg=110, zd=100）
    # (a) low == zg：擦碰下沿，不算进入内部
    bars[120] = NS(open=110.5, high=111.0, low=110.0, close=110.6)
    r = pan_watch(_pan_div(up=True), piv, [seg], bars)
    assert r["state"] == "CONFIRMED" and r["invalidated_at"] is None
    # (b) high == zd：擦碰上沿，也不算
    bars[120] = NS(open=100.4, high=100.0, low=99.5, close=99.8)
    r2 = pan_watch(_pan_div(up=True), piv, [seg], bars)
    assert r2["state"] == "CONFIRMED" and r2["invalidated_at"] is None
    # (c) 整根 K 落在中枢下方（跳空）：low<zg 但 high 未过 zd → 仍未「进入内部」
    bars[120] = NS(open=99.0, high=99.0, low=98.5, close=98.8)
    r3 = pan_watch(_pan_div(up=True), piv, [seg], bars)
    assert r3["state"] == "CONFIRMED" and r3["invalidated_at"] is None
    # (d) 同一根 K 同时越出上下沿 → INVALIDATED
    bars[120] = NS(open=105.0, high=111.0, low=99.5, close=104.0)
    r4 = pan_watch(_pan_div(up=True), piv, [seg], bars)
    assert r4["state"] == "INVALIDATED" and r4["invalidated_at"] == 120
    assert r4["terminal_bar"] == 120


def test_pan_valid_bars_expiry():
    """valid_bars=240 或下一同级中枢：窗口到点未回中枢 → CONFIRMED 且 terminal=窗末。"""
    from chanstruct.signals2 import pan_watch

    seg = NS(direction="up", confirmed_at=104,
             start=NS(extreme_src=97, price=99.0), end=NS(extreme_src=100, price=112.0))
    bars = _bars_for(800, base=120.0)
    piv = [NS(level="L3", seg_start=0, seg_end=6)]
    r = pan_watch(_pan_div(up=True), piv, [seg], bars)
    assert r["terminal_bar"] == 104 + 240
    seg2 = NS(direction="up", confirmed_at=104,
              start=NS(extreme_src=195, price=120.0), end=NS(extreme_src=200, price=121.0))
    piv2 = [NS(level="L3", seg_start=0, seg_end=0), NS(level="L3", seg_start=1, seg_end=1)]
    r2 = pan_watch(_pan_div(up=True), piv2, [seg, seg2], bars)
    assert r2["terminal_bar"] == 195 - 1


def test_pan_dedupe_key_and_g22(snap):
    """去重键 (level,PAN,b锚点)；G22 对全样本双向对账（PAN=0 的情形）。"""
    from chanstruct.signals2 import assert_pan_ledger, dedupe_pan, pan_watch

    bars = _bars_for()
    seg = NS(direction="up", confirmed_at=104,
             start=NS(extreme_src=97, price=99.0), end=NS(extreme_src=100, price=112.0))
    piv = [NS(level="L3", seg_start=0, seg_end=6)]
    a = pan_watch(_pan_div(up=True), piv, [seg], bars)
    b = pan_watch(_pan_div(up=True), piv, [seg], bars)
    dd = dedupe_pan([a, b])
    assert len(dd["signals"]) == 1 and len(dd["duplicate_pan"]) == 1

    rep = snap.divergence_report
    assert snap.signals_report["counts"]["c4"] == 0
    assert rep["funnel"]["accepted_pan"] == 0
    pan_rej = [r for r in rep["rejects"]
               if (r.get("kind") or (r.get("c_anchor") or {}).get("kind")) == "PAN"]
    assert len(pan_rej) == rep["funnel"]["pan_types"]
    assert set(r["reason"] for r in pan_rej) <= {
        "no_center", "still_in_center", "no_new_extreme", "not_in_chain",
        "force_fail_gate", "macd_undefined", "no_departure_window"}
    assert assert_pan_ledger(snap.signals, [], rep["funnel"], rep["rejects"]) == []


def test_g22_rejects_pan_leak():
    """G22 反例：tier=4 若带 class=1 / emits_signal=True / 一类点源为 PAN → 抛错。"""
    from chanstruct.signals2 import assert_pan_ledger

    base = {"kind": "pan_watch", "class": 4, "tier": 4, "bar": 100,
            "position_bar": 100, "born_at": 100, "struct_verdict_bar": 100,
            "confirmed_at": 104, "terminal_bar": 300, "emits_signal": False,
            "pan_branch_status": "UNVERIFIED", "pan_branch_verified": False,
            "level": "L3", "source": {"confirmed_at": 104}}
    assert assert_pan_ledger([base], [{}], {"pan_types": 1, "accepted_pan": 1,
                                            "pan_by_reason": {}}, []) == []
    with pytest.raises(ValueError):
        assert_pan_ledger([dict(base, **{"class": 1})], [{}], {}, [])
    with pytest.raises(ValueError):
        assert_pan_ledger([dict(base, emits_signal=True)], [{}], {}, [])
    leak = dict(base, **{"class": 1, "kind": "buy1",
                         "source": {"confirmed_at": 104,
                                    "divergence": {"kind": "PAN"}}})
    with pytest.raises(ValueError):
        assert_pan_ledger([leak], [{}], {}, [])


# ---------------------------------------------------------------- G24（A5 裁定）
# 改动前基线（d2e1712，A5 落地前）：19 条三类点终态 (state, terminal_bar) 冻结如下，
# 用于证明「三类点终态与 terminal_bar 零 diff」。
THIRD_TERMINAL_FROZEN = {
    4: ("INVALIDATED", 4970), 6: ("CONFIRMED", 5053), 11: ("INVALIDATED", 6751),
    15: ("CONFIRMED", 9482), 16: ("INVALIDATED", 9003), 21: ("CONFIRMED", 12740),
    22: ("CONFIRMED", 12740), 23: ("CONFIRMED", 14226), 28: ("PENDING", None),
    30: ("INVALIDATED", 1208), 31: ("CONFIRMED", 2148), 33: ("CONFIRMED", 2970),
    35: ("INVALIDATED", 5760), 36: ("CONFIRMED", 6270), 37: ("INVALIDATED", 6841),
    38: ("INVALIDATED", 7264), 39: ("INVALIDATED", 7735), 40: ("INVALIDATED", 9003),
    47: ("INVALIDATED", 16311),
}


def test_g24_third_points_terminal_zero_diff(snap):
    """G24：19 条三类点终态 + terminal_bar 冻结（2026-12-31 确认位修正后重定）。

    本次仅确认时点后移（`confirmed_at := max(源段 c1, 封口段所在走势段 confirmed_at)`），
    terminal 随观察窗起点后移而顺延：P6 4686→5053、P15 8494→9482、P21 12387→12740、
    P22 12601→12740、P31 1973→2148、P33 2813→2970、P36 6246→6270、P37 6133→6841、
    P40 7880→9003；其余 10 条不动。
    发起人裁定（2026-12-31）：P47/P28 的回抽走势段仍未确认 → `confirmed_at=None`、
    `state=PENDING`、不并入 CONFIRMED，成员仍占 19 条。
    发起人裁定（2027-01-02，PENDING 到期重判）：确认前回中枢即失效——
    P47 在 16311 根 `low=3862.87 <= ZD=3863.31` → `INVALIDATED@16311`、`confirmed_at=None`
    （原因「未确认即失效」）；P28 确认前无 `high >= ZG` → 仍 `PENDING`。
    分布由 INV 9 / CONF 8 / PENDING 2 变为 INV 10 / CONF 8 / PENDING 1（仍 19 条）。
    """
    rows = {x["source"]["pivot_id"]: (x["state"], x["terminal_bar"])
            for x in snap.signals if x["class"] == 3}
    assert len(rows) == 19
    assert rows == THIRD_TERMINAL_FROZEN
    assert sum(1 for st, _ in rows.values() if st == "INVALIDATED") == 10
    assert sum(1 for st, _ in rows.values() if st == "CONFIRMED") == 8
    assert sum(1 for st, _ in rows.values() if st == "PENDING") == 1
    assert snap.signals_report["funnel"]["g24"] == 0


def test_g24_static_scan_and_strict_recompute(snap, bars):
    """G24：AST 扫描失效判定不读 ATR/tolerance；终态须由 ε=0 严格式复算一致。"""
    from chanstruct.signals2 import assert_strict_invalidation

    # 正例：全样本 20 条信号（含 19 条三类点）复算一致
    assert assert_strict_invalidation(snap.signals, bars) == []

    # 反例①：失效判据读了 atr → 必须抛错
    src = ("def _resolve(bars, confirmed_at):\n"
           "    return bars[confirmed_at].low < bars[confirmed_at].atr14\n\n"
           "def third_class(pivots, segs, bars, rungs=()):\n"
           "    return []\n\n"
           "def pan_watch(div, pivots, segs, bars):\n"
           "    return None\n")
    tmp = tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8")
    tmp.write(src)
    tmp.close()
    try:
        with pytest.raises(ValueError):
            assert_strict_invalidation([], None, source_path=tmp.name)
    finally:
        Path(tmp.name).unlink()

    # 反例②：把终态 bar 改掉 → 复算不符，必须抛错
    one = next(x for x in snap.signals if x["class"] == 3)
    bad = [dict(one, terminal_bar=one["terminal_bar"] + 1)]
    with pytest.raises(ValueError):
        assert_strict_invalidation(bad, bars)

