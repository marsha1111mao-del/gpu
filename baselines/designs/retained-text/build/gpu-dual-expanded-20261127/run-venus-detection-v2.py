"""Stage one actual dual-VM Venus trial under the outer nVHE lease."""
from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent;COMMON=R/'build/gpu-comprehensive-20261114'
p=argparse.ArgumentParser();p.add_argument('--case',choices=('D01','D02','D03','D04'),required=True);p.add_argument('--phase',choices=('qual','formal'),default='qual');a=p.parse_args()
run_id=os.environ['RUN_ID'];out=R/'build/lab-runs'/run_id;assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
O=B/'venus-detection-v2'/a.case;manifest=json.loads((O/'manifest.json').read_text());profile=f'ncnn-dual-{a.case}-{a.phase}';definition=manifest['profiles'][profile]
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
build=json.loads((R/'build/gpu-normalization-20261114/virtio-guest-r1/result.json').read_text());image=Path(build['image']);assert sha(image)==build['sha256']
assert sha(O/'assets.ext4')==manifest['disk_sha256']
settings=dict(run_id=run_id,users=2,memory_mib=768 if a.case in ('C03','C04') else 576,gpu_hz=600000000,family='trained',cases=[{'profile':profile}],rootfs='/root/gpu-comprehensive/rootfs-trained-r1.ext4',rootfs_sha256=manifest['rootfs_sha256'],external_model=any(n.endswith('.ncnn.param') for n in manifest['assets']))
(out/'venus-settings.json').write_text(json.dumps(settings,indent=2)+'\n');(out/'venus-profiles.json').write_text(json.dumps(manifest['profiles'],indent=2)+'\n')
files={'Image':image,'assets.ext4':O/'assets.ext4','probe.py':B/'remote-venus-detection-v2.py','detection_v2_metrics.py':B/'detection_v2_metrics.py','remote_common.py':B/'remote-common-perf.py','phase_resources.py':B/'phase_resources_perf.py','kernel_log_window.py':COMMON/'kernel_log_window.py','venus_server_runtime.py':COMMON/'venus-server-runtime-r2.py','venus-server.json':COMMON/'udmabuf-host-r1/venus-server-config.json','settings.json':out/'venus-settings.json','profiles.json':out/'venus-profiles.json'}
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk');folder='/root/gpu-comprehensive/'+run_id
fetch=runpy.run_path(str(COMMON/'verified_artifact_transfer.py'))['fetch'];record={'status':'PREPARING','command':None,'inputs':{},'transfers':[]}
def remote(cmd,**kwargs):return subprocess.run(ssh+[cmd],env=env,check=True,**kwargs)
try:
 actual=remote('sha256sum '+shlex.quote(settings['rootfs']),capture_output=True,text=True,timeout=240).stdout.split()[0];assert actual==settings['rootfs_sha256']
 remote('mkdir -- '+shlex.quote(folder),timeout=30)
 for name,path in files.items():
  with path.open('rb') as f:remote('cat > '+shlex.quote(folder+'/'+name),stdin=f,timeout=120)
  actual=remote('sha256sum '+shlex.quote(folder+'/'+name),capture_output=True,text=True,timeout=90).stdout.split()[0];assert actual==sha(path);record['inputs'][name]=actual
 command=shlex.join(['env','RUN_ID='+run_id,'timeout','1800','python3','-u',folder+'/probe.py',folder]);record.update(status='RUNNING',command=command)
 (out/'venus-command.json').write_text(json.dumps(record,indent=2)+'\n')
 with (out/'venus-controller.log').open('w') as log:rc=subprocess.run(ssh+[command],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1860).returncode
 record['returncode']=rc
 names=['result.json','host-before.log','host-after.log','platform-before.json','kernel-window.json','telemetry.jsonl','vm-0.log','vm-1.log','model-client-0.log','model-client-1.log']
 for name in names:
  if subprocess.run(ssh+['test -f '+shlex.quote(folder+'/'+name)],env=env,timeout=20).returncode==0:fetch(ssh,env,folder+'/'+name,out/('venus-'+name),3,record['transfers'])
 if rc:raise RuntimeError('Venus workload failed; preserve artifacts')
 result=json.loads((out/'venus-result.json').read_text());assert result['status']=='PASS_HARDWARE_VIRGL_PARAMETER_MATRIX'
 # Remove only verified staged payloads of this terminal trial; keep raw evidence.
 for name in ('Image','assets.ext4'):
  actual=remote('sha256sum '+shlex.quote(folder+'/'+name),capture_output=True,text=True,timeout=90).stdout.split()[0];assert actual==record['inputs'][name]
  remote('test ! -L '+shlex.quote(folder+'/'+name)+' && rm -- '+shlex.quote(folder+'/'+name),timeout=30)
 record['status']='PASS_ACTUAL_DUAL_VM_VENUS'
except BaseException as error:record.update(status='FAIL',error=repr(error));raise
finally:(out/'venus-command.json').write_text(json.dumps(record,indent=2)+'\n')
print(record['status'])
