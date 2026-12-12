"""DEPRECATED - use flexure_pipeline.py / pipeline_demo.py in the repo root instead.

The pipeline now takes geometry only from the VCAD tet-mesh exporter (pyvcad cannot write
STEP) and writes the Abaqus input directly, without Abaqus/CAE. The material, boundary
conditions, imposed displacements, node budget and fitness metrics below were carried over
to flexure_pipeline.SimSettings unchanged. Kept for reference only.

Evaluate an OpenVCAD flexure STEP solid using Abaqus/CAE (2026LE).

Coordinate system:
    X = axial direction / plate thickness (approximately 0 to 1 mm)
    Y, Z = in-plane lateral directions
    Inner diameter = 28 mm (moving interface, radius 14 mm)
    Outer diameter = 45 mm (fixed interface, radius 22.5 mm)

Units: N, mm, MPa. Ti-6Al-4V modeled as linear elastic.
Outputs: peak axial-load von Mises stress and S=min(kY,kZ)/kX.

Run from an Abaqus Command window, in the directory holding this script and STEP:
    abaqus cae noGUI=evaluate_flexure.py -- AMDS_Flexure.step --workdir run_001 --mesh-mm 0.5

Use a NEW --workdir for each design, to avoid reusing old solver files.
Resulting fitness metrics (Peak von Mises Stress and Stiffness score S) are in json file results.json

CAUTION: MAX_NODES is currently set to 950, low enough for the student version but likely not accurate
"""
from __future__ import print_function

import argparse
import json
import math
import os
import sys
import traceback

from abaqus import mdb
from abaqusConstants import *

import part
import assembly
import material
import section
import mesh
import interaction
import step
import load
import job
import regionToolset

from odbAccess import openOdb

E_MPA = 114000.0
POISSON = 0.34
RADIAL_TOL_MM = 0.15
MIN_RADIAL_NORMAL_COS = 0.95
MIN_CYLINDER_COVERAGE = 0.70
MAX_CYLINDER_COVERAGE = 1.30


def argument_parser():
    parser = argparse.ArgumentParser(description='Abaqus STEP flexure evaluator')
    parser.add_argument('step_file', help='OpenVCAD STEP file (.step or .stp)')
    parser.add_argument('--workdir', default='flexure_run')
    parser.add_argument('--design-id', default='1')
    parser.add_argument('--r-inner', type=float, default=14.0)
    parser.add_argument('--r-outer', type=float, default=22.5)
    parser.add_argument('--axial-mm', type=float, default=0.08)
    parser.add_argument('--lateral-mm', type=float, default=0.01)
    parser.add_argument('--mesh-mm', type=float, default=0.5)
    return parser


def get_cli_args():
    # Abaqus 2026LE can strip the standalone '--' separator and prepend
    # -cae/-noGUI/-tmpdir flags. Start at the actual STEP argument.
    argv = sys.argv
    for index, value in enumerate(argv):
        if value.lower().endswith(('.step', '.stp')):
            return argument_parser().parse_args(argv[index:])
    raise RuntimeError('No STEP file argument found. Arguments: %r' % argv)


def save_json(path, content):
    with open(path, 'w') as handle:
        json.dump(content, handle, indent=2, sort_keys=True)


def find_cylinder_faces(solid_part, radius_mm, x_thickness_mm):
    """Select approximately complete cylinders with axis along global X.

    The circle is in YZ; normals are radial in YZ (not parallel to X).
    The area coverage check rejects empty/partial or accidental selections.
    """
    chosen = []
    details = []
    for face in solid_part.faces:
        point = face.pointOn[0]
        x, y, z = point
        r = math.hypot(y, z)
        if r < 1.0e-10 or abs(r - radius_mm) > RADIAL_TOL_MM:
            continue
        try:
            nx, ny, nz = face.getNormal(point=point)
        except Exception:
            continue
        norm = math.sqrt(nx * nx + ny * ny + nz * nz)
        if norm < 1.0e-10:
            continue
        if abs(nx / norm) > 0.20:
            continue
        cos_radial = abs((ny * y + nz * z) / (norm * r))
        if cos_radial < MIN_RADIAL_NORMAL_COS:
            continue
        area = float(face.getSize(printResults=False))
        chosen.append(face)
        details.append({
            'face_index': int(face.index),
            'point_on_mm': [float(x), float(y), float(z)],
            'area_mm2': area
        })

    if not chosen:
        raise RuntimeError('No matching cylindrical faces at radius %.3f mm '
                           '(axis X, radial plane YZ).' % radius_mm)

    selected_area = 0.0

    for item in details:
        selected_area += item['area_mm2']
        expected_area = 2.0 * math.pi * radius_mm * x_thickness_mm
        
    coverage = selected_area / expected_area
    if not (MIN_CYLINDER_COVERAGE <= coverage <= MAX_CYLINDER_COVERAGE):
        raise RuntimeError('Radius %.3f: selected area %.3f mm2; full '
                           'cylinder area %.3f mm2 (ratio %.3f). '
                           'Check face selection before analysis.' %
                           (radius_mm, selected_area, expected_area, coverage))
    return chosen, details, coverage


def make_baseline(step_file, inner_radius, outer_radius, mesh_size):
    model = mdb.Model(name='BASE_FLEXURE')
    geometry = mdb.openStep(fileName=step_file, scale=1.0)
    solid_part = model.PartFromGeometryFile(
        name='FLEXURE', geometryFile=geometry,
        dimensionality=THREE_D, type=DEFORMABLE_BODY,
        bodyNum=1, combine=False)
    if len(solid_part.cells) != 1:
        raise RuntimeError('Expected exactly one connected solid cell; found %d.' %
                           len(solid_part.cells))

    bounds = solid_part.faces.getBoundingBox()
    x_min = float(bounds['low'][0])
    x_max = float(bounds['high'][0])
    thickness = x_max - x_min
    if thickness <= 1.0e-5:
        raise RuntimeError('STEP has no nonzero thickness in X direction.')

    inner, inner_info, inner_ratio = find_cylinder_faces(
        solid_part, inner_radius, thickness)
    outer, outer_info, outer_ratio = find_cylinder_faces(
        solid_part, outer_radius, thickness)
    inner_ids = set(face.index for face in inner)
    if any(face.index in inner_ids for face in outer):
        raise RuntimeError('Inner and outer face selections overlap.')

    outer_faces = part.FaceArray(outer)
    inner_faces = part.FaceArray(inner)

    solid_part.Set(
        name='OUTER_FIXED',
        faces=outer_faces
    )

    solid_part.Set(
        name='INNER_MOVING',
        faces=inner_faces
    )

    solid_part.Surface(
        name='INNER_SURFACE',
        side1Faces=inner_faces
    )

    material = model.Material(name='Ti-6Al-4V')
    material.Elastic(table=((E_MPA, POISSON),))
    model.HomogeneousSolidSection(name='SOLID_TI64', material='Ti-6Al-4V')
    solid_part.SectionAssignment(
        region=regionToolset.Region(cells=solid_part.cells),
        sectionName='SOLID_TI64')

    solid_part.setMeshControls(regions=solid_part.cells,
                               elemShape=TET, technique=FREE)
    solid_part.setElementType(
        regions=(solid_part.cells,),
        elemTypes=(mesh.ElemType(elemCode=C3D4, elemLibrary=STANDARD),))
    # Adaptive mesh sizing for Abaqus Learning Edition.
    # Leave headroom for the reference point and solver-generated nodes.
    MAX_NODES = 950
    MAX_ATTEMPTS = 24
    current_size = mesh_size
    accepted = False
    mesh_history = []

    for attempt in range(MAX_ATTEMPTS):
        if len(solid_part.elements) > 0:
            solid_part.deleteMesh()

        solid_part.seedPart(
            size=current_size,
            deviationFactor=0.1,
            minSizeFactor=0.1)
        solid_part.generateMesh()

        node_count = len(solid_part.nodes)
        element_count = len(solid_part.elements)
        mesh_history.append({
            'attempt': attempt + 1,
            'seed_mm': current_size,
            'nodes': node_count,
            'elements': element_count
        })
        print('Mesh attempt %d: seed %.4f mm, nodes %d, elements %d' %
              (attempt + 1, current_size, node_count, element_count))

        if element_count == 0:
            raise RuntimeError('Mesh generation produced zero elements.')
        if node_count <= MAX_NODES:
            accepted = True
            break
        current_size *= 1.25

    if not accepted:
        raise RuntimeError('Could not mesh below %d nodes in %d attempts.' %
                           (MAX_NODES, MAX_ATTEMPTS))

    assembly = model.rootAssembly
    instance = assembly.Instance(name='FLEXURE-1', part=solid_part, dependent=ON)
    assembly.regenerate()
    # Check total node count before solver submission
    part_nodes = len(solid_part.nodes)
    assembly_nodes = len(instance.nodes)

    print("Part mesh nodes:", part_nodes)
    print("Assembly mesh nodes:", assembly_nodes)
    print("Estimated total including reference point:", assembly_nodes + 1)

    x_mid = 0.5 * (x_min + x_max)
    rp_feature = assembly.ReferencePoint(point=(x_mid, 0.0, 0.0))
    rp = assembly.referencePoints[rp_feature.id]
    rp_set = assembly.Set(name='MIRROR_RP', referencePoints=(rp,))

    model.Coupling(name='RigidMovingRing', controlPoint=rp_set,
                   surface=instance.surfaces['INNER_SURFACE'],
                   influenceRadius=WHOLE_SURFACE, couplingType=KINEMATIC,
                   localCsys=None,
                   u1=ON, u2=ON, u3=ON, ur1=ON, ur2=ON, ur3=ON)
    model.EncastreBC(name='FixedOuterCylinder', createStepName='Initial',
                     region=instance.sets['OUTER_FIXED'])

    metadata = {
        'x_min_mm': x_min, 'x_max_mm': x_max,
        'thickness_mm': thickness,
        'reference_point_mm': [x_mid, 0.0, 0.0],
        'num_solid_cells': len(solid_part.cells),
        'num_mesh_elements': len(solid_part.elements),
        'num_mesh_nodes': len(solid_part.nodes),
        'accepted_mesh_seed_mm': current_size,
        'mesh_history': mesh_history,
        'selected_inner_faces': inner_info,
        'selected_outer_faces': outer_info,
        'inner_area_coverage': inner_ratio,
        'outer_area_coverage': outer_ratio
    }
    return model, metadata


def solve_case(base, case_name, displacement):
    model_name = 'MODEL_' + case_name
    model = mdb.Model(name=model_name, objectToCopy=base)
    model.StaticStep(name='StaticLoad', previous='Initial', nlgeom=OFF)
    ux, uy, uz = displacement
    model.DisplacementBC(
        name='PrescribedHubMotion', createStepName='StaticLoad',
        region=model.rootAssembly.sets['MIRROR_RP'],
        u1=ux, u2=uy, u3=uz, ur1=0.0, ur2=0.0, ur3=0.0)

    if 'F-Output-1' in model.fieldOutputRequests:
        model.fieldOutputRequests['F-Output-1'].setValues(
            variables=('S', 'U', 'RF'), frequency=LAST_INCREMENT)
    else:
        model.FieldOutputRequest(name='FitOutput',
                                 createStepName='StaticLoad',
                                 variables=('S', 'U', 'RF'),
                                 frequency=LAST_INCREMENT)

    job_name = 'FX_' + case_name
    if os.path.exists(job_name + '.odb'):
        raise RuntimeError('Output %s.odb already exists; use a fresh --workdir.' %
                           job_name)
    job = mdb.Job(name=job_name, model=model_name, numCpus=1)
    print('Running %s with imposed U=%r mm' % (job_name, displacement))
    job.submit(consistencyChecking=ON)
    job.waitForCompletion()

    odb_path = os.path.abspath(job_name + '.odb')
    sta_path = os.path.abspath(job_name + '.sta')

    if not os.path.isfile(odb_path):
        raise RuntimeError(
            'Job %s did not produce an ODB file.' % job_name
        )

    with open(sta_path, 'r') as handle:
        sta_text = handle.read()

    if 'THE ANALYSIS HAS COMPLETED SUCCESSFULLY' not in sta_text:
        raise RuntimeError(
            'Job %s did not complete successfully. Check .sta and .msg.' %
            job_name
        )

    return odb_path


def read_case(odb_file, load_direction, include_stress=False):
    odb = openOdb(path=odb_file, readOnly=True)
    try:
        frame = odb.steps['StaticLoad'].frames[-1]
        rp_set = odb.rootAssembly.nodeSets['MIRROR_RP']
        rf = frame.fieldOutputs['RF'].getSubset(region=rp_set).values
        u = frame.fieldOutputs['U'].getSubset(region=rp_set).values
        if len(rf) != 1 or len(u) != 1:
            raise RuntimeError('Expected one reference-point output: RF=%d U=%d' %
                               (len(rf), len(u)))
        force = [float(v) for v in rf[0].data[:3]]
        displacement = [float(v) for v in u[0].data[:3]]
        if abs(displacement[load_direction]) < 1.0e-12:
            raise RuntimeError('Zero reference-point displacement in load direction.')
        stiffness = abs(force[load_direction] / displacement[load_direction])
        output = {
            'reaction_force_N': force,
            'rp_displacement_mm': displacement,
            'stiffness_N_per_mm': stiffness
        }
        if include_stress:
            stress_values = frame.fieldOutputs['S'].getSubset(
                position=INTEGRATION_POINT).values
            if not stress_values:
                raise RuntimeError('No stress integration-point data in ODB.')
            maximum = max(stress_values, key=lambda v: v.mises)
            output['peak_mises_MPa'] = float(maximum.mises)
            output['peak_stress_element'] = int(maximum.elementLabel)
            output['peak_stress_integration_point'] = int(
                getattr(maximum, 'integrationPoint', 0))
        return output
    finally:
        odb.close()


def main():
    args = get_cli_args()
    step_file = os.path.abspath(args.step_file)
    workdir = os.path.abspath(args.workdir)
    if not os.path.isfile(step_file):
        raise IOError('STEP file not found: ' + step_file)
    if args.mesh_mm <= 0:
        raise ValueError('--mesh-mm must be positive')
    if args.r_inner <= 0 or args.r_outer <= args.r_inner:
        raise ValueError('Require 0 < inner radius < outer radius.')
    if args.axial_mm <= 0 or args.lateral_mm <= 0:
        raise ValueError('Imposed displacements must be positive.')
    if not os.path.isdir(workdir):
        os.makedirs(workdir)

    results_file = os.path.join(workdir, 'results.json')
    results = {
        'status': 'running', 'design_id': args.design_id,
        'step_file': step_file,
        'material': 'Ti-6Al-4V', 'E_MPa': E_MPA, 'nu': POISSON,
        'inner_diameter_mm': 2 * args.r_inner,
        'outer_diameter_mm': 2 * args.r_outer,
        'axial_direction': 'X', 'lateral_directions': ['Y', 'Z'],
        'axial_displacement_mm': args.axial_mm,
        'lateral_displacement_mm': args.lateral_mm,
        'mesh_target_mm': args.mesh_mm
    }
    save_json(results_file, results)
    os.chdir(workdir)
    try:
        base, geometry_info = make_baseline(
            step_file, args.r_inner, args.r_outer, args.mesh_mm)
        results['mesh_and_face_checks'] = geometry_info
        save_json(results_file, results)

        cases = [
            ('AXIAL', (args.axial_mm, 0.0, 0.0), 0, True),
            ('LAT_Y', (0.0, args.lateral_mm, 0.0), 1, False),
            ('LAT_Z', (0.0, 0.0, args.lateral_mm), 2, False)
        ]
        for case_name, motion, direction, with_stress in cases:
            odb_file = solve_case(base, case_name, motion)
            results[case_name.lower()] = read_case(
                odb_file, direction, include_stress=with_stress)
            save_json(results_file, results)

        k_axial = results['axial']['stiffness_N_per_mm']
        k_y = results['lat_y']['stiffness_N_per_mm']
        k_z = results['lat_z']['stiffness_N_per_mm']
        if k_axial <= 0:
            raise RuntimeError('Non-positive axial stiffness.')
        results.update({
            'peak_stress_MPa': results['axial']['peak_mises_MPa'],
            'axial_stiffness_N_per_mm': k_axial,
            'lateral_y_stiffness_N_per_mm': k_y,
            'lateral_z_stiffness_N_per_mm': k_z,
            'stiffness_score_S': min(k_y, k_z) / k_axial,
            'status': 'success'
        })
        mdb.saveAs(pathName=os.path.join(workdir, 'flexure_models'))
        save_json(results_file, results)
        print('SUCCESS: %s' % results_file)
        print('Peak von Mises stress: %.4f MPa' % results['peak_stress_MPa'])
        print('Stiffness score S: %.6f' % results['stiffness_score_S'])
    except Exception as exc:
        results['status'] = 'failed'
        results['error'] = str(exc)
        results['traceback'] = traceback.format_exc()
        save_json(results_file, results)
        raise

# Abaqus/CAE noGUI scripts can use a nonstandard execution context.
# This script is intended to be executed directly, not imported as a module.
main()
