"""Terrain-only fixed-N diagnostic derived from v4; --plan is local only."""
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys

B = Path(__file__).resolve().parent
R = B.parents[1]
p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--plan', action='store_true')
p.add_argument('--backend', choices=('shared',),
               default=os.environ.get('GPU_FIXED_GRAPHICS_BACKEND'))
a = p.parse_args()
if a.backend is None:
    p.error('Select the exact backend')
parent = os.environ.get('RUN_ID', 'gpu-wide-dual-GFIX-q-'+a.backend+'-r1')
commands = []
for case in ('G02',):
    run = parent+'-'+case
    assert len(('/root/gpu-comprehensive/'+run+'/vm-2.sock').encode()) < 108
    if a.backend == 'native':
        command = [sys.executable, str(B/'run-host-completion-graphics-v3.py'),
                   '--case', case, '--phase', 'qual']
    else:
        entry = 'run-'+a.backend+'-completion-graphics-v3.py'
        command = [sys.executable, str(B/entry), '--profile', 'ncnn-dual-W3-'+case+'-formal']
        if a.backend == 'shared':
            command += ['--clients', '2']
    checked = subprocess.run(command+['--check-only'], check=True, capture_output=True, text=True)
    data = json.loads(checked.stdout)
    assert data['status'].startswith('PASS_OFFLINE_FIXED_FRAME_')
    commands.append(dict(run_id=run, case=case, command=command))
if a.plan:
    print(json.dumps(dict(status='PLAN_ONLY_NO_HARDWARE_WRITES', backend=a.backend,
                          children=commands, formal=False), indent=2))
    raise SystemExit(0)
out = R/'build/lab-runs'/parent
assert json.loads((out/'result.json').read_text())['status'] == 'RUNNING'
state = dict(status='RUNNING', backend=a.backend, children=[], formal=False)


def save():
    (out/'completion-qualification.json').write_text(json.dumps(state, indent=2)+'\n')


try:
    save()
    for item in commands:
        folder = R/'build/lab-runs'/item['run_id']
        folder.mkdir()
        row = dict(item, parent=parent, phase='FIXED_N_TERRAIN_DIAGNOSTIC_ONE_ROUND', status='RUNNING')
        (folder/'result.json').write_text(json.dumps(row, indent=2)+'\n')
        state['children'].append(row)
        save()
        with (folder/'outer-controller.log').open('x') as log:
            result = subprocess.run(item['command'], cwd=R,
                                    env=dict(os.environ, RUN_ID=item['run_id'], GPU_LAB_ALLOW_RK_REBOOT='0'),
                                    stdout=log, stderr=subprocess.STDOUT)
        row.update(returncode=result.returncode,
                   status='MEASURED_OWNER_RESTORE_PENDING' if result.returncode == 0 else 'FAIL')
        (folder/'result.json').write_text(json.dumps(row, indent=2)+'\n')
        save()
        if result.returncode:
            raise RuntimeError('Fixed-N qualifier failed; preserve and stop: '+item['run_id'])
    state['status'] = 'MEASURED_TERRAIN_ONLY_OWNER_RESTORE_PENDING'
except BaseException as error:
    state.update(status='FAIL', error=repr(error))
    raise
finally:
    save()
print(state['status'])
