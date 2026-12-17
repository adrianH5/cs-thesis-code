import json
import sqlite3
import statistics
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, "../translation_check")
from sqlgen import ENDPOINT_RATE, EXACT_RATE

PROM = "http://127.0.0.1:9091/api/v1/"
meta = json.load(open("../translation_check/meta.json"))
db = sqlite3.connect("../translation_check/dbsc.sqlite")
END = meta["END"]
SCENARIOS = ["steady", "jitter", "gaps", "bursty", "reset"]


def repo_rate(d):
    return f"""WITH w AS (
  SELECT scenario, remote_timestamp AS ts, value,
         lag(value) OVER (PARTITION BY scenario ORDER BY remote_timestamp) AS prev
  FROM bench_counter_total
  WHERE remote_timestamp > :t - {d} AND remote_timestamp <= :t)
SELECT scenario,
       sum(CASE WHEN prev IS NULL THEN 0 WHEN value >= prev THEN value - prev ELSE value END)
         / ((max(ts) - min(ts)) / 1000.0)
FROM w GROUP BY scenario HAVING count(*) >= 2;"""


def prom_range(query, start, stop, step):
    url = PROM + "query_range?" + urllib.parse.urlencode(
        {"query": query, "start": start / 1000, "end": stop / 1000, "step": step / 1000})
    return json.load(urllib.request.urlopen(url))["data"]["result"]


start, stop, step = END - 3600_000, END, 7_000
raw, stats = [], {}
for win, d in (("1m", 60_000), ("5m", 300_000)):
    ref = {}
    for r in prom_range(f"rate(bench_counter_total[{win}])", start, stop, step):
        for ts, v in r["values"]:
            ref[(r["metric"]["scenario"], round(float(ts) * 1000))] = float(v)
    for method, gen in (("repo", repo_rate), ("endpoint", ENDPOINT_RATE), ("exact", EXACT_RATE)):
        sql = gen(d)
        errs, missing, extra = {}, {}, {}
        for t in range(start, stop + 1, step):
            got = {sc: v for sc, v in db.execute(sql, {"t": t})}
            for sc in SCENARIOS:
                pv, sv = ref.get((sc, t)), got.get(sc)
                if pv is None and sv is None:
                    continue
                if pv is None:
                    extra[sc] = extra.get(sc, 0) + 1
                    continue
                if sv is None:
                    missing[sc] = missing.get(sc, 0) + 1
                    continue
                if pv > 0:
                    e = abs(sv - pv) / pv
                elif sv != 0:
                    e = 1.0
                else:
                    e = 0.0
                errs.setdefault(sc, []).append(e)
                raw.append([win, method, sc, t, pv, sv, e])
        for sc in SCENARIOS:
            e = sorted(errs.get(sc, []))
            stats[f"{win}|{method}|{sc}"] = {
                "n": len(e), "median": statistics.median(e), "p95": e[int(0.95 * (len(e) - 1))],
                "max": e[-1], "missing": missing.get(sc, 0), "extra": extra.get(sc, 0)}
            s = stats[f"{win}|{method}|{sc}"]
            print(f"{win} {method:8s} {sc:7s} n={s['n']:4d} med={s['median']:.3e} "
                  f"p95={s['p95']:.3e} max={s['max']:.3e} missing={s['missing']} extra={s['extra']}")

json.dump(stats, open("results_rate.json", "w"), indent=1)
with open("raw_rate.csv", "w") as f:
    f.write("window,method,scenario,t_ms,prometheus,sql,rel_err\n")
    for r in raw:
        f.write(",".join(str(x) for x in r) + "\n")
