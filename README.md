# Metrics Without a Central Store: code

Code and data for the senior thesis "Metrics Without a Central Store: Time-Series Queries over Database Sidecars".

## Contents

| Folder | Content |
|---|---|
| `compiler/` | PromQL-to-SQL compiler (`promql2sql.py`), label analyzer (`needs.py`), and a test against Prometheus |
| `label_plan/` | Derives a label plan from a set of dashboard queries |
| `go/planrec/` | Go package that applies a label plan inside a program, around the Prometheus client library |
| `go/ops/`, `go/shmread/` | Query operators inside a program, with results in shared memory, and a reader |
| `go/qclient/` | Client that sends compiled SQL to many hosts and merges the rows |
| `translation_check/` | Ten benchmark queries in SQL against Prometheus |
| `rate_study/` | Three SQL forms of `rate()` on five kinds of counter |
| `rate_sensitivity/` | Accuracy of `rate()` against a known true rate, with jitter and missed samples |
| `alert_flips/` | Wrong alert decisions on the data of `rate_sensitivity/` |
| `clock_skew/` | Effect of wrong host clocks on a rate over many hosts |
| `reduced_data/` | Answers after unused labels are dropped |
| `where_to_aggregate/` | Raw rows against partial results per host, 1 to 100 simulated hosts |
| `real_queries/` | Share of real dashboard and alert queries that the compiler accepts |

## Setup

Python 3.13, Go 1.25 and Docker. The experiments use the image `prom/prometheus:v3.5.0`.

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Use the compiler

The compiler needs a SQLite database with one table per metric. `translation_check/run.sh` creates one.

```
cd compiler
python promql2sql.py ../translation_check/dbsc.sqlite 'sum by (instance) (rate(node_cpu_seconds_total[5m]))'
```

## Run the experiments

Run `translation_check` first. It generates the data and starts Prometheus on port 9091 in the container `tc-prom`. The compiler test and the rate study need both.

```
cd translation_check && ./run.sh
cd ../compiler && python test_compiler.py
cd ../rate_study && python rate_study.py && python plot.py
docker rm -f tc-prom
```

These two start and stop their own Prometheus on ports 9092 and 9093.

```
cd rate_sensitivity && ./run.sh && python plot.py
cd reduced_data && ./run.sh
```

These need no Prometheus. `alert_flips` reads the data of `rate_sensitivity`.

```
cd alert_flips && python study.py
cd clock_skew && python study.py
cd where_to_aggregate && python study.py > raw_study.txt && python plot.py
cd label_plan && python make_plan.py
cd go && go test ./...
```

For `real_queries`, download the two sources first. They are not part of this repository.

```
cd real_queries && mkdir -p downloads
curl -L -o downloads/dashboard.json https://grafana.com/api/dashboards/1860/revisions/latest/download
curl -L -o downloads/rules.yml https://raw.githubusercontent.com/samber/awesome-prometheus-alerts/master/_data/rules.yml
python coverage.py downloads/dashboard.json downloads/rules.yml ../translation_check/dbsc.sqlite
```

The committed result files come from the runs reported in the thesis. A new run overwrites them. The data generators use the current time as the time base, so rounding differences and timestamps change from run to run.

## Not included

The DBSC daemon, its client and the cardinality workload are not part of this repository. The thesis results that measure the DBSC daemon cannot be reproduced from this code alone.
