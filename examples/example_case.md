# 最小调用示例（接口示意，不是正式案例答案）

> 本目录内容为**示意材料**，用于说明 Skill 的调用方式、输入格式与输出格式。
> 数据为虚构的小样本，不是本题任何正式测试案例的输入或答案。
> 正式案例由平台在评测时提供（`/input/case.json`），本 Skill 按同一流程实际运行。

## 输入

案例任务（虚构）："比较 A、B 两组小鼠的体重（g）是否存在差异，并给出效应量与置信区间。"

`/input/case.json` 示意结构：

```json
{
  "case_id": "demo-case-001",
  "task": "比较 A、B 两组体重差异；交付描述统计、假设检验、效应量、置信区间与解释",
  "materials": [{ "path": "/input/demo_data.csv", "dictionary": "/input/demo_dictionary.md" }],
  "output_contract": {
    "primary_result": "",
    "effect_size": "",
    "confidence_interval": "",
    "interpretation": "",
    "figure": ""
  }
}
```

数据字典要点（虚构）：`group` 为分组（A/B），`weight_g` 为体重（g），
空单元格与 `NA` 表示缺失，`weight_g<=0` 视为非法录入。

## 调用流程（评测 Agent 按 SKILL.md 第 0–6 步执行）

1. 读 `/input/case.json`、`task.md` 与字典，按 `assets/plan.template.json` 写 `/app/work/plan.json`
   （可用 `plan_from_case.py` 生成草稿并逐条核对 `CLARIFY_QUESTIONS`）。
2. 跑统计：
   `python3 /skills/weekly-skill/scripts/analyze.py --plan /app/work/plan.json --work /app/work --out /app/output`
3. 读 `/app/output/analysis_summary.json`、`data_quality.md`、`interpretation.json` 核对数字。
4. Agent 直接写 `result.json`（回填 output_contract 全部字段 + case_id + 诚实字段）。
   可选：用 `finalize.py` 生成草稿并逐字段补填（不得残留 TODO_REVIEW）。
5. 可选自检：`lint_text.py --path /app/output` 与
   `validate.py --case /input/case.json --out-dir /app/output`（非硬门槛，报错只修真实问题）。
6. 终检后结束。

## 示意输出（虚构数字，标明朝向与结构）

`analysis_summary.json` 的 `analyses.a2` 示意：

```json
{
  "decision": { "method": "welch_t", "reason": "两组正态、方差不齐 → Welch t" },
  "test": { "stat": -2.31, "df": 27.4, "p": 0.029 },
  "effect": {
    "mean_diff": -2.4, "mean_diff_ci_lo": -4.52, "mean_diff_ci_hi": -0.28,
    "cohens_d": -0.83, "cohens_d_ci_lo": -1.57, "cohens_d_ci_hi": -0.08,
    "hedges_g": -0.81, "hedges_g_ci_lo": -1.53, "hedges_g_ci_hi": -0.08
  },
  "consistency": { "ci_excludes_zero_iff_p_lt_alpha": true }
}
```

`interpretation.json` 的 `analyses.a2` 示意（自动生成，四要素 + caveats）：

```json
{
  "direction": "B 组体重高于 A 组（A−B 均值差 −2.4 g，n_A=…，n_B=…）",
  "magnitude": "Cohen's d=−0.83（95% CI [−1.57, −0.08]，large）；Hedges g=−0.81",
  "uncertainty": "Levene 检验不满足方差齐性，采用 Welch t：t(27.4)=−2.31，p = 0.029；95% CI 不含 0",
  "boundary": "结论仅适用于本实验条件与观测范围内的小鼠体重；观察性数据不表示因果",
  "caveats": ["异常值仅标记未删除，主分析与剔除敏感性分析并列报告"],
  "text": "B 组体重高于 A 组（均值差 −2.4 g，Welch 95% CI [−4.52, −0.28]）；Cohen's d=−0.83（95% CI [−1.57, −0.08]，large）；Welch t(27.4)=−2.31，p = 0.029；结论仅适用于本实验条件与观测范围，异常值仅标记未删除并做敏感性对照。"
}
```

result.json 中的解释（示意）："有证据支持 B 组体重高于 A 组（均值差 −2.4 g，
Welch 95% CI [−4.52, −0.28]；Welch t(27.4)=−2.31，p = 0.029；Cohen's d=−0.83，
95% CI [−1.57, −0.08]，按常规基准属大效应）。两组正态性均通过（Shapiro W=0.97/0.96，
p>0.05），方差齐性不成立（Levene p=0.012），故采用 Welch t。2 处缺失按缺失标记、
未填补；1 条重复记录按整行一致去重（keep first）。95% CI 是总体参数的区间估计，
不是个体取值范围。"
