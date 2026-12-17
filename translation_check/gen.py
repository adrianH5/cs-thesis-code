import json, math, random, sqlite3, sys, time

random.seed(7)
STEP = 15_000
SPAN = 7 * 3600 * 1000
NOW = int(time.time() * 1000)
BASE = (NOW - 8 * 3600 * 1000) // 60000 * 60000
END = BASE + SPAN
T_EVAL = END + 7_000
TS = list(range(BASE, END + 1, STEP))
PROC = {"p1": 1, "p2": 2}

series = []

def add(fam, typ, labels, pts):
    series.append((fam, typ, labels, pts))

def counter(rate_per_s, noise=0.05, ts=TS, start=0.0):
    v, out = start, []
    for i, t in enumerate(ts):
        if i:
            dt = (t - ts[i - 1]) / 1000
            v += max(0.0, rate_per_s * dt * (1 + random.gauss(0, noise)))
        out.append((t, v))
    return out

def gauge(f, ts=TS):
    return [(t, f(t)) for t in ts]

ncpu = {"p1": 4, "p2": 2}
busy = {"p1": (0.08, 0.70), "p2": (0.95, 0.03)}
for inst in ("p1", "p2"):
    base = {"instance": inst, "job": "node"}
    for c in range(ncpu[inst]):
        idle, user = busy[inst]
        add("node_cpu_seconds_total", "counter", {**base, "cpu": str(c), "mode": "idle"},
            counter(idle, start=50_000 + 100 * c))
        add("node_cpu_seconds_total", "counter", {**base, "cpu": str(c), "mode": "user"},
            counter(user, start=20_000 + 50 * c))
    total = 16e9 if inst == "p1" else 8e9
    add("node_memory_MemTotal_bytes", "gauge", base, gauge(lambda t, x=total: x))
    frac_end = 0.06 if inst == "p1" else 0.5
    add("node_memory_MemAvailable_bytes", "gauge", base,
        gauge(lambda t, x=total, f=frac_end: x * (f + 0.002 * math.sin(t / 6e5))))
    for mp, size in (("/", 20e9 if inst == "p1" else 40e9), ("/data", 100e9)):
        lab = {**base, "mountpoint": mp, "device": "sda1" if mp == "/" else "sdb1", "fstype": "ext4"}
        if inst == "p1" and mp == "/":
            f = lambda t: 1.5e9 + 0.5e9 * (END - t) / 3.6e6 + 2e7 * random.gauss(0, 1)
        else:
            f = lambda t, s=size: 0.3 * s + 1e7 * math.sin(t / 9e5)
        add("node_filesystem_avail_bytes", "gauge", lab, gauge(f))
        add("node_filesystem_size_bytes", "gauge", lab, gauge(lambda t, s=size: s))
    oom = [(t, 1.0 if (inst == "p1" and t >= END - 40_000) else 0.0) for t in TS]
    add("node_vmstat_oom_kill", "counter", base, oom)
    for dev, r in (("eth0", 1.2e5 if inst == "p1" else 4e4), ("lo", 300.0)):
        add("node_network_receive_bytes_total", "counter", {**base, "device": dev}, counter(r, 0.3))
    load = 3.6 if inst == "p1" else 0.4
    add("node_load1", "gauge", base, gauge(lambda t, l=load: l + 0.2 * math.sin(t / 3e5)))

def steady():   return counter(20.0, 0.2)
def bursty():
    v, out = 0.0, []
    for i, t in enumerate(TS):
        if i and random.random() < 0.05:
            v += random.uniform(500, 3000)
        out.append((t, v))
    return out
def resets():
    v, out = 0.0, []
    for i, t in enumerate(TS):
        if i and (t - BASE) % (20 * 60_000) == 0:
            v = 0.0
        elif i:
            v += max(0.0, 20 * 15 * (1 + random.gauss(0, 0.2)))
        out.append((t, v))
    return out
def jitter():
    ts, t = [], BASE
    while t <= END:
        ts.append(t)
        t += int(random.uniform(10_000, 20_000))
    return counter(20.0, 0.2, ts)
def gaps():
    pts = counter(20.0, 0.2)
    return [p for i, p in enumerate(pts) if i < 2 or random.random() > 0.15]

for name, fn in (("steady", steady), ("bursty", bursty), ("reset", resets),
                 ("jitter", jitter), ("gaps", gaps)):
    add("bench_counter_total", "counter", {"instance": "p1", "job": "bench", "scenario": name}, fn())

fams = {}
for fam, typ, lab, pts in series:
    fams.setdefault((fam, typ), []).append((lab, pts))
with open("data.om", "w") as f:
    for (fam, typ), lst in fams.items():
        name = fam[:-6] if typ == "counter" else fam
        f.write(f"# TYPE {name} {typ}\n")
        for lab, pts in lst:
            ls = ",".join(f'{k}="{v}"' for k, v in sorted(lab.items()))
            for t, v in pts:
                f.write(f"{fam}{{{ls}}} {v!r} {t / 1000:.3f}\n")
    f.write("# EOF\n")

db = sqlite3.connect("dbsc.sqlite")
for (fam, typ), lst in fams.items():
    labs = sorted(k for k in lst[0][0] if k not in ("instance", "job"))
    cols = ", ".join(f'"{k}" TEXT' for k in labs)
    db.execute(f'DROP TABLE IF EXISTS "{fam}"')
    db.execute(f'CREATE TABLE "{fam}" ({cols + ", " if cols else ""}value REAL, process INTEGER, '
               'local_timestamp INTEGER, remote_timestamp INTEGER)')
    for lab, pts in lst:
        row = [lab[k] for k in labs]
        db.executemany(f'INSERT INTO "{fam}" VALUES ({",".join("?" * (len(labs) + 4))})',
                       [row + [v, PROC[lab["instance"]], t, t] for t, v in pts])
    db.execute(f'CREATE INDEX "{fam}_ts" ON "{fam}"(remote_timestamp)')
db.commit()
json.dump({"BASE": BASE, "END": END, "T_EVAL": T_EVAL, "STEP": STEP}, open("meta.json", "w"))
print("series", len(series), "samples", sum(len(p) for *_, p in series), "T_EVAL", T_EVAL)
