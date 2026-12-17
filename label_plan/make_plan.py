import json
import sys

sys.path.insert(0, "../compiler")
from needs import plan

CATALOG = {
    "http_requests_total": ["process", "method", "path", "query", "status"],
    "http_request_duration_seconds_sum": ["process", "method", "path", "query"],
    "http_request_duration_seconds_count": ["process", "method", "path", "query"],
    "http_request_duration_seconds_bucket": ["process", "method", "path", "query", "le"],
    "simulated_requests_sent_total": ["process"],
}
FAMILY = {"http_request_duration_seconds_sum": "http_request_duration_seconds",
          "http_request_duration_seconds_count": "http_request_duration_seconds",
          "http_request_duration_seconds_bucket": "http_request_duration_seconds"}
queries = [q.strip() for q in open("dashboard.promql") if q.strip()]
tables, rejected = plan(CATALOG, queries, label_map={"instance": ("process", {})})
out = {}
for name, t in tables.items():
    family = FAMILY.get(name, name)
    labels = [k for k in t["needed"] if k not in ("process", "le")]
    out[family] = sorted(set(out.get(family, [])) | set(labels))
json.dump(out, open("plan.json", "w"), indent=1)
json.dump({"queries": queries, "tables": tables, "rejected": rejected}, open("plan_detail.json", "w"), indent=1)
print(json.dumps(out))
print("rejected", rejected)
