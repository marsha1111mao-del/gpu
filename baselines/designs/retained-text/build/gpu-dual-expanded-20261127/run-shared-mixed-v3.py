"""A01 shared point on frozen1170 kernels; no deployment without outer lab-run."""
from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess,sys
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent;O=B/'shared-mixed-v3'
manifest=json.loads((O/'manifest.json').read_text())
p=argparse.ArgumentParser();p.add_argument('--profile',choices=tuple(name.removeprefix('ncnn-dual-') for name in manifest['profiles']),required=True);p.add_argument('--phase',choices=('qual','pilot','formal'));p.add_argument('--check-only',action='store_true');a=p.parse_args()
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();profile='ncnn-dual-'+a.profile;definition=manifest['profiles'][profile]
a.phase=a.phase or definition['phase'];assert definition['phase']==('qual' if a.phase=='qual' else 'formal')
for name,digest in manifest['shared_hashes'].items():assert sha(O/'shared'/name)==digest
if a.check_only:
 out=B/'shared-mixed-offline-checks-v3';out.mkdir(exist_ok=True);(out/f'{a.profile}-{a.phase}.json').write_text(json.dumps(dict(status='PASS_OFFLINE_FROZEN_SHARED_INPUTS_NOT_GPU',profile=profile,definition=definition,hashes=manifest['shared_hashes']),indent=2)+'\n');print('PASS_OFFLINE_SHARED_M01_INPUTS',a.profile,a.phase);raise SystemExit(0)
run=os.environ['RUN_ID'];out=R/'build/lab-runs'/run;assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk');rootfs='/root/gpu-comprehensive/rootfs-trained-r1.ext4';assert subprocess.check_output(ssh+['sha256sum '+shlex.quote(rootfs)],env=env,text=True,timeout=180).split()[0]==manifest['rootfs_sha256']
command=[sys.executable,str(O/'run-realm-xshm.py'),'--images',str(O/'shared'),'--workload','glmark','--performance','--benchmark-only','--suite','--profiles',profile,'--clients','2','--client-cpu-layout','round-robin','--cpu-frequency-khz','1800000','--rootfs',rootfs,'--experiment-memory-mib','768','--experiment-gpu-hz','600000000']
sys.path.insert(0,str(R/'scripts/run'));from pi_uart import PiUartCapture
uart=PiUartCapture(out/'shared-uart.log','/tmp/'+run+'-shared-uart-stop',seconds=7200);record=dict(status='PREPARING',command=command,definition=definition,phase=a.phase,trust='Frozen1170 authorized private BO/task/FINISH paths unchanged; CPU arrival source only')
try:
 try:
  uart.start();record['status']='RUNNING';(out/'shared-command.json').write_text(json.dumps(record,indent=2)+'\n')
  with (out/'shared-controller.log').open('w') as log:rc=subprocess.run(command,cwd=R,stdout=log,stderr=subprocess.STDOUT).returncode
  record.update(returncode=rc,status='PASS' if rc==0 else 'FAIL')
 finally:uart.stop();(out/'shared-command.json').write_text(json.dumps(record,indent=2)+'\n')
 subprocess.run([sys.executable,str(B/'collect-shared.py'),run],check=True)
 if rc:raise RuntimeError('M01 shared point failed; preserve raw evidence')
 result=json.loads((out/'shared-summary.json').read_text());assert result['status']=='PASS' and result['vm_exit_codes']==[0,0,0];point=result['concurrent_ml'][0];protocol=point['cohort'];assert len(point['clients'])==2 and protocol['done_clients']==protocol['reported_clients']==[0,1]
 samples=[json.loads(line) for line in (out/'shared-runtime-samples.jsonl').read_text().splitlines()];end=max(e['observed_raw_ns'] for e in protocol['events'] if e['event']=='DONE');hot=[r for r in samples if protocol['host_origin_ns']<=r['host_raw_ns']<=end]
 assert all(r['gpu_selected_hz']==600000000 and r['gpu_actual_hz']==594000000 for r in point['clock_boundaries'])
 if a.phase!='qual':assert hot,'Fullcount point has no actual hot clock sample'
 if hot:assert {int(r['gpu_selected_hz']) for r in hot}=={600000000} and {int(r['gpu_actual_hz']) for r in hot}=={594000000}
 (out/'mixed-hot-clock.json').write_text(json.dumps(dict(samples=len(hot),selected_hz=sorted({int(r['gpu_selected_hz']) for r in hot}),actual_hz=sorted({int(r['gpu_actual_hz']) for r in hot}),boundary=point['clock_boundaries'],short_qual_scope='No continuous frequency assertion for a qualification shorter than1Hz' if not hot else None),indent=2)+'\n');print('PASS_SHARED_MIXED_POINT')
finally:subprocess.run([sys.executable,str(B/'restore-shared-mixed-runtime-v3.py')],check=True)
