# Flexure optimization

This folder finds good flexure designs automatically. Every method scores designs the same way:

```
optimization method (nsga2 / ga / random / slsqp)
  -> picks a design (n_springs, n_beams, beam_thickness, beam_arc_length, connector_thickness)
  -> geometry check: same rules as geometry_generator.py (milliseconds; impossible designs stop here)
  -> simulation: the fast beam model, or flexure_pipeline.py (VCAD -> mesh -> Abaqus)
  -> scores: stress, S, cut length, actuator force, fatigue factor, natural frequency
  -> back to the method
```

Every simulated design is saved in a file called `evaluations_<simulation>_<settings id>.jsonl`.
Because of that:
- the same design is never simulated twice,
- if a run stops, running the same command again continues where it stopped,
- a second method reuses the designs the first one already simulated.

Only the raw simulation results are saved. Scores are worked out again every time, so changing the
mirror mass, actuator force, weights or limits in `config.py` does not need any new simulations.

## Files

| File | What it does | Do you need to edit it? |
| --- | --- | --- |
| `config.py` | All settings: variables, objectives, weights, limits, fixed values | Yes, this is the main file to edit |
| `run.py` | Start here: `python run.py <method>` | No |
| `scoring.py` | Geometry check, scores, saving results, Pareto front | No |
| `simulations.py` | Runs the beam model or the team's Abaqus pipeline | Only to add new results (e.g. tilt) |
| `algorithms.py` | NSGA-II, GA, random search, SLSQP | Only to add a new method |
| `results.py` | CSV files, plots and the summary | No |
| `beam_model.py` | The fast beam finite element model | No |
| `check_one_spring.py` | Shows that "one spring x formula" matches the whole ring | No |
| `dashboard.py`, `dashboard.html` | Live Pareto-front viewer in the browser | No |
| `animate_pareto.py` | GIF / MP4 of how the front developed, for slides | No |
| `monitor_data.py` | Reads and scores a results file for the two above | No |
| `search_space.py` | Optional search in fractions of the buildable ranges (`RELATIVE_VARIABLES`) | No |
| `publish.py` | Copies the dashboard and results to a shared folder (PUBLISH) | No |
| `render_design.py` | VCAD pictures of designs (dashboard, Pareto contact sheet) | No |
| `beam_warmup.py` | Fills the beam-model file with promising designs for the warm start | No |
| `console_log.py`, `keep_awake.py` | Time stamps on console lines; no sleep during runs | No |

## Setup (once)

This folder goes inside the team repository, next to `flexure_pipeline.py`. Then, in the repository folder:

```
py -3.12 -m pipenv install
py -3.12 -m pipenv install pymoo scipy matplotlib
```

## How to run (from inside this folder)

```
py -3.12 -m pipenv run python run.py check                          # beam model: score the current design
py -3.12 -m pipenv run python run.py check --simulation pipeline    # one real VCAD + Abaqus run
py -3.12 -m pipenv run python run.py nsga2                          # search for the Pareto front
py -3.12 -m pipenv run python run.py ga                             # single objective (weighted score)
py -3.12 -m pipenv run python run.py random                         # random designs (baseline)
py -3.12 -m pipenv run python run.py slsqp                          # gradient method
```

Add `--simulation pipeline` to any command to use Abaqus instead of the beam model (or change
`SIMULATION` in `config.py`). Add `--name my_run` to choose the name of the results folder.

Each run saves a folder in `results/`:
- `summary.txt`: counts, the current design, the best designs
- `pareto_designs.csv`: the best trade-off designs (open in Excel)
- `all_evaluations.csv`: every design the run looked at, with errors
- `pareto_front.png`: stress vs S, colored by cut length; the current design is the red star
- `convergence.png`: how the run improved over time

## Finding feasible designs faster (warm start)

Only about 7 % of the design grid can be built, and the constraints leave a narrow window of
axial stiffness (with f1 >= 500 Hz, a 5 g mirror and a 12 N actuator: about 49 to 150 N/mm),
so a random first generation is almost all infeasible. `WARM_START` in `config.py` fills the
first generation of `nsga2` / `ga` with the best designs already known instead:

1. designs already simulated in this results file (feasible ones by Pareto rank, then the
   closest to feasible), then
2. designs found by the fast beam model, with its stiffness scaled up to match Abaqus
   (`beam_scale`). If there are not enough, a quick beam-model NSGA-II runs first (~20 s).

Any places left are random. In a test on a stand-in for Abaqus (the beam model with scaled
stiffness, 3 seeds), the warm start found about 6x more feasible designs by generation 5
(67 vs 11) and a slightly better final front. It works best after the beam model has been
tuned (`beam_scale`) against a few Abaqus results.

`RELATIVE_VARIABLES` (off by default) searches arc length, beam thickness and connector
thickness as fractions of their buildable ranges, so no design is rejected by the geometry
check. In the same test it did not help, because rejected designs cost no simulation time;
see the note in `config.py`.

## Speed

Where the time goes for one typical design (about 100k nodes, 0.1 mm quadratic mesh, ~80 s):
Abaqus about 75 % (most of it start-up and pre-processing; the equation solver is ~16 s),
VCAD meshing about 18 %, reading the results file about 6 %, Python under 1 %.

Two things make runs faster:

- **Reusing single springs.** The single-spring model meshes and solves one spring and multiplies
  its stiffness by `n_springs`, so the same spring with a different `n_springs` gives the same
  simulation. Such designs are not simulated again: their results are worked out from the earlier
  one (stiffness x n_springs ratio; stress and S unchanged; cut length and mass for the new design).
  This is exact (checked against 65 Abaqus results) and saved about 30 % of the simulations of the
  first long run. Reused designs show `reused_from` in the results file.
- **Several designs at once** (`PARALLEL_JOBS` in `config.py`, default 4). The new designs of a
  generation are simulated side by side in separate worker processes, each in its own folder.
  Results are identical to one at a time; only the order of the log lines changes. Each Abaqus job
  uses about 5 license tokens from the group's shared pool, so check what is free first:

  ```
  abaqus licensing lmstat -c 27000@128.138.222.38 -f standard
  ```

  `Users of standard: (Total of 72 licenses issued; Total of N licenses in use)` shows the tokens
  in use right now. Set `PARALLEL_JOBS = 1` to go back to one at a time.

## Long unattended runs

Three safeguards so a night of running is not lost (settings in `config.py`):

- **The computer stays awake** (`KEEP_AWAKE`). Windows will not sleep from inactivity while
  `run.py` runs. `display: True` also keeps the screen on, because laptops with Modern Standby
  go to sleep as soon as the screen turns off. Closing the lid or choosing Sleep still sleeps
  the computer, and a run is frozen (not failed) while it sleeps. Keep laptops plugged in.
- **License problems wait instead of failing** (`PIPELINE["license_retry_minutes"]`,
  `["license_max_wait_hours"]`). If Abaqus reports that no license is available (VPN dropped,
  license server down), the design is not recorded as failed: the run prints
  `Abaqus license not available ... Waiting`, tries the same design again every few minutes,
  and if the license is still missing after the maximum wait, stops cleanly with the results
  saved. Run the same command again once the license is back.
- **Repeated failures stop the run** (`MAX_FAILURES_IN_A_ROW`, default 5). Every failed design
  gets the worst score, so a broken tool chain would otherwise push the algorithm away from
  good designs all night. Failed designs are simulated again on the next run.

Every console line also shows the date and time, the time since the run started and the time
since the previous line, e.g. `[2026-11-30 10:15:02 | +0:12:34 | +63.2s]`.

## Watching a run live (dashboard)

In a second terminal, while `run.py` is running (or any time afterwards):

```
py -3.12 -m pipenv run python dashboard.py          # opens http://localhost:8050
```

- Pick any two axes (objectives, other results such as `k_axial` or `f1_Hz`, or design variables)
  and whether lower or higher is better on each.
- The orange line is the current front for those two axes. Orange rings mark the designs on the
  Pareto front over all objectives (what NSGA-II is building), so on a 2-D plot some of them sit
  away from the line.
- Click a design (or a row in the table under the plot) to see its parameters, objectives and
  PASS/FAIL for every constraint. "Copy as DesignParams" gives a line to paste into `flexure_pipeline.py`.
- The details panel also shows the design's geometry: the whole flexure and one spring, seen from
  above, rendered by VCAD off-screen (`render_design.py`). The first time a design is shown this
  takes a few seconds; the pictures are saved in `renders/` and reused. Click a picture to open it
  full size. Designs rejected by the geometry check have no geometry to show.
- The slider and Play button replay how the front developed (one generation per frame by default).
  "Follow live" jumps to new designs as they arrive (checked every 3 s).
- The file menu switches between results files (beam / pipeline / different mesh settings);
  Method and Run narrow the view to one method or one `run.py` call.

The dashboard only reads the results files and scores them with `config.py`, so it never
simulates anything and can be started and stopped at any time. Use `--dir` and `--config` to
point it somewhere else and `--port` to change the port.

## Shared dashboard for the team

With `PUBLISH["folder"]` set in `config.py` (a OneDrive / Teams folder), `run.py` copies the
results there after every generation and once more at the end, as a dashboard that needs no
Python: teammates double-click `dashboard.html` in the shared folder (a browser and internet
for the plotting library are all they need). It works when your computer is off, and an open
page checks for a newer publish every minute.

- It is the same dashboard (axes, front, design details, replay), scored with your `config.py`.
  Pictures are published for the Pareto designs and the current design; other designs say so.
- Publishing runs in a separate process, so the optimization never waits for it (about 2 s,
  plus a few seconds per new Pareto picture). Problems are written to `publish.log`.
- `data/` in the shared folder has the raw results file and the `config.py` it was scored
  with, for anyone who wants the full dashboard: `python dashboard.py --dir <folder>/data
  --config <folder>/data/config.py`.
- Publish by hand at any time (e.g. after a run that was started before this was set up):
  `py -3.12 -m pipenv run python publish.py`.

Your own live dashboard (`python dashboard.py`) is unchanged.

## Animation for slides

```
py -3.12 -m pipenv run python animate_pareto.py                                  # stress vs S, GIF
py -3.12 -m pipenv run python animate_pareto.py --x cut_length_mm --y S --out front_cut_S.gif
py -3.12 -m pipenv run python animate_pareto.py --run 20261130_101500 --fps 4 --dpi 200
py -3.12 -m pipenv run python animate_pareto.py --list-axes
```

Pictures of the Pareto designs, and one contact sheet with all of them and their scores:

```
py -3.12 -m pipenv run python render_design.py --pareto --sheet pareto_designs.png
```

One frame per generation (or `--by evaluation --step 24`), with a fixed colour scale and axes so
frames line up, and a few extra frames holding the final front (`--hold`). Saving as `.mp4`
needs ffmpeg on the PATH; `.gif` works without it.

Since this change, every new record also saves `run_id` (which `run.py` call) and the
NSGA-II / GA `generation`. Older results files still work: they show as run "earlier", and
their animation uses `--by evaluation`.

## How the Abaqus pipeline is connected

`simulations.PipelineSimulation` imports `flexure_pipeline.py` from the folder above and calls
`run_pipeline(DesignParams(...), SimSettings(...), workdir=...)` once per design, each in its own
folder under `pipeline_runs/`. Material, ring sizes and the 80 um stroke come from `FIXED` in
`config.py`. Other `SimSettings` (mesh size, node limit) go in `PIPELINE["sim_settings"]`.
With the full Abaqus license, raise `max_nodes` there.

What happens to each pipeline result:

| Pipeline says | We record | Next run |
| --- | --- | --- |
| `success` | `ok` | reused |
| `invalid_geometry` | `invalid_geometry` | reused (never run again) |
| `mesh_failed` or `invalid_mesh` | `mesh_failed` | reused, until the mesh settings change |
| `solver_failed` | `failed` | run again (maybe the license was busy) |
| `success`, but more than 2 % of the mesh was dropped | `mesh_failed` | reused, until the mesh settings change |

About the last row: with the Learning Edition's node limit, a coarse mesh can cut through a thin beam.
The pipeline removes the loose piece and still says "success". A spring with part of it missing gives
wrong scores, so we reject it (`max_dropped_fraction` in `config.py`).

Folders of failed runs are kept so you can look at them. Folders of successful runs are deleted to save space.

What the pipeline does not give us yet:
- **Tilt stiffness.** S only covers sideways motion. Two more load cases (rotating the reference point
  about the two in-plane axes) and reading `UR` and `RM` in `abaqus_odb_reader.py` would add it.
- **Exact cut length.** We estimate it from the design variables (`estimate_cut_length_and_mass`).
- **Natural frequency.** We estimate it from the stiffness and the mirror mass. In the beam model the
  estimate is within about 0.3 % of a full vibration analysis.

## Objectives and weights

- **NSGA-II does not use weights.** It finds all the best trade-offs (the Pareto front). Weights are
  only used by `ga` and `slsqp`, and to pick one design from the front at the end.
- **Raw scores cannot simply be added.** Stress is about 70 (MPa), S about 2, cut length about 700 (mm).
  So each score is divided by the current design's score first. The weighted score is
  `J = sum of weight x score / (current design's score)`, with a minus sign for scores we maximize.
  The current design has J = 1, and lower is better.
- **S has no upper limit**, so it can take over J. Give it a smaller weight or add a limit.
- **Must-have requirements are constraints, not weights:** actuator force, natural frequency, fatigue.

## Time

Time = new simulations x seconds per simulation. `run.py` prints an estimate. At about 1 minute per
design, NSGA-II with 24 x 20 = 480 designs takes about 8 hours. Designs rejected by the geometry check,
and designs simulated before, cost nothing. Try settings with the beam model first (seconds), then use
the pipeline for the real search. `MAX_NEW_EVALUATIONS` stops a run that would take too long.

## Things to know

- **Frequency vs. actuator force.** With a 5 g mirror, the current design's first frequency is only about
  630 Hz. Reaching 1.5 kHz needs about 35 N to push the mirror 80 um. Check this with the real numbers.
- **Most combinations cannot be built.** Only about 7 % of the grid passes the geometry check
  (e.g. with 24 springs the arc can only be 10 degrees). The current design is exactly on the 5 degree
  limit between springs.
- **The beam model ignores connector_thickness**, so designs that differ only in it score the same there.
- **SLSQP** moves the continuous variables smoothly, then rounds them onto the grid (checking the nearby
  grid designs to keep one that passes). Only grid designs are reported.
- To start fresh, delete the `evaluations_*.jsonl` files.

## Adding a method

- Another pymoo algorithm: copy `run_with_pymoo` in `algorithms.py` and swap in the new algorithm.
- Anything else: write a function `my_method(ev, cfg, log)` that calls `ev.evaluate(design)` and returns
  `(convergence, label)`, then add it to `ALGORITHMS` at the bottom of `algorithms.py`.