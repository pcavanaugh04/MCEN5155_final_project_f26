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

def circular_pattern(seed, n_instances, centerpoint=(0, 0, 0)):
    # Pattern seed n_instances times evenly about the Z axis through centerpoint
    return pv.PolarArray(n_instances, seed, pv.Vec3(0, 0, 1), pv.Vec3(*centerpoint))

def export_mesh(output_dir, node, file_prefix="ring_mesh_tet_high",
                mesh_size=0.2, facet_distance=None):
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


def generate_geometry(n_beams,
                      beam_thickness,
                      n_springs,
                      beam_arc_length,
                      connector_thickness,
                      export=False,
                      render=False,
                      seed_only=False):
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
            that extend into the fixed rings), without the fixed rings. Defaults to False.
    """
    
    # Generate fixed constraints
    root = pv.BBoxUnion()
    inner_id = 28  # ID of inner fixed ring [mm]
    inner_od = 31  # OD of inner fixed ring [mm]
    outer_id = 42  # ID of outer fixed ring [mm]
    outer_od = 45  # OD of outer fixed ring [mm]
    min_spring_spacing = 5  # Minimum spacing between adjacent edges of spring pattern [deg]
    plate_thickness = 1  # [mm]
    gap_width = outer_id - inner_od  # [mm]
    min_beam_spacing = 0.2  # [mm]
    inner_boundary = generate_annulus(inner_id, inner_od, plate_thickness)
    outer_boundary = generate_annulus(outer_id, outer_od, plate_thickness)
    root.add_child(inner_boundary)
    root.add_child(outer_boundary)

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
    seed = pv.BBoxUnion()
    # Generate beam ring geometry
    for ir, outr in beam_ring_bounds:
        new_ring = generate_annulus(2*ir, 2*outr, plate_thickness)  # generate_annulus takes diameters
        seed.add_child(new_ring)

    # Genereate preserve region for ring slice
    slice_side_length = (outer_id / 2) / math.cos(math.radians(beam_arc_length) / 2)  # chord clears outer_id
    preserve = generate_preserve_slice(slice_side_length, beam_arc_length, plate_thickness)
    seed = pv.Intersection(seed, preserve)

    # Generate beam connectors: one per gap, centerline to centerline, alternating sides
    # starting on the left (+Y / CCW cut face) at the inner fixed ring. n_beams is odd, so
    # there are an even number of connectors and the last one (to the outer ring) is on the right.
    seed_union = pv.BBoxUnion()
    seed_union.add_child(seed)
    for i in range(n_beams + 1):
        side = 1 if i % 2 == 0 else -1  # +1 = left (+Y face), -1 = right (-Y face)
        connector = generate_connector(centerline_radii[i], beam_spacing, connector_thickness,
                                    plate_thickness, side * beam_arc_length / 2)
        seed_union.add_child(connector)
    seed = seed_union

    if seed_only:
        # Single unpatterned spring (no fixed rings) for the single-spring simulation model
        if render:
            viz.Render(seed)
        return seed

    # perform circular pattern
    seed = circular_pattern(seed, n_springs)

    root.add_child(seed)

    if export:
        export_mesh("C:/Users/patri/GitRepos/MCEN5155_final_project_f26/meshes", root)

    if render:
        viz.Render(root)

    return root

if __name__ == "__main__":
    # Specify input design parameters
    n_beams = 5
    beam_thickness = 0.5
    n_springs = 6  # Number of springs in pattern
    beam_arc_length = 50  # Arc length of one spring instance [deg]
    connector_thickness = 0.6

    generate_geometry(n_beams,
                      beam_thickness,
                      n_springs,
                      beam_arc_length,
                      connector_thickness,
                      export=False,
                      render=True)
    