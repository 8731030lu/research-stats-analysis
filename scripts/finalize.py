#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""finalize.py — 从 analysis_summary.json / interpretation.json 自动回填 output_contract 生成 result.json

用法:
  python finalize.py --case /input/case.json --out-dir /app/output
  python finalize.py --case case.json --summary out/analysis_summary.json \
      --interp out/interpretation.json --result out/result.json \
      --contract-json extra_contract.json     # 可选：合同在别处时的备用来源

行为:
  1. 解析 case.json 的 output_contract（扁平 dict、嵌套 dict、list、JSON-Schema 风格 properties 均可）；
  2. 对每个合同字段按“字段名语义 + 描述文本关键词”从 analysis_summary.json / interpretation.json
     解析出数值与结构（全部来自脚本输出，不编造）；写进 result.json 对应层级；
  3. 未能自动匹配的字段写入明确的 TODO_REVIEW 占位串，并列入 `_unmatched_contract_keys`，
     由 Agent 依据 summary 补填后再跑 validate.py（validate 会把占位符判为失败）；
  4. 同时写入诚实字段：case_id、status/status_reason、sources、uncertainty、change_summary、
     human_review、limitations、interpretations、artifacts、_meta（含字段来源指针，供 validate 对账）。
退出码: 0 完成（可能有 unmatched）；2 用法/读取错误。
"""
import argparse
import json
import math
import os
import re
import sys

PLACEHOLDER_PREFIX = "TODO_REVIEW:"
FIELD_SPEC_KEYS = {"type", "description", "desc", "required", "format", "example", "unit",
                   "source", "enum", "items", "nullable", "fields", "properties"}
WRAPPER_KEYS = ("fields", "properties", "required_fields", "keys")


def norm(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(s).lower())


# concept -> aliases (normalized form; lowercase, no punctuation)
ALIASES = {
    "case_id": ["caseid", "case_id", "case编号", "案例编号", "案例id", "案例标识"],
    "status": ["status", "runstatus", "运行状态", "状态", "执行状态"],
    "status_reason": ["statusreason", "status_reason", "状态说明", "状态原因"],
    "confidence_level": ["confidencelevel", "conflevel", "confidence_level", "置信水平", "置信度", "置信水平conf"],
    "alpha": ["alpha", "显著性水平", "α", "alphalevel"],
    "n": ["n", "samplesize", "sample_size", "nvalid", "n_valid", "样本量", "样本数", "有效样本量", "样本数量", "有效n", "观测数", "例数"],
    "n_chain": ["nchain", "n_chain", "samplesizechain", "样本链", "样本量链条", "样本量链"],
    "mean": ["mean", "average", "均值", "平均数", "平均值"],
    "sd": ["sd", "std", "stdev", "stddev", "standarddeviation", "标准差"],
    "median": ["median", "中位数", "中位值"],
    "q1": ["q1", "p25", "quartile1", "firstquartile", "下四分位数", "第一四分位数", "25thpercentile"],
    "q3": ["q3", "p75", "quartile3", "thirdquartile", "上四分位数", "第三四分位数", "75thpercentile"],
    "iqr": ["iqr", "interquartilerange", "四分位距", "四分位间距"],
    "min": ["min", "minimum", "最小值"],
    "max": ["max", "maximum", "最大值"],
    "range": ["range", "极差", "范围"],
    "skew": ["skew", "skewness", "偏度"],
    "kurtosis": ["kurtosis", "excesskurtosis", "峰度", "超额峰度"],
    "winsorized_mean": ["winsorizedmean", "winsorized_mean", "缩尾均值", "winsorizedmean10"],
    "missing": ["nmissing", "n_missing", "missingcount", "missing", "缺失数", "缺失数量", "缺失条数", "缺失"],
    "missing_rate": ["missingrate", "missing_rate", "缺失率", "缺失比例"],
    "outliers": ["outliers", "outliercount", "n_outlier", "异常值", "异常值数量", "离群值", "异常标记"],
    "outlier_sensitivity": ["sensitivity", "sensitivityanalysis", "outliersensitivity", "敏感性分析", "异常值敏感性"],
    "mean_ci": ["meanci", "mean_ci", "meanconfint", "均值置信区间", "均值的置信区间", "均值ci"],
    "median_ci": ["medianci", "median_ci", "中位数置信区间", "中位数ci"],
    "p_value": ["p", "pvalue", "p_value", "pval", "p值", "显著性p值", "显著性水平p"],
    "statistic": ["statistic", "stat", "teststatistic", "test_statistic", "统计量", "检验统计量", "检验值"],
    "df": ["df", "dof", "degreesoffreedom", "自由度"],
    "method": ["method", "testmethod", "test_method", "statisticalmethod", "方法", "检验方法", "统计方法", "分析方法"],
    "method_reason": ["reason", "decisionreason", "methodreason", "方法依据", "决策依据", "选择依据", "原因"],
    "assumptions": ["assumptions", "assumptionchecks", "assumption_checks", "normality", "variancehomogeneity", "统计假设", "假设检验", "假设检查", "正态性检验", "方差齐性检验", "前提检验"],
    "effect_size": ["effectsize", "effect_size", "effect_sizes", "effectsizes", "效应量", "效应大小"],
    "cohens_d": ["cohensd", "cohens_d", "cohend", "cohen'sd", "d", "standardizedmeandifference", "标准化均值差"],
    "hedges_g": ["hedgesg", "hedges_g", "g"],
    "dz": ["dz", "cohensdz", "cohens_dz", "配对效应量", "dz效应量"],
    "rank_biserial": ["rankbiserial", "rank_biserial", "rankbiserialr", "rrankbiserial"],
    "hl_shift": ["hlshift", "hl_shift", "hodgeslehmann", "hodgeslehmannshift", "hodges–lehmann", "位移"],
    "eta2": ["eta2", "etasquared", "η2", "η²", "eta方", "eta平方"],
    "eta2_ci": ["eta2ci", "eta2_ci", "eta2confidenceinterval"],
    "eta2_h": ["eta2h", "eta2_h", "η2h", "η²h", "etah"],
    "eta2_h_ci": ["eta2hci", "eta2_h_ci", "eta2hbootstrapci"],
    "omega2": ["omega2", "omegasquared", "ω2", "ω²"],
    "epsilon2": ["epsilon2", "ε2", "epsilon方"],
    "cramers_v": ["cramersv", "cramers_v", "cramerv", "cramer'sv", "cramer", "v"],
    "odds_ratio": ["oddsratio", "odds_ratio", "or", "优势比", "比值比"],
    "odds_ratio_ci": ["oddsratioci", "orci", "odds_ratio_ci", "or置信区间", "优势比置信区间"],
    "r": ["r", "pearsonr", "pearson_r", "pearson", "pearson相关系数", "相关系数", "皮尔逊"],
    "rho": ["rho", "spearmanrho", "spearman_rho", "spearman", "斯皮尔曼", "秩相关"],
    "r2": ["r2", "rsquared", "r_squared", "r²", "决定系数", "判定系数"],
    "r2_ci": ["r2ci", "r2_ci", "rsquaredci"],
    "slope": ["slope", "b", "beta", "regressioncoefficient", "斜率", "回归系数"],
    "slope_ci": ["slopeci", "slope_ci", "beta_ci", "斜率置信区间"],
    "intercept": ["intercept", "constant", "截距", "常数项"],
    "mean_diff": ["meandiff", "mean_diff", "meandifference", "均值差", "均值差异", "差值"],
    "mean_diff_ci": ["meandiffci", "mean_diff_ci", "meandifferenceci", "均值差置信区间", "差值置信区间"],
    "confidence_interval": ["ci", "confidenceinterval", "confidence_interval", "confidenceintervals", "confint", "置信区间"],
    "ci_low": ["cilow", "ci_lo", "cilower", "lowerci", "ci_lower", "lowerbound", "下限", "置信下限", "置信区间下限", "下界"],
    "ci_high": ["cihigh", "ci_hi", "ciupper", "upperci", "ci_upper", "upperbound", "上限", "置信上限", "置信区间上限", "上界"],
    "direction": ["direction", "方向", "方向性"],
    "magnitude": ["magnitude", "effectmagnitude", "量级", "效应量级", "大小", "效应大小粗判"],
    "interpretation": ["interpretation", "interpretations", "conclusion", "conclusions", "explanation", "解释", "结论", "解读", "结果解释"],
    "descriptive_statistics": ["descriptivestatistics", "descriptivestats", "descriptives", "descriptive", "summarystatistics", "描述统计", "描述性统计", "统计描述"],
    "inferential_statistics": ["inferentialstatistics", "inferential", "inference", "推断统计", "推断"],
    "test_results": ["testresults", "test_results", "tests", "hypothesistests", "hypothesis_tests", "检验结果", "假设检验结果"],
    "group_comparison": ["groupcomparison", "group_comparison", "comparison", "compare", "comparisonresult", "comparisonresults", "组间比较", "比较结果", "差异检验"],
    "posthoc": ["posthoc", "post_hoc", "posthoccomparisons", "事后比较", "事后检验", "多重比较"],
    "data_quality": ["dataquality", "data_quality", "quality", "qualityreport", "cleaning", "cleaningreport", "数据质量", "质量报告", "清洗报告"],
    "cleaning_rules": ["cleaningrules", "cleaning_rules", "rules", "清洗规则", "规则", "处理规则"],
    "missing_values": ["missingvalues", "missing_values", "missingdata", "missingpattern", "missing_pattern", "缺失值", "缺失情况", "缺失模式", "缺失模式与比例"],
    "duplicates": ["duplicates", "duplicaterecords", "duplicatesdropped", "重复记录", "重复", "重复行"],
    "change_summary": ["changesummary", "change_summary", "changelog", "change_log", "changes", "变更记录", "变更摘要", "清洗记录"],
    "figures": ["figures", "charts", "plots", "visualizations", "图", "图表", "可视化"],
    "sources": ["sources", "inputs", "materials", "datasources", "data_sources", "来源", "数据来源", "输入", "输入来源"],
    "warnings": ["warnings", "issues", "caveats", "警告", "注意事项", "异常说明"],
    "human_review": ["humanreview", "human_review", "manualreview", "pendingreview", "待人工确认", "人工确认", "人工复核"],
    "uncertainty": ["uncertainty", "uncertainties", "不确定性", "不确定度"],
    "limitations": ["limitations", "applicability", "boundaries", "局限", "局限性", "适用范围", "适用边界", "边界"],
    "artifacts": ["artifacts", "files", "outputs", "outputfiles", "产物", "输出文件", "交付物"],
    "ci_meaning": ["cimeaning", "ci_meaning", "intervalmeaning", "置信区间含义", "区间含义"],
    "units": ["units", "unit", "单位", "单位说明"],
    "summary": ["summary", "result", "results", "analysis_result", "analysisresult", "总结", "结果", "分析结果"],
}
ALIAS_INDEX = []
for _c, _al in ALIASES.items():
    for _a in _al:
        ALIAS_INDEX.append((norm(_a), _c))
ALIAS_INDEX.sort(key=lambda x: -len(x[0]))


def concept_for_text(key, desc=""):
    for raw in (key, desc or ""):
        k = norm(raw)
        if not k:
            continue
        for alias, concept in ALIAS_INDEX:
            if k == alias:
                return concept
    for raw in (key, desc or ""):
        k = norm(raw)
        if not k:
            continue
        for alias, concept in ALIAS_INDEX:
            if len(alias) >= 4 and alias in k:
                return concept
    return None


def extract_contract(case):
    if not isinstance(case, dict):
        return None
    for k in ("output_contract", "outputContract", "result_contract", "resultContract"):
        if k in case and case[k] not in (None, ""):
            return case[k]
    for k in ("output", "scoring", "evaluation", "evaluator", "requirements"):
        v = case.get(k)
        if isinstance(v, dict):
            for kk in ("output_contract", "contract", "result_contract", "result_fields", "fields"):
                if kk in v and v[kk]:
                    return v[kk]
    return None


def looks_like_field_spec(d):
    if not isinstance(d, dict) or not d:
        return False
    if any(k in d for k in ("fields", "properties", "required_fields")):
        return False
    if any(k in d for k in FIELD_SPEC_KEYS):
        return True
    # e.g. {"desc": "..."} handled; {"type": "number"} handled; fall back false
    return False


def flatten_contract(contract):
    """Returns (leaves, prose). leaves: list of dict(path=tuple, key=str, spec=..., required=bool)."""
    leaves = []
    prose = None

    def add(path, spec, required=False, parent_required=None):
        if not path:
            return
        key = path[-1]
        req = required
        if parent_required is not None:
            req = req or (key in parent_required)
        leaves.append({"path": tuple(path), "key": key, "spec": spec, "required": req})

    def walk(node, prefix, parent_required=None):
        if isinstance(node, dict):
            if prefix and looks_like_field_spec(node) and not any(
                    isinstance(node.get(k), (dict, list)) for k in ("fields", "properties")):
                add(prefix, node, required=bool(node.get("required")) if isinstance(node.get("required"), bool) else False,
                    parent_required=parent_required)
                return
            # wrapper: {"fields": ..., "required": [...]} / {"properties": ..., "required": [...]}
            handled_wrapper = False
            for wk in WRAPPER_KEYS:
                if wk in node and isinstance(node[wk], (dict, list)):
                    req = node.get("required") if isinstance(node.get("required"), list) else parent_required
                    walk(node[wk], prefix, req)
                    handled_wrapper = True
            if handled_wrapper:
                # any sibling descriptive keys are ignored (not fields)
                return
            # JSON-schema style {"type":"object","properties":{...}} handled above via properties key
            for k, v in node.items():
                if k in ("required", "description", "desc", "$schema", "title") and not isinstance(v, dict):
                    continue
                if k == "required" and isinstance(v, list):
                    continue
                walk(v, tuple(prefix) + (str(k),), parent_required)
        elif isinstance(node, list):
            if not node:
                if prefix:
                    add(prefix, node, parent_required=parent_required)
                return
            if all(isinstance(x, str) for x in node):
                for name in node:
                    add(tuple(prefix) + (name,), {"type": "any", "required": True},
                        required=True, parent_required=parent_required)
            else:
                for i, item in enumerate(node):
                    if isinstance(item, dict):
                        nm = item.get("name") or item.get("key") or item.get("field") or item.get("id")
                        if nm:
                            add(tuple(prefix) + (str(nm),), item,
                                required=bool(item.get("required", True)), parent_required=parent_required)
                        else:
                            walk(item, tuple(prefix) + (str(i),), parent_required)
                    elif isinstance(item, str):
                        add(tuple(prefix) + (item,), {"type": "any", "required": True}, required=True,
                            parent_required=parent_required)
                    else:
                        add(tuple(prefix) + (str(i),), item, parent_required=parent_required)
        elif isinstance(node, str):
            if prefix:
                add(prefix, {"description": node}, parent_required=parent_required)
            else:
                nonlocal prose
                prose = node

    if contract is None:
        return [], None
    if isinstance(contract, str):
        return [], contract
    walk(contract, ())
    # de-duplicate by path keeping first
    seen = set()
    out = []
    for lf in leaves:
        if lf["path"] in seen:
            continue
        seen.add(lf["path"])
        out.append(lf)
    return out, prose


def get_ptr(obj, path):
    cur = obj
    for p in path:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        elif isinstance(cur, list) and str(p).isdigit() and int(p) < len(cur):
            cur = cur[int(p)]
        else:
            return False, None
    return True, cur


def flatten_scalars(obj, prefix=()):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten_scalars(v, prefix + (str(k),)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten_scalars(v, prefix + (str(i),)))
    else:
        out[prefix] = obj
    return out


def spec_desc(spec):
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        parts = []
        for k in ("description", "desc", "title", "example", "format"):
            v = spec.get(k)
            if isinstance(v, str):
                parts.append(v)
        return " ".join(parts)
    if isinstance(spec, list):
        return " ".join(str(x) for x in spec if isinstance(x, str))
    return ""


def phi(x):
    try:
        return 0.5 * (1.0 + math.erf(float(x) / math.sqrt(2.0)))
    except Exception:
        return None


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and not (
        isinstance(v, float) and math.isnan(v))


def _analysis_list(summary):
    return summary.get("analyses", {}) or {}


def _aid_hint(path_low, summary):
    for aid in sorted(_analysis_list(summary).keys(), key=len, reverse=True):
        if re.search(r"(?<![a-z0-9])" + re.escape(aid.lower()) + r"(?![a-z0-9])", path_low):
            return aid
    return None


def _kind_hint(path_low, summary):
    hints = [("compare_groups", ("compare", "comparison", "difference", "group", "比较", "差异", "组间")),
             ("correlate", ("corr", "correlation", "相关")),
             ("regression", ("regress", "slope", "regression", "回归")),
             ("associate", ("chi", "assoc", "contingen", "列联", "卡方")),
             ("describe", ("describ", "summarystat", "描述"))]
    for kind, kws in hints:
        if any(kw in path_low for kw in kws):
            for aid, a in _analysis_list(summary).items():
                if a.get("kind") == kind:
                    return aid
    return None


def _ci_of(a, conf):
    kind = a.get("kind")
    e = a.get("effect") or {}
    level = a.get("confidence_level", conf)
    if kind == "compare_groups":
        if a.get("paired") or (e.get("mean_diff") is not None and e.get("eta2") is None and e.get("eta2_H") is None):
            return {"parameter": "mean_diff (group1 - group2)", "estimate": e.get("mean_diff"),
                    "low": e.get("mean_diff_ci_lo"), "high": e.get("mean_diff_ci_hi"), "level": level}
        if e.get("eta2") is not None:
            return {"parameter": "eta2", "estimate": e.get("eta2"), "low": e.get("eta2_ci_lo"),
                    "high": e.get("eta2_ci_hi"), "level": level}
        if e.get("eta2_H") is not None:
            return {"parameter": "eta2_H", "estimate": e.get("eta2_H"), "low": e.get("eta2_H_ci_lo"),
                    "high": e.get("eta2_H_ci_hi"), "level": level}
    if kind == "correlate":
        est = a.get("r", a.get("rho"))
        return {"parameter": "pearson_r" if a.get("method") == "pearson" else "spearman_rho",
                "estimate": est, "low": a.get("ci_lo"), "high": a.get("ci_hi"), "level": level}
    if kind == "regression":
        return {"parameter": "slope", "estimate": a.get("slope"), "low": a.get("slope_ci_lo"),
                "high": a.get("slope_ci_hi"), "level": level,
                "r2": a.get("R2"), "r2_low": a.get("R2_ci_lo"), "r2_high": a.get("R2_ci_hi")}
    if kind == "associate":
        return {"parameter": "cramers_v", "estimate": a.get("cramers_v"), "low": a.get("cramers_v_ci_lo"),
                "high": a.get("cramers_v_ci_hi"), "level": level}
    if kind == "describe":
        o = a.get("overall") or {}
        return {"mean": {"estimate": o.get("mean"), "low": o.get("mean_ci_lo"), "high": o.get("mean_ci_hi")},
                "median": {"estimate": o.get("median"), "low": o.get("median_ci_lo"),
                           "high": o.get("median_ci_hi")},
                "level": level}
    return None


def _n_of(a):
    kind = a.get("kind")
    if kind == "describe":
        o = a.get("overall")
        if a.get("groups"):
            return {"overall": (o or {}).get("n"), "by_group": {g: s.get("n") for g, s in a["groups"].items()}}
        return (o or {}).get("n")
    if kind == "compare_groups":
        if a.get("n_pairs") is not None:
            return a.get("n_pairs")
        if a.get("n_used"):
            return a.get("n_used")
        return a.get("n_per_group")
    return a.get("n")


def _effect_value(a, key):
    e = a.get("effect") or {}
    if key in e:
        return e.get(key), ("effect", key)
    if key in a:
        return a.get(key), (key,)
    return None, None


def _compact_analysis(a):
    out = {"kind": a.get("kind"), "status": a.get("status")}
    for k in ("var", "by_group", "group_col", "x", "y", "row_var", "col_var", "paired", "groups",
              "note", "decision", "test", "effect", "n_per_group", "n_used", "n_pairs",
              "posthoc_method", "posthoc", "sensitivity_outliers_excluded", "consistency"):
        if k in a:
            out[k] = a[k]
    return out


def _interp_str(it):
    parts = []
    for k, label in (("direction", "方向与估计"), ("magnitude", "大小"), ("uncertainty", "确定度"),
                     ("boundary", "边界")):
        if it.get(k):
            parts.append("%s：%s" % (label, it[k]))
    if it.get("caveats"):
        parts.append("注意事项：" + "；".join(it["caveats"]))
    if it.get("conclusion"):
        parts.append("结论：" + it["conclusion"])
    return " ".join(parts)


def resolve_concept(concept, summary, interp, path_low, conf):
    """Returns (value, ptr) — ptr is list-of-str path in summary, or None if derived/multi."""
    S = summary
    A = _analysis_list(S)
    I = (interp or {}).get("analyses", {})
    cl = S.get("confidence_level", conf)
    aid_hint = _aid_hint(path_low, S) or _kind_hint(path_low, S)

    def primary_a():
        if aid_hint and aid_hint in A:
            return aid_hint
        return next(iter(A.keys()), None)

    def scalar_or_map(getter, concept_key):
        vals = {}
        for aid, a in A.items():
            v, rel = getter(a)
            if v is not None:
                vals[aid] = (v, rel)
        if not vals:
            return None, None
        if aid_hint and aid_hint in vals:
            v, rel = vals[aid_hint]
            return v, ["analyses", aid_hint] + (list(rel) if rel else [])
        if len(vals) == 1:
            aid = next(iter(vals))
            v, rel = vals[aid]
            return v, ["analyses", aid] + (list(rel) if rel else [])
        return {k: v[0] for k, v in vals.items()}, None

    if concept == "case_id":
        return S.get("case_id"), ["case_id"]
    if concept == "status":
        return S.get("status"), ["status"]
    if concept == "status_reason":
        return S.get("status_reason"), ["status_reason"]
    if concept == "confidence_level":
        return cl, ["confidence_level"]
    if concept == "alpha":
        aid = primary_a()
        if aid:
            for k in ("alpha",):
                if A[aid].get(k) is not None:
                    return A[aid][k], ["analyses", aid, "alpha"]
        return [a.get("alpha") for a in A.values() if a.get("alpha") is not None][:1] or None, None
    if concept == "n":
        return scalar_or_map(lambda a: (_n_of(a), None) if _n_of(a) is not None else (None, None), "n")
    if concept in ("mean", "sd", "median", "q1", "q3", "iqr", "min", "max", "skew", "kurtosis"):
        def getter(a):
            if a.get("kind") != "describe":
                return None, None
            o = a.get("overall") or {}
            if concept in o:
                return o.get(concept), ("overall", concept)
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "range":
        def getter(a):
            if a.get("kind") != "describe":
                return None, None
            o = a.get("overall") or {}
            if o.get("min") is not None and o.get("max") is not None:
                return {"min": o.get("min"), "max": o.get("max"), "range": o.get("max") - o.get("min")}, None
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "winsorized_mean":
        def getter(a):
            o = a.get("overall") or {}
            if o.get("winsorized_mean_10") is not None:
                return o["winsorized_mean_10"], ("overall", "winsorized_mean_10")
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "missing":
        def getter(a):
            for rel in (("overall", "n_missing"), ("n_missing",)):
                ok, v = get_ptr(a, rel)
                if ok:
                    return v, rel
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "missing_rate":
        def getter(a):
            for rel in (("overall", "missing_rate"), ("missing_rate", ("overall", "n_missing"))):
                ok, v = get_ptr(a, rel)
                if ok:
                    return v, rel
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "outliers":
        def getter(a):
            e = a.get("effect") or {}
            if a.get("sensitivity_outliers_excluded"):
                return a["sensitivity_outliers_excluded"].get("n_outliers_excluded"), ("sensitivity_outliers_excluded", "n_outliers_excluded")
            o = a.get("overall") or {}
            if o.get("n_outlier_flagged") is not None:
                return o["n_outlier_flagged"], ("overall", "n_outlier_flagged")
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "outlier_sensitivity":
        return ({aid: a.get("sensitivity_outliers_excluded") for aid, a in A.items()
                 if a.get("sensitivity_outliers_excluded")} or None, None)
    if concept == "mean_ci":
        def getter(a):
            if a.get("kind") != "describe":
                return None, None
            o = a.get("overall") or {}
            if o.get("mean_ci_lo") is not None:
                return {"low": o.get("mean_ci_lo"), "high": o.get("mean_ci_hi"), "level": cl}, None
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "median_ci":
        def getter(a):
            if a.get("kind") != "describe":
                return None, None
            o = a.get("overall") or {}
            if o.get("median_ci_lo") is not None:
                return {"low": o.get("median_ci_lo"), "high": o.get("median_ci_hi"), "level": cl,
                        "method": "percentile bootstrap"}, None
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "p_value":
        def getter(a):
            t = a.get("test") or {}
            if t.get("p") is not None:
                return t.get("p"), ("test", "p")
            if a.get("p") is not None:
                return a.get("p"), ("p",)
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "statistic":
        def getter(a):
            t = a.get("test") or {}
            if t.get("stat") is not None:
                return t.get("stat"), ("test", "stat")
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "df":
        def getter(a):
            t = a.get("test") or {}
            if t.get("df") is not None:
                return t.get("df"), ("test", "df")
            if t.get("df_between") is not None:
                return {"between": t.get("df_between"), "within": t.get("df_within")}, ("test",)
            if t.get("df1") is not None:
                return {"df1": t.get("df1"), "df2": t.get("df2")}, ("test",)
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "method":
        def getter(a):
            d = a.get("decision") or {}
            if d.get("method"):
                return d.get("method"), ("decision", "method")
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "method_reason":
        def getter(a):
            d = a.get("decision") or {}
            if d.get("reason"):
                return d.get("reason"), ("decision", "reason")
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "assumptions":
        out = {}
        for aid, a in A.items():
            out[aid] = {"method_trail": a.get("method_trail"), "decision": a.get("decision")}
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], None
        return out, None
    if concept == "effect_size":
        out = {aid: a.get("effect") for aid, a in A.items() if a.get("effect") is not None}
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], ["analyses", aid, "effect"]
        return out or None, None
    if concept in ("cohens_d", "hedges_g", "dz", "rank_biserial", "hl_shift", "eta2", "omega2",
                   "eta2_h", "epsilon2", "cramers_v", "odds_ratio", "r", "rho", "r2", "slope", "intercept",
                   "mean_diff"):
        keymap = {"cohens_d": "cohens_d", "hedges_g": "hedges_g", "dz": "dz",
                  "rank_biserial": "rank_biserial", "hl_shift": "hl_shift", "eta2": "eta2",
                  "omega2": "omega2", "eta2_h": "eta2_H", "epsilon2": "epsilon2",
                  "cramers_v": "cramers_v", "odds_ratio": "odds_ratio", "r": "r", "rho": "rho",
                  "r2": "R2", "slope": "slope", "intercept": "intercept", "mean_diff": "mean_diff"}

        def getter(a):
            v, rel = _effect_value(a, keymap[concept])
            return v, rel
        return scalar_or_map(getter, concept)
    if concept in ("eta2_ci", "eta2_h_ci", "r2_ci", "slope_ci", "mean_diff_ci", "odds_ratio_ci"):
        m = {"eta2_ci": ("eta2", "eta2_ci_lo", "eta2_ci_hi"),
             "eta2_h_ci": ("eta2_H", "eta2_H_ci_lo", "eta2_H_ci_hi"),
             "r2_ci": ("R2", "R2_ci_lo", "R2_ci_hi"),
             "slope_ci": ("slope", "slope_ci_lo", "slope_ci_hi"),
             "mean_diff_ci": ("mean_diff", "mean_diff_ci_lo", "mean_diff_ci_hi"),
             "odds_ratio_ci": ("odds_ratio", "odds_ratio_ci_lo", "odds_ratio_ci_hi")}[concept]

        def getter(a):
            e = a.get("effect") or {}
            if e.get(m[0]) is not None and e.get(m[1]) is not None:
                return {"estimate": e.get(m[0]), "low": e.get(m[1]), "high": e.get(m[2]), "level": cl}, None
            if a.get(m[0]) is not None and a.get(m[1]) is not None:
                return {"estimate": a.get(m[0]), "low": a.get(m[1]), "high": a.get(m[2]), "level": cl}, None
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "confidence_interval":
        out = {}
        for aid, a in A.items():
            ci = _ci_of(a, conf)
            if ci:
                out[aid] = ci
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], None
        return out or None, None
    if concept in ("ci_low", "ci_high"):
        def getter(a):
            ci = _ci_of(a, conf)
            if not ci:
                return None, None
            if "low" in ci:
                return ci.get("low" if concept == "ci_low" else "high"), None
            if "mean" in ci:
                return ci["mean"].get("low" if concept == "ci_low" else "high"), None
            return None, None
        return scalar_or_map(getter, concept)
    if concept == "direction":
        out = {aid: a.get("direction") for aid, a in A.items() if a.get("direction")}
        if not out:
            out = {aid: (a.get("effect") or {}).get("direction") for aid, a in A.items()
                   if (a.get("effect") or {}).get("direction")}
        if not out:
            out = {aid: it.get("direction") for aid, it in I.items() if it.get("direction")}
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], None
        return out or None, None
    if concept == "magnitude":
        out = {aid: it.get("magnitude") for aid, it in I.items() if it.get("magnitude")}
        if len(out) <= 1:
            return (next(iter(out.values())) if out else None), None
        return out, None
    if concept == "interpretation":
        out = {}
        for aid, it in I.items():
            rec = {k: it.get(k) for k in ("direction", "magnitude", "uncertainty", "boundary", "caveats",
                                          "conclusion", "question", "status") if it.get(k) is not None}
            rec["text"] = _interp_str(it)
            out[aid] = rec
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], None
        if out:
            return out, None
        # fallback from summary if interpretation.json missing
        out = {}
        for aid, a in A.items():
            out[aid] = {"text": "%s: %s" % (a.get("kind"), a.get("status"))}
        return out or None, None
    if concept == "ci_meaning":
        return (interp or {}).get("ci_meaning"), None
    if concept == "descriptive_statistics":
        out = {aid: a for aid, a in A.items() if a.get("kind") == "describe"}
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], ["analyses", aid]
        return out or None, None
    if concept in ("inferential_statistics", "test_results", "group_comparison"):
        out = {aid: _compact_analysis(a) for aid, a in A.items() if a.get("kind") != "describe"}
        if concept == "group_comparison":
            out2 = {aid: _compact_analysis(a) for aid, a in A.items() if a.get("kind") == "compare_groups"}
            out = out2 or out
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], None
        return out or None, None
    if concept == "posthoc":
        out = {}
        for aid, a in A.items():
            if a.get("posthoc") is not None:
                out[aid] = {"method": a.get("posthoc_method"), "comparisons": a.get("posthoc")}
        if len(out) == 1:
            aid = next(iter(out))
            return out[aid], None
        return out or None, None
    if concept == "data_quality":
        return (S.get("materials") or None), ["materials"]
    if concept == "missing_values":
        return S.get("missing_pattern"), ["missing_pattern"]
    if concept == "duplicates":
        out = {}
        for mid, m in (S.get("materials") or {}).items():
            out[mid] = {"duplicates_dropped": m.get("duplicates_dropped"),
                        "duplicate_groups": m.get("duplicate_groups"),
                        "duplicate_group_sizes": m.get("duplicate_group_sizes"),
                        "dedup_keep": m.get("dedup_keep"), "dedup_reason": m.get("dedup_reason"),
                        "near_duplicates": m.get("near_duplicates")}
        return out or None, None
    if concept == "cleaning_rules":
        return {"missing": "缺失只标记不填补（MISS-1）",
                "coercion": "非数值内容按缺失标记并留痕（COERCE-1）",
                "outliers": "Tukey 1.5×IQR 且 3×MAD 仅标记不删除（OUTLIER-1）",
                "duplicates": "按计划键整行去重 keep first，逐行留痕（DEDUP-1）",
                "units": "按字典换算因子换算（UNIT-1）",
                "qc": "质控范围越界仅标记（QC-1）",
                "change_log": "change_log.csv",
                "data_quality": "data_quality.md"}, None
    if concept == "change_summary":
        return {"duplicates_dropped": {mid: m.get("duplicates_dropped") for mid, m in (S.get("materials") or {}).items()},
                "missing_pattern": S.get("missing_pattern"),
                "inputs_sha256": S.get("inputs_sha256"),
                "change_log_file": "change_log.csv"}, None
    if concept == "figures":
        return S.get("figures"), ["figures"]
    if concept == "sources":
        out = []
        for mid, m in (S.get("materials") or {}).items():
            out.append({"id": mid, "path": m.get("path"), "sha256": m.get("sha256"),
                        "rows_input": m.get("rows_input"), "rows_kept": m.get("rows_kept")})
        return out or None, None
    if concept == "warnings":
        return S.get("warnings"), ["warnings"]
    if concept == "human_review":
        return S.get("human_review"), ["human_review"]
    if concept == "uncertainty":
        items = []
        items.extend(S.get("human_review") or [])
        items.extend(S.get("warnings") or [])
        if (interp or {}).get("ci_meaning"):
            items.append((interp or {}).get("ci_meaning"))
        for aid, it in I.items():
            for c in it.get("caveats") or []:
                items.append("%s: %s" % (aid, c))
        return items, None
    if concept == "limitations":
        items = []
        for aid, it in I.items():
            if it.get("boundary"):
                items.append("%s: %s" % (aid, it["boundary"]))
        items.append("观察性数据不表示因果；结论限于数据覆盖范围；未覆盖实验设计、样本量估算与论文写作。")
        return items, None
    if concept == "artifacts":
        return S.get("_artifacts"), None
    if concept == "n_chain":
        return {aid: a.get("n_chain") for aid, a in A.items() if a.get("n_chain")}, None
    if concept == "units":
        out = {}
        for mid, m in (S.get("materials") or {}).items():
            out[mid] = {f: q.get("unit") for f, q in (m.get("columns") or {}).items()}
        return out or None, None
    if concept == "summary":
        out = {}
        for aid, a in A.items():
            out[aid] = _compact_analysis(a)
        return {"case_id": S.get("case_id"), "status": S.get("status"),
                "confidence_level": S.get("confidence_level"), "analyses": out}, None
    return None, None


def resolve_generic(key, summary, interp, conf, path_low):
    """Fallback: search flattened summary keys for the same normalized leaf key."""
    kn = norm(key)
    if not kn:
        return None, None
    flat = flatten_scalars(summary)
    matches = [(ptr, v) for ptr, v in flat.items() if ptr and norm(ptr[-1]) == kn]
    if not matches:
        # try substring match on leaf keys (len >= 4)
        if len(kn) >= 4:
            matches = [(ptr, v) for ptr, v in flat.items() if ptr and kn in norm(ptr[-1])]
    if not matches:
        return None, None
    aid = _aid_hint(path_low, summary)
    if aid:
        scoped = [(ptr, v) for ptr, v in matches if len(ptr) > 1 and ptr[1] == aid]
        if scoped:
            matches = scoped
    # prefer scalar non-None
    scal = [(p, v) for p, v in matches if v is not None]
    if not scal:
        return None, None
    if len({json.dumps(v, ensure_ascii=False, sort_keys=True, default=str) for _, v in scal}) == 1:
        return scal[0][1], list(scal[0][0])
    if len(scal) == 1:
        return scal[0][1], list(scal[0][0])
    return None, None


def build_artifacts(out_dir, summary):
    art = {}
    names = ["analysis_summary.json", "report.md", "data_quality.md", "cleaned_data.csv",
             "change_log.csv", "interpretation.json", "interpretation_draft.md"]
    for n in names:
        p = os.path.join(out_dir, n)
        if os.path.exists(p):
            art[n] = p
    figs = []
    for f in summary.get("figures") or []:
        if isinstance(f, dict) and f.get("path") and os.path.exists(f["path"]):
            figs.append(f["path"])
    if figs:
        art["figures"] = figs
    return art


def set_path(d, path, value):
    cur = d
    for i, p in enumerate(path[:-1]):
        nxt = path[i + 1]
        if p not in cur or not isinstance(cur[p], dict):
            cur[p] = {}
        cur = cur[p]
    cur[path[-1]] = value


def main():
    ap = argparse.ArgumentParser(description="自动回填 output_contract 生成 result.json")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out-dir", default="/app/output")
    ap.add_argument("--summary", default=None)
    ap.add_argument("--interp", default=None)
    ap.add_argument("--result", default=None)
    ap.add_argument("--contract-json", default=None, help="可选：output_contract 单独存放的 JSON 文件")
    ap.add_argument("--analysis", default=None, help="可选：多分析时优先用于无路径线索字段的分析 id")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    out_dir = args.out_dir
    summary_path = args.summary or os.path.join(out_dir, "analysis_summary.json")
    interp_path = args.interp or os.path.join(out_dir, "interpretation.json")
    result_path = args.result or os.path.join(out_dir, "result.json")

    if not os.path.exists(summary_path):
        print("FINALIZE_ERROR: analysis_summary.json not found: %s" % summary_path, file=sys.stderr)
        return 2
    with open(summary_path, encoding="utf-8") as fh:
        summary = json.load(fh)
    interp = {}
    if os.path.exists(interp_path):
        try:
            with open(interp_path, encoding="utf-8") as fh:
                interp = json.load(fh)
        except Exception:
            interp = {}

    case = {}
    contract = None
    if args.case and os.path.exists(args.case):
        with open(args.case, encoding="utf-8") as fh:
            case = json.load(fh)
        contract = extract_contract(case)
    if args.contract_json and os.path.exists(args.contract_json):
        with open(args.contract_json, encoding="utf-8") as fh:
            contract = json.load(fh)
    leaves, prose = flatten_contract(contract)
    conf = summary.get("confidence_level", 0.95)
    summary["_artifacts"] = build_artifacts(out_dir, summary)

    result = {}
    unmatched = []
    sources = {}
    matched = 0
    notes = {}
    aid_override = args.analysis
    for lf in leaves:
        path = lf["path"]
        key = lf["key"]
        desc = spec_desc(lf["spec"])
        path_low = ".".join(path).lower()
        if aid_override:
            path_low = aid_override.lower() + "." + path_low
        concept = concept_for_text(key, desc)
        val, ptr, scope = None, None, None
        if concept:
            val, ptr = resolve_concept(concept, summary, interp, path_low, conf)
            scope = "summary"
            if concept in ("interpretation", "ci_meaning", "direction", "magnitude") and ptr and ptr[0] == "_interp":
                scope = "interp"
                ptr = ["analyses"] + ptr[1:]
        if val is None:
            val, ptr = resolve_generic(key, summary, interp, conf, path_low)
            scope = "summary" if ptr else None
            if val is not None:
                concept = concept or ("generic:" + norm(key))
        if val is None or (isinstance(val, str) and val.strip().lower() in ("", "nan", "none")):
            ph = (PLACEHOLDER_PREFIX + " 字段 '%s' 未自动匹配；请依据 analysis_summary.json / "
                  "interpretation.json 补填后运行 validate.py" % ".".join(path))
            set_path(result, path, ph)
            unmatched.append(".".join(path))
            notes[".".join(path)] = {"matched": False, "concept": concept}
            continue
        set_path(result, path, val)
        matched += 1
        entry = {"matched": True, "concept": concept}
        if ptr:
            entry["scope"] = scope or "summary"
            entry["path"] = [str(p) for p in ptr]
        notes[".".join(path)] = entry
        if ptr:
            sources[".".join(path)] = {"scope": scope or "summary", "path": [str(p) for p in ptr]}

    # ---- honest standard fields ----
    materials = summary.get("materials") or {}
    src_list = []
    for mid, m in materials.items():
        src_list.append({"id": mid, "path": m.get("path"), "sha256": m.get("sha256"),
                         "rows_input": m.get("rows_input"), "rows_kept": m.get("rows_kept"),
                         "duplicates_dropped": m.get("duplicates_dropped")})
    ci_meaning = (interp or {}).get("ci_meaning") or (
        "%g%% CI 是总体参数的区间估计（重复抽样下约 %g%% 的区间覆盖真值），不是个体取值范围。"
        % (100 * float(conf), 100 * float(conf)))
    uncertainties = []
    uncertainties.extend(summary.get("human_review") or [])
    uncertainties.extend(summary.get("warnings") or [])
    uncertainties.append(ci_meaning)
    for aid, it in ((interp or {}).get("analyses") or {}).items():
        for c in it.get("caveats") or []:
            uncertainties.append("%s: %s" % (aid, c))
    limitations = []
    for aid, it in ((interp or {}).get("analyses") or {}).items():
        if it.get("boundary"):
            limitations.append("%s: %s" % (aid, it["boundary"]))
    limitations.append("观察性数据不表示因果；结论限于数据覆盖范围；本 Skill 不覆盖实验设计、样本量估算与论文写作。")
    interp_out = {}
    for aid, it in ((interp or {}).get("analyses") or {}).items():
        rec = {k: it.get(k) for k in ("kind", "question", "status", "direction", "magnitude",
                                      "uncertainty", "boundary", "caveats", "conclusion") if it.get(k) is not None}
        rec["text"] = _interp_str(it)
        interp_out[aid] = rec

    std = {
        "case_id": summary.get("case_id") or case.get("case_id") or case.get("id"),
        "status": summary.get("status"),
        "status_reason": summary.get("status_reason") or "",
        "confidence_level": conf,
        "sources": src_list,
        "uncertainty": uncertainties,
        "limitations": limitations,
        "change_summary": {
            "duplicates_dropped": {mid: m.get("duplicates_dropped") for mid, m in materials.items()},
            "missing_pattern": summary.get("missing_pattern"),
            "inputs_sha256": summary.get("inputs_sha256"),
            "change_log": os.path.join(out_dir, "change_log.csv"),
            "data_quality": os.path.join(out_dir, "data_quality.md"),
            "rules": "MISS-1 缺失只标记不填补；COERCE-1 非数值按缺失留痕；OUTLIER-1 仅标记不删除；"
                     "DEDUP-1 整行/主键去重留痕；UNIT-1 按字典换算；QC-1 质控越界仅标记",
        },
        "human_review": summary.get("human_review") or [],
        "interpretations": interp_out,
        "artifacts": summary.get("_artifacts"),
        "clarify_questions": case.get("clarify_questions") if isinstance(case.get("clarify_questions"), list) else None,
    }
    # don't add None-valued helpful fields
    for k, v in std.items():
        if v is None:
            continue
        # only fill if absent or placeholder; never clobber a contract-matched value unless same concept field
        if k not in result or (isinstance(result.get(k), str) and result[k].startswith(PLACEHOLDER_PREFIX)):
            result[k] = v
        elif k == "case_id" and not result.get(k):
            result[k] = v

    # contract prose/string fallback
    if contract is None:
        result["contract_note"] = ("case.json 中未发现结构化 output_contract；result.json 已按通用字段输出，"
                                    "请对照 /input/case.json 与 task.md 检查是否需要补充字段。")
    elif prose:
        result["contract_note"] = "output_contract（原文）：" + prose
    meta = {
        "generator": "finalize.py (research-stats-analysis v2)",
        "contract_source": "case.json" if (contract is not None and not args.contract_json) else
                           ("contract-json" if args.contract_json else "none"),
        "total_contract_fields": len(leaves),
        "matched_contract_fields": matched,
        "unmatched_contract_fields": unmatched,
        "field_notes": notes,
    }
    result["_meta"] = meta
    result["_unmatched_contract_keys"] = unmatched

    os.makedirs(os.path.dirname(os.path.abspath(result_path)), exist_ok=True)
    with open(result_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    if not args.quiet:
        print("FINALIZE_OK result=%s matched=%d/%d unmatched=%d"
              % (result_path, matched, len(leaves), len(unmatched)))
        if unmatched:
            print("UNMATCHED: " + ", ".join(unmatched))
        if contract is None and not prose:
            print("NOTE: case.json 未提供结构化 output_contract；请确认是否需要手动补充字段。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
