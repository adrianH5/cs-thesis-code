import json
import os
import sqlite3
import statistics
import subprocess
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, "../compiler")
from needs import plan
from promql2sql import Compiler, sqlite_catalog

PROM = "http://127.0.0.1:9093/api/v1/"
meta = json.load(open("meta.json"))
truth = json.load(open("truth.json"))
BASE, END = meta["BASE"], meta["END"]
LM = {"instance": ("process", {"p1": 1})}
QUERIES = [
    ("rate_total", "sum by (wl) (rate(http_requests_total[5m]))", 300, "rate", None),
    ("rate_by_status", "sum by (wl, status) (rate(http_requests_total[5m]))", 300, "rate", "status"),
    ("error_ratio", 'sum by (wl) (rate(http_requests_total{status="500"}[5m])) / sum by (wl) (rate(http_requests_total[5m]))',
     300, "ratio", None),
    ("increase_by_method", "sum by (wl, method) (increase(http_requests_total[1m]))", 60, "increase", "method"),
    ("instant_total", "sum by (wl) (http_requests_total)", None, "total", None),
]

full = sqlite3.connect("full.sqlite")
catalog = sqlite_catalog(full)
tables, rejected = plan(catalog, [q[1] for q in QUERIES], label_map=LM)
json.dump({"plan": tables, "rejected": rejected}, open("plan.json", "w"), indent=1)
t = tables["http_requests_total"]
needed = [k for k in t["needed"] if k != "process"]
print("series key", t["series_key"], "needed", t["needed"], "dropped", t["dropped"])

if os.path.exists("reduced.sqlite"):
    os.remove("reduced.sqlite")
red = sqlite3.connect("reduced.sqlite")
cols = ", ".join(f'"{k}" TEXT' for k in needed)
red.execute(f"CREATE TABLE http_requests_total ({cols}, value REAL, process INTEGER, local_timestamp INTEGER, remote_timestamp INTEGER)")
k = ", ".join(f'"{c}"' for c in needed)
rows = full.execute(f"SELECT {k}, sum(value), process, remote_timestamp, remote_timestamp FROM http_requests_total "
                    f"GROUP BY {k}, process, remote_timestamp").fetchall()
red.executemany(f"INSERT INTO http_requests_total VALUES ({','.join('?' * (len(needed) + 4))})", rows)
red.execute("CREATE INDEX red_ts ON http_requests_total(remote_timestamp)")
red.commit()
red.execute("VACUUM")
full.execute("VACUUM")


def count(db, keys):
    k = ", ".join(f'"{c}"' for c in keys)
    return db.execute(f"SELECT count(*) FROM (SELECT DISTINCT {k} FROM http_requests_total)").fetchone()[0]


sizes = {
    "full": {"series": count(full, t["series_key"]), "rows": full.execute("SELECT count(*) FROM http_requests_total").fetchone()[0],
             "sqlite_bytes": os.path.getsize("full.sqlite")},
    "reduced": {"series": count(red, t["needed"]), "rows": red.execute("SELECT count(*) FROM http_requests_total").fetchone()[0],
                "sqlite_bytes": os.path.getsize("reduced.sqlite")},
    "prometheus_tsdb_kb": int(subprocess.run(["du", "-sk", "tsdb"], capture_output=True, text=True).stdout.split()[0]),
}
print(json.dumps(sizes))


def prom(query, t_s):
    url = PROM + "query?" + urllib.parse.urlencode({"query": query, "time": t_s})
    return json.load(urllib.request.urlopen(url))["data"]["result"]


def true_value(wl, kind, d, group, group_value, t_s):
    secs = truth[wl]
    hi = t_s - BASE
    if kind == "total":
        hi = (hi // meta["STEP_S"]) * meta["STEP_S"]
        lo = 0
    else:
        lo = hi - d

    def total(pred):
        return sum(n for sec in secs[lo:hi] for key, n in sec.items() if pred(*key.split("|")))

    if kind == "ratio":
        return total(lambda m, s: s == "500") / total(lambda m, s: True)
    if group == "status":
        n = total(lambda m, s: s == group_value)
    elif group == "method":
        n = total(lambda m, s: m == group_value)
    else:
        n = total(lambda m, s: True)
    return n / d if kind == "rate" else float(n)


def rel(a, b):
    return abs(a - b) / abs(b) if b else abs(a - b)


cf = Compiler(catalog, label_map=LM)
cr = Compiler(sqlite_catalog(red), label_map=LM)
times = list(range(END - 600 + 7, END + 1, 30))
raw, summary = [], {}
for name, promql, d, kind, group in QUERIES:
    sql_f, keys_f = cf.compile(promql)
    sql_r, keys_r = cr.compile(promql)
    assert keys_f == keys_r
    for t_s in times:
        p = {tuple(r["metric"][c] for c in keys_f): float(r["value"][1]) for r in prom(promql, t_s)}
        f = {tuple(r[:-1]): r[-1] for r in full.execute(sql_f, {"t": t_s * 1000})}
        r_ = {tuple(r[:-1]): r[-1] for r in red.execute(sql_r, {"t": t_s * 1000})}
        for key in sorted(set(p) | set(f) | set(r_)):
            wl = key[keys_f.index("wl")]
            gv = key[keys_f.index(group)] if group else None
            tv = true_value(wl, kind, d, group, gv, t_s)
            raw.append([name, wl, gv or "", t_s, tv, p.get(key), f.get(key), r_.get(key)])
            s = summary.setdefault((name, wl), {"full_vs_prom": [], "reduced_vs_prom": [], "prom_vs_truth": [],
                                                "reduced_vs_truth": [], "prom_missing": 0, "reduced_missing": 0})
            if key not in p:
                s["prom_missing"] += 1
            if key not in r_:
                s["reduced_missing"] += 1
            if key in p and key in f:
                s["full_vs_prom"].append(rel(f[key], p[key]))
            if key in p and key in r_:
                s["reduced_vs_prom"].append(rel(r_[key], p[key]))
            if key in p:
                s["prom_vs_truth"].append(rel(p[key], tv))
            if key in r_:
                s["reduced_vs_truth"].append(rel(r_[key], tv))

with open("raw_reduced.csv", "w") as fh:
    fh.write("query,wl,group,t_s,truth,prometheus,sql_full,sql_reduced\n")
    for row in raw:
        fh.write(",".join("" if x is None else str(x) for x in row) + "\n")

out = {"sizes": sizes, "queries": {}}
for (name, wl), s in sorted(summary.items()):
    rec = {"prom_missing": s["prom_missing"], "reduced_missing": s["reduced_missing"]}
    for key in ("full_vs_prom", "reduced_vs_prom", "prom_vs_truth", "reduced_vs_truth"):
        xs = s[key]
        rec[key] = {"n": len(xs), "median": statistics.median(xs), "max": max(xs)} if xs else None
    out["queries"][f"{name}|{wl}"] = rec
    g = lambda k: "   n/a  " if rec[k] is None else f"{100 * rec[k]['median']:8.3f}"
    print(f"{name:20s} {wl:4s} median % full_vs_prom={g('full_vs_prom')} reduced_vs_prom={g('reduced_vs_prom')} "
          f"prom_vs_truth={g('prom_vs_truth')} reduced_vs_truth={g('reduced_vs_truth')} "
          f"prom_missing={rec['prom_missing']} reduced_missing={rec['reduced_missing']}")
json.dump(out, open("results_reduced.json", "w"), indent=1)
