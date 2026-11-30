"""
algorithms.py (the optimization methods. They all score designs through the same)
Evaluator, so switching methods never changes how designs are scored here

  random   random designs from the grid (a baseline every other method should beat)
  nsga2    multi-objective genetic algorithm (pymoo). Finds the whole Pareto front
  ga       single-objective genetic algorithm (pymoo) on the weighted score J
  slsqp    gradient method (scipy). Moves the continuous variables smoothly while the
           whole-number variables (n_springs, n_beams) stay fixed

Every method returns (convergence, label):
  convergence  list of (x, y) points for the convergence plot
  label        "x-axis name|y-axis name"

"""
import itertools

import numpy as np

from scoring import BudgetReached, find_pareto


# Helpers
def best_weighted_score(ev):
    """Lowest weighted score J among the feasible designs so far (None if there are none)."""
    best = None
    for record in ev.records_this_run():
        if record["feasible"] and (best is None or record["J"] < best):
            best = record["J"]
    return best


def hypervolume(ev):
    """How much of the 'good' region the Pareto front covers (bigger is better).
    The reference corner is 'twice as bad as the current design' for objectives we
    minimize and 'zero' for objectives we maximize."""
    from pymoo.indicators.hv import HV
    feasible = [r for r in ev.records_this_run() if r["feasible"]]
    if not feasible:
        return 0.0
    front = find_pareto(feasible)
    F = np.array([r["F"] for r in front])
    corner = []
    for objective in ev.cfg.OBJECTIVES:
        corner.append(2.0 if objective["goal"] == "min" else 0.0)
    return float(HV(ref_point=np.array(corner))(F))


# Random search
def random_search(ev, cfg, log):
    rng = np.random.default_rng(cfg.SEED)
    n_total = cfg.RANDOM["n_samples"]
    convergence = []
    done = 0
    try:
        while done < n_total:
            batch = min(10, n_total - done)
            designs = [ev.space.to_design(rng.integers(ev.space.lower, ev.space.upper + 1)) for _ in range(batch)]
            ev.evaluate_many(designs, tag="random")
            done += batch
            best = best_weighted_score(ev)
            log(f"  random: {done}/{n_total} designs, best weighted score J = {best}")
            if getattr(ev, "after_generation", None):
                ev.after_generation()
            if best is not None:
                convergence.append((done, best))
    except BudgetReached as reason:
        log(f"  stopped early: {reason}")
    return convergence, "designs tried|best weighted score J"


# Warm start: the first generation of nsga2 / ga
def violation(record):
    """How far a design is from passing every constraint (0 = feasible)."""
    if record["status"] != "ok":
        return float("inf")
    return sum(max(0.0, g) for g in record["G"])


def best_known_designs(scored, n):
    """Up to n designs from scored records: feasible ones by non-dominated front (best front
    first), then infeasible ones from the closest to passing."""
    from pymoo.util.nds.non_dominated_sorting import NonDominatedSorting
    chosen, seen, seen_scores = [], set(), set()

    def add(record):
        key = json_key(record["design"])
        # Same objective values = same result. The beam model ignores connector_thickness, so
        # without this the list fills up with copies that differ only in that.
        score = tuple(round(f, 9) for f in record["F"])
        if key not in seen and score not in seen_scores and len(chosen) < n:
            seen.add(key)
            seen_scores.add(score)
            chosen.append(record["design"])

    feasible = [r for r in scored if r["feasible"]]
    if feasible:
        for front in NonDominatedSorting().do(np.array([r["F"] for r in feasible], dtype=float)):
            for i in front:
                add(feasible[i])
    near = sorted((r for r in scored if r["status"] == "ok" and not r["feasible"]), key=violation)
    for record in near:
        add(record)
    return chosen


def json_key(design):
    import json
    return json.dumps(design, sort_keys=True)


def scaled_beam_evaluator(cfg, log=lambda *args: None):
    """An Evaluator that runs the fast beam model but scores it with its stiffnesses scaled by
    WARM_START["beam_scale"] (to match Abaqus), so searching it aims at the same stiffness
    window the Abaqus run needs. The results file keeps the raw beam-model values."""
    from scoring import Evaluator
    from simulations import BeamSimulation
    scale = getattr(cfg, "WARM_START", {}).get("beam_scale", {})

    class ScaledBeamEvaluator(Evaluator):
        def score(self, record):
            if record["status"] == "ok" and scale:
                raw = dict(record["raw"])
                for key, factor in scale.items():
                    if raw.get(key) is not None:
                        raw[key] *= factor
                if raw.get("f1_Hz") is not None:            # f ~ sqrt(k)
                    raw["f1_Hz"] *= scale.get("k_axial", 1.0) ** 0.5
                record = dict(record, raw=raw)
            return super().score(record)

    simulation = BeamSimulation(cfg.FIXED)
    beam = ScaledBeamEvaluator(cfg, simulation, f"evaluations_beam_{simulation.settings_id}.jsonl", log=log)
    beam.set_reference(cfg.REFERENCE_DESIGN)
    return beam


def beam_model_records(cfg, log, n_wanted):
    """Designs scored with the fast beam model, stiffnesses scaled to match Abaqus. Runs a
    quick beam-model NSGA-II first if fewer than n_wanted feasible designs are known."""
    beam = scaled_beam_evaluator(cfg)

    def scored():
        # designs found before the grid changed (e.g. new variable bounds) are skipped
        return [beam.score(r) for r in beam.records.values() if beam.grid.is_on_grid(r["design"])]

    records = scored()
    if sum(r["feasible"] for r in records) < n_wanted:
        log("  warm start: running a quick beam-model NSGA-II to find promising designs...")
        run_with_pymoo(beam, cfg, lambda *args: None, "nsga2", warm_start=False)
        records = scored()
    return records


def warm_start_population(ev, cfg, n, log):
    """Positions (n rows) for the first generation, or None if warm start is off."""
    settings = getattr(cfg, "WARM_START", {})
    if not settings.get("enabled"):
        return None
    designs = []
    if settings.get("from_this_file", True):
        known = [ev.score(r) for r in ev.records.values()]
        designs = best_known_designs([r for r in known if ev.grid.is_on_grid(r["design"])], n)
        n_file = len(designs)
    else:
        n_file = 0
    n_beam = 0
    from simulations import BeamSimulation
    if settings.get("from_beam_model", True) and len(designs) < n \
            and not isinstance(ev.simulation, BeamSimulation):
        known = {json_key(d) for d in designs}
        extra = [d for d in best_known_designs(beam_model_records(cfg, log, n), 2 * n)
                 if json_key(d) not in known]
        n_beam = min(len(extra), n - len(designs))
        designs += extra[:n_beam]

    rng = np.random.default_rng(cfg.SEED)
    rows = [ev.space.to_positions(d) for d in designs]
    while len(rows) < n:
        rows.append(rng.integers(ev.space.lower, ev.space.upper + 1))
    log(f"  warm start: first generation = {n_file} designs from this results file, "
        f"{n_beam} from the beam model, {n - n_file - n_beam} random")
    return np.array(rows, dtype=int)


# Genetic algorithms with pymoo (NSGA-II and GA)
def run_with_pymoo(ev, cfg, log, method, warm_start=True):
    from pymoo.core.problem import Problem
    from pymoo.operators.crossover.sbx import SBX
    from pymoo.operators.mutation.pm import PM
    from pymoo.operators.repair.rounding import RoundingRepair
    from pymoo.operators.sampling.rnd import IntegerRandomSampling
    from pymoo.optimize import minimize

    single_objective = method == "ga"
    if single_objective:
        settings = cfg.GA
    else:
        settings = cfg.NSGA2
    convergence = []

    class FlexureProblem(Problem):
        """pymoo gives us a whole generation of designs at once (X has one row per design)."""

        def __init__(self):
            if single_objective:
                n_objectives = 1
            else:
                n_objectives = len(cfg.OBJECTIVES)
            super().__init__(n_var=len(ev.space.names), n_obj=n_objectives,
                             n_ieq_constr=len(cfg.CONSTRAINTS),
                             xl=ev.space.lower, xu=ev.space.upper, vtype=int)
            self.generation = 0

        def _evaluate(self, X, out, *args, **kwargs):
            F_rows = []
            G_rows = []
            ev.context = {"generation": self.generation + 1}   # saved with new records (dashboard)
            # the whole generation at once, so new designs can be simulated in parallel
            records = ev.evaluate_many([ev.space.to_design(positions) for positions in X], tag=method)
            for record in records:
                if single_objective:
                    F_rows.append([record["J"]])
                else:
                    F_rows.append(record["F"])
                G_rows.append(record["G"])
            out["F"] = np.array(F_rows, dtype=float)
            if cfg.CONSTRAINTS:
                out["G"] = np.array(G_rows, dtype=float)

            # one call = one generation, so this is a good place to record progress
            self.generation += 1
            if single_objective:
                progress = best_weighted_score(ev)
                name = "best J"
            else:
                progress = hypervolume(ev)
                name = "hypervolume"
            log(f"  {method}: generation {self.generation}, {name} = {progress}, "
                f"new simulations so far = {ev.n_new}")
            if getattr(ev, "after_generation", None):
                ev.after_generation()        # e.g. publish to the shared folder (run.py)
            if progress is not None:
                convergence.append((self.generation, progress))

    # The variables are whole-number grid positions. Crossover and mutation work with
    # decimals, so RoundingRepair rounds the children back onto the grid.
    operators = {
        "sampling": IntegerRandomSampling(),
        "crossover": SBX(prob=1.0, eta=3.0, vtype=float, repair=RoundingRepair()),
        "mutation": PM(prob=1.0, eta=3.0, vtype=float, repair=RoundingRepair()),
        "eliminate_duplicates": True,
    }
    if warm_start:
        initial = warm_start_population(ev, cfg, settings["pop_size"], log)
        if initial is not None:
            operators["sampling"] = initial     # pymoo accepts the first generation as an array
    if single_objective:
        from pymoo.algorithms.soo.nonconvex.ga import GA
        algorithm = GA(pop_size=settings["pop_size"], **operators)
        label = "generation|best weighted score J"
    else:
        from pymoo.algorithms.moo.nsga2 import NSGA2
        algorithm = NSGA2(pop_size=settings["pop_size"], **operators)
        label = "generation|hypervolume (higher is better)"

    try:
        minimize(FlexureProblem(), algorithm, ("n_gen", settings["n_gen"]), seed=cfg.SEED, verbose=False)
    except BudgetReached as reason:
        log(f"  stopped early: {reason}")
    finally:
        ev.context = {}
    return convergence, label


def run_nsga2(ev, cfg, log):
    return run_with_pymoo(ev, cfg, log, "nsga2")


def run_ga(ev, cfg, log):
    return run_with_pymoo(ev, cfg, log, "ga")


# SLSQP (gradient method)
class SlsqpProblem:
    """One SLSQP run.

    SLSQP moves the continuous variables (beam thickness, arc length, connector thickness)
    smoothly. The whole-number variables stay at the starting design's values.
    x is measured in grid steps from each variable's lower limit, so x = 2.5 means
    'low + 2.5 steps'. In-between values are rounded onto the grid at the end.

    limit is None in "weighted" mode (minimize J). In "epsilon" mode it is the most stress
    we allow, and SLSQP makes the target objective (S) as good as possible."""

    def __init__(self, ev, cfg, start_design, limit):
        self.ev = ev
        self.cfg = cfg
        self.settings = cfg.SLSQP
        self.grid = ev.grid
        self.start = dict(start_design)
        self.limit = limit
        self.gap = cfg.FIXED.get("gap_min_mm", 1.0)
        self.free = []           # index of every variable SLSQP is allowed to move
        for k, name in enumerate(self.grid.names):
            if name not in self.settings["fixed_integers"]:
                self.free.append(k)
        names = [objective["name"] for objective in cfg.OBJECTIVES]
        self.target = names.index(self.settings["eps_target"])
        self.limited_key = cfg.OBJECTIVES[names.index(self.settings["eps_limited"])]["key"]
        self.last_good = ev.evaluate(self.start, tag="slsqp")   # last design that simulated OK

    # moving between x and designs 
    def design_at(self, x):
        design = dict(self.start)
        for i, k in enumerate(self.free):
            v = self.grid.variables[k]
            design[v["name"]] = round(float(v["low"] + x[i] * v["step"]), 6)
        return design

    def start_point(self):
        x0 = []
        for k in self.free:
            v = self.grid.variables[k]
            steps = (self.start[v["name"]] - v["low"]) / v["step"]
            x0.append(min(max(steps, 0), self.grid.n_steps[k]))
        return np.array(x0, dtype=float)

    def bounds(self):
        return [(0, self.grid.n_steps[k]) for k in self.free]

    def simulate(self, x):
        record = self.ev.evaluate(self.design_at(x), tag="slsqp")
        if record["status"] == "ok":
            self.last_good = record
        return record

    # what SLSQP minimizes
    def score_of(self, record):
        if self.limit is None:
            return record["J"]
        return record["F"][self.target]

    def objective(self, x):
        record = self.simulate(x)
        if record["status"] == "ok":
            return self.score_of(record)
        # Cannot simulate this design. Use the last good value plus a penalty that grows
        # smoothly the more the geometry rules are broken (a sudden jump to 1e6 would
        # ruin the slope estimates).
        broken_by = 0.0
        for margin in record["geom"].values():
            broken_by += max(0.0, -margin)
        penalty = 10.0 * broken_by / self.gap
        if record["status"] == "failed":
            penalty += 1.0
        return self.score_of(self.last_good) + penalty

    # constraints (scipy wants every value >= 0 to pass) 
    def geometry_constraints(self, x):
        """Room left for each geometry rule. Fast: no simulation needed."""
        margins = self.cfg.geometry_check(self.design_at(x), self.cfg.FIXED)
        return np.array(list(margins.values())) / self.gap

    def simulation_constraints(self, x):
        record = self.simulate(x)
        if record["status"] != "ok":
            record = self.last_good
        values = [-g for g in record["G"]]
        if self.limit is not None:
            stress = record["metrics"][self.limited_key]
            values.append((self.limit - stress) / self.limit)
        return np.array(values)

    # slopes
    def slope(self, function, x, needs_simulation):
        """Finite-difference slope of function at x, one variable at a time.
        Steps up by one grid step if that design is inside the ranges (and, when it has to
        be simulated, can actually be simulated); otherwise steps down instead. Stepping
        into a design that cannot be built would give a meaningless slope."""
        x = np.array(x, dtype=float)
        value = np.atleast_1d(function(x))
        slopes = np.zeros((len(value), len(x)))
        step_size = self.settings["fd_steps"]
        for i in range(len(x)):
            for step in (step_size, -step_size):
                x_new = x.copy()
                x_new[i] += step
                if x_new[i] < -1e-9 or x_new[i] > self.grid.n_steps[self.free[i]] + 1e-9:
                    continue                          # outside the range
                if needs_simulation and self.simulate(x_new)["status"] != "ok":
                    continue                          # cannot be simulated
                slopes[:, i] = (np.atleast_1d(function(x_new)) - value) / step
                break
        return slopes

    def objective_slope(self, x):
        return self.slope(self.objective, x, True)[0]

    def constraints(self):
        result = [{"type": "ineq", "fun": self.geometry_constraints,
                   "jac": lambda x: self.slope(self.geometry_constraints, x, False)}]
        if self.cfg.CONSTRAINTS or self.limit is not None:
            result.append({"type": "ineq", "fun": self.simulation_constraints,
                           "jac": lambda x: self.slope(self.simulation_constraints, x, True)})
        return result


def passes(ev, record, limit, limited_key):
    """Feasible, and under the stress limit in epsilon mode."""
    if not record["feasible"]:
        return False
    if limit is None:
        return True
    return record["metrics"].get(limited_key, 1e99) <= limit


def how_bad(record, limit, limited_key):
    """How far a design is from passing (0 = passes)."""
    if record["status"] != "ok":
        return 1e9
    total = 0.0
    for g in record["G"]:
        total += max(0.0, g)
    if limit is not None:
        total += max(0.0, record["metrics"].get(limited_key, 1e99) / limit - 1)
    return total


def round_onto_grid(problem, design):
    """SLSQP ends on in-between values (e.g. 0.64 mm) that cannot be made.
    Try rounding every free variable down and up (all combinations) and keep the best design
    that passes. If none passes, walk one grid step at a time from the closest one
    (up to 4 times)."""
    ev, grid, limit, key = problem.ev, problem.grid, problem.limit, problem.limited_key
    choices = []
    for k in problem.free:
        v = grid.variables[k]
        exact = (design[v["name"]] - v["low"]) / v["step"]
        down = int(np.clip(np.floor(exact + 1e-9), 0, grid.n_steps[k]))
        up = int(np.clip(np.ceil(exact - 1e-9), 0, grid.n_steps[k]))
        choices.append(sorted({down, up}))

    candidates = []
    for combination in itertools.product(*choices):
        new_design = dict(design)
        for k, position in zip(problem.free, combination):
            new_design[grid.names[k]] = grid.value_at(k, position)
        candidates.append(ev.evaluate(new_design, tag="slsqp-final"))
    tried = set(ev.make_key(r["design"]) for r in candidates)

    for _ in range(4):
        if any(passes(ev, r, limit, key) for r in candidates):
            break
        closest = min(candidates, key=lambda r: how_bad(r, limit, key))
        neighbours = []
        for k in problem.free:
            position = grid.position_of(k, closest["design"][grid.names[k]])
            for step in (-1, 1):
                if 0 <= position + step <= grid.n_steps[k]:
                    new_design = dict(closest["design"])
                    new_design[grid.names[k]] = grid.value_at(k, position + step)
                    if ev.make_key(new_design) not in tried:
                        tried.add(ev.make_key(new_design))
                        neighbours.append(new_design)
        if not neighbours:
            break
        candidates += ev.evaluate_many(neighbours, tag="slsqp-final")

    good = [r for r in candidates if passes(ev, r, limit, key)]
    if not good:
        return min(candidates, key=lambda r: how_bad(r, limit, key))
    if limit is None:
        return min(good, key=lambda r: r["J"])
    return min(good, key=lambda r: r["F"][problem.target])


def starting_designs(ev, cfg):
    """The current design, then the best feasible designs found so far (by J)."""
    starts = [dict(cfg.REFERENCE_DESIGN)]
    good = []
    for record in ev.records.values():
        scored = ev.score(record)
        if scored["feasible"]:
            good.append(scored)
    good.sort(key=lambda r: r["J"])
    for record in good:
        if len(starts) >= cfg.SLSQP["n_starts"]:
            break
        if record["design"] not in starts:
            starts.append(dict(record["design"]))
    return starts


def run_slsqp(ev, cfg, log):
    from scipy.optimize import minimize

    settings = cfg.SLSQP
    starts = starting_designs(ev, cfg)
    if settings["mode"] == "weighted":
        jobs = [(start, None) for start in starts]
    else:
        jobs = [(starts[0], limit) for limit in settings["eps_values"]]

    convergence = []
    for number, (start, limit) in enumerate(jobs, start=1):
        try:
            problem = SlsqpProblem(ev, cfg, start, limit)
            result = minimize(problem.objective, problem.start_point(), jac=problem.objective_slope,
                              method="SLSQP", bounds=problem.bounds(),
                              constraints=problem.constraints(),
                              options={"maxiter": settings["maxiter"], "ftol": 1e-6})
            final = round_onto_grid(problem, problem.design_at(result.x))
            message = f"  slsqp run {number}/{len(jobs)}"
            if limit is not None:
                message += f" ({settings['eps_limited']} <= {limit})"
            message += f": {result.message}; rounded design feasible = {final['feasible']}"
            if limit is not None:
                message += f", limit met = {passes(ev, final, limit, problem.limited_key)}"
            message += f", J = {final['J']:.3f}"
            log(message)
        except BudgetReached as reason:
            log(f"  stopped early: {reason}")
            break
        except Exception as error:
            log(f"  slsqp run {number}/{len(jobs)} stopped: {error}")
        best = best_weighted_score(ev)
        if best is not None:
            convergence.append((len(ev.records_this_run()), best))
    return convergence, "designs tried|best weighted score J"


ALGORITHMS = {
    "random": random_search,
    "nsga2": run_nsga2,
    "ga": run_ga,
    "slsqp": run_slsqp,
}