#!/usr/bin/env python3
"""research-stats-analysis: deterministic statistical analysis pipeline.

Usage:
  python3 analyze.py --plan /app/work/plan.json --work /app/work --out /app/output

Reads the analysis plan (see assets/plan.template.json), loads the declared
materials (CSV/TSV/XLSX/SQLite query results), marks (never imputes) missing
values, labels (never deletes) outliers, detects duplicates with an explicit
keep policy, converts units per the plan, runs the requested analyses with a
fully recorded method-selection trail (normality/homogeneity checks), computes
effect sizes with 95% confidence intervals, renders figures, and writes:

  cleaned_data.csv, change_log.csv, data_quality.md,
  analysis_summary.json, report.md, figures/*.png, environment.log

Everything is deterministic: fixed seed, no network, no writes to inputs.
All numbers in report.md come from the same computations as analysis_summary.json.
"""
import argparse
import csv
import io
import json
import math
import os
import re
import sqlite3
import sys
import time
import traceback

import numpy as np

try:
    import scipy
    import scipy.stats as st
    from scipy.stats import rankdata
    HAVE_SCIPY = True
except Exception:  # pragma: no cover
    scipy = None
    st = None
    HAVE_SCIPY = False

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    # CJK-capable font chain: Linux runtime (Noto CJK), Windows (YaHei/SimHei),
    # fallback DejaVu (no CJK glyphs; figure still produced).
    from matplotlib import font_manager as _fm
    _cands = ["Noto Sans CJK SC", "Noto Sans CJK", "Microsoft YaHei", "SimHei",
              "WenQuanYi Zen Hei", "Arial Unicode MS", "DejaVu Sans"]
    _avail = {f.name for f in _fm.fontManager.ttflist}
    for _f in _cands:
        if _f in _avail:
            plt.rcParams["font.sans-serif"] = [_f, "DejaVu Sans"]
            break
    plt.rcParams["axes.unicode_minus"] = False
    HAVE_MPL = True
except Exception:  # pragma: no cover
    plt = None
    HAVE_MPL = False

try:
    import pandas as pd
    HAVE_PANDAS = True
except Exception:  # pragma: no cover
    pd = None
    HAVE_PANDAS = False

MISSING_MARKERS = {
    "", "na", "n/a", "nan", "null", "none", "missing", "nd", "n.d.",
    "-999", "-9999", "-99999", "9999", "99999", "?", ".", "-",
}

# ----------------------------------------------------------------------------
# small utilities
# ----------------------------------------------------------------------------

def now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime())


def read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def sniff_delim(text, hint):
    if hint:
        return hint
    sample_lines = [ln for ln in text.splitlines() if ln.strip()][:20]
    if not sample_lines:
        return ","
    counts = {d: 0 for d in [",", ";", "\t", "|"]}
    for ln in sample_lines:
        for d in counts:
            counts[d] += ln.count(d)
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def parse_csv_like(text, delim, encoding_hint):
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    return [row for row in reader]


def guess_column_type(samples):
    """numeric if >=80% of non-null samples parse as float."""
    vals = [s for s in samples if s is not None and str(s).strip() != ""]
    if not vals:
        return "categorical"
    ok = 0
    for v in vals:
        try:
            float(str(v).strip().replace("%", ""))
            ok += 1
        except ValueError:
            pass
    return "numeric" if ok / len(vals) >= 0.8 else "categorical"


def coerce_number(raw, percent=False):
    """Return float or None. Handles spaces, commas, percent signs."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "":
        return None
    low = s.lower()
    if low in MISSING_MARKERS:
        return None
    was_percent = False
    if s.endswith("%"):
        was_percent = True
        s = s[:-1].strip()
    s = s.replace(" ", "")
    if s in ("", "-"):
        return None
    try:
        v = float(s)
    except ValueError:
        try:
            v = float(s.replace(",", "."))  # decimal comma ("1,5")
        except ValueError:
            try:
                v = float(s.replace(",", ""))  # thousands separators
            except ValueError:
                return None
    if was_percent and not percent:
        v = v / 100.0
    return v


def fmt(x, digits=3):
    if x is None:
        return "NA"
    if isinstance(x, float):
        if math.isnan(x):
            return "NA"
    return ("{:." + str(digits) + "f}").format(x)


def fmt_p(p, digits=3):
    if p is None:
        return "p = NA"
    if p < 10 ** (-digits):
        return "p < 0." + "0" * (digits - 1) + "1"
    return "p = " + fmt(p, digits)


def boot_ci(stat_fn, n_boot, seed, alpha=0.05):
    rng = np.random.default_rng(seed)
    vals = [stat_fn(rng) for _ in range(n_boot)]
    vals = [v for v in vals if v is not None and not math.isnan(v)]
    if len(vals) < 50:
        return None, None
    return float(np.quantile(vals, alpha / 2)), float(np.quantile(vals, 1 - alpha / 2))


def bisect_root(f, lo, hi, iters=200):
    """f monotonic increasing on [lo, hi]; returns root or None."""
    try:
        flo = f(lo)
        fhi = f(hi)
    except Exception:
        return None
    if flo > 0 or fhi < 0:
        return None
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        fm = f(mid)
        if fm > 0:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


# ----------------------------------------------------------------------------
# v2 additions: CI / effect-size / assumption helpers
# ----------------------------------------------------------------------------

def norm_z(conf=0.95):
    return st.norm.ppf(0.5 + conf / 2.0) if HAVE_SCIPY else 1.959964


def wilson_ci(k, n, z=None):
    """Wilson score interval for a binomial proportion."""
    if n <= 0:
        return None, None
    if z is None:
        z = 1.959964
    phat = k / n
    denom = 1.0 + z * z / n
    center = (phat + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4.0 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def bootstrap_median_ci(arr, n_boot=2000, seed=42, alpha=0.05):
    arr = np.asarray(arr, float)
    n = len(arr)
    if n < 2:
        return None, None

    def stat(rng):
        return float(np.median(arr[rng.integers(0, n, n)]))
    return boot_ci(stat, n_boot, seed, alpha)


def skew_kurt(arr):
    """(skew, excess kurtosis); None if n too small or constant."""
    arr = np.asarray(arr, float)
    n = len(arr)
    if n < 3 or arr.std(ddof=1) == 0 or not HAVE_SCIPY:
        return None, None
    sk = float(st.skew(arr, bias=False))
    ku = float(st.kurtosis(arr, fisher=True, bias=False)) if n >= 4 else None
    return sk, ku


def winsorized_mean(arr, prop=0.1):
    arr = np.sort(np.asarray(arr, float))
    n = len(arr)
    if n < 3:
        return None
    k = int(math.floor(prop * n))
    if k <= 0:
        return float(arr.mean())
    clipped = arr.copy()
    clipped[:k] = arr[k]
    clipped[n - k:] = arr[n - k - 1]
    return float(clipped.mean())


def magnitude_benchmark(metric, value):
    """Cohen-style rough benchmark label (negligible/small/medium/large)."""
    if value is None:
        return None
    a = abs(float(value))
    if metric in ("d", "g", "dz"):
        th = (0.2, 0.5, 0.8)
    elif metric in ("r", "rho", "rank_biserial", "cramers_v", "matched_rank_biserial"):
        th = (0.1, 0.3, 0.5)
    elif metric in ("eta2", "eta2_h", "epsilon2", "omega2"):
        th = (0.01, 0.06, 0.14)
    elif metric == "r2":
        th = (0.01, 0.09, 0.25)
    else:
        return None
    if a < th[0]:
        return "negligible"
    if a < th[1]:
        return "small"
    if a < th[2]:
        return "medium"
    return "large"


def ci_p_consistent(ci_lo, ci_hi, p, alpha=0.05):
    """True if CI excludes 0 exactly when p < alpha."""
    if ci_lo is None or ci_hi is None or p is None:
        return None
    excludes_zero = (ci_lo > 0) or (ci_hi < 0)
    return bool(excludes_zero == (p < alpha))


def welch_anova(groups):
    """Welch's heteroscedastic one-way ANOVA. Returns dict or None."""
    if not HAVE_SCIPY:
        return None
    arrs = [np.asarray(g, float) for g in groups]
    k = len(arrs)
    if k < 2:
        return None
    ns = np.array([len(a) for a in arrs], float)
    if np.any(ns < 2):
        return None
    means = np.array([float(a.mean()) for a in arrs])
    vars_ = np.array([float(a.var(ddof=1)) for a in arrs])
    if np.any(vars_ <= 0):
        return None
    w = ns / vars_
    W = float(w.sum())
    xbar = float((w * means).sum() / W)
    A = float((w * (means - xbar) ** 2).sum()) / (k - 1)
    tmp = float(((1.0 - w / W) ** 2 / (ns - 1.0)).sum())
    B = 1.0 + (2.0 * (k - 2) / (k * k - 1.0)) * tmp
    if B <= 0 or tmp <= 0:
        return None
    F = A / B
    df1 = k - 1
    df2 = (k * k - 1.0) / (3.0 * tmp)
    p = float(st.f.sf(F, df1, df2))
    return {"stat": float(F), "df1": int(df1), "df2": float(df2), "p": p,
            "k": k, "N": int(ns.sum())}


def games_howell(groups, gnames, alpha=0.05):
    """Games-Howell pairwise comparisons (unequal variances)."""
    if not HAVE_SCIPY:
        return None
    arrs = [np.asarray(g, float) for g in groups]
    k = len(arrs)
    ns = [len(a) for a in arrs]
    means = [float(a.mean()) for a in arrs]
    vars_ = [float(a.var(ddof=1)) for a in arrs]
    sr = getattr(st, "studentized_range", None)
    m_pairs = k * (k - 1) // 2
    out = []
    for i in range(k):
        for j in range(i + 1, k):
            se2 = 0.5 * (vars_[i] / ns[i] + vars_[j] / ns[j])
            se = math.sqrt(se2)
            if se == 0:
                continue
            den = ((vars_[i] / ns[i]) ** 2 / (ns[i] - 1)
                   + (vars_[j] / ns[j]) ** 2 / (ns[j] - 1))
            df = (vars_[i] / ns[i] + vars_[j] / ns[j]) ** 2 / den if den > 0 else float("inf")
            diff = means[i] - means[j]
            q = abs(diff) / se
            if sr is not None:
                p = float(sr.sf(q, k, df))
                qcrit = float(sr.ppf(1 - alpha, k, df))
            else:
                # older scipy fallback: t-based Bonferroni approximation (q = sqrt(2)*t)
                tval = q / math.sqrt(2.0)
                p = float(min(1.0, m_pairs * 2.0 * st.t.sf(tval, df)))
                qcrit = float(st.t.ppf(1.0 - alpha / (2.0 * m_pairs), df) * math.sqrt(2.0))
            out.append({"g1": str(gnames[i]), "g2": str(gnames[j]),
                        "mean_diff": diff, "q": float(q), "p_games_howell": p,
                        "df": float(df),
                        "ci_lo": diff - qcrit * se, "ci_hi": diff + qcrit * se})
    return out


def eta2_h_boot_ci(groups, n_boot=2000, seed=42, alpha=0.05):
    """Bootstrap percentile CI for eta^2_H from Kruskal-Wallis."""
    arrs = [np.asarray(g, float) for g in groups]
    k = len(arrs)
    N = sum(len(a) for a in arrs)
    if k < 2 or N <= k or not HAVE_SCIPY:
        return None, None

    def stat(rng):
        boot = [a[rng.integers(0, len(a), len(a))] for a in arrs]
        try:
            H = float(st.kruskal(*boot).statistic)
        except Exception:
            return None
        return (H - (k - 1)) / (N - k)
    return boot_ci(stat, n_boot, seed, alpha)


def dunn_with_effects(groups, gnames, alpha=0.05):
    """Dunn post-hoc with Holm adjustment + pairwise rank-biserial + HL shift."""
    arrs = [np.asarray(g, float) for g in groups]
    pairs = dunn_pairs(arrs)
    pvals = [p for _, _, _, p in pairs]
    adj = holm(pvals)
    out = []
    for (i, j, z, p), ph in zip(pairs, adj):
        x, y = arrs[i], arrs[j]
        rb = None
        try:
            u = st.mannwhitneyu(x, y, alternative="two-sided")
            rb = rank_biserial(float(u.statistic), len(x), len(y))
        except Exception:
            rb = None
        est, lo, hi = hl_estimate(x, y)
        out.append({"g1": str(gnames[i]), "g2": str(gnames[j]), "z": float(z),
                    "p_raw": float(p), "p_holm": float(ph),
                    "rank_biserial": rb,
                    "rank_biserial_magnitude": magnitude_benchmark("rank_biserial", rb),
                    "hl_shift": est, "hl_ci_lo": lo, "hl_ci_hi": hi})
    return out


def odds_ratio_ci_2x2(table, conf=0.95):
    """Odds ratio and Woolf 95% CI for a 2x2 table (Haldane +0.5 if zero cell)."""
    try:
        a, b = float(table[0][0]), float(table[0][1])
        c, d = float(table[1][0]), float(table[1][1])
    except Exception:
        return None, None, None, None
    z = norm_z(conf)
    if min(a, b, c, d) == 0:
        a, b, c, d = a + 0.5, b + 0.5, c + 0.5, d + 0.5
        note = "Haldane-Anscombe +0.5 校正"
    else:
        note = "Woolf"
    orv = (a * d) / (b * c)
    se = math.sqrt(1.0 / a + 1.0 / b + 1.0 / c + 1.0 / d)
    return float(orv), float(math.exp(math.log(orv) - z * se)), float(math.exp(math.log(orv) + z * se)), note


def r2_boot_ci(x, y, n_boot=2000, seed=42, alpha=0.05):
    n = len(x)
    if n < 4 or not HAVE_SCIPY:
        return None, None

    def stat(rng):
        idx = rng.integers(0, n, n)
        if np.std(x[idx]) == 0:
            return None
        return float(st.linregress(x[idx], y[idx]).rvalue ** 2)
    return boot_ci(stat, n_boot, seed, alpha)


def read_xlsx_stdlib(path, sheet_index=0):
    """Minimal xlsx reader using stdlib (zipfile + ElementTree), no pandas."""
    import zipfile
    import xml.etree.ElementTree as ET
    NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns = {"m": NS}
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS)))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        sheets = wb.findall("m:sheets/m:sheet", ns)
        if not sheets:
            return []
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rr = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            for rel in rr:
                rels[rel.attrib.get("Id")] = rel.attrib.get("Target")
        sheet = sheets[min(int(sheet_index), len(sheets) - 1)]
        rid = sheet.attrib.get("{%s}id" % RNS)
        target = rels.get(rid, "worksheets/sheet1.xml")
        if not target.startswith("xl/"):
            target = "xl/" + target.lstrip("/")
        root = ET.fromstring(z.read(target))
        rows = []
        for row in root.findall("m:sheetData/m:row", ns):
            cells = {}
            for c in row.findall("m:c", ns):
                ref = c.attrib.get("r", "")
                m = re.match(r"([A-Z]+)", ref)
                if not m:
                    continue
                idx = 0
                for ch in m.group(1):
                    idx = idx * 26 + (ord(ch) - 64)
                idx -= 1
                t = c.attrib.get("t")
                v = c.find("m:v", ns)
                if t == "s":
                    val = shared[int(v.text)] if v is not None and v.text else ""
                elif t == "inlineStr":
                    is_ = c.find("m:is", ns)
                    val = "".join(x.text or "" for x in is_.iter("{%s}t" % NS)) if is_ is not None else ""
                elif t == "b":
                    val = "TRUE" if (v is not None and v.text == "1") else "FALSE"
                else:
                    val = v.text if v is not None and v.text is not None else ""
                cells[idx] = val
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, "") for i in range(width)])
        return rows


# ----------------------------------------------------------------------------
# effect size helpers
# ----------------------------------------------------------------------------

def cohens_d_from(x, y, paired=False):
    if paired:
        dif = np.asarray(x, float) - np.asarray(y, float)
        sd = dif.std(ddof=1)
        if sd == 0:
            return None
        return float(dif.mean() / sd)
    n1, n2 = len(x), len(y)
    s1, s2 = np.asarray(x, float).std(ddof=1), np.asarray(y, float).std(ddof=1)
    sp = math.sqrt(((n1 - 1) * s1 * s1 + (n2 - 1) * s2 * s2) / (n1 + n2 - 2))
    if sp == 0:
        return None
    return float((np.mean(x) - np.mean(y)) / sp)


def d_with_ci(x, y, alpha=0.05, paired=False):
    """Cohen's d with 95% CI via noncentral t. Returns dict or None."""
    if not HAVE_SCIPY:
        return None
    d = cohens_d_from(x, y, paired)
    if d is None:
        return {"d": None, "d_ci_lo": None, "d_ci_hi": None, "t_obs": None, "df": None}
    if paired:
        n = len(x)
        v = 1.0 / n + d * d / (2.0 * n)
        df = n - 1
    else:
        n1, n2 = len(x), len(y)
        v = (n1 + n2) / (n1 * n2) + d * d / (2.0 * (n1 + n2))
        df = n1 + n2 - 2
    t_obs = d / math.sqrt(v)

    def f_hi(ncp):
        return st.nct.ppf(alpha / 2, df, ncp) - t_obs

    def f_lo(ncp):
        return st.nct.ppf(1 - alpha / 2, df, ncp) - t_obs

    ncp_hi = bisect_root(f_hi, -1000.0, 1000.0)
    ncp_lo = bisect_root(f_lo, -1000.0, 1000.0)
    ci_hi = ncp_hi * math.sqrt(v) if ncp_hi is not None else None
    ci_lo = ncp_lo * math.sqrt(v) if ncp_lo is not None else None
    return {"d": d, "d_ci_lo": ci_lo, "d_ci_hi": ci_hi, "t_obs": t_obs, "df": df}


def hedges_g(d, n1, n2):
    if d is None:
        return None
    df = n1 + n2 - 2
    if df <= 1:
        return d
    return d * (1.0 - 3.0 / (4.0 * df - 1.0))


def welch_diff_ci(x, y, alpha=0.05):
    nx, ny = len(x), len(y)
    mx, my = np.mean(x), np.mean(y)
    vx, vy = np.var(x, ddof=1), np.var(y, ddof=1)
    se = math.sqrt(vx / nx + vy / ny)
    num = (vx / nx + vy / ny) ** 2
    den = (vx / nx) ** 2 / (nx - 1) + (vy / ny) ** 2 / (ny - 1)
    df = num / den if den > 0 else float("inf")
    if HAVE_SCIPY:
        tcrit = st.t.ppf(1 - alpha / 2, df) if math.isfinite(df) else st.norm.ppf(1 - alpha / 2)
    else:
        tcrit = 1.96
    return {
        "diff": float(mx - my), "se": float(se), "df": float(df),
        "ci_lo": float((mx - my) - tcrit * se), "ci_hi": float((mx - my) + tcrit * se),
    }


def rank_biserial(u, n1, n2):
    return 1.0 - 2.0 * u / (n1 * n2)


def hl_estimate(x, y):
    """Hodges-Lehmann shift of x - y and approximate 95% CI."""
    diffs = sorted([float(a - b) for a in x for b in y])
    n = len(diffs)
    if n == 0:
        return None, None, None
    m = n // 2
    est = diffs[m] if n % 2 else 0.5 * (diffs[m - 1] + diffs[m])
    z = 1.959964
    n1, n2 = len(x), len(y)
    C = n1 * n2 / 2.0 - z * math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12.0)
    k = int(math.floor(C + 0.5))
    if k < 1:
        k = 1
    lo = diffs[k - 1] if k - 1 < n else diffs[-1]
    hi = diffs[n - k] if n - k >= 0 else diffs[0]
    return float(est), float(lo), float(hi)


def eta2_ci(F, df1, df2, alpha=0.05):
    if not HAVE_SCIPY:
        return None, None

    def f_hi(ncp):
        return st.ncf.ppf(alpha / 2, df1, df2, ncp) - F

    def f_lo(ncp):
        return st.ncf.ppf(1 - alpha / 2, df1, df2, ncp) - F

    ncp_hi = bisect_root(f_hi, 0.0, 1e7)
    ncp_lo = bisect_root(f_lo, -1e5, 1e7)
    if ncp_lo is not None and ncp_lo < 0:
        ncp_lo = 0.0
    lo = ncp_lo / (ncp_lo + df1 + df2 + 1.0) if ncp_lo is not None else None
    hi = ncp_hi / (ncp_hi + df1 + df2 + 1.0) if ncp_hi is not None else None
    return lo, hi


def holm(pvals):
    """Holm-Bonferroni adjusted p-values (order preserved)."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    prev = 0.0
    for rank, i in enumerate(order):
        cand = pvals[i] * (m - rank)
        prev = max(prev, cand)
        adj[i] = min(1.0, prev)
    return adj


def dunn_pairs(groups):
    """Dunn post-hoc (rank-based) with tie correction; returns list of
    (i, j, z, p) for all pairs."""
    sizes = [len(g) for g in groups]
    allv = np.concatenate([np.asarray(g, float) for g in groups])
    N = len(allv)
    ranks = rankdata(allv)
    counts = {}
    for r in ranks:
        counts[int(r)] = counts.get(int(r), 0) + 1
    T = sum(c ** 3 - c for c in counts.values() if c > 1)
    mean_ranks = []
    off = 0
    for g in groups:
        mean_ranks.append(float(np.mean(ranks[off:off + len(g)])))
        off += len(g)
    denom = (N * (N + 1) / 12.0) - (T / (12.0 * (N - 1))) if N > 1 else 1.0
    pairs = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            se = math.sqrt(denom * (1.0 / sizes[i] + 1.0 / sizes[j]))
            z = (mean_ranks[i] - mean_ranks[j]) / se if se > 0 else 0.0
            p = 2.0 * (1.0 - st.norm.cdf(abs(z)))
            pairs.append((i, j, float(z), float(p)))
    return pairs


def tukey_pairs(groups, alpha=0.05):
    if not HAVE_SCIPY or not hasattr(st, "tukey_hsd"):
        return None
    res = st.tukey_hsd(*groups)
    pairs = []
    k = len(groups)
    try:
        ci = res.confidence_interval(alpha)
        lo, hi = ci.low, ci.high
    except Exception:
        lo = hi = None
    for i in range(k):
        for j in range(i + 1, k):
            pairs.append({
                "i": i, "j": j,
                "mean_diff": float(res.statistic[i, j]),
                "p": float(res.pvalue[i, j]),
                "ci_lo": float(lo[i, j]) if lo is not None else None,
                "ci_hi": float(hi[i, j]) if hi is not None else None,
            })
    return pairs


def pearson_ci(r, n, alpha=0.05):
    if r is None or n <= 3 or abs(r) >= 1.0:
        return None, None
    z = math.atanh(r)
    se = 1.0 / math.sqrt(n - 3)
    zcrit = st.norm.ppf(1 - alpha / 2)
    return float(math.tanh(z - zcrit * se)), float(math.tanh(z + zcrit * se))


# ----------------------------------------------------------------------------
# material loading
# ----------------------------------------------------------------------------

def load_material(spec, base_dir, plan, warnings):
    """Loads one material; returns dict with meta + rows (list of dicts)."""
    path = spec.get("path")
    if not os.path.isabs(path):
        path = os.path.join(base_dir, path)
    kind = spec.get("kind", "csv").lower()
    rows_raw = []      # list of dict raw->string
    header = None
    if kind in ("csv", "tsv"):
        text = read_text(path)
        delim = sniff_delim(text, spec.get("sep_hint") or ("\t" if kind == "tsv" else None))
        parsed = parse_csv_like(text, delim, spec.get("encoding_hint"))
    elif kind == "xlsx":
        parsed = None
        if HAVE_PANDAS:
            try:
                df = pd.read_excel(path, sheet_name=spec.get("sheet") or 0, header=None)
                parsed = [[("" if pd.isna(v) else str(v)) for v in row] for row in df.values.tolist()]
            except Exception as e:
                warnings.append("xlsx %s: pandas 读取失败（%s），尝试标准库兜底" % (path, e))
        if parsed is None:
            warnings.append("xlsx %s: 使用标准库 zipfile/XML 兜底解析" % os.path.basename(path))
            parsed = read_xlsx_stdlib(path, int(spec.get("sheet") or 0))
    elif kind == "sqlite":
        raise RuntimeError(
            "material '%s' is sqlite: declare SQL in plan.queries to extract tables" % spec.get("id"))
    else:
        raise RuntimeError("unsupported material kind '%s' for %s" % (kind, spec.get("id")))

    header_row = spec.get("header_row", 0)
    if header_row is None:
        ncol = max(len(r) for r in parsed) if parsed else 0
        header = ["col_%d" % i for i in range(ncol)]
        body = parsed
    else:
        if not parsed:
            header, body = [], []
        else:
            header = parsed[header_row]
            body = parsed[header_row + 1:]
    colspecs = {c.get("raw"): c for c in spec.get("columns", [])}
    colmap = {c.get("raw"): c.get("field", c.get("raw")) for c in spec.get("columns", [])}
    drop = set(spec.get("drop_columns", []))

    for i, row in enumerate(body):
        d = {}
        for j, name in enumerate(header):
            if name in drop:
                continue
            val = row[j] if j < len(row) else ""
            d[name] = val
        d["_src_row"] = i + (header_row + 2 if header_row is not None else 1)
        rows_raw.append(d)
    sha = None
    try:
        import hashlib
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        sha = h.hexdigest()
    except Exception:
        sha = None
    return {
        "id": spec.get("id"), "path": path, "kind": kind, "header": header,
        "rows_raw": rows_raw, "colspecs": colspecs, "colmap": colmap, "spec": spec,
        "sha256": sha,
    }


def build_clean(material, plan, warnings, change_log):
    """Applies column mapping, missing/coercion/unit/QC marking, dedup,
    outlier labelling. Returns cleaned row list and quality counters."""
    spec = material["spec"]
    colspecs = material["colspecs"]
    colmap = material["colmap"]
    rows_raw = material["rows_raw"]

    field_type = {}
    field_unit = {}
    qc_spec = {}
    markers_spec = {}
    for c in spec.get("columns", []):
        f = c.get("field", c.get("raw"))
        field_type[f] = c.get("type", "numeric")
        field_unit[f] = c.get("unit")
        qc_spec[f] = c.get("qc_range")
        markers_spec[f] = set(MISSING_MARKERS) | {str(m).lower() for m in c.get("missing_markers", [])}

    quality = {}
    for c in spec.get("columns", []):
        f = c.get("field", c.get("raw"))
        quality[f] = {"type": field_type[f], "unit": field_unit[f], "n_missing": 0,
                      "n_outlier": 0, "n_qc": 0, "n_coerce_fail": 0, "n_converted": 0}

    rows = []
    seen_keys = set()
    dup_group_counts = {}
    dedup = spec.get("dedup") or {}
    dedup_keys = dedup.get("keys") or None
    keep = dedup.get("keep", "first")
    dup_reason = dedup.get("reason", "整行完全一致视为重复记录")
    if dedup_keys:
        all_fields = set()
        for raw in rows_raw:
            for rawname in raw:
                if not rawname.startswith("_"):
                    all_fields.add(colmap.get(rawname, rawname))
        missing_dk = [k for k in dedup_keys if k not in all_fields]
        if missing_dk:
            warnings.append("material %s: dedup.keys 中的 %s 不在列中，已回退为整行去重"
                            % (material["id"], missing_dk))
            dedup_keys = None
    dedup_enabled = bool(dedup.get("enabled", True)) and str(keep).lower() not in (
        "all", "none", "keep_all", "false", "off")

    for raw in rows_raw:
        row = {"_src_row": raw.get("_src_row"), "_status": [], "_keep": True}
        for rawname, val in raw.items():
            if rawname.startswith("_"):
                continue
            field = colmap.get(rawname, rawname)
            if field is None:
                continue
            ftype = field_type.get(field, "numeric")
            sval = val if isinstance(val, str) else ("" if val is None else str(val))
            sval_l = sval.strip()
            is_missing = sval_l.lower() in markers_spec.get(field, MISSING_MARKERS)
            if is_missing:
                row[field] = None
                row["_status"].append("missing:" + field)
                quality[field]["n_missing"] += 1
                change_log.append({"rule_id": "MISS-1", "material": material["id"],
                                   "field": field, "src_row": raw.get("_src_row"),
                                   "original": sval, "new": "", "action": "missing_marked",
                                   "reason": "命中缺失占位符约定", "formula": ""})
                continue
            if ftype == "numeric":
                cspec = colspecs.get(rawname, {})
                sval2 = sval
                stripped_unit = None
                m = re.match(r"^([-+]?\d[\d,\.]*)\s*([A-Za-zµΩ%]+)\s*$", sval)
                if m and sval.strip()[0] not in "<>≥≤~":
                    sval2 = m.group(1)
                    stripped_unit = m.group(2)
                v = coerce_number(sval2, percent=bool(cspec.get("percent")))
                if v is not None and stripped_unit and stripped_unit != "%":
                    change_log.append({"rule_id": "UNIT-0", "material": material["id"],
                                       "field": field, "src_row": raw.get("_src_row"),
                                       "original": sval, "new": str(v), "action": "unit_suffix_stripped",
                                       "reason": "按字典：尾部单位后缀不影响数值语义，剥离后缀 '%s'" % stripped_unit,
                                       "formula": "new = 数值前缀"})
                if v is None:
                    row[field] = None
                    row["_status"].append("coercion_failed:" + field)
                    quality[field]["n_coerce_fail"] += 1
                    change_log.append({"rule_id": "COERCE-1", "material": material["id"],
                                       "field": field, "src_row": raw.get("_src_row"),
                                       "original": sval, "new": "", "action": "coercion_failed",
                                       "reason": "非数值内容，按缺失标记并留待人工确认", "formula": ""})
                    continue
                conv_factor = cspec.get("convert_factor")
                if conv_factor:
                    orig = v
                    v = v * float(conv_factor)
                    row["_status"].append("converted:" + field)
                    quality[field]["n_converted"] += 1
                    change_log.append({"rule_id": "UNIT-1", "material": material["id"],
                                       "field": field, "src_row": raw.get("_src_row"),
                                       "original": str(orig), "new": str(v), "action": "unit_converted",
                                       "reason": "按计划换算因子转换单位到 %s" % (cspec.get("convert_to_unit") or "目标单位"),
                                       "formula": "new = old * %s" % conv_factor})
                qc = qc_spec.get(field)
                if qc and qc[0] is not None and v < qc[0] or qc and qc[1] is not None and v > qc[1]:
                    row["_status"].append("qc_violation:" + field)
                    quality[field]["n_qc"] += 1
                    change_log.append({"rule_id": "QC-1", "material": material["id"],
                                       "field": field, "src_row": raw.get("_src_row"),
                                       "original": str(v), "new": str(v), "action": "qc_flagged",
                                       "reason": spec.get("qc_note") or "超出质控范围，仅标记不删除", "formula": ""})
                row[field] = v
            else:
                if sval != sval.strip():
                    change_log.append({"rule_id": "TRIM-1", "material": material["id"],
                                       "field": field, "src_row": raw.get("_src_row"),
                                       "original": sval, "new": sval.strip(), "action": "trimmed",
                                       "reason": "分类标签去除首尾空白", "formula": ""})
                row[field] = sval.strip()
        # dedup
        if dedup_enabled and dedup_keys:
            key_vals = [row.get(k) for k in dedup_keys]
            if any(kv is None for kv in key_vals):
                warnings.append("material %s: 行 %s 主键含缺失，跳过重复判定"
                                % (material["id"], raw.get("_src_row")))
            else:
                key = tuple(key_vals)
                if key in seen_keys:
                    row["_keep"] = False
                    row["_status"].append("duplicate")
                    dup_group_counts[key] = dup_group_counts.get(key, 0) + 1
                    change_log.append({"rule_id": "DEDUP-1", "material": material["id"],
                                       "field": ",".join(dedup_keys), "src_row": raw.get("_src_row"),
                                       "original": str(key), "new": "", "action": "duplicate_dropped",
                                       "reason": dup_reason + "（keep=%s）" % keep, "formula": ""})
                else:
                    seen_keys.add(key)
        elif dedup_enabled:
            key = tuple(sorted((k, row[k]) for k in row if not k.startswith("_")))
            if key in seen_keys:
                row["_keep"] = False
                row["_status"].append("duplicate")
                dup_group_counts[key] = dup_group_counts.get(key, 0) + 1
                change_log.append({"rule_id": "DEDUP-1", "material": material["id"],
                                   "field": "(整行)", "src_row": raw.get("_src_row"),
                                   "original": "", "new": "", "action": "duplicate_dropped",
                                   "reason": dup_reason + "（keep=%s）" % keep, "formula": ""})
            else:
                seen_keys.add(key)
        rows.append(row)

    # outlier labelling on kept, valid numeric values
    for c in spec.get("columns", []):
        f = c.get("field", c.get("raw"))
        if field_type.get(f) != "numeric":
            continue
        vals = [r[f] for r in rows if r["_keep"] and f in r and r[f] is not None]
        if len(vals) < 5:
            continue
        arr = np.asarray(vals, float)
        q1, q3 = np.quantile(arr, [0.25, 0.75])
        iqr = q3 - q1
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - med)))
        mad_hi = med + 3.0 * 1.4826 * mad
        mad_lo = med - 3.0 * 1.4826 * mad
        for r in rows:
            if not r["_keep"] or f not in r or r[f] is None:
                continue
            v = r[f]
            if v < lo or v > hi:
                r["_status"].append("outlier:" + f)
                quality[f]["n_outlier"] += 1
                change_log.append({"rule_id": "OUTLIER-1", "material": material["id"],
                                   "field": f, "src_row": r["_src_row"],
                                   "original": str(v), "new": str(v), "action": "outlier_marked",
                                   "reason": "超出 Tukey 1.5×IQR 界 [%s, %s]（且 3×MAD 界 [%s, %s]），仅标记不删除"
                                             % (fmt(lo), fmt(hi), fmt(mad_lo), fmt(mad_hi)), "formula": ""})

    # v2: kept-row missing counts/rates, duplicate group structure, near-duplicates
    kept = [r for r in rows if r.get("_keep", True)]
    n_kept = len(kept)
    for f in quality:
        miss_kept = sum(1 for r in kept if r.get(f) is None)
        quality[f]["n_missing_kept"] = miss_kept
        quality[f]["missing_rate"] = round(miss_kept / n_kept, 4) if n_kept else 0.0
        quality[f]["n_kept_values"] = n_kept - miss_kept
    dedup_info = {
        "duplicate_groups": len(dup_group_counts),
        "group_sizes": sorted([v + 1 for v in dup_group_counts.values()], reverse=True),
        "max_group_size": max([v + 1 for v in dup_group_counts.values()], default=1),
        "dropped": sum(dup_group_counts.values()),
    }
    norm_seen = {}
    near_dups = []
    for r in kept:
        items = [r.get(k) for k in sorted(r) if not k.startswith("_")]
        nkey = tuple(str(v).strip().lower() if isinstance(v, str) else v for v in items)
        if nkey in norm_seen:
            near_dups.append({"src_row": r.get("_src_row"), "matches_src_row": norm_seen[nkey]})
        else:
            norm_seen[nkey] = r.get("_src_row")
    dedup_info["near_duplicates"] = near_dups

    return rows, quality, dedup_info


def register_query_material(qid, csv_path, rows_data, warnings, dedup_keys=None, dedup_reason=None):
    """Registers a query result as a material-like structure."""
    if not rows_data:
        return None
    header = list(rows_data[0].keys())
    colspecs = []
    for name in header:
        samples = [r.get(name) for r in rows_data[:200]]
        ctype = guess_column_type(samples)
        colspecs.append({"raw": name, "field": name, "type": ctype, "unit": None,
                         "unit_note": "来自 SQL 查询结果，单位以数据字典为准",
                         "convert_factor": None, "percent": False,
                         "qc_range": [None, None], "qc_note": None, "missing_markers": []})
    spec = {"id": qid, "path": csv_path, "kind": "csv", "sep_hint": ",",
            "header_row": None, "columns": colspecs,
            "dedup": {"keys": dedup_keys, "keep": "first",
            "reason": dedup_reason or "查询结果整行重复默认去重（keep first）"},
            "drop_columns": []}
    rows_raw = []
    for i, r in enumerate(rows_data):
        d = {k: ("" if v is None else str(v)) for k, v in r.items()}
        d["_src_row"] = i + 1
        rows_raw.append(d)
    return {"id": qid, "path": csv_path, "kind": "csv", "header": header,
            "rows_raw": rows_raw, "colspecs": {c["raw"]: c for c in colspecs},
            "colmap": {c["raw"]: c["field"] for c in colspecs}, "spec": spec}


def run_queries(plan, materials, work_dir, warnings):
    for q in plan.get("queries", []):
        qid = q.get("id")
        mat = materials.get(q.get("material"))
        if mat is None:
            warnings.append("query %s: material '%s' not found" % (qid, q.get("material")))
            continue
        dbpath = mat["path"]
        try:
            con = sqlite3.connect("file:%s?mode=ro" % dbpath.replace("\\", "/"), uri=True)
            cur = con.cursor()
            cur.execute(q["sql"])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, row)) for row in cur.fetchall()]
            con.close()
            os.makedirs(os.path.join(work_dir, "queries"), exist_ok=True)
            csv_path = os.path.join(work_dir, "queries", qid + ".csv")
            with open(csv_path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(cols)
                for r in rows:
                    w.writerow([r.get(c) for c in cols])
            mat2 = register_query_material(qid, csv_path, rows, warnings,
                                            dedup_keys=q.get("dedup_keys"),
                                            dedup_reason=q.get("dedup_reason"))
            if mat2 is not None:
                materials[qid] = mat2
            warnings.append("query %s: %d 行 → %s" % (qid, len(rows), csv_path))
        except Exception as e:
            warnings.append("query %s failed: %s" % (qid, e))


# ----------------------------------------------------------------------------
# analyses
# ----------------------------------------------------------------------------

def rows_for(materials, material_id, warnings):
    mat = materials.get(material_id)
    if mat is None:
        warnings.append("material '%s' not found" % material_id)
        return None, None, None
    if "clean" not in mat:
        warnings.append("material '%s' has no cleaned rows" % material_id)
        return None, None, None
    return mat, mat["clean"]["rows"], mat["clean"]["quality"]


def get_kept_valid(rows, var, group_col=None, group=None):
    out = []
    for r in rows:
        if not r.get("_keep", True):
            continue
        if group_col is not None:
            if r.get(group_col) != group:
                continue
        if var in r and r[var] is not None:
            out.append(r)
    return out


def shapiro_check(arr, warnings, label):
    n = len(arr)
    if not HAVE_SCIPY:
        return None
    if n < 3:
        warnings.append("%s: n=%d <3，跳过 Shapiro" % (label, n))
        return None
    if n > 5000:
        warnings.append("%s: n=%d >5000，跳过 Shapiro（按大样本 CLT 处理）" % (label, n))
        return None
    W, p = st.shapiro(arr)
    return {"W": float(W), "p": float(p), "n": n}


def n_chain_for(mat, var, group_col=None, group=None):
    rows = mat["clean"]["rows"]
    kept = [r for r in rows if r.get("_keep", True)]
    if group_col is not None:
        kept = [r for r in kept if r.get(group_col) == group]
    n_valid = sum(1 for r in kept if r.get(var) is not None)
    return {"rows_input": len(rows), "rows_after_dedup": len(kept),
            "n_valid_for_var": n_valid,
            "n_missing_after_dedup": len(kept) - n_valid}


def analysis_describe(a, materials, warnings, digits, conf=0.95, seed=42, bootstrap_n=2000):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    var = a.get("var")
    by = a.get("by_group")
    groups = a.get("groups")
    qinfo = quality.get(var, {})
    ftype = mat["clean"]["columns"].get(var, {}).get("type", "numeric")
    unit = mat["clean"]["columns"].get(var, {}).get("unit")
    result = {"kind": "describe", "var": var, "unit": unit, "type": ftype, "by_group": by,
              "confidence_level": conf,
              "quantile_method": "linear (type 7)", "sd_denominator": "n-1"}
    miss_rate = qinfo.get("missing_rate", 0.0)
    if miss_rate > 0.5:
        result["high_missing"] = True
        warnings.append("describe %s: %s 去重后缺失率 %.1f%% > 50%%，标记待人工确认"
                        % (a.get("id"), var, 100 * miss_rate))
    if ftype == "date":
        vals = [str(r[var]) for r in rows if r.get("_keep", True) and r.get(var) is not None]
        result["n"] = len(vals)
        result["n_missing"] = qinfo.get("n_missing_kept", 0)
        result["missing_rate"] = miss_rate
        if vals:
            result["min"] = min(vals)
            result["max"] = max(vals)
        result["status"] = "success"
        return result
    if ftype == "numeric":
        def stats_for(sub):
            vals = [r[var] for r in sub]
            n = len(vals)
            if n == 0:
                return None
            arr = np.asarray(vals, float)
            sd = float(np.std(arr, ddof=1)) if n > 1 else None
            sk, ku = skew_kurt(arr)
            out = {"n": n, "mean": float(np.mean(arr)), "sd": sd,
                   "median": float(np.median(arr)), "q1": float(np.quantile(arr, 0.25)),
                   "q3": float(np.quantile(arr, 0.75)),
                   "iqr": float(np.quantile(arr, 0.75) - np.quantile(arr, 0.25)),
                   "min": float(np.min(arr)), "max": float(np.max(arr)),
                   "skew": sk, "kurtosis": ku,
                   "constant": bool(sd == 0) if sd is not None else False,
                   "winsorized_mean_10": winsorized_mean(arr, 0.1),
                   "n_outlier_flagged": sum(1 for r in sub
                                            if ("outlier:" + var) in r.get("_status", []))}
            if sd is not None and sd > 0 and HAVE_SCIPY:
                tcrit = st.t.ppf(1 - (1 - conf) / 2.0, n - 1)
                se = sd / math.sqrt(n)
                out["mean_ci_lo"] = float(out["mean"] - tcrit * se)
                out["mean_ci_hi"] = float(out["mean"] + tcrit * se)
            else:
                out["mean_ci_lo"] = out["mean_ci_hi"] = None
            lo, hi = bootstrap_median_ci(arr, bootstrap_n, seed, 1 - conf)
            out["median_ci_lo"], out["median_ci_hi"] = lo, hi
            return out
        if by:
            gvals = groups if groups else sorted({r.get(by) for r in rows if r.get(by) is not None})
            result["groups"] = {}
            for g in gvals:
                sub = get_kept_valid(rows, var, by, g)
                s = stats_for(sub)
                if s is not None:
                    s["n_missing"] = sum(1 for r in rows if r.get("_keep", True)
                                         and r.get(by) == g and r.get(var) is None)
                    result["groups"][str(g)] = s
            overall = stats_for(get_kept_valid(rows, var))
            if overall is not None:
                overall["n_missing"] = qinfo.get("n_missing_kept", 0)
                result["overall"] = overall
        else:
            overall = stats_for(get_kept_valid(rows, var))
            if overall is not None:
                overall["n_missing"] = qinfo.get("n_missing_kept", 0)
            result["overall"] = overall
        result["n_chain"] = n_chain_for(mat, var)
    else:
        z = norm_z(conf)

        def freq_block(vals):
            freq = {}
            for v in vals:
                freq[str(v)] = freq.get(str(v), 0) + 1
            total = len(vals)
            block = {}
            for k, c in sorted(freq.items(), key=lambda kv: -kv[1]):
                lo, hi = wilson_ci(c, total, z)
                block[k] = {"count": c,
                            "percent": round(100.0 * c / total, digits) if total else None,
                            "ci_lo": lo, "ci_hi": hi}
            return block, total

        if by:
            gvals = groups if groups else sorted({r.get(by) for r in rows if r.get(by) is not None})
            result["groups"] = {}
            for g in gvals:
                vals = [r[var] for r in rows if r.get("_keep", True)
                        and r.get(by) == g and r.get(var) is not None]
                block, total = freq_block(vals)
                result["groups"][str(g)] = {
                    "n": total,
                    "n_missing": sum(1 for r in rows if r.get("_keep", True)
                                     and r.get(by) == g and r.get(var) is None),
                    "frequencies": block}
        vals = [r[var] for r in rows if r.get("_keep", True) and r.get(var) is not None]
        block, total = freq_block(vals)
        result["frequencies"] = block
        result["n"] = total
        result["n_missing"] = qinfo.get("n_missing_kept", 0)
        result["missing_rate"] = miss_rate
        result["ci_method"] = "Wilson"
    result["status"] = "success"
    return result


def _two_group_core(x, y, alpha=0.05, bootstrap_n=2000, seed=42, label="", g1_label="g1", g2_label="g2"):
    """Full two-group unpaired comparison: assumptions → test → effect sizes."""
    trail = {"shapiro": {}, "levene": None}
    for name, arr, glab in (("g1", x, g1_label), ("g2", y, g2_label)):
        sc = shapiro_check(np.asarray(arr, float), [], "%s %s" % (label, glab))
        trail["shapiro"][name] = sc
    W, p = st.levene(x, y, center="median")
    trail["levene"] = {"W": float(W), "p": float(p)}
    n1, n2 = len(x), len(y)
    g1_ok = trail["shapiro"]["g1"] is None or trail["shapiro"]["g1"]["p"] >= alpha
    g2_ok = trail["shapiro"]["g2"] is None or trail["shapiro"]["g2"]["p"] >= alpha
    all_normal = g1_ok and g2_ok
    levene_ok = p >= alpha
    any_small = n1 < 30 or n2 < 30
    if all_normal and levene_ok:
        t = st.ttest_ind(x, y, equal_var=True)
        method, reason = "student_t", "两组正态、方差齐 → Student t"
        test = {"stat": float(t.statistic), "df": int(t.df), "p": float(t.pvalue)}
    elif all_normal:
        t = st.ttest_ind(x, y, equal_var=False)
        method, reason = "welch_t", "两组正态、方差不齐 → Welch t"
        test = {"stat": float(t.statistic), "df": float(t.df), "p": float(t.pvalue)}
    elif any_small:
        u = st.mannwhitneyu(x, y, alternative="two-sided")
        method, reason = "mann_whitney", "存在非正态小样本组 → Mann–Whitney U"
        test = {"stat": float(u.statistic), "p": float(u.pvalue)}
    else:
        t = st.ttest_ind(x, y, equal_var=False)
        method, reason = "welch_t", "非正态但各组 n≥30 → Welch t（CLT 依据）"
        test = {"stat": float(t.statistic), "df": float(t.df), "p": float(t.pvalue)}
    dres = d_with_ci(x, y, alpha, paired=False)
    d = dres.get("d")
    g = hedges_g(d, n1, n2)
    gci_lo = dres.get("d_ci_lo") * (g / d) if d and dres.get("d_ci_lo") is not None else None
    gci_hi = dres.get("d_ci_hi") * (g / d) if d and dres.get("d_ci_hi") is not None else None
    if method == "student_t":
        # CI 与检验同源：合并方差标准误 + df=n1+n2-2
        s1, s2 = float(np.std(x, ddof=1)), float(np.std(y, ddof=1))
        sp = math.sqrt(((n1 - 1) * s1 * s1 + (n2 - 1) * s2 * s2) / (n1 + n2 - 2))
        se_m = sp * math.sqrt(1.0 / n1 + 1.0 / n2)
        df_m = n1 + n2 - 2
        tcrit_m = st.t.ppf(1 - alpha / 2, df_m)
        diff_m = float(np.mean(x) - np.mean(y))
        wci = {"diff": diff_m, "se": se_m, "df": float(df_m),
               "ci_lo": diff_m - tcrit_m * se_m, "ci_hi": diff_m + tcrit_m * se_m}
    else:
        wci = welch_diff_ci(x, y, alpha)
    effect = {"mean_diff": wci["diff"], "mean_diff_ci_lo": wci["ci_lo"],
              "mean_diff_ci_hi": wci["ci_hi"], "cohens_d": d,
              "cohens_d_ci_lo": dres.get("d_ci_lo"), "cohens_d_ci_hi": dres.get("d_ci_hi"),
              "hedges_g": g, "hedges_g_ci_lo": gci_lo, "hedges_g_ci_hi": gci_hi,
              "direction": "g1_minus_g2（差值=组1−组2；负值表示组1小于组2）",
              "cohens_d_magnitude": magnitude_benchmark("d", d)}
    if method == "mann_whitney":
        rb = rank_biserial(u.statistic, n1, n2)
        effect["rank_biserial"] = rb
        effect["rank_biserial_magnitude"] = magnitude_benchmark("rank_biserial", rb)
        est, lo, hi = hl_estimate(np.asarray(x, float), np.asarray(y, float))
        effect["hl_shift"], effect["hl_ci_lo"], effect["hl_ci_hi"] = est, lo, hi

        def _rb_stat(rng):
            i = rng.integers(0, n1, n1)
            j = rng.integers(0, n2, n2)
            return rank_biserial(st.mannwhitneyu(x[i], y[j], alternative="two-sided").statistic,
                                 n1, n2)
        lo2, hi2 = boot_ci(_rb_stat, bootstrap_n, seed, alpha)
        effect["rank_biserial_ci_lo"], effect["rank_biserial_ci_hi"] = lo2, hi2
        cons = ci_p_consistent(lo, hi, test.get("p"), alpha)
        cons_basis = "Hodges–Lehmann 位移 CI"
    else:
        cons = ci_p_consistent(effect["mean_diff_ci_lo"], effect["mean_diff_ci_hi"],
                               test.get("p"), alpha)
        cons_basis = "均值差 CI"
    return {"method_trail": trail,
            "decision": {"method": method, "reason": reason},
            "test": test, "effect": effect, "n1": n1, "n2": n2,
            "consistency": {"ci_excludes_zero_iff_p_lt_alpha": cons, "basis": cons_basis,
                            "alpha": alpha}}


def _k_group_core(ugroups, gnames, alpha=0.05, bootstrap_n=2000, seed=42, label=""):
    """k>=3 unpaired comparison: assumptions -> overall test -> post-hoc -> effects."""
    trail = {"shapiro": {}, "levene": None}
    normal_ok = {}
    for g in gnames:
        sc = shapiro_check(np.asarray(ugroups[g], float), [], "%s group=%s" % (label, g))
        trail["shapiro"][g] = sc
        normal_ok[g] = (sc is None) or (sc["p"] >= alpha)
    W, p = st.levene(*[ugroups[g] for g in gnames], center="median")
    trail["levene"] = {"W": float(W), "p": float(p)}
    levene_ok = (p >= alpha)
    all_normal = all(normal_ok.values())
    k = len(gnames)
    arrs = [np.asarray(ugroups[g], float) for g in gnames]
    N = sum(len(a) for a in arrs)

    def _classic_effects():
        F0 = st.f_oneway(*arrs)
        grand = np.concatenate(arrs)
        ss_total = float(((grand - grand.mean()) ** 2).sum())
        ss_within = float(sum(((a - a.mean()) ** 2).sum() for a in arrs))
        ss_between = ss_total - ss_within
        df_b = k - 1
        df_w = N - k
        eta2 = ss_between / ss_total if ss_total > 0 else None
        ms_w = ss_within / df_w if df_w > 0 else None
        omega2 = (ss_between - df_b * ms_w) / (ss_total + ms_w) if ms_w is not None else None
        eta_lo, eta_hi = eta2_ci(float(F0.statistic), df_b, df_w, alpha) if HAVE_SCIPY else (None, None)
        return {"eta2": eta2, "eta2_ci_lo": eta_lo, "eta2_ci_hi": eta_hi, "omega2": omega2,
                "eta2_magnitude": magnitude_benchmark("eta2", eta2),
                "omega2_magnitude": magnitude_benchmark("omega2", omega2)}

    if all_normal and levene_ok:
        F = st.f_oneway(*arrs)
        method, reason = "anova", "各组正态、方差齐 → 单因素 ANOVA"
        test = {"stat": float(F.statistic), "df_between": int(k - 1),
                "df_within": int(N - k), "p": float(F.pvalue)}
        effect = _classic_effects()
        ph = tukey_pairs(arrs, alpha)
        if ph is None:
            posthoc = dunn_with_effects(arrs, gnames, alpha)
            posthoc_method = "dunn_holm"
        else:
            posthoc = [{"g1": str(gnames[x["i"]]), "g2": str(gnames[x["j"]]),
                        "mean_diff": x["mean_diff"], "p_tukey": x["p"],
                        "ci_lo": x["ci_lo"], "ci_hi": x["ci_hi"]} for x in ph]
            posthoc_method = "tukey_hsd"
    elif all_normal and not levene_ok:
        wa = welch_anova(arrs)
        if wa is None:
            method = "welch_anova"
            reason = "各组正态、方差不齐 → Welch ANOVA（退化，见 null 字段）"
            test = {"stat": None, "df1": k - 1, "df2": None, "p": None}
        else:
            method = "welch_anova"
            reason = "各组正态、方差不齐 → Welch ANOVA"
            test = {"stat": wa["stat"], "df1": wa["df1"], "df2": wa["df2"], "p": wa["p"]}
        effect = _classic_effects()
        effect["eta2_note"] = "η²/ω² 为经典 SS 口径（描述性）；CI 基于经典 F 的非中心 F 反解"
        posthoc = games_howell(arrs, gnames, alpha)
        posthoc_method = "games_howell"
    else:
        H = st.kruskal(*arrs)
        method, reason = "kruskal_wallis", "正态性/方差齐性不满足或样本量小 → Kruskal–Wallis"
        test = {"stat": float(H.statistic), "df": int(k - 1), "p": float(H.pvalue)}
        eta_h = (float(H.statistic) - (k - 1)) / (N - k) if N > k else None
        eps2 = float(H.statistic) / (N - 1) if N > 1 else None
        lo, hi = eta2_h_boot_ci(arrs, bootstrap_n, seed, alpha)
        effect = {"eta2_H": eta_h, "eta2_H_ci_lo": lo, "eta2_H_ci_hi": hi,
                  "eta2_H_magnitude": magnitude_benchmark("eta2_h", eta_h),
                  "epsilon2": eps2}
        posthoc = dunn_with_effects(arrs, gnames, alpha)
        posthoc_method = "dunn_holm"
    return {"method_trail": trail, "decision": {"method": method, "reason": reason},
            "test": test, "effect": effect, "posthoc_method": posthoc_method,
            "posthoc": posthoc}


def analysis_compare(a, materials, warnings, digits, conf=0.95, seed=42, bootstrap_n=2000):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    var = a.get("var")
    gcol = a.get("group_col")
    unit = mat["clean"]["columns"].get(var, {}).get("unit")
    alpha = a.get("alpha", round(1.0 - conf, 4))
    paired = bool(a.get("paired"))
    pair_col = a.get("pair_col")
    groups = a.get("groups")
    if groups:
        gvals = [g for g in groups]
    else:
        gvals = sorted({r.get(gcol) for r in rows if r.get(gcol) is not None})
    result = {"kind": "compare_groups", "var": var, "group_col": gcol, "unit": unit,
              "paired": paired, "alpha": alpha, "confidence_level": conf,
              "groups": [str(g) for g in gvals]}

    kept_all = [r for r in rows if r.get("_keep", True)]
    n_var_missing = sum(1 for r in kept_all if r.get(var) is None)
    result["n_chain"] = {"rows_input": len(rows), "rows_after_dedup": len(kept_all),
                         "n_valid_total": len(kept_all) - n_var_missing,
                         "n_missing_after_dedup": n_var_missing}
    if kept_all and (n_var_missing / len(kept_all)) > 0.5:
        result["high_missing"] = True
        warnings.append("compare %s: 变量 %s 去重后缺失率 %.1f%% > 50%%，仅用有效样本计算，结果不确定性高"
                        % (a.get("id"), var, 100.0 * n_var_missing / len(kept_all)))

    subsets = {}
    for g in gvals:
        sub = get_kept_valid(rows, var, gcol, g)
        subsets[str(g)] = [r[var] for r in sub]
    result["n_per_group"] = {g: len(v) for g, v in subsets.items()}
    result["n_missing_per_group"] = {
        str(g): sum(1 for r in rows if r.get("_keep", True) and r.get(gcol) == g and r.get(var) is None)
        for g in gvals}
    small = [g for g in gvals if len(subsets[str(g)]) < 3]
    if small:
        warnings.append("compare %s: 组 %s n<3" % (a.get("id"), small))
    if any(len(subsets[str(g)]) == 0 for g in gvals):
        result["status"] = "failed"
        result["reason"] = "存在空组（有效样本 0）"
        return result
    usable = {g: subsets[str(g)] for g in gvals if len(subsets[str(g)]) >= 2}
    if len(usable) < 2:
        result["status"] = "failed"
        result["reason"] = "少于 2 个组有足够样本量"
        return result

    constant_groups = [g for g, v in usable.items()
                       if float(np.std(np.asarray(v, float))) == 0.0]
    if constant_groups:
        warnings.append("compare %s: 组 %s 方差为 0（常数），相关检验结果需人工确认"
                        % (a.get("id"), constant_groups))

    gnames = list(usable.keys())
    if paired:
        if len(gnames) != 2:
            result["status"] = "failed"
            result["reason"] = "配对比较需要恰好 2 组"
            return result
        x, y = usable[gnames[0]], usable[gnames[1]]
        n_pair_excluded = 0
        if pair_col:
            px = {r[pair_col]: r[var] for r in get_kept_valid(rows, var, gcol, gnames[0])
                  if r.get(pair_col) is not None}
            py = {r[pair_col]: r[var] for r in get_kept_valid(rows, var, gcol, gnames[1])
                  if r.get(pair_col) is not None}
            common = sorted(set(px) & set(py))
            n_pair_excluded = (len(px) + len(py)) - 2 * len(common)
            x = [px[k] for k in common]
            y = [py[k] for k in common]
        else:
            n = min(len(x), len(y))
            x, y = x[:n], y[:n]
        result["n_pairs"] = len(x)
        if pair_col:
            result["n_pair_excluded_unmatched"] = n_pair_excluded
        if len(x) < 2:
            result["status"] = "failed"
            result["reason"] = "配对样本不足（n<2）"
            return result
        dif = np.asarray(x, float) - np.asarray(y, float)
        sc = shapiro_check(dif, warnings, "%s paired diffs" % var)
        trail = {"shapiro": {}, "levene": None, "paired_diff_shapiro": sc}
        md = float(dif.mean())
        sd_d = float(dif.std(ddof=1))
        se_d = sd_d / math.sqrt(len(dif)) if sd_d > 0 else None
        tcrit = st.t.ppf(1 - (1 - conf) / 2.0, len(dif) - 1) if HAVE_SCIPY else 1.96
        diff_ci_lo = md - tcrit * se_d if se_d is not None else None
        diff_ci_hi = md + tcrit * se_d if se_d is not None else None
        decision_reason = None
        if HAVE_SCIPY and sd_d > 0:
            if sc is None or sc["p"] >= alpha:
                t = st.ttest_rel(x, y)
                method = "paired_t"
                dres = d_with_ci(np.asarray(x, float), np.asarray(y, float), alpha, paired=True)
                effect = {"mean_diff": md, "mean_diff_ci_lo": diff_ci_lo,
                          "mean_diff_ci_hi": diff_ci_hi,
                          "dz": dres.get("d"), "dz_ci_lo": dres.get("d_ci_lo"),
                          "dz_ci_hi": dres.get("d_ci_hi"),
                          "dz_magnitude": magnitude_benchmark("d", dres.get("d")),
                          "direction": "g1_minus_g2（配对差值=组1−组2）"}
                test = {"stat": float(t.statistic), "df": int(t.df), "p": float(t.pvalue)}
                cons = ci_p_consistent(diff_ci_lo, diff_ci_hi, test["p"], alpha)
                cons_basis = "配对差值均值 CI"
                decision_reason = "配对设计：差值正态性 %s → paired_t" % (
                    fmt_p(sc["p"]) if sc else "跳过")
            else:
                w = st.wilcoxon(x, y)
                method = "wilcoxon"
                W, n = float(w.statistic), len(x)
                denom = n * (n + 1) / 2.0
                r_paired = 1.0 - 2.0 * min(W, denom - W) / denom

                def _rp(rng):
                    idx = rng.integers(0, n, n)
                    ww = float(st.wilcoxon(np.asarray(x, float)[idx],
                                           np.asarray(y, float)[idx]).statistic)
                    return 1.0 - 2.0 * min(ww, denom - ww) / denom
                rlo, rhi = boot_ci(_rp, bootstrap_n, seed, alpha)
                effect = {"mean_diff": md, "mean_diff_ci_lo": diff_ci_lo,
                          "mean_diff_ci_hi": diff_ci_hi,
                          "matched_rank_biserial": r_paired,
                          "matched_rank_biserial_ci_lo": rlo,
                          "matched_rank_biserial_ci_hi": rhi,
                          "matched_rank_biserial_magnitude":
                              magnitude_benchmark("matched_rank_biserial", r_paired),
                          "direction": "g1_minus_g2（配对差值=组1−组2）"}
                test = {"stat": W, "p": float(w.pvalue)}
                est, lo, hi = hl_estimate(np.asarray(x, float), np.asarray(y, float))
                effect["hl_shift"], effect["hl_ci_lo"], effect["hl_ci_hi"] = est, lo, hi
                cons = ci_p_consistent(lo, hi, test["p"], alpha)
                cons_basis = "Hodges–Lehmann 位移 CI"
                decision_reason = "配对设计：差值非正态（%s）→ wilcoxon" % (
                    fmt_p(sc["p"]) if sc else "跳过")
        else:
            method, test, effect = "unavailable", {}, {}
            cons, cons_basis = None, None
            decision_reason = "差值方差为 0 或 scipy 不可用，无法做配对检验"
        result["method_trail"] = trail
        result["decision"] = {"method": method, "reason": decision_reason}
        result["test"] = test
        result["effect"] = effect
        if method != "unavailable":
            result["consistency"] = {"ci_excludes_zero_iff_p_lt_alpha": cons,
                                     "basis": cons_basis, "alpha": alpha}
    elif len(gnames) == 2:
        x = np.asarray(usable[gnames[0]], float)
        y = np.asarray(usable[gnames[1]], float)
        core = _two_group_core(x, y, alpha, bootstrap_n, seed,
                               label="%s group=%s/%s" % (var, gnames[0], gnames[1]),
                               g1_label=str(gnames[0]), g2_label=str(gnames[1]))
        result["method_trail"] = core["method_trail"]
        result["decision"] = core["decision"]
        result["test"] = core["test"]
        result["effect"] = core["effect"]
        result["n_used"] = {"g1": core["n1"], "g2": core["n2"]}
        result["consistency"] = core.get("consistency")
        g1_rows = [r for r in rows if r.get("_keep", True) and r.get(gcol) == gnames[0]
                   and r.get(var) is not None]
        g2_rows = [r for r in rows if r.get("_keep", True) and r.get(gcol) == gnames[1]
                   and r.get(var) is not None]
        n_out1 = sum(1 for r in g1_rows if "outlier:" + var in r["_status"])
        n_out2 = sum(1 for r in g2_rows if "outlier:" + var in r["_status"])
        if n_out1 + n_out2 > 0:
            xs = np.asarray([r[var] for r in g1_rows if "outlier:" + var not in r["_status"]], float)
            ys = np.asarray([r[var] for r in g2_rows if "outlier:" + var not in r["_status"]], float)
            sens = None
            if len(xs) >= 2 and len(ys) >= 2:
                sens = _two_group_core(xs, ys, alpha, bootstrap_n, seed,
                                       label="%s sensitivity" % var)
                sens["n_outliers_excluded"] = {"g1": n_out1, "g2": n_out2,
                                               "g1_name": str(gnames[0]),
                                               "g2_name": str(gnames[1])}
            result["sensitivity_outliers_excluded"] = sens
    else:
        core = _k_group_core({g: usable[g] for g in gnames}, gnames, alpha,
                             bootstrap_n, seed, label="%s" % var)
        result["method_trail"] = core["method_trail"]
        result["decision"] = core["decision"]
        result["test"] = core["test"]
        result["effect"] = core["effect"]
        result["posthoc_method"] = core["posthoc_method"]
        result["posthoc"] = core["posthoc"]
        groups_rows = {g: [r for r in rows if r.get("_keep", True) and r.get(gcol) == g
                           and r.get(var) is not None] for g in gnames}
        n_out = {str(g): sum(1 for r in groups_rows[g] if ("outlier:" + var) in r["_status"])
                 for g in gnames}
        if sum(n_out.values()) > 0:
            ug = {g: np.asarray([r[var] for r in groups_rows[g]
                                 if ("outlier:" + var) not in r["_status"]], float)
                  for g in gnames}
            if all(len(ug[g]) >= 2 for g in gnames):
                sens = _k_group_core({g: ug[g] for g in gnames}, gnames, alpha,
                                     bootstrap_n, seed, label="%s sensitivity" % var)
                sens["n_outliers_excluded"] = n_out
                result["sensitivity_outliers_excluded"] = sens
            else:
                result["sensitivity_outliers_excluded"] = None
    result["status"] = "success"
    return result


def analysis_correlate(a, materials, warnings, digits, conf=0.95, seed=42, bootstrap_n=2000):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    xf, yf = a.get("x"), a.get("y")
    alpha = a.get("alpha", round(1.0 - conf, 4))
    kept = [r for r in rows if r.get("_keep", True)]
    n_incomplete = sum(1 for r in kept if r.get(xf) is None or r.get(yf) is None)
    result = {"kind": "correlate", "x": xf, "y": yf, "confidence_level": conf,
              "n_chain": {"rows_input": len(rows), "rows_after_dedup": len(kept),
                          "n_valid_pairs": len(kept) - n_incomplete,
                          "n_excluded_incomplete": n_incomplete}}
    if kept and n_incomplete / len(kept) > 0.5:
        result["high_missing"] = True
        warnings.append("correlate/regress %s: x/y 成对缺失比例 %.1f%% > 50%%，仅用有效成对样本计算，结果不确定性高"
                        % (a.get("id"), 100.0 * n_incomplete / len(kept)))
    pairs = [(r[xf], r[yf]) for r in rows if r.get("_keep", True)
             and r.get(xf) is not None and r.get(yf) is not None]
    n = len(pairs)
    if n < 3:
        result.update({"status": "failed", "reason": "有效成对样本 n=%d <3" % n, "n": n})
        return result
    xs = np.asarray([p[0] for p in pairs], float)
    ys = np.asarray([p[1] for p in pairs], float)
    method = a.get("method", "auto")
    sx = shapiro_check(xs, warnings, xf)
    sy = shapiro_check(ys, warnings, yf)
    if method == "auto":
        if (sx is None or sx["p"] >= alpha) and (sy is None or sy["p"] >= alpha):
            method = "pearson"
        else:
            method = "spearman"
    result.update({"method": method, "n": n, "shapiro_x": sx, "shapiro_y": sy})
    if method == "pearson":
        r, p = st.pearsonr(xs, ys)
        lo, hi = pearson_ci(float(r), n, alpha)
        result["r"] = float(r)
        result["p"] = float(p)
        result["ci_lo"], result["ci_hi"] = lo, hi
        result["magnitude"] = magnitude_benchmark("r", r)
        stat_val = float(r)
    else:
        rho, p = st.spearmanr(xs, ys)
        result["rho"] = float(rho)
        result["p"] = float(p)

        def _stat(rng):
            i = rng.integers(0, n, n)
            return float(st.spearmanr(xs[i], ys[i]).statistic)
        lo, hi = boot_ci(_stat, bootstrap_n, seed, alpha)
        result["ci_lo"], result["ci_hi"] = lo, hi
        result["magnitude"] = magnitude_benchmark("rho", rho)
        stat_val = float(rho)
    result["direction"] = ("正向（x 越大 y 越大）" if stat_val >= 0
                           else "负向（x 越大 y 越小）")
    result["consistency"] = {"ci_excludes_zero_iff_p_lt_alpha":
                             ci_p_consistent(result.get("ci_lo"), result.get("ci_hi"),
                                             result.get("p"), alpha),
                             "alpha": alpha}
    # outlier sensitivity
    outlier_rows = [r for r in rows if r.get("_keep", True)
                    and r.get(xf) is not None and r.get(yf) is not None
                    and (("outlier:" + xf) in r["_status"] or ("outlier:" + yf) in r["_status"])]
    if outlier_rows:
        clean_pairs = [(r[xf], r[yf]) for r in rows if r.get("_keep", True)
                       and r.get(xf) is not None and r.get(yf) is not None
                       and ("outlier:" + xf) not in r["_status"]
                       and ("outlier:" + yf) not in r["_status"]]
        if len(clean_pairs) >= 3:
            x2 = np.asarray([p[0] for p in clean_pairs], float)
            y2 = np.asarray([p[1] for p in clean_pairs], float)
            if method == "pearson":
                rr, pp = st.pearsonr(x2, y2)
                result["sensitivity_outliers_excluded"] = {
                    "n_outlier_rows_excluded": len(outlier_rows), "method": "pearson",
                    "r": float(rr), "p": float(pp), "n": len(clean_pairs)}
            else:
                rr, pp = st.spearmanr(x2, y2)
                result["sensitivity_outliers_excluded"] = {
                    "n_outlier_rows_excluded": len(outlier_rows), "method": "spearman",
                    "rho": float(rr), "p": float(pp), "n": len(clean_pairs)}
    result["status"] = "success"
    return result


def analysis_regress(a, materials, warnings, digits, conf=0.95, seed=42, bootstrap_n=2000):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    xf, yf = a.get("x"), a.get("y")
    alpha = a.get("alpha", round(1.0 - conf, 4))
    kept = [r for r in rows if r.get("_keep", True)]
    n_incomplete = sum(1 for r in kept if r.get(xf) is None or r.get(yf) is None)
    result = {"kind": "regression", "x": xf, "y": yf, "confidence_level": conf,
              "n_chain": {"rows_input": len(rows), "rows_after_dedup": len(kept),
                          "n_valid_pairs": len(kept) - n_incomplete,
                          "n_excluded_incomplete": n_incomplete}}
    if kept and n_incomplete / len(kept) > 0.5:
        result["high_missing"] = True
        warnings.append("correlate/regress %s: x/y 成对缺失比例 %.1f%% > 50%%，仅用有效成对样本计算，结果不确定性高"
                        % (a.get("id"), 100.0 * n_incomplete / len(kept)))
    pairs = [(r[xf], r[yf]) for r in rows if r.get("_keep", True)
             and r.get(xf) is not None and r.get(yf) is not None]
    n = len(pairs)
    if n < 3:
        result.update({"status": "failed", "reason": "有效成对样本 n=%d <3" % n, "n": n})
        return result
    xs = np.asarray([p[0] for p in pairs], float)
    ys = np.asarray([p[1] for p in pairs], float)
    if np.std(xs) == 0:
        result.update({"status": "failed", "reason": "x 无变异，无法回归", "n": n})
        return result
    res = st.linregress(xs, ys)
    tcrit = st.t.ppf(1 - (1 - conf) / 2.0, n - 2)
    r2_lo, r2_hi = r2_boot_ci(xs, ys, bootstrap_n, seed, 1 - conf)
    slope_lo = float(res.slope - tcrit * res.stderr)
    slope_hi = float(res.slope + tcrit * res.stderr)
    result.update({
        "n": n,
        "slope": float(res.slope), "slope_se": float(res.stderr),
        "slope_ci_lo": slope_lo,
        "slope_ci_hi": slope_hi,
        "intercept": float(res.intercept), "r": float(res.rvalue),
        "R2": float(res.rvalue ** 2), "R2_ci_lo": r2_lo, "R2_ci_hi": r2_hi,
        "R2_magnitude": magnitude_benchmark("r2", float(res.rvalue ** 2)),
        "p": float(res.pvalue),
        "direction": ("正斜率：x 增大时 y 增大" if res.slope >= 0
                      else "负斜率：x 增大时 y 减小"),
        "x_unit": mat["clean"]["columns"].get(xf, {}).get("unit"),
        "y_unit": mat["clean"]["columns"].get(yf, {}).get("unit"),
        "consistency": {"ci_excludes_zero_iff_p_lt_alpha":
                        ci_p_consistent(slope_lo, slope_hi, float(res.pvalue), alpha),
                        "alpha": alpha},
    })
    outlier_rows = [r for r in rows if r.get("_keep", True)
                    and r.get(xf) is not None and r.get(yf) is not None
                    and (("outlier:" + xf) in r["_status"] or ("outlier:" + yf) in r["_status"])]
    if outlier_rows:
        clean_pairs = [(r[xf], r[yf]) for r in rows if r.get("_keep", True)
                       and r.get(xf) is not None and r.get(yf) is not None
                       and ("outlier:" + xf) not in r["_status"]
                       and ("outlier:" + yf) not in r["_status"]]
        if len(clean_pairs) >= 3:
            x2 = np.asarray([p[0] for p in clean_pairs], float)
            y2 = np.asarray([p[1] for p in clean_pairs], float)
            if np.std(x2) > 0:
                r2 = st.linregress(x2, y2)
                result["sensitivity_outliers_excluded"] = {
                    "n_outlier_rows_excluded": len(outlier_rows), "n": len(clean_pairs),
                    "slope": float(r2.slope), "p": float(r2.pvalue),
                    "R2": float(r2.rvalue ** 2)}
    result["status"] = "success"
    return result


def analysis_associate(a, materials, warnings, digits, conf=0.95, seed=42, bootstrap_n=2000):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    rv, cv = a.get("row_var"), a.get("col_var")
    alpha = a.get("alpha", round(1.0 - conf, 4))
    pairs = [(r[rv], r[cv]) for r in rows if r.get("_keep", True)
             and r.get(rv) is not None and r.get(cv) is not None]
    n = len(pairs)
    if n == 0:
        return {"status": "failed", "reason": "无有效记录", "n": 0}
    rvals = sorted({p[0] for p in pairs}, key=str)
    cvals = sorted({p[1] for p in pairs}, key=str)
    table = np.zeros((len(rvals), len(cvals)), int)
    ri = {v: i for i, v in enumerate(rvals)}
    ci = {v: i for i, v in enumerate(cvals)}
    for a0, b0 in pairs:
        table[ri[a0], ci[b0]] += 1
    result = {"kind": "associate", "row_var": rv, "col_var": cv, "n": n,
              "confidence_level": conf,
              "row_levels": [str(v) for v in rvals], "col_levels": [str(v) for v in cvals],
              "table": table.tolist()}
    try:
        chi2, p, dof, expected = st.chi2_contingency(table, correction=False)
        result["chi2"], result["df"], result["p"], result["expected"] = (
            float(chi2), int(dof), float(p), expected.tolist())
        k = min(len(rvals) - 1, len(cvals) - 1)
        V = math.sqrt(chi2 / (n * k)) if k > 0 and n > 0 else None
        result["cramers_v"] = float(V) if V is not None else None
        result["cramers_v_magnitude"] = magnitude_benchmark("cramers_v", V)
        if len(rvals) == 2 and len(cvals) == 2:
            if float(np.min(expected)) < 5:
                odd, pf = st.fisher_exact(table)
                result["fisher_odds_ratio"] = float(odd)
                result["fisher_p"] = float(pf)
                result["note"] = "存在期望频数<5，另报 Fisher 精确检验"
            orv, or_lo, or_hi, or_note = odds_ratio_ci_2x2(table.tolist(), conf)
            result["odds_ratio"] = orv
            result["odds_ratio_ci_lo"] = or_lo
            result["odds_ratio_ci_hi"] = or_hi
            result["odds_ratio_ci_note"] = or_note

        def _stat(rng):
            idx = rng.integers(0, n, n)
            t2 = np.zeros_like(table)
            for i in idx:
                t2[ri[pairs[i][0]], ci[pairs[i][1]]] += 1
            c2 = st.chi2_contingency(t2, correction=False)[0]
            kk = min(len(rvals) - 1, len(cvals) - 1)
            return math.sqrt(c2 / (n * kk)) if kk > 0 else None
        lo, hi = boot_ci(_stat, bootstrap_n, seed, alpha)
        result["cramers_v_ci_lo"], result["cramers_v_ci_hi"] = lo, hi
    except Exception as e:
        result["error"] = str(e)
    result["status"] = "success"
    return result


# ----------------------------------------------------------------------------
# figures
# ----------------------------------------------------------------------------

def make_figures(plan, materials, out_dir, warnings):
    figs = []
    if not HAVE_MPL:
        warnings.append("matplotlib 不可用，跳过全部图形")
        return figs
    for f in plan.get("figures", []):
        fid = f.get("id")
        kind = f.get("kind")
        mat, rows, quality = rows_for(materials, f.get("material"), warnings)
        if mat is None:
            figs.append({"id": fid, "status": "failed", "reason": "material missing"})
            continue
        var = f.get("var")
        unit = mat["clean"]["columns"].get(var, {}).get("unit")
        title = f.get("title") or ("%s（%s）" % (var, unit or "单位未注明"))
        gcol = f.get("group_col")
        try:
            if kind == "box":
                gvals = f.get("groups") or sorted({r.get(gcol) for r in rows if r.get(gcol) is not None})
                data = [[r[var] for r in rows if r.get("_keep") and r.get(gcol) == g and r.get(var) is not None] for g in gvals]
                labels = ["%s\n(n=%d)" % (g, len(d)) for g, d in zip(gvals, data)]
                fig, ax = plt.subplots(figsize=(6, 4.4))
                try:
                    ax.boxplot(data, tick_labels=labels, patch_artist=True,
                               medianprops={"color": "black"})
                except TypeError:  # older matplotlib
                    ax.boxplot(data, labels=labels, patch_artist=True,
                               medianprops={"color": "black"})
                ax.set_ylabel("%s（%s）" % (var, unit or "单位未注明"))
                ax.set_title(title)
                ax.grid(axis="y", linestyle=":", alpha=0.5)
            elif kind == "hist":
                data = [r[var] for r in rows if r.get("_keep") and r.get(var) is not None]
                fig, ax = plt.subplots(figsize=(6, 4.2))
                ax.hist(data, bins=min(30, max(10, int(math.sqrt(len(data))) + 1)), color="#4C72B0", edgecolor="white")
                ax.axvline(np.mean(data), color="C3", label="mean")
                ax.axvline(np.median(data), color="C2", linestyle="--", label="median")
                ax.set_xlabel("%s（%s）" % (var, unit or "单位未注明"))
                ax.set_ylabel("频数")
                ax.set_title(title + "（n=%d）" % len(data))
                ax.legend()
            elif kind == "qq":
                if gcol:
                    gvals = f.get("groups") or sorted({r.get(gcol) for r in rows if r.get(gcol) is not None})
                    ncol = min(3, len(gvals))
                    nrow = math.ceil(len(gvals) / ncol)
                    fig, axes = plt.subplots(nrow, ncol, figsize=(4 * ncol, 4 * nrow), squeeze=False)
                    for idx, g in enumerate(gvals):
                        data = np.asarray([r[var] for r in rows if r.get("_keep") and r.get(gcol) == g and r.get(var) is not None], float)
                        ax = axes[idx // ncol][idx % ncol]
                        if len(data) >= 3:
                            st.probplot(data, dist="norm", plot=ax)
                            ax.set_title("%s（n=%d）" % (g, len(data)))
                        else:
                            ax.text(0.5, 0.5, "n<3", ha="center", transform=ax.transAxes)
                else:
                    data = [r[var] for r in rows if r.get("_keep") and r.get(var) is not None]
                    fig, ax = plt.subplots(figsize=(5, 4.2))
                    if len(data) >= 3:
                        st.probplot(np.asarray(data, float), dist="norm", plot=ax)
                    ax.set_title(title + "（n=%d）" % len(data))
            elif kind == "scatter":
                xf, yf = f.get("x"), f.get("y")
                data = [(r[xf], r[yf]) for r in rows if r.get("_keep") and r.get(xf) is not None and r.get(yf) is not None]
                xs = [p[0] for p in data]
                ys = [p[1] for p in data]
                fig, ax = plt.subplots(figsize=(5.6, 4.4))
                ax.scatter(xs, ys, s=18, alpha=0.65, color="#4C72B0")
                ax.set_xlabel("%s（%s）" % (xf, mat["clean"]["columns"].get(xf, {}).get("unit") or ""))
                ax.set_ylabel("%s（%s）" % (yf, mat["clean"]["columns"].get(yf, {}).get("unit") or ""))
                if f.get("fit") and len(xs) >= 3 and np.std(xs) > 0:
                    res = st.linregress(np.asarray(xs, float), np.asarray(ys, float))
                    xline = np.linspace(min(xs), max(xs), 100)
                    ax.plot(xline, res.intercept + res.slope * xline, color="C3",
                            label="y=%.3g+%.3gx" % (res.intercept, res.slope))
                    ax.legend()
                ax.set_title(title + "（n=%d）" % len(xs))
            elif kind == "bar_ci":
                gvals = f.get("groups") or sorted({r.get(gcol) for r in rows if r.get(gcol) is not None})
                means, errs, ns = [], [], []
                for g in gvals:
                    d = np.asarray([r[var] for r in rows if r.get("_keep") and r.get(gcol) == g and r.get(var) is not None], float)
                    if len(d) >= 2:
                        tcrit = st.t.ppf(0.975, len(d) - 1)
                        se = d.std(ddof=1) / math.sqrt(len(d))
                        means.append(d.mean())
                        errs.append(tcrit * se)
                        ns.append(len(d))
                    else:
                        means.append(0)
                        errs.append(0)
                        ns.append(len(d))
                fig, ax = plt.subplots(figsize=(6, 4.4))
                ax.bar([str(g) for g in gvals], means, yerr=errs, capsize=5,
                       color="#4C72B0", alpha=0.85)
                for i, nv in enumerate(ns):
                    ax.text(i, means[i] + errs[i] if errs[i] else 0, "n=%d" % nv, ha="center", va="bottom")
                ax.set_ylabel("%s（%s）" % (var, unit or "单位未注明"))
                ax.set_title(title + ("" if "误差线" in title else "（误差线：均值 95% CI）"))
                ax.grid(axis="y", linestyle=":", alpha=0.5)
            else:
                figs.append({"id": fid, "status": "failed", "reason": "unknown kind %s" % kind})
                continue
            fig.tight_layout()
            os.makedirs(os.path.join(out_dir, "figures"), exist_ok=True)
            path = os.path.join(out_dir, "figures", fid + ".png")
            fig.savefig(path, dpi=150)
            plt.close(fig)
            figs.append({"id": fid, "kind": kind, "path": path, "title": title, "status": "ok"})
        except Exception as e:
            figs.append({"id": fid, "status": "failed", "reason": str(e)})
            warnings.append("figure %s failed: %s" % (fid, e))
    return figs


# ----------------------------------------------------------------------------
# report
# ----------------------------------------------------------------------------

def build_report(plan, summary):
    L = []
    cl = "%g%%" % (100 * float(summary.get("confidence_level", 0.95)))
    L.append("# 统计分析报告：%s" % plan.get("title", ""))
    L.append("")
    L.append("- case_id: `%s`" % plan.get("case_id"))
    L.append("- seed=%s；置信水平=%s；环境版本见 environment.log（含运行时间与命令行）" % (
        summary["environment"]["seed"], cl))
    L.append("- CI 口径：%s CI 为总体参数的区间估计（bootstrap 为百分位法），不是个体取值范围。" % cl)
    L.append("")
    L.append("## 1 数据与清洗口径")
    for mid, m in summary["materials"].items():
        L.append("### 材料 `%s`（%s）" % (mid, m["path"]))
        if m.get("sha256"):
            L.append("- 输入文件 SHA-256：`%s`" % m["sha256"])
        L.append("- 输入 %d 行；去重保留 %d 行；丢弃重复 %d 行（重复组 %d 个，最大组 %d 条；策略：%s；理由：%s）"
                 % (m["rows_input"], m["rows_kept"], m["duplicates_dropped"],
                    m.get("duplicate_groups", 0), m.get("max_duplicate_group_size", 1),
                    m["dedup_keep"], m["dedup_reason"]))
        if m.get("near_duplicates"):
            L.append("- 近重复（大小写/空白差异）：%d 条，保留未删除，需人工确认" % len(m["near_duplicates"]))
        L.append("")
        L.append("| 字段 | 类型 | 单位 | 缺失标记 | 去重后缺失率 | 异常标记 | QC违例 | 转换失败 | 单位换算 |")
        L.append("|-|-|-|-|-|-|-|-|-|")
        for fld, q in m["columns"].items():
            L.append("| %s | %s | %s | %d | %.2f%% | %d | %d | %d | %d |" % (
                fld, q["type"], q["unit"] or "未注明", q["n_missing"],
                100.0 * (q.get("missing_rate") or 0.0), q["n_outlier"],
                q["n_qc"], q["n_coerce_fail"], q["n_converted"]))
        L.append("")
    L.append("## 2 分析结果")
    for aid, a in summary["analyses"].items():
        L.append("### %s：%s" % (aid, a.get("kind")))
        if a.get("note"):
            L.append("> 任务问题：%s" % a["note"])
        if a.get("status") != "success":
            L.append("- **状态：%s**；原因：%s" % (a["status"], a.get("reason", a.get("error"))))
            L.append("")
            continue
        if a["kind"] == "describe":
            L.append("- 字段 `%s`（%s，单位：%s）" % (a["var"], a["type"], a["unit"] or "未注明"))
            if a["type"] == "date":
                L.append("- 有效记录 %d 条，缺失 %d 条，时间范围 %s ~ %s（不计算均值类统计）" % (
                    a.get("n", 0), a.get("n_missing", 0), a.get("min"), a.get("max")))
                L.append("")
            elif a["type"] == "numeric":
                L.append("")
                L.append("置信水平 %s；分位数方法 %s；sd 分母 n−1。" % (
                    cl, a.get("quantile_method", "linear (type 7)")))
                L.append("")
                L.append("| 组 | n | 缺失 | mean | sd | median | median %s CI | Q1 | Q3 | IQR | min | max | skew | kurt | mean %s CI |" % (cl, cl))
                L.append("|-|-|-|-|-|-|-|-|-|-|-|-|-|-|-|-|")
                for gname, s in (a.get("groups") or {}).items():
                    L.append("| %s | %d | %d | %s | %s | %s | [%s, %s] | %s | %s | %s | %s | %s | %s | %s | [%s, %s] |" % (
                        gname, s["n"], s["n_missing"], fmt(s["mean"]), fmt(s["sd"]), fmt(s["median"]),
                        fmt(s.get("median_ci_lo")), fmt(s.get("median_ci_hi")),
                        fmt(s["q1"]), fmt(s["q3"]), fmt(s["iqr"]), fmt(s["min"]), fmt(s["max"]),
                        fmt(s["skew"]), fmt(s.get("kurtosis")),
                        fmt(s["mean_ci_lo"]), fmt(s["mean_ci_hi"])))
                if a.get("overall"):
                    s = a["overall"]
                    L.append("| 全体 | %d | %d | %s | %s | %s | [%s, %s] | %s | %s | %s | %s | %s | %s | %s | [%s, %s] |" % (
                        s["n"], s["n_missing"], fmt(s["mean"]), fmt(s["sd"]), fmt(s["median"]),
                        fmt(s.get("median_ci_lo")), fmt(s.get("median_ci_hi")),
                        fmt(s["q1"]), fmt(s["q3"]), fmt(s["iqr"]), fmt(s["min"]), fmt(s["max"]),
                        fmt(s["skew"]), fmt(s.get("kurtosis")),
                        fmt(s["mean_ci_lo"]), fmt(s["mean_ci_hi"])))
                s_o = a.get("overall") or {}
                if s_o:
                    L.append("")
                    L.append("- 10%% 缩尾均值（overall）：%s；异常标记数：%s；常数：%s" % (
                        fmt(s_o.get("winsorized_mean_10")), s_o.get("n_outlier_flagged"),
                        s_o.get("constant")))
                    nc = a.get("n_chain") or {}
                    L.append("- 样本链：输入 %s 行 → 去重后 %s 行 → 有效值 %s 行（缺失 %s 行）" % (
                        nc.get("rows_input"), nc.get("rows_after_dedup"),
                        nc.get("n_valid_for_var"), nc.get("n_missing_after_dedup")))
            else:
                for gname, gs in (a.get("groups") or {}).items():
                    L.append("- 组 %s（n=%d，缺失 %d）：" % (gname, gs["n"], gs["n_missing"]))
                    for k, v in gs.get("frequencies", {}).items():
                        L.append("  - %s：%d（%s%%，%s CI [%.1f%%, %.1f%%]）" % (
                            k, v["count"], fmt(v["percent"], 1), cl,
                            100.0 * (v.get("ci_lo") or 0.0), 100.0 * (v.get("ci_hi") or 0.0)))
                L.append("")
                L.append("| 水平 | 频数 | 百分比 | Wilson %s CI |" % cl)
                L.append("|-|-|-|-|")
                for k, v in a.get("frequencies", {}).items():
                    L.append("| %s | %d | %s%% | [%.1f%%, %.1f%%] |" % (
                        k, v["count"], fmt(v["percent"], 1),
                        100.0 * (v.get("ci_lo") or 0.0), 100.0 * (v.get("ci_hi") or 0.0)))
            L.append("")
        elif a["kind"] == "compare_groups":
            L.append("- 组样本量：%s" % ", ".join("%s: n=%d" % (g, n) for g, n in a["n_per_group"].items()))
            tr = a.get("method_trail", {})
            disp = {"g1": (a.get("groups") or ["组1", "组2"])[0],
                    "g2": (a.get("groups") or ["组1", "组2"])[1]}
            for g, sc in tr.get("shapiro", {}).items():
                gshow = disp.get(g, g)
                if sc:
                    L.append("- Shapiro–Wilk（%s）: W=%.4f, %s" % (gshow, sc["W"], fmt_p(sc["p"])))
                else:
                    L.append("- Shapiro–Wilk（%s）: 未执行（n 不在 [3,5000]）" % gshow)
            lv = tr.get("levene")
            if lv:
                L.append("- Levene（中位数中心）: W=%.4f, %s" % (lv["W"], fmt_p(lv["p"])))
            if tr.get("paired_diff_shapiro"):
                sc = tr["paired_diff_shapiro"]
                L.append("- 差值 Shapiro–Wilk: W=%.4f, %s" % (sc["W"], fmt_p(sc["p"])))
            d = a["decision"]
            L.append("- 决策：**%s**（%s）" % (d["method"], d["reason"]))
            t = a["test"]
            if t and t.get("stat") is not None:
                if t.get("df") is not None:
                    L.append("- 检验：statistic=%.4f, df=%s, %s" % (t["stat"], fmt(t["df"]), fmt_p(t["p"])))
                else:
                    L.append("- 检验：statistic=%.4f, %s" % (t["stat"], fmt_p(t["p"])))
            e = a["effect"]
            if e.get("mean_diff") is not None:
                L.append("- 均值差（组1−组2）：%s %s，%s CI [%s, %s]" % (
                    fmt(e["mean_diff"]), a["unit"] or "", cl,
                    fmt(e["mean_diff_ci_lo"]), fmt(e["mean_diff_ci_hi"])))
            if e.get("cohens_d") is not None:
                L.append("- Cohen's d=%s（%s CI [%s, %s]）；Hedges g=%s（%s CI [%s, %s]）；量级粗判：%s" % (
                    fmt(e["cohens_d"]), cl, fmt(e["cohens_d_ci_lo"]), fmt(e["cohens_d_ci_hi"]),
                    fmt(e["hedges_g"]), cl, fmt(e["hedges_g_ci_lo"]), fmt(e["hedges_g_ci_hi"]),
                    e.get("cohens_d_magnitude")))
            if e.get("dz") is not None:
                L.append("- Cohen's dz=%s（%s CI [%s, %s]）；量级粗判：%s" % (
                    fmt(e["dz"]), cl, fmt(e["dz_ci_lo"]), fmt(e["dz_ci_hi"]),
                    e.get("dz_magnitude")))
            if e.get("rank_biserial") is not None:
                L.append("- rank-biserial r=%s（%s CI [%s, %s]）；量级粗判：%s" % (
                    fmt(e["rank_biserial"]), cl, fmt(e["rank_biserial_ci_lo"]),
                    fmt(e["rank_biserial_ci_hi"]), e.get("rank_biserial_magnitude")))
            if e.get("matched_rank_biserial") is not None:
                L.append("- 配对 rank-biserial r=%s（%s CI [%s, %s]）；量级粗判：%s" % (
                    fmt(e["matched_rank_biserial"]), cl,
                    fmt(e.get("matched_rank_biserial_ci_lo")),
                    fmt(e.get("matched_rank_biserial_ci_hi")),
                    e.get("matched_rank_biserial_magnitude")))
            if e.get("hl_shift") is not None:
                L.append("- Hodges–Lehmann 位移=%s %s（%s CI [%s, %s]）" % (
                    fmt(e["hl_shift"]), a["unit"] or "", cl, fmt(e["hl_ci_lo"]), fmt(e["hl_ci_hi"])))
            if e.get("eta2") is not None:
                L.append("- η²=%s（%s CI [%s, %s]）；ω²=%s；量级粗判：%s" % (
                    fmt(e["eta2"]), cl, fmt(e["eta2_ci_lo"]), fmt(e["eta2_ci_hi"]),
                    fmt(e["omega2"]), e.get("eta2_magnitude")))
                if e.get("eta2_note"):
                    L.append("- 备注：%s" % e["eta2_note"])
            if e.get("eta2_H") is not None:
                L.append("- η²_H=%s（bootstrap %s CI [%s, %s]）；ε²=%s；量级粗判：%s" % (
                    fmt(e["eta2_H"]), cl, fmt(e.get("eta2_H_ci_lo")), fmt(e.get("eta2_H_ci_hi")),
                    fmt(e.get("epsilon2")), e.get("eta2_H_magnitude")))
            if a.get("consistency"):
                c = a["consistency"]
                L.append("- CI–p 一致性（%s，α=%s）：%s" % (
                    c.get("basis"), c.get("alpha"), c.get("ci_excludes_zero_iff_p_lt_alpha")))
            if a.get("posthoc"):
                L.append("- 事后比较（%s）：" % a.get("posthoc_method"))
                L.append("")
                L.append("| 比较 | 差异/z | p（校正后） | 备注 |")
                L.append("|-|-|-|-|")
                for ph in a["posthoc"]:
                    if "p_tukey" in ph:
                        L.append("| %s vs %s | %.4f | %s | Tukey（含 %s CI [%s, %s]） |" % (
                            ph["g1"], ph["g2"], ph["mean_diff"], fmt_p(ph["p_tukey"]), cl,
                            fmt(ph["ci_lo"]), fmt(ph["ci_hi"])))
                    elif "p_games_howell" in ph:
                        L.append("| %s vs %s | %.4f | %s | Games–Howell（SE=%s，%s CI [%s, %s]） |" % (
                            ph["g1"], ph["g2"], ph["mean_diff"], fmt_p(ph.get("p_games_howell")),
                            fmt(ph.get("se")), cl, fmt(ph.get("ci_lo")), fmt(ph.get("ci_hi"))))
                    elif "p_holm" in ph:
                        L.append("| %s vs %s | z=%.4f | %s | 原始 %s；rank-biserial=%s；HL 位移=%s |" % (
                            ph["g1"], ph["g2"], ph["z"], fmt_p(ph["p_holm"]), fmt_p(ph["p_raw"]),
                            fmt(ph.get("rank_biserial")), fmt(ph.get("hl_shift"))))
                    else:
                        L.append("| %s vs %s | - | %s | - |" % (
                            ph.get("g1"), ph.get("g2"), fmt_p(ph.get("p_raw"))))
                L.append("")
            if a.get("sensitivity_outliers_excluded"):
                s = a["sensitivity_outliers_excluded"]
                if s:
                    if s["effect"].get("cohens_d") is not None:
                        es_txt = "d=%s（%s CI [%s, %s]）" % (
                            fmt(s["effect"].get("cohens_d")), cl,
                            fmt(s["effect"].get("cohens_d_ci_lo")),
                            fmt(s["effect"].get("cohens_d_ci_hi")))
                    elif s["effect"].get("eta2_H") is not None:
                        es_txt = "η²_H=%s" % fmt(s["effect"].get("eta2_H"))
                    elif s["effect"].get("eta2") is not None:
                        es_txt = "η²=%s" % fmt(s["effect"].get("eta2"))
                    else:
                        es_txt = "rank-biserial r=%s" % fmt(s["effect"].get("rank_biserial"))
                    nout = s.get("n_outliers_excluded", {})
                    if "g1" in nout:
                        nout_txt = "g1 剔除 %s 条 / g2 剔除 %s 条" % (nout.get("g1", 0), nout.get("g2", 0))
                    else:
                        nout_txt = "各组剔除：" + ", ".join("%s:%s" % (k, v) for k, v in nout.items())
                    L.append("- 敏感性分析（剔除异常标记记录，%s，仅作对照，不替换主结果）：%s；statistic=%s, %s；%s" % (
                        nout_txt, s["decision"]["method"], fmt(s["test"].get("stat")),
                        fmt_p(s["test"].get("p")), es_txt))
                else:
                    L.append("- 敏感性分析：剔除异常后有效样本不足，未执行")
                L.append("")
        elif a["kind"] == "correlate":
            if a["method"] == "pearson":
                L.append("- Pearson r=%s（%s CI [%s, %s]），n=%d，%s；%s；量级粗判：%s" % (
                    fmt(a["r"]), cl, fmt(a["ci_lo"]), fmt(a["ci_hi"]), a["n"], fmt_p(a["p"]),
                    a.get("direction", ""), a.get("magnitude")))
            else:
                L.append("- Spearman ρ=%s（%s CI [%s, %s]，bootstrap），n=%d，%s；%s；量级粗判：%s" % (
                    fmt(a["rho"]), cl, fmt(a["ci_lo"]), fmt(a["ci_hi"]), a["n"], fmt_p(a["p"]),
                    a.get("direction", ""), a.get("magnitude")))
            if a.get("sensitivity_outliers_excluded"):
                so = a["sensitivity_outliers_excluded"]
                L.append("- 敏感性分析（剔除 %d 条异常标记行）：%s=%s，%s，n=%s" % (
                    so.get("n_outlier_rows_excluded"), so.get("method"),
                    fmt(so.get("r", so.get("rho"))), fmt_p(so.get("p")), so.get("n")))
            L.append("")
        elif a["kind"] == "regression":
            L.append("- 斜率 b=%s（SE=%s，%s CI [%s, %s]），截距=%s，R²=%s（%s CI [%s, %s]，bootstrap），n=%d，%s" % (
                fmt(a["slope"]), fmt(a["slope_se"]), cl, fmt(a["slope_ci_lo"]), fmt(a["slope_ci_hi"]),
                fmt(a["intercept"]), fmt(a["R2"]), cl, fmt(a.get("R2_ci_lo")), fmt(a.get("R2_ci_hi")),
                a["n"], fmt_p(a["p"])))
            L.append("- 口径：%s 每增加 1 %s，%s 平均变化 %s %s；R² 量级粗判：%s" % (
                a["y"], a["x_unit"] or "单位", a["x"], fmt(a["slope"]), a["y_unit"] or "单位",
                a.get("R2_magnitude")))
            if a.get("sensitivity_outliers_excluded"):
                so = a["sensitivity_outliers_excluded"]
                L.append("- 敏感性分析（剔除 %d 条异常标记行）：slope=%s，R²=%s，%s，n=%s" % (
                    so.get("n_outlier_rows_excluded"), fmt(so.get("slope")),
                    fmt(so.get("R2")), fmt_p(so.get("p")), so.get("n")))
            L.append("")
        elif a["kind"] == "associate":
            L.append("- χ²(%d)=%s，%s；Cramér's V=%s（%s CI [%s, %s]）；量级粗判：%s" % (
                a["df"], fmt(a["chi2"]), fmt_p(a["p"]), fmt(a["cramers_v"]),
                cl, fmt(a["cramers_v_ci_lo"]), fmt(a["cramers_v_ci_hi"]),
                a.get("cramers_v_magnitude")))
            if a.get("odds_ratio") is not None:
                L.append("- 优势比 OR=%s（%s CI [%s, %s]；%s）" % (
                    fmt(a["odds_ratio"]), cl, fmt(a.get("odds_ratio_ci_lo")),
                    fmt(a.get("odds_ratio_ci_hi")), a.get("odds_ratio_ci_note")))
            if a.get("fisher_p") is not None:
                L.append("- Fisher 精确检验：OR=%s，%s（期望频数<5 时补充）" % (
                    fmt(a["fisher_odds_ratio"]), fmt_p(a["fisher_p"])))
            L.append("")
            L.append("| 行\\列 | %s |" % " | ".join(a["col_levels"]))
            L.append("|-|-|")
            for i, rv in enumerate(a["row_levels"]):
                L.append("| %s | %s |" % (rv, " | ".join(str(v) for v in a["table"][i])))
            L.append("")
    if summary.get("family_correction"):
        fc = summary["family_correction"]
        L.append("### 跨分析多重比较校正（%s，α=%s，范围：%s）" % (
            fc.get("method"), fc.get("alpha"), fc.get("scope")))
        for aid in fc.get("adjusted", {}):
            L.append("- %s：原始 %s → Holm 校正 %s" % (
                aid, fmt_p(fc["raw"][aid]), fmt_p(fc["adjusted"][aid])))
        L.append("")
    L.append("## 3 图")
    for f in summary["figures"]:
        if f["status"] == "ok":
            L.append("- `%s`：%s（%s）" % (f["id"], f["title"], f["path"]))
        else:
            L.append("- `%s`：失败（%s）" % (f["id"], f.get("reason")))
    L.append("")
    L.append("## 4 待人工确认")
    for w in summary.get("human_review", []):
        L.append("- %s" % w)
    if not summary.get("human_review"):
        L.append("- 无（见 data_quality.md 与 change_log.csv 的完整追溯）")
    return "\n".join(L) + "\n"


def _ci_txt(lo, hi, digits=3):
    if lo is None or hi is None:
        return "NA"
    return "[%s, %s]" % (fmt(lo, digits), fmt(hi, digits))


def build_interpretations(summary, conf=0.95, digits=3):
    """Data-driven structured interpretation draft. All numbers come from summary."""
    ci_level_txt = "%g%%" % (100 * conf)
    ci_meaning = (ci_level_txt + " CI 是总体参数的区间估计（重复抽样下约 " + ci_level_txt +
                  " 的区间覆盖真值），不是个体取值范围。")
    out = {"case_id": summary.get("case_id"), "confidence_level": conf,
           "ci_meaning": ci_meaning, "analyses": {}}
    for aid, a in summary.get("analyses", {}).items():
        item = {"analysis_id": aid, "kind": a.get("kind"), "question": a.get("note"),
                "status": a.get("status")}
        if a.get("status") != "success":
            item["conclusion"] = "未能完成分析：%s" % a.get("reason", a.get("error", "未知原因"))
            item["caveats"] = ["status=%s" % a.get("status")]
            out["analyses"][aid] = item
            continue
        kind = a.get("kind")
        caveats = []
        alpha = a.get("alpha") or (round(1.0 - conf, 4))
        e = a.get("effect") or {}
        t = a.get("test") or {}
        p = t.get("p", a.get("p"))
        if kind == "describe":
            var = a.get("var")
            unit = a.get("unit") or "单位未注明"
            if a.get("type") == "numeric":
                s = a.get("overall") or {}
                item["direction"] = (
                    "变量 %s（单位：%s）去重后有效 n=%s：均值 %s，标准差 %s，中位数 %s（%s CI %s），"
                    "IQR %s，范围 [%s, %s]，偏度 %s，峰度 %s；缺失 %s 条。" % (
                        var, unit, s.get("n"), fmt(s.get("mean")), fmt(s.get("sd")),
                        fmt(s.get("median")), ci_level_txt,
                        _ci_txt(s.get("median_ci_lo"), s.get("median_ci_hi"), digits),
                        fmt(s.get("iqr")), fmt(s.get("min")), fmt(s.get("max")),
                        fmt(s.get("skew")), fmt(s.get("kurtosis")), s.get("n_missing")))
                item["magnitude"] = "分布形态：偏度 %s，峰度 %s（样本口径，仅描述）" % (
                    fmt(s.get("skew")), fmt(s.get("kurtosis")))
                item["uncertainty"] = "n=%s；%s CI 见上；单位：%s" % (s.get("n"), ci_level_txt, unit)
                item["boundary"] = ("描述统计仅概括本样本；分位数用线性插值（type 7），"
                                     "sd 用 n−1，偏度/峰度为偏差校正样本口径。")
                if s.get("constant"):
                    caveats.append("该变量方差为 0（常数），不做推断。")
            else:
                fr = a.get("frequencies", {})
                parts = []
                for k, v in list(fr.items())[:8]:
                    parts.append("%s: %d（%.1f%%，%s CI [%.1f%%, %.1f%%]）" % (
                        k, v["count"], v.get("percent") or 0.0, ci_level_txt,
                        100 * (v.get("ci_lo") or 0.0), 100 * (v.get("ci_hi") or 0.0)))
                item["direction"] = "变量 %s（分类）n=%s：%s；缺失 %s 条。" % (
                    var, a.get("n"), "；".join(parts), a.get("n_missing"))
                item["magnitude"] = "频数/百分比描述（Wilson %s CI）" % ci_level_txt
                item["uncertainty"] = "各水平比例的 Wilson 区间见上"
                item["boundary"] = "分类频数描述仅代表本样本。"
        elif kind == "compare_groups":
            grp = a.get("groups") or []
            method = (a.get("decision") or {}).get("method", "unknown")
            if a.get("paired"):
                item["direction"] = (
                    "配对设计（n=%s）：%s 的配对差值均值（组1−组2）为 %s %s（%s CI %s）。" % (
                        a.get("n_pairs"), a.get("var"), fmt(e.get("mean_diff")),
                        a.get("unit") or "", ci_level_txt,
                        _ci_txt(e.get("mean_diff_ci_lo"), e.get("mean_diff_ci_hi"), digits)))
                if e.get("dz") is not None:
                    item["magnitude"] = "Cohen's dz=%s（%s CI %s），量级粗判：%s。" % (
                        fmt(e.get("dz")), ci_level_txt,
                        _ci_txt(e.get("dz_ci_lo"), e.get("dz_ci_hi"), digits),
                        e.get("dz_magnitude") or "NA")
                else:
                    item["magnitude"] = "配对 rank-biserial=%s（%s CI %s）" % (
                        fmt(e.get("matched_rank_biserial")), ci_level_txt,
                        _ci_txt(e.get("matched_rank_biserial_ci_lo"),
                                e.get("matched_rank_biserial_ci_hi"), digits))
                item["uncertainty"] = "方法 %s：stat=%s，%s（α=%s）。" % (
                    method, fmt(t.get("stat")), fmt_p(p), alpha)
            elif len(grp) == 2:
                g1, g2 = grp[0], grp[1]
                item["direction"] = (
                    "%s 与 %s 的 %s 均值差（组1−组2）为 %s %s（%s CI %s）。" % (
                        g1, g2, a.get("var"), fmt(e.get("mean_diff")), a.get("unit") or "",
                        ci_level_txt, _ci_txt(e.get("mean_diff_ci_lo"), e.get("mean_diff_ci_hi"), digits)))
                if e.get("cohens_d") is not None:
                    item["magnitude"] = "Cohen's d=%s（%s CI %s），Hedges g=%s；量级粗判：%s。" % (
                        fmt(e.get("cohens_d")), ci_level_txt,
                        _ci_txt(e.get("cohens_d_ci_lo"), e.get("cohens_d_ci_hi"), digits),
                        fmt(e.get("hedges_g")), e.get("cohens_d_magnitude") or "NA")
                elif e.get("rank_biserial") is not None:
                    item["magnitude"] = (
                        "rank-biserial r=%s（%s CI %s）；Hodges–Lehmann 位移 %s %s（%s CI %s）；量级粗判：%s。" % (
                            fmt(e.get("rank_biserial")), ci_level_txt,
                            _ci_txt(e.get("rank_biserial_ci_lo"), e.get("rank_biserial_ci_hi"), digits),
                            fmt(e.get("hl_shift")), a.get("unit") or "", ci_level_txt,
                            _ci_txt(e.get("hl_ci_lo"), e.get("hl_ci_hi"), digits),
                            e.get("rank_biserial_magnitude") or "NA"))
                item["uncertainty"] = (
                    "方法 %s（%s）：statistic=%s，df=%s，%s；CI 与检验一致性：%s。" % (
                        method, (a.get("decision") or {}).get("reason", ""), fmt(t.get("stat")),
                        fmt(t.get("df")) if t.get("df") is not None else "NA", fmt_p(p),
                        (a.get("consistency") or {}).get("ci_excludes_zero_iff_p_lt_alpha")))
                if method == "mann_whitney":
                    caveats.append("非参数路径：结论针对分布/中位数（Hodges–Lehmann 位移），不针对均值。")
            elif len(grp) >= 3:
                item["direction"] = "分组变量 %s（%d 组：%s）对 %s 的总体差异。" % (
                    a.get("group_col"), len(grp),
                    ", ".join("%s n=%s" % (g, a.get("n_per_group", {}).get(g)) for g in grp),
                    a.get("var"))
                ph = a.get("posthoc") or []
                def _ph_p(x):
                    return x.get("p_tukey", x.get("p_holm", x.get("p_games_howell", 1.0))) or 1.0
                sig = [x for x in ph if _ph_p(x) < alpha]
                if sig:
                    ps = []
                    for x in sig[:6]:
                        if "p_tukey" in x:
                            ps.append("%s vs %s 均值差 %s（p_tukey=%s）" % (
                                x["g1"], x["g2"], fmt(x.get("mean_diff")), fmt_p(x["p_tukey"])))
                        elif "p_games_howell" in x:
                            ps.append("%s vs %s 均值差 %s（p_games_howell=%s）" % (
                                x["g1"], x["g2"], fmt(x.get("mean_diff")), fmt_p(x["p_games_howell"])))
                        else:
                            ps.append("%s vs %s（p_holm=%s，rank-biserial=%s）" % (
                                x["g1"], x["g2"], fmt_p(x.get("p_holm")), fmt(x.get("rank_biserial"))))
                    item["direction"] += " 校正后显著的事后比较：" + "；".join(ps) + "。"
                else:
                    item["direction"] += " 校正后未发现显著的事后比较。"
                effs = []
                if e.get("eta2") is not None:
                    effs.append("η²=%s（%s CI %s），ω²=%s，量级粗判：%s" % (
                        fmt(e.get("eta2")), ci_level_txt,
                        _ci_txt(e.get("eta2_ci_lo"), e.get("eta2_ci_hi"), digits),
                        fmt(e.get("omega2")), e.get("eta2_magnitude")))
                if e.get("eta2_H") is not None:
                    effs.append("η²_H=%s（bootstrap %s CI %s），ε²=%s，量级粗判：%s" % (
                        fmt(e.get("eta2_H")), ci_level_txt,
                        _ci_txt(e.get("eta2_H_ci_lo"), e.get("eta2_H_ci_hi"), digits),
                        fmt(e.get("epsilon2")), e.get("eta2_H_magnitude")))
                item["magnitude"] = "；".join(effs) if effs else "见 effect 字段"
                item["uncertainty"] = "总体检验 %s：stat=%s，%s；事后比较方法 %s（已多重校正）。" % (
                    method, fmt(t.get("stat")), fmt_p(t.get("p")), a.get("posthoc_method"))
            if not a.get("paired") and p is not None and p >= alpha:
                caveats.append("p ≥ α：当前样本没有足够证据拒绝无差异，不等于证明无差异；"
                               "如需等效性结论须预先定义界值并做等效检验。")
            sens = a.get("sensitivity_outliers_excluded")
            if sens:
                se = sens.get("effect", {})
                sp = sens.get("test", {}).get("p")
                if se.get("cohens_d") is not None:
                    sens_txt = "d=%s（%s CI %s）" % (
                        fmt(se.get("cohens_d")), ci_level_txt,
                        _ci_txt(se.get("cohens_d_ci_lo"), se.get("cohens_d_ci_hi"), digits))
                elif se.get("eta2_H") is not None:
                    sens_txt = "η²_H=%s" % fmt(se.get("eta2_H"))
                elif se.get("eta2") is not None:
                    sens_txt = "η²=%s" % fmt(se.get("eta2"))
                else:
                    sens_txt = ""
                caveats.append(
                    "敏感性分析（剔除异常标记记录，仅作对照、不替换主结果）：%s，%s，%s。" % (
                        sens.get("decision", {}).get("method"), fmt_p(sp), sens_txt))
                main_sig = p is not None and p < alpha
                sens_sig = sp is not None and sp < alpha
                if main_sig != sens_sig:
                    caveats.append(
                        "主分析与敏感性分析的显著性结论相反（主分析 %s，敏感性 %s），异常值处置需人工确认。"
                        % (fmt_p(p), fmt_p(sp)))
            if a.get("high_missing"):
                caveats.append("该变量缺失率 >50%，按规则不应做推断。")
            item["boundary"] = "观察性数据，组间差异不表示因果；结论限于所比较的组与数据覆盖范围。"
        elif kind == "correlate":
            stat_name = "r" if a.get("method") == "pearson" else "rho"
            val = a.get("r", a.get("rho"))
            item["direction"] = "%s 与 %s 呈%s相关：%s=%s（%s CI %s，n=%s，%s）。" % (
                a.get("x"), a.get("y"), a.get("direction", ""), stat_name, fmt(val),
                ci_level_txt, _ci_txt(a.get("ci_lo"), a.get("ci_hi"), digits),
                a.get("n"), fmt_p(a.get("p")))
            item["magnitude"] = "量级粗判：%s（%s=%s）。" % (
                a.get("magnitude"), stat_name, fmt(val))
            item["uncertainty"] = "方法 %s；正态性检验见 shapiro_x/shapiro_y；CI 与 p 一致性：%s。" % (
                a.get("method"), (a.get("consistency") or {}).get("ci_excludes_zero_iff_p_lt_alpha"))
            if a.get("p") is not None and a.get("p") >= alpha:
                caveats.append("p ≥ α：没有足够证据拒绝无相关，不等于证明无相关。")
            if a.get("sensitivity_outliers_excluded"):
                caveats.append("存在异常标记行；剔除异常后结果见 sensitivity_outliers_excluded。")
            item["boundary"] = "相关不等于因果；仅适用于数据覆盖范围与线性/单调关系口径。"
        elif kind == "regression":
            item["direction"] = "%s 每增加 1 %s，%s 平均变化 %s %s（%s CI %s；n=%s，R²=%s，%s）。" % (
                a.get("x"), a.get("x_unit") or "单位", a.get("y"), fmt(a.get("slope")),
                a.get("y_unit") or "单位", ci_level_txt,
                _ci_txt(a.get("slope_ci_lo"), a.get("slope_ci_hi"), digits), a.get("n"),
                fmt(a.get("R2")), fmt_p(a.get("p")))
            item["magnitude"] = "R²=%s（%s CI %s），量级粗判：%s；%s。" % (
                fmt(a.get("R2")), ci_level_txt,
                _ci_txt(a.get("R2_ci_lo"), a.get("R2_ci_hi"), digits),
                a.get("R2_magnitude"), a.get("direction"))
            item["uncertainty"] = "OLS 简单线性回归；CI 与 p 一致性：%s。" % (
                (a.get("consistency") or {}).get("ci_excludes_zero_iff_p_lt_alpha"))
            if a.get("p") is not None and a.get("p") >= alpha:
                caveats.append("p ≥ α：没有足够证据拒绝斜率为 0，不等于证明无关系。")
            if a.get("sensitivity_outliers_excluded"):
                caveats.append("存在异常标记行；剔除异常后结果见 sensitivity_outliers_excluded。")
            item["boundary"] = "仅可在数据覆盖的 x 范围内解释，不表示因果。"
        elif kind == "associate":
            item["direction"] = "%s 与 %s 的关联：χ²(%s)=%s，%s；Cramér's V=%s（%s CI %s）。" % (
                a.get("row_var"), a.get("col_var"), a.get("df"), fmt(a.get("chi2")),
                fmt_p(a.get("p")), fmt(a.get("cramers_v")), ci_level_txt,
                _ci_txt(a.get("cramers_v_ci_lo"), a.get("cramers_v_ci_hi"), digits))
            or_txt = ""
            if a.get("odds_ratio") is not None:
                or_txt = "；OR=%s（%s CI %s，%s）" % (
                    fmt(a.get("odds_ratio")), ci_level_txt,
                    _ci_txt(a.get("odds_ratio_ci_lo"), a.get("odds_ratio_ci_hi"), digits),
                    a.get("odds_ratio_ci_note"))
            item["magnitude"] = "关联强度量级粗判：%s%s。" % (
                a.get("cramers_v_magnitude"), or_txt)
            item["uncertainty"] = "n=%s；存在期望频数<5 时另报 Fisher 精确检验（%s）。" % (
                a.get("n"), fmt_p(a.get("fisher_p")) if a.get("fisher_p") is not None else "NA")
            if a.get("p") is not None and a.get("p") >= alpha:
                caveats.append("p ≥ α：没有足够证据拒绝无关联，不等于证明无关联。")
            item["boundary"] = "列联关联不表示因果；需结合抽样设计解释。"
        item["caveats"] = caveats
        item["ci_meaning"] = ci_meaning
        out["analyses"][aid] = item
    return out


def interpretations_markdown(interp):
    L = ["# 结果解释草案（数据驱动生成；数字均引用 analysis_summary.json）", "",
         "- case_id: `%s`；置信水平：%s" % (interp.get("case_id"), interp.get("confidence_level")),
         "- 口径说明：%s" % interp.get("ci_meaning"), ""]
    names = {"direction": "方向与估计", "magnitude": "大小", "uncertainty": "确定度",
             "boundary": "边界"}
    for aid, it in interp.get("analyses", {}).items():
        L.append("## %s（%s）" % (aid, it.get("kind")))
        if it.get("question"):
            L.append("> 任务问题：%s" % it["question"])
        for k in ("direction", "magnitude", "uncertainty", "boundary"):
            if it.get(k):
                L.append("- **%s**：%s" % (names[k], it[k]))
        if it.get("caveats"):
            L.append("- **注意事项**：")
            for c in it["caveats"]:
                L.append("  - %s" % c)
        if it.get("conclusion"):
            L.append("- **结论**：%s" % it["conclusion"])
        L.append("")
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.out, exist_ok=True)
    env = {
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "scipy": scipy.__version__ if HAVE_SCIPY else None,
        "matplotlib": matplotlib.__version__ if HAVE_MPL else None,
        "pandas": pd.__version__ if HAVE_PANDAS else None,
        "seed": 42,
        "timestamp": now_str(),
        "cmdline": " ".join(sys.argv),
        "plan": os.path.abspath(args.plan),
    }
    summary = {"status": "failed", "status_reason": "", "warnings": [],
               "case_id": None, "materials": {}, "analyses": {}, "figures": [],
               "environment": env, "human_review": [],
               "confidence_level": 0.95, "bootstrap": {}, "missing_pattern": {},
               "inputs_sha256": {}}
    try:
        with open(args.plan, encoding="utf-8") as fh:
            plan = json.load(fh)
        out_cfg = plan.get("output", {})
        seed = out_cfg.get("seed", 42)
        conf = float(out_cfg.get("confidence_level", 0.95))
        digits = out_cfg.get("digits", 3)
        bootstrap_n = int(out_cfg.get("bootstrap_n", 2000))
        env["seed"] = seed
        summary["case_id"] = plan.get("case_id")
        summary["confidence_level"] = conf
        summary["bootstrap"] = {"n_resamples": bootstrap_n, "seed": seed,
                                "method": "percentile bootstrap"}
        warnings = summary["warnings"]
        change_log = []
        base_dir = os.path.dirname(os.path.abspath(args.plan))

        materials = {}
        for spec in plan.get("materials", []):
            if spec.get("kind", "csv").lower() == "sqlite":
                p = spec.get("path")
                if not os.path.isabs(p):
                    p = os.path.join(base_dir, p)
                materials[spec["id"]] = {"id": spec["id"], "path": p, "kind": "sqlite",
                                         "spec": spec}
                continue
            mat = load_material(spec, base_dir, plan, warnings)
            rows, quality, dedup_info = build_clean(mat, plan, warnings, change_log)
            mat["clean"] = {"rows": rows, "quality": quality, "columns": quality,
                            "dedup_info": dedup_info}
            materials[mat["id"]] = mat

        run_queries(plan, materials, args.work, warnings)
        for qid, mat in materials.items():
            if "clean" in mat or mat.get("kind") == "sqlite":
                continue
            rows, quality, dedup_info = build_clean(mat, plan, warnings, change_log)
            mat["clean"] = {"rows": rows, "quality": quality, "columns": quality,
                            "dedup_info": dedup_info}
            materials[qid] = mat

        for mid, mat in materials.items():
            if "clean" not in mat:
                continue
            rows = mat["clean"]["rows"]
            n_dup = sum(1 for r in rows if not r["_keep"])
            spec = mat["spec"]
            dedup_spec = spec.get("dedup") or {}
            dinfo = mat["clean"].get("dedup_info", {})
            const_fields = []
            for fld, q in mat["clean"]["quality"].items():
                if q.get("type") == "numeric":
                    vals = [r[fld] for r in rows if r.get("_keep", True) and r.get(fld) is not None]
                    if len(vals) >= 2 and min(vals) == max(vals):
                        const_fields.append(fld)
            summary["materials"][mid] = {
                "path": mat["path"],
                "sha256": mat.get("sha256"),
                "rows_input": len(rows),
                "rows_kept": len(rows) - n_dup,
                "duplicates_dropped": n_dup,
                "dedup_keep": dedup_spec.get("keep", "first"),
                "dedup_reason": dedup_spec.get("reason", ""),
                "duplicate_groups": dinfo.get("duplicate_groups", 0),
                "duplicate_group_sizes": dinfo.get("group_sizes", []),
                "max_duplicate_group_size": dinfo.get("max_group_size", 1),
                "near_duplicates": dinfo.get("near_duplicates", []),
                "constant_fields": const_fields,
                "columns": mat["clean"]["quality"],
            }
            if mat.get("sha256"):
                summary["inputs_sha256"][mid] = mat["sha256"]

        mp = {}
        for mid, m in summary["materials"].items():
            mp[mid] = {}
            for fld, q in m["columns"].items():
                if q.get("missing_rate", 0.0) > 0:
                    mp[mid][fld] = {"missing_rate": q.get("missing_rate"),
                                    "n_missing_kept": q.get("n_missing_kept")}
        summary["missing_pattern"] = mp

        for a in plan.get("analyses", []):
            aid = a.get("id")
            kind = a.get("kind")
            if kind == "describe":
                res = analysis_describe(a, materials, warnings, digits, conf, seed, bootstrap_n)
            elif kind == "compare_groups":
                res = analysis_compare(a, materials, warnings, digits, conf, seed, bootstrap_n)
            elif kind == "correlate":
                res = analysis_correlate(a, materials, warnings, digits, conf, seed, bootstrap_n)
            elif kind == "regression":
                res = analysis_regress(a, materials, warnings, digits, conf, seed, bootstrap_n)
            elif kind == "associate":
                res = analysis_associate(a, materials, warnings, digits, conf, seed, bootstrap_n)
            else:
                res = {"status": "failed", "reason": "unknown kind %s" % kind}
            res["note"] = a.get("note")
            summary["analyses"][aid] = res

        if out_cfg.get("family_correction"):
            aids, pvals = [], []
            for aid, a in summary["analyses"].items():
                p0 = (a.get("test") or {}).get("p", a.get("p"))
                if a.get("status") == "success" and p0 is not None and not (
                        isinstance(p0, float) and math.isnan(p0)):
                    aids.append(aid)
                    pvals.append(float(p0))
            if pvals:
                adj = holm(pvals)
                for aid, pa in zip(aids, adj):
                    summary["analyses"][aid]["p_family_holm"] = float(pa)
                summary["family_correction"] = {
                    "method": "holm", "scope": "all successful analyses with a primary p value",
                    "alpha": round(1.0 - conf, 4),
                    "raw": {a: float(p) for a, p in zip(aids, pvals)},
                    "adjusted": {a: float(x) for a, x in zip(aids, adj)},
                }

        # human review items
        hr = []
        for mid, m in summary["materials"].items():
            for fld, q in m["columns"].items():
                if q["unit"] is None and q["type"] == "numeric":
                    hr.append("材料 %s 字段 %s 单位未注明，按原始数值分析，单位口径需人工确认" % (mid, fld))
                if q["n_coerce_fail"]:
                    hr.append("材料 %s 字段 %s 有 %d 处非数值内容被标记为缺失，需人工核实" % (mid, fld, q["n_coerce_fail"]))
                if q.get("missing_rate", 0.0) > 0.5:
                    hr.append("材料 %s 字段 %s 去重后缺失率 %.1f%% > 50%%，相关推断需人工确认" % (
                        mid, fld, 100 * q["missing_rate"]))
            if m.get("constant_fields"):
                hr.append("材料 %s 字段 %s 方差为 0（常数），相关推断需人工确认" % (
                    mid, m["constant_fields"]))
            if m["duplicates_dropped"]:
                hr.append("材料 %s 丢弃 %d 条重复记录（%s，keep=%s），假设需人工确认" % (
                    mid, m["duplicates_dropped"], m["dedup_reason"], m["dedup_keep"]))
            if m.get("near_duplicates"):
                hr.append("材料 %s 发现 %d 条大小写/空白差异的近重复记录（保留原记录，未自动删除），需人工确认" % (
                    mid, len(m["near_duplicates"])))
        for aid, a in summary["analyses"].items():
            sens = a.get("sensitivity_outliers_excluded")
            if sens:
                p_main = ((a.get("test") or {}).get("p", a.get("p")))
                p_sens = ((sens.get("test") or {}).get("p"))
                alpha = a.get("alpha") or (round(1.0 - conf, 4))
                if p_main is not None and p_sens is not None and (p_main < alpha) != (p_sens < alpha):
                    hr.append("分析 %s 主分析与敏感性分析显著性结论相反（%s vs %s），异常值处置需人工确认" % (
                        aid, fmt_p(p_main), fmt_p(p_sens)))
        summary["human_review"] = hr

        failed = [aid for aid, a in summary["analyses"].items() if a.get("status") == "failed"]
        if failed:
            any_ok = any(a.get("status") == "success" for a in summary["analyses"].values())
            summary["status"] = "partial" if any_ok else "failed"
            summary["status_reason"] = "部分分析失败：%s" % ", ".join(failed)
        else:
            summary["status"] = "success"
            summary["status_reason"] = "全部分析完成，数字由本脚本确定性计算"

        figs = make_figures(plan, materials, args.out, warnings)
        summary["figures"] = figs

        # write artifacts
        all_fields = sorted({f for m in materials.values() if "clean" in m
                             for f in m["clean"]["columns"]})
        with open(os.path.join(args.out, "cleaned_data.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(all_fields + ["_src_row", "_row_status"])
            for m in materials.values():
                if "clean" not in m:
                    continue
                for r in m["clean"]["rows"]:
                    w.writerow([("" if r.get(f) is None else r.get(f)) for f in all_fields]
                               + [r.get("_src_row"), ";".join(r["_status"])])
        with open(os.path.join(args.out, "change_log.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["rule_id", "material", "field", "src_row", "original", "new", "action", "reason", "formula"])
            for c in change_log:
                w.writerow([c["rule_id"], c["material"], c["field"], c["src_row"],
                            c["original"], c["new"], c["action"], c["reason"], c["formula"]])
        report_md = build_report(plan, summary)
        with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as fh:
            fh.write(report_md)
        interp = build_interpretations(summary, conf, digits)
        with open(os.path.join(args.out, "interpretation.json"), "w", encoding="utf-8") as fh:
            json.dump(interp, fh, ensure_ascii=False, indent=2)
        with open(os.path.join(args.out, "interpretation_draft.md"), "w", encoding="utf-8") as fh:
            fh.write(interpretations_markdown(interp))

        # data_quality.md
        L = ["# 数据质量报告", ""]
        for mid, m in summary["materials"].items():
            L.append("## 材料 `%s`" % mid)
            L.append("- 文件：%s" % m["path"])
            if m.get("sha256"):
                L.append("- 输入文件 SHA-256：`%s`" % m["sha256"])
            L.append("- 输入 %d 行，保留 %d 行，丢弃重复 %d 行（重复组 %d 个，最大组 %d 条）" % (
                m["rows_input"], m["rows_kept"], m["duplicates_dropped"],
                m.get("duplicate_groups", 0), m.get("max_duplicate_group_size", 1)))
            if m.get("near_duplicates"):
                L.append("- 近重复（大小写/空白差异）：%d 条，保留未删除" % len(m["near_duplicates"]))
            L.append("")
            L.append("| 字段 | 类型 | 单位 | 缺失(全) | 缺失(去重后) | 缺失率 | 异常 | QC违例 | 转换失败 | 换算 |")
            L.append("|-|-|-|-|-|-|-|-|-|-|")
            for fld, q in m["columns"].items():
                L.append("| %s | %s | %s | %d | %d | %.2f%% | %d | %d | %d | %d |" % (
                    fld, q["type"], q["unit"] if q["unit"] else "未注明（待人工确认）",
                    q["n_missing"], q.get("n_missing_kept", 0),
                    100.0 * (q.get("missing_rate") or 0.0),
                    q["n_outlier"], q["n_qc"], q["n_coerce_fail"], q["n_converted"]))
            L.append("")
        L.append("## 变更规则索引")
        L.append("- MISS-1 缺失标记；COERCE-1 数值强制转换失败（按缺失标记）；UNIT-1 单位换算；QC-1 质控越界标记；DEDUP-1 重复记录；OUTLIER-1 异常值标记（Tukey 1.5×IQR 且 3×MAD，仅标记不删除）。")
        L.append("- 完整行级记录见 change_log.csv；所有计数由脚本从同一张表计算，与 cleaned_data.csv 一致。")
        with open(os.path.join(args.out, "data_quality.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(L) + "\n")

        env_full = dict(summary["environment"])
        summary["environment"].pop("timestamp", None)
        summary["environment"].pop("cmdline", None)
        with open(os.path.join(args.out, "analysis_summary.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, ensure_ascii=False, indent=2)
        with open(os.path.join(args.out, "environment.log"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(env_full, ensure_ascii=False, indent=2) + "\n")
        summary["environment"] = env_full
        print("ANALYZE_OK status=%s analyses=%d figures=%d warnings=%d"
              % (summary["status"], len(summary["analyses"]), len(figs), len(warnings)))
    except Exception:
        tb = traceback.format_exc()
        summary["status"] = "failed"
        summary["status_reason"] = "脚本异常：%s" % tb.splitlines()[-1]
        summary["traceback"] = tb
        with open(os.path.join(args.out, "analysis_summary.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, ensure_ascii=False, indent=2)
        print("ANALYZE_FAILED")
        print(tb, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
