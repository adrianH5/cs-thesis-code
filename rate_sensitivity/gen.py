import json
import math
import random
import sqlite3
import time

random.seed(11)
JITTERS = [0, 10, 20, 30, 40, 50]
MISSES = [0, 5, 10, 15, 20, 30]
REPS = 5
STEP_S = 15.0
SPAN_S = 2 * 3600
NOW = int(time.time())
BASE = (NOW - 3 * 3600) // 60 * 60
END = BASE + SPAN_S


def underlying(seed):
    rng = random.Random(seed)
    phase = rng.uniform(0, 2 * math.pi)
    total, out = 0.0, [0.0]
    for s in range(SPAN_S):
        rate = 20.0 * (1 + 0.5 * math.sin(2 * math.pi * s / 600.0 + phase))
        total += max(0.0, rate * (1 + rng.gauss(0, 0.2)))
        out.append(total)
    return out


def value_at(curve, offset_s):
    i = min(int(offset_s), SPAN_S - 1)
    return curve[i] + (curve[i + 1] - curve[i]) * (offset_s - i)


series, truth = [], {}
for rep in range(REPS):
    curve = underlying(1000 + rep)
    truth[str(rep)] = curve
    for j in JITTERS:
        for m in MISSES:
            rng = random.Random(f"{rep}-{j}-{m}")
            pts, off, first = [], 0.0, True
            while off <= SPAN_S:
                if first or rng.random() >= m / 100.0:
                    ms = int(round(off * 1000))
                    pts.append((BASE * 1000 + ms, value_at(curve, ms / 1000.0)))
                first = False
                off += STEP_S * (1 + rng.uniform(-j / 100.0, j / 100.0))
            series.append(({"jitter": str(j), "miss": str(m), "rep": str(rep)}, pts))

with open("data.om", "w") as f:
    f.write("# TYPE sens_counter counter\n")
    for lab, pts in series:
        ls = f'instance="p1",jitter="{lab["jitter"]}",job="sens",miss="{lab["miss"]}",rep="{lab["rep"]}"'
        for t, v in pts:
            f.write(f"sens_counter_total{{{ls}}} {v!r} {t / 1000:.3f}\n")
    f.write("# EOF\n")

db = sqlite3.connect("sens.sqlite")
db.execute("DROP TABLE IF EXISTS sens_counter_total")
db.execute("CREATE TABLE sens_counter_total (jitter TEXT, miss TEXT, rep TEXT, value REAL, process INTEGER, "
           "local_timestamp INTEGER, remote_timestamp INTEGER)")
for lab, pts in series:
    db.executemany("INSERT INTO sens_counter_total VALUES (?,?,?,?,1,?,?)",
                   [(lab["jitter"], lab["miss"], lab["rep"], v, t, t) for t, v in pts])
db.execute("CREATE INDEX sens_ts ON sens_counter_total(remote_timestamp)")
db.commit()
json.dump({"BASE": BASE, "END": END, "STEP_S": STEP_S, "JITTERS": JITTERS, "MISSES": MISSES, "REPS": REPS},
          open("meta.json", "w"))
json.dump(truth, open("truth.json", "w"))
print("series", len(series), "samples", sum(len(p) for _, p in series))
