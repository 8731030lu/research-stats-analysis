# 方法选择决策规则与公式口径

本文件是 `scripts/analyze.py` 所实现规则的人工可读版；脚本是唯一权威实现，
report/summary 中所有数字由脚本按本文件口径计算。所有检验双侧，默认 α=0.05。

## 1. 前置检查

| 检查 | 方法 | 判定 | 例外 |
|-|-|-|-|
| 正态性 | Shapiro–Wilk (scipy `shapiro`) | p<0.05 → 拒绝正态 | n<3 或 n>5000 跳过，按大样本(CLT)处理并注明 |
| 方差齐性 | Levene, 中位数中心 (scipy `levene(center='median')`) | p<0.05 → 拒绝齐性 | 仅用于参数路径的 Student/ANOVA 选择 |
| 异常值 | Tukey 1.5×IQR 界 + 3×MAD | 超界仅**标记** | 不自动删除；剔除只作为敏感性分析 |
| 重复记录 | 按主键或整行完全一致 | 去重策略由 case 说明决定 | 未说明时整行重复默认 keep first 并标注待确认 |

## 2. 两组独立样本比较（compare_groups, k=2, paired=false）

前提：每组 n≥2 才能计算；n<3 报 partial 并跳过。

| 条件 | 方法 | 主要效应量(95% CI) | 位置估计(95% CI) |
|-|-|-|-|
| 两组 Shapiro 均通过 且 Levene 通过 | Student t (equal_var=True) | Cohen's d(合并SD)、Hedges g | 均值差(Welch 近似 CI) |
| 两组 Shapiro 均通过 且 Levene 不通过 | Welch t | Cohen's d、Hedges g | 均值差(Welch CI) |
| 任一组非正态 且该组 n<30 | Mann–Whitney U (双侧, 校正结) | rank-biserial r | Hodges–Lehmann 位移(含 CI) |
| 任一组非正态 但所有组 n≥30 | Welch t（注明 CLT 依据） | Cohen's d、Hedges g | 均值差(Welch CI) |

- Cohen's d = (x̄₁−x̄₂)/s_pooled；Hedges g = d·(1 − 3/(4(n₁+n₂−2)−1))。
  d/g 的 95% CI 用非中心 t：d 的方差 v=(n₁+n₂)/(n₁n₂)+d²/(2(n₁+n₂))，
  由 t_obs=d/√v 反解非中心参数界，再除以 √v。
- Welch 均值差 CI：df 用 Welch–Satterthwaite 公式，区间 = Δx̄ ± t_{1−α/2,df}·SE。
- rank-biserial r = 1 − 2U/(n₁n₂)，方向以组 1 相对组 2；CI 用 bootstrap（固定种子）。
- Hodges–Lehmann 位移 = median(xᵢ−yⱼ)，CI 取 Walsh 平均的秩序统计量界
  （C = n₁n₂/2 ± z·√(n₁n₂(n₁+n₂+1)/12)）。

## 3. 多组比较（k≥3, 独立）

| 条件 | 方法 | 事后多重比较 | 效应量(95% CI) |
|-|-|-|-|
| 各组 Shapiro 均通过 且 Levene 通过 | 单因素 ANOVA | Tukey HSD | η² 与 ω²；η² CI 用非中心 F |
| 否则（含任一组非正态、n 小） | Kruskal–Wallis | Dunn 检验 + Holm 校正 | ε² = H·(k−1)/(N−k−…)，按公式 η²_H=(H−k+1)/(N−k) |
| 事后比较要求 | — | 全部两两对，报告**校正后** p | 每对另给 rank-biserial 或均值差 |

- η² = SS_between/SS_total；ω² = (SS_b − df_b·MS_w)/(SS_t + MS_w)。
- η² CI：由 F 观测值解非中心 F 的非中心参数界 ncp_lo/ncp_hi，
  η² 界 = ncp/(ncp + df_b + df_w + 1)。
- Dunn：z_ij = (R̄ᵢ−R̄ⱼ)/√((N(N+1)/12 − T/(12(N−1)))(1/nᵢ+1/nⱼ))，
  T 为结修正；p 取标准正态双侧，再 Holm。
- 禁止把 k 组拆成多个两样本 t 检验。

## 4. 配对设计（paired=true）

| 条件 | 方法 | 效应量(95% CI) |
|-|-|-|
| 差值 Shapiro 通过 | 配对 t | Cohen's dz = d̄/s_d（CI 同非中心 t 口径, df=n−1）；均值差 CI |
| 差值非正态 | Wilcoxon 符号秩 | 配对 rank-biserial r = 1 − 2W_min/(n(n+1)/2)；位移用 Walsh 平均中位数 |

## 5. 相关性（correlate）

- 方法 auto：x、y 双侧 Shapiro 均通过 → Pearson；否则 Spearman。
- Pearson 95% CI：Fisher z = atanh(r) ± z_{1−α/2}/√(n−3) 后反变换。
- Spearman CI：bootstrap（固定种子）取 ρ 的分位数。
- 报告 pairwise complete 的对数 n；相关不解释为因果。

## 6. 简单线性回归（regression）

- OLS（scipy `linregress`）：斜率 b、截距 a、标准误 SE_b、r、R²、p。
- 斜率 95% CI = b ± t_{1−α/2, n−2}·SE_b；写明单位（y 每单位 x 的变化）。
- 只允许外推到数据范围内的解释；残差不做深度诊断，异常点沿用第 1 节标记。

## 7. 列联表（associate，两个分类变量）

- χ² 检验（correction=False）+ Cramér's V = √(χ²/(n·min(r−1,c−1)))，CI 用 bootstrap。
- 2×2 且任一期望频数<5 → 同时报 Fisher 精确检验。
- 报告观测频数表与期望频数表；解释用行/列百分比而非原始频数。

## 8. 描述统计（describe）

- 数值列：n（有效）、n_missing、mean、sd、median、Q1/Q3、IQR、min、max、skew、
  mean 的 95% CI（t 分布，n≥2）。按组分列时每组同样字段。
- 分类列：各水平频数与百分比，缺失数单列。
- 日期列：只报 n 与缺失数、时间范围，不做均值类统计（口径在报告注明）。
- 口径标注：每个统计量注明"基于去重后、剔除该列缺失的记录，n=…"。

## 9. 有效数字与单位

- summary JSON 保留全精度；report/result 文本按 `output.digits`（默认 3 位有效数字
  或 3 位小数——p 值保留 3 位小数，<0.001 写 <0.001；效应量与 CI 按 digits 舍入）。
- 每个数值结论必须带单位；换算（如 μg→mg）在 plan 的列映射里写明因子，change_log 记录公式。
