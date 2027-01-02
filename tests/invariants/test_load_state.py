"""CHK-052：`load_state` 必须从 `state['snapshot']` 直接恢复，不逐根 `update` 重放。

反例（应当失败）：
1) 去掉 `snapshot` 字段 → 必须 `ValueError`，不得静默回退重放；
2) 恢复路径不得调用 `update`（monkeypatch 成必炸即可证伪）。

等价性：恢复后的快照与 `rebuild` 逐键相同（structure_hash 的输入全部来自该快照，
故哈希必然一致——测试里显式比对 bis/segments/pivots 的哈希输入字段）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from chanstruct.config import ChanConfig
from chanstruct.demo import build_demo_bars
from chanstruct.engine import ChanEngine
from chanstruct.feed import CsvBarFeed
from chanstruct.types import Bar

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "_work/sh000001_1m.csv"


@pytest.fixture(scope="module")
def state():
    eng = ChanEngine(ChanConfig())
    eng.rebuild(list(CsvBarFeed(str(CSV))))
    return eng.state_dict()


def _hash_inputs(snap: dict) -> dict:
    """structure_hash 的规范化输入子集（与 demo/build_demo.py 同源字段）。"""
    return {
        "bis": [(int(b["start"]["extreme_src"]), int(b["end"]["extreme_src"]),
                 round(float(b["start"]["price"]), 2), round(float(b["end"]["price"]), 2),
                 b["direction"]) for b in snap["bis"]],
        "segs": [(int(s["start"]["extreme_src"]), int(s["end"]["extreme_src"]),
                  round(float(s["start"]["price"]), 2), round(float(s["end"]["price"]), 2))
                 for s in snap["segments"]],
        "pivots": [(int(p["seg_start"]), int(p["seg_end"]), round(p["zg"], 2), round(p["zd"], 2),
                    p.get("confirmed_at"), p["level"], bool(p.get("level_up")))
                   for p in snap["pivots"]],
        "counts": (len(snap["bis"]), len(snap["segments"]), len(snap["rungs"]),
                   len(snap["pivots"])),
    }


def test_load_state_does_not_replay_bars(state, monkeypatch):
    """恢复路径一旦逐根 update 就必炸：证明 load_state 不重放 16320 根。"""
    def boom(*a, **k):
        raise AssertionError("load_state 不得逐根 update 重放 bars")

    monkeypatch.setattr(ChanEngine, "update", boom)
    e2 = ChanEngine.load_state(state)
    snap = e2.snapshot().to_dict()
    assert snap == state["snapshot"]
    assert len(snap["bars"]) == 16320


def test_restore_equivalent_to_rebuild(state):
    """恢复后账本/四字段/信号与 rebuild 逐键一致，哈希输入子集亦一致。"""
    e2 = ChanEngine.load_state(state)
    snap2 = e2.snapshot().to_dict()
    base = state["snapshot"]
    assert _hash_inputs(snap2) == _hash_inputs(base)
    assert [x["kind"] for x in snap2["signals"]] == [x["kind"] for x in base["signals"]]
    assert [(x["state"], x["terminal_bar"]) for x in snap2["signals"]] == \
           [(x["state"], x["terminal_bar"]) for x in base["signals"]]
    assert snap2["level_contract"] == base["level_contract"]
    assert e2.state_dict()["snapshot"] == base


def test_restore_without_snapshot_raises():
    """反例：缺 snapshot 必须报错，不静默重放。"""
    with pytest.raises(ValueError, match="state\\['snapshot'\\]"):
        ChanEngine.load_state({"config": ChanConfig().to_dict(), "bars": []})


def test_update_after_restore_matches_replay():
    """恢复后再喂新 bar：与从头重放（含该 bar）等价。"""
    bars = build_demo_bars()
    eng = ChanEngine(ChanConfig())
    eng.rebuild(bars[:-1])
    sd = eng.state_dict()
    e2 = ChanEngine.load_state(sd)

    full = ChanEngine(ChanConfig())
    full.rebuild(bars)

    e2.update(Bar(dt=bars[-1].dt, open=bars[-1].open, high=bars[-1].high,
                  low=bars[-1].low, close=bars[-1].close, volume=bars[-1].volume))
    assert e2.snapshot().to_dict()["bis"] == full.snapshot().to_dict()["bis"]
    assert [s["kind"] for s in e2.snapshot().signals] == \
           [s["kind"] for s in full.snapshot().signals]
