"""口径版本与级别术语注册表（PR0）。

只做「注册 + 查询」，不改变任何现有结构算法与输出字段：
- 现有引擎仍使用历史字符串（线段/中枢 "1m"、走势段 "第1级"、v9 "SL2/SL3"）；
- 本模块提供统一枚举与别名解析，供后续 PR 逐步迁移，不在本 PR 改写调用方。

级别口径（口径 v2.1 §0.2）：L1 笔 / L2 线段 / L3 走势段 / L4 高一级走势段。
「周期」（1m/5m/日线）只是显示属性，不是级别；`LEVEL_ALIAS` 里的 "1m" 是
历史代码把「线段层」命名为周期名留下的别名，统一映射为 L2。
"""
from __future__ import annotations

from enum import Enum
from typing import Union

SPEC_VERSION = "2.1"
"""口径规格版本。与 config.spec_version 同源；口径升版时同步修改。"""


class Level(str, Enum):
    """结构级别枚举（唯一权威编号）。"""

    L1 = "L1"   # 笔
    L2 = "L2"   # 线段
    L3 = "L3"   # 走势段
    L4 = "L4"   # 高一级走势段


LEVEL_NAMES = {
    Level.L1: "笔",
    Level.L2: "线段",
    Level.L3: "走势段",
    Level.L4: "高一级走势段",
}
"""级别 -> 中文名（仅用于展示）。"""

LEVEL_ALIAS = {
    # 权威编号自身
    "L1": Level.L1,
    "L2": Level.L2,
    "L3": Level.L3,
    "L4": Level.L4,
    # 中文名
    "笔": Level.L1,
    "线段": Level.L2,
    "走势段": Level.L3,
    "高一级走势段": Level.L4,
    # 历史方言：engine 的 Segment/Pivot 用 "1m" 表示线段层
    "1m": Level.L2,
    # 历史方言：Rung 用 "第1级" 表示走势段层
    "第1级": Level.L3,
    # 历史方言：divergence_v9 的 SL2/SL3 分别对应线段/走势段
    "SL2": Level.L2,
    "SL3": Level.L3,
}
"""历史级别字符串 -> Level。

注意：走势段中枢的级别编号（A8「第2级」与 v9「SL3」差 1）仍待对齐，
不在本表登记，避免把未裁定的编号固化成语义。
"""


def resolve_level(value: Union[str, Level]) -> Level:
    """把级别字符串/枚举解析为 Level；未登记的取值直接报错，不静默回退。"""
    if isinstance(value, Level):
        return value
    try:
        return LEVEL_ALIAS[value]
    except KeyError:
        raise ValueError(f"未登记的级别取值: {value!r}（见 spec.LEVEL_ALIAS）") from None


def level_name(value: Union[str, Level]) -> str:
    """返回级别中文名。"""
    return LEVEL_NAMES[resolve_level(value)]
