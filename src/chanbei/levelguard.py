"""v8.2 级别硬约束：只允许同级别走势成对比较。

等级顺序（低 -> 高）：
  K   K 线/3K 类走势
  G3  笔
  G2  线段（笔类中枢的离开/进入段）
  G1  走势段（线段中枢的离开/进入段）
  L2  高一级走势段
  L3  再高一级

任何 force 比较都必须左右同级别；跨级直接抛 LevelMismatch，禁止
“1 分钟线段 vs 笔结构”这类错配。
"""
from __future__ import annotations

from typing import Any

from .force import _get, compute_force

RANK = {"K": 0, "G3": 1, "G2": 2, "G1": 3, "L2": 4, "L3": 5}
DEFAULT = {"Bi": "G3", "Move": "G2"}


class LevelMismatch(ValueError):
    pass


def granularity(obj: Any, default: str = "G3") -> str:
    g = _get(obj, "granularity")
    if g:
        return str(g)
    # 笔对象没有 granularity 字段
    name = type(obj).__name__
    if name == "Bi":
        return "G3"
    if name == "Move":
        return str(_get(obj, "level") or "G2")
    if isinstance(obj, dict):
        return str(obj.get("granularity") or obj.get("level") or default)
    return default


def rank(obj: Any) -> int:
    return RANK.get(granularity(obj), -1)


def same_level(a: Any, b: Any) -> bool:
    return granularity(a) == granularity(b)


def compare_force(a: Any, b: Any, center: Any = None,
                  kind: str = "") -> Any:
    ga, gb = granularity(a), granularity(b)
    if ga != gb:
        raise LevelMismatch(
            f"{kind or 'force'} 跨级别比较：{ga} vs {gb}")
    return compute_force(a, b, center)


def describe(a: Any, b: Any, c: Any = None, kind: str = "") -> dict:
    return {"kind": kind, "left": granularity(a), "right": granularity(b),
            "center": granularity(c) if c is not None else None,
            "same_level": same_level(a, b)}
