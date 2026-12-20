# Changelog

## v3-candidate（2026-12-20，本地候选版，未提交平台）

基于 v1（平台 73.33 分，稳定主链路）与 v2（69.67 分）的对照，构造"稳定主链路 + 低风险增强"：

- **SKILL.md 回到 v1 式单一主路径**：读题/字典 → 写 plan → 一条 `analyze.py` →
  核对 summary → Agent 直接写 `result.json` → 终检。`plan_from_case.py`、`finalize.py`、
  `lint_text.py`、`validate.py` 全部降为**可选辅助**，不是完成任务的硬门槛；
  明确优先级"result.json 合同完整 > 数字准确 > 解释 > 图表"。
- **删除 v2 的强制失败规则**：单列/成对缺失率 >50% 从"强制 failed"改为
  `high_missing=true` + warning + 继续用有效样本计算（有效样本不足 <3 才 failed），
  与 v1 行为一致，避免官方案例因稀疏列丢掉推断结果。
- **兼容性加固**：`games_howell` 在旧版 scipy 无 `studentized_range` 时降级为
  t 分布 Bonferroni 近似（`q = √2·t`），避免 k 组方差不齐路径崩溃。
- **保留 v2 的统计与解释增强**（Welch ANOVA+Games–Howell、η²_H/ε²/Dunn 效应量、
  配对 dz/rank-biserial/HL CI、Wilson/中位数/R²/OR/Cramér's V CI、CI–p 一致性核对、
  自动四要素解释、lint 规则、xlsx 标准库兜底、输入 SHA-256 等），但不再要求 Agent
  走多步强制流水线。
- 文档同步调整：`references/decision-rules.md`、`references/runtime-contract.md`、
  `references/self-check.md` 改为 optional 自检口径；`scripts/selftest.py` 更新
  high_missing 断言。
- 本地验证通过（selftest、三模拟案例、确定性复跑、鲁棒性）；**未提交平台**。
- Git 版本：`main` 恢复 v1 内容（commit `bd0f63b`，最佳平台成绩 73.33），
  标签 `v1-73.33` = `715a86b`、`v2-69.67` = `33e6585`，v2 分支保留在 `v2`；
  本候选在分支 `v3-candidate`。

## v2.0（2026-12-16，本地验证版，平台 69.67 分）

面向评分细则的完整性与可核验性升级，保持 v1 全部输出字段向后兼容（只增不删）。
本地验证：`scripts/selftest.py` 197 项通过；3 个模拟案例（Iris CSV、Wine CSV、Concrete SQLite）
与 7 个鲁棒性场景通过；未向赛事平台提交 v2。

### 新增脚本（仅依赖标准库 + numpy/scipy）

- `scripts/plan_from_case.py`：读 `/input/case.json`、任务文本、字典/材料，自动 profile
  csv/tsv/xlsx/sqlite（全表 `SELECT *` 查询、自增 id 不参与判重）、解析字典缺失标记与单位、
  按任务句草拟 describe/compare/correlate/regression/associate 与图，输出 `clarify_questions`
  与 `draft_figures`；3 个模拟案例的自动计划与人工计划数值完全一致。
- `scripts/finalize.py`：按 case.json `output_contract`（平铺、嵌套、list、中文键、JSON Schema
  properties/required）语义自动回填 result.json；`_meta.field_notes` 记录每个字段源指针，
  `_meta.unmatched_contract_fields` 列出需人工补填字段；同时写入诚实字段
  （confidence_level、sources、uncertainty、limitations、change_summary、human_review、
  interpretations、artifacts）。
- `scripts/validate.py`：提交前硬门槛，八类检查（FILES、CASE_ID、CONTRACT、PLACEHOLDER、
  HONEST、SOURCES 数字对账、CONSISTENCY、LINT），退出码 0/1；篡改 result 数字会被 SOURCES 拦截。
- `scripts/lint_text.py`：L01–L10 禁用表述扫描（"证明/有效/接近显著/95% 的个体/
  无显著差异即无差异/proves/marginally significant"等），支持文件与目录，JSON 字符串叶子逐一定位。
- `scripts/selftest.py` + `scripts/goldens/reference_values.json`：自包含 197 项黄金测试，
  覆盖 12+ 统计分支与独立公式对账（Student t、Welch t、Mann–Whitney、ANOVA+Tukey、
  Welch ANOVA+Games–Howell、Kruskal–Wallis+Dunn、配对 t、Wilcoxon、Pearson、Spearman、
  回归、χ²+Fisher+OR、描述统计分组/分类/日期/常数列）、去重与异常标记、高缺失强制失败、
  确定性复跑哈希一致、lint、4 种合同回填+validate 闭环+篡改检测。

### `scripts/analyze.py` 统计与解释增强

- 两组：Student t 路径均值差 CI 改为合并方差标准误 + df=n₁+n₂−2（与检验同源）；
  Welch 路径保持 Welch–Satterthwaite CI；Mann–Whitney 增加 HL 位移 CI 与 bootstrap
  rank-biserial CI、量级粗判与 `consistency` 核对。
- 多组：新增 Welch ANOVA + Games–Howell（方差不齐但正态）；Kruskal–Wallis 增加
  ε²、η²_H bootstrap CI、Dunn 每对 rank-biserial 与 HL 位移；ANOVA 保留 η²/ω² 与非中心 F CI。
- 配对：新增差值均值 CI、Cohen's dz CI、配对 rank-biserial bootstrap CI、HL 位移 CI、
  `n_pairs` 与未配对剔除数。
- 相关/回归/列联：Pearson/Spearman 增加 direction/magnitude/sensitivity 与 CI 一致性核对；
  回归增加 R² bootstrap CI 与量级；列联增加 Cramér's V bootstrap CI、2×2 OR Woolf CI
  （零格 Haldane +0.5）、Fisher 精确检验。
- 描述统计：增加偏度、峰度、中位数 bootstrap CI、10% 缩尾均值、Wilson CI（分类频数）、
  常数列保护、缺失率 >50% 标记与强制停止推断、分类/日期口径。
- 数据质量与溯源：输入文件 SHA-256、重复组数与组大小、近重复检测、`n_chain` 样本链、
  `missing_pattern`、`inputs_sha256`、`bootstrap` 参数、`confidence_level` 贯通全部 CI、
  可选 `family_correction`（跨分析 Holm）、`dedup.enabled=false/keep="all"` 关闭去重
  （列联表等合法重复场景）、dedup 键缺列单条 warning 回退整行去重、xlsx 无 pandas
  标准库兜底（与 pandas 结果逐值一致并记 warning）。
- 值格式：`fmt_p` 统一为 `p < 0.001` / `p = 0.123` / `p = NA`。

### 解释与报告

- 自动生成 `interpretation.json` 与 `interpretation_draft.md`：逐分析四要素
  （direction/magnitude/uncertainty/boundary）+ caveats（非显著说明、非参数口径、
  敏感性翻转、多重校正）+ 固定 CI 口径句（"总体参数的区间估计…不是个体取值范围"）。
- `report.md`：动态置信水平、偏度/峰度/中位数 CI/Wilson CI 列、Games–Howell 分支、
  跨分析 Holm 校正节、敏感性翻转提示。
- `human_review` 自动汇总：高缺失（>50%）、常数列、近重复、敏感性结论翻转、dedup 假设、
  未能识别的单位等。

### 文档、模板与示例

- `SKILL.md`：v2 流程 0–7（plan_from_case → analyze → finalize → lint → validate）、
  方法规则摘要、解释与 lint 规则、12 类异常处理表、预算纪律、依赖与自测说明。
- `references/decision-rules.md`：补齐 Welch ANOVA/Games–Howell、Dunn 效应量、
  HL CI、Wilson CI、中位数 CI、R²/OR/V CI、一致性核对、置信水平、跨分析 Holm。
- `references/interpretation-guide.md`：自动解释产物、固定口径句、各分支句式、禁用写法、诚实字段。
- `references/runtime-contract.md`：运行时输出清单（含 interpretation 文件）、`_meta`
  指针与 unmatched 流程、validate 检查说明。
- `references/self-check.md`：以 validate/lint 为自动门槛的 v2 终检清单。
- 新增 `references/rubric-map.md`：16 个评分点 + GitHub 加分的交付物映射。
- 更新 `assets/plan.template.json`（confidence_level、family_correction、dedup.enabled）、
  `assets/result.template.json`（interpretations、_meta、新诚实字段）。
- 更新 `README.md`、`SUBMISSION.md`、`examples/`。

### 修复

- `analysis_describe` 无分组数值列缺少 `n_missing` 导致 build_report KeyError。
- p 值格式 `p=<0.001` 模板问题（统一 `fmt_p`）。
- `finalize.py` 派生字典指针未置空导致 SOURCES 误报（改为指针 None + data_quality 全量）。
- 多分析汇总字段（group_comparison/effect_size 等）统一以 `{analysis_id: ...}` 呈现，
  单候选时给直接值并记录指针。
- `plan_from_case.py`：移除 title/简称句子误触发比较分析；`.28` 前导小数解析；
  单位推断守卫（单字母单位）；字典缺失标记不误吞 `>365` 数字；`%vol` 识别为百分比。
- 自动计划 SQL 变更后 dedup 键缺列时逐行刷 warning 的问题（单条 warning + 整行回退）。

## v1.0（2026-12-02，平台提交）

- 首次提交至 Agentic Science Playground（attempt 164100），最终得分 73.3333/100
  （outcome=partial，execStatus=completed，harbor_errors=0，trace_factor=1）。
- 交付 15 个文件：`SKILL.md`、`SUBMISSION.md`、`README.md`、`GITHUB_URL.txt`、
  `scripts/analyze.py`、`scripts/db_probe.py`、`assets/` 两模板、`references/` 四文档、
  `examples/` 三文件。实现缺失只标记、异常只标记+敏感性、整行/主键去重留痕、
  Shapiro/Levene 驱动的 Student/Welch/MWU/ANOVA+Tukey/KW+Dunn/配对 t/Wilcoxon、
  Cohen d/Hedges g/η²/ω²/rank-biserial/HL/dz/ε²/Cramér's V、非中心 t/F CI、
  CI–p 一致性核对、Wilson CI、n_chain、change_log、确定性复跑。
