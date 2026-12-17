import json, sqlite3, statistics, sys, urllib.parse, urllib.request
from sqlgen import Q, ENDPOINT_RATE, EXACT_RATE

PROM = "http://127.0.0.1:9091/api/v1/"
meta = json.load(open("meta.json"))
T = meta["T_EVAL"]
db = sqlite3.connect("dbsc.sqlite")
PROC = {"p1": 1, "p2": 2}


def prom(path, **params):
    url = PROM + path + "?" + urllib.parse.urlencode(params)
    return json.load(urllib.request.urlopen(url))["data"]["result"]


def key_of(labels, cols):
    out = []
    for c in cols:
        out.append(PROC[labels["instance"]] if c == "process" else labels[c])
    return tuple(out)


def relerr(a, b):
    return abs(a - b) / abs(b) if b else abs(a - b)


if __name__ == "__main__":
    rows_out = []
    for name, (promql, sql) in Q.items():
        cur = db.execute(sql, {"t": T})
        cols = [d[0] for d in cur.description]
        kcols = cols[:-1]
        s = {tuple(r[:-1]): r[-1] for r in cur.fetchall()}
        p = {key_of(r["metric"], kcols): float(r["value"][1])
             for r in prom("query", query=promql, time=T / 1000)}
        s = {tuple(str(x) if c != "process" else x for x, c in zip(k, kcols)): v for k, v in s.items()}
        same_keys = set(s) == set(p)
        err = max((relerr(s[k], p[k]) for k in p if k in s), default=0.0)
        rows_out.append({"query": name, "promql": promql, "series_prom": len(p), "series_sql": len(s),
                         "same_series": same_keys, "max_rel_err": err,
                         "sample": sorted(p.items())[:1]})
        print(f"{name:32s} prom={len(p):2d} sql={len(s):2d} same={same_keys} max_rel_err={err:.2e}")
    json.dump(rows_out, open("results_queries.json", "w"), indent=1, default=str)

    END = meta["END"]
    start, stop, step = END - 3600_000, END, 7_000
    study = {}
    for win, d in (("1m", 60_000), ("5m", 300_000)):
        pr = prom("query_range", query=f"rate(bench_counter_total[{win}])",
                  start=start / 1000, end=stop / 1000, step=step / 1000)
        ref = {}
        for r in pr:
            for ts, v in r["values"]:
                ref[(r["metric"]["scenario"], round(float(ts) * 1000))] = float(v)
        for method, gen in (("endpoint", ENDPOINT_RATE), ("exact", EXACT_RATE)):
            sql = gen(d)
            errs, missing, extra = {}, {}, {}
            for t in range(start, stop + 1, step):
                got = {sc: v for sc, v in db.execute(sql, {"t": t})}
                for sc in ("steady", "bursty", "reset", "jitter", "gaps"):
                    pv, sv = ref.get((sc, t)), got.get(sc)
                    if pv is None and sv is None:
                        continue
                    if pv is None:
                        extra[sc] = extra.get(sc, 0) + 1; continue
                    if sv is None:
                        missing[sc] = missing.get(sc, 0) + 1; continue
                    if pv > 0:
                        errs.setdefault(sc, []).append(abs(sv - pv) / pv)
                    elif sv != 0:
                        errs.setdefault(sc, []).append(1.0)
                    else:
                        errs.setdefault(sc, []).append(0.0)
            for sc, e in errs.items():
                e = sorted(e)
                study[(win, method, sc)] = {
                    "n": len(e), "median": statistics.median(e), "p95": e[int(0.95 * (len(e) - 1))],
                    "max": e[-1], "missing": missing.get(sc, 0), "extra": extra.get(sc, 0),
                    "within_1pct": sum(x <= 0.01 for x in e) / len(e)}
                st = study[(win, method, sc)]
                print(f"{win} {method:8s} {sc:7s} n={st['n']:4d} med={st['median']:.4f} "
                      f"p95={st['p95']:.4f} max={st['max']:.3f} <=1%={st['within_1pct']:.2f} "
                      f"missing={st['missing']} extra={st['extra']}")
    json.dump({"|".join(k): v for k, v in study.items()}, open("results_rate.json", "w"), indent=1)
