import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
                     "font.size": 10, "pdf.fonttype": 42})

stats = json.load(open("results_rate.json"))
scenarios = [("steady", "steady"), ("jitter", "irregular\nspacing"), ("gaps", "15% missed"),
             ("bursty", "bursts"), ("reset", "restarts")]
methods = [("repo", "first-to-last (repository)", "#4d4d4d", ""),
           ("endpoint", "endpoint (Oct 13)", "#bdbdbd", "//"),
           ("exact", "exact", "#ffffff", "..")]

fig, axes = plt.subplots(1, 2, figsize=(6.3, 2.7), sharey=True)
for ax, win in zip(axes, ("1m", "5m")):
    for i, (key, label, color, hatch) in enumerate(methods):
        vals = [100 * stats[f"{win}|{key}|{sc}"]["p95"] for sc, _ in scenarios]
        xs = [j + (i - 1) * 0.27 for j in range(len(scenarios))]
        bars = ax.bar(xs, vals, 0.25, label=label, color=color, edgecolor="black", linewidth=0.5, hatch=hatch)
        for x, v in zip(xs, vals):
            ax.text(x, v + 1.5, f"{v:.0f}" if v >= 0.5 else "0", ha="center", va="bottom", fontsize=7)
    ax.set_xticks(range(len(scenarios)))
    ax.set_xticklabels([lab for _, lab in scenarios], fontsize=8)
    ax.set_title(f"{win} window", fontsize=10)
    ax.spines[["top", "right"]].set_visible(False)
    ax.yaxis.grid(True, linewidth=0.3, color="#cccccc")
    ax.set_axisbelow(True)
axes[0].set_ylabel("95th-percentile error vs Prometheus (%)")
axes[0].legend(frameon=False, fontsize=8, loc="upper left")
top = max(100 * s["p95"] for s in stats.values())
axes[0].set_ylim(0, top * 1.18 + 5)
fig.tight_layout()
fig.savefig("rate_error.pdf")
fig.savefig("rate_error.png", dpi=160)
