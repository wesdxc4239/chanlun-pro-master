# MANIFEST / CHANGELOG：交付物 ↔ 生成脚本

本文件保证「从数据复现到图」：每个交付物都给出生成脚本与命令，仓库里不放产物本身。

---

## 1. 交付物清单（产物不入库，可重生成）

| 交付物 | 体积 | 生成脚本 | 命令 |
|---|---|---|---|
| `out/sh000001_struct_reverted.html` | 1.21 MB | `_work/make_struct_report.py` + `_work/struct_template.html` | `.\.venv\Scripts\python.exe _work\make_struct_report.py` |
| `out/sh000001_struct_reverted.json` | 1.87 MB | 同上 | 同上 |
| `_work/struct_metrics.json` | 小 | `_work/struct_metrics.py` | `.\.venv\Scripts\python.exe _work\struct_metrics.py` |
| `out/sh000001_v9_layers.html`（历史） | 4.43 MB | `_work/make_v9_layers.py` | **当前不可生成**：依赖已删除的 `chanstruct/center.py`（见 D4） |
| `out/sh000001_v9_layers.json`（历史） | 6.51 MB | 同上 | 同上 |
| `out/v9_audit.json`、`out/v9_coverage.json`（历史） | 小 | `_work/v9_audit.py`、`_work/v9_coverage_audit.py` | 脚本仍在 `_work/`（未入库），可直接跑 |

输入数据（入库）：`_work/sh000001_1m.csv`（上证 1 分钟，16320 根，2025-09-01 09:31 ~ 2025-12-11 15:00，68 个交易日）。
其余样本（`sh999999_*`、`sz399001_*`）仅测试夹具入库，其余 CSV 不入库。

---

## 2. 复现路径（从零到图）

```powershell
# 环境
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 1) 结构基准
.\.venv\Scripts\python.exe -m pytest tests -q            # 396 passed / 0 failed（2027-01-02）

# 2) 结构度量（不产图）
.\.venv\Scripts\python.exe _work\struct_metrics.py

# 3) 生成对账图
.\.venv\Scripts\python.exe _work\make_struct_report.py
#   期望 stderr/stdout: stats {'bis': 1536, 'segs': 204, 'rungs': 32, 'uppers': 2,
#                              'seg_centers': 30, 'rung_centers': 25, 'lead_segs': 0,
#                              'seg_confirmed': 203, 'rung_confirmed': 31, ...}

# 4) 看图
.\.venv\Scripts\python.exe -m http.server 8765 --directory out
#    http://127.0.0.1:8765/sh000001_struct_reverted.html
```

`make_struct_report.py` 的数据来源（全部是回退后的 `chanstruct`）：
`ChanEngine.rebuild` 快照（含末段 tentative）→ 笔/线段/走势段；
`eng.pivots.pivots` → 线段中枢；`level_chain.build_level_chain` → 走势段中枢计数 + 高一级走势段。

---

## 3. 结构输出基线（用于核对是否复现一致）

**现行唯一基线（Q-02 路径 1，2027-01-02 发起人签署）**：16320 根 / 1536 笔（1535 确认）/
204 线段（203 确认）/ 32 走势段 / 30 中枢 / 19 走势类型，
`structure_hash=2ec0097bf60fa3d5234812f885d461fae140830b1ddf9333758d0eff17e414fe`，
`pen_mode=new`，对应分支 `fix/struct-audit-20261226`（引擎基线 `843c0c4`）。
Q-02 路径 1 只改中枢层确认时刻（`confirmed_at = max(封口段 c1, 所在走势段确认 bar)`）：22 个中枢后移、0 个前移，
中枢 30 / L4 7 / 三类点 19 / 信号 20 成员与终态零 diff。
2026-12-15 的 `1466/155/17/26` 已随 Q-01 退役、2026-12-31 的 `3b23b1625e59bdef` 已随 Q-02 退役，
只作历史记录（见第 4 节），不得再当核对基准。

| 层 | 数量 | 备注 |
|---|---|---|
| 笔 | 1536 | 含末笔进行中（已确认 1535） |
| 线段 | 204 | 203 确认 + 1 tentative；断点 0、同向相邻 0（A2/D1 已关闭） |
| 线段中枢 | 30 | `PivotBuilder` 主账本（23 L3 + 7 L4，A8：级别 = 构件 + 1） |
| 走势段 | 32 | 首段从线段 #1 起，引导段 0 |
| 走势段中枢 | 25 | `level_chain` 滑窗**审计值**（A1：不作主口径；无已验收主账本） |
| 高一级走势段 | 2 | 1 确认（bar 21→11586）+ 1 tentative（bar 11586→16052） |
| 走势类型 | 19 | 趋势 10 + 盘整 9（R-TREND / R-TURN） |

抽样端点（人工核对用，2026-12-31 实测）：

| 走势段 | 方向 | 起 | 止 | 起始价 | 结束价 | K线数 |
|---|---|---|---|---|---|---|
| #1 | up | 2025-09-01 09:52 | 2025-09-02 09:47 | 3853.66 | 3885.31 | 236 |
| #15 | up | 2025-10-17 14:53 | 2025-10-21 14:29 | 3835.36 | 3919.32 | 457 |
| #17 | up | 2025-10-23 10:26 | 2025-10-30 10:35 | 3877.53 | 4025.70 | 1210 |
| #32（末段 tentative） | down | 2025-12-09 10:04 | 2025-12-10 14:33 | 3923.90 | 3906.12 | 420 |

---

## 4. 版本记录（CHANGELOG）

### 2027-01-02 · Q-02 路径 1：中枢层确认时刻
- `engine.snapshot()` 在 `rebuild_centers_by_rung` 之后追加一步：
  `confirmed_at = max(封口段 c1, 所在走势段确认 bar)`（按 `leave_seg` 落在哪个走势段定位）。
- 只后移、不前移；不改中枢区间 / 级别 / 段数 / 账本成员。实测 22 个中枢后移、0 个前移，
  最大后移 P40 7735→9002（+1267 根）。
- 中枢 30 / L4 7 / 三类点 19 / 信号 20 成员与终态 `(state, terminal_bar)` 与 Q-01 基线零 diff；
  三类点 INV 10 / CONF 8 / PENDING 1（P28 `sell3@15837`），P47 因 PENDING 重判为 INVALIDATED@16311。
- `structure_hash`：`3b23b1625e59bdef` → `2ec0097bf60fa3d5234812f885d461fae140830b1ddf9333758d0eff17e414fe`
  （旧哈希随本条退役）。
- 验证：`pytest` 396 passed / 0 failed；系统审计 65 项 = 64 PASS / 0 FAIL / 1 N/A。
- 新增 `tests/unit/structure/test_q02_pivot_confirm.py`（8 条）：全量不变量（≥ 封口段 c1、≥ 走势段确认 bar）、
  幂等，以及 3 组「应当失败」反例（覆盖不前移 / `None` 当 0 / 半开区间），均已用变异实测确认会红。
- Q-03（9 段升级 36 课 T25 与走势级别延续定理二 20 课为「或」非「且」，`lv_up_candidate` 改纯诊断）
  **只登记、待发起人签字，本版不动代码**。

### 2026-12-15 · 结构层回退 + 交接
- `rungs.py`：恢复无条件九段中枢切割；删除 `_rung_lv_up()`、`evidence.lv_up`。
- `config.py`：移除 `rung_split_nine`。
- 删除 `src/chanstruct/center.py`（`build_centers_global`），归档到本地 `_work/_archive/center_p0_20261214.py`（不入库）。
- 新增报告层：`_work/make_struct_report.py`、`_work/struct_template.html`、`_work/struct_metrics.py`。
- 新增文档：`docs/handover_20261215.md`、`docs/MANIFEST.md`。
- `.gitignore`：白名单化 `_work` 下生成器与 `sh000001_1m.csv`；`out/`、`ref/`（除两个夹具）、`main/`、`.trae/` 排除。
- 验证：`pytest` 89 passed；结构输出见第 3 节。

### 2026-12-14 · P0 口径（本轮已回退，仅存档）
- 新增 `chanstruct/center.py`：闭区间重叠即延伸、整根在外才离开、`n_enter` 奇偶断言、全局扫描、`span>=9` 只打 `lv_up`。
- `config.rung_split_nine=False`：九段不切，只打 `lv_up`；`rungs.evidence.lv_up`。
- 效果（回退前）：线段中枢 30→22、走势段中枢 3→2、点位 7→20、L3 lag 1302→None。

### 2026-12-06 · v9 单链背驰引擎
- 新增 `chanstruct/divergence_v9.py`：单链级别、中枢锚点、走势三类、区间套三停止、
  `R_amp/R_slope` + MACD 面积∧黄白线、判定单位走势段终点、`position/verdict/invalidation`。
- 历史缺陷保留：`build_centers` 先判离开再判重叠（D6）。

### 2026-12-05 · 级别链与 v8 背驰监控
- 新增 `chanstruct/level_chain.py`（级别链审计）、`src/chanbei/{classify,monitor,level_points,...}.py`。

### 2026-11-29 ~ 11-30 · v8 背驰系统起步
- 新增 `src/chanbei/`：结构、力、动力、买卖点、告警、报告。

---

## 5. 提交记录

| 提交 | 内容 | 说明 |
|---|---|---|
| `84eb3d68` | `src/chanstruct/*`（19 个结构文件） | 回退到定稿；含 `gapfix.py`、`viz.py` 的删除 |
| `a541e84e` | `divergence_v9.py`、`level_chain.py`、`src/chanbei/**`（21 个文件） | 背驰层与级别链 |
| `22d7a322` | `tests/**` + `ref/fixture_v8.json`、`ref/golden_v8.json`（14 个） | 89 例回归 |
| `ad244ef8` | `tools/**`、`divmon_test/**`（12 个） | 校验与监控自测 |
| `f045e7fd` | `_work/make_struct_report.py`、`struct_template.html`、`struct_metrics.py`、`sh000001_1m.csv`、`.gitignore`（5 个） | 对账图可复现 |
| `bb8ea61c` | `docs/handover_20261215.md`、`docs/MANIFEST.md`（2 个） | 交接文档 |

`HEAD` 已推送到 `origin/main`（`git ls-remote` 核对一致，见交接文档第 4 节）。

推送（本机已用便携版 MinGit 完成，日后照常执行即可）：

```powershell
git log --oneline -8
git push origin main
```
