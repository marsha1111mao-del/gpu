"""System model qualification under the user shared-only score admission policy."""
from pathlib import Path
import argparse,json,os,runpy,signal,subprocess,sys
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent;build=R/'build/system-realm-persistent-20261127'
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--phase',choices=('pilot','formal'),required=True);p.add_argument('--rotation',type=int,choices=(0,1,2),default=0);p.add_argument('--plan',action='store_true');p.add_argument('--heavy-client',type=int,choices=(0,1),required=True);a=p.parse_args()
parent=os.environ.get('RUN_ID','system-native-M01-q-t-r1');out=R/'build/lab-runs'/parent
registry=json.loads((B/'system-mixed-v1/manifest.json').read_text())
profiles=[('mix',f'M01-h{a.heavy_client}-mixed-formal'),('heavy',f'M01-h{a.heavy_client}-heavy_only-formal'),('light',f'M01-h{a.heavy_client}-light_only-formal')]
profiles=profiles[a.rotation:]+profiles[:a.rotation]
cases=[];plans=[]
for short,profile in profiles:
 assert profile in registry['bundles']
 bundle=Path(registry['bundles'][profile]['path']);definition=json.loads((bundle/'manifest.json').read_text())['dual_definition']
 path='/root/gpu-comprehensive/'+parent+'-'+short+'/vm-2.sock';assert len(path.encode())<108,path
 budget=definition['point_watchdog_seconds']+600
 command=[sys.executable,str(B/'run-system-mixed-in-cohort-v2.py'),'--bundle',str(bundle),'--group','B','--memory-mib','768','--wall-timeout-seconds',str(budget)]
 check=subprocess.run(command+['--plan'],check=True,capture_output=True,text=True)
 assert json.loads(check.stdout)['status']=='PLAN_ONLY_NO_HARDWARE_WRITES'
 cases.append((short,bundle,'mixed',768,profile,command));plans.append(dict(profile=profile,command=command))
if a.plan:
 print(json.dumps(dict(status='PLAN_ONLY_NO_HARDWARE_WRITES',plans=plans,phase=a.phase,formal=a.phase=='formal'),indent=2));raise SystemExit(0)
assert parent.startswith('system-native-') and os.environ.get('GPU_LAB_ALLOW_RK_REBOOT')=='1'
assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
functions=runpy.run_path(str(B/'run-system-dual.py'));manager=functions['manager_source'](build,parent)
record={'status':'PREPARING','stack_build':str(build),'phase':a.phase,'formal':a.phase=='formal','children':[],'stages':[]}
def save():(out/'system-stack-cohort.json').write_text(json.dumps(record,indent=2)+'\n')
def stage(mode):
 run=parent+'-'+mode;folder=R/'build/lab-runs'/run;folder.mkdir()
 (folder/'result.json').write_text(json.dumps({'status':'RUNNING','parent':parent})+'\n')
 command=[sys.executable,str(manager),mode]
 with (folder/'manager.log').open('w') as log:r=subprocess.run(command,env=dict(os.environ,RUN_ID=run),stdout=log,stderr=subprocess.STDOUT)
 row={'run_id':run,'command':command,'returncode':r.returncode};record['stages'].append(row);save()
 (folder/'result.json').write_text(json.dumps(dict(row,status='PASS' if r.returncode==0 else 'FAIL'),indent=2)+'\n')
 if r.returncode:raise RuntimeError('Stack '+mode+' failed; evidence '+run)
def interrupted(signum,frame):raise KeyboardInterrupt('System cohort interrupted; restore baseline')
signal.signal(signal.SIGTERM,interrupted);attempted=False
try:
 subprocess.run([sys.executable,str(B/'accept-system-graphics-policy.py')],check=True)
 save();attempted=True;stage('install');record['status']='CANDIDATE_STACK_ACTIVE';save()
 for name,bundle,family,memory,case,command in cases:
  run=parent+'-'+name;folder=R/'build/lab-runs'/run;folder.mkdir()
  row={'case':case,'run_id':run,'configuration':name,'phase':a.phase,'formal':a.phase=='formal','memory_mib_per_client':memory,'command':command,'status':'RUNNING'};record['children'].append(row)
  (folder/'result.json').write_text(json.dumps({'status':'RUNNING','parent':parent})+'\n');save()
  with (folder/'outer-controller.log').open('w') as log:r=subprocess.run(command,env=dict(os.environ,RUN_ID=run,GPU_DUAL_SYSTEM_STACK_OWNER=parent),stdout=log,stderr=subprocess.STDOUT)
  row.update(returncode=r.returncode,status='PASS' if r.returncode==0 else 'FAIL');(folder/'result.json').write_text(json.dumps(row,indent=2)+'\n');save()
  try:
   cleanup=[sys.executable,str(B/'reclaim-completed-system-inputs-v3.py'),'--runs',run]
   with (folder/'input-reclaim.log').open('w') as log:cleaned=subprocess.run(cleanup,stdout=log,stderr=subprocess.STDOUT)
   row['input_reclaim_returncode']=cleaned.returncode
  except Exception as error:row['input_reclaim_error']=repr(error)
  save()
  if r.returncode:raise RuntimeError('System performance trial failed: '+run)
 record['status']='PASS_PERFORMANCE_TRIAL_RESTORE_PENDING'
except BaseException as e:record.update(status='FAIL',error=repr(e));raise
finally:
 state=build/(parent+'-deployment')/'state.json'
 if attempted and state.exists() and json.loads(state.read_text()).get('original_config_sha256'):
  try:
   stage('restore');record['baseline_restored']=True
  except BaseException as e:record.update(status='FAIL_RESTORE',restore_error=repr(e))
 if record.get('baseline_restored'):
  try:
   subprocess.run([sys.executable,str(B/'restore-runtime-v2.py')],check=True)
   record['default_shared_runtime_restored']=True
  except BaseException as e:record.update(status='FAIL_RUNTIME_RESTORE',runtime_restore_error=repr(e))
 if record['status']=='PASS_PERFORMANCE_TRIAL_RESTORE_PENDING' and record.get('baseline_restored'):record['status']='PASS_SYSTEM_PERFORMANCE_TRIAL_BASELINE_RESTORED'
 save()
print(record['status']);raise SystemExit(0 if record['status']=='PASS_SYSTEM_PERFORMANCE_TRIAL_BASELINE_RESTORED' else 1)
