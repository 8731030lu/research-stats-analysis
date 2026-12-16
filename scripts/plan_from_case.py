#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""plan_from_case.py — 从 /input/case.json + 材料自动草拟 plan.json 并列出待确认问题

用法:
  python plan_from_case.py --case /input/case.json --out /app/work/plan.json
  python plan_from_case.py --case /input/case.json --task-md /input/task.md \
      --dictionary /input/data_dictionary.md --out /app/work/plan.json

设计原则:
  - 只做“读 + 统计 + 关键词匹配”的确定性草稿，所有推断都写进 clarify_questions；
  - 不修改原始材料、不填补数据；脚本对 csv/tsv/xlsx 用标准库读取（xlsx 复用 analyze.py 的兜底解析）；
  - 之后由 Agent 核对 clarify_questions 并补全 plan，再运行 analyze.py。
退出码: 0 成功（可带 clarify_questions）；2 用法/致命错误。
"""
import argparse
import json
import math
import os
import re
import sqlite3
import sys

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "missing", "-", "?", "#n/a", "nil"}
DATA_EXTS = (".csv", ".tsv", ".xlsx", ".db", ".sqlite", ".sqlite3")
ID_NAMES = {"id", "index", "no", "no.", "序号", "编号", "row_id", "rowid"}
UNIT_RE = re.compile(
    r"(?:^|[_\s（(\[])(cm|mm|km|m|kg|g|mg|μg|ug|µg|ml|mL|L|s|sec|ms|min|h|hr|hours?|days?|d|"
    r"years?|yr|°C|℃|MPa|kPa|Pa|GPa|%|percent|ppm|mg/L|μg/L|mmol/L|µmol/L|IU/L)(?:[_\s）)\]]|$)",
    re.IGNORECASE)
UNIT_HINT_KEYS = ("unit", "units", "单位")


def _norm_key(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(s).lower())


def _sanitize_id(s):
    s = re.sub(r"\W+", "_", str(s), flags=re.UNICODE).strip("_").lower()
    return s or "m"


def _is_missing(v):
    return v is None or str(v).strip().lower() in MISSING_TOKENS


def _to_float(s):
    if s is None:
        return None
    t = str(s).strip().replace(",", "")
    if not t:
        return None
    m = re.match(r"^([-+]?(?:\d[\d\.]*|\.\d+)(?:[eE][-+]?\d+)?)\s*(?:%|[A-Za-zµμ°℃]+)?$", t)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _looks_date(s):
    t = str(s).strip()
    return bool(re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}", t) or
                re.match(r"^\d{1,2}[-/]\d{1,2}[-/]\d{4}", t) or
                re.match(r"^\d{4}年\d{1,2}月", t))


def _parse_table(path, kind):
    """Returns list of rows (list of str), first row as header if header present."""
    import analyze  # local import: reuse stdlib csv/xlsx helpers
    if kind == "xlsx":
        return analyze.read_xlsx_stdlib(path, 0)
    text = analyze.read_text(path)
    delim = analyze.sniff_delim(text, "\t" if kind == "tsv" else None)
    return analyze.parse_csv_like(text, delim, None)


def profile_rows(rows):
    if not rows:
        return {"header": [], "n_rows": 0, "columns": [], "dup_rows": 0, "candidate_id": None}
    header = [str(h).strip().lstrip("\ufeff") for h in rows[0]]
    body = rows[1:]
    # drop fully empty rows
    body = [r for r in body if any(str(c).strip() != "" for c in r)]
    n_rows = len(body)
    columns = []
    for j, name in enumerate(header):
        vals = [str(r[j]) if j < len(r) and r[j] is not None else "" for r in body]
        nonmiss = [v for v in vals if not _is_missing(v)]
        n_missing = n_rows - len(nonmiss)
        nums = [_to_float(v) for v in nonmiss]
        n_num = sum(1 for x in nums if x is not None)
        n_date = sum(1 for v in nonmiss if _looks_date(v))
        n_diff = len(set(v.strip() for v in nonmiss))
        if len(nonmiss) > 0 and n_num >= 0.8 * len(nonmiss):
            ctype = "numeric"
        elif len(nonmiss) > 0 and n_date >= 0.8 * len(nonmiss):
            ctype = "date"
        else:
            ctype = "categorical"
        stats = None
        if ctype == "numeric" and n_num:
            arr = [x for x in nums if x is not None]
            mean = sum(arr) / len(arr)
            var = sum((x - mean) ** 2 for x in arr) / (len(arr) - 1) if len(arr) > 1 else 0.0
            sarr = sorted(arr)
            stats = {"n": len(arr), "mean": mean, "sd": math.sqrt(var),
                     "min": sarr[0], "max": sarr[-1],
                     "median": sarr[len(sarr) // 2] if len(sarr) % 2 else
                     0.5 * (sarr[len(sarr) // 2 - 1] + sarr[len(sarr) // 2])}
        top = None
        values = None
        if ctype == "categorical":
            cnt = {}
            for v in nonmiss:
                cnt[v.strip()] = cnt.get(v.strip(), 0) + 1
            top = sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
            if n_diff <= 20:
                values = sorted(cnt.keys())
        columns.append({"name": name, "type": ctype, "n_missing": n_missing,
                        "missing_rate": round(n_missing / n_rows, 4) if n_rows else 0.0,
                        "n_unique": n_diff, "stats": stats, "top_values": top,
                        "values": values, "unit": infer_unit(name)})
    # duplicate whole rows
    seen = set()
    dup = 0
    for r in body:
        key = tuple(str(c).strip() for c in r)
        if key in seen:
            dup += 1
        else:
            seen.add(key)
    candidate_id = None
    for c in columns:
        if _norm_key(c["name"]) in {_norm_key(x) for x in ID_NAMES} and c["n_unique"] == n_rows \
                and c["n_missing"] == 0 and c["type"] in ("numeric", "categorical"):
            candidate_id = c["name"]
            break
    return {"header": header, "n_rows": n_rows, "columns": columns,
            "dup_rows": dup, "candidate_id": candidate_id}


def infer_unit(name):
    if not name:
        return None
    m = UNIT_RE.search(str(name))
    if not m:
        return None
    # avoid matching single-letter 'm'/'d'/'g' buried in words without separators
    if m.group(1).lower() in ("m", "d", "g", "s", "l") and not re.search(
            r"[_（(\[\s]" + re.escape(m.group(1)) + r"[）)\]\s]?$", str(name)):
        return None
    return m.group(1)


def parse_dictionary(text):
    """Very small heuristic parser: field -> unit/description; global missing markers."""
    out = {"fields": {}, "missing_markers": [], "pk": None}
    if not text:
        return out
    lines = text.splitlines()
    for ln in lines:
        low = ln.lower()
        # global missing marker conventions
        if any(k in ln for k in ("缺失值", "缺失标记", "缺失编码", "missing value", "missing code", "missing marker")):
            cands = []
            cands += re.findall(r"`([^`]{1,12})`", ln)
            cands += re.findall(r"[\"“'‘]([A-Za-z0-9#\-\.\?]{1,12})[\"”'’]", ln)
            cands += re.findall(r"(?:编码|代码|标记为?|记为|表示为|code)\s*[:：为是]?\s*([A-Za-z0-9#\-\.\?]{1,12})", ln, re.I)
            for t in cands:
                tt = t.strip()
                if tt and tt.lower() != "n":
                    out["missing_markers"].append(tt)
        if any(k in low for k in ("主键", "primary key", "唯一标识", "unique id")):
            m = re.search(r"[`\"']?([A-Za-z_][\w]*)[`\"']?", ln)
            if m:
                out["pk"] = m.group(1)
        # field lines: `- name: description` or `| name | type | unit | desc |`
        m = re.match(r"^\s*[-*•]?\s*`?([A-Za-z_][\w\-\. ]*?)`?\s*[:：](.+)$", ln)
        if m:
            fname = m.group(1).strip()
            desc = m.group(2).strip()
            rec = {"desc": desc, "unit": None, "type": None}
            um = re.search(r"单位\s*[:：]?\s*([A-Za-zµμ°℃%/]+)", desc)
            if not um:
                um = re.search(r"[（(\[]\s*(?:单位\s*[:：]?)?([A-Za-zµμ°℃%/]+)\s*[）)\]]", desc)
            if um:
                rec["unit"] = um.group(1)
            if any(k in desc for k in ("分类", "类别", "名义", "categorical", "nominal", "binary")):
                rec["type"] = "categorical"
            elif any(k in desc for k in ("数值", "连续", "numeric", "continuous", "整数", "integer")):
                rec["type"] = "numeric"
            elif any(k in desc for k in ("日期", "时间", "date", "time")):
                rec["type"] = "date"
            out["fields"][fname] = rec
            continue
        if "|" in ln and ln.count("|") >= 3:
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if cells and re.match(r"^[A-Za-z_][\w\-\. ]*$", cells[0]) and \
                    not all(set(c) <= set("-: ") for c in cells):
                fname = cells[0]
                rec = {"desc": " | ".join(cells[1:]), "unit": None, "type": None}
                for c in cells[1:]:
                    if re.match(r"^[A-Za-zµμ°℃%/]+$", c) and len(c) <= 8:
                        rec["unit"] = rec["unit"] or c
                    if any(k in c for k in ("分类", "类别", "categorical", "nominal", "binary")):
                        rec["type"] = "categorical"
                    elif any(k in c for k in ("数值", "连续", "numeric", "continuous", "integer")):
                        rec["type"] = "numeric"
                    elif any(k in c for k in ("日期", "date")):
                        rec["type"] = "date"
                out["fields"][fname] = rec
    # dedupe missing markers
    seen = set()
    mm = []
    for t in out["missing_markers"]:
        tl = t.strip().lower()
        if tl and tl not in seen:
            seen.add(tl)
            mm.append(t.strip())
    out["missing_markers"] = mm
    return out


def extract_task_text(case, task_md_text=None):
    parts = []
    for k in ("description", "task", "prompt", "question", "objective",
              "summary", "requirements", "instructions", "scoring_notes"):
        v = case.get(k)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, str) and x.strip():
                    parts.append(x.strip())
                elif isinstance(x, dict):
                    for kk in ("text", "question", "prompt", "description", "task"):
                        if isinstance(x.get(kk), str):
                            parts.append(x[kk].strip())
    for k in ("questions", "tasks"):
        v = case.get(k)
        if isinstance(v, list):
            for x in v:
                if isinstance(x, str):
                    parts.append(x)
                elif isinstance(x, dict):
                    txt = x.get("question") or x.get("text") or x.get("description")
                    if txt:
                        parts.append(str(txt))
    if task_md_text:
        parts.append(task_md_text)
    return "\n".join(parts)


def split_sentences(text):
    out = []
    for ln in re.split(r"[\r\n]+", text or ""):
        ln = re.sub(r"^\s*(?:[-*•]|\d+[\.、\)）]|[（(]\d+[）)])\s*", "", ln).strip()
        if len(ln) < 4:
            continue
        for part in re.split(r"[。；;]", ln):
            part = part.strip()
            if len(part) >= 4:
                out.append(part)
    return out


def mentioned_columns(sentence, cols):
    low = sentence.lower()
    hits = []
    for c in cols:
        nm = c["name"]
        patterns = {nm.lower(), nm.lower().replace("_", " "), nm.lower().replace("_", "")}
        for p in patterns:
            if p and p in low:
                hits.append((low.find(p), c))
                break
    hits.sort(key=lambda x: x[0])
    seen = set()
    out = []
    for _, c in hits:
        if c["name"] not in seen:
            seen.add(c["name"])
            out.append(c)
    return out


def _best_pair_for(target, num_cols, sample_rows_idx):
    """Returns other numeric col by largest |Pearson r| with target (or first other)."""
    others = [c for c in num_cols if c["name"] != target]
    if not others:
        return None
    return others[0]


def draft_analyses(task_text, profiles, clarify):
    """profiles: list of {'material': mid, 'profile': {...}}"""
    analyses = []
    seen = set()

    def add(a):
        key = json.dumps({k: a.get(k) for k in ("kind", "material", "var", "x", "y", "group_col",
                                               "row_var", "col_var", "paired")},
                         sort_keys=True, ensure_ascii=False)
        if key in seen:
            return
        seen.add(key)
        a["id"] = "a%d" % (len(analyses) + 1)
        analyses.append(a)

    sentences = split_sentences(task_text)
    for sent in sentences:
        low = sent.lower()
        prof = profiles[0] if profiles else None
        if prof is None:
            break
        # prefer the material whose column name appears in sentence
        for cand in profiles:
            if any(c["name"].lower() in low for c in cand["profile"]["columns"]):
                prof = cand
                break
        mid = prof["material"]
        cols = prof["profile"]["columns"]
        nums = [c for c in cols if c["type"] == "numeric" and _norm_key(c["name"]) not in
                {_norm_key(x) for x in ID_NAMES} and c["n_unique"] > 1]
        cats = [c for c in cols if c["type"] == "categorical" and 2 <= c["n_unique"] <= 10]
        dates = [c for c in cols if c["type"] == "date"]
        men = mentioned_columns(sent, cols)
        men_num = [c for c in men if c["type"] == "numeric"]
        men_cat = [c for c in men if c["type"] == "categorical"]
        men_date = [c for c in men if c["type"] == "date"]

        wants_assoc = bool(re.search(r"列联|卡方|χ²|chi[\-\s]?square|contingency|交叉表|构成比|率之间|association", low))
        wants_reg = bool(re.search(r"回归|regression|斜率|slope|预测|predict", low))
        wants_corr = bool(re.search(r"相关|correlat|relationship between", low))
        wants_comp = bool(re.search(r"比较|差异|不同|组间|高于|低于|大于|小于|compare|difference|vs\.?|versus|"
                                    r"t[\-\s]?test|t 检验|方差分析|anova|检验.*(?:均值|中位数)|是否.*(?:相同|一致)", low))
        wants_desc = bool(re.search(r"描述|describe|汇总|summary|分布|均值|中位数|标准差|四分位|统计量|profile", low))
        if not (wants_assoc or wants_reg or wants_corr or wants_comp or wants_desc):
            continue
        note = sent[:160]

        if wants_assoc:
            pair = men_cat[:2]
            if len(pair) < 2:
                pair = (men_cat + [c for c in cats if c not in men_cat])[:2]
            if len(pair) == 2:
                add({"kind": "associate", "material": mid, "row_var": pair[0]["name"],
                     "col_var": pair[1]["name"], "note": note})
                if len(men_cat) < 2:
                    clarify.append("列联分析自动选择 %s × %s（任务句未同时点名两列），请确认变量对。"
                                   % (pair[0]["name"], pair[1]["name"]))
            else:
                clarify.append("任务句疑似要求列联/卡方分析，但未找到两个分类变量: %s" % note)
            continue

        if wants_corr or wants_reg:
            pair = men_num[:2]
            if len(pair) < 2:
                pool = men_num + [c for c in nums if c not in men_num]
                pair = pool[:2]
            if len(pair) == 2:
                c0, c1 = pair[0], pair[1]
                if wants_corr:
                    add({"kind": "correlate", "material": mid, "x": c0["name"], "y": c1["name"],
                         "method": "auto", "note": note})
                if wants_reg:
                    xc, yc = c0, c1
                    cn = {c["name"]: c for c in cols}
                    m = re.search(r"([A-Za-z_]\w*)\s*[~～]\s*([A-Za-z_]\w*)", sent)
                    if m and m.group(1) in cn and m.group(2) in cn:
                        yc, xc = cn[m.group(1)], cn[m.group(2)]
                    else:
                        out0 = _default_outcome([c0, c1])
                        if out0 is not None and out0["name"] == c0["name"]:
                            xc, yc = c1, c0
                    add({"kind": "regression", "material": mid, "x": xc["name"], "y": yc["name"],
                         "note": note})
                if len(men_num) < 2:
                    clarify.append("%s 的变量对为自动候选（%s, %s），请按数据字典核对 x/y 方向。"
                                   % ("相关/回归" if (wants_corr and wants_reg) else
                                      ("相关" if wants_corr else "回归"), c0["name"], c1["name"]))
            else:
                clarify.append("任务句要求%s，但可用数值列不足 2 个: %s" %
                               ("相关/回归" if (wants_corr and wants_reg) else
                                ("相关" if wants_corr else "回归"), note))
            continue

        kind = "compare_groups" if wants_comp else "describe"

        if kind == "compare_groups":
            yc = men_num[0] if men_num else None
            if yc is None:
                yc = _default_outcome(nums)
            gc = men_cat[0] if men_cat else None
            if gc is None:
                mby = re.search(r"(?:按|根据|分组|by|group(?:ed)?\s+by|between)\s*[`\"']?([A-Za-z_][\w]*)", sent, re.I)
                if mby:
                    for c in cols:
                        if c["name"].lower() == mby.group(1).lower():
                            gc = c
                            break
            if gc is None:
                cands = [c for c in cats if c["n_unique"] == 2] or cats
                if cands:
                    gc = cands[0]
                    if not men_cat:
                        clarify.append("比较分析的分组列自动选为 %s（%d 个水平），请确认组别语义与两组/多组设计。"
                                       % (gc["name"], gc["n_unique"]))
            paired = bool(re.search(r"配对|paired|前后|before[\s\-/]?after|同一(?:对象|样本|受试者)", low))
            pair_col = None
            if paired:
                for c in cols:
                    if c["name"].lower() in ("subject", "subject_id", "patient", "patient_id",
                                             "pair", "pair_id", "id", "sample_id") and \
                            c["n_unique"] < prof["profile"]["n_rows"]:
                        pair_col = c["name"]
                        break
                if pair_col is None:
                    clarify.append("任务句疑似配对设计，但未识别配对键列；请在 plan 的 pair_col 指明，"
                                   "否则脚本将按行序配对（风险高）。")
            if yc is not None and gc is not None and yc["name"] != gc["name"]:
                a = {"kind": "compare_groups", "material": mid, "var": yc["name"],
                     "group_col": gc["name"], "paired": paired, "note": note}
                if pair_col:
                    a["pair_col"] = pair_col
                # explicit level subset mentioned in the sentence (e.g. "setosa 与 versicolor")
                lv = gc.get("values") or []
                if lv:
                    found = []
                    for v in lv:
                        pos = low.find(str(v).lower())
                        if pos >= 0:
                            found.append((pos, v))
                    found.sort(key=lambda x: x[0])
                    if len(found) >= 2:
                        a["groups"] = [v for _, v in found]
                add(a)
                # threshold-split style tasks: record clarification if a numeric split is described
                if not men_cat and re.search(r"[≤≥<>]=?\s*\d", sent):
                    clarify.append("任务句描述了数值阈值分组（如 ≤ / > 某值），但数据中没有该分组列；"
                                   "需在 plan 的 groups 或上游 SQL/派生列中显式生成分组（如 CASE WHEN），"
                                   "或确认使用既有分类列 %s。" % gc["name"])
            else:
                clarify.append("比较分析未能确定因变量/分组列，请补写 plan.analyses: %s" % note)
            continue

        if kind == "describe":
            vc = (men_num + men_cat + men_date)
            vc = vc[0] if vc else _default_outcome(nums)
            if vc is None and cols:
                vc = cols[0]
            if vc is None:
                continue
            a = {"kind": "describe", "material": mid, "var": vc["name"], "note": note}
            by_group = None
            if men_cat and men_cat[0]["name"] != vc["name"]:
                by_group = men_cat[0]["name"]
            elif re.search(r"分组|按|各|by|group|组间|不同(?:组|类别|物种|品种)|每组|分别", low):
                cands = [c for c in cats if c["name"] != vc["name"]]
                if cands:
                    by_group = cands[0]["name"]
            if by_group:
                a["by_group"] = by_group
            add(a)
            continue

    if not analyses and profiles:
        prof = profiles[0]
        cols = prof["profile"]["columns"]
        nums = [c for c in cols if c["type"] == "numeric" and _norm_key(c["name"]) not in
                {_norm_key(x) for x in ID_NAMES} and c["n_unique"] > 1]
        vc = _default_outcome(nums) or (cols[0] if cols else None)
        cats = [c for c in cols if c["type"] == "categorical" and 2 <= c["n_unique"] <= 10]
        if vc is not None:
            a = {"kind": "describe", "material": prof["material"], "var": vc["name"],
                 "note": "默认草稿：任务文本未匹配到明确分析类型，先做描述统计"}
            if cats:
                a["by_group"] = cats[0]["name"]
            add(a)
            clarify.append("未从任务文本匹配到明确的分析类型，已生成默认描述统计草稿（%s）；请按任务要求补充/修改 analyses。"
                           % vc["name"])
    return analyses


def _default_outcome(nums):
    if not nums:
        return None
    priority = ("strength", "score", "price", "target", "outcome", "result", "sales", "mpg",
                "petal_width", "sepal_length", "value")
    for kw in priority:
        for c in nums:
            nm = c["name"].lower()
            if nm == kw or nm.startswith(kw + "_") or nm.endswith("_" + kw) or kw in nm.split("_"):
                return c
    best = None
    for c in nums:
        st = c["stats"]
        if not st or not st["mean"]:
            continue
        cv = st["sd"] / abs(st["mean"]) if st["mean"] else 0
        if best is None or cv > best[0]:
            best = (cv, c)
    return best[1] if best else nums[0]


def draft_figures(analyses, profiles_by_material):
    figs = []
    seen = set()

    def add(f):
        key = json.dumps(f, sort_keys=True, ensure_ascii=False)
        if key in seen:
            return
        seen.add(key)
        f["id"] = "fig%d" % (len(figs) + 1)
        figs.append(f)

    for a in analyses:
        mid = a.get("material")
        prof = profiles_by_material.get(mid, {})
        colmap = {c["name"]: c for c in prof.get("columns", [])}
        if a["kind"] == "compare_groups" and a.get("group_col") in colmap and a.get("var") in colmap:
            add({"kind": "box", "material": mid, "var": a["var"], "group_col": a["group_col"],
                 "title": "%s 按 %s 分组（箱线图）" % (a["var"], a["group_col"])})
        elif a["kind"] == "describe" and a.get("var") in colmap:
            c = colmap[a["var"]]
            if c["type"] == "numeric":
                if a.get("by_group") and a["by_group"] in colmap:
                    add({"kind": "box", "material": mid, "var": a["var"],
                         "group_col": a["by_group"],
                         "title": "%s 按 %s 分组" % (a["var"], a["by_group"])})
                else:
                    add({"kind": "hist", "material": mid, "var": a["var"],
                         "title": "%s 分布" % a["var"]})
                    add({"kind": "qq", "material": mid, "var": a["var"],
                         "title": "%s 正态 QQ 图" % a["var"]})
        elif a["kind"] in ("correlate", "regression") and a.get("x") in colmap and a.get("y") in colmap:
            add({"kind": "scatter", "material": mid, "x": a["x"], "y": a["y"],
                 "fit": a["kind"] == "regression",
                 "title": "%s 与 %s（散点）" % (a["x"], a["y"])})
        if len(figs) >= 8:
            break
    return figs


def resolve_path(p, case_dir, input_dir):
    if not p:
        return None
    p = os.path.expanduser(str(p))
    if os.path.isabs(p):
        return p if os.path.exists(p) else p
    for base in (case_dir, input_dir, "/input", "/app/input", "/app/work"):
        cand = os.path.normpath(os.path.join(base, p))
        if os.path.exists(cand):
            return cand
    return os.path.normpath(os.path.join(case_dir, p))


def norm_entries(v):
    out = []
    if isinstance(v, str):
        out.append({"path": v})
    elif isinstance(v, dict):
        if any(k in v for k in ("path", "file", "filepath", "filename", "source", "src")):
            out.append(v)
        else:
            for key in ("files", "items", "materials", "resources", "datasets", "data"):
                if isinstance(v.get(key), (list, dict, str)):
                    out.extend(norm_entries(v[key]))
    elif isinstance(v, list):
        for x in v:
            out.extend(norm_entries(x))
    return out


def main():
    ap = argparse.ArgumentParser(description="从 case.json 自动草拟 plan.json")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task-md", default=None)
    ap.add_argument("--dictionary", default=None, help="数据字典/字段说明文件（.md/.txt）")
    ap.add_argument("--out", default="/app/work/plan.json")
    ap.add_argument("--profile-out", default=None, help="可选：输出列 profile JSON")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.case):
        print("PLAN_FROM_CASE_ERROR: case file not found: %s" % args.case, file=sys.stderr)
        return 2
    with open(args.case, encoding="utf-8") as fh:
        case = json.load(fh)
    case_dir = os.path.dirname(os.path.abspath(args.case))
    input_dir = "/input" if os.path.isdir("/input") else case_dir
    case_id = case.get("case_id") or case.get("id") or os.path.splitext(os.path.basename(args.case))[0]
    title = case.get("title") or case.get("name") or ("统计分析：" + str(case_id))

    task_md_text = None
    task_md_path = args.task_md
    if task_md_path is None:
        for cand in (os.path.join(input_dir, "task.md"), os.path.join(case_dir, "task.md")):
            if os.path.exists(cand):
                task_md_path = cand
                break
    if task_md_path and os.path.exists(task_md_path):
        with open(task_md_path, encoding="utf-8", errors="replace") as fh:
            task_md_text = fh.read()

    dict_text = None
    dict_path = args.dictionary
    if dict_path is None:
        for key in ("dictionary", "data_dictionary", "data_dict", "schema"):
            v = case.get(key)
            if isinstance(v, str):
                cand = resolve_path(v, case_dir, input_dir)
                if cand and os.path.exists(cand):
                    dict_path = cand
                    break
        if dict_path is None:
            for base in (input_dir, case_dir, os.path.join(input_dir, "data")):
                if not os.path.isdir(base):
                    continue
                for name in sorted(os.listdir(base)):
                    low = name.lower()
                    if low.endswith((".md", ".txt")) and any(k in low for k in
                                                             ("dict", "dictionary", "schema", "data_dictionary", "数据字典")):
                        dict_path = os.path.join(base, name)
                        break
                if dict_path:
                    break
    if dict_path and os.path.exists(dict_path):
        with open(dict_path, encoding="utf-8", errors="replace") as fh:
            dict_text = fh.read()
    dictinfo = parse_dictionary(dict_text or "")

    # ---- locate materials ----
    raw_entries = []
    for key in ("materials", "inputs", "files", "resources", "datasets", "data_files", "data"):
        v = case.get(key)
        if v:
            raw_entries.extend(norm_entries(v))
    if isinstance(case.get("environment"), dict):
        for key in ("materials", "resources", "files"):
            if case["environment"].get(key):
                raw_entries.extend(norm_entries(case["environment"][key]))
    entries = []
    seen_paths = set()
    for e in raw_entries:
        p = e.get("path") or e.get("file") or e.get("filepath") or e.get("filename") or \
            e.get("source") or e.get("src")
        if not p:
            continue
        rp = resolve_path(p, case_dir, input_dir)
        if not rp or not os.path.exists(rp):
            continue
        if os.path.isdir(rp):
            for name in sorted(os.listdir(rp)):
                fp = os.path.join(rp, name)
                if os.path.isfile(fp) and name.lower().endswith(DATA_EXTS) and fp not in seen_paths:
                    seen_paths.add(fp)
                    entries.append({"path": fp, "id": e.get("id") or e.get("name")})
            continue
        if rp in seen_paths:
            continue
        if not rp.lower().endswith(DATA_EXTS) and str(e.get("kind", "")).lower() not in ("sqlite", "db"):
            continue
        seen_paths.add(rp)
        entries.append({"path": rp, "id": e.get("id") or e.get("name"),
                        "kind": e.get("kind") or e.get("type")})
    if not entries:
        # fallback: scan input dir for data files
        for base in (input_dir, case_dir, os.path.join(input_dir, "data")):
            if not os.path.isdir(base):
                continue
            for name in sorted(os.listdir(base)):
                fp = os.path.join(base, name)
                low = name.lower()
                if os.path.isfile(fp) and low.endswith(DATA_EXTS) and fp not in seen_paths and \
                        low not in ("case.json",):
                    seen_paths.add(fp)
                    entries.append({"path": fp, "id": None})

    clarify = []
    plan_materials = []
    queries = []
    profiles = []
    material_ids = {}
    for e in entries:
        path = e["path"]
        ext = os.path.splitext(path)[1].lower()
        base_kind = {".csv": "csv", ".tsv": "tsv", ".xlsx": "xlsx",
                     ".db": "sqlite", ".sqlite": "sqlite", ".sqlite3": "sqlite"}.get(ext)
        if base_kind is None:
            clarify.append("材料 %s 类型不在支持范围（csv/tsv/xlsx/sqlite），已跳过。" % path)
            continue
        mid = _sanitize_id(e.get("id") or os.path.splitext(os.path.basename(path))[0])
        base_mid, k = mid, 2
        while mid in material_ids:
            mid = "%s_%d" % (base_mid, k)
            k += 1
        material_ids[mid] = path
        if base_kind == "sqlite":
            plan_materials.append({"id": mid, "path": path, "kind": "sqlite"})
            try:
                con = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True)
                cur = con.cursor()
                tables = [r[0] for r in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                if not tables:
                    clarify.append("SQLite 数据库 %s 没有用户表。" % os.path.basename(path))
                for t in tables:
                    qid = "q_" + _sanitize_id(t)
                    cur.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""'))
                    ntotal = cur.fetchone()[0]
                    cur.execute('SELECT * FROM "%s" LIMIT 3000' % t.replace('"', '""'))
                    rows = [["" if v is None else str(v) for v in r] for r in cur.fetchall()]
                    cols = [d[0] for d in cur.description]
                    prof = profile_rows([cols] + rows)
                    prof["table"] = t
                    prof["table_rows"] = ntotal
                    qkeys = None
                    if prof.get("candidate_id"):
                        qkeys = [c for c in cols if c != prof["candidate_id"]]
                        clarify.append("表 %s：列 %s 唯一且像自增主键，SQL 查询草稿去重键排除该列"
                                       "（其余全部列相同视为重复录入）；若它是业务主键请改 dedup_keys。"
                                       % (t, prof["candidate_id"]))
                    queries.append({"id": qid, "material": mid,
                                    "sql": 'SELECT * FROM "%s"' % t.replace('"', '""'),
                                    "dedup_keys": qkeys,
                                    "dedup_reason": "整行完全一致（不含自增主键）视为重复录入，保留第一条"})
                    profiles.append({"material": qid, "source": path, "kind": "sqlite",
                                     "table": t, "profile": prof})
                    if ntotal > 3000:
                        clarify.append("表 %s 共 %d 行，草稿查询为全表 SELECT *；若任务只涉及子集请改写"
                                       " plan.queries 的 SQL 并在 SQL 内做过滤/派生列。" % (t, ntotal))
                con.close()
            except Exception as ex:
                clarify.append("SQLite 读取失败（%s）：请人工检查数据库文件。" % ex)
            continue
        # csv/tsv/xlsx
        try:
            rows = _parse_table(path, base_kind)
        except Exception as ex:
            clarify.append("材料 %s 读取失败（%s），已跳过。" % (os.path.basename(path), ex))
            continue
        prof = profile_rows(rows)
        # apply dictionary hints
        dfields_low = {k.lower(): v for k, v in dictinfo["fields"].items()}
        colspecs = []
        for c in prof["columns"]:
            nm = c["name"]
            drec = dfields_low.get(nm.lower())
            unit = c["unit"]
            unit_note = None
            ctype = c["type"]
            if drec:
                if drec.get("unit"):
                    unit = drec["unit"]
                if drec.get("type"):
                    ctype = drec["type"]
                unit_note = drec.get("desc", "")[:120] or None
            if unit is None:
                unit_note = unit_note or "未在材料/字典中确认单位，待人工确认"
            c["type"] = ctype
            c["unit"] = unit
            is_pct = bool((unit and ("%" in str(unit) or "percent" in str(unit).lower())) or
                          re.search(r"(?:^|_)(?:pct|percent|percentage|rate)(?:_|$)", nm.lower()))
            colspecs.append({
                "raw": nm, "field": nm, "type": ctype, "unit": unit,
                "unit_note": unit_note, "convert_factor": None, "percent": is_pct,
                "qc_range": [None, None], "qc_note": None,
                "missing_markers": list(dictinfo["missing_markers"]),
            })
        dedup_keys = None
        if prof["candidate_id"]:
            dedup_keys = [c["name"] for c in prof["columns"] if c["name"] != prof["candidate_id"]]
            clarify.append("材料 %s：列 %s 取值唯一且像行号/主键，去重时默认排除该列（"
                           "否则新增行号的重复录入无法识别）；请确认它不是业务主键。"
                           % (mid, prof["candidate_id"]))
        if prof["dup_rows"]:
            clarify.append("材料 %s 有 %d 行整行完全重复：草稿按整行去重 keep=first；若为合法的重复测量/"
                           "平行样请修改 plan 的 dedup 或分析设计。" % (mid, prof["dup_rows"]))
        plan_materials.append({
            "id": mid, "path": path, "kind": base_kind, "encoding_hint": None,
            "sep_hint": None, "header_row": 0, "columns": colspecs,
            "dedup": {"keys": dedup_keys if dedup_keys else None, "keep": "first",
                      "reason": "整行完全一致（%s）视为重复录入，保留第一条" %
                                ("不含行号列 " + prof["candidate_id"] if dedup_keys else "含全部列")},
            "drop_columns": [],
        })
        profiles.append({"material": mid, "source": path, "kind": base_kind, "profile": prof})

    # units / clarify summary
    missing_unit = []
    id_name_keys = {_norm_key(x) for x in ID_NAMES}
    for p in profiles:
        for c in p["profile"]["columns"]:
            if c["type"] == "numeric" and not c.get("unit") and \
                    _norm_key(c["name"]) not in id_name_keys:
                missing_unit.append("%s.%s" % (p["material"], c["name"]))
    if missing_unit:
        clarify.append("以下数值列未确认单位（按原始数值分析，未做换算）：%s。请查数据字典后在 plan 中填 "
                       "unit / unit_note；若字典给出换算（如 g→mg）请填 convert_factor 与 convert_to_unit。"
                       % ", ".join(missing_unit[:15]) + (" 等" if len(missing_unit) > 15 else ""))

    task_text = extract_task_text(case, task_md_text)

    # explicit structured tasks from case.json (if any)
    analyses = []
    for key in ("analyses", "required_analyses", "tasks"):
        v = case.get(key)
        if isinstance(v, list) and any(isinstance(x, dict) and x.get("kind") in
                                       ("describe", "compare_groups", "correlate", "regression", "associate")
                                       for x in v):
            for x in v:
                if isinstance(x, dict) and x.get("kind"):
                    x = dict(x)
                    x.setdefault("material", profiles[0]["material"] if profiles else "m1")
                    x.setdefault("id", "a%d" % (len(analyses) + 1))
                    x.setdefault("note", x.get("question") or x.get("description") or "来自 case.json 显式分析定义")
                    analyses.append(x)
            break
    if not analyses:
        analyses = draft_analyses(task_text, profiles, clarify)

    prof_by_mid = {p["material"]: p["profile"] for p in profiles}
    figures = draft_figures(analyses, prof_by_mid)

    # check analysis columns exist in their material profiles
    for a in analyses:
        prof = prof_by_mid.get(a.get("material"))
        if not prof:
            clarify.append("分析 %s 引用材料 %s，但该材料未在草稿中成功 profile（可能是 SQL 查询结果，"
                           "需先运行 analyze.py 生成）。" % (a.get("id"), a.get("material")))
            continue
        colnames = {c["name"] for c in prof["columns"]}
        need = []
        if a["kind"] == "describe":
            need = [a.get("var"), a.get("by_group")]
        elif a["kind"] == "compare_groups":
            need = [a.get("var"), a.get("group_col"), a.get("pair_col")]
        elif a["kind"] in ("correlate", "regression"):
            need = [a.get("x"), a.get("y")]
        elif a["kind"] == "associate":
            need = [a.get("row_var"), a.get("col_var")]
        for nm in need:
            if nm and nm not in colnames:
                clarify.append("分析 %s（%s）引用的列 %s 不在材料 %s 的列中；若为 SQL 派生列请确认查询输出包含该列。"
                               % (a.get("id"), a["kind"], nm, a.get("material")))

    seen_q = set()
    uniq_q = []
    for q in clarify:
        if q not in seen_q:
            seen_q.add(q)
            uniq_q.append(q)
    clarify = uniq_q
    plan = {
        "case_id": case_id,
        "title": title,
        "materials": plan_materials,
        "queries": queries,
        "analyses": analyses,
        "figures": figures,
        "output": {"digits": 3, "seed": 42, "bootstrap_n": 2000, "confidence_level": 0.95},
        "clarify_questions": clarify,
        "_generated_by": "plan_from_case.py (draft, needs review)",
    }
    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)
    if args.profile_out:
        with open(args.profile_out, "w", encoding="utf-8") as fh:
            json.dump({"case_id": case_id, "materials": profiles, "dictionary": dictinfo},
                      fh, ensure_ascii=False, indent=2)
    if not args.quiet:
        n_cols = sum(len(p["profile"]["columns"]) for p in profiles)
        print("PLAN_DRAFT_OK case_id=%s materials=%d profiles=%d columns=%d queries=%d analyses=%d figures=%d clarify=%d -> %s"
              % (case_id, len(plan_materials), len(profiles), n_cols, len(queries),
                 len(analyses), len(figures), len(clarify), args.out))
        for p in profiles:
            pr = p["profile"]
            print("- %s: rows=%s cols=%d dup_rows=%s id_col=%s" % (
                p["material"], pr.get("table_rows", pr.get("n_rows")), len(pr.get("columns", [])),
                pr.get("dup_rows"), pr.get("candidate_id")))
            for c in pr["columns"]:
                extra = ""
                if c["type"] == "numeric" and c["stats"]:
                    extra = " mean=%.3g sd=%.3g min=%.3g max=%.3g" % (
                        c["stats"]["mean"], c["stats"]["sd"], c["stats"]["min"], c["stats"]["max"])
                print("    %-24s %-11s unit=%-8s miss=%d/%d uniq=%d%s" % (
                    c["name"], c["type"], c["unit"] or "-", c["n_missing"],
                    pr.get("table_rows", pr.get("n_rows")), c["n_unique"], extra))
        for a in analyses:
            print("- analysis %s kind=%s material=%s %s" % (
                a.get("id"), a.get("kind"), a.get("material"),
                {k: a.get(k) for k in ("var", "by_group", "group_col", "x", "y", "row_var", "col_var",
                                        "paired", "pair_col") if a.get(k) is not None}))
        if clarify:
            print("CLARIFY_QUESTIONS %d（请写进 result.json 的 human_review/uncertainty 或先确认后再补 plan）:" % len(clarify))
            for i, q in enumerate(clarify, 1):
                print("  Q%d. %s" % (i, q))
    return 0


if __name__ == "__main__":
    sys.exit(main())
