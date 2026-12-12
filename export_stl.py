"""Export flexure designs from geometry_generator to STL for 3D printing.

pyvcad has no surface-mesh exporter, so this samples the design's signed distance field
(fillets included) on a fine 2D grid at the plate mid-plane, traces the zero contour,
and extrudes that outline to the plate thickness. The part is a constant-thickness plate,
so the extrusion is exact up to the sampling resolution.

Output is in native units [mm]; scale in the slicer.

Extra dependencies (not in the Pipfile): shapely, mapbox_earcut
    pipenv run pip install shapely mapbox_earcut
"""

import math
import os
import struct
import sys
import time

import contourpy
import numpy as np
import mapbox_earcut as earcut
import pyvcad as pv
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from geometry_generator import generate_geometry

# Fixed geometry from geometry_generator.generate_geometry [mm]
INNER_ID, INNER_OD, OUTER_ID, OUTER_OD = 28.0, 31.0, 42.0, 45.0
PLATE_T = 1.0

GRID = 0.01         # SDF sampling pitch [mm]
SIMPLIFY_TOL = 0.002  # outline simplification tolerance [mm]

# (label, n_springs, n_beams, beam_thickness, beam_arc_length, connector_thickness)
DESIGNS = [
    ("A_9sp_1b_t0.9_arc35_c0.4",   9, 1, 0.9, 35, 0.4),
    ("B_12sp_9b_t0.3_arc11_c0.5", 12, 9, 0.3, 11, 0.5),
    ("C_18sp_9b_t0.3_arc12_c0.4", 18, 9, 0.3, 12, 0.4),
]


def ring_sdf(r):
    """Analytic SDF of the two fixed rings (negative inside)."""
    inner = np.maximum(INNER_ID / 2 - r, r - INNER_OD / 2)
    outer = np.maximum(OUTER_ID / 2 - r, r - OUTER_OD / 2)
    return np.minimum(inner, outer)


def sample_sdf(root, h=GRID):
    """Sample the mid-plane SDF. Only the spring band is evaluated through pyvcad; the solid
    fixed rings away from any connector are filled in analytically."""
    root.prepare(pv.Vec3(h, h, h), 1.0)
    lim = OUTER_OD / 2 + 0.1
    xs = np.arange(-lim, lim + h / 2, h)
    X, Y = np.meshgrid(xs, xs)
    R = np.hypot(X, Y)
    F = ring_sdf(R)
    band = (R > INNER_OD / 2 - 0.2) & (R < OUTER_ID / 2 + 0.2)
    ev = root.evaluate
    vals = [ev(x, y, 0.0) for x, y in zip(X[band], Y[band])]
    F[band] = np.array([1.0 if v is None else v for v in vals])
    return xs, F


def outline_polygons(xs, F):
    """Filled contour of F < 0 -> list of shapely Polygons (exterior CCW, holes CW)."""
    gen = contourpy.contour_generator(xs, xs, F, fill_type=contourpy.FillType.OuterOffset)
    polys = []
    for pts, offs in zip(*gen.filled(-1e9, 0.0)):
        rings = [pts[offs[i]:offs[i + 1]] for i in range(len(offs) - 1)]
        p = Polygon(rings[0], rings[1:]).simplify(SIMPLIFY_TOL, preserve_topology=True)
        if p.area > 1e-4:
            polys.append(orient(p, 1.0))
    return polys


def extrude(poly, t=PLATE_T):
    """Watertight triangle soup (N,3,3) for poly extruded from z=-t/2 to z=+t/2."""
    rings = [np.asarray(poly.exterior.coords)[:-1]] + [np.asarray(i.coords)[:-1] for i in poly.interiors]
    verts = np.vstack(rings)
    ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    tri = np.asarray(earcut.triangulate_float64(verts, ends)).reshape(-1, 3)
    # Make every cap triangle CCW in XY
    a, b, c = verts[tri[:, 0]], verts[tri[:, 1]], verts[tri[:, 2]]
    cw = ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])) < 0
    tri[cw] = tri[cw][:, ::-1]

    z0, z1 = -t / 2, t / 2
    top = np.dstack([verts[tri], np.full(tri.shape, z1)])
    bot = np.dstack([verts[tri[:, ::-1]], np.full(tri.shape, z0)])
    walls = []
    for r in rings:  # exterior CCW, holes CW -> right-hand normal points out of the material
        p, q = r, np.roll(r, -1, axis=0)
        p0, q0 = np.c_[p, np.full(len(p), z0)], np.c_[q, np.full(len(q), z0)]
        p1, q1 = np.c_[p, np.full(len(p), z1)], np.c_[q, np.full(len(q), z1)]
        walls.append(np.stack([p0, q0, q1], axis=1))
        walls.append(np.stack([p0, q1, p1], axis=1))
    return np.concatenate([top, bot] + walls)


def write_stl(path, tris, name):
    tris = tris.astype(np.float32)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
    rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, tris
    with open(path, "wb") as f:
        f.write(name.encode()[:80].ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        rec.tofile(f)


def is_watertight(tris):
    """Every undirected edge shared by exactly two triangles, in opposite directions."""
    v = np.round(tris.reshape(-1, 3), 6)
    _, idx = np.unique(v, axis=0, return_inverse=True)
    idx = idx.reshape(-1, 3)
    e = np.concatenate([idx[:, [0, 1]], idx[:, [1, 2]], idx[:, [2, 0]]])
    fwd = {tuple(x) for x in e}
    return len(fwd) == len(e) and all((b, a) in fwd for a, b in fwd)


def export_design(label, n_springs, n_beams, beam_t, arc, conn_t, out_dir):
    t0 = time.time()
    root = generate_geometry(n_beams, beam_t, n_springs, arc, conn_t)
    if root is None:
        print(f"{label}: invalid parameter combination, skipped")
        return
    xs, F = sample_sdf(root)
    polys = outline_polygons(xs, F)
    tris = np.concatenate([extrude(p) for p in polys])
    path = os.path.join(out_dir, f"{label}.stl")
    write_stl(path, tris, label)
    area = sum(p.area for p in polys)
    print(f"{label}: {len(polys)} body, {len(tris)} tris, area {area:.2f} mm^2, "
          f"watertight={is_watertight(tris)}, {time.time() - t0:.0f}s -> {path}")


if __name__ == "__main__":
    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stl_exports")
    os.makedirs(out_dir, exist_ok=True)
    only = sys.argv[1:]
    for d in DESIGNS:
        if not only or any(d[0].startswith(s) for s in only):
            export_design(*d, out_dir)
