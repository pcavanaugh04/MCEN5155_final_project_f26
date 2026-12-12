"""
results.py (saves the results of a run into a folder)

  summary.txt          counts, the current design, the best designs
  pareto_designs.csv   the Pareto designs (open in Excel)
  all_evaluations.csv  every design the run looked at, with status and error messages
  pareto_front.png     objective 1 vs objective 2, colored by objective 3
  convergence.png      progress of the run
"""
import csv
import os

import matplotlib
matplotlib.use("Agg")            # save plots to files without opening a window
import matplotlib.pyplot as plt

from scoring import find_pareto

# extra results to list in the CSV files (when they exist)
EXTRA_COLUMNS = ["k_axial", "k_lateral", "k_tilt", "actuator_force_N", "f1_Hz",
                 "first_mode_axial", "fatigue_sf", "f1_estimated", "mesh_nodes",
                 "mesh_size_mm", "dropped_element_fraction", "elapsed_s"]


def save_results(ev, folder, convergence, convergence_label, title, log=print):
    os.makedirs(folder, exist_ok=True)
    records = ev.records_this_run()

    # feasible designs that can actually be made (SLSQP also visits in-between values)
    feasible = []
    for record in records:
        if record["feasible"] and ev.grid.is_on_grid(record["design"]):
            feasible.append(record)
    pareto = find_pareto(feasible)
    pareto.sort(key=lambda r: r["J"])

    save_csv(ev, os.path.join(folder, "all_evaluations.csv"), records)
    save_csv(ev, os.path.join(folder, "pareto_designs.csv"), pareto)
    plot_pareto(ev, os.path.join(folder, "pareto_front.png"), feasible, pareto, title)
    plot_convergence(os.path.join(folder, "convergence.png"), convergence, convergence_label)
    summary = write_summary(ev, os.path.join(folder, "summary.txt"), records, feasible, pareto, title)
    log("\n" + summary)
    log(f"\nResults saved in {os.path.abspath(folder)}")


def number(value):
    """Shorten long decimals for the CSV files."""
    if isinstance(value, float):
        return float(f"{value:.6g}")
    return value


def save_csv(ev, path, records):
    objective_keys = [o["key"] for o in ev.cfg.OBJECTIVES]
    extra = [c for c in EXTRA_COLUMNS if c not in objective_keys]
    header = ev.grid.names + ["status", "feasible", "weighted_score_J"] + objective_keys + extra + ["seconds", "error"]
    with open(path, "w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        for record in records:
            m = record["metrics"]
            row = [record["design"][name] for name in ev.grid.names]
            row += [record["status"], record["feasible"], round(record["J"], 5)]
            row += [number(m.get(key)) for key in objective_keys + extra]
            row += [record.get("seconds"), m.get("error", "")]
            writer.writerow(row)


def plot_pareto(ev, path, feasible, pareto, title):
    objectives = ev.cfg.OBJECTIVES
    if len(objectives) < 2 or not feasible:
        return
    x_key = objectives[0]["key"]
    y_key = objectives[1]["key"]
    better = {"min": "lower is better", "max": "higher is better"}

    fig, ax = plt.subplots(figsize=(7.5, 5.2))
    ax.scatter([r["metrics"][x_key] for r in feasible], [r["metrics"][y_key] for r in feasible],
               s=12, color="0.8", label="other feasible designs", zorder=1)
    if len(objectives) >= 3:      # third objective shown as color
        c_key = objectives[2]["key"]
        points = ax.scatter([r["metrics"][x_key] for r in pareto], [r["metrics"][y_key] for r in pareto],
                            c=[r["metrics"][c_key] for r in pareto], cmap="viridis", s=45,
                            edgecolor="k", linewidth=0.4, label="Pareto designs", zorder=3)
        fig.colorbar(points, ax=ax, label=objectives[2]["label"])
    else:
        ax.scatter([r["metrics"][x_key] for r in pareto], [r["metrics"][y_key] for r in pareto],
                   s=45, color="tab:blue", edgecolor="k", label="Pareto designs", zorder=3)

    reference = ev.score(ev.reference)
    if reference["status"] == "ok":
        ax.scatter([reference["metrics"][x_key]], [reference["metrics"][y_key]], marker="*", s=260,
                   color="tab:red", edgecolor="k", zorder=5, label="current design")
    ax.set_xlabel(f"{objectives[0]['label']}  ({better[objectives[0]['goal']]})")
    ax.set_ylabel(f"{objectives[1]['label']}  ({better[objectives[1]['goal']]})")
    ax.set_title(title)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_convergence(path, convergence, label):
    if not convergence:
        return
    x_label, y_label = label.split("|")
    fig, ax = plt.subplots(figsize=(6.5, 3.8))
    ax.plot([p[0] for p in convergence], [p[1] for p in convergence], "o-", markersize=3)
    ax.set_xlabel(x_label)
    ax.set_ylabel(y_label)
    ax.set_title("Convergence")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def describe(ev, record):
    """One line with a design's objective values, e.g. 'stress=69.1, S=1.69, cut=717'."""
    parts = []
    for objective in ev.cfg.OBJECTIVES:
        value = record["metrics"].get(objective["key"])
        if isinstance(value, (int, float)):
            parts.append(f"{objective['name']}={value:.4g}")
        else:
            parts.append(f"{objective['name']}=n/a")
    return ", ".join(parts)


def design_text(design):
    return ", ".join(f"{name}={value}" for name, value in design.items())


def write_summary(ev, path, records, feasible, pareto, title):
    def count(status):
        return sum(1 for r in records if r["status"] == status)

    reference = ev.score(ev.reference)
    lines = [
        title,
        "=" * len(title),
        f"designs looked at in this run  : {len(records)}  (new simulations: {ev.n_new})",
        f"feasible (on the variable grid): {len(feasible)}",
        f"rejected by geometry check     : {count('invalid_geometry')}",
        f"mesh failures                  : {count('mesh_failed')}",
        f"simulation failures            : {count('failed')}",
        f"Pareto designs                 : {len(pareto)}",
        "",
        "Current design: " + design_text(reference["design"]),
        "   " + describe(ev, reference) + f"   feasible={reference['feasible']}",
    ]
    if pareto:
        best = pareto[0]
        lines += [
            "",
            "Best design by weighted score J (lower is better; weights from config.py):",
            "   " + design_text(best["design"]),
            "   " + describe(ev, best) + f"   J={best['J']:.3f} (current design J={reference['J']:.3f})",
        ]
        for k, objective in enumerate(ev.cfg.OBJECTIVES):
            best_here = min(pareto, key=lambda r: r["F"][k])
            lines.append(f"Best {objective['name']:>8s}: " + design_text(best_here["design"])
                         + "  ->  " + describe(ev, best_here))
    text = "\n".join(lines)
    with open(path, "w") as file:
        file.write(text + "\n")
    return text