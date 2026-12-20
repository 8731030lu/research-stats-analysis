# 评分点 → 交付物映射（rubric-map）

本文件把题目公布的 5 个维度 / 16 个评分点逐条映射到本 Skill 的具体文件、字段与验证方式，
方便评审与复用者快速定位证据。评分细则以平台为准，本表只做索引。

| 维度（分值） | 评分点 | 对应交付物与位置 | 自检/验证 |
|-|-|-|-|
| 实际效果 40 | 任务完成度 15 | `SKILL.md` 工作流程 0–7；`scripts/plan_from_case.py` 读 case/字典草拟计划；`analyze.py` 覆盖 describe/compare/correlate/regression/associate + 图；`finalize.py` 回填 output_contract；`validate.py` 提交门槛 | 3 个模拟案例（iris/wine/concrete-SQLite）端到端 ANALYZE_OK；`selftest.py` 197 项全过 |
| | 结果正确性 15 | `scripts/analyze.py` 决策表实现（Student/Welch/MWU/ANOVA+Tukey/Welch ANOVA+Games–Howell/KW+Dunn/配对 t/Wilcoxon/相关/回归/列联）；`references/decision-rules.md` 公式口径 | `selftest.py` 对 12+ 分支用独立公式（scipy/手写公式）逐一核对到 1e-9；`verify_pipeline.py` 23 项独立重算 |
| | 结果完整性 5 | `result.json` 合同字段 + 诚实字段；`analysis_summary.json`（materials/queries/analyses/figures/warnings/human_review/missing_pattern/inputs_sha256）；`report.md`、`data_quality.md`、`cleaned_data.csv`、`change_log.csv`、`figures/*.png`、`interpretation.json`、`interpretation_draft.md`、`environment.log` | `validate.py` FILES/CONTRACT/HONEST 检查；`selftest.py` 4 种合同形态 100% 回填 |
| | 结果可核验性 5 | `_meta.field_notes` 字段来源指针；`change_log.csv` 行级变更（rule_id/src_row/reason/formula）；输入 `sha256`；`bootstrap` 参数、seed；`n_chain` 样本链；确定性复跑 | `selftest.py` 复跑 7 个输出文件 SHA-256 完全一致；`validate.py` SOURCES 数字对账（1e-9）并拦截篡改数字 |
| 使用增益 25 | 质量增益 15 | 相对基础 Agent 的固定增强：假设检验驱动方法选择（`method_trail`）、效应量+CI 与检验同源（`consistency` 核对）、异常只标记 + 敏感性对照、高缺失标记+warning、解释四要素自动生成 | v1 平台实测 73.33 分（attempt 164100，harbor_errors=0）；v2 平台 69.67 分（attempt 166245）；v3-candidate 以 v1 稳定主链路为基线 |
| | 效率增益 5 | 单命令 `plan_from_case → analyze → finalize → validate` 流水线；一案例约 10–14 次模型请求（预算 64）；`finalize.py` 免手写合同字段 | 流程步骤与每步调用次数见 SKILL.md「预算纪律」；`selftest.py` 单次全量自测 < 1 分钟（不含环境冷启动） |
| | 增益可验证性 5 | 同一输入下两条路径均可复核：`examples/` 示例案例与输出；`verify_pipeline.py`、`selftest.py` 可在任何机器重跑；`goldens/reference_values.json` 存独立参考值 | 重跑 `python scripts/selftest.py` 输出 `SELFTEST_OK checks=... failed=0`；`goldens` 与独立参考值比对 |
| 创新增益 15 | 新增能力 5 | 按分布与设计自动选检验（`decision` 对象含 `reason`/`method_trail`）；效应量与区间绑定到具体结论（`build_interpretations`）；字段口径不明时 `plan_from_case.py` 输出 `clarify_questions`、`finalize.py` 写 `human_review` | `selftest.py` 逐分支方法断言；模拟案例 clarify 输出 |
| | 方法改进 5 | 非中心 t/F 的 d/η² CI；η²_H bootstrap CI + ε² + Dunn 每对效应量；Welch ANOVA+Games–Howell；HL 位移 CI；Wilson CI；中位数 bootstrap CI；10% 缩尾均值；偏度/峰度；CI–p 同源一致性核对；Student t 均值差 CI 改用合并方差 | `selftest.py` 对 d/η²_H/dz CI 等用独立数值方法复核；`decision-rules.md` 给出全部公式 |
| | 创新证据 5 | `SUBMISSION.md` 记录相对 v1 与基础 Agent 的差异；`CHANGELOG.md` 逐条列出新增能力与验证;`references/rubric-map.md`（本文件） | 三案例 v1 vs v2 增量对比（见 CHANGELOG）；197 项自测 |
| 可靠体验 10 | 调用与易用性 3 | `SKILL.md` frontmatter 触发词覆盖统计分析/假设检验/效应量/CI/解释/case.json；`examples/` 给出接口示意；`plan.template.json`、`result.template.json` | `validate_package.py` 校验 frontmatter；示例文件自洽 |
| | 运行稳定性 4 | 确定性管线；标准库 xlsx 兜底（无 pandas 时与 pandas 结果逐值一致）；大数据分块读取；失败不覆盖无关文件；固定 seed | `robustness_tests.py` 7 场景；`test_xlsx_fallback.py` 克隆环境验证 |
| | 异常处理 3 | SKILL.md「异常与失败处理」表 12 类情形；空表/零方差/高缺失/小样本/缺文件/缺 DB 均有诚实 status 与原因；高缺失标 `high_missing`+warning 继续计算；常数列不做推断 | `robustness_tests.py` 断言 partial/failed 与原因文本；`selftest.py` a18/a19/a20 |
| 生态贡献 10 | 文档完整性 3 | `SKILL.md`、`README.md`、`SUBMISSION.md`、`references/`（decision-rules、interpretation-guide、runtime-contract、self-check、rubric-map）、`CHANGELOG.md`、`assets/` 模板、`examples/` | 文件清单与约束校验（≤50 文件/≤500KB/≤2MB/无二进制） |
| | 资源可复用性 4 | 脚本可独立用于新数据（`plan_from_case.py` 支持 csv/tsv/xlsx/sqlite 和字典启发式解析）；模板与解释指南可复用；`selftest.py` 可作回归测试；`goldens/` 可作金标准 | 3 个模拟案例分别代表 CSV 数值、CSV 多列科研表、SQLite 数据库；自动计划与人工计划数值一致 |
| | 分享推广价值 3 | `GITHUB_URL.txt` 指向公开仓库；`README.md` 说明安装/触发/示例；`CHANGELOG.md` 公开迭代记录；SKILL.md 明确适用与不适用范围 | 仓库匿名 HTTP 200 验证（提交前复核）；`SUBMISSION.md` 含好任务/好作品/好效果 |
| GitHub 链接 +5 | — | 根目录 `GITHUB_URL.txt` 第一行 `https://github.com/8731030lu/research-stats-analysis`；仓库 public | 由作者侧确认匿名可访问 |
