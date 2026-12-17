import json
import random
import sqlite3
import time

UNIQUE = [0, 10, 50, 90]
RPS = 10
SPAN_S = 20 * 60
STEP_S = 15
HOT = [f"/api/items/{i}" for i in range(20)]
NOW = int(time.time())
BASE = (NOW - 3600) // 60 * 60
END = BASE + SPAN_S

om = open("data.om", "w")
om.write("# TYPE http_requests counter\n")
db = sqlite3.connect("full.sqlite")
db.execute("DROP TABLE IF EXISTS http_requests_total")
db.execute("CREATE TABLE http_requests_total (wl TEXT, method TEXT, path TEXT, status TEXT, value REAL, "
           "process INTEGER, local_timestamp INTEGER, remote_timestamp INTEGER)")
truth, stats = {}, {}
for u in UNIQUE:
    rng = random.Random(500 + u)
    wl = f"u{u}"
    counts, per_second, next_id = {}, [], 0
    samples = {}
    for s in range(SPAN_S + 1):
        if s > 0:
            sec = {}
            for _ in range(RPS):
                method = "GET" if rng.random() < 0.9 else "POST"
                status = "200" if rng.random() < 0.95 else "500"
                if rng.random() < u / 100.0:
                    next_id += 1
                    path = f"/api/users/{next_id}"
                else:
                    path = HOT[rng.randrange(len(HOT))]
                key = (method, path, status)
                counts[key] = counts.get(key, 0) + 1
                sec[(method, status)] = sec.get((method, status), 0) + 1
            per_second.append(sec)
        if s % STEP_S == 0:
            ts = (BASE + s) * 1000
            for key, v in counts.items():
                samples.setdefault(key, []).append((ts, float(v)))
    truth[wl] = [{f"{m}|{st}": n for (m, st), n in sec.items()} for sec in per_second]
    rows = 0
    for (method, path, status), pts in samples.items():
        ls = f'instance="p1",job="bomb",method="{method}",path="{path}",status="{status}",wl="{wl}"'
        for ts, v in pts:
            om.write(f"http_requests_total{{{ls}}} {v!r} {ts / 1000:.3f}\n")
        db.executemany("INSERT INTO http_requests_total VALUES (?,?,?,?,?,1,?,?)",
                       [(wl, method, path, status, v, ts, ts) for ts, v in pts])
        rows += len(pts)
    stats[wl] = {"series": len(samples), "samples": rows}
om.write("# EOF\n")
om.close()
db.execute("CREATE INDEX full_ts ON http_requests_total(remote_timestamp)")
db.commit()
json.dump({"BASE": BASE, "END": END, "STEP_S": STEP_S, "RPS": RPS, "UNIQUE": UNIQUE, "stats": stats}, open("meta.json", "w"), indent=1)
json.dump(truth, open("truth.json", "w"))
print(json.dumps(stats))
