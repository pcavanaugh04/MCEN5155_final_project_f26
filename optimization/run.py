"""
run.py (start here)

    python run.py check     score the current design once and print every result
    python run.py nsga2     multi-objective search (Pareto front)
    python run.py ga        single-objective search on the weighted score
    python run.py random    random designs
    python run.py slsqp     gradient-based search on the continuous variables


Every simulated design is saved in evaluations_<simulation>_<settings id>.jsonl.
Running again (or running another method) reuses those results instead of simulating again.
"""
import argparse
import importlib.util
import os
import time

import console_log
from algorithms import ALGORITHMS
from results import save_results
from keep_awake import KeepAwake
from publish import Publisher
from scoring import DesignGrid, Evaluator, StopRun
from simulations import make_simulation


def load_config(path):
    """Load a settings file (normally config.py) as a Python module."""
    spec = importlib.util.spec_from_file_location("config", path)
    cfg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cfg)
    return cfg


def check_config(cfg):
    """Catch common mistakes in config.py before running anything. Returns True if OK."""
    grid = DesignGrid(cfg.VARIABLES)
    ok = True
    missing = [name for name in grid.names if name not in cfg.REFERENCE_DESIGN]
    if missing:
        print(f"ERROR: REFERENCE_DESIGN is missing {missing}")
        return False
    if not grid.is_on_grid(cfg.REFERENCE_DESIGN):
        print("WARNING: REFERENCE_DESIGN is not on the variable grid; the nearest grid design is",
              grid.round_to_grid(cfg.REFERENCE_DESIGN))
    for objective in cfg.OBJECTIVES:
        if objective["goal"] not in ("min", "max"):
            print(f"ERROR: objective {objective['name']}: goal must be 'min' or 'max'")
            ok = False
    for constraint in cfg.CONSTRAINTS:
        if ("max" in constraint) == ("min" in constraint):
            print(f"ERROR: constraint {constraint['key']} needs either max= or min= (not both)")
            ok = False
    print(f"Design space: {len(grid.names)} variables, {grid.count():,} possible designs on the grid.")
    return ok


def planned_designs(method, cfg):
    """Rough number of designs a method will try (used for the time estimate)."""
    if method == "nsga2":
        return cfg.NSGA2["pop_size"] * cfg.NSGA2["n_gen"]
    if method == "ga":
        return cfg.GA["pop_size"] * cfg.GA["n_gen"]
    if method == "random":
        return cfg.RANDOM["n_samples"]
    if method == "slsqp":
        n_free = len(cfg.VARIABLES) - len(cfg.SLSQP["fixed_integers"])
        if cfg.SLSQP["mode"] == "weighted":
            n_runs = cfg.SLSQP["n_starts"]
        else:
            n_runs = len(cfg.SLSQP["eps_values"])
        return n_runs * cfg.SLSQP["maxiter"] * (n_free + 1)
    return 1


def print_design(cfg, record):
    """Print a design's objectives and PASS/FAIL for each constraint."""
    m = record["metrics"]
    for objective in cfg.OBJECTIVES:
        value = m.get(objective["key"])
        print(f"  objective  {objective['name']:>8s} ({objective['goal']}): "
              + (f"{value:.4g}" if isinstance(value, float) else str(value)))
    for constraint, g in zip(cfg.CONSTRAINTS, record["G"]):
        value = m.get(constraint["key"])
        value = f"{value:.4g}" if isinstance(value, float) else str(value)
        if "max" in constraint:
            limit = f"<= {constraint['max']}"
        else:
            limit = f">= {constraint['min']}"
        result = "PASS" if g <= 0 else "FAIL"
        print(f"  constraint {constraint['key']:>18s} = {value:>10s}  needs {limit:>9s}  "
              f"{result}   ({constraint.get('label', '')})")
    others = []
    for key in ["k_axial", "k_lateral", "k_tilt", "f1_estimated"]:
        if key in m:
            others.append(f"{key}={m[key]:.4g}" if isinstance(m[key], float) else f"{key}={m[key]}")
    print("  other results: " + ", ".join(others))


def main():
    console_log.install()     # every console line gets: [date time | +elapsed | +since last line]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("method", choices=["check"] + list(ALGORITHMS))
    parser.add_argument("--config", default="config.py")
    parser.add_argument("--simulation", default=None)
    parser.add_argument("--name", default=None)
    args = parser.parse_args()

    cfg = load_config(args.config)
    if not check_config(cfg):
        return
    simulation_name = args.simulation or cfg.SIMULATION
    config_folder = os.path.dirname(os.path.abspath(args.config))
    simulation = make_simulation(cfg, simulation_name, config_folder)

    # one results file per simulation AND per simulation settings, so the beam model and
    # Abaqus results never mix, and new mesh settings start a fresh file
    results_file = f"evaluations_{simulation_name}_{simulation.settings_id}.jsonl"
    ev = Evaluator(cfg, simulation, results_file)

    print(f"Simulation: {simulation_name}. Scoring the current design...")
    try:
        reference = ev.set_reference(cfg.REFERENCE_DESIGN)
    except StopRun as reason:
        print(f"Stopped before starting: {reason}")
        return
    print(f"  status: {reference['status']}  ({reference['seconds']} s)")
    if reference["status"] != "ok":
        print(f"  error: {reference['metrics'].get('error')}")
        print("WARNING: the current design could not be simulated, so the scores cannot be compared "
              "with it (they are not scaled). Fix this first, or change REFERENCE_DESIGN in config.py.")
        if args.method != "check":
            return
    else:
        print_design(cfg, reference)

    if args.method == "check":
        if reference["status"] == "ok":
            print("\nThe loop works for this simulation. Try: python run.py nsga2")
        return

    # rough time estimate
    n_planned = planned_designs(args.method, cfg)
    seconds = max(reference["seconds"], 0.01)
    print(f"\nPlanned: about {n_planned} designs. At {seconds:.2f} s each, at most about "
          f"{n_planned * seconds / 60:.1f} minutes (designs simulated before are free).")

    if args.name:
        folder = os.path.join("results", args.name)
    else:
        folder = os.path.join("results", f"{args.method}_{simulation_name}_{time.strftime('%Y%m%d_%H%M%S')}")

    start = time.time()
    convergence, label = [], ""
    # shared team dashboard: publish after every generation (in the background) and at the end
    publisher = Publisher(cfg, args.config, results_file)
    if publisher.enabled:
        print(f"Publishing the dashboard to {publisher.folder} after every generation.")
        ev.after_generation = publisher.publish_in_background
    awake = getattr(cfg, "KEEP_AWAKE", {"enabled": True, "display": True})
    try:
        if awake.get("enabled", True):
            with KeepAwake(display=awake.get("display", True)):
                convergence, label = ALGORITHMS[args.method](ev, cfg, print)
        else:
            convergence, label = ALGORITHMS[args.method](ev, cfg, print)
    except KeyboardInterrupt:
        print("\nStopped by the user. Saving what was found so far "
              "(run the same command again to continue).")
    except ImportError as error:
        print(f"\nA package is missing: {error}. Install it, e.g.: pipenv install pymoo")
        return
    finally:
        ev.close()                # stop the PARALLEL_JOBS worker processes, if any
    print(f"\nRun time: {(time.time() - start) / 60:.1f} minutes")
    save_results(ev, folder, convergence, label, f"{args.method} with the {simulation_name} simulation")
    publisher.finish()


if __name__ == "__main__":
    main()