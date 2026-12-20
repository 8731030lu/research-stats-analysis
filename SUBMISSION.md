# SUBMISSION.md — 统计分析与结果解读 Skill

## 好任务

科研人员拿到手的往往不是干净数据：实验记录里有缺失值、异常值和重复录入，
数据库导出的字段分不清单位与类型。要回答的问题却非常具体——两组有没有差异、
差异多大、结论多可靠、能不能写进报告。现有 Agent 与统计脚本的典型失败是：
缺失值当 0 参与计算、整行删除却不报告、重复记录使样本量凭空变大、三组数据
被塞进两样本 t 检验、不做正态性与方差齐性检验、只报 p 值不给效应量与置信区间、
多重比较不校正、代码换台机器就因包版本报错。数字出得来，但数字不可信、
不可复核，进不了科研流程。本作品把"从脏数据到可复核统计结论"的全链条做成
一个确定性、可复跑的 Skill：假设检验前先做假设检验的检验，结论绑定效应量与
置信区间，每个数字都能沿规则追溯到原始行。

## 好作品

**形态**：一个可被 Agent 调用的 Skill（`SKILL.md` + 两个确定性 Python 脚本 +
决策规则/解释指南/运行时契约等文档 + 计划与结果模板 + 接口示例），全部为
文本文件，共 12 个文件、约 110 KB，满足提交约束（≤50 文件 / ≤2MB）。

**怎么用**（评测方把 Skill 装在 `/skills/weekly-skill`，运行时输入
`/input/case.json` 与材料）：

1. Agent 读 `case.json`、数据字典与材料头部，把字段口径（单位、缺失约定、
   主键、质控范围）与任务问题写成 `/app/work/plan.json`（结构见
   `assets/plan.template.json`）。
2. 跑一条命令：
   `python3 /skills/weekly-skill/scripts/analyze.py --plan /app/work/plan.json --work /app/work --out /app/output`
   脚本一次产出：清洗表（`_src_row`+状态标签）、行级变更日志、字段级质量报告、
   全部分析结果（`analysis_summary.json`）、人可读报告、图（PNG 150dpi）、
   环境版本记录。数据库材料先跑 `scripts/db_probe.py` 看结构，再在 plan 里写
   只读 SELECT，查询结果自动成为可分析材料。
3. Agent 核对 summary 数字后写 `result.json`（回填 case.json 的 output_contract
   全部字段 + case_id + status/sources/uncertainty/change_summary/human_review）。

**关键流程与规则**（细节见 `references/decision-rules.md`）：

- 缺失值只标记、不填补；异常值用 Tukey 1.5×IQR + 3×MAD 标记、不删除，并自动
  给出"剔除异常"的敏感性对照；重复记录按主键/整行去重并记录理由与行号。
- 每组比较先做 Shapiro–Wilk 与 Levene，按决策表选择 Student t / Welch t /
  Mann–Whitney U / ANOVA+Tukey / Kruskal–Wallis+Dunn(Holm)；k 组绝不拆成
  两两 t。方法选择轨迹（各 W、p → 决策 → 理由）完整写入结果。
- 每个结论带效应量与 95% CI：Cohen's d/Hedges g（非中心 t 法）、η²/ω²（非中心
  F 法）、rank-biserial r、Hodges–Lehmann 位移、Cramér's V；均值差/斜率带 CI。
- 图按任务选择（箱线/直方/QQ/散点/带 95% CI 误差线的柱状），标题注明单位与
  样本量，误差线类型明确标注。
- 解释按 `references/interpretation-guide.md`：方向+大小+确定度+边界，
  区分统计显著与实际意义，非显著≠无差异，CI 不解释为个体范围，不写"证明"。

**适用条件**：单因素组间比较（2 组或 k 组、独立或配对）、描述统计、相关/简单
线性回归、二维列联表、CSV/TSV/XLSX/SQLite 输入、带数据字典的科研数据任务。
**不适用**：多因素模型、混合效应、生存分析、样本量估算、实验设计（见 SKILL.md
frontmatter 与正文）。

**运行稳定性**：确定性运行（固定 seed，无网络，不写输入文件）；同输入同版本
重跑逐字节一致（本地实测 summary/report MD5 一致）。异常路径实测：空表、
组内方差为零、n<3、单列缺失>50%、文件缺失、数据库缺失均不崩溃，按
status=partial/failed + 原因与定位输出（见 `references/runtime-contract.md`）。

## 好效果

平台以固定 3 案例、基础 Agent 与加载本 Skill 的 Agent 各跑 3 次的官方对照为准；
以下是我们在**本地复刻的 3 个仿真案例**（UCI Iris/Wine/Concrete 真实数据 +
自行注入的缺失/异常/重复/百分号后缀/非数值/SQLite 场景，**不是官方白板**）上
的对照证据。数据与脚本在仓库 `examples/` 与工作记录中可复算。

### 1) 与"基础 Agent 典型错误路径"的数值对照（同一份脏数据）

| 案例 | 错误路径（缺失填0、不去重、一律 Student t、无效应量/CI、多重比较不校正） | 本 Skill |
|-|-|-|
| Iris 两组 | n=50/50（未去重），均值 6.70/5.60 cm（缺失填0+异常值使均值失真），t=0.574, p=0.567，**无效应量与 CI** | n=46/48（去重+缺失标记），Welch t=0.599(df=45.4), p=0.552；d=0.126, 95%CI [−0.279, 0.531]；**敏感性**（剔除异常）：d=−2.144, p<0.001 |
| Wine 三组 | 三组拆成两两 t：t₁₂=1.99, p=0.0484（**未校正**，且缺失填 0 掩盖真实差异），无效应量 | Kruskal–Wallis H=103.83, p=2.8e-23；η²_H=0.599；事后 Dunn+Holm：1v2 p<0.001、1v3 p=0.0003、2v3 p<0.001（**校正后**） |
| Concrete 早晚龄两组 | n=745/278（未去重、缺失填0），t=−6.83(df=1021), p<0.001，无效应量与 CI | n=729/271（去重+缺失标记），Welch t=−9.53(df=989.8), p=1.2e-20；d=−0.462, 95%CI [−0.604, −0.319] |

### 2) 关键数字的独立复核

用**不引用 Skill 代码**的独立脚本从原始文件重算（相同清洗口径：去重 keep-first、
缺失剔除）23 项关键统计量（n、t、df、p、d、H、Dunn z、回归斜率、r 等），
与本 Skill 输出**全部一致**（最大偏差 <1e-9），证明数字可被他人复算。

### 3) 复现性

同 plan、同输入、同版本重跑，`analysis_summary.json` 与 `report.md` 的 MD5
逐字节一致；环境版本（python/numpy/scipy/matplotlib/pandas）、seed、命令行
写入 `environment.log`；行级变更在 `change_log.csv` 可追溯。

### 边界与诚实声明

- 本对照数字来自我们自己的仿真案例，非平台正式案例；平台官方"加载/不加载"
  对照结果是唯一权威。异常值处置采用"标记不删除 + 敏感性对照"策略，
  与"直接删除"的白板口径可能有数值差异，但主结果与敏感性结果同时给出，
  可覆盖两种核对口径。
- 缺失只标记不填补；因此若白板按"整行删除"或"填补后统计"计算，个别统计量
  会有口径差异——报告与 summary 中每次都写明所用口径（n 链条可对账）。
- 本作品不提供正式测试答案；所有输出由脚本对实际输入实时计算。
