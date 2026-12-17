import os

LOOKBACK = 300_000


def keys_sql(keys, alias=""):
    p = f"{alias}." if alias else ""
    return ", ".join(f'{p}"{k}"' for k in keys)


def join_on(keys, a, b):
    return " AND ".join(f'{a}."{k}" = {b}."{k}"' for k in keys)


def latest(name, tbl, keys, where="1=1"):
    k = keys_sql(keys)
    return f"""{name} AS (
  SELECT {k}, value FROM (
    SELECT {k}, value, row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS rn
    FROM "{tbl}"
    WHERE {where} AND remote_timestamp > :t - {LOOKBACK} AND remote_timestamp <= :t)
  WHERE rn = 1)"""


def extrapolated(name, tbl, keys, d, where="1=1", is_rate=True):
    k = keys_sql(keys)
    div = f" / {d / 1000.0}" if is_rate else ""
    return f"""{name}_w AS (
  SELECT {k}, value AS v, remote_timestamp AS ts,
         lag(value) OVER (PARTITION BY {k} ORDER BY remote_timestamp) AS pv,
         row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp) AS r_first,
         row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS r_last
  FROM "{tbl}"
  WHERE {where} AND remote_timestamp > :t - {d} AND remote_timestamp <= :t),
{name}_a AS (
  SELECT {k}, count(*) AS n,
         max(CASE WHEN r_first = 1 THEN v END) AS v1, max(CASE WHEN r_first = 1 THEN ts END) AS t1,
         max(CASE WHEN r_last = 1 THEN v END) AS v2,  max(CASE WHEN r_last = 1 THEN ts END) AS t2,
         sum(CASE WHEN v < pv THEN pv ELSE 0 END) AS resets
  FROM {name}_w GROUP BY {k} HAVING count(*) >= 2),
{name}_b AS (
  SELECT {k}, v1, v2 - v1 + resets AS inc, (t2 - t1) / 1000.0 AS span,
         (t2 - t1) / 1000.0 / (n - 1) AS gap,
         (t1 - (:t - {d})) / 1000.0 AS to_start, (:t - t2) / 1000.0 AS to_end
  FROM {name}_a),
{name}_c AS (
  SELECT {k}, v1, inc, span,
         CASE WHEN to_start >= 1.1 * gap THEN gap / 2 ELSE to_start END AS to_start,
         CASE WHEN to_end   >= 1.1 * gap THEN gap / 2 ELSE to_end   END AS to_end
  FROM {name}_b),
{name} AS (
  SELECT {k},
         inc * (span + CASE WHEN inc > 0 AND v1 >= 0 AND span * v1 / inc < to_start
                            THEN span * v1 / inc ELSE to_start END + to_end) / span{div} AS value
  FROM {name}_c)"""


def endpoint_rate(name, tbl, keys, d, where="1=1"):
    k = keys_sql(keys)
    return f"""{name}_a AS (
  SELECT {k}, value AS v, remote_timestamp AS ts FROM (
    SELECT {k}, value, remote_timestamp,
           row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS rn
    FROM "{tbl}" WHERE {where} AND remote_timestamp <= :t) WHERE rn = 1),
{name}_b AS (
  SELECT {k}, value AS v, remote_timestamp AS ts FROM (
    SELECT {k}, value, remote_timestamp,
           row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS rn
    FROM "{tbl}" WHERE {where} AND remote_timestamp <= :t - {d}) WHERE rn = 1),
{name} AS (
  SELECT {keys_sql(keys, 'a')},
         (CASE WHEN a.v >= b.v THEN a.v - b.v ELSE a.v END) / ((a.ts - b.ts) / 1000.0) AS value
  FROM {name}_a a JOIN {name}_b b ON {join_on(keys, 'a', 'b')})"""


def irate(name, tbl, keys, d, where="1=1"):
    k = keys_sql(keys)
    return f"""{name}_w AS (
  SELECT {k}, value AS v, remote_timestamp AS ts,
         row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS rn
  FROM "{tbl}" WHERE {where} AND remote_timestamp > :t - {d} AND remote_timestamp <= :t),
{name} AS (
  SELECT {keys_sql(keys, 'a')},
         (CASE WHEN a.v < b.v THEN a.v ELSE a.v - b.v END) / ((a.ts - b.ts) / 1000.0) AS value
  FROM {name}_w a JOIN {name}_w b ON {join_on(keys, 'a', 'b')} AND a.rn = 1 AND b.rn = 2)"""


def predict_linear(name, tbl, keys, d, ahead_s, where="1=1"):
    k = keys_sql(keys)
    return f"""{name}_s AS (
  SELECT {k}, count(*) AS n, sum(x) AS sx, sum(value) AS sy,
         sum(x * value) AS sxy, sum(x * x) AS sxx
  FROM (SELECT {k}, value, (remote_timestamp - :t) / 1000.0 AS x FROM "{tbl}"
        WHERE {where} AND remote_timestamp > :t - {d} AND remote_timestamp <= :t)
  GROUP BY {k} HAVING count(*) >= 2),
{name} AS (
  SELECT {k}, (sy - slope * sx) / n + slope * {ahead_s} AS value
  FROM (SELECT *, (sxy - sx * sy / n) / (sxx - sx * sx / n) AS slope FROM {name}_s))"""


CPU = ["process", "cpu"]
Q = {}
Q["01_instant_mem_total"] = (
    'node_memory_MemTotal_bytes{instance="p1"}',
    f"WITH {latest('m', 'node_memory_MemTotal_bytes', ['process'], 'process = 1')}\n"
    "SELECT process, value FROM m;")
Q["02_ratio_mem_available"] = (
    "node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes * 100 < 10",
    f"WITH {latest('a', 'node_memory_MemAvailable_bytes', ['process'])},\n"
    f"{latest('m', 'node_memory_MemTotal_bytes', ['process'])}\n"
    "SELECT a.process, a.value / m.value * 100 AS value FROM a JOIN m USING (process)\n"
    "WHERE a.value / m.value * 100 < 10;")
Q["03_rate_cpu_idle"] = (
    'rate(node_cpu_seconds_total{mode="idle"}[5m])',
    f"WITH {extrapolated('r', 'node_cpu_seconds_total', CPU, 300_000, "mode = 'idle'")}\n"
    "SELECT process, cpu, value FROM r;")
Q["04_cpu_usage_formula"] = (
    '100 - (avg by (instance)(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100) > 80',
    f"WITH {extrapolated('r', 'node_cpu_seconds_total', CPU, 300_000, "mode = 'idle'")}\n"
    "SELECT process, 100 - avg(value) * 100 AS value FROM r GROUP BY process\n"
    "HAVING 100 - avg(value) * 100 > 80;")
Q["05_increase_oom_kill"] = (
    "increase(node_vmstat_oom_kill[1m]) > 0",
    f"WITH {extrapolated('r', 'node_vmstat_oom_kill', ['process'], 60_000, is_rate=False)}\n"
    "SELECT process, value FROM r WHERE value > 0;")
FS = ["process", "mountpoint", "device", "fstype"]
Q["06_ratio_fs_root_avail"] = (
    'node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"} * 100 < 10',
    f"WITH {latest('a', 'node_filesystem_avail_bytes', FS, "mountpoint = '/'")},\n"
    f"{latest('s', 'node_filesystem_size_bytes', FS, "mountpoint = '/'")}\n"
    "SELECT a.process, a.mountpoint, a.value / s.value * 100 AS value\n"
    "FROM a JOIN s USING (process, mountpoint, device, fstype)\n"
    "WHERE a.value / s.value * 100 < 10;")
Q["07_sum_rate_net_by_device"] = (
    "sum(rate(node_network_receive_bytes_total[5m])) by (device)",
    f"WITH {extrapolated('r', 'node_network_receive_bytes_total', ['process', 'device'], 300_000)}\n"
    "SELECT device, sum(value) AS value FROM r GROUP BY device;")
Q["08_irate_cpu_user"] = (
    'irate(node_cpu_seconds_total{mode="user"}[1m])',
    f"WITH {irate('r', 'node_cpu_seconds_total', CPU, 60_000, "mode = 'user'")}\n"
    "SELECT process, cpu, value FROM r;")
Q["09_predict_linear_fs_root_full"] = (
    'predict_linear(node_filesystem_avail_bytes{mountpoint="/"}[6h], 4 * 3600) < 0',
    f"WITH {predict_linear('p', 'node_filesystem_avail_bytes', FS, 6 * 3600_000, 4 * 3600, "mountpoint = '/'")}\n"
    "SELECT process, mountpoint, value FROM p WHERE value < 0;")
Q["10_load_per_core"] = (
    'node_load1 / count without (cpu, mode) (node_cpu_seconds_total{mode="idle"})',
    f"WITH {latest('l', 'node_load1', ['process'])},\n"
    f"{latest('c', 'node_cpu_seconds_total', CPU, "mode = 'idle'")}\n"
    "SELECT l.process, l.value / count(*) AS value FROM l JOIN c USING (process) GROUP BY l.process;")

ENDPOINT_RATE = lambda d: (
    f"WITH {endpoint_rate('r', 'bench_counter_total', ['process', 'scenario'], d)}\n"
    "SELECT scenario, value FROM r;")
EXACT_RATE = lambda d: (
    f"WITH {extrapolated('r', 'bench_counter_total', ['process', 'scenario'], d)}\n"
    "SELECT scenario, value FROM r;")

if __name__ == "__main__":
    os.makedirs("queries", exist_ok=True)
    for name, (promql, sql) in Q.items():
        open(f"queries/{name}.promql", "w").write(promql + "\n")
        open(f"queries/{name}.sql", "w").write(
            f"{sql}\n")
    print("wrote", len(Q), "queries")
