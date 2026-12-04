"""Stage one actual dual-VM Venus trial under the outer nVHE lease."""
from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent;COMMON=R/'build/gpu-comprehensive-20261114'
p=argparse.ArgumentParser();p.add_argument('--profile',choices=('ncnn-dual-W3-G02-qual', 'ncnn-dual-W3-G02-formal', 'ncnn-dual-W3-G03-qual', 'ncnn-dual-W3-G03-formal', 'ncnn-dual-W3-G04-qual', 'ncnn-dual-W3-G04-formal'),required=True);p.add_argument('--check-only',action='store_true');a=p.parse_args()
O=B/'completion-graphics-assets-v3';manifest=json.loads((O/'manifest.json').read_text());profile=a.profile;definition=manifest['profiles'][profile]
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
build=json.loads((R/'build/gpu-normalization-20261114/virtio-guest-r1/result.json').read_text());image=Path(build['image']);assert sha(image)==build['sha256']
assert sha(O/'assets.ext4')==manifest['virgl_disk_sha256']
manifest['rootfs']=json.loads((B/'virgl-graphics-accounting-v1/manifest.json').read_text())['rootfs']
settings=dict(trial_timeout_seconds=1200 if definition['phase']=='qual' else definition['fixed_definition']['trial_timeout_seconds'],users=2,memory_mib=576,gpu_hz=600000000,family='graphics',cases=[{'profile':profile}],rootfs=manifest['rootfs'],rootfs_sha256=manifest['rootfs_sha256'])
files={'completion_graphics_metrics.py':B/'completion_graphics_metrics.py','fixed_graphics_metrics.py':B/'fixed_graphics_metrics.py','graphics_metrics_accounted.py':B/'graphics_metrics_accounted.py','Image':image,'assets.ext4':O/'assets.ext4','probe.py':B/'remote-virgl-completion-graphics-v3.py','graphics_metrics_hw.py':B/'graphics_metrics_accounted.py','remote_common.py':B/'remote-common-perf.py','phase_resources.py':B/'phase_resources_perf.py','kernel_log_window.py':COMMON/'kernel_log_window.py'}
if a.check_only:
 print(json.dumps(dict(status='PASS_OFFLINE_FIXED_FRAME_VIRGL_INPUTS_NOT_GPU',settings=settings,inputs={n:sha(p) for n,p in files.items()}),indent=2));raise SystemExit(0)
run_id=os.environ['RUN_ID'];out=R/'build/lab-runs'/run_id;assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
assert len(('/root/gpu-comprehensive/'+run_id+'/vm-1.sock').encode())<108
settings['run_id']=run_id
(out/'venus-settings.json').write_text(json.dumps(settings,indent=2)+'\n');(out/'venus-profiles.json').write_text(json.dumps(manifest['profiles'],indent=2)+'\n')
files.update({'settings.json':out/'venus-settings.json','profiles.json':out/'venus-profiles.json'})
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk');folder='/root/gpu-comprehensive/'+run_id
fetch=runpy.run_path(str(COMMON/'verified_artifact_transfer.py'))['fetch'];record={'status':'PREPARING','command':None,'inputs':{},'transfers':[]}
def remote(cmd,**kwargs):return subprocess.run(ssh+[cmd],env=env,check=True,**kwargs)
try:
 actual=remote('sha256sum '+shlex.quote(settings['rootfs']),capture_output=True,text=True,timeout=240).stdout.split()[0];assert actual==settings['rootfs_sha256']
 remote('mkdir -- '+shlex.quote(folder),timeout=30)
 for name,path in files.items():
  with path.open('rb') as f:remote('cat > '+shlex.quote(folder+'/'+name),stdin=f,timeout=120)
  actual=remote('sha256sum '+shlex.quote(folder+'/'+name),capture_output=True,text=True,timeout=90).stdout.split()[0];assert actual==sha(path);record['inputs'][name]=actual
 command=shlex.join(['env','RUN_ID='+run_id,'timeout',str(settings['trial_timeout_seconds']+900),'python3','-u',folder+'/probe.py',folder]);record.update(status='RUNNING',command=command)
 (out/'venus-command.json').write_text(json.dumps(record,indent=2)+'\n')
 with (out/'venus-controller.log').open('w') as log:rc=subprocess.run(ssh+[command],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=settings['trial_timeout_seconds']+960).returncode
 record['returncode']=rc
 names=['result.json','host-before.log','host-after.log','platform-before.json','kernel-window.json','telemetry.jsonl','vm-0.log','vm-1.log','model-client-0.log','model-client-1.log']
 for name in names:
  if subprocess.run(ssh+['test -f '+shlex.quote(folder+'/'+name)],env=env,timeout=20).returncode==0:fetch(ssh,env,folder+'/'+name,out/('venus-'+name),3,record['transfers'])
 if rc:raise RuntimeError('Virgl graphics failed; preserve artifacts')
 result=json.loads((out/'venus-result.json').read_text());assert result['status']=='PASS_HARDWARE_VIRGL_PARAMETER_MATRIX'
 # Remove only verified staged payloads of this terminal trial; keep raw evidence.
 for name in ('Image','assets.ext4'):
  actual=remote('sha256sum '+shlex.quote(folder+'/'+name),capture_output=True,text=True,timeout=90).stdout.split()[0];assert actual==record['inputs'][name]
  remote('test ! -L '+shlex.quote(folder+'/'+name)+' && rm -- '+shlex.quote(folder+'/'+name),timeout=30)
 record['status']='PASS_ACTUAL_DUAL_VM_VENUS'
except BaseException as error:record.update(status='FAIL',error=repr(error));raise
finally:(out/'venus-command.json').write_text(json.dumps(record,indent=2)+'\n')
print(record['status'])
