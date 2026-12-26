# K 线缺口口径落地版（v1.0 → 代码 `src/chanstruct/gap.py`）

口径来源：发起人《K 线缺口处理口径 · AI 指令 v1.0》（原文 `gap_rules_v1.0_20261226.md`）。
本文件只记录落地映射与接线状态，不改口径母版 v2.1。

## 1. 判定公式

```
Q1（缺口）：
  向上缺口  prev.high <  cur.low      缺口带 [prev.high, cur.low]
  向下缺口  prev.low  >  cur.high     缺口带 [cur.high,  prev.low]
  相邻相等（prev.high == cur.low / prev.low == cur.high）不是缺口；大实体K线不是缺口。
  判定对象 = 包含处理后的合并K线（`inclusion.merged`），不是原始K线。

Q2（方向）：缺口方向 vs 所属笔方向（所属笔 = 包住“缺口后一根K线”的那一笔；
           跨笔交界取更晚开始的一笔；新笔未成立时用当前线段方向）。
Q3（穿越）：需要“前一线段最后一个中枢” [ZD, ZG]（闭区间，零宽照样成立）：
  向上  prev.high <= ZG 且 cur.low  > ZG
  向下  prev.low  >= ZD 且 cur.high < ZD
  只穿越 GG/DD 延伸区不算穿越；缺口发生前无中枢 -> 未穿越。

分类（先命中先定，互斥穷尽）：
  Q1 不成立 -> 不是缺口
  Q2 不成立（方向相反） -> R
  Q2 成立（同向）且 Q3 成立 -> S
  Q2 成立（同向）且 Q3 不成立（含无中枢） -> K
  gap_min_ratio > 0 且 (far-near)/near < gap_min_ratio -> INSIGNIFICANT（不改结构，仅记录）
  所属笔不可判 -> UNRESOLVED（进 unresolved 列表，不猜）
```

## 2. 结构折算表

| 类 | synthetic.type | count | 折算 | 笔 span bonus | 占位 |
|---|---|---|---|---|---|
| S | zero_vec_pens | 3 | 3 个 0 向量笔 | 0 | 是（线段笔数 +3） |
| K | entity_bar | 1 | 1 根光头光脚实体K | +1 | 否 |
| R | gap_pen | 1 | 1 笔虚拟缺口笔（start=近端、end=远端极值） | 0 | 否 |
| INSIGNIFICANT | null | 0 | 不折算 | 0 | 否 |
| UNRESOLVED | null | 0 | 不折算 | 0 | 否 |

DISABLED-BY-INCLUSION：原始K线有缺口、包含合并后消失 -> 记 `absorbed_by_inclusion=true`，
不进入分类（`GapReport.absorbed`）。

## 3. 代码映射

- `gap.py::q1_direction / gap_band / near_price / crosses_center`：纯函数原语。
- `gap.py::GapClassifier.classify(as_of=...)`：一次扫描；`as_of` 截断后结果与全量一致。
- `gap.py::classify_gaps(...)`：便捷入口。
- `engine.py::ChanEngine.gap_report()`：把笔/中枢/线段转成最小结构后分类，结果进
  `StructureSnapshot.gaps`（schema 见下）。按 bar/笔/段/中枢数缓存，幂等。
- `bi.py`：只承接 K 类 bonus（`_bonus`，同向缺口各 +1 根K线）；缺口不再豁免
  5 根K线/相邻分型间隔；`GAP_BI_MIN_RATIO` 与 `_gap_bi` 已删除。

`gaps[]` 单条 schema：

```json
{"id":"G-005760","bar":5760,"direction":"down","band":[3819.97,3896.30],
 "near":3896.30,"far":3819.97,"kind":"K","belongs_pen":"B-0531",
 "crosses_center":null,"crossed_center":false,
 "synthetic":{"type":"entity_bar","count":1,"open":3896.30,"close":3819.97,
              "high":3896.30,"low":3819.97,"points":[3896.30,3819.97]},
 "evidence":{"prev_bar":5759,"cur_bar":5760,"q1":true,"q2":true,"q3":false,
             "rule":"v2.1-1.4","merged_index":[4637,4638]},
 "filled":{"bar":null,"class":null},"events":["gap.classified"]}
```

## 4. 接线状态（重要）

| 类 | 分类与审计 | 笔层 | 线段层 | 说明 |
|---|---|---|---|---|
| K | 已实现 | 已接入 bonus | 间接 | bonus 只加 span，不豁免“相邻分型共用K”规则 |
| R | 已实现 | 未接入 | 未接入 | 只输出 `gap_pen` 描述 |
| S | 已实现 | 未接入 | 未接入 | 只输出 `zero_vec_pens` 描述 |

R/S 未接入主链的原因（已上报，不自行决定接线层级）：本样本 R 类 507 处、S 类 0 处。
按 §2 字面把 507 条虚拟缺口笔插入笔序列会重写几乎整条线段链，与 §6「打开开关后
4 个 CSV 0 violation」和 89/201 passed 基线不可同时成立；接线层级需 owner 裁定
（见 §5 C-01）。

## 5. 待裁定（BLOCKED，未自行择一）

- **C-01 接线层级**：S 的 3 个 0 向量笔、R 的虚拟缺口笔按 §2 必须进入笔序列/特征序列
  计数，但会引入非分型端点并重写线段链；与 §6 不变量 Gate 冲突。当前只分类不改结构。
- **C-02 所属笔口径**：§1-4「包含缺口后一根K线的那一笔」在缺口位于笔内部时会把
  507 处同笔内反向缺口全判 R；若原意是“缺口发起的下一笔”，R 计数会大幅下降。
- **C-03 10-13 冲突**：v1.0 判 K（同向、未穿越），笔终点落 09:40 / 3836.91；
  与 2026-12-26 早先「10-13 必须成笔且终点 09:31 / 3800.11」冲突。
- **D-GAP-1**：反向 + 穿越归 R（按默认实现，`crossed_center=true` 只记录不升级）。
- **D-GAP-2**：虚拟缺口笔端点取远端极值（按默认实现，仅输出描述，未接线）。
- **D-GAP-3**：`gap_enabled` 默认值保持 False（未裁定，两档均已实测，见报告）。
- **D-GAP-4**：K 类合成K线只计 bonus，不进入包含/分型序列（按默认实现）。

以上 D-GAP-1/2/4 均为「按默认、待 owner 复核」。
