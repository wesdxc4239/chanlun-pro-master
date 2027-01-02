# 12 条独立金标永久测试（2026-01-02）

- 目标提交：`891338f`（干净检出 `/tmp/g12`；工作仓库同 HEAD）
- 测试文件：`tests/verify/test_gold_labels_20270102.py`（单文件，13 个 test：12 条金标 + 1 条统计项单独断言）
- 期望值：全部为本文件内写死字面量；运行时只用引擎产 actual，不生成 expected

## 一、金标清单（来源 / 类型）

| 编号 | 内容 | 字面量锚点 | 来源 | 类型 |
|---|---|---|---|---|
| G1 | chain7 一类点（S1） | `sell1` L3 down @4016.39；bar/pos/born/struct=8886；conf=8911；terminal=8931；INVALIDATED；chain=7 | 独立标注（S1-R2 + A4b-①） | 正例 |
| G2 | L3 三买（P31） | `buy3` L3 @3813.67；bar=1441；conf=1668；terminal=2148；CONFIRMED | 回归快照 | 正例 |
| G3 | L3 三卖（P30） | `sell3` L3 @3772.56；bar=897；conf=976；terminal=1208；INVALIDATED | 回归快照 | 正例 |
| G4 | L4 三类点（P4 / P23） | P4 `sell3` L4 @3866.11/4531，INV@4970；P23 `sell3` L4 @3890.72/13714，CONF@14226 | 回归快照（锚点为 c7 ★手工金标） | 正例 |
| G5 | PAN 全拒 | `pan_types=9`、`accepted_pan=0`、`pan_rows=0`、拒因 6 `still_in_center` + 3 `not_in_chain`、`g22=0`、`pan_branch_status=UNVERIFIED` | 独立标注（PR2-A4b-②） | 正例 |
| N1 | P5 回抽重入 | `sell3` L4，锚 5408@3936.58，`pullback_reentered`，reentered=2，outcome=expansion，covered_by=7，lv_up=False | 独立标注（c7 + M0） | 反例 |
| N2 | P7 回抽重入 | `buy3` L4，锚 5760@3800.11，reentered=10，outcome=trend_continue，covered_by=None，lv_up=True | 独立标注（c7 + M0） | 反例 |
| N3 | P20 回抽重入 | `buy3` L4，锚 12211@3926.59，reentered=1，outcome=trend_continue，covered_by=None，lv_up=True | 独立标注（c7 + M0） | 反例 |
| N4 | P24 回抽重入 | `buy3` L4，锚 13950@3856.25，reentered=2，outcome=expansion，covered_by=26，lv_up=False | 独立标注（c7 + M0） | 反例 |
| N5 | P26 回抽重入 | `sell3` L4，锚 15633@3923.90，reentered=5，outcome=trend_continue，covered_by=None，lv_up=True | 独立标注（c7 + M0） | 反例 |
| N6 | 3032 旧锚点不得入账 | bar 3032 = 2025-09-17 13:33，low 3866.87；无 signal / 无三类点 review 锚点；所在 L2 down 段 [2993→3033] 终点 3866.87 | 回归快照 | 反例 |
| N7 | 5218 旧锚点不得入账 | bar 5218 = 2025-09-30 13:59，low 3876.09；无 signal / 无 review 锚点；L2 down 段止于 5218@3876.09，L2 up 段起于 5218@3876.09 | 回归快照 | 反例 |
| S1T | S1 终态统计性判定（单独断言） | 首根 `high > 4016.39` 在 8931（4016.70）；8930 未越（4015.79）；born→confirmed=25、born→terminal=45 | 独立标注 | 统计项 |

## 二、复跑结果

```bash
git clone -q /home/trae/chanstruct/repo /tmp/g12 && cd /tmp/g12 && git checkout -q 891338f
cp /home/trae/chanstruct/repo/tests/verify/test_gold_labels_20270102.py tests/verify/
python -m pytest tests/verify/test_gold_labels_20270102.py -q
# 13 passed in 1.54s

python -m pytest -q
# 376 passed in 66.21s
```

- 金标文件：**13 passed / 0 failed**（连续两次运行一致）。
- 全量：**376 passed / 0 failed**（`-13` 后基线 363 passed；`891338f` 上 4 条历史老红已在 `e237f0f` 按 pen_mode 重定金标，现无红）。
- 敏感性反例：把 G1 的 `bar == 8886` 改成 `8887` → `test_g1_chain7_first_class_point` 立即失败（`assert 8886 == 8887`），证明断言真的在核引擎值，不是自证。

## 三、不一致 / 待确认

1. **「S1 一类点 25 根即失效」与账本不符**：25 根是 `born 8886 → confirmed 8911` 的确认滞后；失效终态在 8931（born 后 45 根、确认后 20 根），且由首根 `high > 4016.39` 决定。测试按「首根越锚价」断言，未把 25 写成失效间隔。
2. **G2 / G3 的代表点选择属解释**：发起人清单只写类别「L3 三买 / L3 三卖」，无指定点号。本文件取 19 条账本中第一条 L3 buy3（P31）与第一条 L3 sell3（P30），来源标「回归快照」。若统筹指定其它点（如 P6），需替换字面量。
3. **G4 的 P23 字段来源**：P4/P23 锚点均为 c7 ★手工金标，但四字段（conf/terminal）非手写文档全列，故整组标「回归快照」，未混称独立标注。
4. **N6 / N7 语义按「旧 v9 锚点不得入账」实现**：两 bar 均不在 20 条 signals、也不在 24 条 `third_point_review`；当前账本没有对应四字段记录（反例本就没有）。若发起人原意指「必须存在但被拒」，需改断言。
5. **全量基线口径**：`891338f` 上不再有 4 条老红；此前报告中的「4 failed / 337 passed」是 `1b43cb4` 之前的口径，本文件不引用旧红色数字。

## 四、命令与文件行号

- 测试：`tests/verify/test_gold_labels_20270102.py`
  - G1 [`test_g1_chain7_first_class_point`:85]；G2 [:120]；G3 [:128]；G4 [:136]；G5 [:147]
  - N1–N5 参数表 [`REENTRY_GOLD`:168]（test :178）；N6 [:214]；N7 [:231]；S1T [:107]
- 来源文档：
  - `docs/reports/pr2a4b1_20261229.md:80-98`（S1 四字段）
  - `docs/reports/c7_points_20261231.md:6-40`（19 点 + 5 回抽锚点）
  - `docs/reports/m0_step12_20261231.md:4-5`（M0 四字段与 P7/P20/P26）
  - `docs/reports/pr2a4b2_20261229.md:11-13,66-72`（PAN 9/0/6+3）
  - `docs/reports/a5_20261229.md:24-25,116`（P30/P4 数值与 S1 8931）
