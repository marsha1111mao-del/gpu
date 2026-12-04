"""M01 actual coverage pilots, then two matched blocks of both role directions.

Frozen20ResNet/40Mobile, resident-idle controls and RAW-bounded overlap proof.
No pilot promotion, changed arrivals, automatic retry or memory measurements.
"""
from pathlib import Path
import argparse,hashlib,json,os,subprocess,sys,time
B=Path(__file__).resolve().parent;R=B.parents[1];O=B/'m01-fullcount-study-v3-2blocks';O.mkdir(exist_ok=True);Q=B/'m01-after-security-qual-v12'
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check-only',action='store_true');a=p.parse_args()
priorplan=read(Q/'plan.json');sources=dict(priorplan['source_sha256']);assets=dict(priorplan['asset_sha256'])
for n in ['run-m01-full-role-group-v2.py','system-m01-full-role-cohort-v2.py','venus-m01-full-role-body-v2.py','venus-m01-full-role-nvhe-v2.py','m01-calibrated-entry-preparation-v2.json','m01-calibrated-entry-audit-v2/receipt.json','m01-calibrated-serial-check-v2/receipt.json','run-m01-full-role-group-v1.py','system-m01-full-role-cohort-v1.py','native-m01-full-role-body-v1.py','native-m01-full-role-nvhe-v1.py','venus-m01-full-role-body-v1.py','venus-m01-full-role-nvhe-v1.py','analyze-m01-full-role-owner-v1.py','arrival_admission_v2.py','m01-fullcount-group-preparation-v1.json','m01-fullcount-entry-audit-v1/receipt.json',Path(__file__).name]:sources[n]=sha(B/n)
for n,d in sources.items():assert sha(B/n)==d,n
for n,d in assets.items():assert sha(Path(n))==d,n
system=read(B/'system-mixed-v1/manifest.json')
for heavy in (0,1):
 for scenario in ('mixed','heavy_only','light_only'):
  mpath=Path(system['bundles'][f'M01-h{heavy}-{scenario}-formal']['path'])/'manifest.json';m=read(mpath);sources[str(mpath)]=sha(mpath)
  for key in ('Image','initrd','firecracker'):assert sha(Path(m[key]))==m[key+'_sha256'];assets[m[key]]=m[key+'_sha256']
methods=['native','shared','system','venus'];letters=dict(zip(methods,'nstv'));plan=[]
for phase,block in [('pilot',0)]+[('formal',b) for b in range(1,3)]:
 for heavy in (0,1):
  offset=(block+heavy-1)%4 if block else heavy
  for backend in methods[offset:]+methods[:offset]:
   prefix='system-native' if backend=='system' else 'gpu-wide-dual';suffix='p' if phase=='pilot' else f'f-b{block}'
   run=f'{prefix}-M01-{suffix}-h{heavy}-{letters[backend]}-r1';assert not (R/'build/lab-runs'/run).exists(),run
   rotation=(block+heavy-1)%3 if block else heavy
   preflight=[sys.executable,str(B/('system-m01-full-role-cohort-v2.py' if backend=='system' else 'run-m01-full-role-group-v2.py' if backend=='venus' else 'run-m01-full-role-group-v1.py')),'--heavy-client',str(heavy),'--phase',phase,'--rotation',str(rotation),'--plan']
   if backend!='system':preflight+=['--backend',backend]
   check=subprocess.run(preflight,env=dict(os.environ,RUN_ID=run),capture_output=True,text=True);assert check.returncode==0,(run,check.stderr)
   actual=json.loads(check.stdout);assert len(actual['plans'])==3
   if backend=='system':body=[sys.executable,str(B/'system-m01-full-role-cohort-v2.py'),'--heavy-client',str(heavy),'--phase',phase,'--rotation',str(rotation)]
   elif backend=='shared':body=[sys.executable,str(B/'run-m01-full-role-group-v1.py'),'--backend','shared','--heavy-client',str(heavy),'--phase',phase,'--rotation',str(rotation)]
   else:body=[sys.executable,str(B/('venus-m01-full-role-nvhe-v2.py' if backend=='venus' else 'native-m01-full-role-nvhe-v1.py'))]
   for suffix2 in ('mix','heavy','light'):assert len(('/root/gpu-comprehensive/'+run+'-'+suffix2+'/vm-2.sock').encode())<108
   command=[sys.executable,str(R/'scripts/maintenance/lab-run.py')]+(['--allow-rk-reboot'] if backend!='shared' else [])+['--run-id',run,'--',*body]
   plan.append(dict(run=run,backend=backend,heavy_client=heavy,phase=phase,block=block,rotation=rotation,command=command,actual_preflight=actual))
assert len(plan)==24
record=dict(status='PREREGISTERED8_FULLCOUNT_PILOT_COHORTS_THEN16_CONDITIONAL_FORMAL_COHORTS',queue=plan,dependency=str(Q/'state.json'),source_sha256=sources,asset_sha256=assets,physical_scenario_points=72,pilot_scenario_points=24,formal_scenario_points=48,formal_outputs=1920,formal_counts_frozen_now=False,common_candidate=dict(resnet50=20,mobilenetv2=40,warmup=5,first_light_offset_ns=500000000,period_ns=250000000),memory_analysis=False,automatic_retry=False,hardware='NOT_RUN',scope='Pilotall4methods/bothroles/mixed+residentcontrols mustcompleteactualcoverage andmin10s beforefreeze. FormalnewIDsnotoldpilots;2balancedmatchedblocks,rotatedscenarioorder. Samefrozenworker/inputs/traces/controllers/CPU2,3/768MiB/600->594MHz,SystemQ50K1R1. No claimofGPUbusyoverlap; actualappbatchcoverage underclockbounds.')
assert not (O/'state.json').exists(),'Never implicitly resume/retry'
if a.check_only:
 (O/'plan.json').write_text(json.dumps(record,indent=2)+'\n');print(record['status']);raise SystemExit(0)
assert read(O/'plan.json')==record
state=dict(status='WAITING_FOR_ALL4_BOTH_ROLES_M01_SHORT_QUALIFICATIONS',active=None,entries=[],goal_complete=False,clock_calibration='System/Venusv2pre/post1..19msbeforeRTTtimestamp;original5msguardunchanged;Native/sharedpathsunchanged',started_ns=time.time_ns())
def save():
 tmp=O/'state.tmp';tmp.write_text(json.dumps(state,indent=2)+'\n');tmp.replace(O/'state.json')
def unchanged():
 for n,d in sources.items():assert sha(B/n)==d,n
 for n,d in assets.items():assert sha(Path(n))==d,n
def restored(run):
 folder=R/'build/lab-runs'/run;r=read(folder/'result.json');after=read(folder/'after.json')
 assert r['status']=='COMPLETED' and r['returncode']==0 and not after['active_lab_processes'] and not after['loops']['rc'] and not after['loops']['stdout']
 assert r['expected_postflight'] and all(after[k]==v for k,v in r['expected_postflight'].items())
try:
 save()
 while True:
  unchanged()
  if (O/'stop-before-next-owner').exists():state['status']='STOPPED_BEFORE_NEXT_OWNER';raise SystemExit(0)
  if not (Q/'state.json').exists():time.sleep(30);continue
  prior=read(Q/'state.json')
  if prior['status']=='PASS_M01_ALL4_BOTH_ROLES_SHORT_SCENARIOS_FULLCOUNT_PILOTS_FORMALS_PENDING':
   assert not prior['active'] and len(prior['entries'])==8
   for row in prior['entries']:
    assert row['status']=='PASS' and row['returncode']==row['analysis_returncode']==0;restored(row['run'])
    proof=read(R/'build/lab-runs'/row['run']/'m01-role-qualification-analysis.json');assert proof['status']=='PASS_M01_THREE_SHORT_SCENARIOS_BOTH_RESIDENT_MODELS' and not proof['formal']
    for n,d in proof['source_sha256'].items():assert sha(Path(n))==d,n
   break
  if prior['status'].startswith(('FAIL','STOPPED')):raise RuntimeError('M01 qualifier stopped: '+prior['status'])
  l=read(Q/'launch.json');proc=Path('/proc',str(l['pid']),'stat');assert proc.exists() and proc.read_text().split(') ',1)[1].split()[19]==l['start_ticks'];time.sleep(30)
 env=os.environ.copy();fallback=None
 for group in [('PI_PASSWORD','OPENCCA_RPI_PASSWORD'),('RK_PASSWORD','OPENCCA_RK_PASSWORD','REMOTE_PASS')]:
  value=next((env[n] for n in group if env.get(n)),None)
  if value is None:
   if fallback is None:fallback=Path('/home/mzh/.codex/skills/.private/gpu-lab-maintenance/ssh-password').read_text().strip()
   value=fallback
  for n in group:env.setdefault(n,value)
 env.setdefault('PI_SUDO_PASSWORD',env['PI_PASSWORD']);env.setdefault('OPENCCA_RPI_SUDO_PASSWORD',env['PI_SUDO_PASSWORD'])
 for n in ('OPENCCA_FIRMWARE_STORAGE_ID','OPENCCA_KERNEL_STORAGE_ID','OPENCCA_ROOTFS_STORAGE_ID'):env[n]='2'
 state['status']='RUNNING_FULLCOUNT_COVERAGE_PILOTS_THEN_MATCHED_FORMALS';save();freeze=None
 for row in plan:
  unchanged()
  if (O/'stop-before-next-owner').exists():state['status']='STOPPED_AT_RESTORED_OWNER_BOUNDARY';break
  if row['phase']=='formal':
   if freeze is None:
    pilots=[e for e in state['entries'] if e['phase']=='pilot'];assert len(pilots)==8 and all(e['status']=='PASS' for e in pilots)
    minimum={};physical=[]
    for e in pilots:
     path=R/'build/lab-runs'/e['run']/'m01-fullcount-analysis.json';assert sha(path)==e['analysis_sha256'];proof=read(path);assert proof['phase']=='pilot' and not proof['formal'] and len(proof['points'])==3
     for point in proof['points']:
      duration=point['pair_analysis']['common_release_to_all_validated_ns']['lower_ns']/1e9;assert duration>=10,'Actualpilotpointtoo short; nofreeze/automaticcountchange'
      minimum[e['run']+':'+point['scenario']]=duration
      if point['scenario']=='mixed':assert point['pair_analysis']['heavy_batch_coverage']['status']=='PASS_ALL_LIGHT_ARRIVALS_WITHIN_HEAVY_APPLICATION_BATCH'
     physical.append(dict(owner=e['run'],backend=e['backend'],heavy_client=e['heavy_client'],analysis=str(path),sha256=sha(path)))
    freeze=dict(status='FROZEN_ACTUAL_ALL4_BOTH_ROLES_COVERAGE_AND_MIN10S_PILOTS',formal_counts_frozen=True,definition=record['common_candidate'],minimum_actual_point_seconds=minimum,physical_pilot_cohorts=physical,source_plan_sha256=sha(O/'plan.json'),scope='Same20/40fixedarrivalsforallmethods/roles. Nopilotpromoted, nocensored/short/clock-uncertaincoverageaccepted.')
    (O/'formal-workload-freeze.json').write_text(json.dumps(freeze,indent=2)+'\n');state['actual_freeze_sha256']=sha(O/'formal-workload-freeze.json');save()
   assert sha(O/'formal-workload-freeze.json')==state['actual_freeze_sha256']
  entry=dict(row,status='RUNNING',started_ns=time.time_ns());state['entries'].append(entry);state['active']=row['run'];save()
  childenv=dict(env,GPU_M01_HEAVY_CLIENT=str(row['heavy_client']),GPU_M01_PHASE=row['phase'],GPU_M01_ROTATION=str(row['rotation']))
  with (O/(row['run']+'.log')).open('x') as log:rc=subprocess.run(row['command'],cwd=R,env=childenv,stdout=log,stderr=subprocess.STDOUT).returncode
  entry.update(returncode=rc,ended_ns=time.time_ns());save()
  if rc:entry['status']='FAIL';raise RuntimeError((row['run'],rc,'No automatic retry'))
  restored(row['run']);command=[sys.executable,str(B/'analyze-m01-full-role-owner-v1.py'),'--owner',row['run'],'--backend',row['backend'],'--heavy-client',str(row['heavy_client']),'--phase',row['phase']]
  with (O/(row['run']+'-analysis.log')).open('x') as log:ar=subprocess.run(command,cwd=R,stdout=log,stderr=subprocess.STDOUT).returncode
  entry.update(analysis_command=command,analysis_returncode=ar)
  if ar:entry['status']='FAIL_ANALYSIS';raise RuntimeError('FullM01raw/coverage/clockanalysisfailed; retainoriginalcompletedGPUwork')
  path=R/'build/lab-runs'/row['run']/'m01-fullcount-analysis.json';entry.update(status='PASS',analysis_sha256=sha(path));state['active']=None;save()
 else:state['status']='PASS_M01_TWO_MATCHED_BLOCKS_BOTH_ROLES_AND_RESIDENT_CONTROLS'
except BaseException as error:
 if not isinstance(error,SystemExit):state.update(status='STOPPED_FAILURE_NO_RETRY',error=repr(error))
 raise
finally:save()
print(state['status'],flush=True)
