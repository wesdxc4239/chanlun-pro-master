"""CHK-051：快照时点（`as_of`/`cursor`）与 `state_at(cursor)` 回放不泄漏未来。

反例（应当失败，见 `test_state_at_rejects_future` / `test_state_at_view_has_no_future`）：
1) `cursor` 晚于快照时点 → 必须抛 `ValueError`（禁止读未来）；
2) 回放视图里出现任何 start/end/born 晚于 cursor 的对象 → 必须失败（截断漏了）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from chanstruct.config import ChanConfig
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "_work/sh000001_1m.csv"


@pytest.fixture(scope="module")
def snap():
    return ChanEngine(ChanConfig()).rebuild(list(CsvBarFeed(str(CSV))))


def test_snapshot_carries_cursor(snap):
    d = snap.to_dict()
    assert d["cursor"] == d["bar_count"] - 1 == 16319
    assert d["as_of"] == d["last_dt"]


def test_state_at_view_has_no_future(snap):
    c = 8885                     # S1 born 在 8886，之前必须完全不可见
    v = snap.state_at(c)
    assert v["cursor"] == c
    assert len(v["bars"]) == c + 1
    assert all(int(x["born_at"]) <= c for x in v["signals"])
    assert not [x for x in v["signals"] if x["kind"] == "sell1"]
    for name in ("bis", "segments", "rungs"):
        for o in v[name]:
            assert int(o["start"]["extreme_src"]) <= c, f"{name} 出现未来起点"
            if o["state_at"] != "FORMING":
                assert int(o["end"]["extreme_src"]) <= c, f"{name} 非 FORMING 却越过 cursor"
    for p in v["pivots"]:
        assert int(p["born_at"]) <= c
    for x in v["signals"]:
        assert int(x["born_at"]) <= c


def test_state_at_cursor_semantics(snap):
    def s1(cursor):
        return next(x for x in snap.state_at(cursor)["signals"] if x["kind"] == "sell1")

    assert s1(8886)["state_at"] == "CANDIDATE"
    assert s1(8910)["state_at"] == "CANDIDATE"
    assert s1(8911)["state_at"] == "CONFIRMED"
    assert s1(8931)["state_at"] == "INVALIDATED"
    full = snap.state_at(snap.cursor)
    assert len(full["signals"]) == len(snap.signals) == 20
    # 2027-01-02 裁定（PENDING 到期重判）：P47 回中枢失效 → INV 11 / CONF 8 / PENDING 1
    assert sum(1 for x in full["signals"] if x["state_at"] == "INVALIDATED") == 11
    assert sum(1 for x in full["signals"] if x["state_at"] == "CONFIRMED") == 8
    assert sum(1 for x in full["signals"] if x["state_at"] == "PENDING") == 1


def test_state_at_rejects_future(snap):
    with pytest.raises(ValueError):
        snap.state_at(snap.cursor + 1)
    with pytest.raises(ValueError):
        snap.state_at(-1)
