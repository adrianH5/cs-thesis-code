#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
IMG=prom/prometheus:v3.5.0
NAME=tc-prom

docker rm -f $NAME >/dev/null 2>&1 || true
rm -rf tsdb data.om dbsc.sqlite meta.json
$PY gen.py | tee raw_gen.txt
printf 'global:\n  scrape_interval: 1h\n' > prometheus.yml
docker run --rm --user root -v "$PWD":/work --entrypoint promtool $IMG \
  tsdb create-blocks-from openmetrics /work/data.om /work/tsdb 2>&1 | tee raw_promtool.txt
docker run -d --name $NAME --user root -p 127.0.0.1:9091:9090 \
  -v "$PWD/tsdb":/prometheus -v "$PWD/prometheus.yml":/etc/prometheus/prometheus.yml \
  $IMG --config.file=/etc/prometheus/prometheus.yml --storage.tsdb.path=/prometheus \
  --storage.tsdb.retention.time=30d >/dev/null
for i in $(seq 1 60); do
  curl -sf http://127.0.0.1:9091/-/ready >/dev/null && break
  sleep 1
done
curl -s http://127.0.0.1:9091/api/v1/status/buildinfo | tee raw_buildinfo.json
echo
$PY sqlgen.py
$PY robust.py | tee raw_robust.txt
