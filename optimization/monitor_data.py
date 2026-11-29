"""
monitor_data.py (reads an evaluations_*.jsonl file and scores every design in it)

Used by dashboard.py (live view in the browser) and animate_pareto.py (animation for slides).
It scores the records exactly the way the optimizer does (scoring.Evaluator), so the
dashboard always agrees with run.py, and it never simulates anything.

Each row returned by load_rows() is one line of the results file, in the order the designs
were simulated:
  index        0, 1, 2, ... (order of simulation)
  design       the 5 design variables
  status       ok / invalid_geometry / mesh_failed / failed
  tag          the method that asked for it (reference, nsga2, ga, random, slsqp, ...)
  run_id       which run.py call simulated it (older files: "earlier")
  generation   NSGA-II / GA generation (None for other methods or older files)
  metrics      every numeric result (stress, S, cut length, k_axial, f1_Hz, ...)
  F            objectives flipped so smaller is better (None unless status is ok)
  G            constraints, G <= 0 means pass
  feasible     simulated OK and passes every constraint
"""
import glob
import json
import math
import os

import numpy as np

from scoring import Evaluator


def load_config(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("config", path)
    cfg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cfg)
    return cfg


def is_beam_file(path):
    return os.path.basename(path).startswith("evaluations_beam_")


def results_files(folder, include_beam=True):
    """evaluations_*.jsonl files in a folder: Abaqus pipeline files first (newest first), then
    beam-model files. The beam files are rewritten by the warm start and beam_warmup.py, so
    "newest" alone would often pick one. With include_beam=False they are left out, unless
    there are no other files."""
    files = sorted(glob.glob(os.path.join(folder, "evaluations_*.jsonl")), key=os.path.getmtime, reverse=True)
    pipeline = [f for f in files if not is_beam_file(f)]
    beam = [f for f in files if is_beam_file(f)]
    if not include_beam and pipeline:
        return pipeline
    return pipeline + beam


def _clean(value):
    """JSON-safe number (or None)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float, np.integer, np.floating)):
        value = float(value)
        return value if math.isfinite(value) else None
    return None


def load_rows(cfg, results_file):
    """Score every line of results_file. Returns (rows, info)."""
    ev = Evaluator(cfg, simulation=None, results_file=results_file, log=lambda *args: None)
    reference_key = ev.make_key(cfg.REFERENCE_DESIGN)
    if reference_key in ev.records and ev.records[reference_key]["status"] == "ok":
        ev.set_reference(cfg.REFERENCE_DESIGN)      # found in the file, so nothing is simulated
        scaled = True
    else:
        ev.scale = np.ones(len(cfg.OBJECTIVES))      # no reference yet: raw values
        scaled = False

    rows = []
    with open(results_file) as file:
        for line in file:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue                                # line still being written
            scored = ev.score(record)
            ok = record["status"] == "ok"
            metrics = {}
            for key, value in scored.get("metrics", {}).items():
                number = _clean(value)
                if number is not None:
                    metrics[key] = number
            context = record.get("context") or {}
            rows.append({
                "index": len(rows),
                "key": record["key"],
                "design": record["design"],
                "status": record["status"],
                "error": str(record.get("raw", {}).get("error", ""))[:300],
                "tag": record.get("tag", ""),
                "time": record.get("time", ""),
                "seconds": record.get("seconds"),
                "run_id": record.get("run_id", "earlier"),
                "generation": context.get("generation"),
                "metrics": metrics,
                "F": [_clean(f) for f in scored["F"]] if ok else None,
                "G": [_clean(g) for g in scored["G"]],
                "feasible": bool(scored["feasible"]),
                "on_grid": ev.grid.is_on_grid(record["design"]),
                "is_reference": record["key"] == reference_key,
            })
    info = {"scaled": scaled, "file": os.path.basename(results_file),
            "reference_design": cfg.REFERENCE_DESIGN}
    return rows, info


def config_meta(cfg):
    """What the dashboard needs to know about the settings (labels, goals, limits)."""
    return {
        "variables": [{"name": v["name"], "label": v.get("label", v["name"])} for v in cfg.VARIABLES],
        "objectives": [{"name": o["name"], "key": o["key"], "goal": o["goal"],
                        "label": o.get("label", o["name"])} for o in cfg.OBJECTIVES],
        "constraints": [{"key": c["key"], "label": c.get("label", c["key"]),
                         "max": c.get("max"), "min": c.get("min")} for c in cfg.CONSTRAINTS],
    }


# Pareto helpers (the dashboard has the same logic in JavaScript)
def pareto_mask(points):
    """points: (n, m) array, smaller is better in every column. True = not dominated."""
    points = np.asarray(points, dtype=float)
    n = len(points)
    keep = np.ones(n, dtype=bool)
    for i in range(n):
        if not keep[i]:
            continue
        at_least_as_good = np.all(points <= points[i], axis=1)
        better = np.any(points < points[i], axis=1)
        if np.any(at_least_as_good & better):
            keep[i] = False
    return keep


def front_2d(x, y, x_goal="min", y_goal="max"):
    """Indices of the 2-D non-dominated designs, sorted by x (for drawing the front line)."""
    sx = 1 if x_goal == "min" else -1
    sy = 1 if y_goal == "min" else -1
    points = np.column_stack([sx * np.asarray(x, float), sy * np.asarray(y, float)])
    if len(points) == 0:
        return []
    idx = np.nonzero(pareto_mask(points))[0]
    return sorted(idx, key=lambda i: x[i])
