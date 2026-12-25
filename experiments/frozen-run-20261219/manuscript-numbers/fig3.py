"""Figure 3: the tool as a fifth annotator on the five test papers with four annotators.

usage: python3 fig3.py <out dir> <w1_fifth_reader_rows.csv>
Each annotator in turn is the reference. Filled dot: the tool's recall against that annotator;
open dots: each other annotator's recall against the same reference. Pooled over the five papers.
Annotators are numbered in alphabetical order of their names (mapping kept out of the figure).
"""
import csv
import sys
from collections import defaultdict

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams["font.family"] = "Arial"
plt.rcParams["svg.fonttype"] = "none"

INK, MUTED, GRID = "#1F2933", "#52606D", "#E4E7EB"
TOOL, OTHER = "#2F6DB5", "#8792A2"

out, rows_path = sys.argv[1], sys.argv[2]
rows = list(csv.DictReader(open(rows_path, encoding="utf-8-sig")))
refs = sorted({r["reference"] for r in rows})
label = {name: f"Annotator {i + 1}" for i, name in enumerate(refs)}
agg = defaultdict(lambda: [0, 0])
for r in rows:
    agg[(r["cell"], r["reference"], r["extractor"])][0] += int(r["found"])
    agg[(r["cell"], r["reference"], r["extractor"])][1] += int(r["n"])

panels = [("S1-D2", "All estimates available to the tool"), ("S2-D2", "Main analyses available to the tool")]
fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.0), sharey=True)
for ax, (cell, title) in zip(axes, panels):
    ys = list(range(len(refs) + 1))[::-1]           # top row first; pooled row at the bottom
    for y, ref in zip(ys[:-1], refs):
        others = [agg[(cell, ref, e)] for e in refs if e != ref]
        for j, (k, n) in enumerate(others):
            ax.plot(100 * k / n, y + 0.06 + 0.1 * j, "o", ms=7, mfc="white", mec=OTHER, mew=1.5, zorder=3)
        k, n = agg[(cell, ref, "pipeline")]
        ax.plot(100 * k / n, y - 0.2, "o", ms=7, color=TOOL, mec="white", mew=1.0, zorder=4)
    # pooled row
    pt = [0, 0]
    po = [0, 0]
    for ref in refs:
        for e in refs + ["pipeline"]:
            if e == ref:
                continue
            k, n = agg[(cell, ref, e)]
            tgt = pt if e == "pipeline" else po
            tgt[0] += k
            tgt[1] += n
    y = ys[-1]
    ax.plot(100 * po[0] / po[1], y + 0.16, "o", ms=7, mfc="white", mec=OTHER, mew=1.5, zorder=3)
    ax.plot(100 * pt[0] / pt[1], y - 0.2, "o", ms=7, color=TOOL, mec="white", mew=1.0, zorder=4)
    ax.annotate(f"{100 * pt[0] / pt[1]:.1f}%", (100 * pt[0] / pt[1], y - 0.2), xytext=(9, 0), textcoords="offset points",
                ha="left", va="center", fontsize=7.5, color=INK)
    ax.annotate(f"{100 * po[0] / po[1]:.1f}%", (100 * po[0] / po[1], y + 0.16), xytext=(9, 0), textcoords="offset points",
                ha="left", va="center", fontsize=7.5, color=MUTED)
    ax.axhline(ys[-1] + 0.5, color=GRID, lw=0.8)
    ax.set_xlim(0, 103)
    ax.set_ylim(ys[-1] - 0.8, ys[0] + 0.6)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xticklabels(["0%", "25%", "50%", "75%", "100%"], fontsize=8, color=MUTED)
    ax.grid(axis="x", color=GRID, lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="y", length=0)
    ax.tick_params(axis="x", length=0)
    ax.set_title(title, fontsize=9, color=INK, loc="left")
    ax.set_xlabel("Recall against the reference annotator", fontsize=8, color=MUTED)
axes[0].set_yticks(list(range(len(refs) + 1))[::-1])
axes[0].set_yticklabels([f"{label[r]} as reference" for r in refs] + ["All, pooled"], fontsize=8, color=INK)
handles = [plt.Line2D([], [], marker="o", ls="", ms=7, color=TOOL, mec="white", label="Tool"),
           plt.Line2D([], [], marker="o", ls="", ms=7, mfc="white", mec=OTHER, mew=1.5, label="Each other annotator")]
fig.legend(handles=handles, loc="upper center", ncol=2, frameon=False, fontsize=8, bbox_to_anchor=(0.55, 1.02))
fig.tight_layout(rect=(0, 0, 1, 0.92))
fig.savefig(f"{out}/figure3_annotators.png", dpi=300, facecolor="white")
fig.savefig(f"{out}/figure3_annotators.svg", facecolor="white")
print({label[r]: r for r in refs})
