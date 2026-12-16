#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lint_text.py — 解释文本禁用/高风险表述扫描（纯标准库）

用法:
  python lint_text.py --path /app/output/interpretation_draft.md /app/output/report.md
  python lint_text.py --path /app/output/interpretation.json        # JSON 文件扫描所有字符串值
  python lint_text.py --path /app/output                           # 目录：扫描 .md/.txt/.json
  python lint_text.py --text "p=0.04 证明有效"                      # 直接测一段文本
选项:
  --warn-only   命中只报告，退出码仍为 0（validate.py 默认不用此选项）
  --json-out P  把命中的结构化清单写入 P
退出码: 0 = 无命中或被 --warn-only 抑制；1 = 有命中；2 = 用法错误
"""
import argparse
import json
import os
import re
import sys

# allow_before: 若命中位置之前的窗口文本匹配该正则，则不判为违规（例如“不等于证明无差异”）
RULES = [
    {
        "id": "L01",
        "pattern": r"证明",
        "allow_before": r"(不|未|无法|不能|并不|并非|不等于|难以|无从|没有|无)[^。；\n]{0,5}$",
        "message": "统计结论不使用“证明”",
        "suggestion": "改为“支持/与…一致/未发现足够证据拒绝…”",
    },
    {
        "id": "L02",
        "pattern": r"接近显著|边缘显著|临界显著|marginally significant|trend toward significance|almost significant",
        "message": "不使用“接近显著/边缘显著”式表述",
        "suggestion": "报告效应量、置信区间与精确 p 值，让读者自行判断",
    },
    {
        "id": "L03",
        "pattern": r"(?:95|99|90)\s*%\s*的?\s*(?:人|个体|患者|受试者|样本|观测|数据点|对象)",
        "message": "置信区间不是个体取值范围",
        "suggestion": "改为“总体参数的区间估计：重复抽样下约 95% 的区间覆盖真值”",
    },
    {
        "id": "L04",
        "pattern": r"个体范围|individual range|population range",
        "allow_before": r"(不是|并非|而非|不是指|不等同于|不是对)[^。；\n]{0,10}$",
        "message": "不要把置信区间解释为个体范围",
        "suggestion": "写明 CI 是总体参数区间，不描述个体分布",
    },
    {
        "id": "L05",
        "pattern": r"显著有效|证明有效|证实有效|是有效的|有效果|(?:表明|说明|显示|意味着)[^。；\n]{0,12}(?:有效|有疗效|起作用)",
        "message": "不要把统计显著性写成“有效/有疗效”",
        "suggestion": "写明效应量、CI 与领域阈值，区分统计显著与实际意义",
    },
    {
        "id": "L06",
        "pattern": r"完全证实|100\s*%\s*确定|绝对正确|毫无疑问|必然成立",
        "message": "避免绝对化断言",
        "suggestion": "写明估计的不确定性与适用边界",
    },
    {
        "id": "L07",
        "pattern": r"\bproves?\b|\bproven\b|\bproved\b",
        "allow_before": r"(?:not|does not|doesn't|cannot|can't|no|never)\s+$",
        "message": "Avoid 'prove' wording in statistical claims",
        "suggestion": "Use 'supports', 'is consistent with', or 'we did not find sufficient evidence'",
    },
    {
        "id": "L08",
        "pattern": r"\b(?:marginally|borderline)\s+significant\b|\btrend\s+to\s+significance\b",
        "message": "Avoid 'marginally significant' phrasing",
        "suggestion": "Report effect size, CI and exact p value",
    },
    {
        "id": "L09",
        "pattern": r"(?:无显著差异|不显著|p\s*[>≥>]\s*0?\.0?5)[^。；\n]{0,10}(?:即|说明|表明|证明)[^。；\n]{0,8}(?:无差异|相同|一致|无效)",
        "message": "非显著不等于无差异",
        "suggestion": "改为“没有足够证据拒绝…，不等于证明无差异；如需等效性结论须预先定义界值”",
    },
    {
        "id": "L10",
        "pattern": r"(?:95|99|90)\s*%\s*(?:的)?(?:patient|individual|person|observation|data point)s?\b",
        "message": "A confidence interval is not an individual range",
        "suggestion": "State that the CI estimates a population parameter",
    },
]


def _allow(text, start, allow_re):
    if not allow_re:
        return False
    window = text[max(0, start - 16):start]
    return re.search(allow_re, window) is not None


def lint_text(text, source="<text>"):
    hits = []
    if not text:
        return hits
    for rule in RULES:
        for m in re.finditer(rule["pattern"], text, flags=re.IGNORECASE):
            if _allow(text, m.start(), rule.get("allow_before")):
                continue
            line = text.count("\n", 0, m.start()) + 1
            ctx_lo = max(0, m.start() - 24)
            ctx_hi = min(len(text), m.end() + 24)
            hits.append({
                "rule_id": rule["id"],
                "source": source,
                "line": line,
                "match": m.group(0),
                "context": text[ctx_lo:ctx_hi].replace("\n", " "),
                "message": rule["message"],
                "suggestion": rule["suggestion"],
            })
    return hits


def _walk_json_strings(obj, prefix=""):
    if isinstance(obj, str):
        yield prefix, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_json_strings(v, (prefix + "." + str(k)).lstrip("."))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_json_strings(v, "%s[%d]" % (prefix, i))


def lint_file(path):
    hits = []
    ext = os.path.splitext(path)[1].lower()
    with open(path, encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    if ext == ".json":
        try:
            obj = json.loads(raw)
        except Exception:
            return lint_text(raw, path)
        for ptr, s in _walk_json_strings(obj):
            for h in lint_text(s, path):
                h["pointer"] = ptr
                hits.append(h)
    else:
        hits = lint_text(raw, path)
    return hits


def collect_paths(paths):
    out = []
    exts = {".md", ".txt", ".json", ".markdown"}
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                fp = os.path.join(p, name)
                if os.path.isfile(fp) and os.path.splitext(name)[1].lower() in exts:
                    out.append(fp)
        elif os.path.isfile(p):
            out.append(p)
        else:
            raise SystemExit("lint_text: 路径不存在: %s" % p)
    return out


def main():
    ap = argparse.ArgumentParser(description="解释文本禁用表述扫描")
    ap.add_argument("--path", nargs="*", default=[], help="待扫描文件或目录")
    ap.add_argument("--text", default=None, help="直接扫描一段文本")
    ap.add_argument("--warn-only", action="store_true")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()

    hits = []
    scanned = 0
    if args.text is not None:
        hits.extend(lint_text(args.text, "<text>"))
        scanned = 1
    for p in collect_paths(args.path or []):
        hits.extend(lint_file(p))
        scanned += 1

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump({"scanned": scanned, "n_hits": len(hits), "hits": hits},
                      fh, ensure_ascii=False, indent=2)

    if hits:
        print("LINT_HITS %d (scanned=%d)" % (len(hits), scanned))
        for h in hits[:50]:
            loc = h["source"]
            if h.get("pointer"):
                loc += " :: " + h["pointer"]
            elif h.get("line"):
                loc += ":%d" % h["line"]
            print("- [%s] %s | 命中=%r | 上下文=%s" % (h["rule_id"], loc, h["match"], h["context"]))
            print("  建议: %s" % h["suggestion"])
        if len(hits) > 50:
            print("... 其余 %d 条省略（用 --json-out 查看全部）" % (len(hits) - 50))
        return 0 if args.warn_only else 1
    print("LINT_OK scanned=%d hits=0" % scanned)
    return 0


if __name__ == "__main__":
    sys.exit(main())
