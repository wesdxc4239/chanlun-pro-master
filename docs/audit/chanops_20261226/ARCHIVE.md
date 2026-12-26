# chanops_20261226 审计材料归档说明

- 归档时间：2026-12-26
- 来源材料目录（只读）：`/home/trae/materials/chanops_fixpkg_20261226`（88 个文件；`SHA256SUMS.txt` 收录 87 个，`sha256sum -c` 全部 OK）
- 归档分支：`fix/chanops-20261226`（从 `main@89ce96d` 切出，只本地提交）
- 归档原则：证据与口径母版入仓；与仓库逐字节相同的文档只在本文记哈希；代码只读快照不入仓（避免第二真相源）。

## 1. 来源 → 落点对照

| 来源（材料包内相对路径） | 落点（仓库内相对路径） | sha256 | 性质 |
|---|---|---|---|
| `01_方案与审核/系统层修复方案_chanstruct_20261226.md` | `docs/audit/chanops_20261226/01_方案与审核/系统层修复方案_chanstruct_20261226.md` | `4155da1b2f176103800aad17c885cb04f54baf011956b973be2dbf182af21733` | 证据（本批执行依据） |
| `01_方案与审核/系统层修复方案_chanstruct_20261226.html` | 同目录同名 `.html` | `5c9cc42592e5f0f42300c337b07461e61a3b2a53a17018070656c2e6e4efd9d3` | 证据（渲染版） |
| `01_方案与审核/缠论演示系统审核报告_20261226.md` | 同目录同名 `.md` | `e86fdf8e693e730662512463165a12e2bcd21db925b941f46ede896021979e2c` | 证据（演示层审核） |
| `01_方案与审核/缠论演示系统审核报告_20261226.html` | 同目录同名 `.html` | `9f372c2826fc656f1bacdd62f39a72ba7711e07256d4ea2e7835e7f53d690fde` | 证据（渲染版） |
| `01_方案与审核/演示层复核_demo_audit_20261226.md` | 同目录同名 `.md` | `69b6591791761c31bdbab253b5dcd4fc7675ce24db0d0f35e138fc82436f58bb` | 证据 |
| `01_方案与审核/缠论计算逻辑复核报告_20261218.html` | 同目录同名 `.html` | `dd03bc2d122a13aaa385a6131a74670e67dbd440f823e6e01485b6841f202d47` | 证据（历史复核） |
| `01_方案与审核/agent_team_prompt.md` | 同目录同名 `.md` | `0818cd0a49034f9add72e598ea8657076b2063c84fea5dedb0dc17590c0dfce6` | 证据（原始提示词，见 §3.1/§3.2 差异） |
| `01_方案与审核/system_audit.py` | 同目录同名 `.py`（快照）；入仓可运行副本见 `tools/system_audit.py` | `62863547bfef13e7ce140c56613adebae5764a7cc0e436c3af717ad3eed180d6` | 证据（脚本原件快照） |
| `01_方案与审核/system_audit_output.txt` | 同目录同名 `.txt` | `1798c61265e421206f42e0e247153715e8ed149631bc490bb28291efd5e9cf84` | 证据（45 项基线输出） |
| `06_待签与待建文档/口径争议单_A1-A7_待签.md` | `docs/audit/chanops_20261226/06_待签与待建文档/口径争议单_A1-A7_待签.md` | `f2bb5cf1c0dd2b3ec8f0ad2df1cd30591b59cf756588993a6d4cbd03a542d6d5` | 证据（待签，未裁决） |
| `SHA256SUMS.txt` | `docs/audit/chanops_20261226/SHA256SUMS.txt`（逐字节原样） | `c5982ee1762c85b0cab433995c00f97c668a0d612febc524ef76a64848e54fda` | 证据（包内校验清单） |
| `02_口径与治理/缠论Agent_口径与计算说明_v2.0（即v2.1）.md` | `docs/spec/缠论Agent_口径与计算说明_v2.1.md`（改名，内容一字未改） | `98bc14d9c1f09ea68d14ba3c571fd03654b74bb6fab29cfdaecd54ec8b8901fb` | 口径母版（最高口径） |
| `04_数据与输出样本/demo_data.json` | `docs/audit/chanops_20261226/data/demo_data.json` | `60e4628d483e9aae9abcae463c327e21d2623d957760d67e6347d5a0a67d4e75` | 证据（被审 demo 制品，1,658,899 B） |

说明：`SHA256SUMS.txt` 按指令原样保留，其中相对路径以材料包根为基准（如 `01_方案与审核/...`、`05_代码库只读快照/...`），不改写为仓库相对路径；本表给出仓库落点。

## 2. 未入仓的项与理由

| 项 | 处理 | 理由 |
|---|---|---|
| `05_代码库只读快照/`（全部 77 个文件） | 不复制 | 已核事实：与仓库 `HEAD 89ce96d` 逐文件一致（排除包内未收录的 `_work/`、`ref/`、`divmon_test/`）。复制会造第二真相源，代码依据以仓库 HEAD 为准。 |
| `03_系统现有文档/README.md` | 不复制，仅记哈希 | 与仓库 `README.md` 逐字节一致：`356dddcb30b6863282097c683b77372bc9b999aec0bbba08135ddda9f658853f` |
| `03_系统现有文档/docs_MANIFEST.md` | 不复制，仅记哈希 | 与仓库 `docs/MANIFEST.md` 一致：`40644ae8ae171d9212dbe6f9fa1bf04afd0cf42a730e72152a4ee708a0bb0a1e` |
| `03_系统现有文档/docs_handover_20261215.md` | 不复制，仅记哈希 | 与仓库 `docs/handover_20261215.md` 一致：`de47e0e5debf84db9d197272fb4e9818aaa740df18462adbb0fb9e512f2de060` |
| `03_系统现有文档/pyproject.toml` | 不复制，仅记哈希 | 与仓库 `pyproject.toml` 一致：`70fcd3df00d832567caac4fcb573e46e94cd25d7c0824c23b99d12806bc0e09a` |
| `02_口径与治理/2026-11-29-chanbei-v7-design.md` | 不复制，仅记哈希 | 与仓库 `docs/superpowers/specs/2026-11-29-chanbei-v7-design.md` 逐字节一致（`diff` 无输出）：`de8c9129b61b674ecdbcde8575347bab74eaf80d9faa570bb6fff0cdb125b959` |
| `04_数据与输出样本/` 4 个 CSV | 不入仓 | 仓库 `_work/` 已有同名同哈希文件：`sh000001_1m.csv` `bd0167271dcd67bffb58deab4ff480f6e6f971762c263f8d28f75aff1ec33983`、`sh999999_2015.csv` `364aacb45c5d1062cb4b8da356696b7b9733b1cf3358ebdfde3b4cea56c5307a`、`sh999999_full.csv` `d77bb30e6e133b6eb5f4b472aa1fab615806c9b833f9a80a42e26148a097b9e5`、`sz399001_full.csv` `45f110d6bf8fab1bf12918d9d8912aa249f40a95a2bceef023d612bdb57adb64` |
| `00_索引_文档清单.md` | 不复制 | 包级导航文件，非证据；其内容已被本表覆盖。 |

## 3. 三条差异（只记录，不裁决）

### 3.1 审计脚本与断言数量：提示词 vs 包内实际

- `01_方案与审核/agent_team_prompt.md` 第 2 行引用的是 `audit_checks.py`「当前 33 项中 25 FAIL」。
- 包内实际提供的是 `system_audit.py`，实测 `45 checks, PASS 9, FAIL 36`（见 `system_audit_output.txt`）。
- 本批以 `system_audit.py` 为准；`audit_checks.py` 不在包内，无法复现。

### 3.2 提示词 PR1 第 2/3 条已被方案 §0「两处校准」用实算否定

- 提示词 PR1-2：「修复包含处理极值丢失：2025-10-13 low=3800.11 被合并掉」。
- 提示词 PR1-3：「端点必须=区间极值」。
- 方案 §0「对上一份《demo 审核报告》的两处校准」实算结论：`inclusion.merged[4638].low` 仍是 `3800.11`、`low_src=5760`；该处低位未成笔是因为顶/底分型中心相邻（gap=1 < `bi_min_fx_gap=2`），属「结构端点跳过 V 型极值」。口径 §3.4 明文**禁止把「端点必须是段内极值」写成校验**。
- 因此本批按方案执行、不按提示词原文执行：不改包含处理极值逻辑，不把「端点=区间极值」写成断言；真实缺陷按 CHK-013/CHK-032（双价源/时间戳）处理。理由出处：方案 §0、口径 §3.4。

### 3.3 05 只读快照与 HEAD 逐字节一致

- 包内 `05_代码库只读快照` 与仓库 `HEAD 89ce96d` 逐文件一致（排除包内未收录的 `_work/`、`ref/`、`divmon_test/`），故不再入仓；行号引用以仓库 HEAD 为准，等价于快照。

## 4. 复现入口

- 审计脚本可运行副本：`tools/system_audit.py`（断言体与包内 `system_audit.py` 相同，仅路径参数化；`diff` 见提交说明）。
- 基线输出（入仓后 HEAD 状态复跑）：`docs/audit/chanops_20261226/system_audit_baseline.txt`。
- 被审制品：`docs/audit/chanops_20261226/data/demo_data.json`（sha256 `60e4628d…`）。
