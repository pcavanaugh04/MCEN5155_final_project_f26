"""
beam_model.py (a fast finite element model of the flexure ring, for testing the optimizer)

How it works:
  - Every folded spring is split into short 3D beam elements.
  - Each node has 6 degrees of freedom: 3 movements (u, v, w) and 3 rotations.
  - The outer ring is fixed.
  - The inner ring and the mirror move together as one rigid body.

We use this model to test the optimizer quickly. The real scores come from the group's
Abaqus pipeline (flexure_pipeline.py).

Units are SI: meters, newtons, pascals, kilograms.

"""
import numpy as np
import scipy.linalg as sla
import scipy.sparse as sp
import scipy.sparse.linalg as spla

DOF = 6  # degrees of freedom per node: u, v, w, rx, ry, rz


# 1. One beam element
def section_properties(width, thickness):
    """Properties of a rectangular beam cross-section.
    width     = size in the plane of the flexure
    thickness = plate thickness (along the mirror axis)"""
    a = max(width, thickness)
    b = min(width, thickness)
    I_out = width * thickness**3 / 12   # bending out of the plane (along the mirror axis)
    I_in = thickness * width**3 / 12    # bending in the plane
    J = a * b**3 * (1 / 3 - 0.21 * (b / a) * (1 - b**4 / (12 * a**4)))   # torsion constant
    return {
        "A": width * thickness,
        "I_out": I_out,
        "I_in": I_in,
        "J": J,
        "S_out": I_out / (thickness / 2),   # section modulus, out-of-plane bending
        "S_in": I_in / (width / 2),         # section modulus, in-plane bending
        "J_over_b": J / b,                  # torsion: max shear stress is about T / (J / b)
    }


def element_stiffness(E, G, L, sec):
    """12 x 12 stiffness matrix of one beam in its own axes:
    x along the beam, y in the plane of the flexure, z along the mirror axis."""
    k = np.zeros((12, 12))
    # stretching along the beam
    k[0, 0] = k[6, 6] = E * sec["A"] / L
    k[0, 6] = -E * sec["A"] / L
    # twisting about the beam
    k[3, 3] = k[9, 9] = G * sec["J"] / L
    k[3, 9] = -G * sec["J"] / L
    # bending in the plane (moves v, rotates rz)
    I = sec["I_in"]
    k[1, 1] = k[7, 7] = 12 * E * I / L**3
    k[1, 7] = -12 * E * I / L**3
    k[1, 5] = k[1, 11] = 6 * E * I / L**2
    k[5, 7] = k[7, 11] = -6 * E * I / L**2
    k[5, 5] = k[11, 11] = 4 * E * I / L
    k[5, 11] = 2 * E * I / L
    # bending out of the plane (moves w, rotates ry); some signs flip compared with above
    I = sec["I_out"]
    k[2, 2] = k[8, 8] = 12 * E * I / L**3
    k[2, 8] = -12 * E * I / L**3
    k[2, 4] = k[2, 10] = -6 * E * I / L**2
    k[4, 8] = k[8, 10] = 6 * E * I / L**2
    k[4, 4] = k[10, 10] = 4 * E * I / L
    k[4, 10] = 2 * E * I / L
    # we only filled the upper triangle; copy it to the lower triangle
    return k + np.triu(k, 1).T


def element_mass(rho, L, sec):
    """12 x 12 mass matrix of one beam (standard 'consistent' mass matrix)."""
    m = np.zeros((12, 12))
    Ip = sec["I_out"] + sec["I_in"]
    m[0, 0] = m[6, 6] = 1 / 3
    m[0, 6] = 1 / 6
    m[3, 3] = m[9, 9] = Ip / (3 * sec["A"])
    m[3, 9] = Ip / (6 * sec["A"])
    # in-plane bending
    m[1, 1] = m[7, 7] = 156 / 420
    m[1, 7] = 54 / 420
    m[1, 5] = 22 * L / 420
    m[1, 11] = -13 * L / 420
    m[5, 7] = 13 * L / 420
    m[7, 11] = -22 * L / 420
    m[5, 5] = m[11, 11] = 4 * L**2 / 420
    m[5, 11] = -3 * L**2 / 420
    # out-of-plane bending (signs flip)
    m[2, 2] = m[8, 8] = 156 / 420
    m[2, 8] = 54 / 420
    m[2, 4] = -22 * L / 420
    m[2, 10] = 13 * L / 420
    m[4, 8] = -13 * L / 420
    m[8, 10] = 22 * L / 420
    m[4, 4] = m[10, 10] = 4 * L**2 / 420
    m[4, 10] = -3 * L**2 / 420
    total_mass = rho * sec["A"] * L
    return total_mass * (m + np.triu(m, 1).T)


def rotation_matrix(p1, p2):
    """12 x 12 matrix that turns global x, y, z into the beam's own axes."""
    x_axis = (p2 - p1) / np.linalg.norm(p2 - p1)
    up = np.array([0.0, 0.0, 1.0])            # the mirror axis
    if abs(x_axis[2]) > 0.9:                  # beam almost parallel to z: use y instead
        up = np.array([0.0, 1.0, 0.0])
    y_axis = np.cross(up, x_axis)
    y_axis = y_axis / np.linalg.norm(y_axis)
    z_axis = np.cross(x_axis, y_axis)
    R = np.vstack([x_axis, y_axis, z_axis])
    return np.kron(np.eye(4), R)              # same 3x3 rotation for all 4 groups of 3 DOFs


# 2. The whole flexure
def build_flexure(p):
    """Make the nodes and beam elements for all the springs.

    Each spring is a set of arcs (beams) at different radii, joined at alternate ends by
    short radial connectors. It starts at the outer ring and ends at the inner ring.

    Returns:
      nodes        array of (x, y, z) positions; node 0 is the hub at the ring center
      elements     list of (node_a, node_b) pairs
      fixed_nodes  nodes attached to the outer ring
      hub_nodes    nodes attached to the inner ring
    """
    n_springs = int(p["n_springs"])
    n_beams = int(p["n_beams"])
    n_seg = int(p.get("n_seg", 8))                     # elements per arc
    pitch = (p["r_outer"] - p["r_inner"]) / n_beams
    radii = [p["r_outer"] - (k + 0.5) * pitch for k in range(n_beams)]   # outermost arc first
    span = p["fill"] * 2 * np.pi / n_springs           # angle covered by each spring's arcs

    nodes = [np.zeros(3)]                              # node 0 = hub
    elements = []
    fixed_nodes = []
    hub_nodes = []

    def add_node(r, angle):
        nodes.append(np.array([r * np.cos(angle), r * np.sin(angle), 0.0]))
        return len(nodes) - 1

    for i in range(n_springs):
        center = 2 * np.pi * i / n_springs
        start_angle = center - span / 2
        end_angle = center + span / 2
        if p.get("alternate", True) and i % 2 == 1:    # mirror every other spring
            start_angle, end_angle = end_angle, start_angle

        previous = add_node(p["r_outer"], start_angle)  # attached to the outer ring
        fixed_nodes.append(previous)
        angle = start_angle
        for r in radii:
            first = add_node(r, angle)
            elements.append((previous, first))          # radial connector
            if angle == start_angle:
                other_end = end_angle
            else:
                other_end = start_angle
            last = first
            for s in range(1, n_seg + 1):               # the arc itself
                a = angle + (other_end - angle) * s / n_seg
                new = add_node(r, a)
                elements.append((last, new))
                last = new
            previous = last
            angle = other_end
        hub = add_node(p["r_inner"], angle)             # attached to the inner ring
        elements.append((previous, hub))
        hub_nodes.append(hub)
    return np.array(nodes), elements, fixed_nodes, hub_nodes


def assemble(nodes, elements, mat, sec):
    """Add up all element matrices into the global stiffness K and mass M (sparse)."""
    n = len(nodes) * DOF
    rows, cols, k_values, m_values = [], [], [], []
    for a, b in elements:
        L = np.linalg.norm(nodes[b] - nodes[a])
        T = rotation_matrix(nodes[a], nodes[b])
        k_global = T.T @ element_stiffness(mat["E"], mat["G"], L, sec) @ T
        m_global = T.T @ element_mass(mat["rho"], L, sec) @ T
        dofs = list(range(a * DOF, (a + 1) * DOF)) + list(range(b * DOF, (b + 1) * DOF))
        r, c = np.meshgrid(dofs, dofs, indexing="ij")
        rows.append(r.ravel())
        cols.append(c.ravel())
        k_values.append(k_global.ravel())
        m_values.append(m_global.ravel())
    rows = np.concatenate(rows)
    cols = np.concatenate(cols)
    K = sp.coo_matrix((np.concatenate(k_values), (rows, cols)), shape=(n, n)).tocsr()
    M = sp.coo_matrix((np.concatenate(m_values), (rows, cols)), shape=(n, n)).tocsr()
    return K, M


def rigid_hub_matrix(n_nodes, fixed_nodes, hub_nodes, nodes):
    """Matrix P that builds all node movements from the 'free' ones: u_all = P @ u_free.
      - fixed nodes (outer ring) do not move
      - hub nodes (inner ring) move as a rigid body with node 0
      - every other node moves freely
    The reduced system is then K_red = P.T @ K @ P."""
    fixed_nodes = set(fixed_nodes)
    hub_nodes = set(hub_nodes)
    free = [k for k in range(1, n_nodes) if k not in fixed_nodes and k not in hub_nodes]
    column = {0: 0}                       # node 0 (hub) comes first
    for c, k in enumerate(free, start=1):
        column[k] = c
    rows, cols, values = [], [], []
    for k in [0] + free:
        for d in range(DOF):
            rows.append(k * DOF + d)
            cols.append(column[k] * DOF + d)
            values.append(1.0)
    for k in hub_nodes:
        # rigid body: u_node = u_hub + rotation x r,  rotation_node = rotation_hub
        r = nodes[k] - nodes[0]
        cross = np.array([[0, -r[2], r[1]], [r[2], 0, -r[0]], [-r[1], r[0], 0]])
        block = np.block([[np.eye(3), -cross], [np.zeros((3, 3)), np.eye(3)]])
        a_list, b_list = np.nonzero(block)
        for a, b in zip(a_list, b_list):
            rows.append(k * DOF + a)
            cols.append(b)
            values.append(block[a, b])
    n_free = (len(free) + 1) * DOF
    return sp.coo_matrix((values, (rows, cols)), shape=(n_nodes * DOF, n_free)).tocsr()


def element_stresses(nodes, elements, u, mat, sec):
    """Conservative von Mises stress estimate at both ends of every element [Pa]."""
    stresses = np.zeros(len(elements))
    for e, (a, b) in enumerate(elements):
        L = np.linalg.norm(nodes[b] - nodes[a])
        T = rotation_matrix(nodes[a], nodes[b])
        u_element = u[list(range(a * DOF, (a + 1) * DOF)) + list(range(b * DOF, (b + 1) * DOF))]
        forces = element_stiffness(mat["E"], mat["G"], L, sec) @ (T @ u_element)
        worst = 0.0
        for start in (0, 6):              # both ends of the beam
            axial = forces[start]
            torque = forces[start + 3]
            moment_out = forces[start + 4]
            moment_in = forces[start + 5]
            sigma = abs(axial) / sec["A"] + abs(moment_out) / sec["S_out"] + abs(moment_in) / sec["S_in"]
            tau = abs(torque) / sec["J_over_b"]
            worst = max(worst, np.sqrt(sigma**2 + 3 * tau**2))
        stresses[e] = worst
    return stresses


# 3. Main function: analyze one design
def analyze(p, n_modes=6):
    """Analyze one flexure. p is a dictionary with (SI units):
      n_springs, n_beams, width, thickness, fill (fraction of each spring's sector used),
      r_inner, r_outer, E, nu, rho, stroke, mirror_mass, and optionally n_seg, alternate.

    Returns stiffness seen by the mirror, peak stress at the full stroke, and natural frequencies."""
    sec = section_properties(p["width"], p["thickness"])
    mat = {"E": p["E"], "G": p["E"] / (2 * (1 + p["nu"])), "rho": p["rho"]}
    nodes, elements, fixed_nodes, hub_nodes = build_flexure(p)
    K, M = assemble(nodes, elements, mat, sec)
    P = rigid_hub_matrix(len(nodes), fixed_nodes, hub_nodes, nodes)
    K_red = (P.T @ K @ P).tocsc()
    M_red = (P.T @ M @ P).tolil()

    # add the mirror + inner ring (a disk) to the hub node
    m = p["mirror_mass"]
    R = p["r_inner"]
    hub_mass = [m, m, m, m * R**2 / 4, m * R**2 / 4, m * R**2 / 2]
    for d in range(6):
        M_red[d, d] += hub_mass[d]
    M_red = M_red.tocsc()

    # Stiffness seen by the mirror: push the hub with a unit force (or moment) in each of
    # the 6 directions, see how far it moves (compliance C), then invert to get stiffness.
    solver = spla.splu(K_red)
    unit_loads = np.zeros((K_red.shape[0], 6))
    unit_loads[0:6, 0:6] = np.eye(6)
    U = solver.solve(unit_loads)
    C = U[0:6, 0:6]
    K6 = np.linalg.inv((C + C.T) / 2)

    # Static case: the axial force that moves the mirror the full stroke, and the stress it causes
    force = p["stroke"] / C[2, 2]
    u_all = P @ (U[:, 2] * force)
    peak_stress = element_stresses(nodes, elements, u_all, mat, sec).max()

    # Modal case: lowest natural frequencies. The fast sparse solver can fail when two
    # frequencies are almost equal, so fall back to the slower dense solver if it does.
    try:
        values, vectors = spla.eigsh(K_red, k=n_modes, M=M_red, sigma=0.0, which="LM",
                                     ncv=min(K_red.shape[0] - 1, max(4 * n_modes, 40)), maxiter=3000)
    except (spla.ArpackNoConvergence, spla.ArpackError):
        values, vectors = sla.eigh(K_red.toarray(), M_red.toarray(), subset_by_index=[0, n_modes - 1])
    order = np.argsort(values)
    values = values[order]
    vectors = vectors[:, order]
    frequencies = np.sqrt(np.clip(values, 0, None)) / (2 * np.pi)

    # name each mode by the hub direction that moves most (rotations scaled by R)
    names = ["x", "y", "z", "tilt_x", "tilt_y", "twist_z"]
    shapes = []
    for k in range(n_modes):
        hub_motion = vectors[0:6, k] * np.array([1, 1, 1, R, R, R])
        shapes.append(names[int(np.argmax(np.abs(hub_motion)))])

    return {
        "k_axial": K6[2, 2],            # [N/m]
        "k_lateral": K6[0, 0],          # [N/m]
        "k_tilt": K6[3, 3],             # [N*m/rad]
        "stress_MPa": peak_stress / 1e6,
        "f1_Hz": frequencies[0],
        "first_mode": shapes[0],        # "z" means the first mode is axial (what we want)
        "modes_Hz": [round(float(f), 1) for f in frequencies],
        "mode_shapes": shapes,
    }


# 4. Check against hand calculations (run: python beam_model.py)
def hand_calculation_check():
    """A straight steel cantilever, 20 mm long, 0.4 x 0.5 mm, split into 20 elements."""
    L, width, thickness, n_el = 20e-3, 0.4e-3, 0.5e-3, 20
    E, nu, rho = 197e9, 0.27, 7800.0
    sec = section_properties(width, thickness)
    mat = {"E": E, "G": E / (2 * (1 + nu)), "rho": rho}
    nodes = np.array([[L * i / n_el, 0.0, 0.0] for i in range(n_el + 1)])
    elements = [(i, i + 1) for i in range(n_el)]
    K, M = assemble(nodes, elements, mat, sec)
    K = K.toarray()
    M = M.toarray()
    tip = n_el * DOF

    def tip_stiffness(fixed_dofs):
        """Push the tip along z with 1 N; stiffness = 1 / deflection."""
        keep = [d for d in range(K.shape[0]) if d not in fixed_dofs]
        load = np.zeros(len(keep))
        load[keep.index(tip + 2)] = 1.0
        u = np.linalg.solve(K[np.ix_(keep, keep)], load)
        return 1.0 / u[keep.index(tip + 2)]

    root = list(range(DOF))                     # root fully clamped
    I = sec["I_out"]
    checks = []
    checks.append(("cantilever stiffness 3EI/L^3", 3 * E * I / L**3, tip_stiffness(root)))
    checks.append(("fixed-guided stiffness 12EI/L^3", 12 * E * I / L**3,
                   tip_stiffness(root + [tip + 3, tip + 4, tip + 5])))
    keep = list(range(DOF, K.shape[0]))
    first = sla.eigh(K[np.ix_(keep, keep)], M[np.ix_(keep, keep)], subset_by_index=[0, 0])[0][0]
    I_min = min(sec["I_out"], sec["I_in"])      # first mode bends about the weaker axis
    f_hand = 1.8751**2 / (2 * np.pi) * np.sqrt(E * I_min / (rho * sec["A"] * L**4))
    checks.append(("first bending frequency", f_hand, np.sqrt(first) / (2 * np.pi)))
    print(f"{'check':34s} {'hand calc':>12s} {'beam model':>12s} {'error':>9s}")
    for name, hand, model in checks:
        print(f"{name:34s} {hand:12.5g} {model:12.5g} {100 * (model / hand - 1):+8.4f}%")


if __name__ == "__main__":
    hand_calculation_check()