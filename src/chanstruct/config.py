"""ChanConfig：口径规格里所有歧义点/未覆盖边界情况的显式配置。

设计约束：
- 规格已冻结的语义，配置项只是"记录"，默认值即规格值，不允许通过配置悄悄改变语义；
- 规格未覆盖的边界情况，一律给配置项 + 默认值 + 标注，不做静默选择。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict, fields
from typing import Any, Dict

try:  # PyYAML 只在需要序列化时必需
    import yaml
except Exception:  # pragma: no cover
    yaml = None


_BI_MODES = ("old", "new")
_EXTEND_MODES = ("latest", "extreme")
_INCLUSION_MODES = ("sequential", "group")
_FIRST_DIR = ("up", "down")
_CONFLICT = ("skip", "replace")
_SCORERS = ("default", "macd_area", "linear")
_GAP_CLOSE_RULES = ("e3_low_le_e1_high", "e3_overlaps_e2")


@dataclass(frozen=True)
class ChanConfig:
    # ---- 口径版本 ----
    spec_version: str = "2.1"
    """口径规格版本（见 spec.SPEC_VERSION）。旧配置文件缺该字段时按默认值补，不报错。"""

    # ---- 级别 ----
    level: str = "1m"
    """当前分析级别名称。级别由结构递归定义（见 levels.py），不由 K 线重采样定义。"""

    # ---- 笔 ----
    bi_mode: str = "new"
    """'old' = 老笔（顶底分型间至少 5 根非包含关系K线）；'new' = 新笔（至少 5 根原始K线）。"""

    retro_standardize: bool = False
    """反向笔成立后，是否把前一笔端点回溯到顺延链中更早的分型位置。

    默认关闭：手绘基准要求"同向分型一直顺延到反向笔真正成立才定稿"，
    回溯会把端点从更极端的位置拉回到较弱的同向分型（上证 2020-08 会把 3442.74
    拉回 3408.87），与手绘冲突。开启时校验失败（不共用K线 / 最小K线数 / 顶>底）
    会自动退回非标准化结果。"""

    bi_extend_mode: str = "extreme"
    """同向分型顺延策略。

    'extreme'（默认，与手绘标准答案一致）：只在同向分型更极端时才顺延终点。
    上证 2023-05 的实例：05-09 的高点 3418.95 之后又出现 05-18 的 3313.86，
    'latest' 会把已定稿的顶点从 3418.95 拉回到更弱的 3313.86，
    手绘图上的顶点仍在 3418.95。
    'latest'：规格原文"顺延到最后一个同向分型"，不论是否更极端。"""

    bi_price_strict: bool = True
    """笔的硬性价格条件：顶必须严格高于底（规格原文）。"""

    bi_min_fx_gap: int = 2
    """成笔两端分型的中心最小间隔（合并K线根数差）。

    间隔 1 时，顶分型的右臂就是底分型的左臂、两个分型共用两根K线，只是同一转折的
    两支，不构成一笔（上证 2020-12-21 顶与 12-25 底即此情形，整组K线被 12-22~12-25
    一根合并K线吸收，实际没有独立间隔K线）。
    间隔 2 时两个分型只共用一根K线，仍可成笔（上证 2023-07-24→07-31 即此情形）。
    规格 fractal_min_gap=3 是"分型序列层面不共用"，笔层按本条放宽到 2。"""

    gap_enabled: bool = False
    """是否把 S/K 两类缺口的结构折算接入笔/线段（口径 v1.0）。

    默认 False：D-GAP-3「gap_enabled 默认值」发起人尚未裁定，未裁定前保持 False。
    **R 类（反向缺口笔）不受本开关控制**：2026-12-27 裁定要求缺口笔端点真实回到缺口
    同向极值并向下游重算，因此 R 类结构折算常开；本开关只管 K 的 span bonus 与 S 的占位。
    分类与审计（`gaps[]`）始终可用，不受本开关影响。

    v1.0 三分类（判定在包含处理后的合并K线上，顺序 Q1 -> 方向 -> 穿越）：
    - S 线段级：同向 + 穿越前一线段最后一个中枢 -> 折 3 个 0 向量笔，计入线段笔数；
    - K 实体K线：同向 + 未穿越（含无中枢）-> 折 1 根光头光脚实体K，笔 span +1；
    - R 反向笔：缺口方向与「缺口前一整笔」相反 -> 折 1 笔虚拟缺口笔，终点取缺口后
      未形成反向笔的同向极值。
    `src/chanstruct/gap.py` 只做分类与审计，不改结构（接线状态见 docs/spec/gap_rules.md）。"""

    gap_min_ratio: float = 0.0
    """缺口的附加幅度门槛（相对幅度）。默认 0，即“无重叠就算缺口”。

    >0 时低于门槛的缺口分类为 INSIGNIFICANT：不折算、不占位、不改结构，仅记录。
    该阈值不是“成笔条件”，不得用它替代 Q1/Q2/Q3 判定。"""

    # ---- 包含处理 ----
    inclusion_mode: str = "sequential"
    """'sequential' = 按时间顺序逐一合并（k1k2 -> k3 -> k4 ...）；
    'group' = 按首对确定的方向对整组一次处理（规格允许的第二种实现）。"""

    first_bar_direction: str = "up"
    """边界情况：序列只有一根已处理K线、还没有 k1 可参照时，若第二根即发生包含，
    方向无法按规格判定。此配置指定该情形的方向。规格未覆盖，显式标注。"""

    # ---- 分型 ----
    fractal_min_gap: int = 3
    """相邻顶底分型中心的最小间隔（非包含K线根数）。规格"相邻顶底分型不允许共用K线"，
    中心间隔 < 3 即必然共用K线，故为 3。"""

    fractal_conflict: str = "skip"
    """间隔不足时的处理：'skip' 丢弃后出现者；'replace' 用更极端者替换。规格未覆盖，显式标注。"""

    # ---- 线段 ----
    segment_min_bis: int = 3
    """线段最少笔数（线段被笔破坏的判定基础）。"""

    segment_allow_break_confirm: bool = False
    """是否启用"线段被笔破坏"的第二条确认通道（转折点起延伸三笔且第三笔突破第一笔结束位置）。

    默认关闭：以手绘标准答案为准，这条通道会在 2021-03-25、2021-06-02、2022-08-17、
    2022-10-31 四处提前结束线段，画出标准答案里没有的折点。关闭后只保留特征序列分型
    （第一种/第二种情况）作为线段结束的唯一依据。"""

    segment_case2_need_reverse: bool = False
    """第二种情况（有缺口）时，段端点是否必须等反向特征序列出分型才成立。

    False（默认，与手绘标准答案一致）：特征序列分型一成立，段端点就落在该分型的极值处，
    缺口只影响"宣告确认的时点"，不影响端点位置。缺口未封闭就继续往后扫描，会让一段
    吞掉后续两段（上证 2020-03~2021-02 会把 2646→3456 与 3208→3731 合成一段）。
    True：还要求反向特征序列出现非包含关系分型（旧口径，会推迟甚至跳过端点）。"""

    segment_forbid_broken: bool = False
    """是否启用"笔破坏线段分型 -> 原线段延续"的端点剔除通道（默认关闭，保持既有手绘基准）。

    口径（用户确认）：线段出现特征序列分型而终结后，在反向特征序列分型尚未出现时，
    若原线段第二特征序列分型元素的极值被某个反向特征序列分型的第二特征序列元素突破，
    则该分型被破坏、原线段不算结束，需延续到下一个特征序列分型才可终结。
    实现方式：先把这类"被破坏"的笔端点整体标出，再以"禁止其作为段终点"重建线段，
    由重建过程自然吸收中间弱反弹并延续到下一个特征序列分型。"""

    segment_end_tie_ratio: float = 0.001
    """段端点取极值时的"同一高点区域"容差（相对值）。

    同一段内多次冲高到几乎相同价位时（上证 2020-07-09 3456.97 与 2020-08-18 3456.72），
    按"同向顺延到最后一个同向笔"取靠后那次；相对差超过该比例才视为另一个更高的顶。"""

    gap_requires_third: bool = True
    """特征序列分型是否必须有第三元素才成立（规格：三分型元素）。"""

    gap_close_rule: str = "e3_low_le_e1_high"
    """特征序列缺口是否被封闭的判据（用户已确认口径，默认值即正式规则）：
    - 'e3_low_le_e1_high'（默认，正式口径）：上涨线段看 e3.low <= e1.high（下跌线段镜像
      e3.high >= e1.low），即价格跌回缺口带内即视为封闭；
    - 'e3_overlaps_e2'：第三元素与第二元素区间有重叠即视为封闭（保留作方言对照）。
    保留配置项只为便于方言对照，默认值不得改动。"""

    # ---- 中枢 ----
    pivot_min_segments: int = 3
    """中枢最少线段数（期初三根连续重叠线段）。"""

    pivot_require_enter: bool = True
    """是否要求中枢之前存在进入段（默认 True：没有前置线段则不形成中枢）。

    进入段只作图形与递归上的前置构件，不参与区间锁定，也不影响三类点的判定。"""

    pivot_start_dt: str = ""
    """线段中枢形成的期初日期（ISO 格式，空字符串表示从数据起点开始）。

    该日期之前的线段只作进入段/预热，不参与中枢形成；用于把分析窗口与
    K线预热数据分开（例如上证从 2015-06-12 起算，预热数据回溯到 2014 年）。"""

    # ---- 走势 / 背驰 ----
    trend_min_pivots: int = 2
    """趋势最少中枢数。"""

    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    """MACD 参数。MACD 只在原始K线上计算，包含处理结果不参与指标。"""

    divergence_scorer: str = "default"
    """背驰打分器：'default' / 'macd_area' / 'linear'。趋势背驰与盘整背驰分别打分。"""

    divergence_threshold: float = 1.0
    """力度比阈值：离开段力度 / 进入段力度 < threshold 视为背驰。"""

    min_signal_confidence: float = 0.5
    """低于该置信度的买卖点不作为信号输出（但仍保留结构证据）。"""

    # ---- 引擎 ----
    emit_tentative_structures: bool = True
    """快照是否包含 tentative 结构（仅供人眼核对；信号一律只用已确认结构）。"""

    def __post_init__(self) -> None:
        checks = (
            ("bi_mode", _BI_MODES),
            ("bi_extend_mode", _EXTEND_MODES),
            ("inclusion_mode", _INCLUSION_MODES),
            ("first_bar_direction", _FIRST_DIR),
            ("fractal_conflict", _CONFLICT),
            ("divergence_scorer", _SCORERS),
            ("gap_close_rule", _GAP_CLOSE_RULES),
        )
        for name, allowed in checks:
            val = getattr(self, name)
            if val not in allowed:
                raise ValueError(f"ChanConfig.{name}={val!r} 不在允许值 {allowed} 内")
        if self.fractal_min_gap < 2:
            raise ValueError("fractal_min_gap 必须 >= 2（共用K线判定）")
        if self.segment_min_bis < 3:
            raise ValueError("segment_min_bis 必须 >= 3（线段至少三笔）")

    # ---- 序列化 ----
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChanConfig":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"未知配置项: {sorted(unknown)}")
        return cls(**data)

    def to_yaml(self) -> str:
        if yaml is None:  # pragma: no cover
            raise RuntimeError("需要 PyYAML 才能输出 YAML")
        return yaml.safe_dump(self.to_dict(), allow_unicode=True, sort_keys=True)

    @classmethod
    def from_yaml(cls, text: str) -> "ChanConfig":
        if yaml is None:  # pragma: no cover
            raise RuntimeError("需要 PyYAML 才能读取 YAML")
        return cls.from_dict(yaml.safe_load(text) or {})

    @property
    def hash(self) -> str:
        """参数哈希（PR0 前算法与取值保持不变，仍为 5f979a753f24a96e）。

        spec_version 不参与本哈希：CHK-001 以该值核对既有 demo 制品，
        此时切版本化哈希会让旧制品从 PASS 变 FAIL。
        PR4 重建 demo 后切到 hash_with_spec（版本化哈希）。
        """
        payload = json.dumps({k: v for k, v in self.to_dict().items() if k != "spec_version"},
                             sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @property
    def hash_with_spec(self) -> str:
        """版本化哈希：把 spec_version 一并纳入，用于识别输出来自哪版口径。"""
        payload = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
