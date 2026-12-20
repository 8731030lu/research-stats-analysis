# Harbor 运行时契约速查（v2）

评测方把本 Skill 安装到 `/skills/weekly-skill`，用官方 DeepSeek Harness 在每个
固定案例上执行（3 案例 × 3 重复/条件；每案例预算：64 模型请求、900 秒、
每回复 16384 tokens 含推理）。

## 路径约定

| 路径 | 内容 | 只读/写 |
|-|-|-|
| `/input/case.json` | 案例定义：任务说明、材料路径、output_contract、case_id | 只读 |
| `/input/task.md` | 本题总任务书 | 只读 |
| `/input/...` 或 environment/resources.yaml 声明的路径 | 材料：数据表、字典、数据库 | 只读 |
| `/skills/weekly-skill/` | 本 Skill（SKILL.md + scripts/ + assets/ + references/ + examples/） | 只读 |
| `/app/work` | 中间产物（plan.json、profile.json、query 结果 CSV） | 写 |
| `/app/output` | 最终交付（见下） | 写 |

## 运行时输出清单（全部由脚本生成）

| 文件 | 生成者 | 内容 |
|-|-|-|
| `result.json` | `finalize.py`（+ Agent 补填 unmatched） | output_contract 全部字段 + case_id + status/status_reason + confidence_level + sources + uncertainty + limitations + change_summary + human_review + interpretations + artifacts + `_meta` |
| `analysis_summary.json` | `analyze.py` | 全精度统计结果：materials（sha256、重复组、缺失率、换算）、queries、analyses（决策轨迹/检验/效应量/CI/敏感性/一致性核对/n_chain）、figures、warnings、human_review、missing_pattern、inputs_sha256、bootstrap、versions |
| `interpretation.json` | `analyze.py` | 逐分析四要素 + caveats + 固定 CI 含义句 + confidence_level |
| `interpretation_draft.md` | `analyze.py` | 可读解释草案（含 CI 口径句） |
| `report.md` | `analyze.py` | 人可读报告（数据质量口径、方法决策、逐分析结果、跨分析校正、图、局限） |
| `data_quality.md` | `analyze.py` | 字段级质量：缺失、异常（Tukey/3×MAD）、QC、重复组、强制转换、单位换算、SHA-256 |
| `cleaned_data.csv` | `analyze.py` | 规范列 + `_src_row/_row_status/_outlier_*` |
| `change_log.csv` | `analyze.py` | 行级变更：rule_id/material/field/src_row/original/new/action/reason/formula |
| `figures/*.png` | `analyze.py` | 150 dpi 图，标题注字段/单位/n |
| `environment.log` | `analyze.py` | 版本、命令行、seed、时间戳 |

## result.json 硬性要求

1. 包含 case.json `output_contract` 的**全部字段**，字段名逐一对应、**原样回填**，
   值为实际计算结果。默认由 Agent 读 `analysis_summary.json` 直接组织并写入；
   可选辅助 `finalize.py` 按字段名语义生成草稿（中英文、嵌套对象、list、JSON Schema
   均支持），并在 `_meta.field_notes` 记录来源指针，但草稿中未匹配字段的 `TODO_REVIEW`
   必须由 Agent 依据 `analysis_summary.json` 补填或直接手写替换（不得编造、不得残留）。
2. 顶层必含 `case_id`（取 case.json 的 case_id）。
3. 必含诚实字段：`status`（success/partial/failed）、`status_reason`、`sources`
   （材料路径、sha256、行数）、`uncertainty[]`、`limitations[]`、`change_summary`、
   `artifacts`、`human_review[]`、`interpretations`。见 `assets/result.template.json`。
4. 图表等可编辑产物除原格式外另附真实渲染预览（PNG/PDF）；本 Skill 直接产出 PNG。
5. 部分完成必须写明完成了什么、缺什么、为什么；不得伪造缺失的软件状态或科学数据。
6. 材料缺失、无法判断、运行失败分别说明（见 SKILL.md 异常处理表）。

## 可选自检（lint_text.py / validate.py，非硬门槛）

预算允许时运行
`python3 $SKILL/scripts/lint_text.py --path /app/output` 与
`python3 $SKILL/scripts/validate.py --case /input/case.json --out-dir /app/output`
自检；它们仅报告问题，不改变主流程的完成条件。`validate.py` 检查：
- FILES：result/summary 可解析，report/data_quality/cleaned_data/change_log 非空，
  图文件存在；
- CASE_ID：result.case_id 与 case.json 一致；
- CONTRACT：output_contract 全部字段存在且非占位、基本类型合理；
- PLACEHOLDER：无 TODO/TBD/FIXME/待填/PLACEHOLDER；
- HONEST：status/status_reason/sources/uncertainty/limitations/human_review/change_summary 齐备；
- SOURCES：`_meta.field_notes` 中带指针的字段值与 summary/interp 对应值一致
  （容差 1e-9），防止手改数字；
- CONSISTENCY：`consistency.ci_excludes_zero_iff_p_lt_alpha` 不为 false，所有 CI lo≤hi；
- LINT：result.json/report.md/interpretation* 无禁用表述。
退出码 0=通过，1=有 FAIL；WARN（如敏感性翻转未确认）不阻断但需人工确认。

## 过程证据要求

- `change_log.csv`：每行一次变更（rule/field/src_row/original/new/action/reason/formula）。
- `environment.log`：python/numpy/scipy/matplotlib/pandas 版本、命令行、seed、时间戳。
- `analysis_summary.json`：方法选择轨迹（各 Shapiro/Levene 的 W,p → 决定 → 检验 →
  效应量 → CI → 敏感性 → 一致性核对），保证"为何用这个检验"可被复核；
  `n_chain`（输入行→去重后→有效值）与 `missing_pattern` 记录口径。
- 复跑性：脚本确定性运行；同一输入、同一版本、同 seed 重跑得到同字节的
  `analysis_summary.json`、`report.md`、`interpretation_draft.md`、`interpretation.json`、
  `cleaned_data.csv`、`change_log.csv`、`data_quality.md`（时间戳只进 environment.log）。

## 提交包约束（作者侧）

- 只收文本类文件；pdf/docx/pptx/二进制视为不合法（`goldens/reference_values.json` 为 JSON 文本）。
- 根目录放 `SKILL.md`（YAML frontmatter 必须有 name/description）与 `SUBMISSION.md`
  （好任务/好作品/好效果三块）；`GITHUB_URL.txt` 第一行放公开仓库链接。
- 资源 ≤50 个 UTF-8 文本文件、单个 ≤500KB、合计 ≤2MB、无符号链接、无 `__pycache__`。
- 不得包含账号凭证或 API Key；不得提交预制答案或正式测试输出。
