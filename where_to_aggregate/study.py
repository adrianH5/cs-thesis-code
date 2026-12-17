import json
import statistics
import sys
import time

import duckdb

sys.path.insert(0, "../compiler")
from promql2sql import Compiler

HOSTS = [1, 5, 10, 25, 50, 100]
RUNS = 5
STEP = 15_000
SAMPLES = 7 * 240 + 1
BASE = 1_796_000_000_000
END = BASE + (SAMPLES - 1) * STEP
T = END + 7_000
CATALOG = {
    "node_cpu_seconds_total": ["process", "cpu", "mode"],
    "node_memory_MemTotal_bytes": ["process"],
    "node_memory_MemAvailable_bytes": ["process"],
    "node_filesystem_avail_bytes": ["process", "device", "fstype", "mountpoint"],
    "node_filesystem_size_bytes": ["process", "device", "fstype", "mountpoint"],
    "node_vmstat_oom_kill": ["process"],
    "node_network_receive_bytes_total": ["process", "device"],
    "node_load1": ["process"],
}
QUERIES = [
    ("01 instant", 'node_memory_MemTotal_bytes{instance="1"}', None),
    ("02 ratio threshold", "node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes * 100 < 10", None),
    ("03 rate", 'rate(node_cpu_seconds_total{mode="idle"}[5m])', None),
    ("04 cpu usage", '100 - (avg by (instance)(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100) > 80', None),
    ("05 increase threshold", "increase(node_vmstat_oom_kill[1m]) > 0", None),
    ("06 fs ratio threshold", 'node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"} * 100 < 10', None),
    ("07 sum rate by device", "sum(rate(node_network_receive_bytes_total[5m])) by (device)", "sum"),
    ("08 irate", 'irate(node_cpu_seconds_total{mode="user"}[1m])', None),
    ("09 predict_linear 6h", 'predict_linear(node_filesystem_avail_bytes{mountpoint="/"}[6h], 4 * 3600) < 0', None),
    ("10 load per core", 'node_load1 / count without (cpu, mode) (node_cpu_seconds_total{mode="idle"})', None),
    ("11 fleet sum rate", 'sum(rate(node_cpu_seconds_total{mode="user"}[5m]))', "sum"),
    ("12 fleet max", "max(node_load1)", "max"),
    ("13 fleet count over threshold", "count(node_load1 > 1)", "sum"),
    ("14 fleet sum by mode", "sum by (mode) (rate(node_cpu_seconds_total[5m]))", "sum"),
]


def make_host(con, h):
    s = f"h{h}"
    con.execute(f"CREATE SCHEMA {s}")
    con.execute(f"SELECT setseed({(h % 997) / 1000.0})")
    ts = f"{BASE} + i * {STEP}"
    idle = 0.08 if h % 3 == 0 else 0.9
    con.execute(f"""CREATE TABLE {s}.node_cpu_seconds_total AS
      SELECT cpu, mode, sum(inc) OVER (PARTITION BY cpu, mode ORDER BY i) + 10000 AS value,
             {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp, ({ts})::BIGINT AS remote_timestamp
      FROM (SELECT c::VARCHAR AS cpu, m.mode, i,
                   m.r::DOUBLE * 15 * (1 + 0.1 * (random() - 0.5)) AS inc
            FROM range(4) cs(c), (VALUES ('idle', {idle}), ('user', {1 - idle - 0.02})) m(mode, r), range({SAMPLES}) t(i)) q""")
    total = 16e9
    frac = 0.05 if h % 4 == 0 else 0.5
    con.execute(f"""CREATE TABLE {s}.node_memory_MemTotal_bytes AS
      SELECT {total}::DOUBLE AS value, {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp, ({ts})::BIGINT AS remote_timestamp
      FROM range({SAMPLES}) t(i)""")
    con.execute(f"""CREATE TABLE {s}.node_memory_MemAvailable_bytes AS
      SELECT {total} * ({frac} + 0.002 * sin(i / 40.0)) AS value, {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp,
             ({ts})::BIGINT AS remote_timestamp FROM range({SAMPLES}) t(i)""")
    fill = "1.5e9 + 0.5e9 * (%d - i) * 15 / 3600.0 + 2e7 * (random() - 0.5)" % (SAMPLES - 1) if h % 5 == 0 else "6e9 + 1e7 * sin(i / 60.0)"
    con.execute(f"""CREATE TABLE {s}.node_filesystem_avail_bytes AS
      SELECT d.device, 'ext4' AS fstype, d.mountpoint,
             CASE WHEN d.mountpoint = '/' THEN {fill} ELSE 3e10 + 1e7 * sin(i / 60.0) END AS value,
             {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp, ({ts})::BIGINT AS remote_timestamp
      FROM (VALUES ('sda1', '/'), ('sdb1', '/data')) d(device, mountpoint), range({SAMPLES}) t(i)""")
    con.execute(f"""CREATE TABLE {s}.node_filesystem_size_bytes AS
      SELECT d.device, 'ext4' AS fstype, d.mountpoint, d.size::DOUBLE AS value,
             {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp, ({ts})::BIGINT AS remote_timestamp
      FROM (VALUES ('sda1', '/', 2e10), ('sdb1', '/data', 1e11)) d(device, mountpoint, size), range({SAMPLES}) t(i)""")
    oom = f"CASE WHEN i >= {SAMPLES - 3} THEN 1.0 ELSE 0.0 END" if h % 10 == 0 else "0.0"
    con.execute(f"""CREATE TABLE {s}.node_vmstat_oom_kill AS
      SELECT {oom} AS value, {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp, ({ts})::BIGINT AS remote_timestamp
      FROM range({SAMPLES}) t(i)""")
    con.execute(f"""CREATE TABLE {s}.node_network_receive_bytes_total AS
      SELECT device, sum(inc) OVER (PARTITION BY device ORDER BY i) AS value,
             {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp, ({ts})::BIGINT AS remote_timestamp
      FROM (SELECT d.device, i, d.r::DOUBLE * 15 * (1 + 0.6 * (random() - 0.5)) AS inc
            FROM (VALUES ('eth0', 1.2e5), ('lo', 300.0)) d(device, r), range({SAMPLES}) t(i)) q""")
    load = 3.6 if h % 3 == 0 else 0.4
    con.execute(f"""CREATE TABLE {s}.node_load1 AS
      SELECT {load} + 0.2 * sin(i / 20.0) AS value, {h}::BIGINT AS process, ({ts})::BIGINT AS local_timestamp,
             ({ts})::BIGINT AS remote_timestamp FROM range({SAMPLES}) t(i)""")


def cols(keys):
    return ", ".join(f'"{k}"' for k in keys)


def width(table_keys):
    parts = ["16"]
    for k in table_keys:
        parts.append("8" if k == "process" else f'(4 + strlen("{k}"))')
    return " + ".join(parts)


con = duckdb.connect()
con.execute("SET threads TO 1")
t0 = time.time()
for h in range(1, max(HOSTS) + 1):
    make_host(con, h)
rows_per_host = sum(con.execute(f'SELECT count(*) FROM h1."{t}"').fetchone()[0] for t in CATALOG)
print("hosts built", max(HOSTS), "rows per host", rows_per_host, "seconds", round(time.time() - t0, 1), flush=True)
con.execute("CREATE SCHEMA client")
label_map = {"instance": ("process", {str(h): h for h in range(1, max(HOSTS) + 1)})}
compiler = Compiler(CATALOG, dialect="duckdb", label_map=label_map)

results = []
for name, promql, merge in QUERIES:
    sql, keys = compiler.compile(promql)
    body = sql.rstrip(";")
    needs = []
    for n in compiler.needs:
        key = (n["table"], n["where"], n["window_ms"])
        if key not in [(x["table"], x["where"], x["window_ms"]) for x in needs]:
            needs.append(n)
    tables = sorted({n["table"] for n in needs})
    for n_hosts in HOSTS:
        rec = {"query": name, "promql": promql, "hosts": n_hosts, "raw": [], "push": []}
        answers = {}
        for run in range(RUNS):
            for t in tables:
                con.execute(f'CREATE OR REPLACE TABLE client."{t}" AS SELECT * FROM h1."{t}" LIMIT 0')
            raw_host, raw_bytes, raw_rows = [], 0, 0
            for h in range(1, n_hosts + 1):
                a = time.perf_counter()
                for n in needs:
                    con.execute(f'INSERT INTO client."{n["table"]}" SELECT * FROM h{h}."{n["table"]}" '
                                f'WHERE {n["where"]} AND remote_timestamp > {T} - {n["window_ms"]} AND remote_timestamp <= {T}')
                raw_host.append(time.perf_counter() - a)
            for t in tables:
                r, b = con.execute(f'SELECT count(*), coalesce(sum({width(CATALOG[t])}), 0) FROM client."{t}"').fetchone()
                raw_rows += r
                raw_bytes += int(b)
            con.execute("USE client")
            a = time.perf_counter()
            raw_answer = con.execute(body, {"t": T}).fetchall()
            raw_client = time.perf_counter() - a
            rec["raw"].append({"host_sum_s": sum(raw_host), "host_max_s": max(raw_host), "client_s": raw_client,
                               "bytes": raw_bytes, "rows": raw_rows})

            vcols = ", ".join([f'"{k}" VARCHAR' if k != "process" else '"process" BIGINT' for k in keys] + ["value DOUBLE"])
            con.execute(f"CREATE OR REPLACE TABLE memory.client.part ({vcols})")
            push_host = []
            for h in range(1, n_hosts + 1):
                con.execute(f"USE h{h}")
                a = time.perf_counter()
                con.execute(f"INSERT INTO memory.client.part {body}", {"t": T})
                push_host.append(time.perf_counter() - a)
            con.execute("USE client")
            r, b = con.execute(f"SELECT count(*), coalesce(sum({width(keys)} - 8), 0) FROM part").fetchone()
            a = time.perf_counter()
            if merge:
                k = cols(keys)
                push_answer = con.execute(f"SELECT {k}{', ' if keys else ''}{merge}(value) FROM part"
                                          f"{' GROUP BY ' + k if keys else ' HAVING count(*) > 0'}").fetchall()
            else:
                push_answer = con.execute("SELECT * FROM part").fetchall()
            push_client = time.perf_counter() - a
            rec["push"].append({"host_sum_s": sum(push_host), "host_max_s": max(push_host), "client_s": push_client,
                                "bytes": int(b), "rows": r})
            answers = (raw_answer, push_answer)
        ra = {tuple(x[:-1]): x[-1] for x in answers[0]}
        pa = {tuple(x[:-1]): x[-1] for x in answers[1]}
        worst = max((abs(ra[k] - pa[k]) / abs(ra[k]) if ra[k] else abs(ra[k] - pa[k]) for k in ra if k in pa), default=0.0)
        rec["same_keys"] = set(ra) == set(pa)
        rec["max_rel_diff"] = worst
        rec["result_rows"] = len(ra)
        for side in ("raw", "push"):
            runs = rec[side]
            rec[side + "_median"] = {
                "total_s": statistics.median(x["host_sum_s"] + x["client_s"] for x in runs),
                "parallel_s": statistics.median(x["host_max_s"] + x["client_s"] for x in runs),
                "total_min_s": min(x["host_sum_s"] + x["client_s"] for x in runs),
                "total_max_s": max(x["host_sum_s"] + x["client_s"] for x in runs),
                "bytes": runs[0]["bytes"], "rows": runs[0]["rows"]}
        results.append(rec)
        rm, pm = rec["raw_median"], rec["push_median"]
        print(f"{name:30s} N={n_hosts:3d} raw: {rm['bytes']:>10d} B {1000 * rm['total_s']:8.2f} ms | "
              f"push: {pm['bytes']:>8d} B {1000 * pm['total_s']:8.2f} ms | same={rec['same_keys']} diff={worst:.1e} "
              f"rows={rec['result_rows']}", flush=True)

json.dump({"T": T, "rows_per_host": rows_per_host, "runs": RUNS, "results": results}, open("results_aggregate.json", "w"), indent=1)
