"""
config.py - all the settings for the optimization here

Sections:
  1. which simulation to use (the fast beam model or the Abaqus pipeline)
  2. fixed values (geometry, material, mirror, actuator)
  3. design variables and their ranges
  4. objectives (what to make small or large) and their weights
  5. constraints (pass / fail limits)
  6. geometry check (rejects designs that cannot be built, before simulating them)
  7. algorithm settings

Lengths are in mm and angles in degrees unless the name says otherwise.
"""
import math

# 1. Which simulation scores the designs
# "beam"     = fast beam model (beam_model.py), well under a second per design, for testing
# "pipeline" = the team's flexure_pipeline.py (from VCAD geometry to mesh to Abaqus)
SIMULATION = "pipeline"  # "beam" or "pipeline"

PIPELINE = {
    "repo_folder": "..",               # folder that has flexure_pipeline.py (the parent folder)
    "run_folder": "pipeline_runs",     # each design gets its own sub-folder here
    "keep_files": "failed",            # keep the folders of "all", "failed" or "none" of the runs
    "max_dropped_fraction": 0.02,      # reject a design if the mesh lost more than 2 % of it
    # When Abaqus cannot get a license (VPN dropped, server down), the design is not recorded
    # as failed: the run waits and tries the same design again, and stops cleanly (results
    # saved, nothing lost) if the license is still missing after license_max_wait_hours.
    "license_retry_minutes": 5,
    "license_max_wait_hours": 2,
    # Changes to flexure_pipeline.SimSettings. 
    # With the full Abaqus license here we can use the single spring model
    # which is faster than the full model
     "sim_settings": {"model": "single_spring",
                      "element_order": "quadratic",
                      "mesh_size": 0.1,
                      "max_nodes": 200000,
                      "abaqus_cmd": r"C:\SIMULIA\Commands\abq2024.bat"}
}


# 2. Fixed values (these are not optimized). Geometry and material match flexure_pipeline.py.
FIXED = dict(
    r_bore_mm=14.0,         # inner radius of the mirror ring (SimSettings.r_bore)
    r_inner_face_mm=15.5,   # where the springs start (SimSettings.r_inner_face)
    r_outer_face_mm=21.0,   # where the springs end (SimSettings.r_outer_face)
    plate_mm=1.0,           # plate thickness
    E_GPa=114.0,            # Ti-6Al-4V
    nu=0.34,
    rho_kg_m3=4430.0,
    Sut_MPa=950.0,          # ultimate strength of Ti-6Al-4V (check datasheet)
    Se_MPa=510.0,           # endurance (fatigue) limit of Ti-6Al-4V (check datasheet)
    stroke_um=80.0,         # how far the mirror must move
    m_payload_g=5.0,        # mass of the mirror + inner ring (check datasheet)
    F_actuator_N=12.0,      # force the actuator can push with (check datasheet)
    gap_min_mm=0.2,         # smallest gap between beams (geometry_generator: min_beam_spacing)
    min_spring_spacing_deg=5.0,   # smallest angle between springs (geometry_generator)
)


# 3. Design variables (the same 5 as flexure_pipeline.DesignParams).
#    Each one can be low, low + step, low + 2*step, ... up to high.
#    Odd numbers only: start at an odd number and use step 2.
VARIABLES = [
    {"name": "n_springs",           "low": 9,   "high": 24,  "step": 3,   "label": "number of springs"},
    {"name": "n_beams",             "low": 1,   "high": 9,   "step": 2,   "label": "beams per spring (odd)"},
    {"name": "beam_thickness",      "low": 0.3, "high": 1.5, "step": 0.2, "label": "beam thickness (in-plane) [mm]"},
    {"name": "beam_arc_length",     "low": 10,  "high": 35,  "step": 1,   "label": "beam arc length [deg]"},   # 35 = 360/9 - 5, the most n_springs >= 9 allows
    {"name": "connector_thickness", "low": 0.3, "high": 3.0, "step": 0.1, "label": "connector thickness [mm]"},
]

# The current design. Every score is divided by this design's score, so scores with
# different units (MPa, mm, ...) can be added together fairly.
REFERENCE_DESIGN = {"n_springs": 12, "n_beams": 3, "beam_thickness": 0.5,
                    "beam_arc_length": 25, "connector_thickness": 0.5}


# 4. Objectives. goal is "min" (make it small) or "max" (make it large).
#    "key" is the name of the result to read.
#    The weights are only used by the single-objective methods and to rank
#    the final designs.

OBJECTIVES = [
    {"name": "stress", "key": "sigma_max_MPa", "goal": "min", "weight": 0.5,
     "label": "peak von Mises stress at 80 um [MPa]"},
    {"name": "S",      "key": "S",             "goal": "max", "weight": 0.3,
     "label": "stiffness score S = k_lateral / k_axial"},
    {"name": "cut",    "key": "cut_length_mm", "goal": "min", "weight": 0.2,
     "label": "estimated EDM cut length [mm]"},
]


# 5. Constraints. Use "max" for "at most" and "min" for "at least".
CONSTRAINTS = [
    {"key": "actuator_force_N", "max": FIXED["F_actuator_N"],
     "label": "actuator can push the mirror the full stroke"},
    {"key": "f1_Hz", "min": 500.0,     # PLACEHOLDER: 1 kHz operation + 50 % margin
     "label": "first natural frequency is high enough"},
    {"key": "first_mode_axial", "min": 1,
     "label": "first vibration mode is axial (1 = yes)"},
    {"key": "fatigue_sf", "min": 1.5,
     "label": "Goodman fatigue safety factor"},
]


# 6. Geometry check. It uses the same rules as geometry_generator.generate_geometry,
#    so designs that can't be built are rejected right away, before the slow geometry
#    and Abaqus steps. It returns how much room is left for each rule, in mm.
#    A negative number means the rule is broken.
def geometry_check(design, fixed=FIXED):
    t = design["beam_thickness"]
    n_beams = design["n_beams"]

    # Rule 1: beam spacing >= beam thickness + 0.2 mm.
    # The fixed rings count as "virtual beams", so all n_beams + 1 gaps are the same size.
    inner = fixed["r_inner_face_mm"] - t / 2
    outer = fixed["r_outer_face_mm"] + t / 2
    beam_spacing = (outer - inner) / (n_beams + 1)
    radial_room = beam_spacing - (t + fixed["gap_min_mm"])

    # Rule 2: at least 5 degrees between neighbouring springs.
    # We turn the spare angle into mm at the inner ring, so all rules use the same units.
    spare_angle = 360.0 / design["n_springs"] - design["beam_arc_length"] - fixed["min_spring_spacing_deg"]
    angle_room = math.radians(spare_angle) * fixed["r_inner_face_mm"]

    # Rule 3 (from the notes in geometry_generator): connector no thicker than 2 x beam thickness
    connector_room = 2 * t - design["connector_thickness"]

    return {
        "radial spacing between beams": radial_room,
        "angle between neighbouring springs": angle_room,
        "connector no thicker than 2 x beam": connector_room,
    }


# 6b. Searching inside the buildable region.
#     Most combinations of the raw variables break a geometry rule (only about 7 % of the grid
#     can be built), so a genetic algorithm wastes most of every generation on designs that are
#     rejected. Instead, the variables listed here are searched as a FRACTION of the range they
#     may take given the variables before them in VARIABLES (e.g. arc length as a fraction of
#     what this number of springs allows). Designs are still saved, cached and shown with their
#     real values. Used by nsga2, ga and random when the list is not empty.
#     OFF by default: in a test (beam model scaled to Abaqus stiffness, 3 seeds) it removed
#     every geometry rejection, but rejections cost nothing, while it made each generation
#     ~30 % more simulations and crossover less effective (the same fraction means a different
#     arc when n_springs changes). The warm start below helped far more. To try it:
#     RELATIVE_VARIABLES = ["beam_thickness", "beam_arc_length", "connector_thickness"]
RELATIVE_VARIABLES = []


def allowed_range(name, design, fixed=FIXED):
    """(low, high) a variable may take given the variables before it in VARIABLES, from the
    same rules as geometry_check. None = no extra limit (the VARIABLES range applies)."""
    if name == "beam_thickness":
        # rule 1 rearranged: (span + t) / (n + 1) >= t + gap  ->  t <= (span - gap (n + 1)) / n
        n = design["n_beams"]
        span = fixed["r_outer_face_mm"] - fixed["r_inner_face_mm"]
        return None, (span - fixed["gap_min_mm"] * (n + 1)) / n
    if name == "beam_arc_length":
        # rule 2: arc <= 360 / n_springs - minimum spring spacing
        return None, 360.0 / design["n_springs"] - fixed["min_spring_spacing_deg"]
    if name == "connector_thickness":
        # rule 3: connector <= 2 x beam thickness
        return None, 2 * design["beam_thickness"]
    return None



# 7. Algorithm settings
SEED = 1                        # same seed = same random numbers = same results
MAX_NEW_EVALUATIONS = 3000      # stop a run after this many new simulations
# Designs simulated at the same time (Abaqus pipeline only; the beam model is fast anyway).
# Each Abaqus job uses about 5 license tokens of the group's shared pool (72 "standard"
# tokens), so 4 jobs use ~20. Check free tokens with:
#   abaqus licensing lmstat -c 27000@128.138.222.38 -f standard
# 1 = one at a time. Results are the same either way; only the order of the log lines changes.
PARALLEL_JOBS = 4
MAX_FAILURES_IN_A_ROW = 5      # stop a run when this many simulations in a row fail (tools
                                # broken, not the designs); 0 = never stop. Run again to continue.
# Shared dashboard for the team (publish.py): after every generation the results are copied to
# this folder as a dashboard page that opens without Python (double-click dashboard.html), with
# pictures of the Pareto designs. It runs in a separate process, so the optimization never
# waits for it. "" = do not publish.
PUBLISH = {
    "folder": None,             # set to a folder path to publish the dashboard after every generation (None = off)
    "render_pareto": True,      # make pictures of new Pareto designs (a few seconds each)
}
# Stop Windows from sleeping during a run (display=True also keeps the screen on, which
# laptops with Modern Standby need: they sleep as soon as the screen turns off).
KEEP_AWAKE = {"enabled": True, "display": True}

NSGA2 = {"pop_size": 50, "n_gen": 100}     # about 480 designs (about 8 hours at 1 minute each)
GA = {"pop_size": 24, "n_gen": 20}        # single objective: the weighted score

# First generation of nsga2 / ga. Instead of starting from random designs, start from the best
# designs we already know (non-dominated feasible designs first, then the closest to feasible):
#   from_this_file   designs already simulated with this simulation (results file)
#   from_beam_model  designs scored with the fast beam model (runs it first if needed, ~20 s);
#                    only used when the simulation is the Abaqus pipeline
#   beam_scale       the beam model is softer than converged Abaqus; its stiffnesses are scaled
#                    by these factors when choosing designs (from the current design:
#                    Abaqus C3D10 0.075 mm, filleted / beam model)
# Any places left in the first generation are filled with random designs.
WARM_START = {
    "enabled": True,
    "from_this_file": True,
    "from_beam_model": True,
    "beam_scale": {"k_axial": 1.55, "k_lateral": 1.47},
}
RANDOM = {"n_samples": 200}
SLSQP = {
    "mode": "weighted",           # "weighted": make the weighted score as small as possible
                                  # "epsilon": make eps_target as good as possible while keeping
                                  #            eps_limited under each value in eps_values
    "fixed_integers": ["n_springs", "n_beams"],   # SLSQP cannot change whole numbers; these stay fixed
    "maxiter": 30,
    "fd_steps": 1.0,              # step for estimating slopes, in grid steps
    "n_starts": 2,                # start from the current design and the best designs found so far
    "eps_target": "S",
    "eps_limited": "stress",
    "eps_values": [40, 50, 60, 70, 80, 90, 100],
}