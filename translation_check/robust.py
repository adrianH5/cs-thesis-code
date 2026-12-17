import json, sqlite3, urllib.parse, urllib.request
from sqlgen import Q
from compare import prom, key_of, relerr, db, meta
END = meta["END"]
times = list(range(END - 3600_000 + 3_000, END + 1, 61_000))
tot_evals = tot_series = mism = 0; worst = 0.0
per = {}
for name, (promql, sql) in Q.items():
    for t in times:
        cur = db.execute(sql, {"t": t}); cols = [d[0] for d in cur.description]
        s = {tuple(str(x) if c != "process" else x for x, c in zip(r[:-1], cols[:-1])): r[-1] for r in cur.fetchall()}
        p = {key_of(r["metric"], cols[:-1]): float(r["value"][1]) for r in prom("query", query=promql, time=t/1000)}
        tot_evals += 1; tot_series += len(p)
        if set(s) != set(p): mism += 1
        e = max((relerr(s[k], p[k]) for k in p if k in s), default=0.0)
        worst = max(worst, e); per[name] = max(per.get(name, 0), e)
        per[name+"_n"] = per.get(name+"_n", 0) + len(p)
print("evals", tot_evals, "series compared", tot_series, "series-set mismatches", mism, "worst rel err", worst)
print(json.dumps(per, indent=0))
json.dump({"evals": tot_evals, "series": tot_series, "mismatch": mism, "worst": worst, "per": per}, open("results_robust.json","w"))
