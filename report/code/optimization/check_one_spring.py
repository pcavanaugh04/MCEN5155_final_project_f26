"""
check_one_spring.py (checks the "one spring" shortcut used by the Abaqus pipeline)

The pipeline simulates ONE spring and multiplies up:
    k_axial   = n_springs * k_axial(one spring)
    k_lateral = n_springs / 2 * (k_radial + k_tangential)(one spring)
    k_tilt    = n_springs / 2 * (k_tilt_radial + k_tilt_tangential)(one spring)

This script uses the beam model to compare those formulas with a model of the whole ring.
Run: python check_one_spring.py
"""
import numpy as np
import scipy.sparse.linalg as spla

import beam_model as bm

# the current design (12 springs, 3 beams, 0.5 mm beams, 25 deg arcs, 1 mm Ti-6Al-4V plate)
DESIGN = dict(n_springs=12, n_beams=3, width=0.5e-3, thickness=1e-3, fill=25 / 30,
              r_inner=15.5e-3, r_outer=21e-3, E=114e9, nu=0.34, rho=4430,
              stroke=80e-6, mirror_mass=5e-3)


def hub_stiffness(p, only_spring=None):
    """6 x 6 stiffness seen at the hub, for the whole ring or for one spring only."""
    sec = bm.section_properties(p["width"], p["thickness"])
    mat = {"E": p["E"], "G": p["E"] / (2 * (1 + p["nu"])), "rho": p["rho"]}
    nodes, elements, fixed_nodes, hub_nodes = bm.build_flexure(p)
    if only_spring is not None:
        # every spring has the same number of elements, in order
        per_spring = len(elements) // p["n_springs"]
        elements = elements[only_spring * per_spring:(only_spring + 1) * per_spring]
        used = {0}
        for a, b in elements:
            used.add(a)
            used.add(b)
        unused = set(range(len(nodes))) - used
        fixed_nodes = list(set(fixed_nodes) | unused)    # nodes of other springs are held still
        hub_nodes = [k for k in hub_nodes if k in used]
    K, _ = bm.assemble(nodes, elements, mat, sec)
    P = bm.rigid_hub_matrix(len(nodes), fixed_nodes, hub_nodes, nodes)
    K_red = (P.T @ K @ P).tocsc()
    # keep only the 6 hub DOFs (static condensation): K6 = Khh - Khf Kff^-1 Kfh
    K_hh = K_red[:6, :6].toarray()
    K_hf = K_red[:6, 6:].toarray()
    K_ff = K_red[6:, 6:].tocsc()
    return K_hh - K_hf @ spla.splu(K_ff).solve(K_hf.T)


def main():
    n = DESIGN["n_springs"]
    full = hub_stiffness(DESIGN)
    one = hub_stiffness(DESIGN, only_spring=0)   # spring 0 sits on the +x axis
    formulas = {
        "k_axial": (n * one[2, 2], full[2, 2]),
        "k_lateral": (n / 2 * (one[0, 0] + one[1, 1]), full[0, 0]),
        "k_tilt": (n / 2 * (one[3, 3] + one[4, 4]), full[3, 3]),
    }
    print(f"{'quantity':10s} {'whole ring':>12s} {'one spring x formula':>21s} {'difference':>11s}")
    for name, (shortcut, whole) in formulas.items():
        print(f"{name:10s} {whole:12.5g} {shortcut:21.5g} {100 * (shortcut / whole - 1):+10.4f}%")


if __name__ == "__main__":
    main()