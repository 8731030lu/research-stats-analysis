# SUBMISSION.md — 统计分析与结果解读 Skill（v3-candidate）

## 好任务

科研人员拿到手的往往不是干净数据：实验记录里有缺失值、异常值和重复录入，
数据库导出的字段分不清单位与类型。要回答的问题却非常具体——两组有没有差异、
差异多大、结论多可靠、能不能写进报告。现有 Agent 与统计脚本的典型失败是：
缺失值当 0 参与计算、整行删除却不报告、重复记录使样本量凭空变大、三组数据
被塞进两样本 t 检验、不做正态性与方差齐性检验、只报 p 值不给效应量与置信区间、
多重比较不校正、代码换台机器就因包版本报错。数字出得来，但数字不可信、
不可复核，进不了科研流程。本作品把"从脏数据到可复核统计结论"的全链条做成
一个确定性、可复跑的 Skill：假设检验前先做假设检验的假设检查，结论绑定效应量与
置信区间，每个数字都能沿规则追溯到原始行，提交前可按需用脚本自检合同完整性与禁用表述。

## 好作品

**形态**：一个可被 Agent 调用的 Skill（`SKILL.md` + 7 个确定性 Python 脚本 +
决策规则/解释指南/运行时契约/终检清单/评分点映射等文档 + 计划与结果模板 +
接口示例 + 独立参考值金标准），全部为 UTF-8 文本文件，满足提交约束
（≤50 文件 / 单文件 ≤500KB / 合计 ≤2MB / 无二进制）。

**怎么用**（评测方把 Skill 装在 `/skills/weekly-skill`，运行时输入
`/input/case.json` 与材料）：

1. Agent 读 `case.json`、任务与数据字典，按 `assets/plan.template.json` 手写
   `/app/work/plan.json`（字段口径、单位、缺失约定、主键/去重、分析清单）。
   可选：用 `python3 scripts/plan_from_case.py --case /input/case.json --out /app/work/plan.json`
   生成草稿并逐条核对 `clarify_questions`（阈值分组、单位、配对键、列联表关闭去重等）。
2. 跑一条命令：
   `python3 scripts/analyze.py --plan /app/work/plan.json --work /app/work --out /app/output`
   一次产出：清洗表（`_src_row`+状态标签）、行级变更日志、字段级质量报告（含 SHA-256、
   重复组、缺失率）、全部分析结果（`analysis_summary.json`）、自动解释
   （`interpretation.json`/`interpretation_draft.md`）、人可读报告、图（PNG 150dpi）、
   环境版本记录。数据库材料由 `db_probe.py`（或可选的 `plan_from_case.py`）只读探查，
   查询结果自动成为可分析材料。
3. Agent 读 `analysis_summary.json` / `data_quality.md`（可参考 `interpretation.json`），
   直接把 output_contract 全部字段 + `case_id` + 诚实字段写入 `result.json`。
   可选：合同字段很多时用 `python3 scripts/finalize.py --case /input/case.json --out-dir /app/output`
   生成草稿，但必须逐字段核对并补填未匹配字段（不得残留 `TODO_REVIEW`）。
4. 可选自检（预算允许时）：
   `python3 scripts/lint_text.py --path /app/output` 与
   `python3 scripts/validate.py --case /input/case.json --out-dir /app/output`；
   它们只报告问题，不是完成任务的硬门槛；若报错只修真实问题（合同缺字段、数字不一致、
   禁用表述），不要为通过校验反复循环消耗预算。

**关键流程与规则**（细节见 `references/decision-rules.md`）：

- 缺失值只标记、不填补，单列/成对缺失率 >50% 标记 `high_missing` + warning 并继续用
  有效样本计算（有效样本不足才 failed），解释中注明不确定性；
  异常值用 Tukey 1.5×IQR + 3×MAD 标记、不删除，并自动给出"剔除异常"的敏感性对照，
  显著性结论翻转写入 human_review；重复记录按主键/整行去重并记录理由、重复组数与行号，
  列联表等合法重复可显式关闭去重。
- 每组比较先做 Shapiro–Wilk 与 Levene，按决策表选择 Student t / Welch t /
  Mann–Whitney U / ANOVA+Tukey / **Welch ANOVA+Games–Howell** / Kruskal–Wallis+Dunn(Holm) /
  配对 t / Wilcoxon；k 组绝不拆成两两 t。方法选择轨迹（各 W、p → 决策 → 理由）完整写入结果。
- 每个结论带效应量与 CI，且 CI 与检验同源：Student t 均值差用合并方差 CI、Welch 用
  Welch CI、配对用差值 t CI；Cohen's d/Hedges g（非中心 t 法）、η²/ω²（非中心 F 法）、
  η²_H（bootstrap CI）+ε²、rank-biserial（bootstrap CI）、Hodges–Lehmann 位移 CI、
  Cohen's dz CI、Cramér's V bootstrap CI、OR Woolf CI、R² bootstrap CI、斜率 t CI；
  自动核对"CI 排除 0 ⇔ p<α"，置信水平由 `confidence_level` 贯通。
- 描述统计覆盖 n/sd/中位数/分位数/偏度/峰度/缩尾均值/均值 CI/中位数 bootstrap CI，
  分类频数+Wilson CI，日期范围，`n_chain` 样本链与缺失模式；常数列明确不做推断。
- 图按任务选择（箱线/直方/QQ/散点/带 CI 误差线的柱状），标题注明单位与样本量，
  误差线类型明确标注。
- 解释自动生成四要素（方向/大小/确定度/边界）+ caveats（非显著、非参数口径、
  敏感性翻转、多重校正）+ 固定口径句"CI 是总体参数的区间估计，不是个体取值范围"；
  `lint_text.py` 拦截"证明/有效/接近显著/95% 的个体/无显著差异即无差异"等表述。
- 可选 `validate.py` 的 SOURCES 检查把 result.json 中带指针的字段与 summary/interpretation
  逐值对账（容差 1e-9），手改数字会被拦截；`_meta.unmatched_contract_fields`
  提示未匹配合同字段（默认主路径由 Agent 直接手写 result.json，不依赖该脚本）。

**适用条件**：单因素组间比较（2 组或 k 组、独立或配对）、描述统计、相关/简单
线性回归、二维列联表、CSV/TSV/XLSX/SQLite 输入、带数据字典的科研数据任务。
**不适用**：多因素模型、混合效应、生存分析、样本量估算、实验设计（见 SKILL.md
frontmatter 与正文）。

**运行稳定性与异常处理**：确定性运行（固定 seed，无网络，不写输入文件）；同输入
同版本重跑 7 个产物逐字节一致（summary/report/interpretation_draft/interpretation/
cleaned_data/change_log/data_quality）。异常路径实测：空表、组内方差为零、n<3、
单列缺失>50%（标记 high_missing 并继续）、文件缺失、数据库缺失、无 pandas 读取 xlsx（标准库兜底，与 pandas
结果逐值一致）均不崩溃，按 status=partial/failed + 原因与定位输出。

## 好效果

平台以固定 3 案例、基础 Agent 与加载本 Skill 的 Agent 各跑 3 次的官方对照为准。
v1 已提交平台（attempt 164100），最终得分 73.3333/100
（outcome=partial，execStatus=completed，harbor_errors=0，trace_factor=1）。
v2 扩展版提交平台（attempt 166245）得分 69.6667/100，说明多步强制流程并未带来增益；
v3-candidate 因此回到 v1 稳定主链路，并保留 v2 中低风险的统计与解释增强
（Welch ANOVA/Games–Howell、η²_H CI、配对效应量、Wilson/中位数/R²/OR CI、自动四要素解释等），
以下为本地验证证据（**不是官方白板**）：

### 1) 与"基础 Agent 典型错误路径"的数值对照（同一份脏数据）

| 案例 | 错误路径（缺失填0、不去重、一律 Student t、无效应量/CI、多重比较不校正） | 本 Skill |
|-|-|-|
| Iris 两组 | n=50/50（未去重），均值 6.70/5.60 cm（缺失填0+异常值使均值失真），t=0.574, p=0.567，**无效应量与 CI** | n=46/48（去重+缺失标记），Welch t=0.599(df=45.4), p=0.552；d=0.126, 95%CI [−0.279, 0.531]；**敏感性**（剔除异常）：d=−2.144, p<0.001 |
| Wine 三组 | 三组拆成两两 t：t₁₂=1.99, p=0.0484（**未校正**，且缺失填 0 掩盖真实差异），无效应量 | Kruskal–Wallis H=103.83, p=2.8e-23；η²_H=0.599；事后 Dunn+Holm：1v2 p<0.001、1v3 p=0.0003、2v3 p<0.001（**校正后**） |
| Concrete 早晚龄两组 | n=745/278（未去重、缺失填0），t=−6.83(df=1021), p<0.001，无效应量与 CI | n=729/271（去重+缺失标记），Welch t=−9.53(df=989.8), p=1.2e-20；d=−0.462, 95%CI [−0.604, −0.319] |

### 2) 关键数字的独立复核与自测

- 独立脚本（不引用 Skill 代码）从原始文件重算相同清洗口径下 23 项关键统计量
  （n、t、df、p、d、H、Dunn z、回归斜率、r 等），与本 Skill 输出全部一致（最大偏差 <1e-9）。
- `scripts/selftest.py` 197 项自测：12+ 统计分支用 scipy/手写独立公式逐值对账
  （含 Welch ANOVA 的 F/df/p、Games–Howell q 检验与 CI、Dunn z/p/Holm、配对 dz CI、
  HL 位移、Wilson CI、中位数 bootstrap CI、OR Woolf CI、Cramér's V、R²），
  并验证去重/异常/高缺失标记与继续计算、解释四要素、lint、确定性复跑哈希一致、
  平铺/嵌套/中文键/JSON Schema 四种合同 100% 回填 + validate 通过 + 篡改数字被 SOURCES 拦截。
- `plan_from_case.py` 自动计划与人工计划在 3 个模拟案例（Iris/Wine/Concrete SQLite）
  上数值完全一致。

### 3) 复现性

同 plan、同输入、同版本重跑，`analysis_summary.json`、`report.md`、
`interpretation_draft.md`、`interpretation.json`、`cleaned_data.csv`、`change_log.csv`、
`data_quality.md` 的 SHA-256 逐字节一致；环境版本（python/numpy/scipy/matplotlib/pandas）、
seed、命令行写入 `environment.log`；行级变更在 `change_log.csv` 可追溯；
输入文件 SHA-256 记录在 summary 与 result.json。

### 边界与诚实声明

- 本对照数字来自我们自己的仿真案例，非平台正式案例；平台官方"加载/不加载"
  对照结果是唯一权威。异常值处置采用"标记不删除 + 敏感性对照"策略，
  与"直接删除"的白板口径可能有数值差异，但主结果与敏感性结果同时给出，
  可覆盖两种核对口径。
- 缺失只标记不填补；因此若白板按"整行删除"或"填补后统计"计算，个别统计量
  会有口径差异——报告与 summary 中每次都写明所用口径（n 链条可对账）。
- v2 为本地验证版，尚未向赛事平台提交；v1 平台得分为 73.3333/100。
- 本作品不提供正式测试答案；所有输出由脚本对实际输入实时计算。
