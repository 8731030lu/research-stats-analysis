# 终检清单（v2；先跑 validate.py，再逐项核对）

## 自动门槛
- [ ] `python3 scripts/validate.py --case /input/case.json --out-dir /app/output`
      输出 `VALIDATION_OK ... failures=0`（FILES/CASE_ID/CONTRACT/PLACEHOLDER/HONEST/
      SOURCES/CONSISTENCY/LINT 八类检查全过）
- [ ] `python3 scripts/lint_text.py --path /app/output` 输出 `LINT_OK`
- [ ] `finalize.py` 输出 `FINALIZE_OK matched=M/N`；若 N<M，`_unmatched_contract_keys`
      已清空（无 `TODO_REVIEW` 残留）

## 契约类
- [ ] result.json 含 output_contract 的每个字段，字段名与 case.json 逐一对应（嵌套/列表
      结构按 case 要求还原）
- [ ] 顶层有 `case_id`，值与 case.json 一致；`confidence_level` 与 plan 一致
- [ ] status/status_reason/confidence_level/sources/uncertainty/limitations/change_summary/
      artifacts/human_review/interpretations 齐全
- [ ] 无账号凭证、无 API Key、无预制答案

## 数字类（全部来自 analysis_summary.json / data_quality.md）
- [ ] 每个数字结论有来源定位（summary 的 analysis id + 字段名或 `_meta.field_notes` 指针）
- [ ] 检验方法、统计量、自由度、p、效应量、CI 与方法选择轨迹一致
      （Student t 的均值差 CI 用合并方差、Welch 用 Welch、配对用差值 t、Dunn 用 HL 位移）
- [ ] 每条成功分析都有：方向、效应量+CI、量级粗判、假设轨迹、敏感性与 n_chain
- [ ] `consistency.ci_excludes_zero_iff_p_lt_alpha` 无非预期 false；CI lo≤hi
- [ ] 单位与有效数字符合字典口径；p<0.001 写作 p < 0.001
- [ ] 样本量链条可对账：输入行 → 去重后 → 各分析有效 n（含缺失剔除数、配对剔除数）

## 过程类
- [ ] cleaned_data.csv 保留全部输入行（`_keep/_row_status/_src_row` 可追溯），
      去重与异常标记可回查
- [ ] change_log.csv 每条变更带 rule_id 与来源行号
- [ ] data_quality.md 的条数（缺失/异常/重复组/换算/转换失败/SHA-256）与 change_log、
      summary.materials 一致
- [ ] figures/*.png 与 summary 中登记的图一一对应，标题含单位与样本量
- [ ] environment.log 存在且版本、seed、命令行齐全；重跑后 summary/report/
      interpretation/cleaned_data/change_log/data_quality 哈希一致

## 诚实类
- [ ] 假设检验失败、非参数降级、Welch ANOVA/Games–Howell、CLT 依据均已写明
- [ ] 缺失只标记未填补（>50% 已强制不做推断并进 human_review）；异常只标记未删除；
      敏感性对照（主分析 vs 剔除异常）已呈现，显著性翻转已进 human_review
- [ ] 常数列、近重复、单位不明、去重假设、跨分析校正（如启用）均已列明
- [ ] 配对不可配对剔除、列联表关闭去重等口径已说明
- [ ] 查询失败/材料缺失如实说明，未补造数据
- [ ] 非显著未写成"无差异"；CI 解释为总体参数区间（固定口径句已出现），
      未写成个体范围；无"证明/有效/接近显著"措辞
