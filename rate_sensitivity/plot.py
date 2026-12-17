import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
                     "font.size": 9, "pdf.fonttype": 42})

r = json.load(open("results_sensitivity.json"))
J = [0, 10, 20, 30, 40, 50]
M = [0, 5, 10, 15, 20, 30]
rows = [("simple_vs_prom", "First-to-last SQL\nvs Prometheus"),
        ("prom_vs_truth", "Prometheus\nvs true rate"),
        ("simple_vs_truth", "First-to-last SQL\nvs true rate")]
wins = ["1m", "5m", "15m"]

fig, axes = plt.subplots(3, 3, figsize=(6.5, 6.3), sharex=True, sharey=True)
for a, (metric, label) in enumerate(rows):
    for b, w in enumerate(wins):
        ax = axes[a][b]
        grid = np.array([[100 * r[f"{w}|{j}|{m}"][metric]["p95"] for m in M] for j in J])
        im = ax.imshow(grid, cmap="Greys", vmin=0, vmax=60, origin="lower", aspect="auto")
        for y in range(len(J)):
            for x in range(len(M)):
                v = grid[y, x]
                ax.text(x, y, f"{v:.0f}" if v >= 10 else f"{v:.1f}", ha="center", va="center", fontsize=7,
                        color="white" if v > 33 else "black")
        ax.set_xticks(range(len(M)))
        ax.set_xticklabels(M)
        ax.set_yticks(range(len(J)))
        ax.set_yticklabels(J)
        if a == 0:
            ax.set_title(f"{w} window", fontsize=10)
        if a == 2:
            ax.set_xlabel("Missed snapshots (%)")
        if b == 0:
            ax.set_ylabel(label + "\n\nInterval jitter (%)")
fig.tight_layout()
cb = fig.colorbar(im, ax=axes, shrink=0.6, pad=0.02)
cb.set_label("95th-percentile relative error (%), scale capped at 60")
fig.savefig("sensitivity_heatmaps.pdf", bbox_inches="tight")
fig.savefig("sensitivity_heatmaps.png", dpi=150, bbox_inches="tight")
