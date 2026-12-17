import collections
import json
import re
import sqlite3
import sys

sys.path.insert(0, "../compiler")
from promql2sql import Compiler, Parser, Unsupported, sqlite_catalog

DASH, RULES, DATA = sys.argv[1], sys.argv[2], sys.argv[3]
VARS = {"node": "p1", "job": "node", "instance": "p1", "diskdevices": "[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+"}


def substitute(expr):
    expr = re.sub(r"\$__rate_interval|\$__interval|\$__range|\$\{__rate_interval\}|\$\{__interval\}", "5m", expr)
    expr = re.sub(r"\$\{?(\w+)(?::\w+)?\}?", lambda m: VARS.get(m.group(1), ".*"), expr)
    return " ".join(expr.split())


def dashboard_exprs(node, out):
    if isinstance(node, dict):
        if isinstance(node.get("expr"), str) and node["expr"].strip():
            out.append(node["expr"])
        for v in node.values():
            dashboard_exprs(v, out)
    elif isinstance(node, list):
        for v in node:
            dashboard_exprs(v, out)


def rule_exprs(path):
    out, inside = [], False
    for line in open(path, encoding="utf-8"):
        if re.search(r"slug:\s", line):
            inside = "slug: node-exporter" in line
        if not inside:
            continue
        m = re.match(r"\s*query:\s*(.+?)\s*$", line)
        if m:
            q = m.group(1)
            if q[:1] == "'" and q[-1:] == "'":
                q = q[1:-1].replace("''", "'")
            elif q[:1] == '"' and q[-1:] == '"':
                q = bytes(q[1:-1], "utf-8").decode("unicode_escape")
            out.append(q)
    return out


raw = []
dashboard_exprs(json.load(open(DASH, encoding="utf-8")), raw)
sources = [("dashboard", substitute(e)) for e in raw] + [("alerts", substitute(e)) for e in rule_exprs(RULES)]
seen, queries = set(), []
for src, q in sources:
    if (src, q) not in seen:
        seen.add((src, q))
        queries.append((src, q))

db = sqlite3.connect(DATA)
compiler = Compiler(sqlite_catalog(db), label_map={"instance": ("process", {"p1": 1, "p2": 2})})
records, runnable = [], []
for i, (src, q) in enumerate(queries, 1):
    rec = {"id": i, "source": src, "promql": q}
    try:
        Parser(q).parse()
        rec["parse"] = "ok"
    except Unsupported as e:
        rec["parse"] = "unsupported"
        rec["reason"] = re.sub(r"\s+\S*'.*", "", str(e)) if str(e).startswith(("cannot tokenize", "unexpected", "expected")) else str(e)
    except Exception as e:
        rec["parse"] = "error"
        rec["reason"] = type(e).__name__
    if rec["parse"] == "ok":
        try:
            compiler.compile(q)
            rec["data"] = "metrics present"
            runnable.append({"id": i, "group": src, "shape": "real", "promql": q})
        except Unsupported as e:
            rec["data"] = "no" if str(e).startswith("unknown metric") else "unsupported"
            rec["reason"] = str(e) if rec["data"] == "unsupported" else "metric not in the synthetic data"
    records.append(rec)

json.dump(records, open("coverage.json", "w"), indent=1)
json.dump(runnable, open("queries_real.json", "w"), indent=1)
for src in ("dashboard", "alerts"):
    rs = [r for r in records if r["source"] == src]
    ok = [r for r in rs if r["parse"] == "ok"]
    print(f"{src}: {len(rs)} distinct queries, {len(ok)} accepted by the parser, "
          f"{sum(1 for r in ok if r.get('data') == 'metrics present')} runnable on the synthetic data, "
          f"{sum(1 for r in ok if r.get('data') == 'unsupported')} rejected at compile time")
    reasons = collections.Counter(r["reason"] for r in rs if r["parse"] != "ok")
    for reason, n in reasons.most_common(12):
        print(f"   {n:4d}  {reason}")
    late = collections.Counter(r["reason"] for r in ok if r.get("data") == "unsupported")
    for reason, n in late.most_common(5):
        print(f"   compile: {n:4d}  {reason}")
