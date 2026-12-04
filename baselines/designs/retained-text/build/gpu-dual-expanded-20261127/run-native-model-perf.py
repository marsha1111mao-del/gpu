from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess,sys
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('--model',choices=('mobilenetv2','resnet50','squeezenet','resnet20','resnet18','resnet34','yolov8n'),default='mobilenetv2');p.add_argument('--width',type=int,default=224);p.add_argument('--warmup',type=int,default=5);p.add_argument('--iterations',type=int,default=2);a=p.parse_args()
run_id=os.environ['RUN_ID'];out=R/'build/lab-runs'/run_id
assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def remote(command,**kwargs):return subprocess.run(ssh+[command],env=env,check=True,**kwargs)
folder='/root/gpu-comprehensive/'+run_id
base=R/'build/gpu-comprehensive-20261114'
files={'probe.py':B/'remote-host-native-formal.py','dual-model-bench':B/'yolo-worker-v1/dual-yolo-bench' if a.model=='yolov8n' else B/'dual-model-bench','remote_common.py':B/'remote-common-perf.py','phase_resources.py':B/'phase_resources_perf.py','kernel_log_window.py':base/'kernel_log_window.py'}
manifest=json.loads((R/'build/gpu-wc-handoff-20261119/adapters/trained/manifest.json').read_text())
settings={'run_id':run_id,'clients':2,'model':a.model,'rootfs':'/root/gpu-comprehensive/rootfs-trained-r1.ext4','rootfs_sha256':manifest['rootfs_sha256'],'gpu_hz':600000000,'width':224,'height':224,'elements':1000,'classification':True,'warmup':a.warmup,'iterations':a.iterations,'param':f'/root/ncnn/models/{a.model}-trained.param','weights':f'/root/ncnn/models/{a.model}-trained.bin','timeout':900}
settings['width']=settings['height']=a.width
settings['elements']=10 if a.model=='resnet20' else 705600 if a.model=='yolov8n' else 1000
settings['classification']=a.model!='yolov8n'
if a.model in ('squeezenet','resnet20','resnet18','resnet34','yolov8n'):
 local=B/'models'/('resnet20' if a.model=='resnet20' else 'yolov8n-640-r2' if a.model=='yolov8n' else a.model+'-torchvision')
 settings.update(external_assets=True,param='/tmp/assets/'+a.model+'.ncnn.param',weights='/tmp/assets/'+a.model+'.ncnn.bin')
 files['assets/'+a.model+'.ncnn.param']=local/(a.model+'.ncnn.param')
 files['assets/'+a.model+'.ncnn.bin']=local/(a.model+'.ncnn.bin')
if a.model=='yolov8n':
 settings['input_files']=True
 for seed in (0,1):files[f'assets/input-{seed}.f32']=B/f'inputsets/yolov8n-640-r1/input-{seed}.f32'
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
 if a.model=='yolov8n':
  subprocess.run([sys.executable,str(B/'verify-yolo-reference.py'),str(out)],check=True)
 record['status']='PASS_ACTUAL_HOST_NATIVE_DUAL_PROCESS'
except BaseException as error:record.update(status='FAIL',error=repr(error));raise
finally:(out/'native-command.json').write_text(json.dumps(record,indent=2)+'\n')
subprocess.run([sys.executable,str(B/'reclaim-native-inputs.py')],check=True)
print(record['status'])
