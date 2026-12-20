# research-stats-analysis

Playground「统计分析与结果解读」（challenge-c0e1e220）参赛作品：科研数据统计分析与
结果解读 Skill。当前分支为 **v3-candidate**（本地候选版，未提交平台）。

## 版本与成绩

| 版本 | 位置 | 平台成绩 | 说明 |
|-|-|-|-|
| v1 | `main` / tag `v1-73.33`（`715a86b`） | **73.3333 / 100**（attempt 164100） | 稳定主链路，当前公开 `main` 展示此版本 |
| v2 | 分支 `v2` / tag `v2-69.67`（`33e6585`） | 69.6667 / 100（attempt 166245） | 多步强制流程 + 大量统计扩展；验证了分数未提升 |
| v3-candidate | 分支 `v3-candidate` | 未提交 | 回到 v1 主链路 + 低风险增强（见下） |

## v3-candidate 做了什么

主路径保持 v1 式单命令流程：读 case/字典 → 写 `plan.json` → 一条 `analyze.py` →
核对 summary → Agent 直接写 `result.json` → 终检。

- `scripts/analyze.py`：清洗留痕、假设检验驱动方法选择、效应量与置信区间、敏感性分析、
  图表、质量报告、自动解释草案（`interpretation.json` / `interpretation_draft.md`）；
  高缺失（>50%）只标 `high_missing` + warning 并继续计算（不再强制失败）。
- `scripts/plan_from_case.py`、`finalize.py`、`lint_text.py`、`validate.py`：**全部可选**，
  不是完成任务的硬门槛；`selftest.py` 仅供开发验证。
- 保留 v2 低风险统计增强：Welch ANOVA + Games–Howell（旧 scipy 有 t 近似回退）、
  η²_H bootstrap CI/ε²/Dunn 效应量、配对 dz/rank-biserial/HL CI、Wilson/中位数/R²/OR/V CI、
  CI–p 一致性核对、xlsx 无 pandas 标准库兜底等。

## 快速开始（主路径）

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
- [CHANGELOG.md](CHANGELOG.md)：v1/v2 平台记录与 v3-candidate 变更
- `scripts/`：`analyze.py`、`plan_from_case.py`、`finalize.py`、`validate.py`、`lint_text.py`、
  `selftest.py`、`db_probe.py`、`goldens/reference_values.json`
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
