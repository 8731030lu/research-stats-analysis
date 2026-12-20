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

# 科研数据统计分析与结果解读 Skill（v3-candidate：稳定主链路）

把一份带缺失值、异常值、重复记录的科研数据，按数据字典与任务要求完成
**描述统计 → 假设检验 → 效应量与置信区间 → 图表 → 结果解释** 的全链条分析，
输出**可复核、可复跑、数字全部由脚本计算**的结构化结果。本 Skill 面向 Harbor 运行时：
输入在 `/input/case.json` 与 `task.md`，工作目录 `/app/work`，最终结果写到 `/app/output`。

**主路径只有一条命令**：`scripts/analyze.py` 一次产出全部统计结果与可读报告；
Agent 读题 → 写 plan → 跑 analyze → 核对 → 写 result.json。其余脚本（计划草拟、合同草稿、
lint、validate）均为可选辅助，不改变主路径的完成条件。**先保证 result.json 合同字段
100% 完整，再谈扩展。**

## 一条不能违反的底线

1. **先读 case.json 与数据字典，再动数据。** 字段语义、单位、主键、缺失约定、
   任务问题全部来自 `/input/case.json`、`task.md` 与组织方提供的字典/材料。
   没依据的分析等于编数。
2. **缺失值只标记、不填补。** 禁止按均值/中位数/0 填补；禁止把缺失当 0 参与统计。
   区分"未记录/低于检出限/占位符"并报告各类数量。每个统计量的口径（n、缺失剔除数）
   必须写清；单列/成对缺失率 >50% 时脚本会标记 `high_missing` 并写 warning，
   解释中注明该分析基于少量有效样本、结论不确定性高。
3. **异常值只标记、不删除。** 用 Tukey 1.5×IQR 与 3×MAD 规则标记，保留在原位参与
   主分析，并在报告说明；确需敏感性分析时，补一份"剔除后"结果作为对照，不替换主结果；
   若主分析与敏感性结论显著性翻转，必须写入 human_review。
4. **重复记录必须交代。** 按主键或整行完全一致识别重复，去重策略（keep first/全部保留）
   依据 case 说明确定并记录理由与删除行号；列联表等每行一次观测的数据可
   `dedup.enabled=false` 或 `keep="all"` 关闭整行去重；样本量前后必须一致可对账。
5. **检验方法由数据决定，不由习惯决定。** 每次比较前先做正态性(Shapiro–Wilk)与
   方差齐性(Levene)，按 `references/decision-rules.md` 的决策表选择检验；
   两组以上一律整体检验+事后多重比较（Holm/Tukey/Games–Howell 校正），禁止把 k 组塞进两样本 t。
6. **每个结论必须带效应量与置信区间。** p 值不是结论的全部；给出与设计匹配的
   效应量（Cohen's d/Hedges g、η²/ω²、η²_H/ε²、rank-biserial、Cramér's V、OR、R²、斜率等）
   及其 CI，给出均值差/中位数位移与 CI，并说明区间含义（总体参数区间，不是个体范围）。
   置信水平由 `output.confidence_level`（默认 0.95）贯通。
7. **报告里的每个数字都来自脚本输出，不手写。** 统计量、自由度、p、效应量、CI
   一律从 `/app/output/analysis_summary.json` 引用。result.json 回填 output_contract
   的**全部字段** + `case_id`，另含 status/sources/uncertainty/change_summary。
   无法确定的单位、无法解释的冲突、失败的查询单独列出，标记"待人工确认"。

## 输入与输出

运行时输入（以实际文件为准，不要凭标签猜内容）：

- `/input/case.json`：本案例定义，含任务说明、材料路径、`output_contract`（result.json
  必须回填的字段清单）与 `case_id`。**第一步读它。**
- `task.md`：本题总任务书（一般等于 `/input/task.md`）。
- 材料文件：数据表（CSV/TSV/XLSX）、SQLite 数据库、数据字典/字段说明。
  位置以 case.json 与 `environment/resources.yaml` 为准。

输出（全部写 `/app/output`，由 `analyze.py` 一次生成）：

- `analysis_summary.json`：全部统计结果（方法选择轨迹、检验统计量、p、效应量、CI、
  敏感性、一致性核对、n_chain、图）。
- `interpretation.json` / `interpretation_draft.md`：逐分析四要素（方向/大小/确定度/边界）
  与 caveats 的自动草案 + 固定 CI 口径句，可直接引用或润色。
- `report.md`：人可读分析报告（数字引用 summary，含结论草稿与"待人工确认"清单）。
- `data_quality.md`：字段级质量报告（缺失/异常/重复/强制转换/换算条数，全部脚本计算）。
- `cleaned_data.csv`：规范字段名数据表 + `_src_row` + `_row_status`。
- `change_log.csv`：行级变更记录（field, src_row, original, new, action, reason, rule）。
- `figures/*.png`：150 dpi 统计图，标题注明字段、单位、样本量。
- `result.json`：**由 Agent 写**（见第 5 步），不是 analyze.py 的产物。
- `environment.log`：Python/库版本、seed、运行时间与命令行。

## 工作流程（主路径 0–6 步，控制请求预算）

### 第 0 步：定位文件（1–2 次工具调用）

- 读 `/input/case.json`、`task.md`；列出 case.json 声明的材料路径并读实际文件
  （数据表看头部即可，字典必须完整读）。
- 本 Skill 脚本与 SKILL.md 同目录（评测方装于 `/skills/weekly-skill`），
  路径记为 `$SKILL`；先 `ls $SKILL/scripts` 确认 `analyze.py` 存在且可运行。

### 第 1 步：读数据字典（1–2 次）

逐字段提取到计划里：原始列名→规范字段名、含义、数据类型（数值/分类/日期）、
单位（原单位→目标单位及换算因子）、缺失占位符约定、质控范围、主键/行身份。
数据库材料先跑 `db_probe.py` 看表结构、列类型、空值分布与样例行。

### 第 2 步：写分析计划（1 次写文件）

按 `assets/plan.template.json` 写 `/app/work/plan.json`：

- `materials[]`：每个数据文件/查询结果一条；写明路径、类型(csv/tsv/xlsx/sqlite)、
  编码与分隔符提示、表头行、列映射(含单位换算/percent/质控范围)、主键与去重策略。
  未知单位：`unit` 留空并写 `unit_note`，**不猜**。
- `queries[]`（如有数据库）：只读 SELECT，每条一个 id；结果自动存为可分析材料。
- `analyses[]`：按任务问题逐条写，kind ∈ {describe, compare_groups, correlate,
  regression, associate}；compare_groups 写清 var/group_col/groups/paired。
- `figures[]`：kind ∈ {box, hist, qq, scatter, bar_ci}。
- `output.digits`、`output.seed`（默认 42）、`output.bootstrap_n`（默认 2000）、
  `output.confidence_level`（默认 0.95）。

**可选辅助**：时间允许时可用 `scripts/plan_from_case.py --case /input/case.json --out /app/work/plan.json`
自动 profile 并草拟计划，但会打印 `CLARIFY_QUESTIONS`；必须逐条核对（阈值分组要在 SQL 写
`CASE WHEN ... AS group`、列联表关闭去重、配对键等）。自动计划只是草稿，不得盲信；
若时间紧或输出异常，直接按本步骤手写 plan。

### 第 3 步：跑脚本（1 次命令）

```bash
python3 /skills/weekly-skill/scripts/analyze.py \
  --plan /app/work/plan.json --work /app/work --out /app/output
```

脚本确定性运行（固定随机种子），一次输出上文全部产物；失败时打印定位信息且不覆盖旧产物。

### 第 4 步：核对（1–2 次读文件）

读 `analysis_summary.json` 与 `data_quality.md`（可顺带看 `interpretation.json`），检查：
- 每个任务的检验方法、样本量、p、效应量、CI 是否齐备；方法选择轨迹是否自洽
  （正态性/方差齐性结论与所用检验一致）；`consistency` 是否全部为 true；
- 缺失/异常/重复/换算条数与 cleaned_data.csv 对账；
- 有无"待人工确认"项、`high_missing` 标记与 warnings。计划有遗漏→补写 plan 重跑，
  **不手改成品表**。

### 第 5 步：写 result.json（1 次写文件，最高优先）

- 把 case.json 的 `output_contract` 每个字段**原样回填**（值取 analysis_summary.json
  与 data_quality.md 的对应数字）；加 `case_id` 与诚实字段。模板见
  `assets/result.template.json`。结果解释按 `references/interpretation-guide.md` 撰写，
  可直接引用 `interpretation.json` 的四要素与 caveats。
- **合同保真优先**：字段名与嵌套结构逐字按 case.json；字段内容多而复杂时，宁可先写
  准确摘要，再补充细节；绝不留空、绝不留 `TODO_REVIEW` 占位符。
- **可选辅助**：合同字段很多时可运行
  `scripts/finalize.py --case /input/case.json --out-dir /app/output` 生成草稿，但必须
  逐字段核对/补填未匹配字段；它只是草稿工具，不是完成 result.json 的必要步骤。
  若合同结构特殊或 finalize 结果类型不确定，直接按 summary 手写。

### 第 6 步：终检（1 次）

按 `references/self-check.md` 逐项检查 result.json 与产物（合同字段齐全、无占位符、
无凭据数字、无凭证泄露），确认后结束。**禁止**为凑答案反复换检验方法、多次重跑数据。
**可选**：预算允许时运行
`python3 /skills/weekly-skill/scripts/lint_text.py --path /app/output` 与
`python3 /skills/weekly-skill/scripts/validate.py --case /input/case.json --out-dir /app/output`
自检；它们只报告问题，不是完成任务的硬门槛——若报错只修真实问题（合同缺字段、
数字与 summary 不一致、禁用表述），不要为通过校验而反复循环消耗预算。

## 方法选择规则（摘要；细则与公式见 references/decision-rules.md）

- 两组独立比较：先 Shapiro（n≥3 且 ≤5000，否则按大样本处理）与 Levene(中位数中心)。
  均正态且方差齐→Student t（均值差 CI 用合并方差同源）；均正态方差不齐→Welch t；
  任一组非正态且该组 n<30→Mann–Whitney U（rank-biserial 与 HL 位移 CI）；
  非正态但 n≥30→Welch t（CLT）并注明依据。
- k≥3 组：均正态且方差齐→单因素 ANOVA + Tukey HSD；
  均正态但方差不齐→Welch ANOVA + Games–Howell；
  非正态或小样本→Kruskal–Wallis + Dunn(Holm 校正) + η²_H/ε²。
- 配对设计：差值正态→配对 t + Cohen's dz CI；否则 Wilcoxon + 配对 rank-biserial CI + HL 位移。
- 效应量：d/g 与 dz 用非中心 t CI；ANOVA 报 η²(+ω²) 与非中心 F CI；ANOVA 事后
  Tukey/Games–Howell/Dunn 均给每对效应量或均值差与 CI；相关/回归报 r/ρ/斜率 CI 与 R² CI；
  列联表报 Cramér's V CI，2×2 另报 OR(Woolf CI) 与 Fisher 精确检验（期望频数<5）。
- 多重比较：组内事后一律校正（Tukey/Games–Howell/Dunn-Holm）；可选
  `output.family_correction=true` 做跨分析 Holm（默认关闭），报告注明范围与 α。
- 相关性：双变量均近似正态→Pearson（Fisher z CI），否则 Spearman（bootstrap CI）。
- 图表：组间比较→箱线图/带 95% CI 误差条的柱状图（误差线类型必须标注）；
  分布→直方图+QQ；双连续变量→散点（可加回归线）。饼图不用于推断比较。

## 结果解释规则（摘要；细则见 references/interpretation-guide.md）

结论必须回答四件事：**方向**（谁比谁高/低多少，带单位与组序）、**大小**（效应量+CI+量级）、
**确定度**（p 与 CI 宽度、假设检验的通过与失败）、**边界**（适用条件、剩余不确定性、
需人工确认项）。固定口径句：**"95% CI 是总体参数的区间估计（重复抽样下约 95% 的区间
覆盖真值），不是个体取值范围。"** 区分统计显著与实际意义；非显著≠无差异
（自动 caveat 会写明"没有足够证据拒绝无差异，不等于证明无差异"）；不写"证明/有效/接近显著"；
非参数路径注明针对分布/中位数；敏感性结论翻转时并列报告并写入 human_review。

## 异常与失败处理

| 情况 | 处置 |
|-|-|
| 空表/无数据行 | 产出空结果 + 说明"0 行"，status=partial，不异常中止 |
| 缺失比例过高(单列/成对>50%) | 只标记不填补；设 `high_missing=true` 并写 warning，继续用有效样本计算并在解释中标注不确定性；有效样本不足(<3)才 failed 并写原因 |
| 组内方差为 0 / 组样本量<3 | 记录 warning；比较/相关给 failed 或 partial 原因，继续其余分析 |
| 统计假设不成立 | 按决策表降级到稳健/非参数方法，轨迹写进 summary 与报告 |
| 单位不明/字段单位冲突 | 不做换算，原值保留，`unit` 留空，报告标"待人工确认" |
| 数值列含非数值串/带单位后缀 | 后缀剥离记 UNIT-0；非数值按缺失标记记 COERCE-1 含行号 |
| 重复记录/近重复 | 整行或主键去重记 DEDUP-1（含重复组大小）；列联表等可关闭去重 |
| dedup.keys 指向不存在的列 | 单条 warning 并回退整行去重 |
| 数据库连接失败/表不存在/查询异常 | 捕获异常写 warnings，其余材料继续；失败查询不阻断分析 |
| xlsx 无 pandas | 标准库 zipfile+XML 兜底解析（warning 注明），结果与 pandas 一致 |
| 依赖缺失(matplotlib) | 跳过出图并在 summary/report 注明，不伪造图 |
| 任何脚本异常 | 脚本写 status=failed + traceback 到 summary；Agent 转述并保持诚实 |

原则：**任何无法确定的值都显式暴露，而不是静默处理。**

## 预算纪律（评测为 64 请求 / 900 秒 / 16K tokens 每回复）

- 按第 0–6 步走固定流水线，每案例控制在 ~10–14 次请求；不要逐列逐行读大数据表
  （读表头与字典即可，细节看脚本产物）；不要重复手算脚本已算的数。
- **优先级**：合同字段完整的 result.json > 数字准确与可复核 > 解释与敏感性 > 图表与文档润色。
  先保存最小可交付（plan + summary + result.json），再补充解释与图；时间不够时
  宁可 status=partial + 诚实说明，也不交未经验证或带占位符的 result.json。

## 依赖与版本

- Python 3.10+；numpy、scipy（必需）；matplotlib（出图）；pandas（读 xlsx，可选，
  缺失时脚本对 xlsx/csv/sqlite 均有标准库兜底）。运行时 scientific-python 已预装。
- 脚本不联网、不写原始文件、确定性运行（固定 seed），同输入同版本必得同字节产物
  （时间戳只在 environment.log）。
- 可选辅助脚本：`plan_from_case.py`（计划草稿）、`finalize.py`（合同草稿）、
  `lint_text.py`（禁用表述扫描）、`validate.py`（结果自检）、`selftest.py`（开发自测）。
  主流程不依赖它们；`selftest.py` 仅供开发验证，不用于正式案例。

## 最小调用示例

见 `examples/`：`example_case.md`（示意案例，明确标注为接口示意）、`example_plan.json`、
`example_outputs.md`（示意输出）。**该示例用于说明调用方式与输出格式，不是正式案例答案。**
