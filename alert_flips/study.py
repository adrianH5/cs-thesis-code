import csv
import gzip
import json

ALERTS = [("high_rate", ">", 25.0), ("low_rate", "<", 15.0)]
SRC = "../rate_sensitivity/raw_sensitivity.csv.gz"


def fires(value, op, threshold):
    return value > threshold if op == ">" else value < threshold


cells = {}
with gzip.open(SRC, "rt") as f:
    for r in csv.DictReader(f):
        truth = float(r["truth"])
        for name, op, threshold in ALERTS:
            c = cells.setdefault((name, r["window"], int(r["jitter"]), int(r["miss"])), {
                "n": 0, "true_firing": 0,
                "prometheus": {"no_data": 0, "false_alarm": 0, "missed": 0},
                "simple": {"no_data": 0, "false_alarm": 0, "missed": 0}})
            c["n"] += 1
            want = fires(truth, op, threshold)
            c["true_firing"] += want
            for method, col in (("prometheus", "prometheus"), ("simple", "simple_sql")):
                if r[col] == "":
                    c[method]["no_data"] += 1
                    if want:
                        c[method]["missed"] += 1
                    continue
                got = fires(float(r[col]), op, threshold)
                if got and not want:
                    c[method]["false_alarm"] += 1
                if want and not got:
                    c[method]["missed"] += 1

out = {}
for (name, window, jitter, miss), c in sorted(cells.items()):
    rec = {"n": c["n"], "true_firing": c["true_firing"]}
    for method in ("prometheus", "simple"):
        m = c[method]
        rec[method] = {**m, "wrong_pct": 100.0 * (m["false_alarm"] + m["missed"]) / c["n"]}
    out[f"{name}|{window}|{jitter}|{miss}"] = rec
json.dump({"alerts": ALERTS, "cells": out}, open("results_alert_flips.json", "w"), indent=1)

for name, op, threshold in ALERTS:
    for window in ("1m", "5m", "15m"):
        print(f"\nalert rate {op} {threshold}, window {window}: wrong decisions in percent (Prometheus / first-to-last)")
        print("jitter\\miss " + " ".join(f"{m:>11d}" for m in (0, 5, 10, 15, 20, 30)))
        for jitter in (0, 10, 20, 30, 40, 50):
            row = []
            for miss in (0, 5, 10, 15, 20, 30):
                r = out[f"{name}|{window}|{jitter}|{miss}"]
                row.append(f"{r['prometheus']['wrong_pct']:5.1f}/{r['simple']['wrong_pct']:5.1f}")
            print(f"{jitter:>10d}  " + " ".join(row))
for name, _, _ in ALERTS:
    r = out[f"{name}|1m|0|15"]
    print(name, "1m, 15% missed:", json.dumps(r))
