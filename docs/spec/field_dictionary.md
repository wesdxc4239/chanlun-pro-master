# 字段字典（骨架 · PR0）

- 状态：骨架。只登记「字段 / 所属层 / 唯一价源」，不预填未裁定结论。
- 口径母版：[缠论Agent_口径与计算说明_v2.1.md](缠论Agent_口径与计算说明_v2.1.md)
- 版本：`spec.SPEC_VERSION = "2.1"`
- 记号：`PENDING_SIGNOFF` = 口径争议单 A1–A7 未签字，本文件不得自行给结论。

## 1. 级别

| 字段 | 所属层 | 语义 | 唯一价源 | 状态 |
|---|---|---|---|---|
| `Level.L1` | 全链 | 笔 | — | 已登记（spec.py） |
| `Level.L2` | 全链 | 线段（引擎历史字符串 `1m`） | — | 已登记（spec.py） |
| `Level.L3` | 全链 | 走势段（引擎历史字符串 `第1级`） | — | 已登记（spec.py） |
| `Level.L4` | 全链 | 高一级走势段 | — | 已登记（spec.py） |
| `Pivot.level` / 走势段中枢级别编号 | 中枢 | 中枢级别 = 构件 + 1 的编号口径 | — | PENDING_SIGNOFF（A8 编号差待对齐，本 PR 不改） |

## 2. 结构端点与时间戳

| 字段 | 所属层 | 语义 | 唯一价源 | 状态 |
|---|---|---|---|---|
| `Bi.start/end.price` | L1 笔 | 分型端点价 | 分型 `Fractal.price`（端点标准化后为链接分型价） | 已实现 |
| `Bi.start/end.extreme_src` | L1 笔 | 端点极值所在原始 K 线下标 | 分型 `extreme_src` | 已实现 |
| `Bi.confirmed_at` | L1 笔 | 笔不再可改写的 bar | `>= end.extreme_src`（PR1-2 修复目标） | 待 PR1-2 修复 |
| `Segment.start/end.price` | L2 线段 | 段端点价 | 特征序列分型所承载笔的端点价（`Bi.end.price`） | 已实现 |
| `Segment.confirmed_at` | L2 线段 | 线段确认 bar | 特征序列第三元素所属笔的 `confirmed_at` | 已实现 |
| `Segment.bi_start/bi_end` | L2 线段 | 覆盖的笔区间 | 必须满足 `seg[i].bi_start == seg[i-1].bi_end + 1` | 待 PR1-1 修复 |
| `Rung.start/end` | L3 走势段 | 走势段端点 | 线段特征序列分型极值 | 已实现（结构层本轮不动） |

## 3. 中枢价源（A2 未签）

| 字段 | 所属层 | 语义 | 唯一价源 | 状态 |
|---|---|---|---|---|
| `Pivot.zg/zd` | 中枢 | 中枢区间上下沿 | 待定：区间原始极值 vs 构件端点价 | PENDING_SIGNOFF（A2） |
| `Pivot.gg/dd` | 中枢 | 波动区间上下沿 | 待定：同上 | PENDING_SIGNOFF（A2） |
| `Pivot.evidence["g"/"d"]` | 中枢 | 证据侧记录的线段端点价 | 现状与 `zg/zd` 双价源（CHK-032） | PENDING_SIGNOFF（A2） |
| `struct_hi/struct_lo`（拟新增） | 中枢 | 构件端点价 | 线段端点价 | PENDING_SIGNOFF（A2） |
| `range_hi/range_lo`（拟新增） | 中枢 | 区间原始极值 | 原始 K 线 high/low 极值 | PENDING_SIGNOFF（A2） |
| `price_basis`（拟新增） | 中枢 | 声明四值采用哪种价源 | — | PENDING_SIGNOFF（A2） |

## 4. 离开段 / 封口段（A3 未签）

| 字段 | 所属层 | 语义 | 唯一价源 | 状态 |
|---|---|---|---|---|
| `Pivot.leave_seg` | 中枢 | 现状：封口/三类点回抽段（25/25 == third_point.seg） | 段下标 | PENDING_SIGNOFF（A3） |
| `depart_seg`（拟新增） | 中枢 | 真正沿中枢方向整段越界的离开段 | 段下标 | PENDING_SIGNOFF（A3） |
| `seal_seg`（拟新增） | 中枢 | 封口/回抽确认段 | 段下标 | PENDING_SIGNOFF（A3） |
| `third_seg`（拟新增） | 中枢 | 三类点回抽段（== seal_seg） | 段下标 | PENDING_SIGNOFF（A3） |

## 5. 展示与风控价（A7 未签）

| 字段 | 所属层 | 语义 | 唯一价源 | 状态 |
|---|---|---|---|---|
| 结构端点价 | 展示/风控 | 结构端点（如 3836.91） | 分型端点 | PENDING_SIGNOFF（A7） |
| 区间极值价 | 展示/风控 | 区间极值（如 3800.11，未成笔） | 原始 K 线极值 | PENDING_SIGNOFF（A7） |
| `non_extreme_end`（提示标记） | 展示 | 端点非区间极值的提示，不是错误 | — | PENDING_SIGNOFF（A7） |

## 6. 不变量（引用，不在本文件裁决）

- 链连续：`seg[i].bi_start == seg[i-1].bi_end + 1`；端点价相等；方向交替；每段 >= 3 笔。
- 时间戳：`confirmed_at >= end.extreme_src`（笔、线段同一约定）。
- 中枢：四值必须能由自身声明的价源复算（价源由 A2 决定）。

## 7. 维持不变的边界

- 结构算法（rungs/pivot/divergence/chanbei）本 PR 不改；本文件只登记字段。
- `ChanConfig.hash` 仍为 `5f979a753f24a96e`；版本化哈希走 `hash_with_spec`（PR4 切换）。
