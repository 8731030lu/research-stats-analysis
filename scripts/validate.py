#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate.py — 提交前硬门槛：result.json 合同覆盖 + 诚实字段 + 数字对账 + 解释文本 lint

用法:
  python validate.py --case /input/case.json --out-dir /app/output
  python validate.py --case case.json --result out/result.json --out-dir out --json-out out/validation.json

检查项（任何 [FAIL] 都会让退出码为 1）:
  FILES      result.json 可解析；关键产物存在（analysis_summary.json / report.md / data_quality.md /
             cleaned_data.csv / change_log.csv；summary 有图时 figures/*.png）
  CASE_ID    result.case_id == case.case_id == summary.case_id
  CONTRACT   case.json 的 output_contract 每个字段在 result.json 中存在、非空、非 TODO 占位
  PLACEHOLDER 所有字符串叶子不得残留 TODO/TBD/待填/FIXME 等占位
  HONEST     status/status_reason/sources/uncertainty/change_summary/human_review/limitations 齐全且类型正确
  SOURCES    result._meta.field_notes 中带指针的字段与 analysis_summary.json / interpretation.json 逐一相等
             （数字容差 1e-9），防止手改数字造成前后矛盾
  CONSISTENCY 各分析 CI 与 p 一致性检查不为 False；CI 上下界有序
  LINT       result.json / report.md / interpretation_draft.md / interpretation.json 无禁用表述
"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

import finalize as FZ
import lint_text as LT


def _walk_strings(obj, prefix=""):
    if isinstance(obj, str):
        yield prefix, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, (prefix + "." + str(k)).lstrip("."))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, "%s[%d]" % (prefix, i))


def _close(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if math.isnan(a) and math.isnan(b):
            return True
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return set(a.keys()) == set(b.keys()) and all(_close(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b))
    return a == b


def _type_ok(spec, value):
    """Returns (ok, expected_type, warn_only)."""
    if not isinstance(spec, dict):
        return True, None, False
    t = spec.get("type")
    if t is None and isinstance(spec.get("format"), str):
        fmt = spec["format"].lower()
        if "float" in fmt or "double" in fmt or "decimal" in fmt:
            t = "number"
        elif "int" in fmt:
            t = "integer"
    if isinstance(t, list):
        t = next((x for x in t if isinstance(x, str) and x != "null"), None)
    if not isinstance(t, str):
        return True, None, False
    tl = t.lower()
    if tl in ("number", "float", "double", "decimal"):
        return isinstance(value, (int, float)) and not isinstance(value, bool), t, False
    if tl in ("integer", "int", "long"):
        return isinstance(value, int) and not isinstance(value, bool), t, False
    if tl in ("boolean", "bool"):
        return isinstance(value, bool), t, False
    if tl == "string":
        return isinstance(value, str), t, True
    if tl in ("array", "list"):
        return isinstance(value, list), t, True
    if tl == "object":
        return isinstance(value, dict), t, True
    return True, t, False


def main():
    ap = argparse.ArgumentParser(description="result.json 提交前校验")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out-dir", default="/app/output")
    ap.add_argument("--result", default=None)
    ap.add_argument("--summary", default=None)
    ap.add_argument("--interp", default=None)
    ap.add_argument("--contract-json", default=None)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--strict-lint", action="store_true", default=True)
    args = ap.parse_args()

    out_dir = args.out_dir
    result_path = args.result or os.path.join(out_dir, "result.json")
    summary_path = args.summary or os.path.join(out_dir, "analysis_summary.json")
    interp_path = args.interp or os.path.join(out_dir, "interpretation.json")

    fails, warns, passes, skips = [], [], [], []

    def ok(name, detail=""):
        passes.append((name, detail))

    def fail(name, detail=""):
        fails.append((name, detail))

    def warn(name, detail=""):
        warns.append((name, detail))

    def skip(name, detail=""):
        skips.append((name, detail))

    result = None
    if not os.path.exists(result_path):
        fail("FILES", "result.json 不存在: %s（先运行 analyze.py 再运行 finalize.py）" % result_path)
    else:
        try:
            with open(result_path, encoding="utf-8") as fh:
                result = json.load(fh)
            if not isinstance(result, dict):
                fail("FILES", "result.json 顶层不是 JSON 对象")
                result = None
            else:
                ok("FILES", "result.json 可解析")
        except Exception as e:
            fail("FILES", "result.json 解析失败: %s" % e)

    summary = None
    if os.path.exists(summary_path):
        try:
            with open(summary_path, encoding="utf-8") as fh:
                summary = json.load(fh)
            ok("FILES", "analysis_summary.json 可解析")
        except Exception as e:
            fail("FILES", "analysis_summary.json 解析失败: %s" % e)
    else:
        fail("FILES", "analysis_summary.json 不存在: %s" % summary_path)

    interp = None
    if os.path.exists(interp_path):
        try:
            with open(interp_path, encoding="utf-8") as fh:
                interp = json.load(fh)
        except Exception as e:
            warn("FILES", "interpretation.json 解析失败: %s" % e)
    else:
        warn("FILES", "interpretation.json 不存在（v2 analyze.py 会生成；旧版本请重跑 analyze.py）")

    if summary:
        for n in ("report.md", "data_quality.md", "cleaned_data.csv", "change_log.csv"):
            p = os.path.join(out_dir, n)
            if os.path.exists(p) and os.path.getsize(p) > 0:
                ok("FILES", "%s 存在 (%d bytes)" % (n, os.path.getsize(p)))
            else:
                fail("FILES", "缺少或为空: %s" % p)
        for f in summary.get("figures") or []:
            if f.get("status") == "ok" and f.get("path"):
                if os.path.exists(f["path"]) and os.path.getsize(f["path"]) > 0:
                    ok("FILES", "figure %s 存在" % os.path.basename(f["path"]))
                else:
                    fail("FILES", "figure 声明为 ok 但文件不存在: %s" % f["path"])

    case = {}
    if os.path.exists(args.case):
        try:
            with open(args.case, encoding="utf-8") as fh:
                case = json.load(fh)
        except Exception as e:
            fail("FILES", "case.json 解析失败: %s" % e)
    else:
        warn("FILES", "case.json 不存在: %s（跳过合同检查）" % args.case)
    contract = FZ.extract_contract(case) if case else None
    if args.contract_json and os.path.exists(args.contract_json):
        with open(args.contract_json, encoding="utf-8") as fh:
            contract = json.load(fh)

    if result is not None:
        # CASE_ID
        cid_case = case.get("case_id") or case.get("id") if isinstance(case, dict) else None
        cid_sum = summary.get("case_id") if isinstance(summary, dict) else None
        cid_res = result.get("case_id")
        if cid_res and cid_case and cid_res != cid_case:
            fail("CASE_ID", "result.case_id=%r 与 case.case_id=%r 不一致" % (cid_res, cid_case))
        elif cid_sum and cid_res and cid_sum != cid_res:
            fail("CASE_ID", "result.case_id=%r 与 summary.case_id=%r 不一致" % (cid_res, cid_sum))
        elif not cid_res:
            fail("CASE_ID", "result.json 缺少 case_id")
        else:
            ok("CASE_ID", "case_id=%s" % cid_res)

        # PLACEHOLDER
        bad_ph = []
        for ptr, s in _walk_strings(result):
            su = s.strip().upper()
            if su.startswith("TODO") or su.startswith("TBD") or "TODO_REVIEW" in su or \
                    su.startswith("FIXME") or su.startswith("PLACEHOLDER") or "待填" in s:
                bad_ph.append(ptr)
        if bad_ph:
            fail("PLACEHOLDER", "存在未补填占位符: %s" % ", ".join(bad_ph[:20]))
        else:
            ok("PLACEHOLDER", "无 TODO/TBD/待填 占位符")

        # CONTRACT
        leaves, prose = FZ.flatten_contract(contract)
        if not leaves:
            skip("CONTRACT", "case.json 无结构化 output_contract；请人工对照任务书确认字段完备"
                 + ("（合同原文长度 %d 字符）" % len(prose) if prose else ""))
        else:
            missing, placeholder, empty, type_warn = [], [], [], []
            for lf in leaves:
                path = lf["path"]
                found, val = FZ.get_ptr(result, path)
                pstr = ".".join(path)
                if not found:
                    missing.append(pstr)
                    continue
                if isinstance(val, str) and (val.strip() == "" or val.strip().startswith("TODO")):
                    placeholder.append(pstr)
                    continue
                if val is None:
                    empty.append(pstr)
                    continue
                tok, exp, warn_only = _type_ok(lf["spec"], val)
                if not tok:
                    (type_warn if warn_only else missing).append(
                        "%s（期望 %s，实际 %s）" % (pstr, exp, type(val).__name__))
            if missing or placeholder or empty:
                detail = []
                if missing:
                    detail.append("缺失/不合类型: " + ", ".join(missing[:20]))
                if placeholder:
                    detail.append("占位未填: " + ", ".join(placeholder[:20]))
                if empty:
                    detail.append("空值: " + ", ".join(empty[:20]))
                fail("CONTRACT", "output_contract 未全部满足（%d/%d）: %s"
                     % (len(leaves) - len(missing) - len(placeholder) - len(empty), len(leaves), "；".join(detail)))
            else:
                ok("CONTRACT", "output_contract 全部 %d 个字段存在且非空" % len(leaves))
            if type_warn:
                warn("CONTRACT_TYPE", "类型提示不完全匹配（可人工确认）: " + ", ".join(type_warn[:10]))
            unm = result.get("_unmatched_contract_keys") or []
            if unm:
                fail("CONTRACT", "finalize 尚未匹配的合同字段: " + ", ".join(unm))
            # explicit case_id coverage
            if any(lf["key"].lower() in ("case_id", "caseid", "案例编号") for lf in leaves):
                ok("CONTRACT", "合同显式包含 case_id 且已回填")

        # HONEST fields
        st = result.get("status")
        if st not in ("success", "partial", "failed"):
            fail("HONEST", "status 必须为 success/partial/failed，实际 %r" % st)
        else:
            ok("HONEST", "status=%s" % st)
        sr = result.get("status_reason")
        if not (isinstance(sr, str) and sr.strip()):
            fail("HONEST", "status_reason 为空")
        else:
            ok("HONEST", "status_reason 非空")
        for key, typ in (("sources", list), ("uncertainty", list), ("limitations", list),
                         ("human_review", list), ("change_summary", dict)):
            v = result.get(key)
            if not isinstance(v, typ):
                fail("HONEST", "%s 缺失或类型错误（应为 %s）" % (key, typ.__name__))
            elif key in ("sources", "uncertainty", "limitations") and len(v) == 0:
                fail("HONEST", "%s 为空（必须交代来源/不确定性/边界）" % key)
            else:
                ok("HONEST", "%s 存在" % key)
        if summary is not None:
            if st and summary.get("status") != st:
                fail("HONEST", "result.status=%s 与 summary.status=%s 不一致" % (st, summary.get("status")))
            if summary.get("status") == "success" and st != "success":
                warn("HONEST", "summary.status=success 而 result.status=%s" % st)

        # SOURCES reconcile
        notes = ((result.get("_meta") or {}).get("field_notes") or {})
        ptr_notes = {k: v for k, v in notes.items() if isinstance(v, dict) and v.get("matched") and v.get("path")}
        mismatches = []
        for fpath, info in ptr_notes.items():
            scope = info.get("scope", "summary")
            src_obj = interp if scope == "interp" else summary
            if src_obj is None:
                continue
            found, sv = FZ.get_ptr(src_obj, info["path"])
            if not found:
                mismatches.append("%s: 源指针 %s 在 %s 中不存在" % (fpath, ".".join(info["path"]), scope))
                continue
            # navigate result by dotted path (dict keys only; list indices unsupported here)
            cur = result
            okwalk = True
            for part in fpath.split("."):
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    okwalk = False
                    break
            if not okwalk:
                mismatches.append("%s: result 中找不到对应路径" % fpath)
                continue
            if not _close(cur, sv):
                mismatches.append("%s: result=%r ≠ 源=%r" % (fpath, cur, sv))
        if mismatches:
            fail("SOURCES", "数字/字段与脚本输出不一致（可能被手改）: " + "；".join(mismatches[:10]))
        elif ptr_notes:
            ok("SOURCES", "%d 个带指针字段与 summary/interpretation 逐一核对相等" % len(ptr_notes))
        else:
            skip("SOURCES", "无带源指针字段（finalize 未匹配或旧版 result.json）")

        # CONSISTENCY
        if summary:
            bad = []
            for aid, a in (summary.get("analyses") or {}).items():
                c = a.get("consistency") or {}
                if c.get("ci_excludes_zero_iff_p_lt_alpha") is False:
                    bad.append("%s: CI 与 p 方向不一致" % aid)
                e = a.get("effect") or {}
                pairs = [("mean_diff_ci_lo", "mean_diff_ci_hi"), ("cohens_d_ci_lo", "cohens_d_ci_hi"),
                         ("hedges_g_ci_lo", "hedges_g_ci_hi"), ("dz_ci_lo", "dz_ci_hi"),
                         ("rank_biserial_ci_lo", "rank_biserial_ci_hi"), ("hl_ci_lo", "hl_ci_hi"),
                         ("eta2_ci_lo", "eta2_ci_hi"), ("eta2_H_ci_lo", "eta2_H_ci_hi"),
                         ("matched_rank_biserial_ci_lo", "matched_rank_biserial_ci_hi")]
                for lo, hi in pairs:
                    if e.get(lo) is not None and e.get(hi) is not None and e[lo] > e[hi]:
                        bad.append("%s: %s > %s" % (aid, lo, hi))
                for lo, hi in (("ci_lo", "ci_hi"), ("slope_ci_lo", "slope_ci_hi"),
                               ("R2_ci_lo", "R2_ci_hi"), ("odds_ratio_ci_lo", "odds_ratio_ci_hi"),
                               ("cramers_v_ci_lo", "cramers_v_ci_hi")):
                    if a.get(lo) is not None and a.get(hi) is not None and a[lo] > a[hi]:
                        bad.append("%s: %s > %s" % (aid, lo, hi))
                sens = a.get("sensitivity_outliers_excluded")
                if sens:
                    pm = (a.get("test") or {}).get("p", a.get("p"))
                    ps = (sens.get("test") or {}).get("p")
                    alpha = a.get("alpha") or (1 - float(summary.get("confidence_level", 0.95)))
                    if pm is not None and ps is not None and (pm < alpha) != (ps < alpha):
                        warn("CONSISTENCY", "%s: 剔除异常后显著性结论翻转（主 %s vs 敏感性 %s），已在 human_review 注明"
                             % (aid, ("%.3g" % pm), ("%.3g" % ps)))
            if bad:
                fail("CONSISTENCY", "；".join(bad[:10]))
            else:
                ok("CONSISTENCY", "全部效应量 CI 上下界有序且 CI–p 方向一致")

        # LINT
        lint_targets = [result_path]
        for n in ("report.md", "interpretation_draft.md", "interpretation.json"):
            p = os.path.join(out_dir, n)
            if os.path.exists(p):
                lint_targets.append(p)
        hits = []
        for p in lint_targets:
            hits.extend(LT.lint_file(p))
        if hits:
            fail("LINT", "%d 处禁用/高风险表述（例：%s @ %s）"
                 % (len(hits), hits[0]["match"], hits[0]["source"]))
        else:
            ok("LINT", "解释文本无禁用表述（扫描 %d 个文件）" % len(lint_targets))

    # ---- report ----
    for name, detail in passes:
        print("[PASS] %-13s %s" % (name, detail))
    for name, detail in warns:
        print("[WARN] %-13s %s" % (name, detail))
    for name, detail in skips:
        print("[SKIP] %-13s %s" % (name, detail))
    for name, detail in fails:
        print("[FAIL] %-13s %s" % (name, detail))
    n_fail, n_warn = len(fails), len(warns)
    print("VALIDATION_%s checks_passed=%d warnings=%d failures=%d"
          % ("OK" if n_fail == 0 else "FAILED", len(passes), n_warn, n_fail))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump({"ok": n_fail == 0, "passed": passes, "warnings": warns, "skipped": skips,
                       "failures": fails}, fh, ensure_ascii=False, indent=2)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
