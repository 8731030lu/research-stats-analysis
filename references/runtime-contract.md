# Harbor 运行时契约速查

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
| `/app/work` | 中间产物（plan.json、query 结果 CSV） | 写 |
| `/app/output` | 最终交付（result.json、cleaned_data.csv、change_log.csv、data_quality.md、analysis_summary.json、report.md、figures/） | 写 |

## result.json 硬性要求

1. 包含 case.json `output_contract` 的**全部字段**，字段名逐一对应、**原样回填**，
   值为实际计算结果（引用 analysis_summary.json，不手写数字）。
2. 顶层必含 `case_id`（取 case.json 的 case_id）。
3. 必含诚实字段：`status`（success/partial/failed）、`status_reason`、`sources`
   （材料路径与字典来源）、`uncertainty[]`、`change_summary`、`artifacts`、
   `human_review[]`。见 `assets/result.template.json`。
4. 图表等可编辑产物除原格式外另附真实渲染预览（PNG/PDF）；本 Skill 直接产出 PNG。
5. 部分完成必须写明完成了什么、缺什么、为什么；不得伪造缺失的软件状态或科学数据。
6. 材料缺失、无法判断、运行失败分别说明（见 SKILL.md 异常处理表）。

## 过程证据要求

- `change_log.csv`：每行一次变更（rule/field/src_row/original/new/action/reason）。
- `environment.log`：python/numpy/scipy/matplotlib/pandas 版本、命令行、seed、时间戳。
- `analysis_summary.json`：方法选择轨迹（各 Shapiro/Levene 的 W,p → 决定 → 检验 →
  效应量 → CI），保证"为何用这个检验"可被复核。
- 复跑性：脚本确定性运行；同一输入、同一版本、同 seed 重跑得到同一组数字。
  报告里给出去重、缺失剔除的精确口径（n 变化链条：原始 n → 去重 n → 各分析有效 n）。

## 提交包约束（作者侧）

- 只收文本类文件；pdf/docx/pptx 视为不合法。
- 根目录放 `SKILL.md`（YAML frontmatter 必须有 name/description）与 `SUBMISSION.md`
  （好任务/好作品/好效果三块）；可选 `GITHUB_URL.txt`（第一行链接）。
- 资源 ≤50 个 UTF-8 文本文件、单个 ≤500KB、合计 ≤2MB、无符号链接。
- 不得包含账号凭证或 API Key；不得提交预制答案或正式测试输出。
