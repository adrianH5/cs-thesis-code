import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
                     "font.size": 9, "pdf.fonttype": 42})

d = json.load(open("results_aggregate.json"))["results"]
names = []
for r in d:
    if r["query"] not in names:
        names.append(r["query"])
at = {(r["query"], r["hosts"]): r for r in d}
hosts = sorted({r["hosts"] for r in d})

fig, axes = plt.subplots(1, 3, figsize=(6.9, 3.0), gridspec_kw={"width_ratios": [1.5, 1, 1]})
ax = axes[0]
ys = range(len(names))
raw = [at[(n, 100)]["raw_median"]["bytes"] for n in names]
push = [max(at[(n, 100)]["push_median"]["bytes"], 1) for n in names]
ax.barh([y + 0.2 for y in ys], raw, 0.38, color="#4d4d4d", edgecolor="black", linewidth=0.4, label="ship raw rows")
ax.barh([y - 0.2 for y in ys], push, 0.38, color="#ffffff", edgecolor="black", linewidth=0.4, hatch="//", label="per-host partial results")
ax.set_xscale("log")
ax.set_yticks(list(ys))
ax.set_yticklabels(names, fontsize=7)
ax.invert_yaxis()
ax.set_xlabel("Bytes sent to the client, 100 hosts")
ax.legend(frameon=False, fontsize=7, loc="lower left", bbox_to_anchor=(0.0, 1.0))

q = "03 rate"
for ax, key, title in ((axes[1], "total_s", "Total work"), (axes[2], "parallel_s", "Slowest host + client")):
    ax.plot(hosts, [1000 * at[(q, h)]["raw_median"][key] for h in hosts], "-o", color="black", markersize=3, linewidth=1, label="ship raw rows")
    ax.plot(hosts, [1000 * at[(q, h)]["push_median"][key] for h in hosts], "--s", color="black", markersize=3, linewidth=1,
            markerfacecolor="white", label="per-host partial results")
    ax.set_title(f"{title}\n(query 03, rate)", fontsize=8)
    ax.set_xlabel("Hosts")
    ax.set_ylabel("Time (ms)")
    ax.set_ylim(0, None)
axes[1].legend(frameon=False, fontsize=7, loc="upper left")
for ax in axes:
    ax.spines[["top", "right"]].set_visible(False)
fig.tight_layout()
fig.savefig("where_to_aggregate.pdf")
fig.savefig("where_to_aggregate.png", dpi=150)
