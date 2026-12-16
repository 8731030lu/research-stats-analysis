# research-stats-analysis

Playground「统计分析与结果解读」（challenge-c0e1e220）参赛作品：科研数据统计分析
与结果解读 Skill（v2，本地验证版，尚未向平台提交 v2）。

## 它做什么

对带缺失值、异常值、重复记录、单位/口径问题的科研数据，按 `case.json` 任务与数据字典完成：

1. `scripts/plan_from_case.py`：读 case/字典/材料（csv/tsv/xlsx/sqlite），自动 profile 并草拟
   `plan.json` 与 `clarify_questions`；
2. `scripts/analyze.py`：确定性完成清洗留痕、假设检验驱动的方法选择、效应量与置信区间、
   敏感性分析、图表、质量报告、自动解释草案（`interpretation.json` / `interpretation_draft.md`）；
3. `scripts/finalize.py`：按 `output_contract`（平铺/嵌套/中文键/JSON Schema）自动回填
   `result.json`，记录每个字段来源指针与未匹配字段；
4. `scripts/lint_text.py` + `scripts/validate.py`：禁用表述扫描与提交前八类硬校验
   （合同、占位符、诚实字段、数字对账、一致性、lint）。

## 快速开始

```bash
python3 scripts/plan_from_case.py --case /input/case.json --out /app/work/plan.json
python3 scripts/analyze.py --plan /app/work/plan.json --work /app/work --out /app/output
python3 scripts/finalize.py --case /input/case.json --out-dir /app/output
python3 scripts/lint_text.py --path /app/output
python3 scripts/validate.py --case /input/case.json --out-dir /app/output
```

本地自测（临时目录运行，不触碰正式输出）：

```bash
python3 scripts/selftest.py
# -> SELFTEST_OK checks=197 failed=0
```

## 目录

- [SKILL.md](SKILL.md)：Skill 本体（触发词、底线、工作流程 0–7、方法规则、异常处理、预算纪律）
- [SUBMISSION.md](SUBMISSION.md)：好任务 / 好作品 / 好效果三块说明
- [CHANGELOG.md](CHANGELOG.md)：v1 平台提交记录与 v2 变更/验证清单
- `scripts/`：`plan_from_case.py`、`analyze.py`、`finalize.py`、`validate.py`、`lint_text.py`、
  `selftest.py`、`db_probe.py`、`goldens/reference_values.json`
- `references/`：[decision-rules.md](references/decision-rules.md)（决策表与公式）、
  [interpretation-guide.md](references/interpretation-guide.md)（解释规范）、
  [runtime-contract.md](references/runtime-contract.md)（运行时契约）、
  [self-check.md](references/self-check.md)（终检清单）、
  [rubric-map.md](references/rubric-map.md)（评分点→交付物映射）
- `assets/`：`plan.template.json`、`result.template.json`
- `examples/`：接口示意（非正式案例答案）

## 环境

Python 3.10+；numpy、scipy 必需；matplotlib 用于出图（缺失时注明并跳过）；
pandas 仅用于 xlsx 读取（缺失时标准库 zipfile/XML 兜底，结果一致）。脚本不联网、
不修改原始材料、固定 seed 确定性运行。

## License / 说明

本仓库为参赛作品与可复用统计工作流；示例数据为接口示意，不含平台正式案例答案或凭证。
