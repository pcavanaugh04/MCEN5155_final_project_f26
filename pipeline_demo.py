"""Demo: evaluate one flexure design through the full generation -> simulation pipeline.

Run from VS Code (Run Python File / F5) with the pipenv interpreter selected. Edit the
parameters in the __main__ block below. Abaqus must be on PATH as `abaqus`.

Outputs go to runs/<timestamp>_<design_id>/ : vcad_mesh.inp (raw VCAD mesh), FLEX.inp
(full Abaqus model), Abaqus solver files, and results.json (fitness metrics + diagnostics).
"""
import json

from flexure_pipeline import DesignParams, SimSettings, run_pipeline


def print_summary(r: dict) -> None:
    print("\n" + "=" * 60)
    print(f"Design {r['design_id']}: {r['status'].upper()}  ({r.get('elapsed_s', '?')} s)")
    print(f"Run folder: {r['workdir']}")
    m = r.get("mesh", {})
    if "accepted_mesh_size_mm" in m:
        print(f"Mesh: {m.get('final_nodes')} nodes, {m.get('final_elements')} elements "
              f"@ {m['accepted_mesh_size_mm']:.3f} mm")
        if m.get("dropped_floating_elements"):
            print(f"  WARNING: dropped {m['dropped_floating_elements']} floating elements "
                  f"({100 * m['dropped_element_fraction']:.1f}%) - mesh too coarse for this design")
    if r["status"] == "success":
        print(f"Peak von Mises (axial case): {r['peak_stress_MPa']:.1f} MPa")
        print(f"k_axial = {r['axial_stiffness_N_per_mm']:.1f} N/mm")
        print(f"k_lat   = {r['lateral_x_stiffness_N_per_mm']:.1f} (X), "
              f"{r['lateral_y_stiffness_N_per_mm']:.1f} (Y) N/mm")
        print(f"Stiffness score S = min(k_lat)/k_axial = {r['stiffness_score_S']:.3f}")
    else:
        print(f"Error: {r.get('error')}")
    print("=" * 60)


if __name__ == "__main__":
    # ---------------- Design parameters ----------------
    design = DesignParams(
        n_beams=3,                # odd, 1..9
        beam_thickness=0.5,       # [mm]
        n_springs=3,             # multiple of 3, <= 24
        beam_arc_length=100.0,     # [deg]
        connector_thickness=0.5,  # [mm]
    )

    # ---------------- Simulation settings ----------------
    settings = SimSettings(
        model="single_spring",  # "single_spring" (rigid rings, 1 spring meshed - LE) or "full"
        mesh_size=0.25,     # starting tet size [mm], coarsened automatically to fit max_nodes
        max_nodes=950,      # Abaqus Learning Edition limit is 1000; raise with a full license
        axial_mm=0.08,      # imposed hub displacement, axial case [mm]
        lateral_mm=0.01,    # imposed hub displacement, lateral cases [mm]
        cpus=1,
    )

    RENDER_GEOMETRY = False  # True opens the VCAD viewer (blocks until closed) before meshing

    results = run_pipeline(design, settings, design_id="demo", render=RENDER_GEOMETRY)
    print_summary(results)
    if results["status"] != "success" and "traceback" in results:
        print(results["traceback"])
