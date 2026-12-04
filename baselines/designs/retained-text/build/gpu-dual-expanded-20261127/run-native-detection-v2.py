from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess,sys
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('--case',choices=('D01','D02','D03','D04'),required=True);p.add_argument('--phase',choices=('qual','formal'),default='qual');a=p.parse_args()
run_id=os.environ['RUN_ID'];out=R/'build/lab-runs'/run_id
assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
registry_path=B/'detection-v2-arm-qualified-cases.json';registry=json.loads(registry_path.read_text())
assert registry['status']=='ARM_REFERENCES_VERIFIED_ALL4_CASES_GPU_QUALIFICATION_PENDING'
d=registry['cases'][a.case];iterations=2 if a.phase=='qual' else 50
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk')
def remote(command,**kwargs):return subprocess.run(ssh+[command],env=env,check=True,**kwargs)
folder='/root/gpu-comprehensive/'+run_id;base=R/'build/gpu-comprehensive-20261114'
files={'probe.py':B/'remote-host-native-detection-v2.py','remote_common.py':B/'remote-common-perf.py','phase_resources.py':B/'phase_resources_perf.py','kernel_log_window.py':base/'kernel_log_window.py','detection_v2_metrics.py':B/'detection_v2_metrics.py'}
for name,destination in [('worker','dual-model-bench'),('param','assets/model.ncnn.param'),('weights','assets/model.ncnn.bin')]:
 meta=d['assets'][name];path=Path(meta['path']);assert sha(path)==meta['sha256'];files[destination]=path
for image in (0,1):
 meta=d['assets'][f'image-{image}'];path=Path(meta['path']);assert sha(path)==meta['sha256'];files[f'assets/image-{image}.rgb']=path
 meta=d['arm_references'][str(image)];path=Path(meta['path']);assert sha(path)==meta['sha256'];files[f'assets/reference-{image}.bin']=path
settings={'run_id':run_id,'case':a.case,'clients':2,'model':d['model'],'rootfs':'/root/gpu-comprehensive/rootfs-trained-r1.ext4','rootfs_sha256':'b90d16232910ac1a18bdb213020d0ebc12d3423963e4991630b6fa25e133223d','gpu_hz':600000000,'width':d['width'],'height':d['height'],'elements':d['elements'],'classification':False,'warmup':5,'iterations':iterations,'param':'/tmp/assets/model.ncnn.param','weights':'/tmp/assets/model.ncnn.bin','external_assets':True,'timeout':1200,'definition':{'warmup':5,'iterations':iterations,'reference_digests':d['reference_digests']},'phase':'QUALIFICATION_NOT_FORMAL' if a.phase=='qual' else 'FORMAL','registry_sha256':sha(registry_path),'dataset_version':'sparse-dense-v2'}
settings['input_hashes']={n:sha(p) for n,p in files.items()}
(out/'native-settings.json').write_text(json.dumps(settings,indent=2)+'\n');files['settings.json']=out/'native-settings.json'
record={'status':'STAGING','files':{},'command':None}
try:
 actual=remote('sha256sum '+shlex.quote(settings['rootfs']),capture_output=True,text=True,timeout=180).stdout.split()[0];assert actual==settings['rootfs_sha256']
 remote('mkdir -- '+shlex.quote(folder),timeout=30)
 if settings.get('external_assets'):remote('mkdir -- '+shlex.quote(folder+'/assets'),timeout=30)
 for name,path in files.items():
  with path.open('rb') as data:remote('cat > '+shlex.quote(folder+'/'+name),stdin=data,timeout=120)
  actual=remote('sha256sum '+shlex.quote(folder+'/'+name),capture_output=True,text=True,timeout=60).stdout.split()[0];assert actual==sha(path)
  record['files'][name]={'path':str(path),'sha256':actual}
 remote('chmod 755 '+shlex.quote(folder+'/dual-model-bench'),timeout=30)
 command=shlex.join(['env','RUN_ID='+run_id,'timeout','1200','unshare','--mount','--propagation','private','python3','-u',folder+'/probe.py',folder]);record.update(status='RUNNING',command=command)
 (out/'native-command.json').write_text(json.dumps(record,indent=2)+'\n')
 with (out/'native-controller.log').open('w') as log:rc=subprocess.run(ssh+[command],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1260).returncode
 record['returncode']=rc
 fetch=runpy.run_path(str(base/'verified_artifact_transfer.py'))['fetch'];record['transfers']=[]
 for name in ('result.json','worker-0.log','worker-1.log','oracle-0.log','oracle-1.log','reference-0.bin','reference-1.bin','host-before.log','host-after.log','kernel-window.json','platform-before.json','telemetry.jsonl'):
  if subprocess.run(ssh+['test -f '+shlex.quote(folder+'/'+name)],env=env,timeout=20).returncode==0:
   fetch(ssh,env,folder+'/'+name,out/('native-'+name),3,record['transfers'])
 if rc:raise RuntimeError('native backend failed; evidence preserved')
 result=json.loads((out/'native-result.json').read_text());assert result['status']=='PASS_ACTUAL_HOST_NATIVE_DUAL_PROCESS'
 record['status']='PASS_ACTUAL_HOST_NATIVE_DUAL_PROCESS'
except BaseException as error:record.update(status='FAIL',error=repr(error));raise
finally:(out/'native-command.json').write_text(json.dumps(record,indent=2)+'\n')
subprocess.run([sys.executable,str(B/'reclaim-native-inputs.py')],check=True)
print(record['status'])
