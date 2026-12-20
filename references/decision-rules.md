# 方法选择决策规则与公式口径（v2）

本文件是 `scripts/analyze.py` 所实现规则的人工可读版；脚本是唯一权威实现，
report/summary 中所有数字由脚本按本文件口径计算。所有检验双侧，默认 α=0.05，
置信水平由 `output.confidence_level`（默认 0.95）决定，所有 CI 与 p 判定同步使用该水平。

## 1. 前置检查

| 检查 | 方法 | 判定 | 例外 |
|-|-|-|-|
| 正态性 | Shapiro–Wilk (scipy `shapiro`) | p<α → 拒绝正态 | n<3 或 n>5000 跳过，按大样本(CLT)处理并注明 |
| 方差齐性 | Levene, 中位数中心 (`levene(center='median')`) | p<α → 拒绝齐性 | 仅用于参数路径的 Student/ANOVA/Welch ANOVA 选择 |
| 异常值 | Tukey 1.5×IQR 界 + 3×MAD | 超界仅**标记** | 不自动删除；剔除只作为敏感性分析 |
| 重复记录 | 按主键或整行完全一致 | 去重策略由 plan 的 `dedup` 决定 | 未说明时整行重复默认 keep first 并标注待确认；列联表等合法重复用 `enabled=false` 或 `keep="all"` 关闭 |
| 缺失率 | 单列/成对 `missing_rate` | >50% → 标记 `high_missing=true` + warning，仍用有效样本计算并在解释中注明不确定性；有效样本不足(<3)才 failed | 写 `human_review`/`uncertainty` |
| 常数列 | 有效值全部相等 | 描述 success 并标 `constant=true`；比较/相关不进行推断 | 均值/差值 CI 置空 |

## 2. 两组独立样本比较（compare_groups, k=2, paired=false）

| 条件 | 方法 | 主要效应量(CI) | 位置估计(CI) |
|-|-|-|-|
| 两组 Shapiro 均通过 且 Levene 通过 | Student t (`equal_var=True`) | Cohen's d、Hedges g（非中心 t CI） | 均值差（合并方差 SE，df=n₁+n₂−2，与 t 检验同源） |
| 两组 Shapiro 均通过 且 Levene 不通过 | Welch t | Cohen's d、Hedges g | 均值差（Welch–Satterthwaite CI） |
| 任一组非正态 且该组 n<30 | Mann–Whitney U（双侧，校正结） | rank-biserial r（bootstrap CI） | Hodges–Lehmann 位移（Walsh CI） |
| 任一组非正态 但所有组 n≥30 | Welch t（注明 CLT 依据） | Cohen's d、Hedges g | 均值差（Welch CI） |

- Cohen's d = (x̄₁−x̄₂)/s_pooled；Hedges g = d·(1 − 3/(4(n₁+n₂−2)−1))。
  d CI：v=(n₁+n₂)/(n₁n₂)+d²/(2(n₁+n₂))，t_obs=d/√v，反解非中心 t 得 ncp 界后乘 √v。
- rank-biserial r = 1 − 2U/(n₁n₂)，方向以组 1 相对组 2；CI 用 bootstrap（固定种子）。
- Hodges–Lehmann 位移 = median(xᵢ−yⱼ)，CI 取 Walsh 平均秩序统计量界
  （C = n₁n₂/2 ± z_{1−α/2}·√(n₁n₂(n₁+n₂+1)/12)）。
- 敏感性：剔除异常标记行后重算同一路径的 p 与效应量，写入 `sensitivity_outliers_excluded`；
  主分析与敏感性显著性结论相反 → `human_review` 提示。
- `consistency.ci_excludes_zero_iff_p_lt_alpha`：核对 CI 与 p 是否同向（不成立的项报告为 false）。

## 3. 多组比较（k≥3, 独立）

| 条件 | 方法 | 事后多重比较 | 效应量(CI) |
|-|-|-|-|
| 各组 Shapiro 均通过 且 Levene 通过 | 单因素 ANOVA | Tukey HSD（含同步 CI） | η²、ω²；η² CI 用非中心 F |
| 各组 Shapiro 均通过 但 Levene 不通过 | Welch ANOVA | Games–Howell（不等方差两两比较，含 CI） | 经典 η²、ω²（描述用）+ Welch F 检验 |
| 任一组非正态或 n 小 | Kruskal–Wallis | Dunn 检验 + Holm 校正 | η²_H=(H−k+1)/(N−k)（bootstrap CI）、ε²=H/(N−1) |
| 事后比较要求 | — | 全部两两对，报告**校正后** p | 每对另给 rank-biserial 与 HL 位移（Dunn）/ 均值差与 CI（Tukey、Games–Howell） |

- η² = SS_between/SS_total；ω² = (SS_b − df_b·MS_w)/(SS_t + MS_w)。
- η² CI：由 F 观测值解非中心 F 的非中心参数界 ncp_lo/ncp_hi，
  η² 界 = ncp/(ncp + df_b + df_w + 1)。
- Welch ANOVA：wᵢ=nᵢ/sᵢ²，W=Σwᵢ，x̄_w=Σwᵢx̄ᵢ/W，
  A=Σwᵢ(x̄ᵢ−x̄_w)²/(k−1)，B=1+2(k−2)/(k²−1)·Σ(1−wᵢ/W)²/(nᵢ−1)，
  F=A/B，df₁=k−1，df₂=(k²−1)/(3·Σ(1−wᵢ/W)²/(nᵢ−1))。
- Games–Howell：q=|x̄ᵢ−x̄ⱼ|/√(0.5(sᵢ²/nᵢ+sⱼ²/nⱼ))，df 用 Welch–Satterthwaite，
  p=studentized_range.sf(q, k, df)；CI = 差值 ± q_{1−α}(k,df)·√(0.5(sᵢ²/nᵢ+sⱼ²/nⱼ))。
- Dunn：z_ij = (R̄ᵢ−R̄ⱼ)/√((N(N+1)/12 − T/(12(N−1)))(1/nᵢ+1/nⱼ))，T 为结修正；
  p 标准正态双侧再 Holm；每对 rank-biserial 与 HL 位移只作描述不另做校正。
- 禁止把 k 组拆成多个两样本 t 检验。

## 4. 配对设计（paired=true）

| 条件 | 方法 | 效应量(CI) |
|-|-|-|
| 差值 Shapiro 通过 | 配对 t | Cohen's dz = d̄/s_d（非中心 t CI, df=n−1）；差值均值 t CI |
| 差值非正态 | Wilcoxon 符号秩 | 配对 rank-biserial r = 1 − 2W_min/(n(n+1)/2)（bootstrap CI）；HL 位移（Walsh CI） |

- 配对键 `pair_col`：只保留两期都出现的受试者；记录 `n_pairs` 与 `n_pair_excluded_unmatched`。
- 差值均值 CI 与配对 t 同源（t_{1−α/2,n−1}·s_d/√n）；Wilcoxon 路径报告 HL 位移与其 CI，
  并核对"HL CI 排除 0 ⇔ p<α"。

## 5. 相关性（correlate）

- 方法 auto：x、y 双侧 Shapiro 均通过 → Pearson；否则 Spearman。
- Pearson CI：Fisher z = atanh(r) ± z_{1−α/2}/√(n−3) 后反变换；p 用 t 近似（scipy pearsonr）。
- Spearman CI：bootstrap（固定种子）取 ρ 的分位数。
- 报告 pairwise complete 的 n；给出 direction（正向/负向/接近零）与 magnitude（|r| 量级）；
  相关不解释为因果；敏感性：剔除异常标记行后重算。

## 6. 简单线性回归（regression）

- OLS（scipy `linregress`）：斜率 b、截距 a、标准误 SE_b、r、R²、p。
- 斜率 CI = b ± t_{1−α/2, n−2}·SE_b；R² CI 用 bootstrap（固定种子）；R² 量级粗判。
- 写明单位（y 每单位 x 的变化）；只允许外推到数据范围内的解释；异常点沿用第 1 节标记
  并给敏感性对照（剔除后斜率与 p）。

## 7. 列联表（associate，两个分类变量）

- χ² 检验（correction=False）+ Cramér's V = √(χ²/(n·min(r−1,c−1)))（bootstrap CI）。
- 2×2：OR = ad/(bc)，Woolf CI = exp(ln OR ± z_{1−α/2}·√(1/a+1/b+1/c+1/d))；
  任一格为 0 时 Haldane–Anscombe +0.5 并注明；任一期望频数<5 → 同时报 Fisher 精确检验
  （p 与样本 OR）。
- 报告观测频数表与期望频数表；解释用行/列百分比而非原始频数。

## 8. 描述统计（describe）

- 数值列：n（有效）、n_missing、缺失率、mean、sd(n−1)、median(type 7 线性插值)、Q1/Q3、
  IQR、min、max、range、skew（偏差校正）、kurtosis（excess，偏差校正）、
  10% winsorized mean、均值 CI（t 分布，n≥2）、中位数 bootstrap CI、常数列标记。
  按组分列时每组同样字段，并另给合并描述。
- 分类列：各水平频数、百分比与 Wilson score CI（z 由 confidence_level 决定）。
- 日期列：只报 n 与缺失数、时间范围，不做均值类统计（口径在报告注明）。
- 口径标注：每个统计量注明"基于去重后、剔除该列缺失的记录，n=…"；`n_chain` 给出
  输入行→去重后→有效值链。
- 缩尾均值：排序后两端各截断 floor(0.1·n) 个值并复制相邻分位值后取均值。

## 9. 多重比较与跨分析校正

- 组内事后比较一律校正（Tukey / Games–Howell / Dunn-Holm）。
- 可选 `output.family_correction=true`：对该案例所有成功且有主 p 值的分析做 Holm 校正，
  结果写 `analysis_summary.family_correction` 与每个分析的 `p_family_holm`，报告单列一节
  并注明校正范围与 α；默认关闭（避免改变按任务逐项检验的原始 p）。

## 10. 有效数字与单位

- summary JSON 保留全精度；report/result 文本按 `output.digits`（默认 3 位有效数字；
  p 值保留 3 位小数，<0.001 写 p < 0.001）。
- 每个数值结论必须带单位；换算（如 μg→mg）在 plan 的列映射里写明因子，
  change_log 记录公式；单位来源不明时不换算并标"待人工确认"。
