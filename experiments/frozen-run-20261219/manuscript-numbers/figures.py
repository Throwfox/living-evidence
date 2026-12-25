"""Figure 1 (workflow) and Figure 2 (flow of the use case). Numbers for Figure 2 come from numbers.json."""
import json
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

plt.rcParams["font.family"] = "Arial"
plt.rcParams["svg.fonttype"] = "none"

OUT = sys.argv[1] if len(sys.argv) > 1 else "."
N = json.load(open(sys.argv[2] if len(sys.argv) > 2 else "numbers.json"))

INK = "#1F2933"
MUTED = "#52606D"
LINE = "#7B8794"
BLUE = "#2F6DB5"
BLUE_FILL = "#E6EEF8"
GREY_FILL = "#F0F2F4"
GREY = "#8792A2"
AMBER = "#C97B12"
AMBER_FILL = "#FBF1DF"
PHASE = "#243B53"


def box(ax, x, y, w, h, fill="white", edge=LINE, lw=0.9, ls="-", r=0.06):
    p = FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}", fc=fill, ec=edge, lw=lw, ls=ls, zorder=2)
    ax.add_patch(p)
    return p


def arrow(ax, p0, p1, color=LINE, lw=1.1, ls="-", style="-|>", conn=None, z=1):
    a = FancyArrowPatch(p0, p1, arrowstyle=style, mutation_scale=9, color=color, lw=lw, ls=ls, connectionstyle=conn or "arc3", zorder=z, shrinkA=0, shrinkB=0)
    ax.add_patch(a)


def chip(ax, x, y, kind):
    col = {"model": BLUE, "rule": GREY, "person": AMBER}[kind]
    if kind == "person":
        ax.add_patch(plt.Circle((x, y), 0.062, fc="white", ec=col, lw=1.4, zorder=4))
    elif kind == "rule":
        ax.add_patch(Rectangle((x - 0.058, y - 0.058), 0.116, 0.116, fc=col, ec=col, zorder=4))
    else:
        ax.add_patch(plt.Circle((x, y), 0.066, fc=col, ec=col, zorder=4))


def figure1():
    W, H = 10.0, 6.25
    fig, ax = plt.subplots(figsize=(7.2, 7.2 * H / W))
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")

    rows = [
        ("Find", 4.55, [
            ("1  Protocol", "Question, PICOS and\neligibility criteria", ["person"]),
            ("2  Search", "Query drafted by a model,\nfrozen by the researcher", ["model", "person"]),
            ("3  Screening", "Study-design filter, then two\nmodels and an adjudicator", ["rule", "model"]),
            ("4  Full text", "Citation verified; full text\nfrom open access or a PDF", ["rule"]),
        ]),
        ("Extract", 2.95, [
            ("5  Figures and tables", "Two models transcribe printed\nnumbers; matching values kept", ["model"]),
            ("6  Extraction", "Study summary, then two models\nper segment and an adjudicator", ["model"]),
            ("7  Source check", "Two models and an adjudicator\ncompare finding and source", ["model", "rule"]),
        ]),
        ("Synthesize", 1.35, [
            ("8  Coding", "Candidates from SNOMED CT,\nRxNorm, ATC; two models choose", ["rule", "model"]),
            ("9  Grouping", "Estimates classified, then grouped\ninto questions by fixed rules", ["model", "rule"]),
            ("10  Dashboard", "One estimate per study, each\nwith its source quote; review", ["person"]),
        ]),
    ]
    x0, x1 = 1.18, 9.42
    bh = 1.12
    centers = {}
    for label, y, steps in rows:
        ax.add_patch(FancyBboxPatch((0.12, y), 0.78, bh, boxstyle="round,pad=0,rounding_size=0.06", fc=PHASE, ec=PHASE, zorder=2))
        ax.text(0.51, y + bh / 2, label, color="white", fontsize=8.6, fontweight="bold", rotation=90, ha="center", va="center", zorder=3)
        k = len(steps)
        gap = 0.26
        bw = (x1 - x0 - gap * (k - 1)) / k
        for i, (title, desc, chips) in enumerate(steps):
            x = x0 + i * (bw + gap)
            fill = BLUE_FILL if "model" in chips else (AMBER_FILL if chips == ["person"] else GREY_FILL)
            box(ax, x, y, bw, bh, fill=fill, edge=LINE)
            ax.text(x + 0.12, y + bh - 0.2, title, fontsize=8.4, fontweight="bold", color=INK, ha="left", va="center", zorder=3)
            ax.text(x + 0.12, y + bh - 0.42, desc, fontsize=6.7, color=INK, ha="left", va="top", linespacing=1.3, zorder=3)
            for j, c in enumerate(chips):
                chip(ax, x + bw - 0.16 - j * 0.2, y + bh - 0.2, c)
            centers[title.split()[0]] = (x, y, bw)
            if i < k - 1:
                arrow(ax, (x + bw + 0.02, y + bh / 2), (x + bw + gap - 0.02, y + bh / 2))

    # row-to-row connectors: from the last box of a row down and round to the first box of the next
    for a, b in (("4", "5"), ("7", "8")):
        xa, ya, wa = centers[a]
        xb, yb, wb = centers[b]
        xm = xa + wa / 2
        ymid = ya - 0.24
        ax.plot([xm, xm, xb + wb / 2], [ya, ymid, ymid], color=LINE, lw=1.1, zorder=1, solid_capstyle="round")
        arrow(ax, (xb + wb / 2, ymid), (xb + wb / 2, yb + bh + 0.01))

    # living update: from the dashboard up the right margin to the search
    xd, yd, wd = centers["10"]
    xs, ys, ws = centers["2"]
    xr = 9.74
    ytop = 5.93
    ax.plot([xd + wd, xr, xr, xs + ws / 2], [yd + bh / 2, yd + bh / 2, ytop, ytop], color=BLUE, lw=1.2, ls=(0, (4, 2.4)), zorder=1)
    arrow(ax, (xs + ws / 2, ytop), (xs + ws / 2, ys + bh + 0.01), color=BLUE, lw=1.2)
    ax.text(xs + ws / 2 + 0.16, ytop + 0.12, "Living update: the search is repeated and only new records are processed", fontsize=6.9, color=BLUE, ha="left", va="center", style="italic")

    # project store
    box(ax, 0.12, 0.42, 9.3, 0.6, fill="white", edge=PHASE, lw=1.1)
    ax.text(0.3, 0.72, "Project store", fontsize=8.4, fontweight="bold", color=PHASE, ha="left", va="center", zorder=3)
    ax.text(1.72, 0.72, "records, full texts, findings with source quotes, codes, labels, model and prompt versions, reviewer decisions", fontsize=6.7, color=INK, ha="left", va="center", zorder=3)
    for key in ("1", "5", "8"):
        pass
    for xx in (2.2, 4.77, 7.6):
        arrow(ax, (xx, 1.33), (xx, 1.04), color=PHASE, lw=0.9, style="<|-|>")

    # legend
    ly = 0.17
    chip(ax, 0.3, ly, "model")
    ax.text(0.45, ly, "Language models", fontsize=6.9, color=MUTED, va="center")
    chip(ax, 2.2, ly, "rule")
    ax.text(2.35, ly, "Fixed rules, no model", fontsize=6.9, color=MUTED, va="center")
    chip(ax, 4.45, ly, "person")
    ax.text(4.6, ly, "Researcher decision", fontsize=6.9, color=MUTED, va="center")

    fig.subplots_adjust(0, 0, 1, 1)
    fig.savefig(f"{OUT}/figure1_workflow.png", dpi=300, facecolor="white")
    fig.savefig(f"{OUT}/figure1_workflow.svg", facecolor="white")
    plt.close(fig)


def fmt(n):
    return f"{n:,}"


def figure2():
    W, H = 10.0, 8.8
    fig, ax = plt.subplots(figsize=(7.2, 7.2 * H / W))
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")
    s = N["status"]
    flagged = s.get("mismatch", 0) + s.get("unsupported", 0)
    cx, cw = 3.55, 3.1
    bh = 0.78
    ys = [7.6, 6.42, 5.24, 4.06, 2.88, 1.7, 0.42]
    main = [
        ("Records identified in PubMed", "n = 375", False),
        ("Records screened by the tool", "n = 371", True),
        ("Studies included", f"n = {N['studies_in_store']}", False),
        ("Studies with full text", f"n = {N['studies_extracted']}", False),
        ("Findings extracted", f"n = {fmt(N['findings'])}", True),
        ("Findings confirmed by the source check", f"n = {fmt(s['verified'])}", True),
        ("Coding, grouping and dashboard", "n = XX questions", True),
    ]
    for i, ((t, n, ai), y) in enumerate(zip(main, ys)):
        pending = i == len(main) - 1
        box(ax, cx, y, cw, bh, fill=BLUE_FILL if ai else "white", edge=LINE, ls=(0, (4, 2.4)) if pending else "-")
        ax.text(cx + cw / 2, y + bh * 0.64, t, fontsize=7.9, color=INK, ha="center", va="center", zorder=3)
        ax.text(cx + cw / 2, y + bh * 0.28, n, fontsize=8.2, fontweight="bold", color=INK, ha="center", va="center", zorder=3)
        if i < len(main) - 1:
            arrow(ax, (cx + cw / 2, y - 0.01), (cx + cw / 2, ys[i + 1] + bh + 0.01))

    rx, rw = 7.15, 2.7
    side = [
        (0, "Duplicates removed", "n = 4"),
        (1, "Excluded by the tool", "n = 262"),
        (2, "Full text not obtained", f"n = {N['studies_no_fulltext']}"),
        (4, "Flagged and kept for review", f"n = {flagged} ({s.get('mismatch', 0)} mismatch, {s.get('unsupported', 0)} unsupported)"),
    ]
    for i, t, n in side:
        ym = (ys[i] + ys[i + 1] + bh) / 2
        hh = 0.62
        box(ax, rx, ym - hh / 2, rw, hh, fill="white", edge=LINE)
        ax.text(rx + rw / 2, ym + 0.12, t, fontsize=7.4, color=INK, ha="center", va="center", zorder=3)
        ax.text(rx + rw / 2, ym - 0.14, n, fontsize=7.4, color=INK, ha="center", va="center", zorder=3)
        arrow(ax, (cx + cw / 2, ym), (rx - 0.01, ym))

    lx, lw_ = 0.15, 2.75
    ev = [
        (1, 1, "Screening", "All 371 records screened\nby two reviewers"),
        (3, 5, "Extraction and source check", "25 papers recorded by trained\nannotators: 5 for development,\n20 for testing"),
        (6, 6, "Coding and grouping", "Samples rated by\ntwo reviewers"),
    ]
    for i0, i1, t, d in ev:
        ytop = ys[i0] + bh
        ybot = ys[i1]
        ym = (ytop + ybot) / 2
        nl = d.count("\n") + 1
        hh = 0.42 + 0.21 * nl
        box(ax, lx, ym - hh / 2, lw_, hh, fill=AMBER_FILL, edge=AMBER, lw=0.9)
        ax.text(lx + 0.14, ym + hh / 2 - 0.2, t, fontsize=7.5, fontweight="bold", color=INK, ha="left", va="center", zorder=3)
        ax.text(lx + 0.14, ym + hh / 2 - 0.36, d, fontsize=7.0, color=INK, ha="left", va="top", linespacing=1.3, zorder=3)
        # bracket to the steps it evaluates
        bxr = cx - 0.2
        ax.plot([bxr, bxr - 0.12, bxr - 0.12, bxr], [ytop - 0.08, ytop - 0.08, ybot + 0.08, ybot + 0.08], color=AMBER, lw=1.0, zorder=1)
        ax.plot([lx + lw_, bxr - 0.12], [ym, ym], color=AMBER, lw=1.0, zorder=1)

    ax.text(lx, 8.6, "Human reference standard", fontsize=7.6, color=AMBER, fontweight="bold", ha="left", va="center")
    ax.text(cx + cw / 2, 8.6, "Tool", fontsize=7.6, color=PHASE, fontweight="bold", ha="center", va="center")
    ax.text(rx + rw / 2, 8.6, "Not carried forward", fontsize=7.6, color=MUTED, fontweight="bold", ha="center", va="center")
    # legend
    ax.add_patch(Rectangle((cx, 0.08), 0.2, 0.14, fc=BLUE_FILL, ec=LINE, lw=0.7))
    ax.text(cx + 0.28, 0.15, "Step decided by language models", fontsize=6.8, color=MUTED, va="center")

    fig.subplots_adjust(0, 0, 1, 1)
    fig.savefig(f"{OUT}/figure2_flow.png", dpi=300, facecolor="white")
    fig.savefig(f"{OUT}/figure2_flow.svg", facecolor="white")
    plt.close(fig)


figure1()
figure2()
print("ok")
