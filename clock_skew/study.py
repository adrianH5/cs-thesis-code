import json
import math
import random
import sqlite3
import statistics
import sys

sys.path.insert(0, "../compiler")
from promql2sql import Compiler

HOSTS = 20
SKEWS = [0, 1, 2, 5, 10, 15, 20, 30]
STEP_S = 15
SPAN_S = 2 * 3600
BASE = 1_796_000_000
END = BASE + SPAN_S
WINDOWS = [("1m", 60), ("5m", 300)]

curves, unit = [], []
for h in range(HOSTS):
    rng = random.Random(7000 + h)
    phase = rng.uniform(0, 2 * math.pi)
    total, c = 0.0, [0.0]
    for s in range(SPAN_S):
        total += max(0.0, 20.0 * (1 + 0.5 * math.sin(2 * math.pi * s / 600.0 + phase)) * (1 + rng.gauss(0, 0.2)))
        c.append(total)
    curves.append(c)
    unit.append(rng.uniform(-1, 1))

db = sqlite3.connect(":memory:")
for axis in ("remote", "local"):
    db.execute(f"CREATE TABLE skew_{axis}_total (skew TEXT, value REAL, process INTEGER, local_timestamp INTEGER, remote_timestamp INTEGER)")
for skew in SKEWS:
    for h in range(HOSTS):
        delta_ms = int(round(skew * unit[h] * 1000))
        remote, local = [], []
        for s in range(0, SPAN_S + 1, STEP_S):
            real_ms = (BASE + s) * 1000
            v = curves[h][s]
            remote.append((str(skew), v, h + 1, real_ms + delta_ms, real_ms))
            local.append((str(skew), v, h + 1, real_ms + delta_ms, real_ms + delta_ms))
        db.executemany("INSERT INTO skew_remote_total VALUES (?,?,?,?,?)", remote)
        db.executemany("INSERT INTO skew_local_total VALUES (?,?,?,?,?)", local)
for axis in ("remote", "local"):
    db.execute(f"CREATE INDEX skew_{axis}_ts ON skew_{axis}_total(remote_timestamp)")

catalog = {"skew_remote_total": ["process", "skew"], "skew_local_total": ["process", "skew"]}
compiler = Compiler(catalog)


def truth(t_s, d_s):
    a, b = t_s - d_s - BASE, t_s - BASE
    return sum((c[b] - c[a]) / d_s for c in curves)


rows, cells = [], {}
for win, d_s in WINDOWS:
    sqls = {axis: compiler.compile(f"sum by (skew) (rate(skew_{axis}_total[{win}]))")[0] for axis in ("remote", "local")}
    count_sql = {axis: compiler.compile(f"count by (skew) (rate(skew_{axis}_total[{win}]))")[0] for axis in ("remote", "local")}
    for t in range(END - 3600, END - 60, 7):
        tv = truth(t, d_s)
        for axis in ("remote", "local"):
            got = dict(db.execute(sqls[axis], {"t": t * 1000}).fetchall())
            n = dict(db.execute(count_sql[axis], {"t": t * 1000}).fetchall())
            for skew in SKEWS:
                v = got.get(str(skew))
                rows.append([win, axis, skew, t, tv, v, int(n.get(str(skew), 0))])
                c = cells.setdefault((win, axis, skew), {"signed": [], "hosts": []})
                if v is not None:
                    c["signed"].append((v - tv) / tv)
                c["hosts"].append(int(n.get(str(skew), 0)))

with open("raw_clock_skew.csv", "w") as f:
    f.write("window,time_axis,max_skew_s,t_s,true_fleet_rate,sql_fleet_rate,hosts_with_a_rate\n")
    for r in rows:
        f.write(",".join("" if x is None else str(x) for x in r) + "\n")

out = {}
print("window axis   skew_s  median_abs_err%  p95_abs_err%  mean_signed_err%  min_hosts")
for (win, axis, skew), c in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
    a = sorted(abs(x) for x in c["signed"])
    rec = {"n": len(a), "median_abs": statistics.median(a), "p95_abs": a[int(0.95 * (len(a) - 1))],
           "mean_signed": statistics.mean(c["signed"]), "min_hosts": min(c["hosts"])}
    out[f"{win}|{axis}|{skew}"] = rec
    print(f"{win:6s} {axis:6s} {skew:6d} {100 * rec['median_abs']:15.2f} {100 * rec['p95_abs']:13.2f} "
          f"{100 * rec['mean_signed']:17.2f} {rec['min_hosts']:10d}")
json.dump({"hosts": HOSTS, "step_s": STEP_S, "host_offsets_unit": unit, "cells": out}, open("results_clock_skew.json", "w"), indent=1)
