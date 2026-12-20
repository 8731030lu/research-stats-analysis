# 终检清单（写 result.json 后逐项核对）

## 契约类
- [ ] result.json 含 output_contract 的每个字段，字段名与 case.json 逐一对应
- [ ] 顶层有 `case_id`，值与 case.json 一致
- [ ] status/sources/uncertainty/change_summary/artifacts/human_review 齐全
- [ ] 无账号凭证、无 API Key、无预制答案

## 数字类（全部来自 analysis_summary.json / data_quality.md）
- [ ] 每个数字结论有来源定位（summary 的 analysis id + 字段名）
- [ ] 检验方法、统计量、自由度、p、效应量、CI 与方法选择轨迹一致
- [ ] 单位与有效数字符合字典口径；p<0.001 写作 <0.001
- [ ] 样本量链条可对账：原始 n → 去重 n → 各分析有效 n（含缺失剔除数）

## 过程类
- [ ] cleaned_data.csv 行数 = 原始行数（保留 _src_row 追溯），去重仅在分析口径说明
- [ ] change_log.csv 每条变更带 rule_id 与来源行号
- [ ] data_quality.md 的条数（缺失/异常/重复/换算/转换失败）与 change_log 一致
- [ ] figures/*.png 与 summary 中登记的图一一对应，标题含单位与样本量
- [ ] environment.log 存在且版本、seed、命令行齐全

## 诚实类
- [ ] 假设检验失败、非参数降级、CLT 依据均已写明
- [ ] 缺失只标记未填补；异常只标记未删除（敏感性分析如有，标明为对照）
- [ ] 单位不明、去重假设、异常处置等已列入 human_review
- [ ] 查询失败/材料缺失如实说明，未补造数据
- [ ] 非显著未写成"无差异"；CI 未解释为个体范围；无"证明"措辞
