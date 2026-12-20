#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 12+ 类统计分支黄金测试 + 确定性复跑 + 解释 lint + output_contract 回填闭环

用法:
  python selftest.py                    # 运行全部自测（临时目录，不触碰 /app/output）
  python selftest.py --emit-goldens     # 重写 goldens/reference_values.json（独立参考值）
  python selftest.py --keep             # 保留临时目录便于排查
  python selftest.py --workdir DIR      # 指定工作目录

只依赖本目录脚本与 numpy/scipy（matplotlib 可选，用于图形产物存在性检查）。
退出码: 0 全部通过；1 有失败。
"""
import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

try:
    from scipy import stats as st
except Exception:
    st = None

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True


# ---------------------------------------------------------------------------
# harness helpers
# ---------------------------------------------------------------------------
class Harness:
    def __init__(self):
        self.rows = []
        self.refs = {}

    def check(self, name, cond, detail=""):
        self.rows.append((name, bool(cond), "" if detail == "" else str(detail)))
        return bool(cond)

    def num(self, name, ref, pipe, tol=1e-9, record=True):
        if ref is None or pipe is None:
            ok = ref is None and pipe is None
            diff = None
        else:
            try:
                diff = abs(float(ref) - float(pipe))
                ok = diff <= tol * max(1.0, abs(float(ref)), abs(float(pipe)))
            except Exception:
                ok = False
                diff = None
        detail = "ref=%r pipeline=%r diff=%s" % (ref, pipe, ("%.3g" % diff) if diff is not None else "NA")
        self.check(name, ok, detail)
        if record and ref is not None:
            self.refs[name] = {"reference": float(ref), "pipeline": float(pipe) if pipe is not None else None}
        return ok

    def report(self):
        n_fail = sum(1 for _, ok, _ in self.rows if not ok)
        for name, ok, detail in self.rows:
            line = "[%s] %s" % ("OK" if ok else "FAIL", name)
            if (not ok) and detail:
                line += " — " + detail
            print(line)
        print("SELFTEST_%s checks=%d failed=%d" % ("OK" if n_fail == 0 else "FAILED", len(self.rows), n_fail))
        return n_fail == 0


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for r in rows:
            w.writerow(r)


def run_py(script, args, timeout=600):
    cmd = [sys.executable, os.path.join(HERE, script)] + [str(a) for a in args]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, env=env)
    return p.returncode, p.stdout or "", p.stderr or ""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def col(raw, typ="numeric", unit=None, percent=False, convert=None, qc=None, markers=None):
    return {"raw": raw, "field": raw, "type": typ, "unit": unit, "unit_note": None,
            "convert_factor": convert, "convert_to_unit": ("kg" if convert else None),
            "percent": percent, "qc_range": qc if qc else [None, None],
            "qc_note": "质控范围" if qc else None, "missing_markers": markers or []}


def mspec(mid, fname, cols, dedup_keys=None, keep="first", reason="完全相同的行视为重复录入，保留第一条"):
    return {"id": mid, "path": fname, "kind": "csv", "encoding_hint": None, "sep_hint": None,
            "header_row": 0, "columns": cols,
            "dedup": {"keys": dedup_keys, "keep": keep, "reason": reason},
            "drop_columns": []}


def gen_datasets(d):
    rng = np.random.default_rng(20241216)
    data = {}
    paths = {}

    def save(name, header, rows):
        p = os.path.join(d, name + ".csv")
        write_csv(p, header, rows)
        paths[name] = p

    # 1 student
    a = np.round(rng.normal(10.0, 1.0, 40), 6)
    b = np.round(rng.normal(10.5, 1.0, 40), 6)
    save("student", ["grp", "val"], [["A", v] for v in a] + [["B", v] for v in b])
    data["student"] = (a, b)
    # 2 welch
    a = np.round(rng.normal(0.0, 1.0, 60), 6)
    b = np.round(rng.normal(0.6, 3.0, 60), 6)
    save("welch", ["grp", "val"], [["A", v] for v in a] + [["B", v] for v in b])
    data["welch"] = (a, b)
    # 3 mann-whitney (skewed small)
    a = np.round(rng.exponential(1.0, 12), 6)
    b = np.round(rng.exponential(1.0, 12) + 0.5, 6)
    save("mwu", ["grp", "val"], [["A", v] for v in a] + [["B", v] for v in b])
    data["mwu"] = (a, b)
    # 4 anova
    g1 = np.round(rng.normal(0.0, 1.0, 25), 6)
    g2 = np.round(rng.normal(1.0, 1.0, 25), 6)
    g3 = np.round(rng.normal(2.0, 1.0, 25), 6)
    save("anova", ["grp", "val"], [["g1", v] for v in g1] + [["g2", v] for v in g2] + [["g3", v] for v in g3])
    data["anova"] = (g1, g2, g3)
    # 5 welch anova
    g1 = np.round(rng.normal(0.0, 1.0, 30), 6)
    g2 = np.round(rng.normal(0.5, 2.0, 30), 6)
    g3 = np.round(rng.normal(1.0, 4.0, 30), 6)
    save("welch_anova", ["grp", "val"], [["g1", v] for v in g1] + [["g2", v] for v in g2] + [["g3", v] for v in g3])
    data["welch_anova"] = (g1, g2, g3)
    # 6 kruskal-wallis
    g1 = np.round(rng.exponential(1.0, 15), 6)
    g2 = np.round(rng.exponential(1.0, 15) + 0.5, 6)
    g3 = np.round(rng.exponential(1.0, 15) + 1.0, 6)
    save("kw", ["grp", "val"], [["g1", v] for v in g1] + [["g2", v] for v in g2] + [["g3", v] for v in g3])
    data["kw"] = (g1, g2, g3)
    # 7 paired t
    pre, post, rows = [], [], []
    for i in range(1, 25):
        x = round(float(rng.normal(50.0, 5.0)), 6)
        y = round(x + 1.2 + float(rng.normal(0.0, 1.5)), 6)
        pre.append(x)
        post.append(y)
        rows += [[i, "pre", x], [i, "post", y]]
    save("paired", ["subject", "period", "value"], rows)
    data["paired"] = (np.asarray(pre), np.asarray(post))
    # 8 paired wilcoxon (skewed diffs)
    pre, post, rows = [], [], []
    for i in range(1, 21):
        x = round(float(rng.normal(10.0, 1.0)), 6)
        y = round(x - 2.0 + float(rng.exponential(1.2)), 6)
        pre.append(x)
        post.append(y)
        rows += [[i, "pre", x], [i, "post", y]]
    save("paired_w", ["subject", "period", "value"], rows)
    data["paired_w"] = (np.asarray(pre), np.asarray(post))
    # 9 pearson
    x = np.round(rng.normal(0.0, 1.0, 60), 6)
    y = np.round(0.6 * x + rng.normal(0.0, 0.8, 60), 6)
    save("corr", ["x", "y"], list(zip(x.tolist(), y.tolist())))
    data["corr"] = (x, y)
    # 10 spearman
    x = np.round(rng.normal(0.0, 1.0, 70), 6)
    y = np.round(np.exp(0.8 * x) + rng.normal(0.0, 0.25, 70), 6)
    save("corr_s", ["x", "y"], list(zip(x.tolist(), y.tolist())))
    data["corr_s"] = (x, y)
    # 11 regression
    x = np.round(rng.normal(5.0, 2.0, 80), 6)
    y = np.round(2.0 + 1.5 * x + rng.normal(0.0, 2.0, 80), 6)
    save("reg", ["x", "y"], list(zip(x.tolist(), y.tolist())))
    data["reg"] = (x, y)
    # 12 assoc 2x2 (small expected -> Fisher)
    rows = [["treat", "yes"]] + [["treat", "no"]] * 9 + [["ctrl", "yes"]] * 8 + [["ctrl", "no"]] * 2
    save("assoc2", ["grp", "outcome"], rows)
    data["assoc2"] = np.array([[1, 9], [8, 2]], int)
    # 13 assoc 3x3
    counts = np.array([[10, 5, 15], [20, 10, 10], [5, 25, 10]], int)
    rows = []
    for i, rv in enumerate(["A1", "A2", "A3"]):
        for j, cv in enumerate(["B1", "B2", "B3"]):
            rows += [[rv, cv]] * int(counts[i, j])
    save("assoc3", ["rowv", "colv"], rows)
    data["assoc3"] = counts
    # 14 describe (cleaning showcase)
    rows = []
    dates = ["2025-01-%02d" % (i + 1) for i in range(30)]
    cats = ["C1", "C2", "C3"]
    for i in range(30):
        grp = "G1" if i < 15 else "G2"
        v = round(float(rng.normal(10.0, 2.0)), 6)
        if i in (3, 17):
            vs = ""
        elif i == 25:
            vs = "NA"
        elif i == 21:
            vs = "60.0"
        else:
            vs = str(v)
        rows.append([grp, vs, cats[i % 3], dates[i], str(1000 + 10 * i), "7"])
    # 3 exact duplicate rows (on complete rows)
    rows.append(list(rows[0]))
    rows.append(list(rows[5]))
    rows.append(list(rows[12]))
    save("describe", ["grp", "value_cm", "cat", "date", "value_g", "const"], rows)
    data["describe_rows"] = rows
    # 15 high missing
    rows = []
    for i in range(15):
        rows.append(["A", (str(round(float(rng.normal(5, 1)), 6)) if i < 5 else ""), round(float(rng.normal(1, 1)), 6)])
        rows.append(["B", (str(round(float(rng.normal(6, 1)), 6)) if i < 5 else ""), round(float(rng.normal(2, 1)), 6)])
    save("high_missing", ["grp", "x", "y"], rows)
    # 16 zero variance group (rep column prevents full-row dedup)
    rows = [["A", 5.0, i] for i in range(1, 7)] + [["B", float(i), i] for i in range(1, 11)]
    save("zero_var", ["grp", "v", "rep"], rows)
    return data, paths


def build_plan(paths):
    mats = [
        mspec("student", "student.csv", [col("grp", "categorical"), col("val")]),
        mspec("welch", "welch.csv", [col("grp", "categorical"), col("val")]),
        mspec("mwu", "mwu.csv", [col("grp", "categorical"), col("val")]),
        mspec("anova", "anova.csv", [col("grp", "categorical"), col("val")]),
        mspec("welch_anova", "welch_anova.csv", [col("grp", "categorical"), col("val")]),
        mspec("kw", "kw.csv", [col("grp", "categorical"), col("val")]),
        mspec("paired", "paired.csv", [col("subject"), col("period", "categorical"), col("value")]),
        mspec("paired_w", "paired_w.csv", [col("subject"), col("period", "categorical"), col("value")]),
        mspec("corr", "corr.csv", [col("x"), col("y")]),
        mspec("corr_s", "corr_s.csv", [col("x"), col("y")]),
        mspec("reg", "reg.csv", [col("x"), col("y")]),
        mspec("assoc2", "assoc2.csv", [col("grp", "categorical"), col("outcome", "categorical")],
              keep="all", reason="列联表每行是一次观测，重复组合不得按整行去重"),
        mspec("assoc3", "assoc3.csv", [col("rowv", "categorical"), col("colv", "categorical")],
              keep="all", reason="列联表每行是一次观测，重复组合不得按整行去重"),
        mspec("describe", "describe.csv",
              [col("grp", "categorical"), col("value_cm", "numeric", unit="cm", qc=[1.0, 50.0]),
               col("cat", "categorical"), col("date", "date"),
               col("value_g", "numeric", unit="g", convert=0.001), col("const")]),
        mspec("high_missing", "high_missing.csv", [col("grp", "categorical"), col("x"), col("y")]),
        mspec("zero_var", "zero_var.csv", [col("grp", "categorical"), col("v"), col("rep")]),
    ]
    analyses = [
        {"id": "a01", "kind": "compare_groups", "material": "student", "var": "val", "group_col": "grp", "note": "Student t 分支"},
        {"id": "a02", "kind": "compare_groups", "material": "welch", "var": "val", "group_col": "grp", "note": "Welch t 分支"},
        {"id": "a03", "kind": "compare_groups", "material": "mwu", "var": "val", "group_col": "grp", "note": "Mann–Whitney 分支"},
        {"id": "a04", "kind": "compare_groups", "material": "anova", "var": "val", "group_col": "grp", "note": "ANOVA+Tukey"},
        {"id": "a05", "kind": "compare_groups", "material": "welch_anova", "var": "val", "group_col": "grp", "note": "Welch ANOVA+Games–Howell"},
        {"id": "a06", "kind": "compare_groups", "material": "kw", "var": "val", "group_col": "grp", "note": "Kruskal–Wallis+Dunn"},
        {"id": "a07", "kind": "compare_groups", "material": "paired", "var": "value", "group_col": "period",
         "groups": ["pre", "post"], "paired": True, "pair_col": "subject", "note": "配对 t"},
        {"id": "a08", "kind": "compare_groups", "material": "paired_w", "var": "value", "group_col": "period",
         "groups": ["pre", "post"], "paired": True, "pair_col": "subject", "note": "Wilcoxon 符号秩"},
        {"id": "a09", "kind": "correlate", "material": "corr", "x": "x", "y": "y", "method": "auto", "note": "Pearson"},
        {"id": "a10", "kind": "correlate", "material": "corr_s", "x": "x", "y": "y", "method": "auto", "note": "Spearman"},
        {"id": "a11", "kind": "regression", "material": "reg", "x": "x", "y": "y", "note": "线性回归"},
        {"id": "a12", "kind": "associate", "material": "assoc2", "row_var": "grp", "col_var": "outcome", "note": "2×2 列联（Fisher）"},
        {"id": "a13", "kind": "associate", "material": "assoc3", "row_var": "rowv", "col_var": "colv", "note": "3×3 列联"},
        {"id": "a14", "kind": "describe", "material": "describe", "var": "value_cm", "by_group": "grp", "note": "分组描述"},
        {"id": "a15", "kind": "describe", "material": "describe", "var": "cat", "note": "分类频数+Wilson CI"},
        {"id": "a16", "kind": "describe", "material": "describe", "var": "date", "note": "日期范围"},
        {"id": "a17", "kind": "describe", "material": "describe", "var": "const", "note": "常数列"},
        {"id": "a18", "kind": "compare_groups", "material": "high_missing", "var": "x", "group_col": "grp",
         "note": "高缺失比较应失败"},
        {"id": "a19", "kind": "describe", "material": "high_missing", "var": "x", "note": "高缺失描述标记"},
        {"id": "a20", "kind": "compare_groups", "material": "zero_var", "var": "v", "group_col": "grp",
         "note": "组内零方差"},
    ]
    figs = [
        {"id": "f1", "kind": "box", "material": "student", "var": "val", "group_col": "grp", "title": "student box"},
        {"id": "f2", "kind": "hist", "material": "describe", "var": "value_cm", "title": "describe hist"},
    ]
    return {"case_id": "selftest", "title": "selftest plan",
            "materials": mats, "queries": [], "analyses": analyses, "figures": figs,
            "output": {"digits": 3, "seed": 42, "bootstrap_n": 2000,
                       "confidence_level": 0.95, "family_correction": True}}


# ---------------------------------------------------------------------------
# independent reference helpers
# ---------------------------------------------------------------------------
def nct_ci_independent(d, v, df, alpha=0.05):
    from scipy.optimize import brentq
    t_obs = d / math.sqrt(v)

    def hi(ncp):
        return st.nct.ppf(alpha / 2, df, ncp) - t_obs

    def lo(ncp):
        return st.nct.ppf(1 - alpha / 2, df, ncp) - t_obs
    n_hi = brentq(hi, -500, 500, xtol=1e-12, maxiter=500)
    n_lo = brentq(lo, -500, 500, xtol=1e-12, maxiter=500)
    return n_lo * math.sqrt(v), n_hi * math.sqrt(v)


def wilson_ref(k, n, conf=0.95):
    z = st.norm.ppf(0.5 + conf / 2)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def boot_median_ref(arr, alpha=0.05, n_boot=2000, seed=42):
    arr = np.asarray(arr, float)
    rng = np.random.default_rng(seed)
    vals = [float(np.median(arr[rng.integers(0, len(arr), len(arr))])) for _ in range(n_boot)]
    return float(np.quantile(vals, alpha / 2)), float(np.quantile(vals, 1 - alpha / 2))


def holm_ref(pvals):
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    prev = 0.0
    for rank, i in enumerate(order):
        prev = max(prev, pvals[i] * (m - rank))
        adj[i] = min(1.0, prev)
    return adj


def dunn_ref(groups, alpha=0.05):
    allv = np.concatenate([np.asarray(g, float) for g in groups])
    N = len(allv)
    ranks = st.rankdata(allv)
    counts = {}
    for r in ranks:
        counts[int(r)] = counts.get(int(r), 0) + 1
    T = sum(c ** 3 - c for c in counts.values() if c > 1)
    sizes = [len(g) for g in groups]
    off = 0
    mranks = []
    for g in groups:
        mranks.append(float(np.mean(ranks[off:off + len(g)])))
        off += len(g)
    den = N * (N + 1) / 12.0 - T / (12.0 * (N - 1))
    out = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            se = math.sqrt(den * (1.0 / sizes[i] + 1.0 / sizes[j]))
            z = (mranks[i] - mranks[j]) / se
            out.append((i, j, z, 2 * st.norm.sf(abs(z))))
    return out


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--emit-goldens", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--workdir", default=None)
    args = ap.parse_args()

    if st is None:
        print("SELFTEST_FAILED: scipy 不可用")
        return 1
    H = Harness()
    tmp = args.workdir or tempfile.mkdtemp(prefix="stats_selftest_")
    os.makedirs(tmp, exist_ok=True)
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    data, paths = gen_datasets(data_dir)
    plan = build_plan(paths)
    run_dir = os.path.join(tmp, "run")
    os.makedirs(run_dir, exist_ok=True)
    # copy data next to plan so relative paths resolve
    for name, p in paths.items():
        shutil.copyfile(p, os.path.join(run_dir, name + ".csv"))
    plan_path = os.path.join(run_dir, "plan.json")
    with open(plan_path, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)
    work_dir = os.path.join(run_dir, "work")
    out_dir = os.path.join(run_dir, "out")
    rc, so, se = run_py("analyze.py", ["--plan", plan_path, "--work", work_dir, "--out", out_dir])
    H.check("analyze exit=0", rc == 0, (so + se).strip()[-600:])
    if rc != 0:
        H.report()
        return 1
    summary = json.load(open(os.path.join(out_dir, "analysis_summary.json"), encoding="utf-8"))
    interp = json.load(open(os.path.join(out_dir, "interpretation.json"), encoding="utf-8"))
    A = summary["analyses"]
    alpha = 0.05

    def meth(aid):
        return (A[aid].get("decision") or {}).get("method") or A[aid].get("method")

    # ---------------- a01 student t ----------------
    x, y = data["student"]
    a = A["a01"]
    H.check("a01 method=student_t", meth("a01") == "student_t", meth("a01"))
    tt = st.ttest_ind(x, y, equal_var=True)
    H.num("student.stat", tt.statistic, a["test"]["stat"])
    H.num("student.p", tt.pvalue, a["test"]["p"])
    H.check("student.df", a["test"]["df"] == len(x) + len(y) - 2, a["test"]["df"])
    diff = x.mean() - y.mean()
    sp = math.sqrt(((len(x) - 1) * x.std(ddof=1) ** 2 + (len(y) - 1) * y.std(ddof=1) ** 2) / (len(x) + len(y) - 2))
    d = diff / sp
    H.num("student.mean_diff", diff, a["effect"]["mean_diff"])
    H.num("student.cohens_d", d, a["effect"]["cohens_d"])
    H.num("student.hedges_g", d * (1 - 3.0 / (4.0 * (len(x) + len(y) - 2) - 1)), a["effect"]["hedges_g"])
    se = sp * math.sqrt(1.0 / len(x) + 1.0 / len(y))
    tc = st.t.ppf(0.975, len(x) + len(y) - 2)
    H.num("student.diff_ci_lo", diff - tc * se, a["effect"]["mean_diff_ci_lo"])
    H.num("student.diff_ci_hi", diff + tc * se, a["effect"]["mean_diff_ci_hi"])
    H.check("student.ci_p_consistent", a["consistency"]["ci_excludes_zero_iff_p_lt_alpha"] is True)
    H.check("student.d_ci_bracket", a["effect"]["cohens_d_ci_lo"] < d < a["effect"]["cohens_d_ci_hi"])

    # ---------------- a02 welch t ----------------
    x, y = data["welch"]
    a = A["a02"]
    H.check("a02 method=welch_t", meth("a02") == "welch_t", meth("a02"))
    tt = st.ttest_ind(x, y, equal_var=False)
    H.num("welch.stat", tt.statistic, a["test"]["stat"])
    H.num("welch.p", tt.pvalue, a["test"]["p"])
    H.num("welch.df", tt.df, a["test"]["df"], tol=1e-12)
    n1, n2 = len(x), len(y)
    vx, vy = x.var(ddof=1), y.var(ddof=1)
    se = math.sqrt(vx / n1 + vy / n2)
    dfw = (vx / n1 + vy / n2) ** 2 / ((vx / n1) ** 2 / (n1 - 1) + (vy / n2) ** 2 / (n2 - 1))
    tc = st.t.ppf(0.975, dfw)
    H.num("welch.diff_ci_lo", x.mean() - y.mean() - tc * se, a["effect"]["mean_diff_ci_lo"])
    H.num("welch.diff_ci_hi", x.mean() - y.mean() + tc * se, a["effect"]["mean_diff_ci_hi"])
    sp = math.sqrt(((n1 - 1) * vx + (n2 - 1) * vy) / (n1 + n2 - 2))
    d = (x.mean() - y.mean()) / sp
    H.num("welch.cohens_d", d, a["effect"]["cohens_d"])
    v = (n1 + n2) / (n1 * n2) + d * d / (2.0 * (n1 + n2))
    lo, hi = nct_ci_independent(d, v, n1 + n2 - 2)
    H.num("welch.d_ci_lo", lo, a["effect"]["cohens_d_ci_lo"], tol=1e-6)
    H.num("welch.d_ci_hi", hi, a["effect"]["cohens_d_ci_hi"], tol=1e-6)

    # ---------------- a03 Mann-Whitney ----------------
    x, y = data["mwu"]
    a = A["a03"]
    H.check("a03 method=mann_whitney", meth("a03") == "mann_whitney", meth("a03"))
    u = st.mannwhitneyu(x, y, alternative="two-sided")
    H.num("mwu.stat", u.statistic, a["test"]["stat"])
    H.num("mwu.p", u.pvalue, a["test"]["p"], tol=1e-10)
    rb = 1 - 2 * u.statistic / (len(x) * len(y))
    H.num("mwu.rank_biserial", rb, a["effect"]["rank_biserial"])
    diffs = np.sort(np.array([i - j for i in x for j in y]))
    m = len(diffs)
    hl = diffs[m // 2] if m % 2 else 0.5 * (diffs[m // 2 - 1] + diffs[m // 2])
    H.num("mwu.hl_shift", hl, a["effect"]["hl_shift"])
    H.check("mwu.hl_ci_bracket", a["effect"]["hl_ci_lo"] <= hl <= a["effect"]["hl_ci_hi"])
    H.check("mwu.rb_ci_bracket", a["effect"]["rank_biserial_ci_lo"] <= rb <= a["effect"]["rank_biserial_ci_hi"])
    H.check("mwu.consistency_present", isinstance(a.get("consistency", {}).get("ci_excludes_zero_iff_p_lt_alpha"), bool))
    H.check("mwu.magnitude", bool(a["effect"].get("rank_biserial_magnitude")))

    # ---------------- a04 ANOVA + Tukey ----------------
    gs = data["anova"]
    a = A["a04"]
    H.check("a04 method=anova", meth("a04") == "anova", meth("a04"))
    F = st.f_oneway(*gs)
    H.num("anova.F", F.statistic, a["test"]["stat"])
    H.num("anova.p", F.pvalue, a["test"]["p"])
    grand = np.concatenate(gs)
    sst = ((grand - grand.mean()) ** 2).sum()
    ssw = sum(((g - g.mean()) ** 2).sum() for g in gs)
    ssb = sst - ssw
    eta2 = ssb / sst
    msw = ssw / (len(grand) - 3)
    omega2 = (ssb - 2 * msw) / (sst + msw)
    H.num("anova.eta2", eta2, a["effect"]["eta2"])
    H.num("anova.omega2", omega2, a["effect"]["omega2"])
    H.check("anova.eta2_ci_bracket", a["effect"]["eta2_ci_lo"] <= eta2 <= a["effect"]["eta2_ci_hi"])
    tk = st.tukey_hsd(*gs)
    H.num("anova.posthoc_p12", tk.pvalue[0, 1], a["posthoc"][0]["p_tukey"], tol=1e-8)
    H.num("anova.posthoc_diff12", tk.statistic[0, 1], a["posthoc"][0]["mean_diff"])
    H.check("anova.posthoc_ci", a["posthoc"][0]["ci_lo"] is not None)

    # ---------------- a05 Welch ANOVA + Games-Howell ----------------
    gs = data["welch_anova"]
    a = A["a05"]
    H.check("a05 method=welch_anova", meth("a05") == "welch_anova", meth("a05"))
    ns = np.array([len(g) for g in gs], float)
    means = np.array([g.mean() for g in gs])
    vars_ = np.array([g.var(ddof=1) for g in gs])
    w = ns / vars_
    W = w.sum()
    xbw = (w * means).sum() / W
    Aterm = (w * (means - xbw) ** 2).sum() / (len(gs) - 1)
    Bterm = 1 + 2 * (len(gs) - 2) / (len(gs) ** 2 - 1) * (((1 - w / W) ** 2) / (ns - 1)).sum()
    Fw = Aterm / Bterm
    df1 = len(gs) - 1
    df2 = (len(gs) ** 2 - 1) / (3 * (((1 - w / W) ** 2) / (ns - 1)).sum())
    pw = st.f.sf(Fw, df1, df2)
    H.num("welch_anova.F", Fw, a["test"]["stat"])
    H.num("welch_anova.df1", df1, a["test"]["df1"])
    H.num("welch_anova.df2", df2, a["test"]["df2"], tol=1e-10)
    H.num("welch_anova.p", pw, a["test"]["p"], tol=1e-10)
    for idx, ph in [(0, a["posthoc"][0])]:
        i, j = 0, 1
        diffij = means[i] - means[j]
        se_ij = math.sqrt(0.5 * (vars_[i] / ns[i] + vars_[j] / ns[j]))
        df_ij = (vars_[i] / ns[i] + vars_[j] / ns[j]) ** 2 / (
            (vars_[i] / ns[i]) ** 2 / (ns[i] - 1) + (vars_[j] / ns[j]) ** 2 / (ns[j] - 1))
        q = abs(diffij) / se_ij
        p_gh = st.studentized_range.sf(q, len(gs), df_ij)
        qcrit = st.studentized_range.ppf(0.95, len(gs), df_ij)
        H.num("games_howell.diff12", diffij, ph["mean_diff"])
        H.num("games_howell.p12", p_gh, ph["p_games_howell"], tol=1e-8)
        H.num("games_howell.ci_lo12", diffij - qcrit * se_ij, ph["ci_lo"], tol=1e-8)
        H.num("games_howell.ci_hi12", diffij + qcrit * se_ij, ph["ci_hi"], tol=1e-8)

    # ---------------- a06 Kruskal-Wallis + Dunn ----------------
    gs = data["kw"]
    a = A["a06"]
    H.check("a06 method=kruskal_wallis", meth("a06") == "kruskal_wallis", meth("a06"))
    Hk = st.kruskal(*gs)
    H.num("kw.H", Hk.statistic, a["test"]["stat"])
    H.num("kw.p", Hk.pvalue, a["test"]["p"])
    N = sum(len(g) for g in gs)
    k = len(gs)
    H.num("kw.eta2_H", (Hk.statistic - (k - 1)) / (N - k), a["effect"]["eta2_H"])
    H.num("kw.epsilon2", Hk.statistic / (N - 1), a["effect"]["epsilon2"])
    H.check("kw.eta2H_ci_bracket",
            a["effect"]["eta2_H_ci_lo"] <= a["effect"]["eta2_H"] <= a["effect"]["eta2_H_ci_hi"])
    dr = dunn_ref(gs)
    adj = holm_ref([p for _, _, _, p in dr])
    ph0 = a["posthoc"][0]
    H.num("dunn.z12", dr[0][2], ph0["z"])
    H.num("dunn.p_raw12", dr[0][3], ph0["p_raw"], tol=1e-10)
    H.num("dunn.p_holm12", adj[0], ph0["p_holm"], tol=1e-10)
    H.check("dunn.effects_present",
            all(("rank_biserial" in p and "hl_shift" in p) for p in a["posthoc"]))

    # ---------------- a07 paired t ----------------
    x, y = data["paired"]
    a = A["a07"]
    H.check("a07 method=paired_t", meth("a07") == "paired_t", meth("a07"))
    tp = st.ttest_rel(x, y)
    H.num("paired_t.stat", tp.statistic, a["test"]["stat"])
    H.num("paired_t.p", tp.pvalue, a["test"]["p"])
    dvec = x - y
    md = dvec.mean()
    sdd = dvec.std(ddof=1)
    tcd = st.t.ppf(0.975, len(x) - 1)
    H.num("paired_t.mean_diff", md, a["effect"]["mean_diff"])
    H.num("paired_t.ci_lo", md - tcd * sdd / math.sqrt(len(x)), a["effect"]["mean_diff_ci_lo"])
    H.num("paired_t.ci_hi", md + tcd * sdd / math.sqrt(len(x)), a["effect"]["mean_diff_ci_hi"])
    dz = md / sdd
    H.num("paired_t.dz", dz, a["effect"]["dz"])
    vz = 1.0 / len(x) + dz * dz / (2.0 * len(x))
    lo, hi = nct_ci_independent(dz, vz, len(x) - 1)
    H.num("paired_t.dz_ci_lo", lo, a["effect"]["dz_ci_lo"], tol=1e-6)
    H.num("paired_t.dz_ci_hi", hi, a["effect"]["dz_ci_hi"], tol=1e-6)
    H.check("paired_t.ci_p_consistent", a["consistency"]["ci_excludes_zero_iff_p_lt_alpha"] is True)
    H.check("paired_t.n_pairs", a.get("n_pairs") == len(x), a.get("n_pairs"))

    # ---------------- a08 Wilcoxon ----------------
    x, y = data["paired_w"]
    a = A["a08"]
    H.check("a08 method=wilcoxon", meth("a08") == "wilcoxon", meth("a08"))
    w = st.wilcoxon(x, y)
    H.num("wilcoxon.stat", w.statistic, a["test"]["stat"])
    H.num("wilcoxon.p", w.pvalue, a["test"]["p"], tol=1e-10)
    n = len(x)
    denom = n * (n + 1) / 2.0
    rp = 1.0 - 2.0 * min(w.statistic, denom - w.statistic) / denom
    H.num("wilcoxon.matched_rb", rp, a["effect"]["matched_rank_biserial"])
    H.check("wilcoxon.rb_ci_bracket",
            a["effect"]["matched_rank_biserial_ci_lo"] <= rp <= a["effect"]["matched_rank_biserial_ci_hi"])
    diffs = np.sort(np.array([i - j for i in x for j in y]))
    m = len(diffs)
    hl = diffs[m // 2] if m % 2 else 0.5 * (diffs[m // 2 - 1] + diffs[m // 2])
    H.num("wilcoxon.hl_shift", hl, a["effect"]["hl_shift"])
    H.check("wilcoxon.consistency_present", isinstance(a.get("consistency", {}).get("ci_excludes_zero_iff_p_lt_alpha"), bool))

    # ---------------- a09 Pearson ----------------
    x, y = data["corr"]
    a = A["a09"]
    H.check("a09 method=pearson", meth("a09") == "pearson", meth("a09"))
    r, p = st.pearsonr(x, y)
    H.num("pearson.r", r, a["r"])
    H.num("pearson.p", p, a["p"])
    zc = st.norm.ppf(0.975)
    zr = math.atanh(r)
    se = 1.0 / math.sqrt(len(x) - 3)
    H.num("pearson.ci_lo", math.tanh(zr - zc * se), a["ci_lo"])
    H.num("pearson.ci_hi", math.tanh(zr + zc * se), a["ci_hi"])
    H.check("pearson.consistency", a["consistency"]["ci_excludes_zero_iff_p_lt_alpha"] is True)
    H.check("pearson.magnitude", bool(a.get("magnitude")) and bool(a.get("direction")))

    # ---------------- a10 Spearman ----------------
    x, y = data["corr_s"]
    a = A["a10"]
    H.check("a10 method=spearman", meth("a10") == "spearman", meth("a10"))
    rho, p = st.spearmanr(x, y)
    H.num("spearman.rho", rho, a["rho"])
    H.num("spearman.p", p, a["p"])
    H.check("spearman.ci_bracket", a["ci_lo"] <= rho <= a["ci_hi"] and -1 <= a["ci_lo"] <= 1 and -1 <= a["ci_hi"] <= 1)
    H.check("spearman.direction_positive", "正向" in a.get("direction", ""), a.get("direction"))

    # ---------------- a11 regression ----------------
    x, y = data["reg"]
    a = A["a11"]
    lr = st.linregress(x, y)
    H.num("reg.slope", lr.slope, a["slope"])
    H.num("reg.intercept", lr.intercept, a["intercept"])
    H.num("reg.r", lr.rvalue, a["r"])
    H.num("reg.r2", lr.rvalue ** 2, a["R2"])
    H.num("reg.p", lr.pvalue, a["p"])
    n = len(x)
    tc = st.t.ppf(0.975, n - 2)
    H.num("reg.slope_ci_lo", lr.slope - tc * lr.stderr, a["slope_ci_lo"])
    H.num("reg.slope_ci_hi", lr.slope + tc * lr.stderr, a["slope_ci_hi"])
    H.check("reg.r2_ci_bracket", a["R2_ci_lo"] <= a["R2"] <= a["R2_ci_hi"])
    H.check("reg.consistency", a["consistency"]["ci_excludes_zero_iff_p_lt_alpha"] is True)
    H.check("reg.magnitude", bool(a.get("R2_magnitude")))

    # ---------------- a12 2x2 + Fisher + OR ----------------
    tab = data["assoc2"]
    a = A["a12"]
    chi2, p, dof, exp = st.chi2_contingency(tab, correction=False)
    H.num("assoc2.chi2", chi2, a["chi2"])
    H.num("assoc2.p", p, a["p"], tol=1e-10)
    V = math.sqrt(chi2 / (tab.sum() * 1))
    H.num("assoc2.cramers_v", V, a["cramers_v"])
    od, pf = st.fisher_exact(tab)
    H.num("assoc2.fisher_p", pf, a["fisher_p"], tol=1e-10)
    H.num("assoc2.fisher_or", od, a["fisher_odds_ratio"])
    aa, bb, cc_, dd = map(float, tab.ravel())
    orv = aa * dd / (bb * cc_)
    se_or = math.sqrt(1 / aa + 1 / bb + 1 / cc_ + 1 / dd)
    zc = st.norm.ppf(0.975)
    H.num("assoc2.or", orv, a["odds_ratio"])
    H.num("assoc2.or_ci_lo", math.exp(math.log(orv) - zc * se_or), a["odds_ratio_ci_lo"])
    H.num("assoc2.or_ci_hi", math.exp(math.log(orv) + zc * se_or), a["odds_ratio_ci_hi"])
    H.check("assoc2.v_ci_bracket", a["cramers_v_ci_lo"] <= V <= a["cramers_v_ci_hi"])

    # ---------------- a13 3x3 ----------------
    tab = data["assoc3"]
    a = A["a13"]
    chi2, p, dof, exp = st.chi2_contingency(tab, correction=False)
    H.num("assoc3.chi2", chi2, a["chi2"])
    H.num("assoc3.p", p, a["p"], tol=1e-10)
    V = math.sqrt(chi2 / (tab.sum() * 2))
    H.num("assoc3.cramers_v", V, a["cramers_v"])
    H.check("assoc3.v_ci_bracket", a["cramers_v_ci_lo"] <= V <= a["cramers_v_ci_hi"])

    # ---------------- a14 describe numeric by group ----------------
    rows = data["describe_rows"]
    seen = set()
    kept = []
    for r in rows:
        key = tuple(str(c).strip() for c in r)
        if key in seen:
            continue
        seen.add(key)
        kept.append(r)
    H.check("describe rows kept=30", len(kept) == 30, len(kept))
    m = summary["materials"]["describe"]
    H.check("describe rows_input=33", m["rows_input"] == 33, m["rows_input"])
    H.check("describe duplicates_dropped=3", m["duplicates_dropped"] == 3, m["duplicates_dropped"])
    H.check("describe duplicate_groups=3", m.get("duplicate_groups") == 3, m.get("duplicate_groups"))
    H.check("describe duplicate_group_sizes", m.get("duplicate_group_sizes") == [2, 2, 2],
            m.get("duplicate_group_sizes"))
    H.check("describe constant_fields", "const" in (m.get("constant_fields") or []), m.get("constant_fields"))
    a = A["a14"]
    H.check("describe.type=numeric", a.get("type") == "numeric")
    for gname in ("G1", "G2"):
        vals = []
        for r in kept:
            if r[0] != gname:
                continue
            s = r[1].strip()
            if s in ("", "NA"):
                continue
            vals.append(float(s))
        arr = np.asarray(vals)
        s = a["groups"][gname]
        H.num("describe.%s.n" % gname, len(arr), s["n"])
        H.num("describe.%s.mean" % gname, arr.mean(), s["mean"])
        H.num("describe.%s.sd" % gname, arr.std(ddof=1), s["sd"])
        H.num("describe.%s.median" % gname, np.median(arr), s["median"])
        H.num("describe.%s.q1" % gname, np.quantile(arr, 0.25), s["q1"])
        H.num("describe.%s.q3" % gname, np.quantile(arr, 0.75), s["q3"])
        H.num("describe.%s.iqr" % gname, np.quantile(arr, 0.75) - np.quantile(arr, 0.25), s["iqr"])
        H.num("describe.%s.skew" % gname, st.skew(arr, bias=False), s["skew"])
        H.num("describe.%s.kurt" % gname, st.kurtosis(arr, fisher=True, bias=False), s["kurtosis"])
        tc = st.t.ppf(0.975, len(arr) - 1)
        half = tc * arr.std(ddof=1) / math.sqrt(len(arr))
        H.num("describe.%s.mean_ci_lo" % gname, arr.mean() - half, s["mean_ci_lo"])
        H.num("describe.%s.mean_ci_hi" % gname, arr.mean() + half, s["mean_ci_hi"])
        blo, bhi = boot_median_ref(arr)
        H.num("describe.%s.med_ci_lo" % gname, blo, s["median_ci_lo"], tol=1e-12)
        H.num("describe.%s.med_ci_hi" % gname, bhi, s["median_ci_hi"], tol=1e-12)
        # winsorized mean 10%
        sa = np.sort(arr)
        kk = int(math.floor(0.1 * len(sa)))
        cl = sa.copy()
        cl[:kk] = sa[kk]
        cl[len(sa) - kk:] = sa[len(sa) - kk - 1]
        H.num("describe.%s.winsor" % gname, cl.mean(), s["winsorized_mean_10"])
    H.check("describe.n_chain", a.get("n_chain", {}).get("rows_input") == 33 and
            a["n_chain"].get("rows_after_dedup") == 30, a.get("n_chain"))
    q = m["columns"]["value_cm"]
    H.check("describe.value_cm missing/outlier/qc",
            q["n_missing_kept"] == 3 and q["n_outlier"] >= 1 and q["n_qc"] >= 1,
            (q["n_missing_kept"], q["n_outlier"], q["n_qc"]))
    H.check("describe.value_g converted", q and m["columns"]["value_g"]["n_converted"] >= 27,
            m["columns"]["value_g"]["n_converted"])
    H.check("describe.value_cm missing_rate", abs(q["missing_rate"] - 3 / 30.0) < 1e-4, q["missing_rate"])

    # ---------------- a15 categorical + Wilson CI ----------------
    a = A["a15"]
    H.check("cat.type=categorical", a.get("type") == "categorical")
    cats = [r[2] for r in kept]
    from collections import Counter
    cc = Counter(cats)
    for lvl, cnt in cc.items():
        f = a["frequencies"][lvl]
        H.num("cat.%s.count" % lvl, cnt, f["count"])
        lo, hi = wilson_ref(cnt, len(cats))
        H.num("cat.%s.wilson_lo" % lvl, lo, f["ci_lo"], tol=1e-10)
        H.num("cat.%s.wilson_hi" % lvl, hi, f["ci_hi"], tol=1e-10)

    # ---------------- a16 date / a17 const ----------------
    a16 = A["a16"]
    H.check("date range", a16.get("status") == "success" and a16.get("min", "") <= a16.get("max", ""),
            (a16.get("min"), a16.get("max")))
    a17 = A["a17"]
    H.check("const flagged constant", a17["overall"].get("constant") is True, a17["overall"].get("constant"))
    H.check("const mean_ci None", a17["overall"].get("mean_ci_lo") is None)

    # ---------------- a18 high missing flag (soft: flag + warn, still compute) / a19 flag ----------------
    a18 = A["a18"]
    H.check("high_missing compare flagged+computed",
            a18.get("status") == "success" and a18.get("high_missing") is True,
            (a18.get("status"), a18.get("reason")))
    H.check("high_missing compare warning", any("缺失率" in w and "a18" in w for w in summary["warnings"]),
            [w for w in summary["warnings"] if "缺失率" in w][:3])
    a19 = A["a19"]
    H.check("high_missing describe flagged", a19.get("status") == "success" and a19.get("high_missing") is True,
            (a19.get("status"), a19.get("high_missing")))
    H.check("high_missing warning", any("缺失率" in w for w in summary["warnings"]))

    # ---------------- a20 zero-variance group ----------------
    a20 = A["a20"]
    H.check("zero_var warn", any("方差为 0" in w for w in summary["warnings"]),
            [w for w in summary["warnings"] if "方差" in w][:2])
    H.check("zero_var status honest", a20.get("status") in ("success", "failed"), a20.get("status"))

    # ---------------- family correction (Holm across analyses) ----------------
    fc = summary.get("family_correction")
    H.check("family_correction present", isinstance(fc, dict) and "adjusted" in fc)
    if fc:
        aids = list(fc["raw"].keys())
        adj = holm_ref([fc["raw"][x] for x in aids])
        ok = all(abs(adj[i] - fc["adjusted"][aids[i]]) < 1e-12 for i in range(len(aids)))
        H.check("family_correction holm equals ref", ok)
        H.check("family_correction written to analysis", all("p_family_holm" in A[x] for x in aids))

    # ---------------- interpretation four elements ----------------
    ok4 = True
    missing_el = []
    for aid, it in interp.get("analyses", {}).items():
        if it.get("status") == "success":
            for k in ("direction", "magnitude", "uncertainty", "boundary"):
                if not it.get(k):
                    ok4 = False
                    missing_el.append("%s.%s" % (aid, k))
    H.check("interpretation four elements", ok4, missing_el[:8])
    H.check("interpretation ci_meaning", "不是个体取值范围" in (interp.get("ci_meaning") or ""))

    # ---------------- report content ----------------
    rep = open(os.path.join(out_dir, "report.md"), encoding="utf-8").read()
    H.check("report CI note", "个体取值范围" in rep and "总体参数的区间估计" in rep)
    H.check("report family correction section", "多重比较校正（holm" in rep)

    # ---------------- lint ----------------
    import lint_text as LT
    hits = []
    for n in ("report.md", "interpretation_draft.md", "interpretation.json"):
        p = os.path.join(out_dir, n)
        if os.path.exists(p):
            hits.extend(LT.lint_file(p))
    H.check("lint outputs 0 hits", len(hits) == 0, [(h["rule_id"], h["match"]) for h in hits[:5]])
    bad_text = "p=0.04 证明有效，95%的人落在区间内，接近显著，无显著差异即说明无差异"
    bad_hits = LT.lint_text(bad_text)
    H.check("lint catches forbidden phrases", len(bad_hits) >= 4, [h["rule_id"] for h in bad_hits])

    # ---------------- determinism rerun ----------------
    det_files = ["analysis_summary.json", "report.md", "interpretation_draft.md",
                 "interpretation.json", "cleaned_data.csv", "change_log.csv", "data_quality.md"]
    h1 = {n: sha256_file(os.path.join(out_dir, n)) for n in det_files if os.path.exists(os.path.join(out_dir, n))}
    rc2, so2, se2 = run_py("analyze.py", ["--plan", plan_path, "--work", work_dir, "--out", out_dir])
    H.check("determinism rerun exit=0", rc2 == 0, (so2 + se2)[-300:])
    h2 = {n: sha256_file(os.path.join(out_dir, n)) for n in det_files if os.path.exists(os.path.join(out_dir, n))}
    diff_files = [n for n in det_files if h1.get(n) != h2.get(n)]
    H.check("determinism identical hashes", len(diff_files) == 0, diff_files)

    # ---------------- contract / finalize / validate loop ----------------
    contracts = {
        "flat": {
            "case_id": "案例标识", "status": "运行状态", "descriptive_statistics": "描述统计",
            "group_comparison": "组间比较结果", "effect_size": "效应量及区间",
            "confidence_interval": "置信区间", "p_value": "p 值", "interpretation": "结果解释",
            "data_quality": "数据质量", "human_review": "待人工确认事项",
        },
        "nested": {
            "case_info": {"case_id": "案例编号", "status": "运行状态"},
            "statistics": {"descriptive_statistics": "描述统计", "group_comparison": "组间比较",
                           "effect_size": "效应量", "confidence_intervals": "置信区间", "p_value": "p 值"},
            "interpretation": {"interpretation": "结果解释", "limitations": "适用边界"},
            "quality": {"data_quality": "数据质量", "human_review": "待人工确认"},
        },
        "zh": {
            "案例编号": "案例标识", "运行状态": "运行状态", "描述统计": "描述性统计",
            "组间比较": "组间比较", "效应量": "效应量", "置信区间": "置信区间",
            "p值": "p 值", "结果解释": "结果解释", "数据质量": "数据质量", "待人工确认": "待人工确认",
        },
        "jsonschema": {
            "type": "object",
            "properties": {
                "case_id": {"type": "string", "description": "案例编号"},
                "status": {"type": "string", "description": "运行状态"},
                "group_comparison": {"type": "object", "description": "组间比较结果"},
                "effect_size": {"type": "object", "description": "效应量"},
                "confidence_interval": {"type": "object", "description": "置信区间"},
                "interpretation": {"type": "object", "description": "结果解释"},
                "data_quality": {"type": "object", "description": "数据质量"},
            },
            "required": ["case_id", "status", "group_comparison", "interpretation"],
        },
    }
    for cname, contract in contracts.items():
        case_path = os.path.join(run_dir, "case_%s.json" % cname)
        with open(case_path, "w", encoding="utf-8") as fh:
            json.dump({"case_id": summary.get("case_id"), "title": "selftest",
                       "output_contract": contract, "description": "selftest synthetic contract"},
                      fh, ensure_ascii=False, indent=2)
        res_path = os.path.join(out_dir, "result_%s.json" % cname)
        rc, so, se = run_py("finalize.py", ["--case", case_path, "--out-dir", out_dir,
                                            "--result", res_path, "--quiet"])
        okf = rc == 0 and os.path.exists(res_path)
        H.check("finalize[%s] exit=0" % cname, okf, (so + se)[-300:])
        if not okf:
            continue
        res = json.load(open(res_path, encoding="utf-8"))
        meta = res.get("_meta", {})
        H.check("finalize[%s] 100%% matched" % cname,
                meta.get("unmatched_contract_fields") == [] and meta.get("matched_contract_fields") ==
                meta.get("total_contract_fields") and meta.get("total_contract_fields", 0) > 0,
                (meta.get("matched_contract_fields"), meta.get("total_contract_fields"),
                 meta.get("unmatched_contract_fields")))
        rc, so, se = run_py("validate.py", ["--case", case_path, "--out-dir", out_dir, "--result", res_path])
        H.check("validate[%s] ok" % cname, rc == 0 and "VALIDATION_OK" in so, so.strip().splitlines()[-1:] if so else se[-300:])

    # tamper test: contract with explicit analysis-id hints -> scalar pointers -> modify a number -> validate must FAIL SOURCES
    tamper_contract = {"a02_p_value": "a02 的 p 值", "a02_statistic": "a02 的检验统计量",
                       "a02_effect_size": "a02 的效应量"}
    tcase = os.path.join(run_dir, "case_tamper.json")
    with open(tcase, "w", encoding="utf-8") as fh:
        json.dump({"case_id": summary.get("case_id"), "output_contract": tamper_contract},
                  fh, ensure_ascii=False, indent=2)
    tres = os.path.join(out_dir, "result_tamper_src.json")
    rc, so, se = run_py("finalize.py", ["--case", tcase, "--out-dir", out_dir,
                                        "--result", tres, "--quiet"])
    H.check("finalize[tamper_src] exit=0", rc == 0, (so + se)[-200:])
    res = json.load(open(tres, encoding="utf-8"))
    notes = (res.get("_meta") or {}).get("field_notes") or {}
    ptr_notes = {k: v for k, v in notes.items()
                 if isinstance(v, dict) and v.get("matched") and v.get("path")}
    H.check("tamper source has pointer fields", len(ptr_notes) >= 2, list(ptr_notes.keys()))
    if ptr_notes:
        target = "a02_p_value" if "a02_p_value" in ptr_notes else next(iter(ptr_notes))
        res[target] = float(res[target]) + 0.12345
        tp = os.path.join(out_dir, "result_tampered.json")
        with open(tp, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        rc, so, se = run_py("validate.py", ["--case", tcase, "--out-dir", out_dir, "--result", tp])
        H.check("validate detects tampered number", rc == 1 and "FAIL] SOURCES" in so,
                so.strip().splitlines()[-1:] if so else se[-300:])
        rc, so, se = run_py("validate.py", ["--case", tcase, "--out-dir", out_dir, "--result", tres])
        H.check("validate[tamper_src] ok", rc == 0 and "VALIDATION_OK" in so,
                so.strip().splitlines()[-1:] if so else se[-300:])

    # ---------------- goldens compare / emit ----------------
    gold_path = os.path.join(HERE, "goldens", "reference_values.json")
    if args.emit_goldens:
        os.makedirs(os.path.dirname(gold_path), exist_ok=True)
        existing = {}
        if os.path.exists(gold_path):
            try:
                existing = json.load(open(gold_path, encoding="utf-8"))
            except Exception:
                existing = {}
        existing.update(H.refs)
        with open(gold_path, "w", encoding="utf-8") as fh:
            json.dump(dict(sorted(existing.items())), fh, ensure_ascii=False, indent=2)
        print("GOLDENS_EMITTED %d entries -> %s" % (len(existing), gold_path))
    elif os.path.exists(gold_path):
        stored = json.load(open(gold_path, encoding="utf-8"))
        bad = []
        for k, rec in H.refs.items():
            if k in stored:
                ref0 = stored[k].get("reference")
                if ref0 is None or abs(ref0 - rec["reference"]) > 1e-9 * max(1.0, abs(ref0)):
                    bad.append(k)
        H.check("goldens match independent references", len(bad) == 0, bad[:10])

    ok = H.report()
    if not args.keep and not args.workdir:
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        print("selftest workdir kept: %s" % tmp)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
