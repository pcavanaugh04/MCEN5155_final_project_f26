"""
config.py - all the settings for the optimization here.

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
SIMULATION = "beam"

PIPELINE = {
    "repo_folder": "..",               # folder that has flexure_pipeline.py (the parent folder)
    "run_folder": "pipeline_runs",     # each design gets its own sub-folder here
    "keep_files": "failed",            # keep the folders of "all", "failed" or "none" of the runs
    "max_dropped_fraction": 0.02,      # reject a design if the mesh lost more than 2 % of it
    # Changes to flexure_pipeline.SimSettings. 
    # With the full Abaqus license here we can use the single spring model
    # which is faster than the full model
    "sim_settings": {"model": "single_spring"},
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
    F_actuator_N=10.0,      # force the actuator can push with (check datasheet)
    gap_min_mm=0.2,         # smallest gap between beams (geometry_generator: min_beam_spacing)
    min_spring_spacing_deg=5.0,   # smallest angle between springs (geometry_generator)
)


# 3. Design variables (the same 5 as flexure_pipeline.DesignParams).
#    Each one can be low, low + step, low + 2*step, ... up to high.
#    Odd numbers only: start at an odd number and use step 2.
VARIABLES = [
    {"name": "n_springs",           "low": 3,   "high": 24,  "step": 3,   "label": "number of springs"},
    {"name": "n_beams",             "low": 1,   "high": 9,   "step": 2,   "label": "beams per spring (odd)"},
    {"name": "beam_thickness",      "low": 0.3, "high": 1.5, "step": 0.2, "label": "beam thickness (in-plane) [mm]"},
    {"name": "beam_arc_length",     "low": 10,  "high": 115, "step": 1,   "label": "beam arc length [deg]"},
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
    {"name": "stress", "key": "sigma_max_MPa", "goal": "min", "weight": 1.0,
     "label": "peak von Mises stress at 80 um [MPa]"},
    {"name": "S",      "key": "S",             "goal": "max", "weight": 1.0,
     "label": "stiffness score S = k_lateral / k_axial"},
    {"name": "cut",    "key": "cut_length_mm", "goal": "min", "weight": 1.0,
     "label": "estimated EDM cut length [mm]"},
]


# 5. Constraints. Use "max" for "at most" and "min" for "at least".
CONSTRAINTS = [
    {"key": "actuator_force_N", "max": FIXED["F_actuator_N"],
     "label": "actuator can push the mirror the full stroke"},
    {"key": "f1_Hz", "min": 1500.0,     # PLACEHOLDER: 1 kHz operation + 50 % margin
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



# 7. Algorithm settings
SEED = 1                        # same seed = same random numbers = same results
MAX_NEW_EVALUATIONS = 2000      # stop a run after this many new simulations

NSGA2 = {"pop_size": 24, "n_gen": 20}     # about 480 designs (about 8 hours at 1 minute each)
GA = {"pop_size": 24, "n_gen": 20}        # single objective: the weighted score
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