"""Read flexure load-case results from an Abaqus ODB.

Runs under Abaqus' bundled Python (it needs odbAccess), launched by flexure_pipeline.py:
    abaqus python abaqus_odb_reader.py <job.odb> <out.json> <STEP_NAME> [<STEP_NAME> ...]

For every named step it writes the reference-point (node set RP) displacement and reaction
force in the last frame, and the peak integration-point von Mises stress.
"""
from __future__ import print_function

import json
import sys

from abaqusConstants import INTEGRATION_POINT
from odbAccess import openOdb


def find_node_set(odb, name):
    # Flat (part-less) input files put sets on the auto-generated instance;
    # part/assembly inputs put them on the assembly. Check both.
    if name in odb.rootAssembly.nodeSets.keys():
        return odb.rootAssembly.nodeSets[name]
    for inst in odb.rootAssembly.instances.values():
        if name in inst.nodeSets.keys():
            return inst.nodeSets[name]
    raise KeyError('Node set %s not found in ODB' % name)


def read_step(odb, step_name, rp_set):
    frame = odb.steps[step_name].frames[-1]
    rf = frame.fieldOutputs['RF'].getSubset(region=rp_set).values
    u = frame.fieldOutputs['U'].getSubset(region=rp_set).values
    if len(rf) != 1 or len(u) != 1:
        raise RuntimeError('Expected one RP value in %s: RF=%d U=%d' % (step_name, len(rf), len(u)))
    stress = frame.fieldOutputs['S'].getSubset(position=INTEGRATION_POINT).values
    peak = max(stress, key=lambda v: v.mises)
    return {
        'rp_displacement_mm': [float(v) for v in u[0].data[:3]],
        'reaction_force_N': [float(v) for v in rf[0].data[:3]],
        'peak_mises_MPa': float(peak.mises),
        'peak_stress_element': int(peak.elementLabel),
    }


def main():
    odb_path, out_path = sys.argv[1], sys.argv[2]
    step_names = sys.argv[3:]
    odb = openOdb(path=odb_path, readOnly=True)
    try:
        rp_set = find_node_set(odb, 'RP')
        results = dict((name, read_step(odb, name, rp_set)) for name in step_names)
    finally:
        odb.close()
    with open(out_path, 'w') as handle:
        json.dump(results, handle, indent=2, sort_keys=True)
    print('Wrote %s' % out_path)


main()
