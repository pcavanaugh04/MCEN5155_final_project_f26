# Geometry generator
# generate a computational mesh based on input design parameters 
"""
Generate a geometry based on the following input parameters:
- Number of beams: (Odd integer between 1 and 9)
- Beam Thickness: (continuous variable between 0.3mm, constrained by number of beams. Genetic alg
                    selects based on increments of 0.2mm)
- Number of springs (Integer in multiples of 3, max number 24)
- Arc Length (continuous variable min 10 deg, max based on number of springs)
- connector thickness - (continous variable betweek 0.3mm, beam thickness x*2)

Creation scheme:

Evaluate boundaries for parameters, determine if combination is invalid
Generate geometry
Export as mesh - need sim team to do a mesh refinement study

Eventually this script will need to be callable with proper input/output formats. I'll let claude do that 
once the structure is in place

"""

import math
import os
import pyvcad as pv
import pyvcad_rendering as viz
import pyvcad_compilers as pvc

def generate_annulus(id: float, od: float, thickness): 
    # generate a circular annulus of specified ID and OD and thickness
    center = pv.Vec3(0, 0, 0)
    pos_circle = pv.Cylinder(center, od/2, thickness)
    neg_circle = pv.Cylinder(center, id/2, thickness)
    diff = pv.Difference(pos_circle, neg_circle)
    return(diff)

def generate_preserve_slice(side_length: float, opening_angle: float, thickness: float):
    # Generate an isosceles triangular prism: apex at the origin, two equal sides of
    # length side_length separated by opening_angle [deg], bisected by the +X axis.
    # Extruded symmetrically about z=0 to match pv.Cylinder (which is centered in z).
    # NOTE: the far edge is a chord, so it only fully covers radius r if
    #       side_length >= r / cos(opening_angle/2)
    half = math.radians(opening_angle) / 2
    x = side_length * math.cos(half)
    y = side_length * math.sin(half)
    verts = [pv.Vec3(0, 0, 0), pv.Vec3(x, -y, 0), pv.Vec3(x, y, 0)]  # CCW -> +Z normal
    return pv.PolygonExtrude(verts, thickness, True)

def translate_and_rotate(translation_vector: tuple=(0,0), rotation_vector: tuple=(0,0), axis: tuple=None):
    # Translate and rotate a node in the xy plane with speicfied vectors, if no rotation axis is provided,
    # default to bbox center
    pass

def unpack_bbox(node) -> dict:
    # Unpack the bbox for a node. Return the following properties as dict
    # min_point
    # max_point
    # center
    pass

def generate_connector(r_start: float, length: float, width: float, thickness: float, face_angle: float):
    # Generate a radial rectangular prism spanning r_start -> r_start + length, with one long
    # face lying in the radial plane at face_angle [deg] (a cut face of the preserve slice).
    # face_angle > 0 -> body sits on the CW side of that plane (inside a slice bisected by +X)
    # face_angle < 0 -> body sits on the CCW side of that plane
    # NOTE: pv.Rotate spins the child about its OWN center, and positive roll is clockwise
    #       viewed from +Z. So: build at the origin, rotate by -face_angle (-> CCW by
    #       face_angle), then translate the center to its final location.
    th = math.radians(face_angle)
    body_offset = -width/2 if face_angle > 0 else width/2  # perpendicular offset from the face plane
    r_mid = r_start + length/2
    cx = r_mid*math.cos(th) - body_offset*math.sin(th)
    cy = r_mid*math.sin(th) + body_offset*math.cos(th)
    prism = pv.RectPrism(pv.Vec3(0, 0, 0), pv.Vec3(length, width, thickness))
    return pv.Translate(cx, cy, 0, pv.Rotate(0, 0, -face_angle, prism))

def filleted_union(children, radius: float, trim):
    """Union children with constant-radius fillets in the concave corners BETWEEN children,
    then intersect (sharp) with trim to remove what the 3D blend adds elsewhere: bulges on the
    coplanar plate faces (z = +-t/2) and at seams where two children's faces are coplanar.
    Corners inside a single child stay sharp, so group shapes that must not blend together
    (e.g. all rings) into one child. radius <= 0 gives a plain sharp union."""
    if radius <= 0:
        return pv.BBoxUnion(list(children))
    blended = pv.Union(list(children), blend_radius=radius, profile=pv.BlendProfile.circular)
    return pv.Intersection(blended, trim)

def plate_slab(thickness: float, half_width: float = 100.0):
    # Slab covering the whole part in XY, exactly the plate thickness in Z (centered on z=0)
    return pv.RectPrism(pv.Vec3(0, 0, 0), pv.Vec3(2*half_width, 2*half_width, thickness))

def circular_pattern(seed, n_instances, centerpoint=(0, 0, 0)):
    # Pattern seed n_instances times evenly about the Z axis through centerpoint
    return pv.PolarArray(n_instances, seed, pv.Vec3(0, 0, 1), pv.Vec3(*centerpoint))

def export_mesh(output_dir, node, file_prefix="ring_mesh_tet_fine",
                mesh_size=0.1, facet_distance=None):
    """Export node as a C3D4 tet mesh in Abaqus .inp format.

    mesh_size sets both the surface facet size and the volume cell size [mm].
    facet_distance (surface approximation error) defaults to mesh_size/2.
    Returns (inp_path, node_count, element_count).
    """
    high_generic_settings = pvc.SimulationCompilerSettings()
    high_generic_settings.output_directory = str(output_dir)
    high_generic_settings.file_prefix = file_prefix
    high_generic_settings.backend = pvc.SimulationBackend.ABAQUS_INP
    high_generic_settings.mesh_kind = pvc.SimulationMeshKind.TET
    high_generic_settings.random_seed = 42
    # high_generic_settings.material_defs = materials

    high_tet_settings = pvc.SimulationTetFixedMeshSettings()
    high_tet_settings.facet_size = mesh_size
    high_tet_settings.facet_distance = facet_distance if facet_distance is not None else mesh_size / 2
    high_tet_settings.cell_size = mesh_size
    high_generic_settings.tet_fixed_settings = high_tet_settings

    compiler = pvc.SimulationCompiler(node, high_generic_settings)
    compiler.compile()
    inp_path = os.path.join(str(output_dir), file_prefix + ".inp")
    return inp_path, compiler.node_count(), compiler.element_count()

# room for more UDFs

# ===================================================
# TODO: Input structure for design parameters
# ===================================================

# Specify input design parameters
n_beams = 3
beam_thickness = 0.5
n_springs = 12  # Number of springs in pattern
beam_arc_length = 25  # Arc length of one spring instance [deg]
connector_thickness = 0.3

FILLET_RADIUS = 0.15  # [mm] concave-corner fillet, matched to wire EDM dimensional precision


def generate_geometry(n_beams,
                      beam_thickness,
                      n_springs,
                      beam_arc_length,
                      connector_thickness,
                      export=False,
                      render=False,
                      seed_only=False,
                      fillet_radius=FILLET_RADIUS):
    """Wrapped generation function to allow for easy parameterization and calling from other scripts.
    
    Args:
        n_beams (int): Number of beams (odd integer between 1 and 9)
        beam_thickness (float): Thickness of beams (continuous variable between 0.3mm, constrained by number of beams)
        n_springs (int): Number of springs in pattern (integer in multiples of 3, max number 24)
        beam_arc_length (float): Arc length of one spring instance [deg] (continuous variable min 10 deg, max based on number of springs)
        connector_thickness (float): Thickness of connectors (continuous variable between 0.3mm, beam thickness x*2)
        export (bool, optional): Whether to export the generated geometry as a mesh. Defaults to False.
        render (bool, optional): Whether to render the generated geometry. Defaults to False.
        seed_only (bool, optional): Return only one unpatterned spring (connectors include the stubs
            that extend into the fixed rings), without the fixed rings. Short arcs of the fixed
            rings (inside r <= inner_od/2 and r >= outer_id/2) are included so the connector-to-
            ring fillets exist; the single-spring model treats that material as rigid. Defaults to False.
        fillet_radius (float, optional): Radius [mm] of the fillets in every concave corner
            where a connector meets a beam ring or fixed ring. 0 gives sharp corners.
            Defaults to FILLET_RADIUS (0.15 mm, wire EDM precision).
    """
    
    # Generate fixed constraints
    inner_id = 28  # ID of inner fixed ring [mm]
    inner_od = 31  # OD of inner fixed ring [mm]
    outer_id = 42  # ID of outer fixed ring [mm]
    outer_od = 45  # OD of outer fixed ring [mm]
    min_spring_spacing = 5  # Minimum spacing between adjacent edges of spring pattern [deg]
    plate_thickness = 1  # [mm]
    gap_width = outer_id - inner_od  # [mm]
    min_beam_spacing = 0.2  # [mm]
    # Extrusion height used while BUILDING the shapes. With fillets, everything is built tall and
    # trimmed to plate_thickness at the end: the blend reacts to any two children that both read
    # "within fillet_radius", and bounded SDFs (Difference/Intersection, e.g. inside an annulus
    # hole) read only the distance to the nearest plate face near z = +-t/2. Built at plate
    # thickness, that filled thin false-solid films just inside both plate faces.
    build_t = plate_thickness + 10.0 if fillet_radius > 0 else plate_thickness
    inner_boundary = generate_annulus(inner_id, inner_od, build_t)
    outer_boundary = generate_annulus(outer_id, outer_od, build_t)

    # define base geometry for beam pattern (all values below are RADII)
    # Treat the fixed rings as virtual beams of beam_thickness, so their "centerlines" sit
    # beam_thickness/2 inside their faces. That way all n_beams+1 gaps (including the ones
    # against the fixed rings) have the same clear width, beam_spacing - beam_thickness.
    gap_center_bounds = (inner_od/2 - beam_thickness/2, outer_id/2 + beam_thickness/2)  # [mm] radii
    beam_spacing = (gap_center_bounds[1] - gap_center_bounds[0]) / (n_beams + 1)  # radial pitch [mm]
    print(f"Gap center bounds (radius): {gap_center_bounds}")
    print(f"beam spacing (radial pitch): {beam_spacing:0.3f}")
    # Centerline radii: index 0 = inner fixed ring, 1..n_beams = beam rings, n_beams+1 = outer fixed ring
    centerline_radii = [gap_center_bounds[0] + i*beam_spacing for i in range(n_beams + 2)]
    beam_ring_bounds = [(r - beam_thickness/2, r + beam_thickness/2) for r in centerline_radii[1:-1]]  # (ir, or)

    pattern_spacing_deg = 360 / n_springs


    # Check if thickness/n beams combo is valid
    if beam_spacing < (beam_thickness + min_beam_spacing):
        print("ERROR: Beam thickness and spacing create invalid geometry combo!!!!")
        return

    # Check if arc_length/n_springs combo is valid
    if min_spring_spacing > (pattern_spacing_deg - beam_arc_length):
        print("ERROR: Arc length and spring spacing create invalid geometry combo!!!!")
        return
    # =====================================================
    # Generate spring pattern seed
    # =====================================================
    rings = pv.BBoxUnion()
    # Generate beam ring geometry
    for ir, outr in beam_ring_bounds:
        new_ring = generate_annulus(2*ir, 2*outr, build_t)  # generate_annulus takes diameters
        rings.add_child(new_ring)

    # Genereate preserve region for ring slice
    slice_side_length = (outer_id / 2) / math.cos(math.radians(beam_arc_length) / 2)  # chord clears outer_id
    preserve = generate_preserve_slice(slice_side_length, beam_arc_length, build_t)
    ring_slices = pv.Intersection(rings, preserve)

    # Generate beam connectors: one per gap, centerline to centerline, alternating sides
    # starting on the left (+Y / CCW cut face) at the inner fixed ring. n_beams is odd, so
    # there are an even number of connectors and the last one (to the outer ring) is on the right.
    connectors = pv.BBoxUnion()
    for i in range(n_beams + 1):
        side = 1 if i % 2 == 0 else -1  # +1 = left (+Y face), -1 = right (-Y face)
        connector = generate_connector(centerline_radii[i], beam_spacing, connector_thickness,
                                    build_t, side * beam_arc_length / 2)
        connectors.add_child(connector)

    # Fillets, stage 1: connector <-> beam ring corners. Rings are one child and connectors the
    # other, so only ring/connector corners blend (ring-to-ring gaps stay sharp). Trimmed back to
    # the spring wedge (connector outer faces are flush with it), which removes the blend's bulges
    # at the coplanar ring-end/connector seams. Thickness is trimmed at the end (plate slab).
    trim_side = (outer_od / 2 + 1) / math.cos(math.radians(beam_arc_length) / 2)  # clears outer stubs
    spring_wedge = generate_preserve_slice(trim_side, beam_arc_length, build_t)
    seed = filleted_union([ring_slices, connectors], fillet_radius, spring_wedge)

    slab = plate_slab(plate_thickness)
    if seed_only:
        # Single unpatterned spring for the single-spring simulation model. Short arcs of the
        # fixed rings (extending ~1 mm past each wedge face) give the connector stubs something
        # to fillet into; they lie at r <= inner_od/2 and r >= outer_id/2, i.e. inside the
        # material the single-spring model treats as rigid.
        margin_deg = math.degrees(1.0 / (inner_od / 2))
        arc_half = math.radians(beam_arc_length / 2 + margin_deg)
        arc_wedge = generate_preserve_slice((outer_id / 2 + 1.5) / math.cos(arc_half),
                                            beam_arc_length + 2 * margin_deg, build_t)
        fixed_arcs = pv.Intersection(
            pv.BBoxUnion([generate_annulus(inner_od - 1.0, inner_od, build_t),
                          generate_annulus(outer_id, outer_id + 1.0, build_t)]),
            arc_wedge)
        root = filleted_union([fixed_arcs, seed], fillet_radius, slab)
        mesh_prefix = "seed_mesh_tet_fine"
    else:
        # perform circular pattern
        pattern = circular_pattern(seed, n_springs)

        # Fillets, stage 2: connector <-> fixed ring corners (both sides of every connector)
        root = filleted_union([pv.BBoxUnion([inner_boundary, outer_boundary]), pattern],
                              fillet_radius, slab)
        mesh_prefix = "ring_mesh_tet_fine"

    # Shared by both paths (seed_only used to return before reaching this)
    if export:
        mesh_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "meshes")
        os.makedirs(mesh_dir, exist_ok=True)
        inp_path, n_nodes, n_elems = export_mesh(mesh_dir, root, file_prefix=mesh_prefix)
        print(f"Exported {n_nodes} nodes / {n_elems} elements to {inp_path}")

    if render:
        viz.Render(root)

    return root

if __name__ == "__main__":
    # Specify input design parameters
    n_beams = 7
    beam_thickness = 0.3
    n_springs = 18  # Number of springs in pattern
    beam_arc_length = 10  # Arc length of one spring instance [deg]
    connector_thickness = 0.5

    generate_geometry(n_beams, beam_thickness, n_springs,
                                    beam_arc_length, connector_thickness,
                                    render=True, seed_only=False, export=False)
    