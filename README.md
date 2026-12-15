# chanstruct

缠论结构分析引擎（方言规格 v0.1）。

把 1 分钟 K 线逐层解析为可复核的结构对象：

```
K线 → 包含处理 → K线分型 → 笔 → 特征序列/缺口 → 线段
     → 线段中枢 → 走势段 → 走势类型 → 背驰 → 买卖点
```

每一层都以「口径显式、结果可复现」为前提：规格已冻结的语义固化为默认值，规格未覆盖的边界情况一律给出配置项与默认值，不做静默选择。

## 背驰监测内核 v7.0（`chanbei`）

按《缠论背驰系统_系统提示词_投放版_v7.0》重建的逐根监测内核，与上面的结构引擎相互独立：

```
K线 → 包含/分型/笔/中枢(confirm_bar) → 力度内核 → 逐根状态机 → 区间套 → 买卖点
```

力度固定为 `R = 0.45·r_amp + 0.35·r_speed + 0.20·r_ctr`，`r_speed ≡ r_amp·T_b/T_c`，
不存在独立耗时项；`progress<1` 只允许 `SPEED_DECAY`，生长段永不 `CONFIRMED`。

```bash
# 逐根回放，输出三张表 + 当下行 + 诊断
python -m chanbei run --csv 数据.csv --out out/v7_result.json --report out/v7_report.txt

# 机器验收（golden / 前缀一致性 / 密度 / 结构源比例 / 完整性）
python -m chanbei verify --csv 数据.csv --out out/v7_accept.json

# 直接吃上游结构夹具（bars + bis + centers，字段 conf_bar / close_conf_bar）
python -m chanbei run --fixture tests/fixtures/v7_fixture.json
```

设计文档：[docs/superpowers/specs/2026-11-29-chanbei-v7-design.md](docs/superpowers/specs/2026-11-29-chanbei-v7-design.md)。

## 特性

- **七层链路完整**：包含处理、分型、笔、线段、线段中枢、走势段、背驰与买卖点。
- **增量与全量等价**：`update(bar)` 逐根推进，`rebuild(bars)` 用同一状态机确定性复放；测试另用独立实现校验前两层。
- **口径可配置、可追溯**：`ChanConfig` 覆盖笔的新旧标准、同向分型顺延、缺口三类折算、线段终结与延续、中枢期初日期等关键歧义点，配置哈希写入快照。
- **信号只取已确认结构**：tentative 结构仅用于人工核对，不进入信号层。
- **自包含可视化**：输出单文件 HTML，笔 / 线段 / 中枢 / 走势段分层可开关，可直接双击打开。
- **快照导出**：一次运行输出 JSON 快照，含全部结构对象与配置哈希。

## 环境要求

- Python >= 3.9
- 运行依赖：PyYAML
- 可选：pandas / pyarrow（数据处理）、pytest（测试）

## 安装

```bash
pip install -e .
# 含测试依赖
pip install -e ".[dev]"
```

## 快速开始

自检（复现规格中的上证笔实例）：

```bash
chanstruct selftest
```

生成内置示例的 HTML 标注图：

```bash
chanstruct demo --out out
```

对本地 CSV 行情跑全链路：

```bash
chanstruct run --csv _work/sh999999_full.csv --out out/sh.html --symbol SH --freq 1m
chanstruct run --csv _work/sz399001_full.csv --out out/sz.json --symbol SZ --freq 1m
```

- `--out` 以 `.html` 结尾时输出可视化页面，否则输出 JSON 快照。
- `--config` 可传入 YAML 配置文件，字段与 `ChanConfig` 一一对应。
- 运行结束打印 `config_hash / bars / bis / segments / pivots / signals` 统计。

### CSV 格式

首行表头，列顺序不限，必需列：

```csv
dt,open,high,low,close,volume
2025-09-01 09:31,12800.12,12810.45,12795.30,12805.66,123456
```

`dt` 支持 `YYYY-MM-DD HH:MM[:SS]`、`YYYY/MM/DD` 等常见格式；`volume` 可省略。

### Python API

```python
from chanstruct import ChanConfig, ChanEngine, CsvBarFeed

cfg = ChanConfig(level="1m", pivot_start_dt="2025-09-01")
bars = list(CsvBarFeed("_work/sz399001_full.csv", symbol="SZ", freq="1m"))
snap = ChanEngine(cfg).rebuild(bars)

print(snap.config_hash, len(snap.bis), len(snap.segments),
      len(snap.pivots), len(snap.signals))
```

增量方式：

```python
engine = ChanEngine(cfg)
for bar in bars:
    signals = engine.update(bar)   # 返回该根 K 线触发的信号
```

## 目录结构

```
src/chanstruct/
  types.py       结构对象定义（Bar/MergedBar/Fractal/Bi/Segment/Pivot/Rung/Trend/Signal）
  config.py      口径配置 ChanConfig（默认值即规格值）
  feed.py        行情源与信号出口边界（CsvBarFeed / SignalSink）
  inclusion.py   包含处理
  fractal.py     K线分型
  bi.py          笔
  segment.py     线段（特征序列分型、缺口情形）
  pivot.py       线段中枢（区间锁定、延伸/封口、三类点）
  rungs.py       走势段（极值先决、中枢扩展拆分、段内最少三笔）
  trend.py       走势类型
  macd.py        MACD 指标
  divergence.py  背驰判定
  signals.py     买卖点
  levels.py      级别递归映射
  engine.py      引擎装配（update / rebuild / snapshot）
  snapshot.py    结构快照
  viz.py         单文件 HTML 可视化
  cli.py         命令行入口
tests/           分层测试（笔/线段/中枢/走势段/锁定点）
```

## 关键口径

- **笔**：新笔（至少 5 根原始 K 线）；同向分型仅在更极端时顺延；顶必须严格高于底。
- **线段**：以特征序列分型作为唯一终结依据；缺口只影响确认时点，不移动端点；默认关闭「笔破坏后延续」通道，需要时由 `segment_forbid_broken` 开启。
- **线段中枢**：期初三根连续重叠线段锁定 ZG/ZD，延伸/封口与三类点均在此区间上判定；`pivot_start_dt` 之前的线段只作进入段/预热。
- **走势段**：
  - 首段起点必须是「第一个走势极值的线段结构特征序列分型」，该极值需高于/低于此前全部线段的高/低点；
  - 按线段结构特征序列分型直接切分；段内拆分只允许两类触发：线段中枢扩展（自身或相邻中枢达九段及以上）、中枢内线段达九段及以上；
  - 每段至少三条线段，且段内存在连续三条有重叠区间的线段。
- **缺口三类折算**（`gap_enabled`，默认关闭）：与笔同向折算 1 根实体 K 线；与笔反向且通过准入折算 1 笔反向笔；与线段反向且包含最后一个中枢区间折算 1 条线段。不按幅度筛选。

## 测试

```bash
pytest
```

测试覆盖包含处理与分型（独立实现交叉校验）、笔的成笔与顺延、线段终结、中枢区间与三类点、走势段切分与锁定点。

## License

MIT
