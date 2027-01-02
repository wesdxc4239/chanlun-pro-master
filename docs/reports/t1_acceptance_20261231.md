> 注（2027-01-02，Q-02 路径 1）：本文件中的 `structure_hash=3b23b1625e59bdef` 已随 Q-02 退役，现行 `structure_hash=2ec0097bf60fa3d5234812f885d461fae140830b1ddf9333758d0eff17e414fe`；本文所有数字均为当时快照，不得用于现行对账。

# T1 整体验收（2026-12-31，只读）

## 结论
T1 通过：本轮只读核对与全量复跑，未改账本、未改口径、未 push；`structure_hash=3b23b1625e59bdef` 不变。

## 验收范围声明（2026-12-31 补，发起人签字）
本次验收范围是**基线一致性**（结构哈希、四件套计数、19 条三类点 / 20 条信号、审计与 pytest 分布均与 Q-01 基线一致），**账本正确性尚未有独立金标覆盖**；原「5 点零 diff」条件已撤销（该组值是 12-26 旧基线的回归快照，随 Q-01 退役，不再作为验收依据）。

## D-1 只读核对（P31/P40/P47 均为 L3，b/c 取线段＝走势段构件）
- **P31**：chain 0 `no_new_extreme`；b=seg7[897,938]、c=seg11[1416,1441]，c 窗口终点 1441＝线段终点，早于走势段#4 终点 1621 → **未被 rung 截断**。
- **P40**：chain 6 `no_new_extreme`；b=seg96[7371,7408]、c=seg102[7735,7792]，c 窗口终点 7792＝线段终点，早于走势段#17 终点 8944 → **未被 rung 截断**。
- **P47**（b 角色）：chain 13 `no_new_extreme`；b=seg194[15136,15633]，终点 15633＝走势段#31 终点 → **与走势段边界重合，未截断**。

## CHK-060 前置计数
零宽中枢（`zg == zd`）：**0 个**（30 个中枢全为正宽度）→ 满足继续条件，本项不修。

## 账本数字
16320 根 / 1536 笔（1535 确认）/ 204 线段（203 确认）/ 32 走势段 / 30 中枢 / 19 走势类型；三类点 19、信号 20；`emits_signal` / `actionable` / `signal_ready` 三个开关全 false。

## 测试与审计
- pytest：**4 failed / 337 passed**；4 条老红 nodeid 逐条不变：`test_locked_points::test_sh_first_bi_starts_2020_03_19_ends_2020_04_20`、`test_layers::test_bi_matches_spec_shanghai_instance`、`test_rungs::test_2018_pivot_exists`、`test_rungs::test_rungs_cover_segments_and_alternate`。
- `system_audit`：64 项 **49 PASS / 15 FAIL**，FAIL 集合与基线相同（CHK-003/004/034/041/042/043/044/051/052/053/054/056/057/060/062）。
- G18–G25：`g19/g19a/g19b/g20/g21/g22/g24 = 0`；G25 4 条 + `assert_outcome_contract` 7 条定向测试全绿（29 passed）；outcome none 6 / trend_continue 6 / expansion 18。
- 演示页重建：`out/pr4/chanops_pr4.html`，页脚引擎 commit `e73f861`、生成时间 `2026-12-31 19:24:47`、structure_hash 同上。

## 遗留清单
15 条 FAIL 均为 M0 前既有项（非本轮引入）；`lv_up_candidate` P7/P20/P26；「破坏成立 bar ≥ 回抽确认 bar」6 个中枢会变（含 P33）；「5 点金标」本轮按 5 条 L4 回抽重入点执行。

## 待签字
1. `lv_up_candidate` 是否落为 `level_up=False`（7→4 L4，`structure_hash` 必变）。
2. 是否按回抽确认 bar 修正 `confirmed_at`（会改 P33 三类点与相关信号时序）。
3. CHK-060 零宽阈值是否设 0（「5 点金标」条件已撤销，不再待签）。
