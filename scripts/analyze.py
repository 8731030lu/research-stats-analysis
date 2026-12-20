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
        return "NA"
    if p < 10 ** (-digits):
        return "<" + ("0." + "0" * (digits - 1) + "1")
    return fmt(p, digits)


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
        if not HAVE_PANDAS:
            raise RuntimeError("pandas required for xlsx material %s" % path)
        df = pd.read_excel(path, sheet_name=spec.get("sheet") or 0, header=None)
        parsed = [[("" if pd.isna(v) else str(v)) for v in row] for row in df.values.tolist()]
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
    if not HAVE_PANDAS and kind == "xlsx":
        raise RuntimeError("pandas required for xlsx material %s" % path)
    return {
        "id": spec.get("id"), "path": path, "kind": kind, "header": header,
        "rows_raw": rows_raw, "colspecs": colspecs, "colmap": colmap, "spec": spec,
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
    dedup = spec.get("dedup") or {}
    dedup_keys = dedup.get("keys") or None
    keep = dedup.get("keep", "first")
    dup_reason = dedup.get("reason", "整行完全一致视为重复记录")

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
        if dedup_keys:
            key_vals = [row.get(k) for k in dedup_keys]
            if any(kv is None for kv in key_vals):
                warnings.append("material %s: 行 %s 主键含缺失，跳过重复判定"
                                % (material["id"], raw.get("_src_row")))
            else:
                key = tuple(key_vals)
                if key in seen_keys:
                    row["_keep"] = False
                    row["_status"].append("duplicate")
                    change_log.append({"rule_id": "DEDUP-1", "material": material["id"],
                                       "field": ",".join(dedup_keys), "src_row": raw.get("_src_row"),
                                       "original": str(key), "new": "", "action": "duplicate_dropped",
                                       "reason": dup_reason + "（keep=%s）" % keep, "formula": ""})
                else:
                    seen_keys.add(key)
        else:
            key = tuple(sorted((k, row[k]) for k in row if not k.startswith("_")))
            if key in seen_keys:
                row["_keep"] = False
                row["_status"].append("duplicate")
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

    return rows, quality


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


def analysis_describe(a, materials, warnings, digits):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    var = a.get("var")
    by = a.get("by_group")
    groups = a.get("groups")
    ftype = mat["clean"]["columns"].get(var, {}).get("type", "numeric")
    unit = mat["clean"]["columns"].get(var, {}).get("unit")
    result = {"kind": "describe", "var": var, "unit": unit, "type": ftype, "by_group": by}
    if ftype == "date":
        vals = [str(r[var]) for r in rows if r.get("_keep", True) and r.get(var) is not None]
        result["n"] = len(vals)
        result["n_missing"] = quality.get(var, {}).get("n_missing", 0)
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
            out = {"n": n, "mean": float(np.mean(arr)), "sd": float(np.std(arr, ddof=1)) if n > 1 else None,
                   "median": float(np.median(arr)), "q1": float(np.quantile(arr, 0.25)),
                   "q3": float(np.quantile(arr, 0.75)),
                   "iqr": float(np.quantile(arr, 0.75) - np.quantile(arr, 0.25)),
                   "min": float(np.min(arr)), "max": float(np.max(arr)),
                   "skew": float(st.skew(arr)) if HAVE_SCIPY and n > 2 else None}
            out["n_missing"] = quality.get(var, {}).get("n_missing", 0)
            if n >= 2 and HAVE_SCIPY:
                tcrit = st.t.ppf(0.975, n - 1)
                se = out["sd"] / math.sqrt(n)
                out["mean_ci_lo"] = float(out["mean"] - tcrit * se)
                out["mean_ci_hi"] = float(out["mean"] + tcrit * se)
            else:
                out["mean_ci_lo"] = out["mean_ci_hi"] = None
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
                overall["n_missing"] = quality.get(var, {}).get("n_missing", 0)
                result["overall"] = overall
        else:
            result["overall"] = stats_for(get_kept_valid(rows, var))
    else:
        if by:
            gvals = groups if groups else sorted({r.get(by) for r in rows if r.get(by) is not None})
            result["groups"] = {}
            for g in gvals:
                vals = [r[var] for r in rows if r.get("_keep", True)
                        and r.get(by) == g and r.get(var) is not None]
                freq = {}
                for v in vals:
                    freq[str(v)] = freq.get(str(v), 0) + 1
                total = len(vals)
                result["groups"][str(g)] = {
                    "n": total,
                    "n_missing": sum(1 for r in rows if r.get("_keep", True)
                                     and r.get(by) == g and r.get(var) is None),
                    "frequencies": {k: {"count": c, "percent": round(100.0 * c / total, digits) if total else None}
                                    for k, c in sorted(freq.items(), key=lambda kv: -kv[1])}}
        vals = [r[var] for r in rows if r.get("_keep", True) and r.get(var) is not None]
        freq = {}
        for v in vals:
            freq[str(v)] = freq.get(str(v), 0) + 1
        total = len(vals)
        result["frequencies"] = {k: {"count": c, "percent": round(100.0 * c / total, digits) if total else None}
                                 for k, c in sorted(freq.items(), key=lambda kv: -kv[1])}
        result["n"] = total
        result["n_missing"] = quality.get(var, {}).get("n_missing", 0)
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
    wci = welch_diff_ci(x, y, alpha)
    effect = {"mean_diff": wci["diff"], "mean_diff_ci_lo": wci["ci_lo"],
              "mean_diff_ci_hi": wci["ci_hi"], "cohens_d": d,
              "cohens_d_ci_lo": dres.get("d_ci_lo"), "cohens_d_ci_hi": dres.get("d_ci_hi"),
              "hedges_g": g, "hedges_g_ci_lo": gci_lo, "hedges_g_ci_hi": gci_hi}
    if method == "mann_whitney":
        rb = rank_biserial(u.statistic, n1, n2)
        effect["rank_biserial"] = rb
        est, lo, hi = hl_estimate(np.asarray(x, float), np.asarray(y, float))
        effect["hl_shift"], effect["hl_ci_lo"], effect["hl_ci_hi"] = est, lo, hi

        def _rb_stat(rng):
            i = rng.integers(0, n1, n1)
            j = rng.integers(0, n2, n2)
            return rank_biserial(st.mannwhitneyu(x[i], y[j], alternative="two-sided").statistic,
                                 n1, n2)
        lo2, hi2 = boot_ci(_rb_stat, bootstrap_n, seed)
        effect["rank_biserial_ci_lo"], effect["rank_biserial_ci_hi"] = lo2, hi2
    return {"method_trail": trail,
            "decision": {"method": method, "reason": reason},
            "test": test, "effect": effect, "n1": n1, "n2": n2}


def analysis_compare(a, materials, warnings, digits):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    var = a.get("var")
    gcol = a.get("group_col")
    unit = mat["clean"]["columns"].get(var, {}).get("unit")
    alpha = a.get("alpha", 0.05)
    paired = bool(a.get("paired"))
    pair_col = a.get("pair_col")
    groups = a.get("groups")
    if groups:
        gvals = [g for g in groups]
    else:
        gvals = sorted({r.get(gcol) for r in rows if r.get(gcol) is not None})
    result = {"kind": "compare_groups", "var": var, "group_col": gcol, "unit": unit,
              "paired": paired, "alpha": alpha, "groups": [str(g) for g in gvals]}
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
    usable = {g: subsets[str(g)] for g in gvals if len(subsets[str(g)]) >= 2}
    if len(usable) < 2:
        result["status"] = "failed"
        result["reason"] = "少于 2 个组有足够样本量"
        return result

    gnames = list(usable.keys())
    # assumption trail
    trail = {"shapiro": {}, "levene": None}
    normal_ok = {}
    for g in gnames:
        sc = shapiro_check(np.asarray(usable[g], float), warnings, "%s group=%s" % (var, g))
        trail["shapiro"][g] = sc
        normal_ok[g] = (sc is None) or (sc["p"] >= alpha)
    if len(gnames) >= 2 and HAVE_SCIPY:
        W, p = st.levene(*[usable[g] for g in gnames], center="median")
        trail["levene"] = {"W": float(W), "p": float(p)}
        levene_ok = p >= alpha
    else:
        trail["levene"] = None
        levene_ok = True

    all_normal = all(normal_ok.values())
    any_small = any(len(usable[g]) < 30 for g in gnames)
    method = None
    reason = None
    if paired:
        if len(gnames) != 2:
            result["status"] = "failed"
            result["reason"] = "配对比较需要恰好 2 组"
            return result
        x, y = usable[gnames[0]], usable[gnames[1]]
        if pair_col:
            px = {r[pair_col]: r[var] for r in get_kept_valid(rows, var, gcol, gnames[0]) if r.get(pair_col) is not None}
            py = {r[pair_col]: r[var] for r in get_kept_valid(rows, var, gcol, gnames[1]) if r.get(pair_col) is not None}
            common = sorted(set(px) & set(py))
            x = [px[k] for k in common]
            y = [py[k] for k in common]
        else:
            n = min(len(x), len(y))
            x, y = x[:n], y[:n]
        dif = np.asarray(x, float) - np.asarray(y, float)
        sc = shapiro_check(dif, warnings, "%s paired diffs" % var)
        trail["paired_diff_shapiro"] = sc
        if HAVE_SCIPY:
            if sc is None or sc["p"] >= alpha:
                t = st.ttest_rel(x, y)
                method = "paired_t"
                dres = d_with_ci(np.asarray(x, float), np.asarray(y, float), alpha, paired=True)
                effect = {"dz": dres.get("d"), "dz_ci_lo": dres.get("d_ci_lo"),
                          "dz_ci_hi": dres.get("d_ci_hi")}
                test = {"stat": float(t.statistic), "df": int(t.df), "p": float(t.pvalue)}
            else:
                w = st.wilcoxon(x, y)
                method = "wilcoxon"
                W, n = float(w.statistic), len(x)
                denom = n * (n + 1) / 2.0
                r_paired = 1.0 - 2.0 * min(W, denom - W) / denom
                effect = {"matched_rank_biserial": r_paired}
                test = {"stat": W, "p": float(w.pvalue)}
                est = hl_estimate(np.asarray(x, float), np.asarray(y, float))
                effect["hl_shift"], effect["hl_ci_lo"], effect["hl_ci_hi"] = est
        else:
            method, test, effect = "unavailable", {}, {}
        reason = "配对设计：差值正态性 p=%s → %s" % (
            fmt_p(sc["p"]) if sc else "跳过", method)
    elif len(gnames) == 2:
        x = np.asarray(usable[gnames[0]], float)
        y = np.asarray(usable[gnames[1]], float)
        core = _two_group_core(x, y, alpha, a.get("bootstrap_n", 2000), a.get("seed", 42),
                               label="%s group=%s/%s" % (var, gnames[0], gnames[1]),
                               g1_label=str(gnames[0]), g2_label=str(gnames[1]))
        result["method_trail"] = core["method_trail"]
        result["decision"] = core["decision"]
        result["test"] = core["test"]
        result["effect"] = core["effect"]
        result["n_used"] = {"g1": core["n1"], "g2": core["n2"]}
        # sensitivity: same pipeline with outlier-flagged rows excluded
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
                sens = _two_group_core(xs, ys, alpha, a.get("bootstrap_n", 2000),
                                       a.get("seed", 42), label="%s sensitivity" % var)
                sens["n_outliers_excluded"] = {"g1": n_out1, "g2": n_out2}
            result["sensitivity_outliers_excluded"] = sens
    else:
        if all_normal and levene_ok:
            F = st.f_oneway(*[usable[g] for g in gnames])
            method = "anova"
            test = {"stat": float(F.statistic), "df_between": int(len(gnames) - 1),
                    "df_within": int(sum(len(usable[g]) for g in gnames) - len(gnames)),
                    "p": float(F.pvalue)}
            reason = "各组正态、方差齐 → 单因素 ANOVA"
            grand = np.concatenate([usable[g] for g in gnames])
            ss_total = float(((grand - grand.mean()) ** 2).sum())
            ss_within = float(sum(((np.asarray(usable[g], float) - np.mean(usable[g])) ** 2).sum() for g in gnames))
            ss_between = ss_total - ss_within
            df_b = len(gnames) - 1
            df_w = len(grand) - len(gnames)
            eta2 = ss_between / ss_total if ss_total > 0 else None
            ms_w = ss_within / df_w if df_w > 0 else None
            omega2 = (ss_between - df_b * ms_w) / (ss_total + ms_w) if ms_w is not None else None
            eta_lo, eta_hi = eta2_ci(float(F.statistic), df_b, df_w, alpha)
            effect = {"eta2": eta2, "eta2_ci_lo": eta_lo, "eta2_ci_hi": eta_hi,
                      "omega2": omega2}
            posthoc = tukey_pairs([np.asarray(usable[g], float) for g in gnames], alpha)
            if posthoc is None:
                warnings.append("compare %s: scipy.tukey_hsd 不可用，事后比较改用 Dunn+Holm" % a.get("id"))
                pairs = dunn_pairs([np.asarray(usable[g], float) for g in gnames])
                pvals = [p for _, _, _, p in pairs]
                adj = holm(pvals)
                posthoc = [{"g1": gnames[i], "g2": gnames[j], "z": z, "p_raw": p, "p_holm": a2}
                           for (i, j, z, p), a2 in zip(pairs, adj)]
                posthoc_method = "dunn_holm"
            else:
                posthoc = [{"g1": gnames[p["i"]], "g2": gnames[p["j"]],
                            "mean_diff": p["mean_diff"], "p_tukey": p["p"],
                            "ci_lo": p["ci_lo"], "ci_hi": p["ci_hi"]} for p in posthoc]
                posthoc_method = "tukey_hsd"
        else:
            H = st.kruskal(*[usable[g] for g in gnames])
            method = "kruskal_wallis"
            test = {"stat": float(H.statistic), "df": int(len(gnames) - 1), "p": float(H.pvalue)}
            reason = "正态性/方差齐性不满足或样本量小 → Kruskal–Wallis"
            N = sum(len(usable[g]) for g in gnames)
            eta_h = (float(H.statistic) - (len(gnames) - 1)) / (N - len(gnames)) if N > len(gnames) else None
            effect = {"eta2_H": eta_h}
            pairs = dunn_pairs([np.asarray(usable[g], float) for g in gnames])
            pvals = [p for _, _, _, p in pairs]
            adj = holm(pvals)
            posthoc = [{"g1": gnames[i], "g2": gnames[j], "z": z, "p_raw": p, "p_holm": a2}
                       for (i, j, z, p), a2 in zip(pairs, adj)]
            posthoc_method = "dunn_holm"
        result["posthoc_method"] = posthoc_method
        result["posthoc"] = posthoc
    if "decision" not in result:
        result["method_trail"] = trail
        result["decision"] = {"method": method, "reason": reason}
        result["test"] = test
        result["effect"] = effect
    result["status"] = "success"
    return result


def analysis_correlate(a, materials, warnings, digits):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    xf, yf = a.get("x"), a.get("y")
    pairs = [(r[xf], r[yf]) for r in rows if r.get("_keep", True)
             and r.get(xf) is not None and r.get(yf) is not None]
    n = len(pairs)
    if n < 3:
        return {"status": "failed", "reason": "有效成对样本 n=%d <3" % n, "n": n}
    xs = np.asarray([p[0] for p in pairs], float)
    ys = np.asarray([p[1] for p in pairs], float)
    method = a.get("method", "auto")
    sx = shapiro_check(xs, warnings, xf)
    sy = shapiro_check(ys, warnings, yf)
    if method == "auto":
        if (sx is None or sx["p"] >= 0.05) and (sy is None or sy["p"] >= 0.05):
            method = "pearson"
        else:
            method = "spearman"
    result = {"kind": "correlate", "x": xf, "y": yf, "method": method, "n": n,
              "shapiro_x": sx, "shapiro_y": sy}
    if method == "pearson":
        r, p = st.pearsonr(xs, ys)
        lo, hi = pearson_ci(float(r), n)
        result["r"] = float(r)
        result["p"] = float(p)
        result["ci_lo"], result["ci_hi"] = lo, hi
    else:
        rho, p = st.spearmanr(xs, ys)
        result["rho"] = float(rho)
        result["p"] = float(p)
        def _stat(rng):
            i = rng.integers(0, n, n)
            return float(st.spearmanr(xs[i], ys[i]).statistic)
        lo, hi = boot_ci(_stat, a.get("bootstrap_n", 2000), a.get("seed", 42))
        result["ci_lo"], result["ci_hi"] = lo, hi
    result["status"] = "success"
    return result


def analysis_regress(a, materials, warnings, digits):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    xf, yf = a.get("x"), a.get("y")
    pairs = [(r[xf], r[yf]) for r in rows if r.get("_keep", True)
             and r.get(xf) is not None and r.get(yf) is not None]
    n = len(pairs)
    if n < 3:
        return {"status": "failed", "reason": "有效成对样本 n=%d <3" % n, "n": n}
    xs = np.asarray([p[0] for p in pairs], float)
    ys = np.asarray([p[1] for p in pairs], float)
    if np.std(xs) == 0:
        return {"status": "failed", "reason": "x 无变异，无法回归", "n": n}
    res = st.linregress(xs, ys)
    tcrit = st.t.ppf(0.975, n - 2)
    result = {"kind": "regression", "x": xf, "y": yf, "n": n,
              "slope": float(res.slope), "slope_se": float(res.stderr),
              "slope_ci_lo": float(res.slope - tcrit * res.stderr),
              "slope_ci_hi": float(res.slope + tcrit * res.stderr),
              "intercept": float(res.intercept), "r": float(res.rvalue),
              "R2": float(res.rvalue ** 2), "p": float(res.pvalue),
              "x_unit": mat["clean"]["columns"].get(xf, {}).get("unit"),
              "y_unit": mat["clean"]["columns"].get(yf, {}).get("unit"),
              "status": "success"}
    return result


def analysis_associate(a, materials, warnings, digits):
    mat, rows, quality = rows_for(materials, a.get("material"), warnings)
    if mat is None:
        return {"status": "failed", "reason": "material missing"}
    rv, cv = a.get("row_var"), a.get("col_var")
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
              "row_levels": [str(v) for v in rvals], "col_levels": [str(v) for v in cvals],
              "table": table.tolist()}
    try:
        chi2, p, dof, expected = st.chi2_contingency(table, correction=False)
        result["chi2"], result["df"], result["p"], result["expected"] = float(chi2), int(dof), float(p), expected.tolist()
        k = min(len(rvals) - 1, len(cvals) - 1)
        V = math.sqrt(chi2 / (n * k)) if k > 0 and n > 0 else None
        result["cramers_v"] = float(V) if V is not None else None
        if len(rvals) == 2 and len(cvals) == 2:
            if float(np.min(expected)) < 5:
                odd, pf = st.fisher_exact(table)
                result["fisher_odds_ratio"] = float(odd)
                result["fisher_p"] = float(pf)
                result["note"] = "存在期望频数<5，另报 Fisher 精确检验"
        def _stat(rng):
            idx = rng.integers(0, n, n)
            t2 = np.zeros_like(table)
            for i in idx:
                t2[ri[pairs[i][0]], ci[pairs[i][1]]] += 1
            c2 = st.chi2_contingency(t2, correction=False)[0]
            kk = min(len(rvals) - 1, len(cvals) - 1)
            return math.sqrt(c2 / (n * kk)) if kk > 0 else None
        lo, hi = boot_ci(_stat, a.get("bootstrap_n", 2000), a.get("seed", 42))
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
    L.append("# 统计分析报告：%s" % plan.get("title", ""))
    L.append("")
    L.append("- case_id: `%s`" % plan.get("case_id"))
    L.append("- seed=%s；环境版本见 environment.log（含运行时间与命令行）" % (
        summary["environment"]["seed"]))
    L.append("")
    L.append("## 1 数据与清洗口径")
    for mid, m in summary["materials"].items():
        L.append("### 材料 `%s`（%s）" % (mid, m["path"]))
        L.append("- 输入 %d 行；去重保留 %d 行；丢弃重复 %d 行（策略：%s；理由：%s）"
                 % (m["rows_input"], m["rows_kept"], m["duplicates_dropped"],
                    m["dedup_keep"], m["dedup_reason"]))
        L.append("")
        L.append("| 字段 | 类型 | 单位 | 缺失标记 | 异常标记 | QC违例 | 转换失败 | 单位换算 |")
        L.append("|-|-|-|-|-|-|-|-|")
        for fld, q in m["columns"].items():
            L.append("| %s | %s | %s | %d | %d | %d | %d | %d |" % (
                fld, q["type"], q["unit"] or "未注明", q["n_missing"], q["n_outlier"],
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
                L.append("| 组 | n | 缺失 | mean | sd | median | Q1 | Q3 | IQR | min | max | skew | mean 95% CI |")
                L.append("|-|-|-|-|-|-|-|-|-|-|-|-|-|")
                for gname, s in (a.get("groups") or {}).items():
                    L.append("| %s | %d | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | [%s, %s] |" % (
                        gname, s["n"], s["n_missing"], fmt(s["mean"]), fmt(s["sd"]), fmt(s["median"]),
                        fmt(s["q1"]), fmt(s["q3"]), fmt(s["iqr"]), fmt(s["min"]), fmt(s["max"]),
                        fmt(s["skew"]), fmt(s["mean_ci_lo"]), fmt(s["mean_ci_hi"])))
                if a.get("overall"):
                    s = a["overall"]
                    L.append("| 全体 | %d | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | [%s, %s] |" % (
                        s["n"], s["n_missing"], fmt(s["mean"]), fmt(s["sd"]), fmt(s["median"]),
                        fmt(s["q1"]), fmt(s["q3"]), fmt(s["iqr"]), fmt(s["min"]), fmt(s["max"]),
                        fmt(s["skew"]), fmt(s["mean_ci_lo"]), fmt(s["mean_ci_hi"])))
            else:
                for gname, gs in (a.get("groups") or {}).items():
                    L.append("- 组 %s（n=%d，缺失 %d）：" % (gname, gs["n"], gs["n_missing"]))
                    for k, v in gs.get("frequencies", {}).items():
                        L.append("  - %s：%d（%s%%）" % (k, v["count"], fmt(v["percent"], 1)))
                L.append("")
                L.append("| 水平 | 频数 | 百分比 |")
                L.append("|-|-|-|")
                for k, v in a.get("frequencies", {}).items():
                    L.append("| %s | %d | %s%% |" % (k, v["count"], fmt(v["percent"], 1)))
            L.append("")
        elif a["kind"] == "compare_groups":
            L.append("- 组样本量：%s" % ", ".join("%s: n=%d" % (g, n) for g, n in a["n_per_group"].items()))
            tr = a.get("method_trail", {})
            disp = {"g1": (a.get("groups") or ["组1", "组2"])[0],
                    "g2": (a.get("groups") or ["组1", "组2"])[1]}
            for g, sc in tr.get("shapiro", {}).items():
                gshow = disp.get(g, g)
                if sc:
                    L.append("- Shapiro–Wilk（%s）: W=%.4f, p=%s" % (gshow, sc["W"], fmt_p(sc["p"])))
                else:
                    L.append("- Shapiro–Wilk（%s）: 未执行（n 不在 [3,5000]）" % gshow)
            lv = tr.get("levene")
            if lv:
                L.append("- Levene（中位数中心）: W=%.4f, p=%s" % (lv["W"], fmt_p(lv["p"])))
            if tr.get("paired_diff_shapiro"):
                sc = tr["paired_diff_shapiro"]
                L.append("- 差值 Shapiro–Wilk: W=%.4f, p=%s" % (sc["W"], fmt_p(sc["p"])))
            d = a["decision"]
            L.append("- 决策：**%s**（%s）" % (d["method"], d["reason"]))
            t = a["test"]
            if t and t.get("stat") is not None:
                if t.get("df") is not None:
                    L.append("- 检验：statistic=%.4f, df=%s, p=%s" % (t["stat"], fmt(t["df"]), fmt_p(t["p"])))
                else:
                    L.append("- 检验：statistic=%.4f, p=%s" % (t["stat"], fmt_p(t["p"])))
            e = a["effect"]
            if e.get("mean_diff") is not None:
                L.append("- 均值差（组1−组2）：%s %s，95%% CI [%s, %s]" % (
                    fmt(e["mean_diff"]), a["unit"] or "", fmt(e["mean_diff_ci_lo"]), fmt(e["mean_diff_ci_hi"])))
            if e.get("cohens_d") is not None:
                L.append("- Cohen's d=%s（95%% CI [%s, %s]）；Hedges g=%s（95%% CI [%s, %s]）" % (
                    fmt(e["cohens_d"]), fmt(e["cohens_d_ci_lo"]), fmt(e["cohens_d_ci_hi"]),
                    fmt(e["hedges_g"]), fmt(e["hedges_g_ci_lo"]), fmt(e["hedges_g_ci_hi"])))
            if e.get("dz") is not None:
                L.append("- Cohen's dz=%s（95%% CI [%s, %s]）" % (
                    fmt(e["dz"]), fmt(e["dz_ci_lo"]), fmt(e["dz_ci_hi"])))
            if e.get("rank_biserial") is not None:
                L.append("- rank-biserial r=%s（95%% CI [%s, %s]）" % (
                    fmt(e["rank_biserial"]), fmt(e["rank_biserial_ci_lo"]), fmt(e["rank_biserial_ci_hi"])))
            if e.get("matched_rank_biserial") is not None:
                L.append("- 配对 rank-biserial r=%s" % fmt(e["matched_rank_biserial"]))
            if e.get("hl_shift") is not None:
                L.append("- Hodges–Lehmann 位移=%s %s（95%% CI [%s, %s]）" % (
                    fmt(e["hl_shift"]), a["unit"] or "", fmt(e["hl_ci_lo"]), fmt(e["hl_ci_hi"])))
            if e.get("eta2") is not None:
                L.append("- η²=%s（95%% CI [%s, %s]）；ω²=%s" % (
                    fmt(e["eta2"]), fmt(e["eta2_ci_lo"]), fmt(e["eta2_ci_hi"]), fmt(e["omega2"])))
            if e.get("eta2_H") is not None:
                L.append("- η²_H=%s" % fmt(e["eta2_H"]))
            if a.get("posthoc"):
                L.append("- 事后比较（%s）：" % a.get("posthoc_method"))
                L.append("")
                L.append("| 比较 | 差异/z | p（校正后） | 备注 |")
                L.append("|-|-|-|-|")
                for ph in a["posthoc"]:
                    if "p_tukey" in ph:
                        L.append("| %s vs %s | %.4f | %s | Tukey（含 95%% CI [%s, %s]） |" % (
                            ph["g1"], ph["g2"], ph["mean_diff"], fmt_p(ph["p_tukey"]),
                            fmt(ph["ci_lo"]), fmt(ph["ci_hi"])))
                    else:
                        L.append("| %s vs %s | z=%.4f | %s | 原始 p=%s |" % (
                            ph["g1"], ph["g2"], ph["z"], fmt_p(ph["p_holm"]), fmt_p(ph["p_raw"])))
                L.append("")
            if a.get("sensitivity_outliers_excluded"):
                s = a["sensitivity_outliers_excluded"]
                if s:
                    if s["effect"].get("cohens_d") is not None:
                        es_txt = "d=%s（95%% CI [%s, %s]）" % (
                            fmt(s["effect"].get("cohens_d")), fmt(s["effect"].get("cohens_d_ci_lo")),
                            fmt(s["effect"].get("cohens_d_ci_hi")))
                    else:
                        es_txt = "rank-biserial r=%s（95%% CI [%s, %s]）" % (
                            fmt(s["effect"].get("rank_biserial")), fmt(s["effect"].get("rank_biserial_ci_lo")),
                            fmt(s["effect"].get("rank_biserial_ci_hi")))
                    L.append("- 敏感性分析（剔除异常标记记录，g1 剔除 %d 条 / g2 剔除 %d 条，仅作对照，不替换主结果）：%s；statistic=%.4f, p=%s；%s" % (
                        s.get("n_outliers_excluded", {}).get("g1", 0), s.get("n_outliers_excluded", {}).get("g2", 0),
                        s["decision"]["method"], s["test"].get("stat"),
                        fmt_p(s["test"].get("p")), es_txt))
                else:
                    L.append("- 敏感性分析：剔除异常后有效样本不足，未执行")
                L.append("")
        elif a["kind"] == "correlate":
            if a["method"] == "pearson":
                L.append("- Pearson r=%s（95%% CI [%s, %s]），n=%d，p=%s" % (
                    fmt(a["r"]), fmt(a["ci_lo"]), fmt(a["ci_hi"]), a["n"], fmt_p(a["p"])))
            else:
                L.append("- Spearman ρ=%s（95%% CI [%s, %s]，bootstrap），n=%d，p=%s" % (
                    fmt(a["rho"]), fmt(a["ci_lo"]), fmt(a["ci_hi"]), a["n"], fmt_p(a["p"])))
            L.append("")
        elif a["kind"] == "regression":
            L.append("- 斜率 b=%s（SE=%s，95%% CI [%s, %s]），截距=%s，R²=%s，n=%d，p=%s" % (
                fmt(a["slope"]), fmt(a["slope_se"]), fmt(a["slope_ci_lo"]), fmt(a["slope_ci_hi"]),
                fmt(a["intercept"]), fmt(a["R2"]), a["n"], fmt_p(a["p"])))
            L.append("- 口径：%s 每增加 1 %s，%s 平均变化 %s %s" % (
                a["y"], a["x_unit"] or "单位", a["x"], fmt(a["slope"]), a["y_unit"] or "单位"))
            L.append("")
        elif a["kind"] == "associate":
            L.append("- χ²(%d)=%s，p=%s；Cramér's V=%s（95%% CI [%s, %s]）" % (
                a["df"], fmt(a["chi2"]), fmt_p(a["p"]), fmt(a["cramers_v"]),
                fmt(a["cramers_v_ci_lo"]), fmt(a["cramers_v_ci_hi"])))
            if a.get("fisher_p") is not None:
                L.append("- Fisher 精确检验：OR=%s，p=%s（期望频数<5 时补充）" % (
                    fmt(a["fisher_odds_ratio"]), fmt_p(a["fisher_p"])))
            L.append("")
            L.append("| 行\\列 | %s |" % " | ".join(a["col_levels"]))
            L.append("|-|-|")
            for i, rv in enumerate(a["row_levels"]):
                L.append("| %s | %s |" % (rv, " | ".join(str(v) for v in a["table"][i])))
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
               "environment": env, "human_review": []}
    try:
        with open(args.plan, encoding="utf-8") as fh:
            plan = json.load(fh)
        env["seed"] = plan.get("output", {}).get("seed", 42)
        summary["case_id"] = plan.get("case_id")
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
            rows, quality = build_clean(mat, plan, warnings, change_log)
            colinfo = {}
            for fld, q in quality.items():
                colinfo[fld] = q
            for fld in colinfo:
                if colinfo[fld]["unit"] is None and colinfo[fld]["type"] == "numeric":
                    pass
            mat["clean"] = {"rows": rows, "quality": quality, "columns": colinfo}
            materials[mat["id"]] = mat

        run_queries(plan, materials, args.work, warnings)
        for qid, mat in materials.items():
            if "clean" in mat or mat.get("kind") == "sqlite":
                continue
            rows, quality = build_clean(mat, plan, warnings, change_log)
            mat["clean"] = {"rows": rows, "quality": quality, "columns": quality}
            materials[qid] = mat

        for mid, mat in materials.items():
            if "clean" not in mat:
                continue
            rows = mat["clean"]["rows"]
            n_dup = sum(1 for r in rows if not r["_keep"])
            spec = mat["spec"]
            dedup_spec = spec.get("dedup") or {}
            summary["materials"][mid] = {
                "path": mat["path"],
                "rows_input": len(rows),
                "rows_kept": len(rows) - n_dup,
                "duplicates_dropped": n_dup,
                "dedup_keep": dedup_spec.get("keep", "first"),
                "dedup_reason": dedup_spec.get("reason", ""),
                "columns": mat["clean"]["quality"],
            }

        for a in plan.get("analyses", []):
            aid = a.get("id")
            kind = a.get("kind")
            if kind == "describe":
                res = analysis_describe(a, materials, warnings, plan.get("output", {}).get("digits", 3))
            elif kind == "compare_groups":
                res = analysis_compare(a, materials, warnings, plan.get("output", {}).get("digits", 3))
            elif kind == "correlate":
                res = analysis_correlate(a, materials, warnings, plan.get("output", {}).get("digits", 3))
            elif kind == "regression":
                res = analysis_regress(a, materials, warnings, plan.get("output", {}).get("digits", 3))
            elif kind == "associate":
                res = analysis_associate(a, materials, warnings, plan.get("output", {}).get("digits", 3))
            else:
                res = {"status": "failed", "reason": "unknown kind %s" % kind}
            res["note"] = a.get("note")
            summary["analyses"][aid] = res

        # human review items
        hr = []
        for mid, m in summary["materials"].items():
            for fld, q in m["columns"].items():
                if q["unit"] is None and q["type"] == "numeric":
                    hr.append("材料 %s 字段 %s 单位未注明，按原始数值分析，单位口径需人工确认" % (mid, fld))
                if q["n_coerce_fail"]:
                    hr.append("材料 %s 字段 %s 有 %d 处非数值内容被标记为缺失，需人工核实" % (mid, fld, q["n_coerce_fail"]))
            if m["duplicates_dropped"]:
                hr.append("材料 %s 丢弃 %d 条重复记录（%s，keep=%s），假设需人工确认" % (
                    mid, m["duplicates_dropped"], m["dedup_reason"], m["dedup_keep"]))
        summary["human_review"] = hr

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
        with open(os.path.join(args.out, "analysis_summary.json"), "w", encoding="utf-8") as fh:
            env_full = dict(summary["environment"])
            summary["environment"].pop("timestamp", None)
            summary["environment"].pop("cmdline", None)
            json.dump(summary, fh, ensure_ascii=False, indent=2)
            summary["environment"] = env_full
        with open(os.path.join(args.out, "environment.log"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(summary["environment"], ensure_ascii=False, indent=2) + "\n")

        # data_quality.md
        L = ["# 数据质量报告", ""]
        for mid, m in summary["materials"].items():
            L.append("## 材料 `%s`" % mid)
            L.append("- 文件：%s" % m["path"])
            L.append("- 输入 %d 行，保留 %d 行，丢弃重复 %d 行" % (m["rows_input"], m["rows_kept"], m["duplicates_dropped"]))
            L.append("")
            L.append("| 字段 | 类型 | 单位 | 缺失 | 异常 | QC违例 | 转换失败 | 换算 |")
            L.append("|-|-|-|-|-|-|-|-|")
            for fld, q in m["columns"].items():
                L.append("| %s | %s | %s | %d | %d | %d | %d | %d |" % (
                    fld, q["type"], q["unit"] if q["unit"] else "未注明（待人工确认）",
                    q["n_missing"], q["n_outlier"], q["n_qc"], q["n_coerce_fail"], q["n_converted"]))
            L.append("")
        L.append("## 变更规则索引")
        L.append("- MISS-1 缺失标记；COERCE-1 数值强制转换失败（按缺失标记）；UNIT-1 单位换算；QC-1 质控越界标记；DEDUP-1 重复记录；OUTLIER-1 异常值标记（Tukey 1.5×IQR，仅标记不删除）。")
        L.append("- 完整行级记录见 change_log.csv；所有计数由脚本从同一张表计算，与 cleaned_data.csv 一致。")
        with open(os.path.join(args.out, "data_quality.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(L) + "\n")

        failed = [aid for aid, a in summary["analyses"].items() if a.get("status") == "failed"]
        if failed:
            summary["status"] = "partial" if summary["analyses"] else "failed"
            summary["status_reason"] = "部分分析失败：%s" % ", ".join(failed)
        else:
            summary["status"] = "success"
            summary["status_reason"] = "全部分析完成，数字由本脚本确定性计算"
        with open(os.path.join(args.out, "analysis_summary.json"), "w", encoding="utf-8") as fh:
            _ts = summary["environment"].pop("timestamp", None)
            _cmd = summary["environment"].pop("cmdline", None)
            json.dump(summary, fh, ensure_ascii=False, indent=2)
            summary["environment"]["timestamp"] = _ts
            summary["environment"]["cmdline"] = _cmd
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
