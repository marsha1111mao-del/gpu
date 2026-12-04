"""Run a model qualifier/formal trial under an existing exclusive lab lease."""
from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess,sys
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('--profile',choices=('ncnn-dual-W3-GATE720', 'ncnn-dual-W3-G02-qual', 'ncnn-dual-W3-G02-formal', 'ncnn-dual-W3-G03-qual', 'ncnn-dual-W3-G03-formal', 'ncnn-dual-W3-G04-qual', 'ncnn-dual-W3-G04-formal'),required=True);p.add_argument('--clients',type=int,choices=(1,2),default=1);p.add_argument('--check-only',action='store_true');a=p.parse_args()
O=B/'completion-graphics-assets-v3';manifest=json.loads((O/'manifest.json').read_text());profile=a.profile
assert (a.clients==1 if profile=='ncnn-dual-W3-GATE720' else a.clients==2), 'Gate is single Client; comparison uses two Clients'
hashes=json.loads((O/'shared/hashes.json').read_text())
assert hashes['initrd.cpio']==manifest['shared_initrd_sha256']
for name,digest in hashes.items():assert hashlib.sha256((O/'shared'/name).read_bytes()).hexdigest()==digest
if a.check_only:
 print(json.dumps(dict(status='PASS_OFFLINE_FIXED_FRAME_SHARED_INPUTS_NOT_GPU',profile=profile,clients=a.clients,definition=manifest['profiles'][profile],hashes=hashes),indent=2));raise SystemExit(0)
run_id=os.environ['RUN_ID'];out=R/'build/lab-runs'/run_id
assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk')
target=json.loads((B/'shared-graphics-accounting-v1/manifest.json').read_text())['rootfs']
actual=subprocess.check_output(ssh+['sha256sum '+shlex.quote(target)],env=env,text=True,timeout=180).split()[0];assert actual==manifest['rootfs_sha256']
cmd=['python3',str(O/'run-realm-xshm.py'),'--images',str(O/'shared'),'--workload','glmark','--performance','--benchmark-only','--suite','--profiles',profile,'--clients',str(a.clients),'--client-cpu-layout','round-robin','--cpu-frequency-khz','1800000','--rootfs',target,'--experiment-memory-mib','576','--experiment-gpu-hz','600000000']
sys.path.insert(0,str(R/'scripts/run'));from pi_uart import PiUartCapture
uart=PiUartCapture(out/'shared-uart.log','/tmp/'+run_id+'-shared-uart-stop',seconds=21600)
record={'status':'PREPARING','memory_mib_per_client':576,'command':cmd,'definition':manifest['profiles'][profile],'rootfs_sha256':actual,'source_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'safety':'Mandatory runtime protection unchanged; extra attack selftests NOT_RUN'}
try:
 try:
  uart.start();record['status']='RUNNING';(out/'shared-command.json').write_text(json.dumps(record,indent=2)+'\n')
  with (out/'shared-controller.log').open('w') as log:rc=subprocess.run(cmd,cwd=R,stdout=log,stderr=subprocess.STDOUT).returncode
  record.update(returncode=rc,status='PASS' if rc==0 else 'FAIL')
 finally:
  uart.stop();(out/'shared-command.json').write_text(json.dumps(record,indent=2)+'\n')
 subprocess.run([sys.executable,str(B/'collect-shared.py'),run_id],check=True)
 print(record['status']);raise SystemExit(rc)

finally:
 subprocess.run([sys.executable,str(B/'restore-completion-graphics-runtime-v3.py')],check=True)
