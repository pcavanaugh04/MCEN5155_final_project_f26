"""
scoring.py (turns simulation results into scores, and remembers every design)

  DesignGrid      converts between grid positions and real design values
  compute_scores  adds the derived results: S, actuator force, fatigue factor, frequency
  Evaluator       checks, simulates and scores designs, and saves every result to a file
                  so the same design is never simulated twice
  find_pareto     keeps the designs that no other design beats on every objective

Words used in this file:
  objective   a score to make small ("min") or large ("max")
  constraint  a pass / fail limit, e.g. "first natural frequency >= 1500 Hz"
  F           the objectives, flipped so that smaller is always better, and divided by the
              current design's values (so the current design scores 1 or -1)
  G           the constraints, written so that G <= 0 means "pass"
  J           the weighted score: the sum of weight x F (but smaller is better)
  feasible    the design was simulated and passes every constraint
"""
import json
import math
import os
import time

import numpy as np

BAD_SCORE = 1e6   # objective value given to designs that failed or can't be built here


class BudgetReached(Exception):
    """Raised when a run has done MAX_NEW_EVALUATIONS new simulations."""


class StopRun(BudgetReached):
    """Raised to end a run cleanly (results so far are saved) when continuing would only
    record failures: the Abaqus license stayed unavailable, or too many designs in a row
    failed. The algorithms handle it like BudgetReached. The design being simulated is not
    recorded, so it is simulated again next time."""


class DesignGrid:
    """Every variable can only take the values low, low + step, ..., high.
    The algorithms work with whole-number positions on this grid (0, 1, 2, ...),
    and this class turns positions into real design values and back."""

    def __init__(self, variables):
        self.variables = variables
        self.names = [v["name"] for v in variables]
        self.n_steps = []        # number of steps from low to high, for each variable
        self.is_integer = []     # True if the variable only takes whole numbers
        for v in variables:
            self.n_steps.append(int(round((v["high"] - v["low"]) / v["step"])))
            whole = float(v["low"]).is_integer() and float(v["step"]).is_integer()
            self.is_integer.append(whole)
        self.lower = np.zeros(len(variables), dtype=int)
        self.upper = np.array(self.n_steps, dtype=int)

    def value_at(self, k, position):
        """Real value of variable k at a grid position."""
        v = self.variables[k]
        value = v["low"] + position * v["step"]
        value = min(max(value, v["low"]), v["high"])   # stay inside the range
        if self.is_integer[k]:
            return int(round(value))
        return round(float(value), 6)

    def position_of(self, k, value):
        """Nearest grid position of a real value of variable k."""
        v = self.variables[k]
        return int(round((value - v["low"]) / v["step"]))

    def to_design(self, positions):
        """Grid positions -> design dictionary, e.g. {"n_springs": 12, ...}."""
        design = {}
        for k in range(len(self.names)):
            design[self.names[k]] = self.value_at(k, int(round(positions[k])))
        return design

    def to_positions(self, design):
        return np.array([self.position_of(k, design[name]) for k, name in enumerate(self.names)])

    def round_to_grid(self, design):
        return self.to_design(self.to_positions(design))

    def is_on_grid(self, design):
        """False for in-between values (from SLSQP) that cannot be made."""
        same = {name: design[name] for name in self.names}
        return self.round_to_grid(design) == same

    def count(self):
        total = 1
        for n in self.n_steps:
            total *= n + 1
        return total


def compute_scores(raw, design, fixed):
    """Add the derived results that the objectives and constraints use."""
    m = dict(raw)
    k_axial = m.get("k_axial")
    if not k_axial:
        return m

    # force the actuator needs to move the mirror the full stroke
    m["actuator_force_N"] = k_axial * fixed["stroke_um"] * 1e-6

    # stiffness score: sideways stiffness compared with axial stiffness (larger is better)
    if m.get("k_lateral"):
        m["S"] = m["k_lateral"] / k_axial

    # Goodman fatigue safety factor. The mirror moves from 0 to the full stroke, so the
    # mean stress and the alternating stress are both half the peak stress.
    stress = m.get("sigma_max_MPa")
    if stress:
        alternating = stress / 2
        mean = stress / 2
        m["fatigue_sf"] = 1 / (alternating / fixed["Se_MPa"] + mean / fixed["Sut_MPa"])

    # the Abaqus pipeline has no vibration analysis, so estimate the frequencies
    if "f1_Hz" not in m:
        estimate_frequencies(m, fixed)
    return m


def estimate_frequencies(m, fixed):
    """Estimate the lowest natural frequency with f = sqrt(k / m) / (2 pi) for each way the
    mirror can move (axial, sideways, tilt), and note whether the lowest one is axial."""
    mirror = fixed["m_payload_g"] / 1000
    spring_mass = m.get("spring_mass_kg", 0.0)
    frequencies = {}
    # the springs move too; about a third of their mass adds to the mirror (the rest is in the ring and the beams)
    frequencies["axial"] = math.sqrt(m["k_axial"] / (mirror + spring_mass / 3)) / (2 * math.pi)
    if m.get("k_lateral"):
        frequencies["sideways"] = math.sqrt(m["k_lateral"] / mirror) / (2 * math.pi)
    if m.get("k_tilt"):
        R = fixed["r_bore_mm"] / 1000
        inertia = mirror * R**2 / 4        # a disk tilting about a diameter
        frequencies["tilt"] = math.sqrt(m["k_tilt"] / inertia) / (2 * math.pi)
    lowest = min(frequencies, key=frequencies.get)
    m["f1_Hz"] = frequencies[lowest]
    m["first_mode_axial"] = 1 if lowest == "axial" else 0
    m["f1_estimated"] = True


class Evaluator:
    """Checks, simulates and scores designs.

    Every simulated design is saved as one line in the results file (JSON). When the
    program starts again, it reads that file, so old designs are not simulated again.
    Designs that "failed" are simulated again next time.

    Only the raw simulation results are saved. The scores are worked out again each time,
    so changing the mirror mass, actuator force, weights or limits in config.py does not
    need any new simulations."""

    def __init__(self, cfg, simulation, results_file, log=print):
        self.cfg = cfg
        self.simulation = simulation
        self.results_file = results_file
        self.log = log
        self.grid = DesignGrid(cfg.VARIABLES)
        # what the genetic algorithms search (the grid, or fractions of the buildable ranges)
        from search_space import make_search_space
        self.space = make_search_space(cfg, self.grid)
        self.records = {}          # every design we know about: key -> record
        self.keys_this_run = []    # designs looked at in this run, in order
        self.n_new = 0             # new simulations in this run
        self.scale = None          # the current design's objective values (set by set_reference)
        self.reference = None
        # Saved with every new record so the dashboard / animation can tell runs and
        # generations apart. The algorithms set context (e.g. {"generation": 3}).
        self.run_id = time.strftime("%Y%m%d_%H%M%S")
        self.context = {}
        self.failures_in_a_row = 0   # simulations that failed one after another (see evaluate)
        self.pool = None             # worker processes for PARALLEL_JOBS (made when first needed)
        self.load_old_results()

    def make_key(self, design):
        """Text that is the same for the same design (used to look designs up)."""
        return json.dumps({name: design[name] for name in self.grid.names}, sort_keys=True)

    def load_old_results(self):
        if not os.path.exists(self.results_file):
            return
        with open(self.results_file) as file:
            for line in file:
                if not line.strip():
                    continue
                record = json.loads(line)
                if record["status"] == "failed":
                    continue        # try failed designs again
                self.records[record["key"]] = record
        if self.records:
            self.log(f"Loaded {len(self.records)} earlier designs from {self.results_file} "
                     "(they will not be simulated again).")

    def save_record(self, record):
        with open(self.results_file, "a") as file:
            file.write(json.dumps(record, default=float) + "\n")

    # evaluate designs
    def evaluate(self, design, tag=""):
        """Score one design. Simulates it only if we have not seen it before."""
        key = self.make_key(design)
        if key not in self.records:
            if self.n_new >= self.cfg.MAX_NEW_EVALUATIONS:
                raise BudgetReached(f"reached MAX_NEW_EVALUATIONS = {self.cfg.MAX_NEW_EVALUATIONS}")
            self.n_new += 1
            self.add_record(self.simulate(design, key, tag))
        self.keys_this_run.append(key)
        return self.score(self.records[key])

    def count_failures(self, record):
        """Stop the run after MAX_FAILURES_IN_A_ROW simulations in a row failed. One failure
        is usually the design; many in a row usually means the tools are broken (Abaqus,
        VCAD, disk full, ...). Every failure gets the worst score, so carrying on would steer
        the algorithm away from good designs. Failed designs are simulated again next run."""
        if record["raw"].get("reused_from"):
            return                      # copied from an earlier simulation, not a new tool run
        if record["status"] == "ok":
            self.failures_in_a_row = 0
        elif record["status"] in ("failed", "mesh_failed"):
            self.failures_in_a_row += 1
        # invalid_geometry never reaches the tools, so it does not count either way
        limit = getattr(self.cfg, "MAX_FAILURES_IN_A_ROW", 0)
        if limit and self.failures_in_a_row >= limit:
            raise StopRun(f"{self.failures_in_a_row} simulations in a row failed (MAX_FAILURES_IN_A_ROW = "
                          f"{limit}). Last error: {str(record['raw'].get('error', ''))[:300]}. "
                          "Fix the problem and run the same command again to continue.")

    def evaluate_many(self, designs, tag=""):
        """Score several designs (e.g. one generation). With PARALLEL_JOBS > 1 and a simulation
        that supports it (the Abaqus pipeline), new designs are simulated several at a time in
        worker processes. Designs that share a simulation (e.g. the same spring with a different
        n_springs) are simulated once and the others reuse it. Same results as one at a time."""
        jobs = int(getattr(self.cfg, "PARALLEL_JOBS", 1) or 1)
        if jobs > 1 and hasattr(self.simulation, "make_pool"):
            self.simulate_new_in_parallel(designs, tag, jobs)
        return [self.evaluate(design, tag) for design in designs]   # everything is cached now

    def simulate_new_in_parallel(self, designs, tag, jobs):
        from concurrent.futures import FIRST_COMPLETED, wait
        # new designs, once each, in order
        todo, seen = [], set()
        for design in designs:
            key = self.make_key(design)
            if key not in self.records and key not in seen:
                seen.add(key)
                todo.append((key, design))
        room = self.cfg.MAX_NEW_EVALUATIONS - self.n_new
        todo = todo[:max(room, 0)]          # evaluate() raises BudgetReached for the rest
        # designs that can reuse another one's simulation wait for it (they cost nothing then)
        share = getattr(self.simulation, "share_key", lambda d: None)
        leaders, groups = [], set()
        for key, design in todo:
            group = share(design) or key
            if group not in groups:
                groups.add(group)
                leaders.append((key, design))
        if self.pool is None:
            self.pool = self.simulation.make_pool(jobs)
        running, stop = {}, None
        queue = list(leaders)
        while queue or running:
            while queue and len(running) < jobs and stop is None:
                key, design = queue.pop(0)
                self.n_new += 1                     # counted like evaluate() does (every new design)
                record = self.try_without_simulating(design, key, tag)
                if record is not None:              # geometry rejected or reused: no job needed
                    self.add_record(record)
                    continue
                running[self.simulation.submit(self.pool, design)] = (key, design, time.time())
            if not running:
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                key, design, start = running.pop(future)
                try:
                    raw = future.result()
                except StopRun as reason:           # no license: not recorded, stop after the rest
                    self.n_new -= 1
                    stop = stop or reason
                    continue
                except Exception as error:
                    raw = {"status": "failed", "error": f"{type(error).__name__}: {error}"}
                try:
                    self.add_record(self.make_record(design, key, tag, raw, self.margins(design), start))
                except StopRun as reason:           # too many failures in a row
                    stop = stop or reason
        if stop is not None:
            raise stop

    def add_record(self, record):
        self.records[record["key"]] = record
        self.save_record(record)
        self.keys_this_run.append(record["key"])   # also if the run stops before evaluate() sees it
        self.count_failures(record)

    def close(self):
        """Stop the worker processes (if any). Called at the end of a run."""
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)
            self.pool = None

    def margins(self, design):
        return self.cfg.geometry_check(design, self.cfg.FIXED)

    def try_without_simulating(self, design, key, tag):
        """A record for a design that needs no simulation: it breaks a geometry rule, or the
        simulation can reuse an earlier result (simulation.reuse). Otherwise None."""
        start = time.time()
        margins = self.margins(design)
        broken = [rule for rule in margins if margins[rule] < 0]
        if broken:
            messages = [f"{rule} short by {-margins[rule]:.3g} mm" for rule in broken]
            raw = {"status": "invalid_geometry", "error": "; ".join(messages)}
            return self.make_record(design, key, tag, raw, margins, start)
        reuse = getattr(self.simulation, "reuse", None)
        raw = reuse(design, list(self.records.values())) if reuse else None
        if raw is not None:
            return self.make_record(design, key, tag, raw, margins, start)
        return None

    def simulate(self, design, key, tag):
        """Geometry check first (fast). Only designs that can be built are simulated."""
        start = time.time()
        record = self.try_without_simulating(design, key, tag)
        if record is not None:
            return record
        try:
            raw = self.simulation.run(design)
        except StopRun:
            self.n_new -= 1            # not simulated after all; nothing is recorded
            raise
        except Exception as error:     # one bad design should never stop the whole run
            raw = {"status": "failed", "error": f"{type(error).__name__}: {error}"}
        return self.make_record(design, key, tag, raw, self.margins(design), start)

    def make_record(self, design, key, tag, raw, margins, start):
        status = raw.get("status", "ok")
        if status not in ("ok", "invalid_geometry"):
            self.log(f"  ! design {status}: {str(raw.get('error', ''))[:200]}")
        return {
            "key": key,
            "design": design,
            "status": status,
            "raw": raw,
            "geom": margins,
            "seconds": round(time.time() - start, 3),
            "tag": tag,
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "run_id": self.run_id,
            "context": dict(self.context),
        }


    def set_reference(self, design):
        """Simulate the current design and use its scores to scale all other scores."""
        record = self.evaluate(design, tag="reference")
        scale = []
        for objective in self.cfg.OBJECTIVES:
            value = None
            if record["status"] == "ok":
                value = record["metrics"].get(objective["key"])
            if value:
                scale.append(abs(value))
            else:
                scale.append(1.0)
        self.scale = np.array(scale)
        self.reference = record
        return self.score(record)

    def score(self, record):
        """Copy of the record with metrics, F, G, J and feasible added (see the top of the file)."""
        result = dict(record)
        if record["status"] == "ok":
            result["metrics"] = compute_scores(record["raw"], record["design"], self.cfg.FIXED)
        else:
            result["metrics"] = dict(record["raw"])
        if self.scale is None:          # the current design has not been scored yet
            return result

        if record["status"] == "ok":
            result["F"] = self.objective_values(result["metrics"])
            result["G"] = self.constraint_values(result["metrics"])
            result["J"] = self.weighted_score(result["F"])
        else:
            result["F"], result["G"], result["J"] = self.bad_scores(record)

        passes_all = True
        for g in result["G"]:
            if g > 0:
                passes_all = False
        result["feasible"] = record["status"] == "ok" and passes_all
        return result

    def objective_values(self, metrics):
        F = []
        for objective, scale in zip(self.cfg.OBJECTIVES, self.scale):
            value = metrics.get(objective["key"])
            if value is None:
                F.append(BAD_SCORE)
            elif objective["goal"] == "min":
                F.append(value / scale)
            else:
                F.append(-value / scale)      # maximizing x is the same as minimizing -x
        return F

    def constraint_values(self, metrics):
        """G <= 0 means pass. G is scaled by the limit, so G = 0.1 means 10 % over."""
        G = []
        for constraint in self.cfg.CONSTRAINTS:
            value = metrics.get(constraint["key"])
            if value is None:
                G.append(1.0)                 # missing result counts as a fail
            elif "max" in constraint:
                limit = constraint["max"]
                G.append(value / limit - 1 if limit != 0 else value - limit)
            else:
                limit = constraint["min"]
                G.append(1 - value / limit if limit != 0 else limit - value)
        return G

    def weighted_score(self, F):
        total = 0.0
        for objective, f in zip(self.cfg.OBJECTIVES, F):
            total += objective.get("weight", 1.0) * f
        return total

    def bad_scores(self, record):
        """Scores for a design that failed or cannot be built. The constraint values get
        worse the more the geometry rules are broken, so the genetic algorithms move back
        toward designs that can be built."""
        broken_by = 0.0
        for margin in record.get("geom", {}).values():
            broken_by += max(0.0, -margin)
        gap = self.cfg.FIXED.get("gap_min_mm", 1.0)
        F = [BAD_SCORE] * len(self.cfg.OBJECTIVES)
        G = [1.0 + broken_by / gap] * len(self.cfg.CONSTRAINTS)
        return F, G, BAD_SCORE

    def records_this_run(self):
        """Scored records of every design looked at in this run (each design once)."""
        seen = set()
        result = []
        for key in self.keys_this_run:
            if key not in seen:
                seen.add(key)
                result.append(self.score(self.records[key]))
        return result


def find_pareto(records):
    """Keep the designs that no other design beats on every objective (the Pareto front).
    Design b beats design a if b is at least as good on every objective and better on one."""
    pareto = []
    for a in records:
        beaten = False
        for b in records:
            if b is a:
                continue
            at_least_as_good = all(fb <= fa for fa, fb in zip(a["F"], b["F"]))
            better_somewhere = any(fb < fa for fa, fb in zip(a["F"], b["F"]))
            if at_least_as_good and better_somewhere:
                beaten = True
                break
        if not beaten:
            pareto.append(a)
    return pareto
