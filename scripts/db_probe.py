#!/usr/bin/env python3
"""SQLite 数据库探查（只读）：表清单、列结构、空值/取值分布、样例行。

Usage:
  python3 db_probe.py --db /input/data.db --out /app/work/probe [--work /app/work]

Outputs (out dir):
  probe_report.json  结构化探查结果（status/tables/columns/rows/samples）
  schema.md          人可读结构说明
  samples/<table>.csv 每表前 20 行样例

只读连接（mode=ro），不修改数据库。连接失败/文件缺失时 status=failed 并写明原因。
"""
import argparse
import csv
import json
import os
import sqlite3
import sys
import traceback


def probe(dbpath, out_dir):
    if not os.path.exists(dbpath):
        return {"status": "failed", "error": "数据库文件不存在: %s" % dbpath}
    report = {"status": "ok", "db": dbpath, "tables": {}, "warnings": []}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % dbpath.replace("\\", "/"), uri=True)
    except Exception as e:
        return {"status": "failed", "error": "无法打开数据库: %s" % e}
    try:
        cur = con.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
        if not tables:
            report["status"] = "empty"
            report["error"] = "数据库中没有任何用户表"
            return report
        for t in tables:
            tinfo = {"columns": [], "rows": None, "sample": None, "warnings": []}
            cols = cur.execute("PRAGMA table_info(%s)" % t).fetchall()
            try:
                nrow = cur.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
            except Exception as e:
                nrow = None
                tinfo["warnings"].append("行数查询失败: %s" % e)
            tinfo["rows"] = nrow
            for cid, name, decl, notnull, dflt, pk in cols:
                col = {"name": name, "declared": decl, "notnull": bool(notnull),
                       "pk": bool(pk), "n_null": None, "n_distinct": None,
                       "sample_types": []}
                try:
                    col["n_null"] = cur.execute(
                        "SELECT COUNT(*) - COUNT(%s) FROM %s" % (name, t)).fetchone()[0]
                except Exception as e:
                    tinfo["warnings"].append("列 %s 空值统计失败: %s" % (name, e))
                try:
                    col["n_distinct"] = cur.execute(
                        "SELECT COUNT(DISTINCT %s) FROM %s" % (name, t)).fetchone()[0]
                except Exception as e:
                    tinfo["warnings"].append("列 %s 去重统计失败: %s" % (name, e))
                try:
                    samples = [r[0] for r in cur.execute(
                        "SELECT DISTINCT %s FROM %s WHERE %s IS NOT NULL LIMIT 6" % (name, t, name)).fetchall()]
                    types = set()
                    for s in samples:
                        if isinstance(s, (int, float)) and not isinstance(s, bool):
                            types.add("number")
                        elif isinstance(s, bytes):
                            types.add("blob")
                        else:
                            s2 = str(s)
                            if s2.strip() == "":
                                types.add("empty-string")
                            else:
                                try:
                                    float(s2)
                                    types.add("numeric-string")
                                except ValueError:
                                    types.add("text")
                    col["sample_types"] = sorted(types)
                    col["sample_values"] = [str(s)[:60] for s in samples]
                except Exception as e:
                    tinfo["warnings"].append("列 %s 抽样失败: %s" % (name, e))
                tinfo["columns"].append(col)
            try:
                rows = cur.execute("SELECT * FROM %s LIMIT 20" % t).fetchall()
                names = [c[0] for c in cur.description]
                tinfo["sample"] = {"columns": names,
                                   "rows": [[("" if v is None else str(v)) for v in r] for r in rows]}
            except Exception as e:
                tinfo["warnings"].append("样例行读取失败: %s" % e)
            for c in tinfo["columns"]:
                st = set(c["sample_types"])
                if "text" in st and ("numeric-string" in st or "number" in st):
                    tinfo["warnings"].append(
                        "列 %s 混有文本与数值，字段口径需按数据字典确认" % c["name"])
                if c["declared"] and c["declared"].upper() in ("INTEGER", "REAL", "NUMERIC") \
                        and "text" in st:
                    tinfo["warnings"].append(
                        "列 %s 声明为 %s 但含文本值，类型/单位需按数据字典确认" % (c["name"], c["declared"]))
            report["tables"][t] = tinfo
        con.close()
    except Exception as e:
        report["status"] = "failed"
        report["error"] = "探查失败: %s" % e
        report["traceback"] = traceback.format_exc()
    return report


def write_outputs(report, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "probe_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    L = ["# SQLite 数据库结构探查", "", "- 状态：%s" % report.get("status"),
         "- 文件：%s" % report.get("db")]
    if report.get("error"):
        L.append("- 错误：%s" % report["error"])
    for t, ti in report.get("tables", {}).items():
        L.append("")
        L.append("## 表 `%s`（%s 行）" % (t, ti.get("rows")))
        L.append("")
        L.append("| 列 | 声明类型 | NOT NULL | 主键 | 空值数 | 不同值数 | 抽样类型 | 抽样值 |")
        L.append("|-|-|-|-|-|-|-|-|")
        for c in ti.get("columns", []):
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
                c["name"], c.get("declared"), "是" if c.get("notnull") else "否",
                "是" if c.get("pk") else "否", c.get("n_null"), c.get("n_distinct"),
                ",".join(c.get("sample_types", [])), "; ".join(c.get("sample_values", []))))
        for w in ti.get("warnings", []):
            L.append("- ⚠ %s" % w)
    with open(os.path.join(out_dir, "schema.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    os.makedirs(os.path.join(out_dir, "samples"), exist_ok=True)
    for t, ti in report.get("tables", {}).items():
        if ti.get("sample"):
            with open(os.path.join(out_dir, "samples", t + ".csv"), "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(ti["sample"]["columns"])
                for r in ti["sample"]["rows"]:
                    w.writerow(r)
    print("DBPROBE status=%s tables=%d" % (report.get("status"), len(report.get("tables", {}))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    report = probe(args.db, args.out)
    write_outputs(report, args.out)
    if report.get("status") == "failed":
        sys.exit(1)


if __name__ == "__main__":
    main()
