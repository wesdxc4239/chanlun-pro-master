# ChanOps 单页 Demo 审核与修复方案 v0.1

审核日期：2026-12-26
审核对象：`D:\Users\hp\Desktop\MouseWithoutBorders\_买卖点 单页演示.zip`
解压目录：`C:\Users\hp\Documents\deepseek-harness\default-workspace\chan-analysis\review_demo_20261226\AMON-d6perh3s\out\demo\`

## 0. 结论

**不通过，且不建议在当前单页上继续打补丁。**

这不是“某个笔或某个中枢算错了”，而是四个同时存在的问题：

1. **级别身份错误**：三张图（日线/30m/5m）共用同一套 1m 结构，只是重新映射到不同周期的 K 线上；日线图上的大量 1m 笔、线段甚至落在同一根日 K 内。
2. **线段链不连续**：5m 线段不是一条连续、交替的链，出现断开、相邻同向、端点价格不一致；由线段派生的走势段、中枢、背驰和三买三卖因此全部失去输入前提。
3. **高一级走势段不完整**：`upper` 只到最后 raw bar 8904，后面 7416 根（45.4%）没有任何高一级对象；且它来自只应做审计的 `level_chain`，与已决定的 A1/PivotBuilder 结构源不一致。
4. **证据/状态/回放没有形成单一可复核链**：`CONFIRMED` 背驰同时带 `r_area>1`、`macd_half_ok=false`；回放可见性用早于结束的 `c1`，极值又用全样本。页面在视觉上已经展示出“结构 + 证据 + 操作结论”，但三者不能互相证明。

因此，v0.2 的目标不是“多修几个点”，而是把系统收成一条可计算的链：

```
原始数据快照 → 单一结构引擎 → 单一证据内核 → 单一结论/回放 → 页面
```

页面只负责展示这条链，不再复制结构、不再把 1m 对象投影成日线结构、不再用辅助指标冒充必过条件。

---

## 1. 全部错误点标记

### P0 — 阻断项（修好前不得称为结构/背驰 demo）

| ID | 发现 | 客观证据 | 必须动作 |
|---|---|---|---|
| **P0-1 级别身份** | 三面板 `bi/seg/rung/upper` 的 `s1/e1/sp/ep` 数组完全相同：bi 1466、seg 155、rung 17、upper 2；`pivots` 也都是 26 个。所谓“日线/30m/5m”，只是把同一套 1m 对象重新映射到不同周期的 K 线。 | `demo_data.json:38,21005,46256`（三面板数据）；`demo_data.json:15-22`（结构计数）；HTML `chanops_demo.html:136` 明说“全部由 1 分钟聚合”。 | 每个级别必须由该级别自身的数据和结构规则生成；只保留一套结构轴。若保留周期投影，必须改名为“1m 结构在日 K 上的投影”，且不得称为日线/30m 结构。 |
| **P0-2 线段链** | 5m `seg` 有 **9 处断开、7 对相邻同向、9 处端点价格不一致**。例如 seg 6 down 897→938 价 3772.56→3732.84，seg 7 down 950→974 价 3773.39→3745.31（gap 12）；seg 105 up 11658→11706 价 4014.29→4021.12，seg 106 up 11793→11862 价 3961.74→3984.25（gap 87，且同向）；seg 81→82 gap 21 且方向相反。 | 数据：`demo_data.json:93312/93324`、`94500/94512`、`94848/94860`；日线映射后同样断裂（`18330/18342` 等）。审计输出：`verify_demo_output.txt` 的 P0-3。 | 线段生成器必须对链不变量做硬断言：`next.start == prev.end`、端点价一致、方向交替、无未完成段。任一不满足，输出 `NA` 并阻止下游中枢/背驰计算，不能把断裂链继续画成结构。 |
| **P0-3 高一级覆盖与来源** | `upper` 只有 2 段，最后 `e1=8904`；`meta.bars=16320`，`7416` 根（45.4%）没有高一级对象。`meta.levels` 又写明 `upper` 使用“`level_chain` 把走势段当笔再切段”，但 `level_chain` 已被治理为**仅审计**，不是主账本。 | `demo_data.json:21,27,95318-95342`；HTML `:574` 把 `P.layers.upper` 直接绘制。 | 高一级走势段改由 A1/PivotBuilder 的规范上级构造器生成；不完整时明确显示“未覆盖”，不能默默画半段。删除 `level_chain` 生产输出路径。 |
| **P0-4 背驰证据自相矛盾** | 5 个 `divergences` 全为 `state=CONFIRMED`、`action=震荡买点`；其中 4/5 同时有 `r_area>1`、`macd_half_ok=false`（`r_area`：1.273/0.359/1.420/2.093/1.065；`macd_half_ok`：false/true/false/false/false）。页面又说“面积比只是 MACD 辅助门，不参与是否背驰”，导致“确认”状态无法由输出自身证明。 | `demo_data.json:95994-96002`、`:96047-96055`、`:96112-96120`、`:96177-96185`、`:96230-96238`；HTML `:748`。 | 先写死 v9 判定真值表，区分**必过门/辅助诊断/仅展示**。`CONFIRMED` 只能用必过门生成；`r_area/macd_half_ok` 的“辅助”身份必须在输出 schema、页面和测试中一致；当前源码不在包内，所以本项在复跑源码前不能解释为“算法正确”。 |
| **P0-5 回放未来函数** | `objVisible` 以 `c1` 判断早期回放可见性，但 `upper 1` 的 `c1=3485 < e1=3966`，14 个 `bi` 也有 `c1<e1`；`drawKeyPoints` 用全样本最高/最低，`conclusionAt` 只按 `s1<=cursor` 过滤。回放可能先显示未确认对象，或显示全样本极值。 | HTML `:348,504,244-247`；数据 `demo_data.json:93312-93323,95318-95329`。 | 每个对象必须有 `confirm_index`，回放只允许 `cursor >= confirm_index`；极值、结论、列表全部按同一 `as_of` 快照计算；禁止全样本 `Math.max/Math.min`。 |
| **P0-6 源码不可复跑** | zip 只有 `chanops_demo.html` 与 `demo_data.json`，没有生成 JSON 的源码、没有 CSV、没有测试；健康页的 `_work/sh000001_1m.csv` 不在归档内，`sha256` 和 338 项统计都无法复验。 | 归档目录实际只有两文件；`demo_data.json:96650-96652` 指向不存在的 CSV；HTML `:800-805` 健康区。 | 交付必须含：源码、固定依赖、输入 CSV/下载哈希、`config_hash`、构建命令、生成的 `demo_data.json`、一次可跑测试。先交“可复跑包”，再谈 demo 验收。 |

### P1 — 正式 demo 前必须处理

| ID | 发现 | 证据 | 修复 |
|---|---|---|---|
| **P1-1 标的名称错误** | 页面把 `002268.SZ` 写成“顺络电子”；002268 是电科网安，顺络电子是 002138。 | HTML `:121,188,192,820`。 | 从行情源取 symbol→name 映射；禁止手写；至少覆盖“代码/名称/交易所”一致性检查。 |
| **P1-2 数据来源缺口** | 包内无 `_work/sh000001_1m.csv`，`health` 的 sha256 与 68 天/16320 bars 不能独立重现。 | `demo_data.json:96650-96652`；`verify_demo_output.txt` P1-1。 | 在交付包内放样本 CSV 或可下载 URL + 哈希；`health` 显示“已复验/仅声明”；没有数据时页面进入 `DATA_MISSING`，不要继续画图。 |
| **P1-3 三类点证据不足** | 25 个 `third_points` 只有 `kind/price/edge/src1/center/dt/gap`，没有级别、离开段/回抽段构件、确认时间；`gap` 最小 0.0898，可能把极小偏离当成有效三类点。 | `demo_data.json:96278` 起；`audit_tp.py`。 | 三类点必须输出 `center_id, same_level, leave_seg_id, retrace_seg_id, center_zg/zd, confirm_index, gap, gap_atr`；确认后才能出现；同一级别不要用 `SL2` 文字替代。 |
| **P1-4 结构统计不可核** | 卡片称 `rung_centers=15`、`lead_segs=18`，但 JSON 没有 `rung_centers`/`lead_segs` 明细数组；`trends` 26 条全部是单中枢盘整，趋势维度实际没有独立输出。 | `demo_data.json:21-22`；`verify_demo.py` 输出 `rung_centers_explicit_array=false`、`trend_center_counts=[1]`。 | 每个统计数必须有对应对象数组或从对象实时计算；`trends` 要么删掉，要么输出真实趋势分组及规则来源。 |
| **P1-5 Demo 名称/标的错配** | 当前数据是 sh000001 2025-09-01~2025-12-11，不是用户要求的 002268 2026-12-09~12-15；页面 banner 有披露，但 `meta.name` 仍是口号“区间套内部同样衰竭”。 | `demo_data.json:3-11`；HTML `:121,218`。 | 交付前固定一个明确标的与区间；`meta.name` 存证券简称；口号移入说明文案。 |
| **P1-6 页面信息架构** | 三张 360px 固定高度图并排；默认勾选笔/线段/走势段/高一级走势段/中枢/背驰/三类点/编号全部 8 层；日线图中 1399/1466 笔、105/155 线段因 `e<=s` 被跳过，视觉上仍像“满结构”。移动端虽然改单列，但内容未重新排序。 | HTML `:59,66,136-145,574-577`。 | 不做三图复制：单主图 + 级别切换器；默认只显示线段/中枢/当前信号；笔和高一级按缩放/开关显示；证据进入右侧抽屉；统一信息层级。 |
| **P1-7 颜色/状态语义** | CSS 红涨绿跌，页面又把 `buy` 标绿、`sell` 标红，三角/点/背驰可能同色；`CONFIRMED` 与“历史信号”没有拆分。 | HTML `:555-560`、`:748`；JSON `state` 字段。 | 状态与方向分开配色：方向（买/卖）固定 token；确认状态用边框/徽标/文字；历史事件与当前可操作事件分开，不允许颜色承担两个含义。 |
| **P1-8 文案/术语** | `invalidation` 写“若价格突破 3866.87 向下则本背驰失效”，应为“跌破”；`level` 同时出现 `SL2`、“第 1 级”、“线段级别 + 1”等写法，没有统一注册表。 | `demo_data.json:96029`、`:24-27`；HTML `:748`。 | 术语表 + schema 枚举；文案由后端模板生成；`level_id/level_name/component_level` 三元组统一。 |

### P2 — 可后置，但应进验收清单

- **P2-1** `meta.period="1m 聚合"` 与三面板周期名不一致；在 UI 顶部明确“基期 1m，展示周期是投影还是独立结构”。
- **P2-2** 当前结论写“无满足条件买卖点”，同时有 5 个历史 `CONFIRMED`；建议改为“当前无新信号 / 历史已确认 5 个”，并把时间/确认索引放到卡片。
- **P2-3** `trends` 没有独立建树意义时删掉，避免用户把 26 条盘整分组误看成趋势结构。

---

## 2. 根因：为什么“修参数”没用

1. **结构层的级别是假的**。`meta.levels` 把 `seg_center`、`rung`、`upper` 定义成不同叫法，但三面板共用同一套 `s1/e1/sp/ep`；因此不是“级别计算略有误差”，而是消费者拿到的是同一个对象。任何背驰/三买三卖只要引用了这个对象，都会继承错误。
2. **链式结构没有输入闸门**。线段链断裂时仍然继续算 `rung`、`center`、`div`、`third_point`，导致错误被放大成“看似丰富的结构”；这就是为什么页面信息越多，越难判断哪个结论是真的。
3. **展示层承担了判定层的工作**。页面把 `CONFIRMED`、`震荡买点`、`历史信号`、辅助指标、回放状态同时摊在一个高密度面版中；用户没有“当前结论 / 依据 / 未覆盖”的层级。UI 不是美观问题，是证据架构问题。
4. **审计和发布混用**。`level_chain` 变成 `upper` 的生产来源、无源码包、无原始 CSV、无确认索引，让“可复核”变成口头声明。

---

## 3. 精简一半、效果提升的方案（v0.2）

### 3.1 只保留一条主轴

```
raw snapshot → canonical structure engine → A1 pivots → evidence kernel → verdict → view
```

- **canonical structure engine**：一个输入一个输出；每个对象带 `level_id, level_name, parent_id, s/e, sp/ep, confirm_index, is_final`。
- **链不变量在生成时断言**：连续性、方向交替、端点价格一致、无未来确认；任何不变量失败就返回 `NA`，下游不得计算。
- **级别登记表**：`level_id` + `level_name` + `component_level` + `parent_level`；禁止字符串 `SL2/第1级/线段级别+1` 混用。具体名字以项目口径文档为准，本报告不改原文定义。
- **高一级走势段**：只接 canonical upper builder；`level_chain` 只做独立审计报告，不出现在 demo 的 `layers` 里。
- **删除另一条路径**：不保留“旧的 1m 结构 + 新的级别视图”并行；只有一个结构源、一个 pivot 源、一个证据源。

### 3.2 背驰/三类点：先真值表，后页面

- v9 的每一条检查写成显式结构：
  - `required`: 必须通过的有哪些；
  - `diagnostic`: 只展示不改变 verdict 的有哪些；
  - `evidence`: 输入、分位、段端点、确认索引；
  - `verdict`: `CONFIRMED | OBSERVING | REJECTED | NA`。
- 只有 `required` 全通过，`state` 才能是 `CONFIRMED`；辅助指标不参与“确认”时，UI 不应把它排在必过证据前面。
- `third_points` 必须有离开段、回抽段和同级别关系，不能只存一个点价格。
- 每个输出保存 `as_of` 和 `snapshot_hash`，回放只能取该快照之前且确认索引之前的状态。

### 3.3 数据合同（比页面更优先）

每次 demo 包必须包含：

```text
source/                原始 CSV 或下载脚本 + 哈希
src/                   结构、证据、view 三层源码
tests/                 invariant + golden + replay + negative tests
out/demo_data.json     带 schema_version / config_hash / snapshot_hash
out/chanops_demo.html  只读展示
```

`health` 必须区分：`REPRODUCED`（本包可复跑）、`DECLARED`（只有声明）、`DATA_MISSING`。当前状态是 `DATA_MISSING`，不应该继续展示完整结构。

### 3.4 页面重构：从“三张图”改成“一主一辅”

**布局：**

```text
┌──────────────────────────────────────────────────────────────┐
│ ChanOps  sh000001 上证指数   级别：走势段 ▾   截至：2025-12-11 │
│ 数据状态：已复跑/仅声明    回放：关 ▾     提示：实验版候选       │
├──────────────────────────────────────────────┬───────────────┤
│                                              │ 当前结论       │
│   主图：K + 线段 + 中枢 + 当前确认信号       │ CONFIRMED 0   │
│   （默认只开 2-3 层；点击图例再展开）        │ 历史事件 5    │
│                                              │ 未覆盖：无    │
│                                              ├───────────────┤
│                                              │ 选中信号       │
│                                              │ 离开段/回抽段  │
│                                              │ 必过门/诊断项  │
├──────────────────────────────────────────────┴───────────────┤
│ 证据表（按时间倒序） | 仅显示当前级别 | 可导出/展开原始证据    │
└──────────────────────────────────────────────────────────────┘
```

**改动清单（直接删除，不再增加）：**

- 删除三张并排 360px 图 → **一张主图 + 级别切换器**（切换级别时才重算对应结构，不用同一套对象偷换）。
- 默认图层收缩到 **线段 + 中枢 + 当前信号**；笔、高一级、编号、三类点作为“更多”展开。
- 删除顶部重复卡片和免责限声明堆叠；把“实验版/未接生产”放在固定徽标，不影响阅读。
- 把所有“证据/健康/回放”收进底部和右侧抽屉，不占用主图。
- 买/卖颜色与涨/跌颜色分离；状态用徽标，不用颜色隐式表达。
- 空状态、数据缺失、NA、未覆盖要有专门视觉状态，不能用“没有画出来”代替。
- 图表高度改为响应式 `clamp(420px, 60vh, 720px)`；默认只绘制可见对象，移动端一格；标签在缩放级别足够时才显示。

---

## 4. 最可能翻车的 3 个反例（及可检验证据）

### 反例 A：线段链断裂，却被下游当成结构

**现象**：seg 6→7 相隔 12 根，seg 105→106 相隔 87 根且同向；seg 106 起点 3961.74 不是 seg 105 终点 4021.12。

**为什么翻车**：走势段、线段中枢、背驰、三类点都以 seg 为输入；链断裂后，下游不是“误差”，而是无定义。页面仍画出漂亮的折线，用户会误把不连续链当线段结构。

**可检验证据**：`verify_demo.py` P0-3 输出；`audit_seg_gaps.py` 可列出全部 9 处 gap / 7 对同向 / 9 处价格不衔接。修复后要求：`gaps=0, same_direction=0, price_mismatch=0`；每个新增 seg 必须使断言通过。

### 反例 B：日线/30m/5m 是同一套 1m 对象，高一级只覆盖 45.4%

**现象**：1d 的 1399/1466 笔、105/155 线段 `s==e`；30m 的 940/1466 笔 `s==e`；5m 的 38/1466 笔 `s==e`。`upper` 最后到 raw bar 8904，剩余 7416 根无对象。

**为什么翻车**：用户切到“日线”以为看日线结构，实际看到的是被日 K 折叠的 1m 对象；高一级视图在半途静默结束，但页面右侧仍给“当前结论”，会让人把“没有数据”误读为“没有结构”。

**可检验证据**：`verify_demo.py` P0-1/P0-2/P0-4；或直接跑 `audit_collapse.py`。修复后要求：每个周期有独立 `structure_id` 和独立计数，三面板 `layer_sig` 不再全等；`upper_last_e1 == bars` 或页面显式显示 `coverage: 45.4%, NOT_READY`，不得静默。

### 反例 C：`CONFIRMED` 背驰 + `macd_half_ok=false`，以及回放显示未来对象

**现象**：5 个 `CONFIRMED` 中 4 个 `r_area>1` 且 `macd_half_ok=false`；`upper 1` 的 `c1=3485` 早于 `e1=3966`，14 个 `bi` 亦如此；`drawKeyPoints` 用全样本极值。

**为什么翻车**：用户看到“确认”会当已经过关的历史信号；回放本应演示“逐根不看未来”，却可能按确认前的索引和全样本极值展示，形成回测幻觉。

**可检验证据**：`verify_demo.py` P0-5；`audit_c1.py`；HTML `:348,504` 静态检查。修复后要求：必过门失败的信号不得 `CONFIRMED`；`confirm_index >= e1`（或明确的确认策略）对所有对象成立；回放中任一时点，所显示对象、极值、结论都只由 `cursor` 之前数据计算。

---

## 5. 验证证据（当前可直接复跑）

```powershell
cd C:\Users\hp\Documents\deepseek-harness\default-workspace\chan-analysis\review_demo_20261226
python verify_demo.py
```

当前输出 `verify_demo_output.txt` 关键摘要：

```text
P0-1 1d/30m/5m carry identical s1/e1/prices for bi/seg/rung/upper
P0-2 1d panel has 1399/1466 bi and 105/155 seg with s==e
P0-3 seg layer has 9 gaps and 7 consecutive same-direction pairs
P0-4 upper coverage stops at raw bar 8904/16320; 7416 bars (45.4%) uncovered
P0-5 4/5 CONFIRMED divergences have r_area>1 and/or macd_half_ok=false
P1-1 health.sha256 cannot be reproduced: source CSV is not included
P1-2 HTML labels 002268.SZ as 顺络电子
P1-3 meta.name is a slogan, not the instrument name
8 failure categories; exit 1 means the demo is not accepted.
```

另有两个已核查的正向结果，说明不是“所有东西都坏”：

- 30m/1d OHLC 由 5m 聚合的校验通过（`ohlc_aggregation_30m_from_5m_ok=true`、`ohlc_aggregation_1d_from_5m_ok=true`）。
- 数据日期、bar 数、MACD `hist=2*(dif-dea)` 基本面能对上；问题集中在**结构层、级别身份、证据和展示**，不是原始价格聚合。

修复完成后，验收命令必须是：

```text
python verify_demo.py                # exit 0
python verify_demo.py --strict       # 新增 invariant/golden/replay/negative 测试也必须全过
```

且验收不只看 exit 0，还要看输出中的计数：`0` 个断裂、`0` 个同向相邻段、`100%` 覆盖或显式 `NA`、`0` 个必过门失败却 CONFIRMED、`0` 个 `c1<e1` 可见对象。

---

## 6. 现在就应该做的顺序

1. **先停表**：不在当前 HTML 上继续堆图层/文案；保留现有 zip 作为审计快照。
2. **先交可复跑包**：源码 + CSV/哈希 + 生成脚本 + `verify_demo.py` 可独立跑；没有它，不再讨论“结果对不对”。
3. **先修结构闸门**：级别身份、线段链、上层覆盖；不通过 invariant，不出 JSON。
4. **再修证据内核**：真值表、`CONFIRMED` 生成条件、确认索引、回放；把 `r_area/macd_half_ok` 的必过/辅助身份写死。
5. **最后换页面**：单主图 + 级别切换 + 右侧结论 + 底部证据；删三图复制和默认全图层。
6. **交付时必须附 3 个反例测试**：断裂链、级别投影覆盖、回放未来函数；每个测试必须在旧实现上失败、在新实现上通过。

只要 3–6 完成，当前 demo 的信息量会少一半以上，但用户能真正看到：**我选的是哪一级、这条线段是否连续、中枢是否有效、背驰哪些门通过、当前结论是否是历史/实时**。这比现在多画 8 个图层更有价值。
