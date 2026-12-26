# ChanOps 系统层审核与修复方案（chanstruct-main）

- 审核对象：`C:/Users/hp/Downloads/chanstruct-main.zip`（sha256 `c6522ceebdf7557aa06602d1cec1b712f459e4e9db209fa748538f00683d05b1`，解压于 `repo/chanstruct-main`，10,341 行 Python）
- 对照口径：`缠论Agent_口径与计算说明 v2.1`（下称「口径」）、缠论原文（第 17/18/20/33/44/61/62/65/67/71/77/78 课）
- 对照输出：`source/demo_data.json`（sha256 `60e4628d…`，2026-12-26 09:54 生成，config_hash `5f979a753f24a96e`）
- 审核方式：直接运行代码库复算。`pytest tests` 基线 **89 passed**；`python system_audit.py` **45 项断言：PASS 9 / FAIL 36**（输出见 `system_audit_output.txt`）。
- 边界：无 git 历史；无 `build_demo.py`；无其它标的/周期样本；`src/chanbei/` 只做结构与依赖审查（未逐行复算）。所有结论均给到「文件:行号 + CHK 断言码」。

---

## 0. 结论摘要

**demo 的错误不是「demo 脚本写错了」，而是系统层四个真相源并存、字段语义被跨模块误用、状态/时点能力缺失、测试把旧方言锁成基线。** 只修页面或只修某一个函数，会把矛盾推到下一层。

五个最关键事实（全部可复算）：

1. **一套数据、三套背驰结论**：`ChanEngine` 自带 `divergence.py + signals.py` 在同一份数据上产出 **74 条背驰 / 45 个信号（buy3+sell3 = 0）**；`divergence_v9.py` 产出 **6 条背驰**（段含 tent）或 **5 条**（仅确认段）；demo 的 5 条「震荡买点」= `PivotBuilder` 中枢 + `v9.detect_divergences` 的**第三种拼装**，由库外脚本完成（CHK-040/005/006/045）。
2. **中枢字段 `leave_seg` 被误当「离开段」**：`PivotBuilder` 的 `leave_seg` 是**封口/回抽段**（`leave_seg == third_point.seg`，25/25；tests 明确锁定），24/25 并不沿自身方向越出中枢边界。下游把它当背驰离开段，直接造成 demo 5/5「震荡买点」实为三买回抽段（CHK-033/034/041/044）。
3. **结构链断层 + 无门禁**：线段 **9 处断链、7 处同向相邻**（`segment._drain` 丢弃「连接笔」）；走势段边界 **9 个切点切穿 8 个中枢**（PivotBuilder 文档明确允许跨走势段，与口径 D1 相反）；高一级走势段 **cov 只到 bar 8904（缺 45.1%）**，且同一函数两条路径返回 1 段 / 2 段（CHK-010/011/025/026/030/031）。
4. **状态/时点能力缺失**：`Signal` 没有 `state/invalidated_at`；`DivergenceV9` 的 `CONFIRMED` 只看 `confirm_bar` 是否存在（4/5 未过自身 MACD 门），5/5 后来都跌破失效价仍显示已确认；`Engine` 没有 `stateAt(cursor)`，只有全量快照，且 `load_state` 存了 snapshot 却不用、每次重放 16320 根（CHK-042/043/050/051/052）。
5. **89 passed 是「锁住缺陷的绿」**：`tests/test_rungs.py:95` 断言中枢必须跨走势段；`test_pivot.py:69` 锁定 `leave_seg` 是三类点封口段；`tests` 没有一条真实数据链不变量测试。系统没有 `gates`，`level_chain` 的 invariants 直接写死 `"ok": True`（CHK-053/054/059/060/061/062）。

### 根因拓扑

```
            口径 v2.1（L1–L4 / D1–D5 / 禁 3+3 / 零宽允许）
                          │ 未落到代码；测试反向锁定旧方言
                          ▼
K线─包含─分型─笔─┬─► 线段 SegmentBuilder ──(9 断链 / 7 同向)──► RungBuilder(3-3 + _normalize 静默覆盖)
                 │        │                                              │
                 │        ▼                                              ▼
                 │   PivotBuilder(跨段 / leave_seg=封口段 / 原始极值 vs 端点价双源)
                 │        ├──────────────► ThirdPoint 25 ────────────────┐
                 │        ├──────────────► Engine.divergence.py ─► 74 div / 45 sig (0 三买)
                 │        └─(库外适配)──► divergence_v9.force_ratio ─► 5 条「震荡买点」
                 │                                   ▲                      │
                 └─► level_chain(审计即生产) ─► upper 1/2 段、cov 8904   │
                                                                         ▼
库外 build_demo.py（不在库）＋ level_chain 拼装 ──► demo_data.json ──► 前端 conclusionAt（回放泄漏）
```

### 对上一份《demo 审核报告》的两处校准（重要）

上一份报告在「输出层事实」上成立，但两条归因在 v2.1 口径下不成立，本方案据代码实算更正：

| 上一份结论 | 实算与口径 | 正确表述 |
|---|---|---|
| 反例1：10-13 低点 3800.11 被「包含处理方向」吞掉 | `inclusion.merged[4638]` 的 low 仍是 3800.11、`low_src=5760`；顶部 M4637 与底部 M4638 中心相邻（gap=1 < `bi_min_fx_gap=2`），`can_form=False`，笔 517 止于 3836.91 | 不是包含处理吞极值；是**结构端点跳过 V 型极值**（口径 §3.4 明确合法）。真正的问题是系统**没有把「结构端点」与「区间极值/风控极值」分成两个字段**：PivotBuilder 用 `_ext()` 取原始区间极值做 ZG/ZD/GG/DD，线段/笔端点用分型价，同一页面混用 → 差 36.80 |
| B-02：6 个线段终点非区间极值 = 错误；C-04：GG/DD 与段极值不符 = 错误 | 口径 §3.4 明文：**禁止把「端点必须是段内极值」写成校验**；§3.4 注：用于中枢/力度可标准化为区间极值 | 「端点非极值」本身合法（只记 `non_extreme_end` 提示）。真正的错误是 **Pivot 的 `zg/zd`（原始极值）与 `evidence.g/d`（线段端点价）双源**（CHK-032），以及 `part.high/low` 与 `end_px` 混用 |

其余核心结论（9 断链、切穿中枢、`leave_seg` 语义、high-level 覆盖、回放泄漏、5/5 重复标注）均被本次代码复算证实并定位到函数。

---

## 1. 复现与基线

```bash
# 1) 代码库基线（锁旧方言的 89 项全绿）
cd repo/chanstruct-main
python -m pytest tests -q            # 89 passed in ~24s

# 2) 系统层断言（本方案证据）
cd ../..
python system_audit.py               # 45 checks, PASS 9, FAIL 36

# 3) 复现 demo 的 5 条「震荡买点」来源：PivotBuilder 中枢 + v9 力度
#    见 system_audit.py 中 CHK-005（replicated=5, 全为 CONSOLIDATION）
```

**来源证明（CHK-001~005）**：`ChanConfig().hash == demo.meta.config_hash`；demo 26 个中枢的 `zg/zd/gg/dd/dir` 与 `PivotBuilder` 26/26 一致；demo 25 个三类点与 `PivotBuilder.third_point` 价/src 25/25 一致；demo 5 条背驰用 `PivotBuilder` 中枢喂 `v9.detect_divergences` 精确复现（5 条、全 CONSOLIDATION、全「震荡买点」）。即：**demo = 引擎快照的结构 + PivotBuilder 中枢 + v9 力度 + 库外拼装**。

---

## 2. 系统现状：模块、调用链与四个真相源

### 2.1 模块地图

| 层 | 模块 | 行数 | 实际角色 | 谁消费 |
|---|---|---|---|---|
| L0-L3 | `inclusion.py / fractal.py / bi.py / segment.py` | 1,181 | 流式结构主链（含独立批量等价实现） | `engine.py`、tests |
| L4-L6 | `pivot.py / rungs.py` | 652 | 线段中枢（全局滑窗）+ 走势段（特征序列 + 3-3） | `engine.py`、`_work/make_struct_report.py` |
| 审计/生产混合 | `level_chain.py` | 148 | 级别嵌套审计，同时产出 `upper` 与「走势段中枢 15」 | `_work/make_struct_report.py`、**demo（经库外脚本）** |
| 运行时 | `engine.py / snapshot.py / macd.py / feed.py` | 456 | 增量/全量引擎、快照；**无 as-of 接口** | CLI、报告、demo |
| 背驰 A | `divergence.py / signals.py / trend.py` | 436 | 引擎内背驰/走势/信号（另一套口径） | `engine.py`（demo 没用） |
| 背驰 B | `divergence_v9.py` | 1,001 | 单链 v9 判定；**自带 `build_centers/build_trends/build_kline_moves/build_upper_rungs`** | 仅 `tests/test_divergence_v9.py`（demo 经库外适配只用其 `force_ratio` 思路） |
| 背驰 C | `src/chanbei/*`（12 文件） | 2,892 | 另一套完整结构+监测内核（**不 import chanstruct**） | `chanbei` CLI/tests（demo 未用） |
| 报告/演示 | `_work/make_struct_report.py / struct_template.html / struct_metrics.py` | — | 报告层重新拼装 upper/统计 | 历史 HTML/JSON |
| 演示构建 | `demo/build_demo.py` | **缺失** | 生成 `demo_data.json` 与 `chanops_demo.html` | 交付 zip（仅产物） |

### 2.2 实际调用链与断裂点

1. `ChanEngine.rebuild(bars)`：逐根 `update` → `inclusion` → `fractal` → `bi` → `segment` → `_on_segment`：`pivots.feed(seg)` → `divergence_detect` → `signals.on_segment` →（若 `changed` 中 `state=="newborn"`）`signals.on_pivot_newborn`。
2. `snapshot()`：把 confirmed 段 **加上 tentative 当前段** 一起喂 `rungs.rebuild`（`engine.py:122-125`）；pivots 已由 confirmed 段增量生成；`trends` 由 `trend.decompose` 用 GG/DD 分组；`upper` **不在快照**。
3. `upper` 与「走势段中枢 15」由报告脚本事后调用 `level_chain.build_level_chain`；同一脚本又单独用 `_make_upper_bis` + `SegmentBuilder` 重建 upper（`make_struct_report.py:98-106`），两条路径段数 1 vs 2。
4. demo 构建脚本在库外：它拿引擎结构 + `PivotBuilder` 中枢，再用 v9 的力度比较/判定逻辑生成 5 条背驰，把 `Pivot.leave_seg` 当背驰离开段；用 `level_chain` 拿 upper；用 `PivotBuilder.third_point` 出 25 个三类点；自己算 `verdict1/lag/s5/v5`。
5. 前端 `conclusionAt(cursor)` 直接过滤全样本对象（上一轮已证：cursor=14320 显示未来 1911 根），因为系统**没有** `stateAt(cursor)` 可用。

### 2.3 四个真相源（同一事实的不同数字）

| 事实 | 来源 1 | 来源 2 | 来源 3 | demo 采用 |
|---|---|---|---|---|
| 线段中枢 | `PivotBuilder` **26** | `v9.build_centers` **30** | `level_chain._strict_triples` **122**（线段级三三窗口） | PivotBuilder 26 |
| 走势类型 | `trend.decompose`：26 条全单中枢 | `v9.build_trends`：26 条全盘整（输入为 PivotBuilder 中枢时 relations 全 expand） | 口径 D4：25 对相邻中枢 100% 按 ZD/ZG 分离（13 上 / 12 下） | 「26 条盘整」 |
| 背驰 | `Engine.divergence` **74**（trend 35） | `v9.detect_divergences`（v9 中枢）**6** | `v9` + PivotBuilder 中枢（demo）**5** | 5 |
| 高一级走势段 | `level_chain.upper` **1** | 报告脚本 `up_objs` **2** | `snapshot` **无** | 2 |

---

## 3. 问题清单（完整，按域分组）

> 位置 = `src/chanstruct/...`（除注明）；证据 = `system_audit.py` 的 CHK 码；每条均可复现。优先级：P0 阻断（结构/信号不可信）、P1 重要（一致性/回放/口径）、P2 工程项。

### 3.1 架构与真相源（ARCH）

| ID | 位置 | 现象与证据 | 根因 | 影响范围 | 修复要点 | 优先级 |
|---|---|---|---|---|---|---|
| **ARCH-01** | `divergence.py`、`signals.py`、`divergence_v9.py` | 同一数据 74 vs 6 vs 5 条背驰；引擎 45 信号（0 个三买信号）vs demo 25 三类点（CHK-040/045） | 背驰有三套实现，无唯一入口；demo 用第四种拼装 | 所有信号/结论/回测/展示；任何下游无法知道哪套为准 | 保留**一套**背驰服务（建议以 v9 判定树为基线、移除其自建结构），删除/归档其余两套；单入口 `analyze(snapshot, config)` | P0 |
| **ARCH-02** | `pivot.py:216` vs `divergence_v9.py:466` | `build_centers` 30 vs `PivotBuilder` 26（CHK-006）；v9 先判离开再判重叠（`L500`），PivotBuilder 先判重叠再封口 | 同一层两套中枢算法 + 两套离开语义 | 中枢编号/背驰/三类点/前端全部错位 | v9 删除 `build_centers/build_trends/build_kline_moves/build_upper_rungs`；统一用引擎 `Center` 对象 + 纯判定函数 | P0 |
| **ARCH-03** | `engine.py:103-144`、`snapshot.py:17-52`、`level_chain.py:86-148`、`_work/make_struct_report.py:98-106` | 快照无 `upper`（CHK-024）；两条路径 1 vs 2（CHK-025）；覆盖到 8904 缺 45.1%（CHK-026） | 审计模块兼任生产者；报告层二次拼装；upper 不在单一账本 | demo 高一级图层、统计卡「高一级 2 / 走势段中枢 15」全不可核 | 引擎快照新增 `uppers`/`rung_centers`（真正的对象数组）；`level_chain` 只做校验不产对象；删除报告层二次拼装 | P0 |
| **ARCH-04** | `engine.py:103`、`signals.py`、`divergence_v9.py:723` | 无 `stateAt(cursor)` / `as_of`（CHK-051）；信号无 `state/invalidated_at`（CHK-050）；回放只能读全样本 | 引擎只有「重建到最后一根」与「全量 signals 列表」；状态机、事件日志缺位 | 回放/在线确认/回测全部可能引用未来；demo `conclusionAt` 只能自己过滤 → 泄漏 | `Snapshot` 带 `as_of_bar`；对象带 `born_at/confirmed_at/invalidated_at`；提供 `Engine.state_at(cursor)` 与 `Engine.events_since(cursor)`；见 §6 PR3 | P0 |
| **ARCH-05** | 交付包 / 仓库根 | `build_demo.py` 不在库（CHK-055）；demo 只交 html+json；`meta.engines` 自述「中枢改用 PivotBuilder，未使用 v9 build_centers」 | 演示构建是外挂脚本；系统能力与 demo 产物之间没有受测接口 | 无法复跑、无法回归、无法定位是引擎还是适配层错；本次 5 条误判正出在适配层 | `demo/build_demo.py` 入仓，只吃 `Snapshot` + 配置，产出 schema v2；CI 构建 demo；演示层禁止自算指标 | P0 |
| **ARCH-06** | `types.py:257/312/359`、`divergence_v9.py:38-41` | 级别字符串三套：`"1m"`（线段/中枢）、`"第1级"`（走势段）、`"SL2/SL3"`（v9）、口径为 `L1笔/L2线段/L3走势段/L4高一级`（CHK-035） | 级别 = 周期（1m）、序号（第1级）、旧方言（SL）混用，无枚举与注册表 | UI 文案、对象 ID、区间套、跨模块关联全部串位 | 定义 `Level = Enum("L1","L2","L3","L4")`；周期只作显示属性；旧字符串迁移表；对象 ID 前缀化 | P1 |
| **ARCH-07** | `config.py:52-190` | `ChanConfig` 无 `spec_version/schema_version`（CHK-058）；`config_hash` 只哈希参数 | 代码与口径文档两条版本线独立演进；v2.1 已改（禁 3+3、D1/D4、零宽允许），代码仍按旧方言 | 无法判断一份输出由哪版口径生成；旧产物混用 | 加 `spec_version="2.1"`；hash 包含版本；启动时校验；口径文档与代码同一变更单 | P1 |
| **ARCH-08** | `src/chanbei/*` | 12 个文件、2,892 行，0 处 import chanstruct（CHK-056）；README 称「相互独立」 | 系统内并存第二套结构/中枢/背驰实现（v8 监测内核） | 维护双倍、口径分叉；任何修复要改两处；用户可能拿到不同结论 | 明确 chanbei 去留：要么归档到 `legacy/` 只读，要么改为消费 `chanstruct` 结构对象；禁止两套结构并行演进 | P1 |

### 3.2 结构层（STR）

| ID | 位置 | 现象与证据 | 根因 | 影响范围 | 修复要点 | 优先级 |
|---|---|---|---|---|---|---|
| **STR-01** | `segment.py:127-153`（`_drain` 138-139） | 线段链 **9 断链 / 7 同向相邻**（CHK-010/011）；跳 1 笔后下一段起点与上一段终点差 1 笔价位，且奇偶翻转使方向相同 | `_leading_spike` 分支把首笔当「连接笔」直接 `cur_start += 1`，该笔既不属于前段也不属于后段；随后 `cur_start = k+1` 正常切段，链条断开 | 155 段中 9+7 处错位→169 个下游对象（中枢、走势段、信号、三类点）建立在错位链上；缺口区间（如 11706→11793 缺 87 根） | 禁止丢弃：孤峰笔要么并入前段（延长前段并重算终点）、要么作为下一段起点（不增 1）；新增 Gate：`next.s1==prev.e1 && next.sp==prev.ep && next.dir!=prev.dir`，不满足即 `invalid` 阻断上游派生并写 `audit_events`；见 §6 PR1-1 | P0 |
| **STR-02** | `bi.py:178-227`（`_relink_prev_end/_repick_prev_start`） | 14 笔 `confirmed_at < end.extreme_src`（CHK-013）：如 bi104 `conf=1262` 而 end 在 1264 | 新笔成立时改上一笔 `end`，但不更新上一笔 `confirmed_at`（时间戳早于价格成立时点） | 以 `confirmed_at` 判可见性的回放/在线信号会在端点发生前就用到它；事件时间线不可信 | 端点重锚时 `confirmed_at = max(old, new_end.confirm_bar)` 并记 `reconfirmed` 事件；或发散新版本对象（immutable event sourcing） | P0 |
| **STR-03** | `rungs.py:44-111`（86-87） | 16/16 非 tent 走势段 `confirmed_at=None`；`state="未确认"` 却有 9 个 `tentative=False`；17 段 `confirmed_at` 全 None（CHK-021/022） | 确认语义两套：`tentative` 只看是否最后一段；`state` 由 `cut.status`（是否有中枢恰在切点封口）决定；`confirmed_at` 从不赋值 | 回放/排序/「已确认/未确认」文案全乱；下游用 `tentative` 过滤会放进 9 个实为未确认的段 | 单一状态源：`state = tentative/confirmed/invalid`；`confirmed_at` 取「使该段成立的那根 bar」（特征序列确认 bar）；`cut` 只作事件备注不影响确认 | P1 |
| **STR-04** | `engine.py:121-126` | snapshot 把 tentative 的 `current()` 段拼进 `rung_segs` 重建走势段：last rung `seg_end=154 == len(confirmed segments)`（CHK-023）；pivots/trends/divergences 只由 confirmed 段生成 | 快照层把「未确认」对象喂给结构层，且不区分 confirmed/tentative 输入；两边看到的段集合不同 | 末段走势段/中枢/信号相互矛盾；任何 `as_of` 语义都错 | `snapshot()` 只读 confirmed 账本；tentative 单独放 `tentative: {bis, segs, rungs...}` 或 `state` 标记，**绝不进入** centers/trends/signals；见 §6 PR3-2 | P0 |
| **STR-05** | `rungs.py:185-225`（211-217）、`282-325`（318-321） | 仍执行 3-3 机械分组（口径 v2.1 §4.4 明确停用）；`_normalize` 强制 `start=prev.end`、`i0=prev.i1+1`、按净价重写 `direction`，无 forced 标记/事件（CHK-059/061） | 代码停留在 v2.0 之前方言；`_normalize` 用「后处理硬拼」保证外观连续，掩盖切点不在分型极值的问题 | 走势段切点非分型位置；Rung 边界与中枢边界无结构关系（CHK-030/031）；「看起来连续」但不可解释 | 删除 3-3 分支（只按特征序列分型 + 9 段升级仅作标注不改切点）；`_normalize` 禁止改方向/起点，违反即报错；见 §6 PR1-3 | P0 |
| **STR-06** | `level_chain.py:76-127` | `SegmentBuilder(ChanConfig(), "L2")` 忽略调用方配置（新 `ChanConfig()` 固定默认）；`_make_upper_bis` 把走势段当笔，`merged_span=seg_count`；只回 `upper_segs` 不回 `current()`；`invariants` 4 项写死 `ok: True`（CHK-053/054/025） | 审计模块被当生产用；级别命名（L2）与语义错位；硬编码通过 | demo 高一级覆盖缺 45.1%（CHK-026），且不同调用路径段数不同 | 新建 `higher_level.py`（或 `build_upper(rungs)`），配置显式传入、输出含 `tentative` 标记对象且来自同一账本；审计只校验，不产对象；删除硬编码 `ok | P1 |
| **STR-07** | `types.py:298-342`、`pivot.py:13/165-181` | Pivot 允许跨 rung（文档明说）；`zg/zd/gg/dd` 用 `_ext()` 原始 K 线极值，而 `evidence["g"/"d"]` 写线段端点价（CHK-032：P22 ZG 3891.11 vs 3890.72）；`_try_form:228` 拒绝 `zg==zd`（CHK-060） | 价格口径双源（结构端点 vs 区间极值）没有分字段；零宽中枢按旧规则被跳过 | 中枢四值不可从自身证据复算；一字板/连续跳空丢中枢；demo detail 与线段层对不上 | 统一约定：`struct_hi/struct_lo`（端点价）与 `range_hi/range_lo`（区间极值）双字段显式命名；`zg/zd/gg/dd` 固定用其一并在 schema 注明；允许 `zd<=zg` 标 `degen`；见 §6 PR1-4 | P0 |

### 3.3 中枢 / 走势类型 / 级别（CTR）

| ID | 位置 | 现象与证据 | 根因 | 影响范围 | 修复要点 | 优先级 |
|---|---|---|---|---|---|---|
| **CTR-01** | `pivot.py:13,94-131`、`rungs.py:44` | 11/26 中枢不属于任何单一走势段；9 个走势段切点切穿 8 个中枢（CHK-030/031） | `PivotBuilder` 全局滑窗跨走势段（文档明示）；`RungBuilder` 只看线段特征序列，两者互不知情；v2.1 D1 要求中枢由同一走势段内同层构件组成 | demo 中枢框与走势段紫框交叠；背驰/三类点引用跨段中枢无意义 | 单一构造顺序：先 Rung（分型切点）后在其内部用线段子序列重算 Center（或先 Center 再要求 Rung 边界对齐离开段）；加 Gate `for r in rungs: for c in centers: c within r`；见 §6 PR1-3/PR2 | P0 |
| **CTR-02** | `pivot.py:94-131`、`divergence_v9.py:733` | `leave_seg == third_point.seg` 25/25（CHK-033）；`leave_seg` 沿自身方向越界仅 1/25（CHK-034） | 字段名 `leave_seg` 被 PivotBuilder 定义为「封口/三类点回抽段」，类型注释只写「离开段」；下游按字面当背驰离开段 | demo 5/5 背驰 back 实为回抽段；引擎 divergence 的 28/35 trend 段也不在任何中枢离开段上（CHK-046） | 拆字段：`depart_seg`（真正沿方向越界的离开段）、`seal_seg`（封口确认段，兼容别名 `leave_seg` 标 deprecated）、`third_point.seg`；所有下游改用 `depart_seg`；见 §6 PR2-1 | P0 |
| **CTR-03** | `trend.py:14-28`、`divergence_v9.py:568-607` | 25 对相邻中枢 ZD/ZG 分离 100%（13 上 12 下），但引擎 trends 26 条全单中枢（multi=0）；v9 relation 13 expand_up / 12 expand_down / 0 trend（CHK-047） | 两套走势划分都用 `[DD,GG]` 判定分离（`_bands_overlap` / `center_relation`），口径 D4 要求 **`[ZD,ZG]` 分离且方向一致**；GG/DD 因原始极值/延伸区间必然重叠 | 走势类型层实际不存在→一类点/趋势背驰全漏；demo「当前趋势 盘整」是假结论 | 按 D4 重写 TrendComposer：`sep_up = cur.zd > prev.zg`, `sep_dn = cur.zg < prev.zd`，方向一致成链，方向取进入段；重叠断开（扩张不进链）；无趋势不背驰 | P0 |
| **CTR-04** | `divergence_v9.py:466-565` | `build_centers` 产出 30 vs 26；先 `_departure()` 后 `_overlaps()`（L500-527）→ 段端点越界但整段仍在中枢内时被当离开，截断中枢 span | 两套中枢算法；离开判据只看端点不看整段 | 中枢集合/编号/背驰样本全随实现漂移 | 删除 v9 `build_centers`；如保留做对照，把离开判据改为「整段在外（up: low>zg / down: high<zd）」再判；离开段与回抽段成对存储（`depart_seg` + `retest_seg`） | P0 |
| **CTR-05** | `divergence_v9.py:664-692`、`pivot.py` | 力度定义与口径不一致：`weakened = r_amp<=1-tol && r_slope<=1-tol`（tol=0.1，实际阈值 0.9）；`r_slope=(amp/bars)` 不是斜率；`r_area` 只算面积、`macd_half_ok=area*2<area_ref`，**DIF/DEA 未参与** | 判定函数与规格各自演化；MACD 三条件（面积∧DIF∧DEA）被简化为一个面积 2 倍关系 | 结论阈值不可解释、随 tol 改一点就翻；「MACD 门」名义存在实际不参与确认 | 统一力度对象：`{r_amp, r_slope, r_area, r_dif, r_dea, tol, GateResult[]}`；阈值从 config 读且写入证据；DIF/DEA 用段端点同向极值比；见 §6 PR2-2 | P0 |
| **CTR-06** | `divergence_v9.py:756/786` | `state="CONFIRMED" if cb is not None`：`cb` 由段确认 bar 取 max 得到，几乎永不为 None；demo 4/5 `r_area>1` 且 `macd_half_ok=false` 仍 CONFIRMED（CHK-042） | 状态由「有没有确认 bar」决定，而不是由判定树门结果决定 | 「已确认」没有强度含义；4/5 信号不满足自身展示的 MACD 门 | `CONFIRMED` 只由 `all(必过门)` 生成；辅助指标单列 `diagnostics`；候选/确认分开；见 §6 PR2-2/3 | P0 |
| **CTR-07** | `divergence_v9.py:886-1001`、`tests/test_divergence_v9.py` | `assert_level_contract` 生产调用点 0（CHK-053）；`current_judgement` 未被引擎/快照调用；v9 自带另一套 `tag_rung_levels`/级别规则 | 契约只在测试里跑；「当下判定」是孤立函数，不在主链 | 级别契约实际不生效；当下结论与历史列表可互相矛盾（demo 的 status vs 5 条买点） | 把 `assert_level_contract`/`tag_rung_levels` 纳入 `SnapshotBuilder` 的 Gate；`current_judgement` 合并进统一 `conclusion` 对象（当下/历史/失效三栏同源） | P1 |

### 3.4 背驰 / 买卖点 / 状态（SIG）

| ID | 位置 | 现象与证据 | 根因 | 影响范围 | 修复要点 | 优先级 |
|---|---|---|---|---|---|---|
| **SIG-01** | `divergence_v9.py:723-802` | demo 5/5「震荡买点」的 back 段不在其方向越过中枢边界（CHK-041）：C5 back 3866.87 > ZG 3864.69；C9 +21.17；C16 +32.89；C21 +2.41；C24 +31.56；且 5/5 与三类点同段（CHK-044） | 缺 B0–B3 结构门：未要求 `depart_seg` 是整段离开+同向+创段内新极值；未区分回抽段；与三类点无互斥 | 5 个“盘整背驰买点”全为误标，真实结构是三买；据此操作方向相反 | 加结构门：`B0 级别同、B1 depart_seg 方向一致且整段越界（up: low>zg 且 end>zg；down: high<zd 且 end<zd）、B2 创新极值且非回抽段、B3 与第三类点同一结构只出三类点`；不过门输出 `NO_DIV` 不计信号；见 §6 PR2-1 | P0 |
| **SIG-02** | `divergence.py:142-159` | 引擎 trend 背驰仅 7/35 的 `seg` 是某中枢的离开段（CHK-046）；27 条 quasi 几乎凭「往前两段同向」生成 | `_reference` 取 `prev_pivots[-1]` 之后任意段 + `p_prev2.seg_end+1`，无位置/方向/越界校验 | 45 个信号（20 卖1、15 买1、5 卖2、5 买2）几乎全是噪声；回测/统计失真 | 同上统一结构门；删除 quasi 或仅保留为诊断不入信号；删除 `_reference` 的「最近同向段」启发式 | P0 |
| **SIG-03** | `signals.py:160-217`、`engine.py:66-89` | 三类点 25 个，引擎输出 `buy3+sell3 = 0`（CHK-045） | `_on_segment` 只在本次 `changed` 里找 `state=="newborn"`；延迟 `_link_previous` 把 `prev` 改为 newborn 时只返回新中枢，`prev` 永不触发；若触发，`signals.py:165` 用 `seg.start.extreme_src` 作图/价定位（价格取 third.price），时间与价位错位 | 系统自身信号层丢掉全部三买三卖；下游只能直接读 pivot.evidence（demo 正是如此），绕过信号状态机 | `PivotBuilder.feed` 返回**所有状态迁移事件** `[(pivot, old_state, new_state, at_bar)]`（含延迟 link）；或 `_on_segment` 做全量状态快照 diff；信号锚点取 `third_point["src"]/price`；见 §6 PR2-4 | P0 |
| **SIG-04** | `divergence_v9.py:763-768`、`signals.py`、`types.py:429` | 失效价只写成字符串；demo 5/5 在 `verdict1` 后 42–1823 根内跌破失效价仍 `CONFIRMED`（CHK-043：D5 42 根、D4 56 根、D1 197 根、D2 505 根、D3 1823 根） | 没有状态机、没有持久化/重算失效；Signal 无 `state/invalidated_at`（CHK-050） | 所有「已确认」信号长期有效，页面无法显示失效；统计胜率被系统性高估 | 新增 `SignalState` 枚举与 `invalidation: {price, dir, bar}`；每次 `update(bar)` 用当根 high/low 检查并迁移（CONFIRMED→INVALIDATED），写事件；`stateAt` 可回放；见 §6 PR3-1 | P0 |
| **SIG-05** | `signals.py:160-217` | 即使修好事件通道，`on_pivot_newborn` 仍用 `seg.start.extreme_src` 作为信号 bar/time（价却用 third_price） | 锚点字段取错：三类点信号应在回抽段终点（third_point.src） | 信号时间/价格不一致，回放会提前一个段；与 TP 表对不上 | 锚点统一 `third_point["src"]`（并校验等于 `depart` 后回抽段终点）；补测试：`sig.bar_index == tp.src and sig.price == tp.price` | P0 |
| **SIG-06** | `engine.py:92-101`、`snapshot.py:37-52` | 快照 `signals` 只有 45 个，和 demo 25 TP/5 买点无交集；`snapshot.divergences` 混合 trend/consolidation/quasi 74 条无 state | 引擎输出对象与 demo 展示对象是两套模型，无公共 schema；`Divergence` 无 `bar/confirmed_at/state` | 任何下游（页面、报告、告警）都要重新实现语义 → 又造一个真相源 | 定义统一 `Signal`/`Divergence` schema v2（含 type/state/gates/structure refs/anchors）；引擎快照直接产出 demo 所需对象，前端不再算业务 | P0 |
| **SIG-07** | `divergence_v9.py:723-802` | `detect_divergences` 对每个有 `leave_seg` 的中枢各产出候选（「每枢必产」），后文再靠 force 是否弱筛；demo 25 中枢→多个候选→5 条 | 判定顺序错：先候选后门控而不是「先结构门再力度」；候选集合未按级别/趋势分组 | 候选爆炸/漏判并存；与「趋势背驰只在趋势中」矛盾 | 按判定树重排：结构门 → 级别 → 趋势/盘整分类 → 力度（多指标门）→ 状态；每步写 `reasons`；见 §6 PR2-2 | P0 |

### 3.5 状态 / 回放 / 接口（STA）

| ID | 位置 | 现象与证据 | 根因 | 影响范围 | 修复要点 | 优先级 |
|---|---|---|---|---|---|---|
| **STA-01** | `engine.py:92-144`、`snapshot.py` | 无 `as_of_bar`/`cursor`；`state_at` 不存在（CHK-051）；快照含全样本 bars（14.7MB state） | 引擎只设计「最终快照」，没有时点视图/事件流 | 回放只能读取全样本字段（上一轮实测泄漏 1911 根）；在线逐根确认无法保证与回放一致 | 新建 `stateAt(cursor)`：从事件日志重建或前缀重算（结果必须一致）；快照带 `as_of_bar`；对象字段按 `confirmed_at<=cursor` 截断；bars 默认不随快照导出；见 §6 PR3 | P0 |
| **STA-02** | `engine.py:146-179` | `state_dict` 同时存 bars + snapshot（14.7MB），`load_state` 忽略 snapshot、重放 16320 根（1.44s）（CHK-052） | 持久化格式与恢复路径不一致；snapshot 只是附带 | 实盘/扫描重启成本高；恢复结果与保存快照是否一致无测试 | `state_dict` 只存 `events + config + watermark` 或 `snapshot(serialized) + active state`；`load_state` O(1) 恢复并校验 hash；加往返测试（状态等价+耗时上限） | P1 |
| **STA-03** | `rungs.py:86-87`、`pivot.py`、`levels` | 同一快照内：rungs 混入 tentative 段；pivots 只 confirmed；`trends/divergences` 由 confirmed 增量生成；`rung.state` 两套确认 | 各层各自定义 confirmed/tentative，没有统一 `ObjectState` | 跨层 join（中枢↔走势段↔信号）在边界处错位；前端无法统一「哪些能显示」 | 统一 `status ∈ {tentative, confirmed, invalidated}` + `confirmed_at`（bar）；所有派生只能消费 `confirmed`；`tentative` 单独视图 | P1 |
| **STA-04** | `cli.py:16-27,56` | `chanstruct run --out x.html` 只写 JSON（CHK-057）；help 写「快照/HTML」 | CLI 文档与实现漂移，无输出格式分支 | 用户按文档生成 HTML 得到 JSON；交付链断 | `--format json/html/both` 或恢复文档；HTML 由演示模板生成；加 CLI 快检测试 | P2 |

### 3.6 质量 / 测试 / 口径治理（ENG）

| ID | 位置 | 现象与证据 | 根因 | 影响范围 | 修复要点 | 优先级 |
|---|---|---|---|---|---|---|
| **ENG-01** | `tests/test_rungs.py:95-96`、`test_pivot.py:69`、`test_divergence_v9.py` | 89 passed，但断言把「中枢横跨走势段」「leave_seg=封口段」「v9 每枢必产」等旧/错行为锁成基准（CHK-062）；无真实数据链不变量测试 | 测试=手绘旧结果快照，不是不变量；口径升级未同步重定基线 | 修复必破坏现有测试→团队倾向不改；绿测试掩盖 36 项系统缺陷 | 分两层：`tests/invariants/`（链连续/包含/嵌套/状态因果，永不锁死数值）+ `tests/golden/`（带 `spec_version`，允许重定但要评审）；先加不变量测试再改结构 | P0 |
| **ENG-02** | `engine.py`、`pivot.py`、`rungs.py`、`segment.py` | 生产路径无 Gate/断言（CHK-053）；`level_chain` 4 个 invariants 硬编码 `ok: True`（CHK-054）；`rungs._normalize` 静默改方向（CHK-061） | 没有 `gates.py`；校验只写在报告/测试；失败静默或抛异常但无法阻止下游 | 断链/切穿/丢信号一路带到页面；审计数字不可信（假 PASS） | 新增 `chanstruct/gates.py`：每层产出后校验不变量，失败将对象置 `invalid` + 写 `audit_events`，并阻断上层派生；所有统计从对象实时计算；CI 强制 | P0 |
| **ENG-03** | `docs/MANIFEST.md`、`docs/handover_20261215.md`、仓库根 | 文档记录 89 passed、统计基线、upper=2、rung_centers=15；但库内无 build_demo、无 `_archive`、MANIFEST 标「产物不入库」；handover D1–D9 已自知缺陷未修 | 交付物与生成脚本分离、文档=一次性交接快照 | 新接手者按文档复现会得到不一致数字（upper 1 vs 2）；缺陷被当「已知待办」长期存在 | 文档自动生成（统计由脚本写入）；handover 缺陷逐条转 issue + CHK 回归；MANIFEST 增 demo 构建与 manifest.json 校验 | P1 |
| **ENG-04** | `_work/make_struct_report.py`、`_work/struct_template.html` | 报告脚本自己拼装 upper/统计，生产与展示两套代码；demo 又复制一份（库外） | 缺少「快照→展示」单一渲染入口；每个报告/演示各写一层拼装 | 同一数据多页不同数字；修引擎需改 N 处 | `build_view(snapshot, view_spec)` 统一投影；demo/报告/HTML 只调它；页面零业务计算 | P1 |
| **ENG-05** | `docs/handover_20261215.md:86-100`（D5–D9） | 已知但未修：`divergence_v9` 自建结构（D5）、先判离开（D6）、中枢两套口径（D7）、走势段长度倍差 33.34（D8）、单段 233 笔/2683 根（D9） | 历史遗留+口径变更未清理 | 本次 demo 的 5 条误判、断链、巨段全部可在 D1–D9 找到影子 | 纳入 PR1/PR2 一并处理；D8/D9 用「长段审计」标 review 而非静默；见 §5/§6 | P0/P1 |

---

## 4. 根因分析（为什么不是零散 bug）

### R1 单一真相源缺位（架构性）
同一语义存在 2–4 份实现：中枢（PivotBuilder / v9.build_centers / level_chain 三元素 / 报告层）、背驰（engine.divergence / v9 / chanbei / 库外适配）、走势类型（trend.decompose / v9.build_trends）。每个实现都「自洽」且有测试，但彼此没有契约；demo 只是恰好选择了几种组合。**任何逐点修复都会被另外两套实现重新引入**。→ ARCH-01/02/03、CTR-03/04、SIG-01/02/06。

### R2 数据模型字段语义重载（最直接的 demo 误判源）
- `Pivot.leave_seg` 注释写「离开段」，实际是**封口段/三类点回抽段**（tests 锁定；`leave_seg==tp.seg` 25/25；沿自身方向越界 1/25）。
- `Part.high/low`（`part_from_segment` 用 `_extent` 原始 K 线区间）与 `start_px/end_px`（分型端点）是两套价；`Pivot.zg/zd` 用区间极值，`evidence.g/d` 用端点价。
- `level` 同一概念三种字符串。
字段无 schema/无单位/无来源声明，下游按名字直觉使用 → 系统级误用。→ CTR-01/02/05、STR-07、ARCH-06。

### R3 审计层兼任生产 + 快照残缺
`level_chain`（自称审计）产出 upper 与 rung_centers；报告脚本再次拼装；`StructureSnapshot` 没有 upper；demo 只能在库外重建一条链。**系统能力不完整，演示必须外挂；外挂层不受测试，于是出现 demo 独有错误。** → ARCH-03/05、STR-06、ENG-04。

### R4 状态机与事件缺位
系统只有「对象当前状态」，没有「何时变成该状态」的事件；`PivotBuilder.feed` 只返回部分变更（延迟 link 的 prev 不返回 → 三买信号永不发）；信号/背驰无失效迁移；`confirmed_at` 可能在端点被改写后失真；`Engine` 无 `as_of`。回放只能看全样本。→ STA-01/02/03、SIG-03/04/05、STR-02/03。

### R5 规则版本与测试基线双冻结
口径 v2.1 已改（D1 同段、D4 ZD/ZG、禁 3-3、允许零宽、端点由分型），代码仍按旧方言（跨段中枢、GG/DD 趋势、3-3、`zg>zd`）；更糟的是 tests 反向锁定旧行为（`test_rungs.py:95` 断跨段、`test_pivot.py:69` 锁封口语义）。`config_hash` 不含口径版本，旧产物无法识别。→ CTR-01/03、STR-05/07、ARCH-07、ENG-01。

### R6 无门禁 + 静默修复
断链靠 `cur_start+=1` 跳笔、走势段靠 `_normalize` 强拼、走势段 rep 靠硬编码 `ok: True`、候选靠 force 弱就当确认。系统缺少「不变量失败必须阻断」的机制，错误不暴露直到页面。→ STR-01/05、ENG-02、CTR-07。

### R7 交付/接口契约缺失
`build_demo.py` 不在库；CLI 文档写 HTML 实际 JSON；无 manifest/health 实算；演示层自己算 `verdict/lag/s5/v5` 与 `conclusionAt`（未来函数）。→ ARCH-05、STA-04、SIG-06。

---

## 5. 目标架构与契约（系统能力 = demo 表现）

### 5.1 单一主链（目标）

```
L0  DataStore(1m bars, volume, manifest)        ← 唯一原始流；周期聚合仅视图
        │
L1  StructureCore（纯函数，无 IO/无 UI）
    inclusion → fractal → bi → segment ──[Gate G1 链连续/不破起点/端点分型]──►
    rung(特征序列分型, 无3-3) ──[Gate G2 首尾相连/方向交替/覆盖]──►
    center(先 rung 后段内重算; depart/seal/third 三字段) ──[Gate G3 center⊆rung, 四值单源]──►
    upper(同一 Builder) ──[Gate G4 覆盖到最后 rung]──►
        │ 每个对象：{id, level:L1-L4, born_bar, confirmed_bar, state, parent_id, children, evidence}
        ▼
L2  SignalCore（唯一判定树）
    TrendComposer(D4: ZD/ZG) → 结构门 B0–B3 → 力度门(amp/slope/area/DIF/DEA) → 分类
    → 互斥去重(一类>二类>三类>盘整) → 状态机(CANDIDATE/CONFIRMED/INVALIDATED/EXPIRED)
        │ Signal/Divergence: 带 gates[]、invalidation、same_structure_as、anchor_bar
        ▼
L3  Snapshot/Replay
    Analyzer.state_at(cursor) / events_since(cursor)；as_of_bar；confirmed-only 视图 + tentative 视图
        │ schema v2（JSON Schema 文件入库 + manifest{spec_version,config_hash,bars_sha256,...}）
        ▼
L4  Presentation
    build_view(snapshot, spec) → demo / 报告 / 告警 共用；前端只渲染，零业务计算
```

### 5.2 Schema v2 核心对象（草案，需入 `schema/chanops_v2.schema.json`）

```json
{
  "meta": {"schema_version": "2.0", "spec_version": "2.1", "config_hash": "...", "symbol": "sh000001",
           "bars_sha256": "...", "bar_count": 16320, "as_of_bar": 16319, "generated_at": "..."},
  "levels": {"L1": "笔", "L2": "线段", "L3": "走势段", "L4": "高一级走势段"},
  "objects": {
    "bis": [], "segments": [], "rungs": [], "uppers": [],
    "centers": [{
      "id": "L3-C05", "level": "L3", "parent_rung": "L3-W03",
      "units": ["L2-S27", "..."], "seg_start": 27, "seg_end": 31,
      "zd": 3853.74, "zg": 3864.69, "gg": 3882.67, "dd": 3838.65,
      "price_basis": "range_extreme",           // 明确四值取原始区间极值还是端点价
      "struct_hi": 3882.67, "struct_lo": 3838.65, "range_hi": 3882.67, "range_lo": 3838.65,
      "enter_seg": 26, "depart_seg": 31, "seal_seg": 32,
      "third_point": {"kind": "buy3", "seg": 32, "bar": 3032, "price": 3866.87,
                      "edge": 3864.69, "gap": 2.18, "gap_atr": 0.4, "state": "CONFIRMED",
                      "confirm_bar": 3071},
      "state": "CONFIRMED", "born_bar": 2992, "confirmed_bar": 3032
    }]
  },
  "signals": [{
    "id": "L3-SG-0007", "type": "THIRD",          // FIRST/QUASI_FIRST/SECOND/THIRD/PAN_DIVERGENCE
    "direction": "up", "anchor_bar": 3032, "price": 3866.87,
    "structure": {"center": "L3-C05", "depart_seg": "L2-S31", "retest_seg": "L2-S32"},
    "gates": [{"name": "B1_depart_outside", "ok": true}, {"name": "MACD_area", "ok": false, "role": "diagnostic"}],
    "force": {"r_amp": 0.42, "r_slope": 0.87, "r_area": 1.27, "r_dif": 0.9, "r_dea": 0.8},
    "state": "INVALIDATED", "state_history": [
      {"state": "CANDIDATE", "bar": 3032}, {"state": "CONFIRMED", "bar": 3071},
      {"state": "INVALIDATED", "bar": 3268, "price": 3865.0}],
    "invalidation": {"price": 3866.87, "dir": "below"},
    "same_structure_as": ["L3-TP-0005"]
  }],
  "tentative": {"bis": [], "segments": [], "rungs": [], "uppers": []},
  "audit": {"events": [{"code": "G2_RUNG_GAP", "level": "L3", "object": "L3-W07", "bar": 4500, "action": "blocked"}]},
  "coverage": {"from_bar": 0, "to_bar": 16319, "layers": {"L1": [0, 16319], "L2": [0, 16319], "L3": [0, 16231], "L4": [0, 16319]}}
}
```

### 5.3 关键接口（替换现有含糊接口）

```python
# chanstruct/gates.py
def verify_object(obj, cfg) -> list[AuditEvent]: ...      # 失败→obj.state="invalid"，上层不得消费
def verify_snapshot(snap) -> GateReport: ...             # 全局：链/嵌套/覆盖/时间，任何 FAIL 构建失败（--allow-invalid 仅调试）

# chanstruct/engine.py
class ChanEngine:
    def state_at(self, cursor: int) -> StructureSnapshot: ...   # 只含 confirmed_at<=cursor 的对象与当时字段
    def events_since(self, cursor: int) -> list[Event]: ...
    def snapshot(self, as_of: int | None = None) -> StructureSnapshot: ...

# chanstruct/analysis.py（唯一信号入口）
def analyze(snap: StructureSnapshot, cfg: ChanConfig) -> AnalysisResult: ...  # centers/trends/divergences/signals/audit
```

---

## 6. 具体修复内容（按 PR 拆，可逐步合并）

> 原则：**先立不变量与门禁，再改结构算法；每次只让一个真相源存活。** 不推荐一次性大爆炸重写。每个 PR 必须带「修复前后 CHK 结果」与新增测试。

### PR0（0.5 天）冻结口径与基线
- 新增 `src/chanstruct/spec.py`：`SPEC_VERSION="2.1"`、`Level` 枚举、级别/字段术语注册表（`LEVEL_ALIAS={"SL2":"L2","第1级":"L3","1m(level)":"L2"}`）。
- `ChanConfig` 增 `spec_version: str = "2.1"` 并进 `hash`；旧 config 文件缺字段时报错/迁移。
- 产出「口径争议单」：§10 的 7 项必须先由口径 owner 签字（尤其 D1 同段、leave/depart 拆分、是否保留 3-3 诊断）。
- 验收：`system_audit.py` CHK-058 PASS；文档写明每个字段唯一价源。

### PR1（3–4 天）结构底座：链连续、嵌套、单源
**PR1-1 `segment.py` 不再丢笔（修 STR-01/CHK-010/011）**
现状（L127-150）：
```python
found = self._find_end()
if found is None:
    ...
    if ... and self._leading_spike(self.cur_start, up):
        self.cur_start += 1          # ← 丢掉首笔且不归属任何段
        continue
```
改为两种合法出口之一：
```python
if found is None:
    up = self.cur_dir == "up"
    if self._leading_spike(self.cur_start, up):
        # 方案 A：连接笔归属于本段——起点回退 1 笔，使段从孤峰前的反向笔起算
        if self.cur_start > 0:
            self.cur_start -= 1
            self.cur_dir = self.bis[self.cur_start].direction
            continue
        # 方案 B（不推荐）：输出 Segment(state="unresolved", coverage=[s,k]) 并阻断上层
    break
```
关键：无论选 A/B，必须满足**覆盖不丢笔**（`seg[i].bi_start == seg[i-1].bi_end+1`）。同时 `_make` 后加 Gate：
```python
assert prev is None or (seg.bi_start == prev.bi_end + 1
      and seg.start.price == prev.end.price and seg.direction != prev.direction)
```
测试：`test_segment_chain_invariants` 对 sh000001 + 3 个别的 CSV 全量断言 breaks=0/same=0；对「删掉 1 根 K 线」「复制 1 根 K 线」「跳空开盘」fuzz 100 组断言同不变量；`system_audit` CHK-010/011 PASS。

**PR1-2 `bi.py` 时间戳一致（修 STR-02/CHK-013）**
`_relink_prev_end`、`_repick_prev_start` 每处改端点后同步：
```python
bi.confirmed_at = max(bi.confirmed_at or 0, new_fx.confirmed_at or new_fx.born_at)
```
并写 `events.append({"code":"BI_ENDPOINT_MOVED",...})`；属性测试断言所有笔/段 `confirmed_at >= end.extreme_src`（CHK-013/014）。

**PR1-3 `rungs.py` 回到口径 v2.1（修 STR-03/05、CTR-01/CHK-021/022/030/031/059/061）**
- 删除 `_split_pivots` 的 3-3 分组段（L211-219）与 `_split_by_pivot_core` 的强制三切；9 段升级只作为 `evidence.lv_up=True` 标注，不改切点（口径 §4.4）。
- 删除 `_normalize` 的方向重写（L321）与 `start/i0` 强制覆盖（L318-319）；切点只能来自特征序列分型极值；尾段覆盖不足一段→保留未覆盖区间并写 `audit_event`，不得并入前段。
- 单一状态：`tentative = (缺口尚未确认)`；`confirmed_at` 从特征序列确认 bar 取；`cut` 仅备注三类点事件。
- 与 PR2 的 Center 重算顺序配套：Rung 先切，中心后算（见 PR1-4）。

**PR1-4 `pivot.py` 字段/价源/位置（修 CTR-01/02、STR-07/CHK-030/031/032/034/060）**
- 拆分字段（保留 `leave_seg` 只读兼容 = `seal_seg`）：
```python
@dataclass
class Pivot:
    ...
    depart_seg: Optional[int] = None   # 真正离开段：与 cdir 同向、整段越界、创新极值
    seal_seg: Optional[int] = None     # 封口/回抽确认段（原 leave_seg）
    third_seg: Optional[int] = None    # 三类点回抽段（== seal_seg）
    price_basis: str = "range_extreme"
    struct_hi: float = 0.0; struct_lo: float = 0.0
    range_hi: float = 0.0; range_lo: float = 0.0
```
- `_on_close`：`depart_seg` 由「中枢内最后一段向外推进且整段越过边界」的段确定；`seal_seg = idx`；`third_point.seg = idx`。若找不到合法 `depart_seg`（如首段即越界），标 `unresolved` 而不是拿回抽段顶替。
- `_ext` 原始极值与 `struct` 端点价分别写入两套字段；`zg/zd/gg/dd` 默认用 `range_*`，`evidence.g/d` 同步改存 `range` 值（或删掉，改从字段实时算），杜绝 CHK-032 双源。
- `_try_form`：`if (zg > zd or (allow_degen and zg == zd)) and ...`，`zg==zd` 打 `degen` 标记（CHK-060）。
- 位置约束：`PivotBuilder.rebuild(segments, rungs)`（或在 engine 中按 rung 分段传入 segment 切片），保证 `center ⊂ rung`；若口径 owner 决定不做同段约束（保留跨段），则必须改口径 D1 与本方案，不允许「代码一个口径、文档另一个」（见 §10 待裁定 A1）。

**PR1-5 `upper` 单 Builder（修 ARCH-03/STR-06/CHK-024/025/026）**
- 新建 `src/chanstruct/upper.py::build_upper(rungs, cfg, bars)`：返回 `(confirmed_uppers, tentative_upper)`，覆盖到最后一个 rung；如特征序列无法成段，输出 `unresolved_tail=[from_bar,to_bar]` 并写 audit，不再返回只有 1 段或半段。
- `StructureSnapshot` 添加 `uppers`、`tentative.uppers`、`rung_centers`；`level_chain` 只做 verify（删除生产返回值/硬编码 ok）。
- 报告脚本/demo 删除自己的 `_make_upper_bis`。

**PR1 验收**：新增 `tests/invariants/test_chain.py`（段/走势段链、覆盖、中心嵌套、价源一致）；`system_audit` 目标：CHK-010/011/013/021/022/023/024/025/026/030/031/032/034/059/060/061 PASS（结构相关全绿）。**预期旧 `test_rungs.py::test_pivots_single_owner...`/`test_rungs_cover...` 中跨段断言会失败 → 按 ENG-01 走「重定基线」流程，不得为保绿而回退代码。**

### PR2（3–4 天）背驰/买卖点收口：唯一判定树 + 状态机
**PR2-1 唯一入口 `analysis.py`，删/归档重复实现（修 ARCH-01/02、CTR-02/04、SIG-01/02）**
- 以 v9 判定逻辑为基础但**删除其自建结构**：`build_centers/build_trends/build_kline_moves/build_upper_rungs` 移入 `legacy/`（只读保留，禁止 import）。`divergence.py`、`signals.py`、`chanbei` 同样明确去留（见 A6）。
- `Center` 改由 PR1-4 的 PivotBuilder 产物提供（`depart_seg/seal_seg/zd/zg/gg/dd/...`）。
- 判定树（固定顺序，写 `decision_path` 到证据）：
  1. `D1 同级别同段`：center/units 来自同一 rung、同层；
  2. `D2 方向`：cdir = 进入段方向；`depart_seg.direction == cdir` 且 `depart_seg` 整段越界、创段内新极值（向下 `low < zd` 且 `end < zd`，向上对称）；否则 `NO_DIV`；
  3. `D3 趋势/盘整`：按 D4 ZD/ZG 链判定（CTR-03）；趋势背驰才有 FIRST 类；盘整背驰出 `PAN_DIVERGENCE` 并显式标「类一买、只保证回中枢、强度弱」；反向离开按 §7.4 单列 `PAN_REVERSE`；
  4. `D4 力度门`：`r_amp < 1`、`r_slope < 1`、`r_area < 1`、`r_dif < 1`、`r_dea < 1`，每个门输出 `{value, threshold, role: required|diagnostic, ok}`；最终 `confidence` 由通过门数生成，不再先定 `CONFIRMED` 后补证据（CTR-05/06）；
  5. `D5 锚点`：`position_bar=depart_seg.end`，`verdict_bar`=全部必过门可计算的最晚 bar；`lag=verdict-position`；
  6. `D6 互斥`：同一 `depart_seg + endpoint` 只能一个主类型（FIRST > SECOND > THIRD > PAN），生成 `same_structure_as` 列表；回抽不进中枢只出 THREE，不得再出背驰（SIG-01）。
- **回测结果预期**：demo 5 条「震荡买点」在 D2 被拒（5/5 的 `depart_seg=seal_seg` 是回抽段、方向不越界）→ `NO_DIV` 或改判 `THIRD`；`system_audit` CHK-041/044 PASS；这是修复目标而非回归。

**PR2-2 信号事件通道与锚点（修 SIG-03/05/CHK-045）**
`PivotBuilder.feed` 返回 `list[PivotTransition]`（含被延迟 link 的旧中枢）：
```python
# pivot.py
def feed(self, seg) -> list[PivotTransition]:
    events = []
    ...
    if new is not None:
        events += self._link_previous(new)   # 返回 (prev,"newborn") 事件，不再丢弃
    ...
```
`engine._on_segment` 遍历全部 transitions，`THIRD` 信号锚点固定 `third_point["src"]` / `third_point["price"]` / `confirm_bar = third_point["confirm_bar"]`（补 `_ext` 记录 touch bar）；测试断言 `len(signals of type THIRD) == len(third_points)` 且逐字段相等（25/25）。

**PR2-3 状态机与失效（修 SIG-04、ARCH-04 一部分）**
```python
class SignalState(Enum): CANDIDATE; CONFIRMED; INVALIDATED; EXPIRED
# 每根新 bar：
for s in active_signals:
    if s.state == CONFIRMED and breached(bar, s.invalidation):
        s.transition(INVALIDATED, bar=bar.index, price=bar.low if s.invalidation.dir=="below" else bar.high)
```
事件写入 `state_history`；快照/回放/表格读同一状态。demo 5 条按新判定已不成立；另用 5 条真实成立的样本（或构造 fixture）验证「确认后 40 分钟失效」状态能正确迁移。`system_audit` CHK-042/043/050 PASS（CHK-043 的期望改为：**任何 breached 的对象 state 必须是 INVALIDATED**，不再要求“未失效”）。

**PR2-4 走势类型 D4（修 CTR-03/CHK-047）**
`TrendComposer`：按 ZD/ZG 分离链分组（`sep_up`/`sep_dn` 一致才连续；重叠断开；方向相反断开）；每段输出 `type ∈ {trend_up, trend_down, consolidation}` 与进入/离开段；只允许 `len(centers)>=2` 的趋势产生一类点。验收：CHK-047 PASS，且 `trend` 链与按 D4 手算一致（附一个 4 中枢链 fixture 单测）。

**PR2 验收**：`tests/test_signal_rules.py`（结构门 5 反例 + 3 正例）、`test_state_machine.py`、`test_trend_d4.py`；`system_audit` CHK-040/041/042/043/044/045/046/047/050 PASS。

### PR3（2 天）快照 / 回放 / 状态持久化
- `StructureSnapshot`：加 `as_of_bar`、`tentative` 子结构、`events`、`coverage`；移除 `bars` 默认导出（`include_bars=True` 可选）。
- `Engine.update(bar)` 记录 `events`：`OBJECT_BORN/CONFIRMED/MOVED/INVALIDATED/STATE_CHANGED`（带 bar/backtime）；`state_at(cursor)`：用事件日志重放（或 `rebuild(bars[:cursor+1])` 校验和）；只返回 `confirmed_at <= cursor` 的对象，未完成对象 `end=None`、`bars=cursor-born+1`。
- `state_dict` = `{config, events, watermark, snapshot_last}`；`load_state` 用 snapshot + 尾部事件恢复，禁止重放全量 bars；加往返耗时断言（<0.2s）与等价断言。
- 回放因果测试：对每个 cursor（可抽 200 个采样点 + 首尾）断言 `state_at(c).objects` 中 `max(confirmed_at)<=c`，且与 `rebuild(bars[:c+1])` 逐字段相等（这是 demo `conclusionAt` 未来函数的根治）。
- 验收：CHK-023/051/052 PASS；新增 `tests/test_replay_causality.py`。

### PR4（2 天）演示入仓 + schema v2 + 前端只读
- 新增 `demo/build_demo.py`：
```python
snap = ChanEngine(cfg).state_at(cursor=last)         # 或 snapshot(as_of=...)
res  = analyze(snap, cfg)                             # 唯一信号判定树
view = build_view(snap, res, view_spec)               # 单一投影
write_json(view, manifest); render_html(view, template)
```
禁止在 demo 里计算 `verdict/lag/s5/v5/r_area` 等业务字段（全部来自 `analyze`）。
- `meta` 只放 manifest 实算值（bars_sha256/config_hash/生成命令/版本）；`name` 用证券简称；不写结论口号；`health` 实算（零量 bar 是否入笔、缺口清单）。
- 前端：回放只调 `stateAt` 预计算快照数组或读取每对象 `state_history`；删除 `conclusionAt` 的 `s1<=cursor` 过滤；颜色/术语/空态按上一份报告 §2 执行；`status` 由 `signals` 状态实时派生（当下/历史/失效三栏）。
- 验收：`demo_data.json` 通过 `schema/chanops_v2.schema.json` 校验；同一输入构建 3 次 manifest hash 一致；前端因果测试（cursor 扫描 0 泄漏）；`system_audit` 若增加 demo 检查（CHK-D01…）全 PASS。

### PR5（1–2 天）清理、文档、CI 门禁
- 迁移/归档：`chanbei` → `legacy/chanbei_v8/`（README 标注只读；或改造为 `analyze` 的调用方）；`v9` 只保留纯函数；删除 `_work/make_struct_report.py` 的拼装逻辑改用 `build_view`。
- CLI：`run --format` 实现 JSON/HTML；`MANIFEST.md` 与 `handover` 由脚本生成统计；旧 handover D1–D9 关闭/转 CHK。
- CI（`.github/workflows/ci.yml` 或本地 `make ci`）：`pytest tests/invariants` → `pytest tests -q` → 对 3 个 CSV 跑 `system_audit`/等价门 → `python demo/build_demo.py` 两次比对 manifest → `pytest tests/test_view_contract.py`。任何 Gate FAIL 阻断合并。

---

## 7. 优先级与实施顺序

| 顺序 | 内容 | 优先级 | 依赖 | 完成判据（Exit Criteria） | 预估 |
|---|---|---|---|---|---|
| 1 | PR0 口径冻结/字段字典/版本号 | P0 | 无（需口径 owner 签 §10） | CHK-058 PASS；术语表合入 | 0.5d |
| 2 | PR1-1 线段链修复 + Gate | P0 | PR0 | CHK-010/011 PASS；fuzz 链不变量 | 1d |
| 3 | PR1-4 Pivot 字段拆分/价源/嵌套 + PR1-3 Rung 去 3-3 | P0 | PR1-1 口径确认 | CHK-030/031/032/034/059/060/061 PASS | 2d |
| 4 | PR2-1/2 唯一判定树 + 信号事件通道 | P0 | PR1 | CHK-041/044/045/046 PASS；5 误判消失 | 2d |
| 5 | PR1-2/5 时间戳 + upper 单 Builder | P1 | PR1 | CHK-013/024/025/026 PASS | 1d |
| 6 | PR2-3/4 状态机失效 + 趋势 D4 | P0 | PR2-1 | CHK-042/043/047/050 PASS | 1.5d |
| 7 | PR3 快照/回放/stateAt/持久化 | P0 | PR1/PR2 | CHK-051/052 PASS；因果测试 0 泄漏 | 2d |
| 8 | PR4 demo 入仓 + schema v2 + 前端 | P0/P1 | PR1–3 | demo 可复跑、manifest 稳定、schema 校验 | 2d |
| 9 | PR5 清理/CI/文档 | P1/P2 | 全部 | CI 全绿、legacy 隔离、文档生成 | 1.5d |

**Stop-the-line（在 PR1–PR3 完成前）**：不得用当前 codebase 产出对外 demo、回测或任何买卖点结论；如需临时演示，只能作「结构原型（已知缺陷清单随页展示）」。所有修复按「先不变量测试（红）→ 修 → 变绿」顺序提交，禁止先改代码再改测试。

---

## 8. 验证方式（可执行）

### 8.1 断言与测试矩阵

| 验证层 | 内容 | 命令/用例 | 通过标准 |
|---|---|---|---|
| 系统断言 | 本文 45 项（修复后对应用例更新） | `python system_audit.py` | 结构/信号/回放类全部 PASS（基线现 9/45） |
| 不变量（property） | 链连续、方向交替、覆盖、不破起点、端点位置、center⊆rung、四值单源、时间戳 `confirmed_at>=max(端 bar)` | `tests/invariants/test_structure.py`，对 `sh000001_1m.csv`、`sh999999_2015.csv`、`sz399001_full.csv`、`sh999999_full.csv` + 随机删/重/复制 K 线 fuzz≥100 | 0 violation |
| 因果回放 | `state_at(c)` 与 `rebuild(bars[:c+1])` 逐字段相等；`max(confirmed_at)<=c`；未完成 bars=c-born+1 | `tests/test_replay_causality.py`（200 采样 + 首尾） | 0 FAIL |
| 背驰判定反例 | 5 条误判样本（C5/C9/C16/C21/C24）必须 `NO_DIV` 或 `THIRD`；3 条构造的正例（真离开段 + 各门）必须 `CONFIRMED` | `tests/test_signal_rules.py` | 全部符合判定树 |
| 状态机 | 确认→破位→INVALIDATED（构造 bar 序列）；回放任意 cursor 状态一致；信号数量=buy3/sell3=25 | `tests/test_state_machine.py` | 通过 |
| 趋势 D4 | 构造 4 中枢同向分离链→1 条趋势（4 中枢）；重叠对→断开；交替→断链 | `tests/test_trend_d4.py` | 通过 |
| 持久化 | `load_state(state_dict())` 等价 + 耗时 <0.2s + 不重放 bars | `tests/test_state_roundtrip.py` | 通过 |
| 展示契约 | `demo_data.json` 过 JSON Schema v2；`meta` 全来自 manifest；前端不读未导出字段；颜色/术语表；cursor 检索无未来 | `tests/test_view_contract.py` + 浏览器 console 断言 | 通过 |
| 确定性 | 同一 CSV 连续构建 3 次 `manifest.snapshot_sha256` 一致；不同进程一致 | CI step | 3/3 一致 |
| 回归 | 旧 89 项中**契约类**保留；数值 baseline 带 `spec_version` 更新并人工评审 diff | `pytest tests -q` | 0 unexpected fail |

### 8.2 测试基线重定流程（替代「改断言做绿」）
1. 先新增不变量测试并允许其红（记录现 36 FAIL 为 basline）。
2. 每个 PR 只修一个根因，贴 `system_audit` 前后对比。
3. 旧 golden 失败逐条分类：① 锁旧缺陷（删除，如 test_rungs 跨段断言）② 真实回归（修代码）③ 口径变化（写 `spec_version` 新 golden 并评审）。
4. 任何「为保 89 passed」的回退提交一律拒绝。

### 8.3 迁移期影子运行（可选但推荐）
- 新旧引擎并行跑同一数据，输出对象级 diff（`match by id/parent + fields`），只对差异做分类（预期差异 = 本次修掉的根因），连续 3 个交易日/3 个标的无未解释差异后再切主。保留 `engine_v2` feature flag 与回滚开关。

---

## 9. 风险与影响说明

| # | 风险 | 触发 | 影响 | 缓解/回滚 |
|---|---|---|---|---|
| R1 | 修 STR-01/05 后段/走势段数量与手绘基准变化（155 段、17 段可能改变） | 合入 PR1 | 旧 golden、报告、截图全变；团队质疑「改坏了」 | 先立不变量 + 双跑 diff；把变化逐条归因到 CHK；以「链条连续/嵌套/口径」为验收而非旧数字；保留旧版 tag |
| R2 | D1「中枢必须在同一走势段」是 v2.1 新约束；若 owner 仍要跨段，修 PR1-4/CTR-01 方向反转 | PR0 裁定 | 返工 1–2 天；center/back 计数大变 | §10 A1 先签；代码可先拆字段与门禁（不改变中心跨段），裁定后再改切分顺序 |
| R3 | 加 B0–B3/MACD 门后几乎无「背驰买点」 | PR2 | 产品/用户认为系统变「不灵」；demo 5 个买点清零 | 预期管理：原 5 个是三买回抽段误标；三类点仍 25 个（改由 THIRD type 正确输出）；提供 gate 诊断层解释「为什么不是背驰」 |
| R4 | 旧 89 测试大量失败 | PR1/PR2 | 阻塞合并；有人偷偷改断言 | 分层测试+基线重定流程（§8.2）；CI 禁止无评审改 golden；PR 必须贴 FAIL→PASS 表 |
| R5 | `stateAt` 全 cursor 预算（16320 × 重算）不可接受 | PR3 | 回放卡顿/内存涨 | 事件日志重放 O(events) + 每 256 bar checkpoints；或预计算压缩快照；定性能预算（state_at 单次 <50ms，全量预计算 <60s） |
| R6 | schema v2 破坏现有前端/报告/其它 agent 消费者 | PR4 | 页面白屏/字段 undefined | 双写过渡期：v1 兼容适配层（只由 v2 投影）；版本协商；契约测试；灰度 |
| R7 | 删除/归档 v9/chanbei/divergence 有人依赖旧函数 | PR2/PR5 | ImportError；旧脚本失效 | 保留 `legacy/` shim 一个版本周期并打 DeprecationWarning；搜全仓 import（本仓仅 tests 引用） |
| R8 | 单一数据样本（sh000001 68 日）过拟合 / 修法在其它标的失效 | 全程 | 新 bug 漏检 | 用 sh999999/sz399001 既有两个 CSV + 随机合成数据做不变量；对一字板/跳空/停牌补 fixture；不对数值做硬编码 |
| R9 | 价格口径双源语义（structural vs range）在 UI/风控混用 | PR1-4 | 用户仍可能拿端点价当止损而与中枢 DD 不一致 | 页面/JSON 明确双字段与 legend；禁止把 `range_*` 混称为「线段端点」；§10 A2 确认 |
| R10 | 修复范围蔓延（重写引擎/全量重算） | — | 工期失控、引入新回归 | 以本方案 PR0–PR5 为上限；每 PR ≤4 天；不做无关重构；每步可独立回滚 |

**受影响范围清单**：`src/chanstruct/*`（segment/bi/rungs/pivot/engine/snapshot/trend/divergence/signals/level_chain/config/types）、`src/chanbei/*`（去留）、`_work/make_struct_report.py`、`tests/*`、`demo/*`（待入仓）、`schema/*`、所有历史产物（报告 HTML、demo_data.json、旧快照）；对外消费者：demo 页面、报告脚本、任何直接用 `Pivot.leave_seg`/`DivergenceV9`/`signals` 的 agent 工具。

---

## 10. 待裁定清单（修复前必须由口径 owner 签字）

| # | 问题 | 选项 | 建议 |
|---|---|---|---|
| A1 | 中枢是否必须完全落在同一走势段（口径 D1 vs PivotBuilder 跨段 + test_rungs 锁跨段） | 严格同段 / 允许跨段（需修订口径） | 严格同段，按 v2.1；重定 test_rungs |
| A2 | 中枢四值/背驰力度用「结构端点价」还是「区间原始极值」（§3.4 注允许标准化） | 结构端点 / 区间极值 | 四值用区间极值但必须显式 `price_basis` + 双字段；端点类判断用结构端点；不得混用 |
| A3 | `leave_seg` 拆分后的字段名与兼容策略 | `depart_seg + seal_seg` + 旧别名 | 按本方案，下个大版本删旧名 |
| A4 | 盘整背驰是否作为「类一买」入信号，还是仅结构记录 | 入信号（标弱）/ 只记录 | v2.1 §7.4：可入但标 `PAN_DIVERGENCE/类一`，不与 FIRST 同列 |
| A5 | 是否保留 v9 `build_centers` 作为「候选对照」 | 删除 / 仅对照 | 移 `legacy/`，主链禁用；对照必须走同一 `Center` schema |
| A6 | `chanbei`（v8）去留 | 归档只读 / 改造接入 / 删除 | 先归档只读，禁止与主引擎并行产出对外结论 |
| A7 | 10-13 这类「结构端点跳过、区间极值更低」的展示与风控口径 | 展示双标签 / 只显示结构端点 | 双标签：`结构端点 3836.91` + `区间极值 3800.11（未成笔，供风控）`；不得把二者混为同一字段 |

---

## 11. 局限与未覆盖

- 仅审一个运行样本（`_work/sh000001_1m.csv`，16320 根 1m / 68 日）与一个 config 默认值；`sh999999_2015.csv`、`sz399001_full.csv` 只用于既有单测，未做全量 system_audit。
- `src/chanbei/` 2,892 行只做到依赖/结构审查与 README 对照，未纳入 45 条复算；其内部口径问题需另立任务（建议先归档不再演进）。
- `build_demo.py`、前端模板不在代码库/zip 内，故 demo 层只按输出字段与上一轮已提取的 `_app.js` 反推；本方案的修复以「系统能力→统一视图→demo」为方向，前端文案/布局的详细重构见上一份《demo 审核报告》§2，此处不重复。
- 无 git 历史（只有 zip），无法区分哪些改动是 12-15 交接后的回退/临时补丁；本报告只对当前文件内容负责。
- 「89 passed」为当前 Python 3.13 环境实跑；未验证更低 Python 版本。

---

## 附录 A：CHK 码 → 问题 ID 对照

| CHK | 结果 | 对应问题 | 一句话 |
|---|---|---|---|
| CHK-001~005 | PASS | 来源证明 | config_hash、中枢/三类点字段、v9 复现 5 条均与 demo 一致 |
| CHK-006 | FAIL | ARCH-02 / CTR-04 | v9.build_centers 30 ≠ PivotBuilder 26 |
| CHK-010/011 | FAIL | STR-01 | 线段 9 断链、7 同向相邻 |
| CHK-013 | FAIL | STR-02 | 14 笔确认时点早于端点 |
| CHK-021/022 | FAIL | STR-03 | rung confirmed_at 全空；状态两套 |
| CHK-023 | FAIL | STR-04 | snapshot 把 tentative 段混入 rung |
| CHK-024/025/026 | FAIL | ARCH-03 / STR-06 | upper 不在快照；1 vs 2 段；覆盖缺 45.1% |
| CHK-030/031 | FAIL | CTR-01 | 11 中枢不属任何 rung；9 切点切穿 8 中枢 |
| CHK-032 | FAIL | STR-07 | Pivot 四值双价源（P22 差 0.39） |
| CHK-034 | FAIL | CTR-02 | leave_seg 24/25 不沿自身方向越界 |
| CHK-035 | FAIL | ARCH-06 | 级别字符串三套 |
| CHK-040 | FAIL | ARCH-01 | 引擎 74 vs v9 5 |
| CHK-041 | FAIL | SIG-01 | 5/5 背驰离开段未越界 |
| CHK-042 | FAIL | CTR-06 | 4/5 CONFIRMED 未过 MACD 门 |
| CHK-043 | FAIL | SIG-04 | 5/5 失效仍 CONFIRMED |
| CHK-044 | FAIL | SIG-01 | 5/5 与三类点同段 |
| CHK-045 | FAIL | SIG-03 | 引擎 0/25 三类点信号 |
| CHK-046 | FAIL | SIG-02 | 引擎 trend 背驰仅 7/35 在中枢离开段 |
| CHK-047 | FAIL | CTR-03 | ZD/ZG 25 对全分离却 0 趋势 |
| CHK-050 | FAIL | SIG-04 | Signal 无 state/invalidated_at |
| CHK-051 | FAIL | STA-01 / ARCH-04 | 无 as_of/stateAt |
| CHK-052 | FAIL | STA-02 | load_state 忽略 snapshot 重放 16320 根 |
| CHK-053 | FAIL | CTR-07 / ENG-02 | assert_level_contract 生产调用 0 |
| CHK-054 | FAIL | ENG-02 | level_chain 4 处硬编码 ok=True |
| CHK-055 | FAIL | ARCH-05 | 无 build_demo.py |
| CHK-056 | FAIL | ARCH-08 | chanbei 0 处 import chanstruct |
| CHK-057 | FAIL | STA-04 | CLI 文档 HTML 实际 JSON |
| CHK-058 | FAIL | ARCH-07 | config 无口径版本 |
| CHK-059/060/061/062 | FAIL | STR-05 / STR-07 / ENG-01 | 3-3 仍在、拒绝零宽、_normalize 静默改写、测试锁跨段 |

（完整 45 行输出：`system_audit_output.txt`）

## 附录 B：复算命令与文件

```bash
python system_audit.py          # 45 checks, PASS 9 / FAIL 36
```
- 审核脚本：`system_audit.py`、输出 `system_audit_output.txt`
- 代码库副本：`repo/chanstruct-main`（`pytest tests -q` → 89 passed）
- demo 输出样本：`source/demo_data.json`
```
