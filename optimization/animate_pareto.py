"""
animate_pareto.py (replays how the Pareto front developed, as a GIF or MP4 for slides)

    python animate_pareto.py                                   newest results file, stress vs S
    python animate_pareto.py --x cut_length_mm --y S --out front.mp4
    python animate_pareto.py --file evaluations_pipeline_ab12cd34.jsonl --run 20261130_101500
    python animate_pareto.py --list-axes                       show the names you can use

Axes are result names (sigma_max_MPa, S, cut_length_mm, k_axial, f1_Hz, ...) or design
variables (n_springs, beam_thickness, ...). Whether lower or higher is better comes from
config.py for objectives; set it yourself with --x-goal / --y-goal for anything else.

Frames: one per generation for NSGA-II / GA runs (--by generation, the default when the file
has generations), otherwise one per --step designs (--by evaluation).
Uses the newest Abaqus pipeline results file by default and leaves out designs outside the
current VARIABLES bounds (--include-outside keeps them).
GIF needs nothing extra. MP4 needs ffmpeg on the PATH.
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.animation import FFMpegWriter, FuncAnimation, PillowWriter

from monitor_data import front_2d, load_config, load_rows, pareto_mask, results_files

HERE = os.path.dirname(os.path.abspath(__file__))


def axis_value(row, name):
    if name in row["design"]:
        return row["design"][name]
    if name == "index":
        return row["index"]
    return row["metrics"].get(name)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", default=None, help="results file (default: newest evaluations_*.jsonl)")
    parser.add_argument("--dir", default=HERE)
    parser.add_argument("--config", default=os.path.join(HERE, "config.py"))
    parser.add_argument("--x", default=None, help="x axis (default: first objective)")
    parser.add_argument("--y", default=None, help="y axis (default: second objective)")
    parser.add_argument("--x-goal", choices=["min", "max"], default=None)
    parser.add_argument("--y-goal", choices=["min", "max"], default=None)
    parser.add_argument("--run", default=None, help="only this run_id (see the dashboard's Run menu)")
    parser.add_argument("--tag", default=None, help="only designs from this method (nsga2, ga, random, ...)")
    parser.add_argument("--by", choices=["generation", "evaluation"], default=None)
    parser.add_argument("--step", type=int, default=24, help="designs per frame with --by evaluation")
    parser.add_argument("--all-front", action="store_true",
                        help="draw the front of all simulated designs, not only feasible ones")
    parser.add_argument("--hide-infeasible", action="store_true")
    parser.add_argument("--include-outside", action="store_true",
                        help="also show designs outside the current VARIABLES bounds")
    parser.add_argument("--fps", type=float, default=3)
    parser.add_argument("--hold", type=int, default=6, help="extra frames showing the final front")
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--out", default="pareto_animation.gif")
    parser.add_argument("--list-axes", action="store_true")
    args = parser.parse_args()

    cfg = load_config(args.config)
    path = args.file or (results_files(args.dir, include_beam=False) or [None])[0]   # Abaqus first
    if not path:
        raise SystemExit(f"No evaluations_*.jsonl found in {args.dir}")
    if not os.path.isabs(path) and not os.path.exists(path):
        path = os.path.join(args.dir, path)
    rows, info = load_rows(cfg, path)

    if args.list_axes:
        keys = sorted({k for r in rows for k in r["metrics"]})
        print("results:", ", ".join(keys))
        print("design variables:", ", ".join(v["name"] for v in cfg.VARIABLES))
        return

    goals = {o["key"]: o["goal"] for o in cfg.OBJECTIVES}
    x = args.x or cfg.OBJECTIVES[0]["key"]
    y = args.y or cfg.OBJECTIVES[min(1, len(cfg.OBJECTIVES) - 1)]["key"]
    x_goal = args.x_goal or goals.get(x, "min")
    y_goal = args.y_goal or goals.get(y, "min")

    rows = [r for r in rows if (args.run is None or r["run_id"] == args.run)
            and (args.tag is None or r["tag"] == args.tag or r["is_reference"])
            and (args.include_outside or r["on_grid"] or r["is_reference"])]
    if not rows:
        raise SystemExit("No designs match --run / --tag.")
    reference = next((r for r in rows if r["is_reference"] and r["status"] == "ok"), None)

    # frame ends (number of designs shown in each frame)
    by = args.by or ("generation" if any(r["generation"] is not None for r in rows) else "evaluation")
    if by == "generation":
        ends = [i + 1 for i in range(len(rows))
                if i + 1 == len(rows) or (rows[i + 1]["generation"], rows[i + 1]["run_id"]) != (rows[i]["generation"], rows[i]["run_id"])]
    else:
        ends = list(range(args.step, len(rows), args.step)) + [len(rows)]
    ends = ends + [len(rows)] * args.hold

    def usable(r):
        return r["status"] == "ok" and axis_value(r, x) is not None and axis_value(r, y) is not None

    ok_all = [r for r in rows if usable(r)]
    if not ok_all:
        raise SystemExit(f"No simulated designs have both {x} and {y}. Try --list-axes.")
    pad = lambda lo, hi: ((lo - 0.05 * (hi - lo or 1)), (hi + 0.05 * (hi - lo or 1)))
    xlim = pad(min(axis_value(r, x) for r in ok_all), max(axis_value(r, x) for r in ok_all))
    ylim = pad(min(axis_value(r, y) for r in ok_all), max(axis_value(r, y) for r in ok_all))
    max_gen = max([r["generation"] or 0 for r in rows] + [1])

    fig, ax = plt.subplots(figsize=(8, 6))
    total_feasible = sum(1 for r in rows if r["feasible"])
    # one fixed colour scale for the whole animation, so colours mean the same in every frame
    color_max = max_gen if by == "generation" else len(rows)
    colorbar = fig.colorbar(plt.cm.ScalarMappable(norm=plt.Normalize(0, color_max), cmap="viridis"), ax=ax)
    colorbar.set_label("generation" if by == "generation" else "evaluation #")

    def draw(k):
        ax.clear()
        shown = rows[:ends[k]]
        ok = [r for r in shown if usable(r)]
        feas = [r for r in ok if r["feasible"] and r["on_grid"]]
        infeas = [r for r in ok if not (r["feasible"] and r["on_grid"])]
        if infeas and not args.hide_infeasible:
            ax.scatter([axis_value(r, x) for r in infeas], [axis_value(r, y) for r in infeas],
                       s=14, c="#b8c0ca", alpha=0.6, label="infeasible", zorder=1)
        if feas:
            ax.scatter([axis_value(r, x) for r in feas], [axis_value(r, y) for r in feas], s=26,
                       c=[(r["generation"] or 0) if by == "generation" else r["index"] for r in feas],
                       cmap="viridis", vmin=0, vmax=color_max,
                       label="feasible", zorder=2)
            pool = [r for r in feas if r["F"] and None not in r["F"]]
            if pool:
                mask = pareto_mask([r["F"] for r in pool])
                full = [r for r, m in zip(pool, mask) if m]
                ax.scatter([axis_value(r, x) for r in full], [axis_value(r, y) for r in full], s=90,
                           facecolors="none", edgecolors="#e4572e", linewidths=1.5,
                           label=f"Pareto set, all objectives ({len(full)})", zorder=3)
        front_pool = ok if args.all_front else feas
        if front_pool:
            xs = [axis_value(r, x) for r in front_pool]
            ys = [axis_value(r, y) for r in front_pool]
            idx = front_2d(xs, ys, x_goal, y_goal)
            ax.step([xs[i] for i in idx], [ys[i] for i in idx], where="post" if x_goal == "min" else "pre",
                    color="#e4572e", lw=2, label="2-D front", zorder=4)
        last = shown[-1]
        newest = [r for r in ok if (r["generation"], r["run_id"]) == (last["generation"], last["run_id"])] \
            if by == "generation" else ok[-args.step:]
        if newest and k < len(ends) - args.hold:
            ax.scatter([axis_value(r, x) for r in newest], [axis_value(r, y) for r in newest], s=60,
                       facecolors="none", edgecolors="#f2a541", linewidths=1.5, label="newest", zorder=5)
        if reference and usable(reference):
            ax.scatter([axis_value(reference, x)], [axis_value(reference, y)], marker="*", s=260,
                       c="#d62828", edgecolors="white", label="current design", zorder=6)
        ax.set_xlim(*xlim)
        ax.set_ylim(*ylim)
        ax.set_xlabel(f"{x} ({'lower' if x_goal == 'min' else 'higher'} is better)")
        ax.set_ylabel(f"{y} ({'lower' if y_goal == 'min' else 'higher'} is better)")
        stage = f"generation {last['generation']}" if by == "generation" and last["generation"] is not None \
            else f"{len(shown)} designs"
        ax.set_title(f"{stage}  ·  {len(shown)} designs, {len(feas)} feasible")
        ax.grid(alpha=0.3)
        ax.legend(loc="best", fontsize=8, framealpha=0.85)

    animation = FuncAnimation(fig, draw, frames=len(ends), interval=1000 / args.fps)
    if args.out.lower().endswith(".mp4"):
        writer = FFMpegWriter(fps=args.fps)
    else:
        writer = PillowWriter(fps=args.fps)
    animation.save(args.out, writer=writer, dpi=args.dpi)
    print(f"Saved {len(ends)} frames ({by}) to {os.path.abspath(args.out)} "
          f"from {os.path.basename(path)}: {len(rows)} designs, {total_feasible} feasible.")
    if not info["scaled"]:
        print("Note: the current design is not in this file, so the Pareto set uses raw values.")


if __name__ == "__main__":
    main()
