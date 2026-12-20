# research-stats-analysis

Playground「统计分析与结果解读」（challenge-c0e1e220）参赛作品：科研数据统计分析与
结果解读 Skill（v3）。

## 它做什么

对带缺失值、异常值、重复记录、单位/口径问题的科研数据，按 `case.json` 任务与数据字典完成：

- 主路径：Agent 读 case/字典 → 写 `plan.json` → 跑 `scripts/analyze.py` → 核对
  `analysis_summary.json` / `data_quality.md` → 直接写 `result.json` → 终检。
- `analyze.py` 一次性产出：清洗留痕表、行级变更日志、字段级质量报告（缺失/异常/重复/
  换算/QC/SHA-256）、全部分析结果（方法选择轨迹、检验、效应量与置信区间、敏感性、
  CI–p 一致性核对、n_chain）、自动解释草案（`interpretation.json` /
  `interpretation_draft.md`）、人可读报告、图（PNG 150dpi）与环境版本日志。
- 统计覆盖：描述统计（含偏度/峰度/缩尾均值/中位数 bootstrap CI/Wilson CI）、
  两组比较（Student t/Welch t/Mann–Whitney U）、多组比较（ANOVA+Tukey /
  Welch ANOVA+Games–Howell / Kruskal–Wallis+Dunn(Holm)+η²_H/ε²）、配对设计
  （配对 t/ Wilcoxon + dz / rank-biserial / HL CI）、相关（Pearson/Spearman）、
  简单线性回归（斜率 CI、R² bootstrap CI）、二维列联（χ²、Cramér's V CI、OR CI、Fisher）。
- 可选辅助（不在主路径必需）：`scripts/plan_from_case.py`（计划草稿）、
  `scripts/finalize.py`（合同草稿）、`scripts/lint_text.py`（禁用表述扫描）、
  `scripts/validate.py`（结果自检）、`scripts/selftest.py`（开发自测）、
  `scripts/db_probe.py`（SQLite 只读探查）。

## 快速开始

```bash
python3 scripts/analyze.py --plan /app/work/plan.json --work /app/work --out /app/output
```

可选辅助：

```bash
python3 scripts/plan_from_case.py --case /input/case.json --out /app/work/plan.json
python3 scripts/finalize.py --case /input/case.json --out-dir /app/output
python3 scripts/lint_text.py --path /app/output
python3 scripts/validate.py --case /input/case.json --out-dir /app/output
```

本地自测（临时目录运行，不触碰正式输出）：

```bash
python3 scripts/selftest.py
```

## 目录

- [SKILL.md](SKILL.md)：Skill 本体（主路径 0–6 步、方法规则、异常处理、预算纪律）
- [SUBMISSION.md](SUBMISSION.md)：好任务 / 好作品 / 好效果
- [CHANGELOG.md](CHANGELOG.md)：版本记录与变更说明
- `scripts/`：`analyze.py`、`db_probe.py` 及可选辅助脚本、`goldens/reference_values.json`
- `references/`：[decision-rules.md](references/decision-rules.md)、
  [interpretation-guide.md](references/interpretation-guide.md)、
  [runtime-contract.md](references/runtime-contract.md)、
  [self-check.md](references/self-check.md)、
  [rubric-map.md](references/rubric-map.md)
- `assets/`：`plan.template.json`、`result.template.json`
- `examples/`：接口示意（非正式案例答案）

## 环境

Python 3.10+；numpy、scipy 必需；matplotlib 用于出图（缺失时注明并跳过）；
pandas 仅用于 xlsx 读取（缺失时标准库 zipfile/XML 兜底，结果一致）。脚本不联网、
不修改原始材料、固定 seed 确定性运行。

## License / 说明

本仓库为参赛作品与可复用统计工作流；示例数据为接口示意，不含平台正式案例答案或凭证。
