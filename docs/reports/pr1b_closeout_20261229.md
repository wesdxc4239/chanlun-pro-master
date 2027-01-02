> 注（2027-01-02，Q-02 路径 1）：本文件中的 `structure_hash=3b23b1625e59bdef` 已随 Q-02 退役，现行 `structure_hash=2ec0097bf60fa3d5234812f885d461fae140830b1ddf9333758d0eff17e414fe`；本文所有数字均为当时快照，不得用于现行对账。

# 1B 收口清单 + PR2 开工前待裁定口径（2026-12-29）

发起人已确认：**规则与 Gate 是交付物，计数不是**。1B 以「趋势 10 / 盘整 9」收口。

---

# 第一部分 · 1B 收口清单（一页）

## 1. 基线数字（`sh000001_1m.csv`，16320 根，2025-09-01 ~ 2025-12-11）

| 项 | 值 | 口径/来源 |
|---|---|---|
| 笔 | 1535（审计）/ 1536（快照含末笔） | `struct_audit counts.bis` / `snapshot.bis` |
| 线段 | 203 | 同上 |
| 走势段（rung） | 32 | 同上 |
| 线段中枢账本 | **30 = 23 L3 + 7 L4** | 去重后单对象，无 sub |
| L4 升级对象 | P4(15) P5(12) P7(13) P20(18) P23(10) P24(12) P26(9) | `seg_count>=9` |
| 覆盖 rung | 12 条（R6/7/8/10/21/22/23/25/26/27/29/30）+ R1 sample_start | `covered_by` |
| 走势类型条目 | **19 = 趋势 10（L3 7 + L4 3）+ 盘整 9（L3 8 + L4 1）** | R-TREND/R-TURN |
| 三类点 | **24**（buy3 13 / sell3 11） | 计入分母 30 |
| 背驰 | **97**（trend 47 / quasi 30 / consolidation 20） | 线段为单位 |
| Gate | **G4/G6/G7/G8/G9 全 0**；同签名 0 组 | `system_audit CHK-064/066/070/073/076/072` |
| `structure_hash` | `3b23b1625e59bdef` | `demo/build_demo.py` |
| pytest | **281 passed / 4 failed**（4 红＝老基线） | `pytest -q` |
| fuzz | 103 passed（102 次 fuzz + 1 自检） | `test_chain.py -k fuzz` |
| 4 CSV | sh000001 1535/203/32/30；sh999999_2015 …/5；sh999999_full …/4；sz399001_full …/5 | `gap_audit` |

## 2. 已落地规则 → 实现 → 测试

| 规则 | 含义 | 实现 | 测试/审计 |
|---|---|---|---|
| **R-CORE** | 核心从 `ss[1:4]` 起算（rung≥4 段）；3 段 rung 借上一 rung 末段作 enter | `rung_centers.rebuild_centers_by_rung`、`_duplicate_reason` | `test_center_a1a2.py::test_synthetic_duplicate_core_shift_single_l4`、`test_synthetic_p4_seven_seg_rung_split_by_two_l4` |
| **R-COVER** | L4 吸收段写 `owned_by`；L3 只在 free 段重建；被完全覆盖的 rung → 0 自有 + `covered_by` | `rung_centers.assign_owned/_free_runs/apply_rung_diag` | `test_synthetic_owned_by_unique`、`test_synthetic_l4_covers_two_rungs_zero_own_centers`、CHK-067/071 |
| **R-EXT** | 延伸按 [ZD,ZG] 连续吸收；升级后跨 rung 吸完；`seg_count` 不含 enter/封口段 | `pivot.refresh_upgrade`、`rung_centers.absorbed_range` | `test_level_boundary_8_9_10`、CHK-063/069 |
| **R-REF** | enter/depart/seal 只读引用：不写 owned_by、不进 seg_span/seg_count/GG/DD | `rung_centers._seal_on_departure/_tag_refs` | `test_ref_owned_p22_type_seal_is_readonly`、`test_counter_a/b/c`、CHK-073/074 |
| **R-TREND** | 方向取分离方向（sep_up/sep_dn）；同级+相邻+分离+同向成链；级别隔离 | `trend.decompose/_chain/_sep/_crosses_higher` | `test_rtrend_chain_ignores_enter_direction`、`test_rtrend_overlap_is_consolidation`、`test_rtrend_l4_between_l3_blocks_chain`、CHK-075 |
| **R-TURN** | 前链优先（左→右贪心），转折中枢归前链、后链从下一个中枢起算、不共用 | `trend.decode` 贪心 + `chain_membership/chain_turns` | `test_rturn_*`（5 条）、CHK-076 |
| **G4** | 未升级中枢核心+延伸 ⊆ 单一 rung；升级必然跨段 | `level_chain.apply_center_layout`、`rung_center_problems` | CHK-030/031/064 |
| **G6** | 同级中枢 [c0,c1] 不相交（边界相接允许） | `level_chain.same_level_overlaps` | `test_synthetic_g6_same_level_overlap_fails`、CHK-066 |
| **G7** | L3×L4 线段区间不相交；L3 不吸收 owned 段 | `level_chain.l3_l4_overlaps` | `test_counter_a_extension_seg_counted_breaks_g7`、CHK-070 |
| **G8** | seal 几何/三类点极值/owner 一致/引用不进 seg_count | `level_chain.ref_owned_violations` | CHK-073/074 |
| **G9** | 链成员互斥、每中枢恰属 1 链、链内时间连续且分离方向一致 | `trend.assert_chain_gate` | `test_rturn_duplicate_membership_breaks_g9`、CHK-076 |
| 三类点/封口 | 封口段真实极值取价、`end_mark` 只画图 | `pivot._on_close/_ext/_end_mark` | `test_a2_range_and_struct_fields`、CHK-044/045 |

## 3. 4 条老红：期望值、实际值、变更理由

| 测试 | 期望值 | 实际值 | 变更理由（建议处置） |
|---|---|---|---|
| `tests/test_layers.py::test_bi_matches_spec_shanghai_instance` | `ref/golden_v8.json` 的 sh001 笔序列（2026-06-23…2026-09-01） | 笔序列在当前口径下不同（2026-06-23…2026-08-18） | 该 golden 由 **旧笔口径（old）** 生成；现默认 `pen_mode=new`（合并 K 差 ≥3 + 端点不共用合并 K）。**应改为按 `pen_mode` 分档**：new 用新 golden，old 保留旧断言 |
| `tests/golden/test_locked_points.py::test_sh_first_bi_starts_2020_03_19_ends_2020_04_20` | 首笔 2020-03-19 → **2020-04-20**（2854.96） | end=**2020-04-10** | 旧笔口径的端点；new 口径下 04-10 分型先成立且不被同向突破。**按 pen_mode 分档更新**，不是放宽阈值 |
| `tests/test_rungs.py::test_2018_pivot_exists` | 存在 zg=2703.51/zd=2449.20、`seg_start/seg_end=(15,17)`、`leave_seg=18`、buy3 2733.92@2019-08-06 | `StopIteration`（无该中枢） | A0 裁定「走势段只在特征序列分型极值处切」+ 3+3 机械切废弃后，该样本的中枢/切点整体前移；**断言绑定了已废弃的机械切坐标**。建议改为按「同区间中枢存在性 + 三类点类型」断言，不绑 (15,17) |
| `tests/test_rungs.py::test_rungs_cover_segments_and_alternate` | 7 条 rung，切点 `2015-06-12 / 2016-03-01 / 2018-01-29 / 2020-01-14 / 2021-09-14 / 2024-02-05 / 2025-12-16`，`rs[0]=(4,6)` | 切点 `2014-03-12 / … / 2021-02-18`（且含 2025-12-16） | 同上：旧机械切坐标（2020-01-14、2025-12-16 已被 1B 前的 A2 证据证伪）。**保留「首尾相连 + 涨跌交替 + 末段覆盖」不变量，替换切点列表** |

> 4 条均属「期望值绑定已废弃口径」，**不建议改实现或放宽阈值**；应随新基线（new 笔 + A0 切点）重定 golden 并加 `pen_mode` 分档。

## 4. 1B 未闭合遗留（3 条）

| # | 遗留 | 现状证据 | 阻塞点 |
|---|---|---|---|
| L-1 | **账本 30 vs 发起人曾预期 31，差额 = P46** | R29 自由段仅 seg181（182–190 owned by P26），3 段核心不成立 | 需裁定「P46 保留」或「放宽 G7 允许 L3 吸收 owned 段」 |
| L-2 | **封口段跨 rung**（P31/P40/P47 的 seal 段在下一 rung 且为 free） | `test_ref_owned_p22_type_seal_is_readonly` 只约束 owned 引用；free 跨段未约束 | 需裁定「seal 段是否必须同 rung」（R-REF 目前按引用豁免放行） |
| L-3 | **5 条 L3 链跨 rung**（chain0/4/5/6/13，rung 方向不一致） | `chain_cross_rung` 只报不断 | 需裁定「L3 链是否允许跨 rung（跨方向）」；当前仅诊断 |

---

# 第二部分 · PR2 开工前必须裁定的五条口径（只盘点，不择一）

> 影响面数字均来自当前账本实测（30 中枢 / 203 线段 / 97 背驰 / 32 走势段），只读统计，未改代码。

## A3 判定单位：背驰在笔 / 线段 / 走势段哪一层

| 候选 | 做法 | 会用到的对象 | 可能改动的信号量 | 代价 |
|---|---|---|---|---|
| **A3-1 线段（现状）** | 以线段为比较单位，`kind` 按 趋势/盘整/类 分 | 203 线段 + 30 中枢 | **97 条**（现状） | 与结构层一致，无新增解析 |
| A3-2 笔 | 以笔为比较单位（1535/1536 笔） | 1536 笔 + 笔类中枢 | 按同命中率估算 **~700 条**（推测，需实测）；受 `min_len` 与长度门过滤后可能 300–600 | 需新笔级 3K/中枢上下文；与「笔 level=null」的账本约定冲突（笔不记账） |
| A3-3 线段 + 走势段二级 | 线段层出信号，走势段层（32 rung / 19 条链）另出高级别信号 | 203 线段 + 32 走势段 + 19 链 | 线段 97 + 走势段 **≤19 条**（按 1 条/链上限估算） | 需把 R-TREND 链方向接进背驰门槛（B0 已有趋势方向） |

**推荐 A3-3**：线段层保留现有 97 条不改，新增走势段层（≤19 条，天然满足「背驰只影响自身级别及以下」）。
理由：① 与 A1「线段中枢为 L3」账本一致；② 笔层无账本（笔 level=null），做 A3-2 会绕开级别账本；
③ A3-3 的增量最小、可与 PR2 的「逐根回放」解耦。

## A4 MACD 门：面积 / DIF / DEA 如何组合

v2.1 §7.8 第 8–10 门原文要点：**「面积缩小与黄白线/柱高缩回，至少满足其一即为背驰信号；两者同时满足为『标准背驰』」**；
第 9 门 `0.80 ≤ area_ratio < 1.0` 时看 `dif_ratio < 0.80 或 dea_ratio < 0.80`，否则看 `hist_ratio < 1.0`；
第 10 门 `area_ratio ≥ 1.0` 只剩「`hist_ratio < 1.0`→成立（需标 rapid）」一条路。
现状：`divergence.py` 只有加权 `score`（amplitude .4 / area .4 / slope .2）< `divergence_threshold=1.0`，**无 DIF/DEA/hist 门**。

| 候选 | 做法 | 会用到的对象 | 可能改动的信号量 | 代价 |
|---|---|---|---|---|
| **A4-1 面积单口径** | 只比 `area_ratio < 1.0`（现 score 去掉 amplitude/slope） | 97 条 + 每段 MACD 面积 | 会重排 97 条大部分（推测 ±40 条） | 最小改动，但丢「柱高/黄白线」依据 |
| **A4-2 面积 + 柱高（第 8–10 门）** | `area_ratio` 分级 + `hist_ratio` 第二判据；第 10 门标 `rapid` | 97 条 × (area, hist) | 预计保留 60–80 条，新增「仅柱高」档 | 需 hist 指标与 `rapid` 形态判定（§7.8 已给工程定义） |
| A4-3 完整 10 门（含 DIF/DEA + `pulled`） | 第 1–10 门全实现，含第 4/5 门长度门与第 9 门 `dif_ratio/dea_ratio` | 97 条 × (area, hist, dif, dea, len_ratio) | 预计信号降到 40–70 条（长度门会否决一批） | 最大改动；需补 `pre.ok`（new_ext/overlap_ok/cls3_ok）与 `min_len` 参数表 |

**推荐 A4-3**，但**分两步落地**：先 A4-2（面积+柱高，能立刻对上第 8–10 门原文），再补第 4/5 门长度门与 DIF/DEA。
理由：§7.8 的三态语义（True/False/None）与「不可判 ≠ 不背驰」是硬规则；A4-1 无法区分「面积轻微衰竭」与「柱高未衰竭」，会产生假信号。

## A5 容差与 gap 阈值

现状：`gap_enabled=False`、`gap_min_ratio=0.0`、`gap_requires_third=True`、`gap_close_rule="e3_low_le_e1_high"`；
分离/重叠判据为严格 `>`/`<`（零容差）；背驰长度门 `[0.6,1.6]`、`area_ratio` 门 0.80/0.30 已写在 v2.1 但未实现。

| 候选 | 做法 | 会用到的对象 | 可能改动的信号量 | 代价 |
|---|---|---|---|---|
| **A5-1 严格零容差 + gap 关（现状）** | 保持 `>`/`<`，`gap_enabled=False` | 30 中枢、32 走势段 | 0（现状） | 端点恰好相等时判「重叠」，零宽中枢风险 |
| A5-2 引入 ε | 价格比较 `±1e-4`（或 1 个最小价位），分离判据用 `>`/`<` 严格但重叠判定放宽 | 同上 + 97 条 | 预计 0–3 条变化（价格多为不同位小数） | 需登记 ε 到参数表；审计需记容差 |
| A5-3 开 gap + 阈值 | `gap_enabled=True`、`gap_min_ratio=0.5`，gap 分类参与结构 | `gap.py` 分类（S/K/R） | 会改变 rung 切点 → **账本数字全变**（高风险） | 需先裁定 D-GAP-3「gap_enabled 默认值」，且要重跑全部基线 |

**推荐 A5-1（短期）+ A5-2（登记 ε）**：PR2 只做背驰层，不动切点；gap 开启会破 G4/G9 的现有基线，必须单独立项。
理由：A5-3 的代价是「账本重算」，与「1B 收口」冲突。

## A6 比较对象：进入段 b 与离开段 c 的选取

现状（`divergence._reference`）：趋势 → 前一同向中枢的离开段（`p_prev2.seg_end+1`）；盘整 → `p_prev.enter_seg`；
都不成立 → 类背驰向前找同向最近段（**19/97 条走这条兜底**，实测无中枢上下文）。

| 候选 | 做法 | 会用到的对象 | 可能改动的信号量 | 代价 |
|---|---|---|---|---|
| **A6-1 现状（趋势=前同向中枢离开段 / 盘整=进入段 / 否则 quasi）** | 不改 | 30 中枢 + 97 条 | 0 | 19 条 quasi 语义弱（无中枢上下文） |
| A6-2 统一按 a+A+b+B+c | b 固定取「前一个中枢的进入段」，c 取当前段；不足两中枢则 None | 19 链 + 30 中枢 | 预计 20–35 条从 quasi/trend 改判为 None（不可判） | 更严格；需链方向配合（R-TREND 已给） |
| A6-3 双向择优 | b 取「同向中枢离开段」与「当前中枢进入段」中力度更大者，注明来源 | 30 中枢 | 预计 10–20 条分数变化，3–8 条翻转 | 需新增 `ref_source` 字段以便回放核对 |

**推荐 A6-2（主）+ A6-3 的 `ref_source` 标注**：把「不可判」显式化（符合「None ≠ False」硬规则），
并保留来源字段用于审计。理由：A6-1 的 19 条 quasi 兜底无法解释来源，回放时无法复核。

## A7 0 中枢 / 无中枢路径

现状：12 条覆盖 rung + R1（sample_start）无自有中枢；**97 条背驰中 42 条落在这些 rung 的线段上**，
参照仍由 L4 或被覆盖前的 L3 提供；R1 的 3 条线段（seg0–2）完全没有前置中枢 → quasi 兜底。

| 候选 | 做法 | 会用到的对象 | 可能改动的信号量 | 代价 |
|---|---|---|---|---|
| **A7-1 退化为类背驰 + 标 `no_center_context`（现状+标注）** | 沿用兜底，但 `detail` 标注 `no_center_context=true`、`covered_by=[…]` | 42 条 + R1 三段 | 0 条增减，42 条加标注 | 最小；语义显式化 |
| A7-2 无中枢不出信号 | 0 自有中枢且无 L4 覆盖 → None | 42 条 | 预计减 40 条左右（取决于是否只算「无任何中枢上下文」） | 会与「不可判≠不背驰」冲突（此处是可判，只是上下文弱） |
| A7-3 借用 L4 上下文 | 被覆盖 rung 用所属 L4 的中枢区间/方向作上下文（A7 = A6-2 的延伸） | 7 个 L4 + 12 rung | 预计 42 条里 10–20 条改判（趋势/盘整） | 需定义「L4 上下文」的方向与区间（L4 已有 direction/GG/DD） |

**推荐 A7-1（PR2 首个可交付）+ A7-3（第二批）**：先把 42 条的上下文缺失显式标注，再决定是否用 L4 顶替。
理由：A7-2 会把「上下文弱」误写成「不背驰」，违反「None ≠ False」；A7-3 需要 A6 的比较对象先定稿。

---

## 5. 建议裁定顺序（依赖关系）

1. **A3**（单位）→ 决定信号条数与后续所有统计口径；
2. **A6**（比较对象）→ 决定 `ref_source` 与「不可判」比例；
3. **A4**（MACD 门）→ 决定 True/False/None 三态；
4. **A7**（0 中枢路径）→ 依赖 A6；
5. **A5**（容差/gap）→ 只影响结构层，可最后定；开 gap 必须单独立项重算基线。

> 本文只做盘点与列项，未改任何代码，未自行择一。
