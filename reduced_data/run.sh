#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
IMG=prom/prometheus:v3.5.0
NAME=rd-prom
docker rm -f $NAME >/dev/null 2>&1 || true
rm -rf tsdb data.om full.sqlite reduced.sqlite meta.json truth.json
$PY gen.py | tee raw_gen.txt
printf 'global:\n  scrape_interval: 1h\n' > prometheus.yml
docker run --rm --user root -v "$PWD":/work --entrypoint promtool $IMG \
  tsdb create-blocks-from openmetrics /work/data.om /work/tsdb 2>&1 | tail -3 | tee raw_promtool.txt
rm -f data.om
docker run -d --name $NAME --user root -p 127.0.0.1:9093:9090 \
  -v "$PWD/tsdb":/prometheus -v "$PWD/prometheus.yml":/etc/prometheus/prometheus.yml \
  $IMG --config.file=/etc/prometheus/prometheus.yml --storage.tsdb.path=/prometheus \
  --storage.tsdb.retention.time=30d >/dev/null
for i in $(seq 1 60); do
  curl -sf http://127.0.0.1:9093/-/ready >/dev/null && break
  sleep 1
done
$PY study.py | tee raw_study.txt
docker rm -f $NAME >/dev/null
