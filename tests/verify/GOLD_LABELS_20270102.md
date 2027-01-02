# 12 条独立金标永久测试（2027-01-02 修订版）

- 基线：`891338f`（父提交 `4dcacf5` 之上继续；工作仓库同 HEAD 口径）
- 测试文件：`tests/verify/test_gold_labels_20270102.py`（单文件，13 个 test = 12 条金标 + 1 条统计项）
- 期望值：全部写死字面量；G2/G3 按规则人工推导，测试以「时间 + 价格」定位，不出现点编号

## 一、金标清单（含「推导依据」列）

| 编号 | 内容 | 字面量锚点 | 来源 | 类型 | 推导依据 |
|---|---|---|---|---|---|
| G1 | chain7 一类点（S1） | `sell1` L3 down @4016.39；bar/pos/born/struct=8886；conf=8911；terminal=8931；INVALIDATED；chain=7 | 独立标注 | 正例 | 人工推导（S1-R2 + A4b-① 手写表） |
| G2 | L3 三买 | `buy3` L3 @3813.67；bar=1441（2025-09-09 09:32）；conf=1668；terminal=2148；CONFIRMED | 回归快照 | 正例 | **人工推导**（见 §2.1） |
| G3 | L3 三卖 | `sell3` L3 @3772.56；bar=897（2025-09-04 13:58）；conf=976；terminal=1208；INVALIDATED | 回归快照 | 正例 | **人工推导**（见 §2.2） |
| G4 | L4 三类点（P4/P23） | P4 `sell3` L4 @3866.11/4531，INV@4970；P23 `sell3` L4 @3890.72/13714，CONF@14226 | 回归快照 | 正例 | 取自引擎输出（回归快照） |
| G5 | PAN 全拒 | `pan_types=9`、`accepted_pan=0`、`pan_rows=0`、6 `still_in_center` + 3 `not_in_chain`、`g22=0` | 独立标注 | 正例 | 人工推导（9 = 6+3，accepted 0） |
| N1 | P5 回抽重入 5408 | `sell3` L4，锚 5408@3936.58，`pullback_reentered`，reentered=2，outcome=expansion，covered_by=7，lv_up=False | 独立标注 | 反例 | 人工推导（c7 锚点 + M0 四字段） |
| N2 | P7 回抽重入 5760 | `buy3` L4，锚 5760@3800.11，reentered=10，trend_continue，covered_by=None，lv_up=True | 独立标注 | 反例 | 人工推导 |
| N3 | P20 回抽重入 12211 | `buy3` L4，锚 12211@3926.59，reentered=1，trend_continue，covered_by=None，lv_up=True | 独立标注 | 反例 | 人工推导 |
| N4 | P24 回抽重入 13950 | `buy3` L4，锚 13950@3856.25，reentered=2，expansion，covered_by=26，lv_up=False | 独立标注 | 反例 | 人工推导 |
| N5 | P26 回抽重入 15633 | `sell3` L4，锚 15633@3923.90，reentered=5，trend_continue，covered_by=None，lv_up=True | 独立标注 | 反例 | 人工推导 |
| N6 | 3032 不得入账 | bar 3032 = 2025-09-17 13:33，low 3866.87 / high 3869.67；与 P4 `[ZD,ZG]=[3867.18,3889.32]` 重叠；无 PAN、无任何 signal；配对正例：4531@3866.11 `sell3` L4 | 回归快照 | 反例 | 取自引擎输出（回归快照） |
| N7 | 5218 不得入账 | bar 5218 = 2025-09-30 13:59，low 3876.09；无 PAN、无任何 signal；配对正例：5302@3885.74 `buy3` L3 | 回归快照 | 反例 | 取自引擎输出（回归快照） |
| S1T | S1 终态统计性判定 | 首根 `high > 4016.39` 在 8931（4016.70）；8930 未越（4015.79）；born→conf=25、born→terminal=45 | 独立标注 | 统计项 | 人工推导（首根越锚价） |

## 二、G2 / G3 人工推导（不从账本抄）

### 2.1 G2：L3 三买

1. **定位**：2025-09-09 09:32 的下跌段终点为 3813.67（bar 1441）。
2. **回抽（封口）段**：seg11，down，1416@3833.14 → 1441@3813.67。
3. **离开段**：seg10，up，1070@3771.91 → 1416@3833.14；终点 3833.14 越过中枢 ZG 3782.78。
4. **中枢级别/区间**：该离开段属于 L3 中枢（seg 8–10），`ZD=3771.91 / ZG=3782.78`。
5. **未回到中枢区间**：回抽终点 3813.67 > ZG 3782.78，未跌回 [ZD,ZG]。
6. **结论**：回抽不破 ZG → `buy3`，点级别 = 中枢级别 = **L3**。
7. **确认**：`max(封口段 c1=1493, 所在 rung c1=1668) = 1668`。
8. **终态**：失效线 ZG；确认后 480 根窗口 1669–2148 内最低 3794.06 > 3782.78 → 无失效，`CONFIRMED`，`terminal=2148`。

测试同时复核：离开段终点 > ZG、回抽终点 > ZG、`source.edge == ZG`、窗口最低 > ZG。

### 2.2 G3：L3 三卖

1. **定位**：2025-09-04 13:58 的上涨段终点为 3772.56（bar 897）。
2. **回抽（封口）段**：seg6，up，838@3733.34 → 897@3772.56。
3. **离开段**：seg5，down，480@3868.39 → 838@3733.34；终点 3733.34 跌破 ZD 3828.68。
4. **中枢级别/区间**：该离开段属于 L3 中枢（seg 3–5），`ZD=3828.68 / ZG=3868.39`。
5. **未回到中枢区间**：回抽终点 3772.56 < ZD 3828.68，未涨回 [ZD,ZG]。
6. **结论**：回抽不破 ZD → `sell3`，点级别 = **L3**。
7. **确认**：`max(封口段 c1=931, 所在 rung c1=976) = 976`。
8. **终态**：失效线 ZD；确认后首根 `high > 3828.68` 为 1208 → `INVALIDATED`，`terminal=1208`。

测试同时复核：离开段终点 < ZD、回抽终点 < ZD、`source.edge == ZD`、首根越界 = 1208。

> 两条测试均只用时间 + 价格定位（`_locate(dt, price)`），全文不出现 P31/P30 点编号。

## 三、N6 / N7 两层断言与配对正例

### N6 · 3032

- **层 1（盘整背驰）**：`signals` 中不存在 `bar==3032` 且 `kind in (pan_watch, PAN)` 的行。
- **层 2（任何已入账信号）**：`signals` 中不存在 `bar==3032` 的任何行（含一类/二类/三类）。
- **理由**：3032 的 K 线区间 `[low, high]=[3866.87, 3869.67]` 与 P4（L4）的 `[ZD,ZG]=[3867.18, 3889.32]` **重叠**（最低价 3866.87 低于 ZD 0.31 点，最高价 3869.67 ≥ ZD）；按发起人 2027-01-02 裁定「`low <= ZG` 且 `high >= ZD` 即中枢内、ε=0」，该 K 线算中枢内，不是回抽终点。
- **断言字面量**：`low=3866.87`、`high=3869.67`、`ZD=3867.18`、`ZG=3889.32`，并断言 `low <= ZG and high >= ZD`、`low < ZD`。
- **配对正例**：同一中枢之后的 L4 卖三在 **4531 @3866.11**（2025-09-25 14:32），且 `4531 > 3032`；测试断言该 sell3 的 `edge == 中枢 ZD`。

### N7 · 5218

- **层 1（盘整背驰）**：`signals` 中不存在 `bar==5218` 且 `kind in (pan_watch, PAN)` 的行。
- **层 2（任何已入账信号）**：`signals` 中不存在 `bar==5218` 的任何行。
- **理由**：5218 所在活动中枢为 L3 `[DD,GG]=[3855.04,3898.71]`（`ZD,ZG=[3876.09,3880.09]`）；`low=3876.09 = ZD`、`high=3877.31 ∈ [ZD,ZG]`，是中枢内 K 线，且 5218 是离开段 seg66 的起点，不是回抽终点。
- **配对正例**：同一中枢的 L3 买三在 **5302 @3885.74**（2025-10-09 09:53）；回抽段 seg67 终点 5302@3885.74 > ZG 3880.09，测试断言 `5302 > 5218` 且 `edge == ZG`。

## 四、复跑结果

```bash
git clone -q /home/trae/chanstruct/repo /tmp/g12 && cd /tmp/g12 && git checkout -q 891338f
cp /home/trae/chanstruct/repo/tests/verify/test_gold_labels_20270102.py tests/verify/
python -m pytest tests/verify/test_gold_labels_20270102.py -q   # 13 passed in 1.57s
python -m pytest -q                                             # 376 passed in 64.95s
```

- 金标文件：**13 passed / 0 failed**（连续两次一致）。
- 全量：**376 passed / 0 failed**（去掉新增 13 条后 363 passed；`891338f` 已无历史 4 红）。
- 敏感性：把 G2 的 `price 3813.67` 改成 `3813.68` → `_locate` 立即定位失败；把 G1 的 `bar 8886` 改成 `8887` → 断言失败。证明断言核的是引擎值。

## 四之二、只读问答（2027-01-02 裁定口径）

① **PAN 的 `still_in_center` 用哪个区间、是否 ε=0**
- 区间：源中枢 C 的 `[ZD, ZG]`。代码取 `B.zg / B.zd`，判定 b 段（range）是否同向越出：`b_side = "up" if bp["hi"] > B.zg else ("down" if bp["lo"] < B.zd else None)`，`b_side != want` 即 `still_in_center`。
- ε=0：是严格比较，只用 `>` / `<`，无 ATR/百分比容差；等于边界（`hi == ZG` 或 `lo == ZD`）不算越出，仍归 `still_in_center`。
- 证据：[divergence_a6.py:488-504](file:///home/trae/chanstruct/repo/src/chanstruct/divergence_a6.py#L488-L504)；原因码登记 [:499-500](file:///home/trae/chanstruct/repo/src/chanstruct/divergence_a6.py#L499-L500)。注意：它比较的是**线段 hi/lo 与边界**，不是逐根 K 线的 `low<=ZG && high>=ZD`。

② **`outcome` 守卫（定理二）用 `[ZD,ZG]` 还是 `[DD,GG]`**
- 用 **`[DD,GG]`**：`_overlap_ddgg` 取 `p.dd / p.gg`，判 `not (b_dd > a_gg or b_gg < a_dd)`（含边界相接）。
- 证据：[outcome.py:26-34](file:///home/trae/chanstruct/repo/src/chanstruct/outcome.py#L26-L34)；`assert_outcome_contract` 在 [:114](file:///home/trae/chanstruct/repo/src/chanstruct/outcome.py#L114) 与 [:122](file:///home/trae/chanstruct/repo/src/chanstruct/outcome.py#L122) 调用该函数；口径说明 [:8-9](file:///home/trae/chanstruct/repo/src/chanstruct/outcome.py#L8-L9)。
- **与裁定不一致**：若「在中枢内」统一按 `[ZD,ZG]`，则 outcome 的定理二仍是 `[DD,GG]`。按要求**只报不改**。
- 旁证：`_reentries`（回抽重入诊断）用的是 `[zd,zg]`，`hi >= zd and lo <= zg`，ε=0（[outcome.py:54](file:///home/trae/chanstruct/repo/src/chanstruct/outcome.py#L54)）。

## 五、不一致 / 口径歧义（不自裁）

1. **「S1 一类点 25 根即失效」仍与账本不符**：25 是 born 8886→confirmed 8911 的确认滞后；terminal 8931 为 born 后 45 根、确认后 20 根，由首根 `high > 4016.39` 决定。
2. **outcome 的定理二仍用 `[DD,GG]`**：与 2027-01-02「中枢内按 `[ZD,ZG]`」的裁定不一致（见 §四之二 ②）；本轮未改代码，交统筹裁定是否统一。
3. **N1–N5 断言语义收窄**：为保持「人工推导」纯度，删除了上一版从引擎抄的 `depart_rung / pullback_rung / pullback_dir / pullback_confirmed_at / gap`，只保留 c7 锚点 + M0 四字段。若需继续锁这些字段，应改标「取自引擎输出（回归快照）」。
4. **G4 四字段**：P4/P23 锚点为 c7 ★手工金标，但 conf/terminal 非手写文档全列，故整组仍标「取自引擎输出（回归快照）」，未混称独立标注。
5. **N7 代码未改**：其理由仍写 `[DD,GG]`；按新定义 5218（low=3876.09=ZD、high=3877.31≤ZG）同样满足 `[ZD,ZG]` 重叠，故结论不变。本轮只按要求改 N6。

## 六、文件与行号

- 测试：`tests/verify/test_gold_labels_20270102.py`
  - G1 [:116]；S1T [:137]；G2 [:149]；G3 [:183]；G4 [:217]；G5 [:230]
  - N1–N5 参数表 [:251]（test [:261]）；N6 [:293]；N7 [:329]
- 来源文档：
  - `docs/reports/pr2a4b1_20261229.md:80-98`（S1 四字段）
  - `docs/reports/c7_points_20261231.md:6-40`（19 点 + 5 回抽锚点）
  - `docs/reports/m0_step12_20261231.md:4-5`（M0 四字段与 P7/P20/P26）
  - `docs/reports/pr2a4b2_20261229.md:11-13,66-72`（PAN 9/0/6+3）
  - `docs/reports/a5_20261229.md:24-25,116`（P30/P4 数值与 S1 8931）
