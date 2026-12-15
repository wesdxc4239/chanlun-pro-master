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
.\.venv\Scripts\python.exe -m pytest tests -q            # 89 passed

# 2) 结构度量（不产图）
.\.venv\Scripts\python.exe _work\struct_metrics.py

# 3) 生成对账图
.\.venv\Scripts\python.exe _work\make_struct_report.py
#   期望 stderr/stdout: stats {'bis': 1466, 'segs': 155, 'rungs': 17, 'uppers': 2,
#                              'seg_centers': 26, 'rung_centers': 15, 'lead_segs': 18, ...}

# 4) 看图
.\.venv\Scripts\python.exe -m http.server 8765 --directory out
#    http://127.0.0.1:8765/sh000001_struct_reverted.html
```

`make_struct_report.py` 的数据来源（全部是回退后的 `chanstruct`）：
`ChanEngine.rebuild` 快照（含末段 tentative）→ 笔/线段/走势段；
`eng.pivots.pivots` → 线段中枢；`level_chain.build_level_chain` → 走势段中枢计数 + 高一级走势段。

---

## 3. 结构输出基线（用于核对是否复现一致）

| 层 | 数量 | 备注 |
|---|---|---|
| 笔 | 1466 | 含末笔进行中（已确认 1465） |
| 线段 | 155 | 154 确认 + 1 tentative；断点 9、同向相邻 7（已知缺陷 D1） |
| 线段中枢 | 26 | `PivotBuilder` 口径 |
| 走势段 | 17 | 首段从线段 #19 起，前 18 条线段为引导段 |
| 走势段中枢 | 15 | `level_chain` 三元素口径（口径待裁定 A1/A5） |
| 高一级走势段 | 2 | 1 确认（bar 2218→3966）+ 1 tentative（bar 3966→8904），覆盖止于 bar 8904（D2） |

抽样端点（人工核对用）：

| 走势段 | 方向 | 起 | 止 | 起始价 | 结束价 | K线数 |
|---|---|---|---|---|---|---|
| #1 | down | 2025-09-12 10:29 | 2025-09-16 10:59 | 3892.74 | 3838.65 | 511 |
| #15 | down | 2025-10-30 09:55 起（bar 8904） | bar 13671 | — | — | 4768 |
| #17 | down | 2025-12-01 13:32 | 2025-12-11 13:32 | 3897.12 | 3868.31 | 1921 |

---

## 4. 版本记录（CHANGELOG）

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

`HEAD = bb8ea61c`。远端 `origin/main` 仍为 `e4eda6e`（未推送成功，原因见交接文档第 4 节）。

推送（需在装有 git 且 SSH 公钥已登记到 gitcode 的机器上执行）：

```powershell
git log --oneline -6      # 确认 bb8ea61c 在列
git push origin main
```
