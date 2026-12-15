# 缠论背驰监测内核 v7.0 · 设计文档

日期：2026-11-29
规范：[缠论背驰系统_系统提示词_投放版_v7.0.md](../../../C:/Users/Administrator/Downloads/缠论背驰系统_系统提示词_投放版_v7.0.md)（唯一生效规范）

## 1. 意图与为什么

用户要的是一个**逐根推进的背驰监测内核**，不是买卖点标注器。上一版（`divmon_test/`，v6.0）用
`0.35·幅度 + 0.30·斜率 + 0.20·耗时 + 0.25·位置` 四项加权，其中斜率比与幅度比、耗时比共线；
实测把「只走了前段 15% 距离、速度 66%」的典型背驰判成「增强」，50 个信号里 41 个是结构标注。
本版按 v7.0 重做：`结构 → 力度 → 背驰判定 → 买卖点命名`，因果顺序不可倒置。

## 2. 目标 / 非目标 / 反目标

**目标**
- 每根 K 线、每个在用级别输出一行力度状态（表1），含 `R / r_amp / r_speed / r_ctr / progress / state`。
- 背驰事件流（表2）、买卖点（表3）、最新一根的当下行、诊断统计，五者齐备。
- 所有结构对象带 `confirm_bar`；中枢带 `close_conf_bar`；监测只认 `confirm_bar < t`。
- 可机器验收：公式恒等、分档门控、段实例唯一、前缀一致性、事件密度、结构源占比。

**非目标**
- 不做胜率统计，不宣称确定性涨跌。
- 不重算上游的线段/走势段模块；结构层只作为 v7 参考实现（笔中枢递归）。
- 不做 L2/L3 多级别联立评分（v7 §13.3）。

**反目标**
- 把 `SPEED_DECAY` / `NEUTRAL` 当背驰。
- 把结构源三类点写进信号流（v6 的 82% 标注器复发）。
- 用 `end_bar` 判断对象可用性（前视）。

## 3. 约束

- 输入 K 线为 1 分钟；`level` 与 `period` 严格隔离，周期不参与级别判定。
- 力度公式固定：`R = 0.45·r_amp + 0.35·r_speed + 0.20·r_ctr`，**无独立耗时项**。
- `r_speed ≡ r_amp × (T_b / T_c)` 必须恒等成立。
- `progress < 1` 只允许 `SPEED_DECAY`；生长段永不 `CONFIRMED`。
- 区间套只在 `WEAKENING` 后展开；生长锚只给区间，不给唯一点。
- 无中枢不比较力度，不跨中枢比较。

## 4. 方案（Approaches）

### 方案 A：就地改造 `divmon_test/`（v6 包）
保留 replay/run_backtest 的管线，替换 `force.py` 与 `detect.py`。
- 优点：旧输出格式沿用，改动面看似小。
- 缺点：`contract.py` 的对象模型没有 `confirm_bar/close_conf_bar`，`Center.confirmed_bar` 取的是
  封口段 end_bar；`build_views` 依赖 chanstruct 快照；旧测试与参数（EPS、权重、INSUFFICIENT）会把
  v6 语义带回来。风险正是「上个版本还是不对」的根源。

### 方案 B：改造 `chanstruct/` 结构引擎 + 重写背驰层
复用 `inclusion/fractal/bi`（有 `confirmed_at`），替换 `divergence.py`，新增监测器。
- 优点：结构层成熟，已有测试；真实数据管线现成。
- 缺点：`pivot.py` 是**线段中枢**，不是 v7 要求的类中枢链；`Pivot.confirmed_at` 是「前一段终点」，
  不是 `close_conf_bar`；还要改 types/snapshot/engine/signals/viz 与全部既有测试，回归面大且容易
  把两套级别语义混在一起。

### 方案 C（选定）：新建自包含包 `src/chanbei/`
按 v7 §12 的参考实现结构重写：`structure.py`（包含/分型/笔/类中枢，带 confirm_bar）+
`force.py`（四项度量）+ `monitor.py`（分档判据/段实例/区间套）+ `points.py` + `tables.py` + `cli.py`。
- 优点：v7 语义闭环，旧代码零回归；既能吃自带结构，也能吃上游 `structure.json`（只要带 confirm_bar），
  与 v7 §12「内核可原样套用」一致；验收门槛可独立跑。
- 缺点：新增一套结构实现，需自己保证因果性——用前缀一致性测试兜底。
- 为什么不是 A/B：两者都会把 v6/线段中枢的语义残留带进核心公式，违反 §0.2「如果只做一件事，先把时间语义和公式改对」。

## 5. 设计

### 5.1 结构层（`structure.py`）

- 包含处理：方向由前两根合并 K 线高点决定；向上取高高、向下取低低；合并 K 线在下一根合并 K 线出现时
  `sealed_at` 落定。
- 分型：三根合并 K 线；`confirm_bar = 右侧合并 K 线的 sealed_at`（右侧 K 线出现才成立）。
- 笔：相邻异类分型，间距 ≥5 根（新笔按原始 K 线、老笔按合并 K 线，默认新笔）；一旦异性分型确认且
  间距达标即锁定，之后不再回溯改写终点；`confirm_bar = 终点分型 confirm_bar`。
- 中枢：连续三笔重叠锁定 `ZG=min(high)`、`ZD=max(low)`；后续笔与区间重叠则延伸；第一根完全离开的笔
  为离开段，`close_conf_bar = 离开段.confirm_bar`；无离开段则 `close_conf_bar=None`，不可用于监测。
- 类中枢（3K 重叠）：连续三根合并 K 线重叠，`confirm_bar = 第三根 sealed_at`，用于区间套锚点与终止层。
- 级别：由调用方给 `level`，本实现只用 `L1`（笔中枢近似线段级）与 `L0`（类中枢/笔），不按周期推断。
- 上游结构模式：`chainbei` 可直接加载 `{"bars":[...],"bis":[...],"centers":[...]}`，字段用
  `conf_bar / close_conf_bar`，缺失即拒绝该对象并记原因码。

### 5.2 力度内核（`force.py`）

```
amp = |end_px - start_px|
T   = 段内实际 K 线根数（按索引计数，停牌缺口自然跳过）
r_amp   = amp_c / amp_b
r_speed = (amp_c / T_c) / (amp_b / T_b)      # 必须恒等于 r_amp * T_b / T_c
pen(p)  = up: max(0, high_c - ZG)/(ZG-ZD); down: max(0, ZD - low_c)/(ZG-ZD)
r_ctr   = (1 + pen_c) / (1 + pen_b)
R       = 0.45*r_amp + 0.35*r_speed + 0.20*r_ctr
```

- 边界：`amp_b=0` → `r_amp=r_speed=1` 且 `DEGENERATE`；分母 0 的分项记 1，不置 0。
- 共线禁令：代码里不存在独立的耗时项；构造时断言 `abs(r_speed - r_amp*T_b/T_c) < 1e-9`。
- 分档：`progress<0.3` → `IN_CENTER`；`0.3≤progress<1` 只判 `r_speed`；`progress≥1` 才用 `R`。
- MACD：同级别同参数、同色柱面积比；面积 0 或比值 >20 记 `null`；与 R 一致 `HIGH`，分歧
  `CONFLICT_WARNING`，以 R 为准；柱高递减外推只作用于面积。

### 5.3 监测与状态机（`monitor.py`）

- 每根 t：取 `confirm_bar < t` 的中枢（`close_conf_bar < t`），最新一个作为当前比较对象。
- 比较对：
  - 趋势对：相邻两个同级中枢区间不重叠 → `c` = 后中枢后的同向段，`b` = 两中枢之间的段；
    `c` 必须相对 `b` 创新高/新低，否则降级盘整对。
  - 盘整对：同一中枢的离开段 `c` vs 进入段 `b`；「c 不破中枢」豁免创新高要求。
- 离开段门控：`c.high > ZG` / `c.low < ZD`，按段极值，不按起点。
- 实例键 `f"{level}:{center_id}:{direction}:e{epoch}"`；价格从中枢端点一侧翻到另一侧时 `epoch+1`
  （方向翻转 → 新实例，状态重置）。同一 center 下比较对 `b.idx-c.idx` 未变时复用，避免重复立项。
  `WEAKENING`/`SPEED_DECAY` 各一次；`FALSIFIED` 终态不复判。
- 段结束 = 反向段确认：仅当实例已 `WEAKENING` **且 `progress>=1`** 且 `R_final<0.95` → `CONFIRMED`，
  否则 `FALSIFIED`。`progress<1` 时任何路径都不允许 `CONFIRMED`。
  `NEUTRAL` 只作标签，不参与迁移。
- 表1 每根每个在用级别至少一行；无对象时给 `NO_CENTER / NO_COMPARE_SEG` 行与原因码。
- 表2 只写状态事件（`SPEED_DECAY / WEAKENING / FALSIFIED / CONFIRMED`）。
- 区间套：仅在 `WEAKENING` 时展开；L1→L0 找背驰段内最后一个类中枢；生长锚
  `anchor_growing=true`，只输出 `[anchor_start_bar, now]`；无锚给 `RANGE_CONTRACTED` + 原因码；
  L0 或连续两层收缩即终止。

### 5.4 买卖点（`points.py`）

- 一类：仅 `CONFIRMED` 且来源为 `TREND`，或盘整背驰且级别 ≥ 周线（`QUASI_CONSOLIDATION`）。
  小级别盘整背驰不直接命名一类。
- 次级别一买/一卖（`SUBLEVEL_FROM_CONSOLIDATION`）：盘整背驰 `CONFIRMED` 后，在背驰段区间内
  用 L0 类中枢 + 笔重新定位比较对；只认已走完、`progress>=1`、`R<0.95` 且 `r_amp<1`、`r_speed<1`
  的次级别段，价格取该段终点。低级别盘整背驰因此仍有合法的一类来源，不是“只认趋势”。
- 二类：一类之后反向次级别回抽不创新极值，`div_ref` 指向一类。
- 三类：离开中枢后回抽严格不重回（`>ZG` / `<ZD`）。
  - 背驰源：该中枢的背驰实例曾 `WEAKENING/CONFIRMED` → 写入信号流。
  - 结构源：仅中枢封口结构 → 写 `structure_context` 表，`div_source=STRUCTURE_ONLY`，不进信号流。
- 表3 字段：`t/ts/level/kind/price/div_ref/first_class_source/confidence/falsify`。

### 5.5 输出（`tables.py` / `cli.py`）

`out/v7_result.json`：`table1 / table2 / table3 / now / diagnostics / structure_context / meta`。
CLI：`python -m chanbei run --csv ... --out ...`，以及 `--structure` 直接吃夹具。
另出 `out/v7_report.txt` 供人读（当下行 + 计数）。

## 6. 留给实现者 / 已知边界

- v7 §12 的 `fixture.json/golden.json` 未随规范提供；本次自建夹具与黄金事件做回归，无法复现规范里
  那 19 条外部事件，交付时会明确标注。
- 参考实现未做特征序列线段划分，L1 用笔中枢近似；区间套到笔级为止；不做 L2/L3 联立评分。
- `level_period_map` 默认 L1=线段级，因此盘整背驰不直接命名一类，改由 `SUBLEVEL_FROM_CONSOLIDATION`
  路径命名；如上游把 L1 映射到周线以上，可开启 `QUASI_CONSOLIDATION`。
- 密度门控：本数据 68 个交易日、均值 1.37 条/交易日（规范区间 0.5~10），但 11-11~13、11-17~19
  有连续 3 日字面 0 条；这些日子每日都有有效比较对（大量 `FALSIFIED` / `IN_CENTER`），不是系统空转。
  `verify` 同时输出字面值与“真正无有效比较对”的空转值，门控以空转值为准，并在 JSON 中注明。
- 无 git 客户端，设计文档无法按惯例提交；文件落盘为 `docs/superpowers/specs/`。
