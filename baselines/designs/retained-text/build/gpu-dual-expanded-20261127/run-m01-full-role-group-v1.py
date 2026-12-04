"""Three M01 short scenarios in one backend boot/lease, one heavy role.

Native/Venus invoke this inside their ordinary nVHE wrapper. Shared uses the
original1170 protected entry. All scenarios keep both model instances resident.
"""
from pathlib import Path
import argparse,json,os,subprocess,sys

B=Path(__file__).resolve().parent;R=B.parents[1]
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--backend',choices=('native','shared','venus'),required=True)
p.add_argument('--heavy-client',type=int,choices=(0,1),required=True)
p.add_argument('--phase',choices=('pilot','formal'),required=True);p.add_argument('--rotation',type=int,choices=(0,1,2),default=0);p.add_argument('--plan',action='store_true');a=p.parse_args()
registry=json.loads((B/'mixed-model-cases-v1.json').read_text())
parent=os.environ.get('RUN_ID','gpu-wide-dual-M01-plan')
plans=[]
order=[('mix','mixed'),('heavy','heavy_only'),('light','light_only')];order=order[a.rotation:]+order[:a.rotation]
for short,scenario in order:
    profile=f'M01-h{a.heavy_client}-{scenario}-formal';d=registry['profiles'][profile]
    entry={'native':'run-native-mixed-v1.py','shared':'run-shared-mixed-v3.py','venus':'run-venus-mixed-v2.py'}[a.backend]
    command=[sys.executable,str(B/entry),'--profile',profile,'--phase',a.phase]
    checked=subprocess.run(command+['--check-only'],check=True,capture_output=True,text=True)
    run=parent+'-'+short;assert len(('/root/gpu-comprehensive/'+run+'/vm-2.sock').encode())<108
    plans.append(dict(run_id=run,profile=profile,scenario=scenario,definition=d,command=command,
        preflight=dict(returncode=0,stdout=checked.stdout)))
if a.plan:
    print(json.dumps(dict(status='PLAN_ONLY_M01_FULLCOUNT_THREE_SCENARIOS_NO_HARDWARE',backend=a.backend,
        heavy_client=a.heavy_client,plans=plans),indent=2));raise SystemExit(0)
out=R/'build/lab-runs'/parent;assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
record=dict(status='RUNNING',backend=a.backend,heavy_client=a.heavy_client,phase=a.phase,formal=a.phase=='formal',children=[])
def save():(out/'m01-role-group.json').write_text(json.dumps(record,indent=2)+'\n')
try:
    save()
    for row in plans:
        folder=R/'build/lab-runs'/row['run_id'];folder.mkdir()
        child=dict(row,parent=parent,status='RUNNING');record['children'].append(child)
        (folder/'result.json').write_text(json.dumps(child,indent=2)+'\n');save()
        with (folder/'outer-controller.log').open('x') as log:
            rc=subprocess.run(row['command'],cwd=R,env=dict(os.environ,RUN_ID=row['run_id']),
                stdout=log,stderr=subprocess.STDOUT).returncode
        child.update(status='PASS' if rc==0 else 'FAIL',returncode=rc)
        (folder/'result.json').write_text(json.dumps(child,indent=2)+'\n');save()
        if rc:raise RuntimeError('M01 fullcount scenario failed; preserve/no retry: '+row['run_id'])
    record['status']='PASS_THREE_M01_FULLCOUNT_SCENARIOS_OUTER_RECOVERY_PENDING'
except BaseException as error:record.update(status='FAIL',error=repr(error));raise
finally:save()
print(record['status'])
