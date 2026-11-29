"""
simulations.py (the two ways to simulate a design)

  BeamSimulation      the fast beam model (beam_model.py)
  PipelineSimulation  the team's flexure_pipeline.py (from VCAD geometry to mesh to Abaqus)

Both have a run(design) function that returns a dictionary of results:
  status          "ok", "failed", "invalid_geometry" or "mesh_failed"
  sigma_max_MPa   peak von Mises stress when the mirror moves the full stroke
  k_axial         axial stiffness [N/m]
  k_lateral       sideways stiffness [N/m]
  k_tilt          tilt stiffness [N*m/rad] (beam model only for now)
  f1_Hz, first_mode_axial   lowest natural frequency (beam model only, estimated otherwise)
  cut_length_mm, spring_mass_kg   estimated from the design variables
"""
import hashlib
import json
import math
import os
import shutil
import sys
import time

import beam_model


def estimate_cut_length_and_mass(design, fixed):
    """Rough EDM cut length (whole flexure) and mass (all springs).

    Uses the same layout as geometry_generator: the beam centerlines are evenly spaced
    between the ring faces (the rings count as virtual beams), and each spring has
    n_beams + 1 radial connectors, each one beam spacing long. Every beam and connector
    has two edges to cut."""
    t = design["beam_thickness"]
    n_beams = int(design["n_beams"])
    n_springs = int(design["n_springs"])
    inner = fixed["r_inner_face_mm"] - t / 2
    outer = fixed["r_outer_face_mm"] + t / 2
    spacing = (outer - inner) / (n_beams + 1)
    angle = math.radians(design["beam_arc_length"])

    beam_length = 0.0                                   # one spring, along the centerlines [mm]
    for i in range(1, n_beams + 1):
        radius = inner + i * spacing
        beam_length += radius * angle
    connector_length = (n_beams + 1) * spacing          # one spring [mm]

    cut_length = n_springs * 2 * (beam_length + connector_length)
    volume = fixed["plate_mm"] * (t * beam_length + design["connector_thickness"] * connector_length)
    spring_mass = fixed["rho_kg_m3"] * volume * 1e-9    # mm^3 -> m^3
    return cut_length, n_springs * spring_mass


def settings_id(settings):
    """Short code that changes whenever the simulation settings change. It is used in the
    results file name, so results from different settings are never mixed."""
    text = json.dumps(settings, sort_keys=True, default=str)
    return hashlib.sha1(text.encode()).hexdigest()[:8]


class BeamSimulation:
    """The fast beam model, with the same design variables as the Abaqus pipeline."""

    def __init__(self, fixed):
        self.fixed = fixed
        self.settings_id = settings_id(fixed)

    def run(self, design):
        f = self.fixed
        sector = 360.0 / design["n_springs"]            # angle available to each spring
        params = {
            "n_springs": design["n_springs"],
            "n_beams": design["n_beams"],
            "width": design["beam_thickness"] / 1000,   # in-plane size of the beam [m]
            "thickness": f["plate_mm"] / 1000,          # plate thickness [m]
            "fill": design["beam_arc_length"] / sector,
            "r_inner": f["r_inner_face_mm"] / 1000,
            "r_outer": f["r_outer_face_mm"] / 1000,
            "E": f["E_GPa"] * 1e9,
            "nu": f["nu"],
            "rho": f["rho_kg_m3"],
            "stroke": f["stroke_um"] * 1e-6,
            "mirror_mass": f["m_payload_g"] / 1000,
        }
        # note: the beam model does not model connector_thickness
        result = beam_model.analyze(params)
        cut_length, spring_mass = estimate_cut_length_and_mass(design, f)
        return {
            "status": "ok",
            "sigma_max_MPa": result["stress_MPa"],
            "k_axial": result["k_axial"],
            "k_lateral": result["k_lateral"],
            "k_tilt": result["k_tilt"],
            "f1_Hz": result["f1_Hz"],
            "first_mode_axial": 1 if result["first_mode"] == "z" else 0,
            "cut_length_mm": cut_length,
            "spring_mass_kg": spring_mass,
        }


# ---------------------------------------------------------------------------
class PipelineSimulation:
    """Runs the team's flexure_pipeline.run_pipeline() once per design, each in its own folder."""

    # how the pipeline's status words translate to ours
    STATUS = {
        "success": "ok",
        "invalid_geometry": "invalid_geometry",   # not re-run unless the design changes
        "mesh_failed": "mesh_failed",             # not re-run unless the mesh settings change
        "invalid_mesh": "mesh_failed",
        "solver_failed": "failed",                # re-run next time
        "license_unavailable": "license_unavailable",   # never recorded: run() waits and retries
    }

    def __init__(self, settings, fixed, config_folder):
        self.settings = settings
        self.fixed = fixed
        self.config_folder = config_folder

        # import flexure_pipeline.py from the team's folder
        repo = os.path.abspath(os.path.join(config_folder, settings["repo_folder"]))
        if repo not in sys.path:
            sys.path.insert(0, repo)
        try:
            import flexure_pipeline
        except ImportError as error:
            raise ImportError(f"Could not import flexure_pipeline from {repo} ({error}). "
                              "Check PIPELINE['repo_folder'] in config.py, and run with pipenv.")
        self.pipeline = flexure_pipeline

        self.run_folder = os.path.abspath(os.path.join(config_folder, settings["run_folder"]))
        os.makedirs(self.run_folder, exist_ok=True)
        self.run_number = 0

        # Material, ring sizes and stroke come from FIXED in config.py, so they are only
        # written in one place. Anything in "sim_settings" is added on top.
        self.sim_settings = {
            "axial_mm": fixed["stroke_um"] / 1000,
            "E_MPa": fixed["E_GPa"] * 1000,
            "poisson": fixed["nu"],
            "r_bore": fixed["r_bore_mm"],
            "r_inner_face": fixed["r_inner_face_mm"],
            "r_outer_face": fixed["r_outer_face_mm"],
        }
        self.sim_settings.update(settings.get("sim_settings", {}))
        self.pipeline.SimSettings(**self.sim_settings).validate()   # catch typos right away
        self.settings_id = settings_id(self.sim_settings)

    def new_folder(self):
        """Make an empty folder eval_000001, eval_000002, ... for the next design. Safe when
        several worker processes make folders at the same time (makedirs fails if it exists)."""
        while True:
            self.run_number += 1
            folder = os.path.join(self.run_folder, f"eval_{self.run_number:06d}")
            try:
                os.makedirs(folder)
                return folder
            except FileExistsError:
                continue

    # ---- reusing single-spring results -------------------------------------------------------
    def share_key(self, design):
        """Designs with the same share key give the same simulation. With the single-spring
        model only one spring is meshed and solved; n_springs just multiplies the stiffness
        (flexure_pipeline: k = n x k_spring), so the spring's shape is the key."""
        if self.sim_settings.get("model", "single_spring") != "single_spring":
            return None
        return ("spring", design["n_beams"], design["beam_thickness"],
                design["beam_arc_length"], design["connector_thickness"])

    def reuse(self, design, records):
        """Results for design from an earlier simulation of the same spring (another
        n_springs), or None. Stiffness scales with n_springs; stress and S do not change; cut
        length and mass are worked out for this design. Exact for the single-spring model."""
        key = self.share_key(design)
        if key is None:
            return None
        for record in records:
            if record["status"] not in ("ok", "mesh_failed") or self.share_key(record["design"]) != key:
                continue
            raw = dict(record["raw"])
            raw["reused_from"] = record["key"]
            raw["elapsed_s"] = 0.0
            raw["run_folder"] = None
            if record["status"] == "ok":
                factor = design["n_springs"] / record["design"]["n_springs"]
                for name in ("k_axial", "k_lateral", "k_tilt"):
                    if raw.get(name) is not None:
                        raw[name] *= factor
                raw["cut_length_mm"], raw["spring_mass_kg"] = estimate_cut_length_and_mass(design, self.fixed)
            return raw
        return None

    # ---- several designs at once (PARALLEL_JOBS) ----------------------------------------------
    def make_pool(self, jobs):
        """Worker processes that each run the pipeline for one design at a time. Processes, not
        threads, so VCAD meshing and Abaqus of different designs really run side by side."""
        from concurrent.futures import ProcessPoolExecutor
        import console_log
        print(f"Running up to {jobs} designs at the same time (PARALLEL_JOBS = {jobs}; each Abaqus job "
              f"uses about 5 license tokens).", flush=True)
        return ProcessPoolExecutor(max_workers=jobs, initializer=_worker_start,
                                   initargs=(self.settings, self.fixed, self.config_folder,
                                             console_log.start_time()))

    def submit(self, pool, design):
        return pool.submit(_worker_run, design)

    def run(self, design):
        """Simulate one design. If Abaqus cannot get a license, wait and try again every
        license_retry_minutes, up to license_max_wait_hours, then stop the run (StopRun)."""
        retry_s = 60 * self.settings.get("license_retry_minutes", 5)
        max_wait_s = 3600 * self.settings.get("license_max_wait_hours", 2)
        waited = 0.0
        while True:
            output = self.run_once(design)
            if output["status"] != "license_unavailable":
                return output
            if waited >= max_wait_s:
                from scoring import StopRun
                raise StopRun(f"no Abaqus license for {waited / 3600:.1f} h (license_max_wait_hours = "
                              f"{max_wait_s / 3600:g}). Check the VPN / license server, then run the same "
                              f"command again to continue. Abaqus said: {output.get('error', '')[:200]}")
            print(f"  ! Abaqus license not available (VPN or license server?). Waiting "
                  f"{retry_s / 60:g} min, then trying the same design again "
                  f"(waited {waited / 60:.1f} of {max_wait_s / 60:g} min).", flush=True)
            time.sleep(retry_s)
            waited += retry_s

    def run_once(self, design):
        folder = self.new_folder()
        params = self.pipeline.DesignParams(
            n_beams=int(design["n_beams"]),
            beam_thickness=float(design["beam_thickness"]),
            n_springs=int(design["n_springs"]),
            beam_arc_length=float(design["beam_arc_length"]),
            connector_thickness=float(design["connector_thickness"]),
        )
        sim_settings = self.pipeline.SimSettings(**self.sim_settings)
        result = self.pipeline.run_pipeline(params, sim_settings, workdir=folder,
                                            design_id=os.path.basename(folder))

        status = self.STATUS.get(result.get("status"), "failed")
        mesh = result.get("mesh") or {}
        dropped = float(mesh.get("dropped_element_fraction") or 0.0)
        output = {
            "status": status,
            "pipeline_status": result.get("status"),
            "elapsed_s": result.get("elapsed_s"),
            "mesh_nodes": mesh.get("final_nodes"),
            "mesh_size_mm": mesh.get("accepted_mesh_size_mm"),
            "dropped_element_fraction": dropped,
            "run_folder": folder,
        }

        # The pipeline removes loose pieces of mesh (a beam the coarse mesh cut through) and
        # still says "success". A spring with part of it missing would give wrong scores.
        limit = self.settings.get("max_dropped_fraction", 0.02)
        if status == "ok" and dropped > limit:
            status = "mesh_failed"
            output["status"] = status
            result["error"] = (f"mesh too coarse: {dropped:.1%} of the elements were dropped "
                               f"(limit {limit:.0%}); use a finer mesh or more nodes")

        if status == "ok":
            cut_length, spring_mass = estimate_cut_length_and_mass(design, self.fixed)
            k_x = result["lateral_x_stiffness_N_per_mm"]
            k_y = result["lateral_y_stiffness_N_per_mm"]
            output["sigma_max_MPa"] = result["peak_stress_MPa"]
            output["k_axial"] = result["axial_stiffness_N_per_mm"] * 1000   # N/mm -> N/m
            output["k_lateral"] = min(k_x, k_y) * 1000
            output["S_pipeline"] = result["stiffness_score_S"]
            output["cut_length_mm"] = cut_length
            output["spring_mass_kg"] = spring_mass
            # If the team adds tilt load cases, add them here as output["k_tilt"] [N*m/rad].
        else:
            output["error"] = result.get("error", "")

        # delete the folder to save space, unless we want to keep it here for debugging or record-keeping
        keep = self.settings.get("keep_files", "failed")
        # license failures say nothing about the design, and a long wait would otherwise
        # leave one large folder per retry
        if keep == "none" or (keep == "failed" and status in ("ok", "license_unavailable")):
            shutil.rmtree(folder, ignore_errors=True)
            output["run_folder"] = None
        return output


# Worker processes for PARALLEL_JOBS: each makes its own PipelineSimulation once, then runs
# designs one at a time (including the license wait-and-retry). Module-level functions so the
# process pool can start them on Windows.
_worker_simulation = None


def _worker_start(settings, fixed, config_folder, start_time):
    import console_log
    console_log.install(start=start_time)     # same time stamps as the main process
    global _worker_simulation
    _worker_simulation = PipelineSimulation(settings, fixed, config_folder)


def _worker_run(design):
    return _worker_simulation.run(design)


def make_simulation(cfg, name, config_folder):
    """Create the simulation chosen in config.py (or on the command line)."""
    if name == "beam":
        return BeamSimulation(cfg.FIXED)
    if name == "pipeline":
        return PipelineSimulation(cfg.PIPELINE, cfg.FIXED, config_folder)
    raise ValueError(f"Unknown simulation {name!r}. Use 'beam' or 'pipeline'.")

