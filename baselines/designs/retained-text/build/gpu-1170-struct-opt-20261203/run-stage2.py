from pathlib import Path
import json,os,subprocess,runpy
R=Path('/home/mzh/gpu');E=Path(__file__).resolve().parent
parent=os.environ['RUN_ID'];out=R/'build/lab-runs'/parent
try:
 runpy.run_path(str(E/'run-stage2-body.py'),run_name='__main__')
except BaseException:
 stage=parent+'-restore';folder=R/'build/lab-runs'/stage;folder.mkdir();(folder/'result.json').write_text(json.dumps({'status':'RUNNING','parent':parent})+'\n')
 with (folder/'restore.log').open('w') as log:
  rc=subprocess.run(['python3',str(R/'scripts/run/deploy-rmm-firmware.py'),'--firmware',str(E/'workspace/build/gpu-1170-20261114/firmware'),'--run-id',stage],cwd=R,env=dict(os.environ,RUN_ID=stage),stdout=log,stderr=subprocess.STDOUT).returncode
 (folder/'result.json').write_text(json.dumps({'status':'PASS_RESTORE' if rc==0 else 'FAIL_RESTORE','returncode':rc,'parent':parent},indent=2)+'\n')
 raise
