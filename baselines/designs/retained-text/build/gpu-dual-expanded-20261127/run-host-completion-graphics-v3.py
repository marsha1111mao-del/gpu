"""Two actual Host glmark processes, no Realm and no per-scene restart."""
from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent;COMMON=R/'build/gpu-comprehensive-20261114'
M=json.loads((B/'completion-graphics-assets-v3/manifest.json').read_text())
p=argparse.ArgumentParser();p.add_argument('--case',choices=('G02','G03','G04'),required=True);p.add_argument('--phase',choices=('qual','formal','pilot'),default='qual');p.add_argument('--check-only',action='store_true');a=p.parse_args()
profile='ncnn-dual-W3-'+a.case+'-'+('qual' if a.phase=='qual' else 'formal');d=M['profiles'][profile]
gl=json.loads((B/'persistent-glmark-completions-v3/manifest.json').read_text());binary=Path(gl['binary']);sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();assert sha(binary)==M['worker_sha256']==gl['binary_sha256']
manifest=json.loads((R/'build/gpu-comprehensive-20261114/graphics-r2/manifest.json').read_text())
settings=dict(clients=2,profile=profile,size=d['size'],short=True,peer_one_frame=False,
              phase=a.phase,benchmark=d['benchmark'],fixed_definition=d['fixed_definition'],warmup=0,iterations=1,
              rootfs=manifest['remote_rootfs'],rootfs_sha256=manifest['rootfs_sha256'],gpu_hz=600000000,
              timeout=1200 if a.phase=='qual' else d['fixed_definition']['trial_timeout_seconds'])
files={'probe.py':B/'remote-host-completion-graphics-v3.py','dual-model-bench':binary,
       'completion_graphics_metrics.py':B/'completion_graphics_metrics.py',
       'fixed_graphics_metrics.py':B/'fixed_graphics_metrics.py',
       'graphics_metrics_accounted.py':B/'graphics_metrics_accounted.py',
       'remote_common.py':B/'remote-common-perf.py','phase_resources.py':B/'phase_resources_perf.py',
       'kernel_log_window.py':COMMON/'kernel_log_window.py'}
settings['input_hashes']={n:sha(p) for n,p in files.items()}
if a.check_only:
 print(json.dumps(dict(status='PASS_OFFLINE_FIXED_FRAME_NATIVE_INPUTS_NOT_GPU',settings=settings),indent=2));raise SystemExit(0)
run_id=os.environ['RUN_ID'];out=R/'build/lab-runs'/run_id;assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
settings['run_id']=run_id
(out/'graphics-settings.json').write_text(json.dumps(settings,indent=2)+'\n');files['settings.json']=out/'graphics-settings.json'
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk');folder='/root/gpu-comprehensive/'+run_id
fetch=runpy.run_path(str(COMMON/'verified_artifact_transfer.py'))['fetch'];record={'status':'PREPARING','inputs':settings['input_hashes'],'transfers':[]}
def remote(cmd,**kwargs):return subprocess.run(ssh+[cmd],env=env,check=True,**kwargs)
try:
 actual=remote('sha256sum '+shlex.quote(settings['rootfs']),capture_output=True,text=True,timeout=240).stdout.split()[0];assert actual==settings['rootfs_sha256']
 remote('mkdir -- '+shlex.quote(folder),timeout=30)
 for name,path in files.items():
  with path.open('rb') as f:remote('cat > '+shlex.quote(folder+'/'+name),stdin=f,timeout=120)
  actual=remote('sha256sum '+shlex.quote(folder+'/'+name),capture_output=True,text=True,timeout=60).stdout.split()[0];assert actual==sha(path)
 remote('chmod 755 '+shlex.quote(folder+'/dual-model-bench'))
 command=shlex.join(['env','RUN_ID='+run_id,'timeout',str(settings['timeout']+300),'unshare','--mount','--propagation','private','python3','-u',folder+'/probe.py',folder]);record.update(status='RUNNING',command=command)
 with (out/'graphics-controller.log').open('w') as log:rc=subprocess.run(ssh+[command],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=settings['timeout']+360).returncode
 record['returncode']=rc
 for name in ('result.json','worker-0.log','worker-1.log','validation-0.log','validation-1.log','host-before.log','host-after.log','platform-before.json','kernel-window.json','telemetry.jsonl'):
  if subprocess.run(ssh+['test -f '+shlex.quote(folder+'/'+name)],env=env,timeout=20).returncode==0:fetch(ssh,env,folder+'/'+name,out/('graphics-'+name),3,record['transfers'])
 if rc:raise RuntimeError('Host graphics failed; evidence retained')
 result=json.loads((out/'graphics-result.json').read_text());assert result['status']=='PASS_ACTUAL_HOST_NATIVE_DUAL_GRAPHICS'
 record['status']='PASS_ACTUAL_HOST_DUAL_GRAPHICS'
except BaseException as e:record.update(status='FAIL',error=repr(e));raise
finally:(out/'graphics-command.json').write_text(json.dumps(record,indent=2)+'\n')
print(record['status'])
