# research-stats-analysis

Playground「统计分析与结果解读」（challenge-c0e1e220）参赛作品：科研数据统计分析
与结果解读 Skill。

## 版本与成绩

- `main` / tag `v1-73.33`：v1 稳定主链路，平台 **73.3333 / 100**（attempt 164100）
- 分支 `v2` / tag `v2-69.67`：v2 扩展版，平台 69.6667 / 100（attempt 166245）
- 分支 `v3`：v3 稳定主链路 + 低风险增强，平台 72.6667 / 100（attempt 173283）
- `v3-lite`（本分支）：以 v1 为基线的文档清理版（仅补充合同保真说明，保留 v1 分析引擎与文件结构）

- 作品说明：[SKILL.md](SKILL.md)（Skill 本体）与 [SUBMISSION.md](SUBMISSION.md)（好任务/好作品/好效果）
- 核心脚本：[scripts/analyze.py](scripts/analyze.py)（清洗 + 假设检验 + 效应量/置信区间 + 图 + 报告的确定性流水线）、[scripts/db_probe.py](scripts/db_probe.py)（SQLite 只读探查）
- 方法规则：[references/decision-rules.md](references/decision-rules.md)、[references/interpretation-guide.md](references/interpretation-guide.md)
- 接口示例：[examples/](examples/)（标注为接口示意，非正式案例答案）
