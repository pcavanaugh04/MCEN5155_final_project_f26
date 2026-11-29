"""Geometry -> mesh -> Abaqus -> fitness pipeline for the ring flexure.

One call to run_pipeline() evaluates one design:
  1. generate_geometry()      VCAD implicit geometry from the 5 design parameters
  2. mesh_with_node_budget()  VCAD C3D4 tet mesh (optionally converted to C3D10, see
                              SimSettings.element_order), coarsened until it fits under max_nodes
                              (Abaqus Learning Edition caps models at 1000 nodes)
  3. check_mesh()             find hub/ground interface nodes, verify one connected body
  4. write_analysis_inp()     full Abaqus input: Ti-6Al-4V, kinematic coupling of the hub
                              interface to a reference point, encastre ground interface, three
                              linear perturbation load cases (AXIAL, LAT_X, LAT_Y) in ONE job
  5. run_abaqus()             solve, then read the ODB with `abaqus python abaqus_odb_reader.py`
  6. fitness metrics          peak_stress_MPa (axial case) and S = min(k_lat) / k_axial

Geometry comes ONLY from the VCAD exporter (geometry_generator.export_mesh). This replaces the
STEP/Abaqus-CAE route in "Abaqus Automated Sim/evaluate_flexure.py" (deprecated); its
simulation setup is carried over unchanged:
  Material      Ti-6Al-4V, linear elastic, E = 114000 MPa, nu = 0.34          (SimSettings)
  Elements      C3D4 linear tets by default, or C3D10 quadratic tets (element_order="quadratic");
                node budget 950 (Learning Edition cap 1000)
  Hub           kinematic coupling (all 6 DOF) of the hub interface to a reference point
                at mid-thickness on the axis
  Ground        ENCASTRE on the ground interface
  Load cases    prescribed RP displacement, all RP rotations = 0, nlgeom off:
                  AXIAL  u = axial_mm   (0.08 mm) along the axis
                  LAT_X  u = lateral_mm (0.01 mm) in-plane
                  LAT_Y  u = lateral_mm (0.01 mm) in-plane
                Run as linear perturbation steps in one job; for this linear-elastic,
                small-displacement model that is identical to separate static jobs.
  Stiffness     k = |RF / U| at the RP in the load direction
  Peak stress   max integration-point von Mises in the AXIAL case
  Score         S = min(k_lat_x, k_lat_y) / k_axial
  Checks        inputs validated; one connected body joining hub and ground; interface
                selections complete; .sta must report COMPLETED SUCCESSFULLY; stale solver
                files are removed before each job

Two simulation models (SimSettings.model):
  "single_spring" (default, for Learning Edition)
      Fixed rings treated as rigid. Mesh ONE spring with the whole node budget; its connector
      stubs inside the inner ring (r <= r_inner_face) are coupled to the hub, stubs inside the
      outer ring (r >= r_outer_face) are fixed. With rigid rings the n springs act in parallel,
      and for n >= 3 equally spaced springs with hub rotation locked the assembly is exactly:
          k_axial = n * k_zz          k_lat = (n/2) * (k_xx + k_yy)   (isotropic in-plane)
      Peak axial stress is identical in every spring, so the single-spring value is exact.
  "full"
      Mesh the whole part including the fixed rings; hub coupled at the bore (r_bore),
      encastre at the rim (r_rim), like the deprecated CAE script. Needs a full Abaqus license
      to resolve the beams (and VCAD only meshes one connected body, so coarse meshes that
      break a beam are rejected).

NOTE: VCAD's tet mesher meshes a single connected component only.

Coordinate system (VCAD convention; the deprecated CAE script used X as axial):
    Z = axial / plate-thickness direction (plate spans z = -0.5..0.5 mm)
    X, Y = in-plane lateral directions
Units: N, mm, MPa.

Every run writes <workdir>/results.json and returns the same dict. "status" is one of:
    success | invalid_geometry | mesh_failed | invalid_mesh | solver_failed | license_unavailable
so an optimizer can penalize failures instead of crashing. license_unavailable means Abaqus
could not get a license (not the design's fault), so the design should be tried again later.
"""
import json
import math
import os
import subprocess
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path

import geometry_generator as gg

REPO_DIR = Path(__file__).resolve().parent
ODB_READER = REPO_DIR / "abaqus_odb_reader.py"

# Load cases: (step name, DOF index 0..2 for X/Y/Z, settings attribute for displacement magnitude)
LOAD_CASES = [("AXIAL", 2, "axial_mm"), ("LAT_X", 0, "lateral_mm"), ("LAT_Y", 1, "lateral_mm")]

# SimSettings.element_order -> Abaqus element type
ELEMENT_TYPES = {"linear": "C3D4", "quadratic": "C3D10"}
# Abaqus C3D10 mid-edge node order: nodes 5..10 sit on corner edges 1-2, 2-3, 3-1, 1-4, 2-4, 3-4
C3D10_EDGES = [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)]


@dataclass
class DesignParams:
    n_beams: int = 3                  # odd, 1..9
    beam_thickness: float = 0.5       # [mm]
    n_springs: int = 12               # multiple of 3, <= 24
    beam_arc_length: float = 25.0     # [deg]
    connector_thickness: float = 0.5  # [mm]


@dataclass
class SimSettings:
    model: str = "single_spring"      # "single_spring" (LE) or "full" (needs a full license)
    # Meshing
    mesh_size: float = 0.25           # starting VCAD tet size [mm]; coarsened until under max_nodes
    max_nodes: int = 950              # LE hard cap is 1000 incl. the reference point; raise for full license
    max_mesh_attempts: int = 8
    # "linear" = C3D4 (as meshed by VCAD); "quadratic" = C3D10, made by adding a mid-edge node
    # to every VCAD tet edge. Quadratic tets are far less stiff-biased in bending but carry
    # roughly 6-8x the nodes of the same mesh; max_nodes counts the final (converted) nodes.
    element_order: str = "linear"
    # Interfaces - single_spring model: faces of the (rigid) fixed rings, must match geometry_generator
    r_inner_face: float = 15.5        # [mm] inner_od / 2 -> stubs inside are coupled to the hub
    r_outer_face: float = 21.0        # [mm] outer_id / 2 -> stubs outside are fixed
    # Interfaces - full model: inner bore and outer rim of the fixed rings
    r_bore: float = 14.0              # [mm] inner_id / 2 -> coupled to the moving hub
    r_rim: float = 22.5               # [mm] outer_od / 2 -> fixed
    radial_tol: float | None = None   # [mm] full-model node selection tol; default max(0.15, 0.35*mesh size)
    min_interface_coverage: float = 0.9  # full model: fraction of 10-deg bins that must hold interface nodes
    # Loading (linear, so stiffness is independent of magnitude; stress scales with it)
    axial_mm: float = 0.08
    lateral_mm: float = 0.01
    # Material: Ti-6Al-4V
    E_MPa: float = 114000.0
    poisson: float = 0.34
    # Abaqus
    abaqus_cmd: str = "abaqus"
    cpus: int = 1

    def validate(self) -> None:
        if self.model not in ("single_spring", "full"):
            raise ValueError(f"Unknown model {self.model!r}")
        if self.element_order not in ELEMENT_TYPES:
            raise ValueError(f"Unknown element_order {self.element_order!r}; "
                             f"use one of {sorted(ELEMENT_TYPES)}")
        if self.mesh_size <= 0:
            raise ValueError("mesh_size must be positive")
        if self.max_nodes < 2:
            raise ValueError("max_nodes must be at least 2")
        if self.axial_mm <= 0 or self.lateral_mm <= 0:
            raise ValueError("Imposed displacements must be positive")
        if not 0 < self.r_bore < self.r_inner_face < self.r_outer_face < self.r_rim:
            raise ValueError("Require 0 < r_bore < r_inner_face < r_outer_face < r_rim")
        if self.E_MPa <= 0 or not -1 < self.poisson < 0.5:
            raise ValueError("Invalid elastic constants")
    solver_timeout_s: int = 1800


# ----------------------------------------------------------------------------------------
# Mesh handling
# ----------------------------------------------------------------------------------------
@dataclass
class Mesh:
    nodes: dict = field(default_factory=dict)     # label -> (x, y, z)
    elements: dict = field(default_factory=dict)  # label -> (n1, n2, n3, n4) or 10 nodes for C3D10


def read_vcad_inp(path) -> Mesh:
    """Parse nodes and C3D4 elements out of a VCAD-exported Abaqus .inp."""
    mesh = Mesh()
    section = None
    with open(path) as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("**"):
                continue
            if line.startswith("*"):
                kw = line.lower()
                if kw.startswith("*node") and not kw.startswith("*node "):
                    section = "node"
                elif kw.startswith("*element"):
                    if "c3d4" not in kw:
                        raise ValueError(f"Unsupported element block: {line}")
                    section = "element"
                else:
                    section = None
                continue
            if section == "node":
                parts = line.split(",")
                mesh.nodes[int(parts[0])] = tuple(float(v) for v in parts[1:4])
            elif section == "element":
                parts = [int(v) for v in line.split(",") if v.strip()]
                mesh.elements[parts[0]] = tuple(parts[1:5])
    # Drop orphan nodes (not referenced by any element) - they still count toward the LE limit
    used = {n for conn in mesh.elements.values() for n in conn}
    mesh.nodes = {k: v for k, v in mesh.nodes.items() if k in used}
    return mesh


def to_quadratic(mesh: Mesh) -> Mesh:
    """Convert a C3D4 mesh to C3D10 by adding one node at the midpoint of every tet edge.
    Neighbouring elements share the mid-edge node, so the mesh stays conforming. Mid-edge
    nodes sit on the straight edge (curved surfaces are not snapped back to the geometry)."""
    nodes = dict(mesh.nodes)
    next_label = max(nodes) + 1
    midside = {}                       # sorted corner pair -> mid-edge node label
    elements = {}
    for label, conn in mesh.elements.items():
        extra = []
        for i, j in C3D10_EDGES:
            a, b = conn[i], conn[j]
            edge = (a, b) if a < b else (b, a)
            if edge not in midside:
                pa, pb = nodes[a], nodes[b]
                nodes[next_label] = tuple(0.5 * (u + v) for u, v in zip(pa, pb))
                midside[edge] = next_label
                next_label += 1
            extra.append(midside[edge])
        elements[label] = tuple(conn) + tuple(extra)
    return Mesh(nodes=nodes, elements=elements)


def mesh_with_node_budget(root, workdir: Path, s: SimSettings, log: dict) -> tuple[Mesh, float]:
    """Mesh with VCAD (converting to C3D10 if requested), coarsening until the final node
    count (+1 reference point) <= max_nodes."""
    size = s.mesh_size
    history = []
    for attempt in range(1, s.max_mesh_attempts + 1):
        inp, _, _ = gg.export_mesh(workdir, root, file_prefix="vcad_mesh", mesh_size=size)
        mesh = read_vcad_inp(inp)
        if s.element_order == "quadratic" and mesh.elements:
            mesh = to_quadratic(mesh)
        n = len(mesh.nodes)
        history.append({"attempt": attempt, "mesh_size_mm": round(size, 4),
                        "nodes": n, "elements": len(mesh.elements)})
        print(f"  mesh attempt {attempt}: size {size:.3f} mm -> {n} nodes, {len(mesh.elements)} elements")
        log["mesh_history"] = history
        if n == 0:
            raise RuntimeError("VCAD produced an empty mesh")
        if n + 1 <= s.max_nodes:
            return mesh, size
        # nodes ~ size^-3: jump straight toward the budget, with a small safety margin
        size *= max(1.03, (n / (s.max_nodes - 1)) ** (1 / 3) * 1.03)
    raise RuntimeError(f"Could not mesh under {s.max_nodes} nodes in {s.max_mesh_attempts} attempts")


def connected_components(mesh: Mesh) -> list[set]:
    parent = {n: n for n in mesh.nodes}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for conn in mesh.elements.values():
        root = find(conn[0])
        for n in conn[1:]:
            other = find(n)
            if other != root:
                parent[other] = root
    groups = {}
    for n in mesh.nodes:
        groups.setdefault(find(n), set()).add(n)
    return sorted(groups.values(), key=len, reverse=True)


def select_ring_nodes(mesh: Mesh, radius: float, tol: float) -> set:
    return {k for k, (x, y, _) in mesh.nodes.items() if abs(math.hypot(x, y) - radius) <= tol}


def angular_coverage(mesh: Mesh, node_ids: set, n_bins: int = 36) -> float:
    bins = {int((math.degrees(math.atan2(mesh.nodes[k][1], mesh.nodes[k][0])) % 360) // (360 / n_bins))
            for k in node_ids}
    return len(bins) / n_bins


def check_mesh(mesh: Mesh, mesh_size: float, s: SimSettings, log: dict) -> tuple[set, set]:
    """Select interface nodes and make sure inner and outer are joined by one solid body.

    Floating fragments (e.g. a beam the coarse mesh disconnected) would make the stiffness
    matrix singular, so they are removed; the fraction removed is logged as a quality flag.
    """
    if s.model == "full":
        tol = s.radial_tol if s.radial_tol is not None else max(0.15, 0.35 * mesh_size)
        inner = select_ring_nodes(mesh, s.r_bore, tol)
        outer = select_ring_nodes(mesh, s.r_rim, tol)
        cov_in, cov_out = angular_coverage(mesh, inner), angular_coverage(mesh, outer)
        log.update({"radial_tol_mm": tol, "inner_angular_coverage": cov_in,
                    "outer_angular_coverage": cov_out})
        if cov_in < s.min_interface_coverage or cov_out < s.min_interface_coverage:
            raise RuntimeError(f"Interface node selection incomplete (inner {cov_in:.2f}, "
                               f"outer {cov_out:.2f}) - mesh likely lost part of the geometry")
    else:
        # every node inside the rigid rings' material belongs to the interface
        radius = {k: math.hypot(x, y) for k, (x, y, _) in mesh.nodes.items()}
        inner = {k for k, r in radius.items() if r <= s.r_inner_face + 1e-3}
        outer = {k for k, r in radius.items() if r >= s.r_outer_face - 1e-3}
        if len(inner) < 3 or len(outer) < 3:
            raise RuntimeError(f"Too few interface nodes (hub {len(inner)}, ground {len(outer)}) - "
                               "mesh likely lost a connector stub")
    log.update({"inner_nodes": len(inner), "outer_nodes": len(outer)})

    comps = connected_components(mesh)
    main = next((c for c in comps if c & inner and c & outer), None)
    log["connected_components"] = len(comps)
    if main is None:
        raise RuntimeError("Inner and outer rings are not connected by the meshed geometry")
    if len(comps) > 1:
        dropped_elems = [e for e, conn in mesh.elements.items() if conn[0] not in main]
        log["dropped_floating_elements"] = len(dropped_elems)
        log["dropped_element_fraction"] = len(dropped_elems) / len(mesh.elements)
        for e in dropped_elems:
            del mesh.elements[e]
        mesh.nodes = {k: v for k, v in mesh.nodes.items() if k in main}
    return inner & main, outer & main


# ----------------------------------------------------------------------------------------
# Abaqus input + run
# ----------------------------------------------------------------------------------------
def _id_lines(ids, per_line=16):
    ids = sorted(ids)
    return "\n".join(", ".join(str(i) for i in ids[j:j + per_line]) for j in range(0, len(ids), per_line))


def write_analysis_inp(path: Path, mesh: Mesh, inner: set, outer: set, s: SimSettings) -> None:
    rp = max(mesh.nodes) + 1
    z_mid = 0.5 * (min(p[2] for p in mesh.nodes.values()) + max(p[2] for p in mesh.nodes.values()))
    out = ["*Heading", "VCAD ring flexure - generated by flexure_pipeline.py",
           "*Preprint, echo=NO, model=NO, history=NO, contact=NO", "*Node"]
    out += [f"{k}, {x:.8g}, {y:.8g}, {z:.8g}" for k, (x, y, z) in sorted(mesh.nodes.items())]
    out.append(f"{rp}, 0., 0., {z_mid:.8g}")
    out.append(f"*Element, type={ELEMENT_TYPES[s.element_order]}, elset=FLEXURE")
    out += [f"{e}, " + ", ".join(str(n) for n in conn) for e, conn in sorted(mesh.elements.items())]
    out += ["*Nset, nset=INNER", _id_lines(inner), "*Nset, nset=OUTER", _id_lines(outer),
            "*Nset, nset=RP", str(rp),
            "*Surface, type=NODE, name=INNER_SURF", "INNER, 1.",
            "*Coupling, constraint name=HUB, ref node=RP, surface=INNER_SURF", "*Kinematic",
            "*Material, name=TI64", "*Elastic", f"{s.E_MPa}, {s.poisson}",
            "*Solid Section, elset=FLEXURE, material=TI64", ",",
            "*Boundary", "OUTER, ENCASTRE"]
    for name, dof, attr in LOAD_CASES:
        disp = [0.0] * 6
        disp[dof] = getattr(s, attr)
        out += [f"*Step, name={name}, perturbation", "*Static", "*Boundary"]
        out += [f"RP, {i + 1}, {i + 1}, {disp[i]:.8g}" for i in range(6)]
        out += ["*Output, field", "*Node Output", "U, RF", "*Element Output", "S",
                "*Node Print, nset=RP", "U1, U2, U3, RF1, RF2, RF3", "*End Step"]
    path.write_text("\n".join(out) + "\n")


def _run(cmd, cwd, timeout, log_path):
    # abaqus is a .bat on Windows -> needs the shell
    with open(log_path, "a") as handle:
        handle.write(f"\n>>> {subprocess.list2cmdline(cmd)}\n")
        handle.flush()
        proc = subprocess.run(cmd, cwd=cwd, stdout=handle, stderr=subprocess.STDOUT,
                              timeout=timeout, shell=(os.name == "nt"))
    return proc.returncode


class LicenseUnavailable(RuntimeError):
    """Abaqus could not check out a license (server down, VPN disconnected, all seats in use).
    Not a problem with the design, so run_pipeline reports it as status "license_unavailable"."""


def abaqus_error_lines(workdir: Path, job: str, log_path: Path, limit: int = 3) -> str:
    """The first few error lines Abaqus wrote (console log, then .msg / .dat), as one string."""
    found = []
    for path in [log_path, workdir / f"{job}.msg", workdir / f"{job}.dat"]:
        if path.exists():
            for line in path.read_text(errors="ignore").splitlines():
                text = line.strip()
                if text.startswith(">>>"):
                    continue                     # the command line _run() echoes, not Abaqus output
                if ("error" in text.lower() or "license" in text.lower()) and text not in found:
                    found.append(text)
    return " | ".join(found[:limit])


def run_abaqus(workdir: Path, job: str, s: SimSettings) -> dict:
    log_path = workdir / "abaqus_console.log"
    # Never read results left over from an earlier run in the same folder
    for old in [*workdir.glob(f"{job}.*"), workdir / "odb_results.json"]:
        if old.name != f"{job}.inp" and old.is_file():
            old.unlink()
    rc = _run([s.abaqus_cmd, f"job={job}", f"input={job}.inp", f"cpus={s.cpus}",
               "interactive", "ask_delete=OFF"], workdir, s.solver_timeout_s, log_path)
    odb = workdir / f"{job}.odb"
    sta = workdir / f"{job}.sta"
    sta_text = sta.read_text(errors="ignore") if sta.exists() else ""
    if rc != 0 or not odb.exists() or "COMPLETED SUCCESSFULLY" not in sta_text:
        reason = abaqus_error_lines(workdir, job, log_path)
        message = f"Abaqus job failed (rc={rc}): {reason or 'no error message found'}; see {job}.msg / {job}.dat / abaqus_console.log"
        if "license" in reason.lower():
            raise LicenseUnavailable(message)
        raise RuntimeError(message)

    odb_json = workdir / "odb_results.json"
    rc = _run([s.abaqus_cmd, "python", str(ODB_READER), str(odb), str(odb_json)]
              + [name for name, _, _ in LOAD_CASES], workdir, 600, log_path)
    if rc != 0 or not odb_json.exists():
        raise RuntimeError(f"ODB read failed (rc={rc}); see abaqus_console.log")
    return json.loads(odb_json.read_text())


# ----------------------------------------------------------------------------------------
# Pipeline entry point
# ----------------------------------------------------------------------------------------
def run_pipeline(design: DesignParams, settings: SimSettings = None, workdir=None,
                 design_id: str = "demo", render: bool = False) -> dict:
    """Evaluate one design end to end. Never raises for design/mesh/solver failures;
    check results['status'] instead. Raises ValueError for invalid SimSettings."""
    s = settings or SimSettings()
    s.validate()  # bad settings are a caller bug, not a design failure -> raise
    if workdir is None:
        workdir = REPO_DIR / "runs" / f"{time.strftime('%Y%m%d_%H%M%S')}_{design_id}"
    workdir = Path(workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    results = {"design_id": design_id, "status": "running", "workdir": str(workdir),
               "geometry_source": "VCAD tet mesh (geometry_generator.export_mesh)",
               "model": s.model, "material": "Ti-6Al-4V", "E_MPa": s.E_MPa, "nu": s.poisson,
               "inner_diameter_mm": 2 * s.r_bore, "outer_diameter_mm": 2 * s.r_rim,
               "axial_direction": "Z", "lateral_directions": ["X", "Y"],
               "axial_displacement_mm": s.axial_mm, "lateral_displacement_mm": s.lateral_mm,
               "design": asdict(design), "settings": asdict(s), "mesh": {}}
    results_path = workdir / "results.json"

    def save():
        results_path.write_text(json.dumps(results, indent=2))

    t0 = time.time()
    stage = "geometry"
    try:
        print(f"[{design_id}] generating geometry {asdict(design)}")
        root = gg.generate_geometry(design.n_beams, design.beam_thickness, design.n_springs,
                                    design.beam_arc_length, design.connector_thickness,
                                    render=render, seed_only=(s.model == "single_spring"))
        if root is None:
            results["status"] = "invalid_geometry"
            results["error"] = "generate_geometry rejected the parameter combination"
            return results

        stage = "mesh"
        print(f"[{design_id}] meshing (budget {s.max_nodes} nodes)")
        mesh, mesh_size = mesh_with_node_budget(root, workdir, s, results["mesh"])
        results["mesh"]["accepted_mesh_size_mm"] = mesh_size
        results["mesh"]["element_type"] = ELEMENT_TYPES[s.element_order]

        stage = "mesh_check"
        inner, outer = check_mesh(mesh, mesh_size, s, results["mesh"])
        results["mesh"]["final_nodes"] = len(mesh.nodes) + 1  # + reference point
        results["mesh"]["final_elements"] = len(mesh.elements)

        stage = "solve"
        job = "FLEX"
        write_analysis_inp(workdir / f"{job}.inp", mesh, inner, outer, s)
        print(f"[{design_id}] running Abaqus ({len(mesh.nodes) + 1} nodes)")
        cases = run_abaqus(workdir, job, s)

        stiff = {}
        for name, dof, _ in LOAD_CASES:
            u, rf = cases[name]["rp_displacement_mm"][dof], cases[name]["reaction_force_N"][dof]
            stiff[name] = abs(rf / u)
            cases[name]["stiffness_N_per_mm"] = stiff[name]
        results["cases"] = cases

        if s.model == "single_spring":
            # Simulated stiffnesses are for ONE spring; assemble n springs in parallel
            n = design.n_springs
            results["single_spring_stiffness_N_per_mm"] = dict(stiff)
            k_axial = n * stiff["AXIAL"]
            k_x = k_y = 0.5 * n * (stiff["LAT_X"] + stiff["LAT_Y"])
        else:
            k_axial, k_x, k_y = stiff["AXIAL"], stiff["LAT_X"], stiff["LAT_Y"]
        results.update({
            "peak_stress_MPa": cases["AXIAL"]["peak_mises_MPa"],
            "axial_stiffness_N_per_mm": k_axial,
            "lateral_x_stiffness_N_per_mm": k_x,
            "lateral_y_stiffness_N_per_mm": k_y,
            "stiffness_score_S": min(k_x, k_y) / k_axial,
            "status": "success",
        })
    except Exception as exc:
        results["status"] = {"geometry": "invalid_geometry", "mesh": "mesh_failed",
                             "mesh_check": "invalid_mesh", "solve": "solver_failed"}[stage]
        if isinstance(exc, LicenseUnavailable):
            results["status"] = "license_unavailable"
        results["error"] = str(exc)
        results["traceback"] = traceback.format_exc()
    finally:
        results["elapsed_s"] = round(time.time() - t0, 1)
        save()
    return results
