---
name: research-stats-analysis
description: >
  科研数据统计分析与结果解读。当任务要求对科研/实验数据做描述统计、组间比较与假设检验、
  效应量与置信区间计算、相关性/回归/列联分析、统计图制作或结果解释，或输入包含
  /input/case.json、数据字典(data dictionary)、统计任务说明与 output_contract 时使用。
  触发词：统计分析、假设检验、t检验、方差分析、ANOVA、非参数检验、正态性、方差齐性、
  效应量(effect size)、置信区间(confidence interval)、多重比较、相关性、回归、
  结果解读、显著性、p值、数据查询、describe/compare/correlate/statistical test、
  scientific data analysis、/input/case.json + 数据表/数据库。
  不适用：实验方案设计、样本量估算、机器学习建模、论文写作、数据库运维。
---

# 科研数据统计分析与结果解读 Skill（v2）

把一份带缺失值、异常值、重复记录的科研数据，按数据字典与任务要求完成
**描述统计 → 假设检验 → 效应量与置信区间 → 图表 → 结果解释** 的全链条分析，
输出**可复核、可复跑、数字全部由脚本计算**的结构化结果。本 Skill 面向 Harbor 运行时：
输入在 `/input/case.json` 与 `task.md`，工作目录 `/app/work`，最终结果写到 `/app/output`。

脚本闭环：`plan_from_case.py`（草拟计划+待确认问题）→ `analyze.py`（确定性统计）→
`finalize.py`（自动回填 output_contract 生成 result.json）→ `validate.py`（提交前硬门槛）。

## 一条不能违反的底线

1. **先读 case.json 与数据字典，再动数据。** 字段语义、单位、主键、缺失约定、
   任务问题全部来自 `/input/case.json`、`task.md` 与组织方提供的字典/材料。
   没依据的分析等于编数；有歧义时写进 `clarify_questions`/`human_review`，不硬猜。
2. **缺失值只标记、不填补。** 禁止按均值/中位数/0 填补；禁止把缺失当 0 参与统计。
   每个统计量给出样本链 `n_chain`（输入行→去重后→有效值）。单列缺失率 >50% 时
   **脚本强制不做该列推断**并标记待人工确认。
3. **异常值只标记、不删除。** Tukey 1.5×IQR 且 3×MAD 标记，保留原位参与主分析；
   所有比较/相关/回归另给"剔除异常标记行"的敏感性对照（不替换主结果）；若主分析与
   敏感性结论翻转，自动写入 `human_review`。
4. **重复记录必须交代。** 按主键或整行完全一致识别重复，记录重复组数与组大小、删除行号；
   列联表等"重复组合是合法观测"的数据用 `dedup.enabled=false` 或 `keep="all"` 关闭去重。
5. **检验方法由数据决定，不由习惯决定。** 每次比较前做 Shapiro–Wilk 与 Levene（中位数中心），
   按 `references/decision-rules.md` 决策表选择：Student t / Welch t / Mann–Whitney U /
   ANOVA+Tukey / Welch ANOVA+Games–Howell / Kruskal–Wallis+Dunn(Holm) / 配对 t / Wilcoxon；
   禁止把 k 组塞进两样本 t；假设检验轨迹写入 `method_trail`。
6. **每个结论必须带效应量与置信区间。** Cohen's d/Hedges g、η²/ω²、η²_H/ε²、rank-biserial、
   HL 位移、Cohen's dz、Cramér's V、OR、R²、斜率等均给 CI 与量级粗判；CI 与检验同源
   （Student t 用合并方差 CI、Welch 用 Welch CI、配对用差值 t CI），并自动核对
   "CI 排除 0 ⇔ p<α"；置信水平由 `output.confidence_level` 贯通（默认 0.95）。
7. **报告里的每个数字都来自脚本输出，不手写。** `finalize.py` 按 output_contract 字段名
   语义自动回填并记录源指针；`validate.py` 逐一核对 result.json 与 `analysis_summary.json`
   相等（防止手改数字）、检查占位符清零与禁用表述清零。
   CI 是总体参数区间估计，不是个体取值范围；非显著不等于无差异；不写"证明""有效"。

## 输入与输出

运行时输入（以实际文件为准，不要凭标签猜内容）：

- `/input/case.json`：本案例定义，含任务说明、材料路径、`output_contract`（result.json
  必须回填的字段清单）与 `case_id`。**第一步读它。**
- `/input/task.md`：本题总任务书。
- 材料文件：数据表（CSV/TSV/XLSX）、SQLite 数据库、数据字典/字段说明。
  位置以 case.json 与 `environment/resources.yaml` 为准。

输出（全部写 `/app/output`，均由脚本生成）：

- `result.json`：`finalize.py` 回填 case.json 的 `output_contract` 全部字段 + `case_id`，
  另含 `status/status_reason`、`confidence_level`、`sources`、`uncertainty`、`limitations`、
  `change_summary`、`human_review`、`interpretations`、`artifacts`、`_meta`（字段来源指针）。
- `analysis_summary.json`：全部统计结果（方法选择轨迹、检验、效应量、CI、敏感性、n_chain、
  缺失模式、sha256、图）。
- `interpretation.json` / `interpretation_draft.md`：逐分析四要素（方向/大小/确定度/边界）
  自动草案 + caveats（非显著、非参数口径、敏感性、多重校正）+ CI 含义句。
- `report.md`：人可读报告（数字引用 summary，含 CI 口径与跨分析校正说明）。
- `data_quality.md`：字段级质量报告（缺失/异常/重复组/强制转换/换算，全部脚本计算）。
- `cleaned_data.csv`、`change_log.csv`：规范数据表与行级变更记录（`_src_row/_row_status`）。
- `figures/*.png`：150 dpi 统计图，标题注明字段、单位、样本量。
- `environment.log`：Python/库版本、seed、运行时间与命令行。

## 工作流程（严格按序，控制请求预算）

### 第 0 步：定位文件（1–2 次工具调用）

- 读 `/input/case.json`、`task.md`；列出 case.json 声明的材料路径并确认实际文件存在。
- 本 Skill 脚本与 SKILL.md 同目录（评测方装于 `/skills/weekly-skill`），
  路径记为 `$SKILL/scripts/...`；先确认 `python3 $SKILL/scripts/analyze.py --help` 可运行。

### 第 1 步：读数据字典与任务（1–2 次）

读 `case.json` 的任务文本/`output_contract`、字典/字段说明（数据库材料可先跑
`db_probe.py` 看表结构与样例行）。记下：列名→含义/类型/单位、缺失占位符、主键、
分组变量、任务要求（描述/比较/相关/回归/列联）与输出字段。

### 第 2 步：草拟并核对 plan（1–2 次）

```bash
python3 $SKILL/scripts/plan_from_case.py --case /input/case.json \
  --out /app/work/plan.json --profile-out /app/work/profile.json
```

脚本会读材料（csv/tsv/xlsx 标准库读取，sqlite 列全部表并生成 `SELECT *` 查询）、
profile 列类型/缺失/重复/单位线索、按任务句关键词草拟 `analyses` 与 `figures`，并打印
`CLARIFY_QUESTIONS`。**必须逐条处理**：
- 数值阈值分组（如"age_days≤28 为 early"）→ 在 SQL 里写 `CASE WHEN ... AS age_group`
  （并确认查询输出包含该列）或在 plan 中显式写分组；
- 单位/换算、去重口径（自增 id 不参与判重）、配对键 `pair_col`、列联表关闭去重；
- 把未解决的澄清问题写入 result.json 的 `human_review`/`uncertainty`（见第 5 步）。
- 完整字段说明见 `assets/plan.template.json`；`output.confidence_level` 默认 0.95，
  `family_correction=true` 可加跨分析 Holm 校正。

### 第 3 步：跑统计脚本（1 次命令）

```bash
python3 $SKILL/scripts/analyze.py --plan /app/work/plan.json --work /app/work --out /app/output
```

脚本确定性运行（固定 seed），输出上文全部产物；异常时写 `status=failed+traceback` 到
summary 并以非零退出码结束，不覆盖无关文件。

### 第 4 步：核对（1–2 次读文件）

查看 `analysis_summary.json` 的 `status/warnings/human_review` 与 `data_quality.md`：
- 每个任务的方法、n、p、效应量、CI、敏感性、n_chain 是否齐备；`decision.reason` 与
  `method_trail`（Shapiro/Levene）是否自洽；`consistency` 是否全为 true；
- 缺失/异常/重复/换算条数与 `cleaned_data.csv` 对账；有 failed 分析读 `reason`。
计划有遗漏 → 修改 plan 重跑，**不手改脚本输出**。

### 第 5 步：自动回填 result.json（1 次命令 + 至多 1 次补填）

```bash
python3 $SKILL/scripts/finalize.py --case /input/case.json --out-dir /app/output
```

- 按 `output_contract` 字段名语义（中英文、嵌套、list、JSON Schema properties）从 summary /
  interpretation 自动回填，打印 `FINALIZE_OK matched=M/N`；`_unmatched_contract_keys`
  列出未匹配字段（对应值写为 `TODO_REVIEW: ...`）。
- 若 `unmatched>0`：读 `analysis_summary.json` 对应值，用编辑工具把 result.json 中这些
  `TODO_REVIEW` 占位改成脚本产出的真实值/结构（**不得编造**），再进入第 6 步。
- 把第 2 步未解决的 clarify_questions 追加进 `result.json` 的 `human_review`。

### 第 6 步：解释润色与 lint（1 次）

- 以 `interpretation.json` / `interpretation_draft.md` 为底稿；每条结论保留四要素：
  **方向**（谁比谁高/低多少，带单位与组序）、**大小**（效应量+CI+量级粗判）、
  **确定度**（检验方法、统计量、df、p、CI 宽度、假设检查）、**边界**（适用条件、因果限制、
  待人工确认）。数字必须与 summary 一致，不新增 summary 里没有的数字。
- 运行 `python3 $SKILL/scripts/lint_text.py --path /app/output` 确认 `LINT_OK`；
  命中"证明/有效/接近显著/95% 个体"等即改写（脚本会给出替换建议）。

### 第 7 步：提交前硬门槛（1 次）

```bash
python3 $SKILL/scripts/validate.py --case /input/case.json --out-dir /app/output
```

必须看到 `VALIDATION_OK ... failures=0`（检查项：FILES、CASE_ID、CONTRACT、PLACEHOLDER、
HONEST、SOURCES 数字对账、CONSISTENCY、LINT）。任何 `[FAIL]` 先修复再重跑；`[WARN]`
（如敏感性翻转）确认已写入 human_review。然后结束，不再重跑数据。

## 方法选择规则（摘要；细则与公式见 references/decision-rules.md）

- **两组独立**：Shapiro（n∈[3,5000]，否则按大样本处理）+ Levene(中位数中心)。
  均正态且方差齐→Student t（均值差 CI 用合并方差同源）；均正态方差不齐→Welch t；
  任一组非正态且该组 n<30→Mann–Whitney U（rank-biserial bootstrap CI + HL 位移 CI）；
  非正态但各组 n≥30→Welch t（CLT 依据）。
- **k≥3 组**：均正态且方差齐→单因素 ANOVA + Tukey HSD（同步 CI）+ η²/ω²（非中心 F CI）；
  均正态但方差不齐→**Welch ANOVA + Games–Howell 事后比较**（+ 经典 η²/ω² 描述）；
  非正态或小样本→Kruskal–Wallis + Dunn(Holm) + η²_H（bootstrap CI）+ ε² +
  每对事后比较的 rank-biserial 与 HL 位移。
- **配对设计**：差值 Shapiro；正态→配对 t + Cohen's dz CI + 差值均值 CI；
  否则 Wilcoxon 符号秩 + 配对 rank-biserial（bootstrap CI）+ HL 位移。`pair_col` 指定配对键，
  记录未配对剔除数。
- **相关性/回归/列联**：双变量均近似正态→Pearson（Fisher z CI），否则 Spearman（bootstrap CI）；
  回归给斜率 t CI、R² bootstrap CI 与 R² 量级；列联给 χ²、Cramér's V（bootstrap CI）、
  2×2 的 OR（Woolf CI，零格 Haldane +0.5）并在期望频数<5 时另报 Fisher 精确检验。
- **多重比较**：组内事后一律校正（Tukey/Games–Howell/Dunn-Holm）；可选
  `output.family_correction=true` 做跨分析 Holm 校正并在报告注明范围与 α。
- **描述统计**：n/mean/sd(n−1)/median(线性插值 type 7)/Q1/Q3/IQR/min/max/偏度/峰度（excess）/
  10% 缩尾均值/均值 CI/中位数 bootstrap CI；分类频数+百分比+Wilson CI；日期范围；
  `n_chain` 与缺失率；常数列明确"无变异，不做推断"。
- **图表**：组间比较→箱线图/带 CI 误差条柱状图（误差线类型必须标注）；分布→直方图+QQ；
  双连续变量→散点（可加回归线）；饼图不用于推断比较。

## 结果解释与 lint 规则（细则见 references/interpretation-guide.md）

结论回答四件事：方向与估计（带单位、组序）、大小（效应量+CI+量级）、确定度（p/CI/假设轨迹）、
边界（适用条件/剩余不确定性/需人工确认）。固定口径句：
**"95% CI 是总体参数的区间估计（重复抽样下约 95% 的区间覆盖真值），不是个体取值范围。"**
非显著自动加"没有足够证据拒绝无差异，不等于证明无差异；如需等效性结论须预先定义界值并做等效检验"；
非参数路径注明"结论针对分布/中位数（HL 位移），不针对均值"；存在异常标记时注明主分析与敏感性
对照口径。`lint_text.py` 禁用：证明（否定语境除外）、有效/有疗效式断言、接近显著/边缘显著、
"95% 的人/个体"、非显著即无差异、proves/marginally significant 等。

## 异常与失败处理

| 情况 | 处置 |
|-|-|
| 空表/无数据行 | 产出空结果 + 说明"0 行"，status=partial，不异常中止 |
| 单列缺失率 >50% | 描述统计 success + `high_missing` 标记；比较/相关/回归**强制 failed** 并写原因，进 human_review |
| 组内方差为 0 / 组样本量<3 | 记录 warning（常数/样本不足）；相关分析给 failed/partial 原因，继续其余分析 |
| 统计假设不成立 | 按决策表降级（Welch / Welch ANOVA / 非参数），轨迹进 method_trail 与报告 |
| 单位不明/字段单位冲突 | 不做换算，原值保留，`unit` 留空并写 `unit_note`，报告标"待人工确认" |
| 数值列含非数值串/带单位后缀 | 后缀剥离记 UNIT-0；非数值按缺失标记记 COERCE-1 含行号 |
| 重复记录/近重复 | 整行或主键去重记 DEDUP-1（含重复组大小）；近重复（大小写/空白归一后一致）单列待确认 |
| dedup.keys 指向不存在的列 | 单条 warning 并回退整行去重（不再逐行刷警告） |
| 数据库连接失败/表不存在/查询异常 | 捕获异常写 warnings，其余材料继续；失败查询不阻断分析 |
| xlsx 无 pandas | 标准库 zipfile+XML 兜底解析（warning 注明）并给出相同结果 |
| 依赖缺失(matplotlib) | 跳过出图并在 summary/report 注明，不伪造图 |
| 任何脚本异常 | 脚本写 status=failed + traceback 到 summary；Agent 转述并保持诚实 |

原则：**任何无法确定的值都显式暴露，而不是静默处理。**

## 预算纪律（评测为 64 请求 / 900 秒 / 16K tokens 每回复）

- 按第 0–7 步固定流水线，每案例控制在 ~10–14 次请求：读 case/字典 2 次 → plan_from_case 1 次
  → 必要时编辑 plan 1 次 → analyze 1 次 → 读 summary/quality 1–2 次 → finalize 1 次
  →（必要时补填 result.json 1 次）→ lint 1 次 → validate 1 次。不要逐行读大表、
  不要手算脚本已给的数、不要反复换检验方法凑显著。
- 先保存最小可交付（plan+summary+result.json），再补图与解释；时间不够时宁可
  status=partial + 诚实说明，也不交未经验证的数字。

## 依赖与版本

- Python 3.10+；numpy、scipy（必需）；matplotlib（出图，可选）；pandas（可选：
  仅用于 xlsx 读取，缺失时标准库兜底，csv/sqlite 不依赖）。运行时 scientific-python 已预装。
- 新增脚本（finalize/validate/lint_text/plan_from_case/selftest）仅依赖标准库 + numpy/scipy；
  不联网、不写原始文件、确定性运行（固定 seed，同输入同版本必得同字节 summary/report）。
- `scripts/selftest.py` 提供 197 项自测（12+ 统计分支 vs 独立公式对账、确定性复跑哈希一致、
  lint 0 命中、4 种 output_contract 形态 100% 回填 + validate 通过 + 篡改数字必被 SOURCES 拦截）。

## 文件清单

- `SKILL.md`、`SUBMISSION.md`、`README.md`、`GITHUB_URL.txt`、`CHANGELOG.md`
- `scripts/`：`plan_from_case.py`、`analyze.py`、`finalize.py`、`validate.py`、`lint_text.py`、
  `selftest.py`、`db_probe.py`、`goldens/reference_values.json`
- `assets/`：`plan.template.json`、`result.template.json`
- `references/`：`decision-rules.md`、`interpretation-guide.md`、`runtime-contract.md`、
  `self-check.md`、`rubric-map.md`
- `examples/`：`example_case.md`、`example_plan.json`、`example_outputs.md`

## 最小调用示例

见 `examples/`：`example_case.md`（示意案例，明确标注为接口示意）、`example_plan.json`、
`example_outputs.md`（示意输出与 result.json 结构）。**该示例用于说明调用方式与输出格式，
不是正式案例答案。**
