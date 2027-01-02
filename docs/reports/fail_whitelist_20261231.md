# T1 条件放行 · 15 条 FAIL 白名单登记（2026-12-31）

适用范围：`fix/struct-audit-20261226`，审计 64 项、**49 PASS / 15 FAIL**、
`structure_hash=3b23b1625e59bdef`（该哈希已随 Q-02 退役，2027-01-02；现行 `2ec0097b…`）。
本登记不等于修复，只是把 T1 放行时的 FAIL 集合与处置顺序固化；任何一条修复后须同步回收本表行。

> **状态更新（2026-12-31，T1 后第一批）**：8 条「口径已变应改判」已按 Q-01 / A1 / A5 / state 两态改写判据并转 PASS，
> 同时新增 `CHK-085`（G25 单列）；审计现为 **65 项 / 58 PASS / 7 FAIL**，剩余 FAIL =
> `CHK-051/052/053/054/056/057/060`（6 条真缺陷 + CHK-056 不适用）。
> **再更新（CHK-051 修复 + 确认位修正同批）**：CHK-051 转 PASS，现为 **65 项 / 59 PASS / 6 FAIL**。
> **再更新（CHK-060 零宽中枢）**：`pivot.py:272` 改 `zg >= zd`，CHK-060 转 PASS，现为
> **65 项 / 60 PASS / 5 FAIL**。
> **再更新（CHK-053 级别契约门）**：新增 `src/chanstruct/level_contract.py` 并在 `engine.snapshot()`
> 出口调用，CHK-053 转 PASS，现为 **65 项 / 61 PASS / 4 FAIL**。
> **再更新（CHK-054 不变量实算）**：`level_chain` 四条 invariants 改按实算（`'ok': True` 字面量 0 处），
> CHK-054 转 PASS，现为 **65 项 / 62 PASS / 3 FAIL**。
> **再更新（CHK-052 load_state 快照恢复）**：`load_state` 直接消费 `state['snapshot']`，不逐根 update；
> CHK-052 转 PASS，现为 **65 项 / 63 PASS / 2 FAIL**，剩余 `CHK-056`（不适用）+ `CHK-057`；
> 修复序第 5 项已关闭，下一项 CHK-057。
> **再更新（CHK-057 CLI 诚实化，2026-12-31 收口）**：`chanstruct run` 只写 JSON，`--out *.html`
> 显式 `SystemExit` 并指向 `demo/build_demo.py`；CHK-057 转 PASS，现为 **65 项 / 64 PASS / 1 FAIL**，
> 仅剩 `CHK-056`（不适用）。真缺陷修复序 6 项全部关闭。
> **终态（2027-01-02 发起人裁定：审计三分类）**：`system_audit.py` 输出改为「通过 / 失败 / 不适用」，
> CHK-056 以 `na()` 登记「不适用：chanbei 为独立 v8 内核，不在结构基线范围内」，不计失败。
> 本版登记 **65 项 = 通过 64 / 失败 0 / 不适用 1**；白名单至此关闭，仅保留此条 N/A 记录。
> **Q-02（2027-01-02 发起人裁定路径 1）后复核**：中枢层确认时刻改
> `confirmed_at = max(封口段 c1, 所在走势段确认 bar)`，审计仍为 **65 项 / 64 PASS / 0 FAIL / 1 N/A**，
> `structure_hash=2ec0097bf60fa3d5234812f885d461fae140830b1ddf9333758d0eff17e414fe`（旧 `3b23b1625e59bdef` 已退役）。
> 白名单行数与分类不变，不需新增豁免。

## 一、分类与修复顺序

| 类别 | 编号 | 条数 | 处置时点 |
|---|---|---|---|
| 口径已变应改判 | CHK-003 / 004 / 034 / 041 / 042 / 043 / 044 / 062 | 8 | 与 C 表、CHK-085 同批，T1 之后 |
| 真缺陷 | CHK-051 / 052 / 053 / 054 / 057 / 060 | 6 | 按固定顺序 `051→060→053→054→052→057` 修 |
| 不适用 | CHK-056 | 1 | 记「不适用」，不修 |

## 二、逐条登记

| 编号 | 类别 | 现状（审计实测） | 处置 |
|---|---|---|---|
| CHK-003 | 口径已变 | `0/30`：判据仍拿 demo=26 个中枢对账 | 改判为当前 30 中枢口径 |
| CHK-004 | 口径已变 | `piv_tp=24 demo_tp=25`：期望 25 个三类点 | 改判为 19 条三类点口径 |
| CHK-034 | 口径已变 | `not_departing=24/25`：按旧「离开」三态判定 | 随 state 两态改判 |
| CHK-041 | 口径已变 | `violations=2/5`：v9 只看 force_ratio | 随 v9 LEGACY_ONLY 改判 |
| CHK-042 | 口径已变 | `CONFIRMED but gate fail=4/5`：v9 只判 confirm_bar | 随 v9 LEGACY_ONLY 改判 |
| CHK-043 | 口径已变 | `invalidated_but_CONFIRMED=5/5`：v9 无失效状态机 | 随 v9 LEGACY_ONLY 改判 |
| CHK-044 | 口径已变 | `duplicated_with_third_point=5/5`：v9 锚点与三类点重叠 | 随 v9 LEGACY_ONLY 改判 |
| CHK-062 | 口径已变 | `test_rungs` 锁定「中枢横跨走势段」旧方言 | 随 A0/A2 改判 |
| CHK-051 | 真缺陷 | snapshot 无 `as_of/cursor` 时点快照 | 修复序列 #1 |
| CHK-060 | 真缺陷 | `pivot.py:228` 用 `zg > zd`，零宽中枢被跳过（本样本 0 例） | #2 |
| CHK-053 | 真缺陷 | 生产链路 0 处调用 `assert_level_contract` | #3 |
| CHK-054 | 真缺陷 | `level_chain` 4 处硬编码 `'ok': True` | #4 |
| CHK-052 | 真缺陷 | `load_state` 重放全量 bars（`uses_state_=False`） | #5 |
| CHK-057 | 真缺陷 | `cmd_run` 无 `--out *.html` 分支，与 help 文案不符 | #6 |
| CHK-056 | 不适用 | `chanbei` 自带结构实现、0 处 import chanstruct | 不修（架构已定：chanbei 为独立包） |

## 三、约束
- 修复顺序固定：`051→060→053→054→052→057`；同批不得混入 8 条改判。
- 8 条改判与 C 表、CHK-085 同批，T1 之后另行提交。
- 任何改动不得改 `structure_hash`、19 条三类点、20 条信号；三开关保持 false。
