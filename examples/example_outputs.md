# 示意输出说明（接口示意，非正式案例结果）

> 以下为脚本产物的文件清单与内容结构说明；具体数值均为示意。

## 产物清单（写到 /app/output）

| 文件 | 生成者 | 内容 |
|-|-|-|
| `result.json` | `finalize.py` + Agent 补填 | output_contract 全部字段回填 + case_id + confidence_level + status/status_reason/sources/uncertainty/limitations/change_summary/interpretations/artifacts/human_review + `_meta`（字段来源指针、unmatched 列表） |
| `cleaned_data.csv` | `analyze.py` | 规范字段名数据 + `_src_row` + `_row_status`（missing/outlier/duplicate/coerced/converted 等标签） |
| `change_log.csv` | `analyze.py` | 行级变更：rule_id, material, field, src_row, original, new, action, reason, formula |
| `data_quality.md` | `analyze.py` | 字段级质量表（缺失数/缺失率/异常数/QC 越界/重复组/SHA-256）+ 变更规则索引 |
| `analysis_summary.json` | `analyze.py` | 每个分析的方法选择轨迹（Shapiro/Levene → 决策 → 检验 → 效应量 → CI → 敏感性 → 一致性核对）、n_chain、缺失模式、bootstrap 参数 |
| `interpretation.json` | `analyze.py` | 逐分析四要素（direction/magnitude/uncertainty/boundary）+ caveats + 固定 CI 口径句 |
| `interpretation_draft.md` | `analyze.py` | 可读解释草案 |
| `report.md` | `analyze.py` | 人可读报告：清洗口径、结果表、方法决策、跨分析校正（如启用）、图、结论草稿、待人工确认清单 |
| `figures/*.png` | `analyze.py` | 150 dpi 图，标题含单位与样本量 |
| `environment.log` | `analyze.py` | python/numpy/scipy/matplotlib/pandas 版本、seed、命令行、时间戳 |

## 复跑与校验

同一 plan.json、同一输入文件、同版本、同 seed 重跑，`analysis_summary.json`、
`report.md`、`interpretation.json`、`interpretation_draft.md`、`cleaned_data.csv`、
`change_log.csv`、`data_quality.md` 逐字节一致（确定性；时间戳只在 environment.log）。
校验方法：

1. `python3 scripts/lint_text.py --path /app/output` → `LINT_OK`；
2. `python3 scripts/validate.py --case /input/case.json --out-dir /app/output` →
   `VALIDATION_OK ... failures=0`（SOURCES 会把 result.json 中带指针的字段与 summary
   逐值对账，防止手改数字）；
3. 再按 `references/self-check.md` 逐项检查。

## 与正式案例的关系

正式案例的 case.json 会给出实际任务、材料与 output_contract；Agent 依 SKILL.md
流程对实际文件重写 plan.json 后运行同一脚本。本示例不包含任何正式案例答案。
