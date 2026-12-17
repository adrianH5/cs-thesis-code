import gzip
import json
import sqlite3
import statistics
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, "../compiler")
from promql2sql import Compiler, sqlite_catalog

PROM = "http://127.0.0.1:9092/api/v1/"
meta = json.load(open("meta.json"))
truth = json.load(open("truth.json"))
BASE, END = meta["BASE"], meta["END"]
db = sqlite3.connect("sens.sqlite")
compiler = Compiler(sqlite_catalog(db), label_map={"instance": ("process", {"p1": 1})})
WINDOWS = [("1m", 60), ("5m", 300), ("15m", 900)]
start, stop, step = END - 3600, END, 7


def simple_sql(d_ms):
    return f"""WITH w AS (
  SELECT jitter, miss, rep, remote_timestamp AS ts, value,
         lag(value) OVER (PARTITION BY jitter, miss, rep ORDER BY remote_timestamp) AS prev
  FROM sens_counter_total
  WHERE remote_timestamp > :t - {d_ms} AND remote_timestamp <= :t)
SELECT jitter, miss, rep,
       sum(CASE WHEN prev IS NULL THEN 0 WHEN value >= prev THEN value - prev ELSE value END)
         / ((max(ts) - min(ts)) / 1000.0)
FROM w GROUP BY jitter, miss, rep HAVING count(*) >= 2;"""


def true_rate(rep, t_s, d_s):
    curve = truth[rep]
    a, b = t_s - d_s - BASE, t_s - BASE
    return (curve[b] - curve[a]) / d_s


def prom_range(query):
    url = PROM + "query_range?" + urllib.parse.urlencode({"query": query, "start": start, "end": stop, "step": step})
    return json.load(urllib.request.urlopen(url))["data"]["result"]


def rel(a, b):
    return abs(a - b) / abs(b) if b else abs(a - b)


raw = gzip.open("raw_sensitivity.csv.gz", "wt")
raw.write("window,jitter,miss,rep,t_s,truth,prometheus,exact_sql,simple_sql\n")
cells = {}
for win, d_s in WINDOWS:
    ref = {}
    for r in prom_range(f"rate(sens_counter_total[{win}])"):
        m = r["metric"]
        for ts, v in r["values"]:
            ref[(m["jitter"], m["miss"], m["rep"], round(float(ts)))] = float(v)
    exact_sql, keys = compiler.compile(f"rate(sens_counter_total[{win}])")
    ki = [keys.index(c) for c in ("jitter", "miss", "rep")]
    s_sql = simple_sql(d_s * 1000)
    for t in range(start, stop + 1, step):
        ex = {(r[ki[0]], r[ki[1]], r[ki[2]]): r[-1] for r in db.execute(exact_sql, {"t": t * 1000})}
        si = {(r[0], r[1], r[2]): r[3] for r in db.execute(s_sql, {"t": t * 1000})}
        for j in meta["JITTERS"]:
            for m in meta["MISSES"]:
                for rep in range(meta["REPS"]):
                    k = (str(j), str(m), str(rep))
                    tr = true_rate(k[2], t, d_s)
                    pv, ev, sv = ref.get(k + (t,)), ex.get(k), si.get(k)
                    raw.write(f"{win},{j},{m},{rep},{t},{tr!r},{'' if pv is None else repr(pv)},"
                              f"{'' if ev is None else repr(ev)},{'' if sv is None else repr(sv)}\n")
                    c = cells.setdefault((win, j, m), {"n": 0, "no_prom": 0, "no_simple": 0, "exact_vs_prom": [],
                                                       "simple_vs_prom": [], "prom_vs_truth": [], "simple_vs_truth": []})
                    c["n"] += 1
                    if pv is None:
                        c["no_prom"] += 1
                    if sv is None:
                        c["no_simple"] += 1
                    if pv is not None and ev is not None:
                        c["exact_vs_prom"].append(rel(ev, pv))
                    if pv is not None and sv is not None:
                        c["simple_vs_prom"].append(rel(sv, pv))
                    if pv is not None:
                        c["prom_vs_truth"].append(rel(pv, tr))
                    if sv is not None:
                        c["simple_vs_truth"].append(rel(sv, tr))
    print("done", win, flush=True)
raw.close()


def summary(xs):
    if not xs:
        return None
    xs = sorted(xs)
    return {"n": len(xs), "median": statistics.median(xs), "p95": xs[int(0.95 * (len(xs) - 1))], "max": xs[-1]}


out = {}
for (win, j, m), c in cells.items():
    out[f"{win}|{j}|{m}"] = {"n": c["n"], "no_prom": c["no_prom"], "no_simple": c["no_simple"],
                             **{k: summary(c[k]) for k in ("exact_vs_prom", "simple_vs_prom", "prom_vs_truth", "simple_vs_truth")}}
json.dump(out, open("results_sensitivity.json", "w"), indent=1)
worst_exact = max(v["exact_vs_prom"]["max"] for v in out.values() if v["exact_vs_prom"])
print("cells", len(out), "largest exact-vs-Prometheus error", worst_exact)
