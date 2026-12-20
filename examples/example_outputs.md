# 示意输出说明（接口示意，非正式案例结果）

> 以下为脚本产物的文件清单与内容结构说明；具体数值均为示意。

## 产物清单（写到 /app/output）

| 文件 | 内容 |
|-|-|
| `result.json` | output_contract 全部字段回填 + case_id + status/sources/uncertainty/change_summary/artifacts/human_review |
| `cleaned_data.csv` | 规范字段名数据 + `_src_row` + `_row_status`（missing/outlier/duplicate/coerced/converted 等标签） |
| `change_log.csv` | 行级变更：rule_id, material, field, src_row, original, new, action, reason, formula |
| `data_quality.md` | 字段级质量表 + 变更规则索引；计数与 cleaned_data.csv 同源 |
| `analysis_summary.json` | 每个分析的方法选择轨迹（Shapiro/Levene → 决策 → 检验 → 效应量 → CI） |
| `report.md` | 人可读报告：清洗口径、结果表、结论草稿、待人工确认清单 |
| `figures/*.png` | 150 dpi 图，标题含单位与样本量 |
| `environment.log` | python/numpy/scipy/matplotlib/pandas 版本、seed、命令行 |

## 复跑

同一 plan.json、同一输入文件、同版本、同 seed 重跑，产物逐字节一致（确定性）。
核对方法：对照 `analysis_summary.json` 的数字与 `report.md` 的数字是否一致，
再按 `references/self-check.md` 逐项检查。

## 与正式案例的关系

正式案例的 case.json 会给出实际任务、材料与 output_contract；Agent 依 SKILL.md
流程对实际文件重写 plan.json 后运行同一脚本。本示例不包含任何正式案例答案。
