"""
beam_warmup.py (fills the beam-model results file with promising designs for the warm start)

    python beam_warmup.py                     4 NSGA-II runs on the beam model (about 1-2 minutes)
    python beam_warmup.py --seeds 8 --n-gen 40

Run it after changing variable bounds or limits in config.py, before an Abaqus run. Each run
uses a different random seed. Half the runs search the buildable ranges directly
(RELATIVE_VARIABLES), which covers high spring counts evenly; the other half search the raw
grid. The beam model's stiffness is scaled by WARM_START["beam_scale"] so it aims at the
same stiffness window as Abaqus. Results go to evaluations_beam_<id>.jsonl, where the warm
start of `run.py nsga2 --simulation pipeline` picks them up.
"""
import argparse
import collections
import os

import console_log
from algorithms import best_known_designs, run_with_pymoo, scaled_beam_evaluator
from monitor_data import load_config

HERE = os.path.dirname(os.path.abspath(__file__))
RELATIVE = ["beam_thickness", "beam_arc_length", "connector_thickness"]


def main():
    console_log.install()     # every console line gets: [date time | +elapsed | +since last line]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=os.path.join(HERE, "config.py"))
    parser.add_argument("--seeds", type=int, default=4)
    parser.add_argument("--pop-size", type=int, default=40)
    parser.add_argument("--n-gen", type=int, default=30)
    args = parser.parse_args()

    for k in range(args.seeds):
        cfg = load_config(args.config)
        cfg.SEED = 100 + k
        cfg.NSGA2 = {"pop_size": args.pop_size, "n_gen": args.n_gen}
        cfg.MAX_NEW_EVALUATIONS = 10**6
        relative = k % 2 == 0
        cfg.RELATIVE_VARIABLES = RELATIVE if relative else []
        beam = scaled_beam_evaluator(cfg)
        run_with_pymoo(beam, cfg, lambda *a: None, "nsga2", warm_start=False)
        found = [beam.score(r) for r in beam.records.values() if beam.grid.is_on_grid(r["design"])]
        print(f"run {k + 1}/{args.seeds} ({'buildable ranges' if relative else 'raw grid'}, seed {cfg.SEED}): "
              f"{beam.n_new} new designs; file now has {sum(r['feasible'] for r in found)} feasible "
              f"of {sum(r['status'] == 'ok' for r in found)} simulated")

    # summary with the normal settings
    cfg = load_config(args.config)
    beam = scaled_beam_evaluator(cfg)
    found = [beam.score(r) for r in beam.records.values() if beam.grid.is_on_grid(r["design"])]
    feasible = [r for r in found if r["feasible"]]
    print(f"\nBeam-model file {os.path.basename(beam.results_file)} (stiffness scaled to Abaqus):")
    print(f"  {len(found)} designs on the current grid, {sum(r['status'] == 'ok' for r in found)} buildable, "
          f"{len(feasible)} feasible")
    by_n = collections.Counter(r["design"]["n_springs"] for r in feasible)
    print("  feasible designs by n_springs:", dict(sorted(by_n.items())))
    print("\n  First designs the warm start would use (best Pareto front first):")
    keys = [o["key"] for o in cfg.OBJECTIVES]
    best = best_known_designs(found, cfg.NSGA2["pop_size"])
    lookup = {beam.make_key(r["design"]): r for r in found}
    for design in best:
        r = lookup[beam.make_key(design)]
        m = r["metrics"]
        print("   ", ", ".join(f"{name}={design[name]}" for name in beam.grid.names), "|",
              ", ".join(f"{k}={m.get(k, float('nan')):.4g}" for k in keys),
              f"| F={m.get('actuator_force_N', 0):.1f} N, f1={m.get('f1_Hz', 0):.0f} Hz")


if __name__ == "__main__":
    main()
