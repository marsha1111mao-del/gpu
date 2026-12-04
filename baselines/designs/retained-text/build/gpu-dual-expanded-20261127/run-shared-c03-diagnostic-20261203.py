"""Run a model qualifier/formal trial under an existing exclusive lab lease."""
from pathlib import Path
import argparse,hashlib,json,os,runpy,shlex,subprocess,sys
R=Path('/home/mzh/gpu');B=Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('--case',choices=('C01','C02','C09','C03','C04'),required=True);p.add_argument('--phase',choices=('qual','formal'),default='qual');p.add_argument('--memory',type=int,choices=(576,768,1024),default=576);a=p.parse_args()
run_id=os.environ['RUN_ID'];out=R/'build/lab-runs'/run_id
assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
O=B/'shared-model-perf-v2'/a.case;manifest=json.loads((O/'manifest.json').read_text())
profile=f'ncnn-dual-{a.case}-{a.phase}';assert profile in manifest['profiles']
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk')
target='/root/gpu-comprehensive/rootfs-trained-r1.ext4'
actual=subprocess.check_output(ssh+['sha256sum '+shlex.quote(target)],env=env,text=True,timeout=180).split()[0];assert actual==manifest['rootfs_sha256']
cmd=['python3',str(O/'run-realm-xshm.py'),'--images',str(O/'shared'),'--workload','glmark','--performance','--benchmark-only','--suite','--profiles',profile,'--clients','2','--client-cpu-layout','round-robin','--cpu-frequency-khz','1800000','--rootfs',target,'--experiment-memory-mib',str(a.memory),'--experiment-gpu-hz','600000000','--rpc-stats']
sys.path.insert(0,str(R/'scripts/run'));from pi_uart import PiUartCapture
uart=PiUartCapture(out/'shared-uart.log','/tmp/'+run_id+'-shared-uart-stop',seconds=7200)
record={'status':'PREPARING','memory_mib_per_client':a.memory,'command':cmd,'definition':manifest['profiles'][profile],'rootfs_sha256':actual,'source_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'safety':'Mandatory runtime protection unchanged; extra attack selftests NOT_RUN'}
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
 subprocess.run([sys.executable,str(B/'restore-shared-demux-runtime.py')],check=True)
