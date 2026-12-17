import json
import math
import re
import sqlite3
import sys
import urllib.parse
import urllib.request

from promql2sql import Compiler, Unsupported, sqlite_catalog

PROM = "http://127.0.0.1:9091/api/v1/"
DATA = "../translation_check/"
PROC = {"p1": 1, "p2": 2}
meta = json.load(open(DATA + "meta.json"))
END = meta["END"]
db = sqlite3.connect(DATA + "dbsc.sqlite")
db.create_function("REGEXP", 2, lambda p, s: s is not None and re.search(p, s) is not None)
compiler = Compiler(sqlite_catalog(db), label_map={"instance": ("process", PROC)})
QUERY_FILE = sys.argv[1] if len(sys.argv) > 1 else "queries.json"
RESULT_FILE = sys.argv[2] if len(sys.argv) > 2 else "results_compiler.json"
queries = json.load(open(QUERY_FILE))
times = list(range(END - 3600_000 + 3_000, END + 1, 61_000))


def prom(query, t_ms):
    url = PROM + "query?" + urllib.parse.urlencode({"query": query, "time": t_ms / 1000})
    try:
        body = json.load(urllib.request.urlopen(url))
    except urllib.error.HTTPError as e:
        return None, json.load(e)["error"]
    return body["data"]["result"], None


def same(a, b):
    if a is None or b is None:
        return (a is None or math.isnan(a)) and (b is None or math.isnan(b)), 0.0
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b), 0.0
    if math.isinf(a) or math.isinf(b):
        return a == b, 0.0
    err = abs(a - b) / abs(b) if b else abs(a - b)
    return err <= 1e-9, err


results = []
for q in queries:
    rec = {"id": q["id"], "group": q["group"], "promql": q["promql"], "shape": q["shape"]}
    try:
        sql, keys = compiler.compile(q["promql"])
    except Unsupported as e:
        rec.update({"status": "unsupported", "reason": str(e)})
        results.append(rec)
        print(f"{q['id']:>3} UNSUPPORTED  {e} | {q['promql']}")
        continue
    rec.update({"sql": sql, "keys": keys, "evals": 0, "series": 0, "set_mismatch": 0, "label_mismatch": 0,
                "value_mismatch": 0, "max_rel_err": 0.0, "prom_error": None, "sql_error": None})
    for t in times:
        res, err = prom(q["promql"], t)
        if err:
            rec["prom_error"] = err
            break
        try:
            cur = db.execute(sql, {"t": t})
            rows = cur.fetchall()
        except Exception as e:
            rec["sql_error"] = f"{type(e).__name__}: {e}"
            break
        s = {tuple(x if c == "process" else str(x) for x, c in zip(r[:-1], keys)): r[-1] for r in rows}
        p = {}
        for r in res:
            m = r["metric"]
            names = {("process" if n == "instance" else n) for n in m if n not in ("__name__", "job")}
            if names != set(keys):
                rec["label_mismatch"] += 1
                continue
            p[tuple(PROC[m["instance"]] if c == "process" else m[c] for c in keys)] = float(r["value"][1])
        rec["evals"] += 1
        rec["series"] += len(res)
        if set(s) != set(p):
            rec["set_mismatch"] += 1
        for k in p:
            if k in s:
                ok, err = same(s[k], p[k])
                rec["max_rel_err"] = max(rec["max_rel_err"], err)
                if not ok:
                    rec["value_mismatch"] += 1
    bad = rec["prom_error"] or rec["sql_error"] or rec["set_mismatch"] or rec["label_mismatch"] or rec["value_mismatch"]
    rec["status"] = "mismatch" if bad else ("match_empty" if rec["series"] == 0 else "match")
    results.append(rec)
    print(f"{q['id']:>3} {rec['status']:12s} evals={rec['evals']:2d} series={rec['series']:4d} set={rec['set_mismatch']} "
          f"label={rec['label_mismatch']} value={rec['value_mismatch']} max={rec['max_rel_err']:.2e} "
          f"{rec['prom_error'] or rec['sql_error'] or ''} | {q['promql']}")

json.dump(results, open(RESULT_FILE, "w"), indent=1)
for group in sorted({r["group"] for r in results}):
    rs = [r for r in results if r["group"] == group]
    counts = {}
    for r in rs:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(group, len(rs), counts)
