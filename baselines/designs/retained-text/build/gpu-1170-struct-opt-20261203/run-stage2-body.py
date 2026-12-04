"""Run Opt1 only after all63 offline checks, preserving default1170 runtime."""
from pathlib import Path
import argparse,hashlib,json,os,re,runpy,shlex,subprocess,tarfile
R=Path('/home/mzh/gpu');E=Path(__file__).resolve().parent;S=E/'stage2';B=R/'build/gpu-dual-expanded-20261127'
p=argparse.ArgumentParser();p.add_argument('--security',type=Path,default=S/'offline-security-r2');a=p.parse_args()
assert 'MAP_TRANSACTION_RSI=PASS legacy=3 MAP_BATCH=6' in (S/'map-batch-unit-r3.log').read_text()
parent=os.environ['RUN_ID'];out=R/'build/lab-runs'/parent;assert json.loads((out/'result.json').read_text())['status']=='RUNNING'
ssh,env=runpy.run_path(str(R/'scripts/maintenance/lab-resources.py'))['ssh']('rk')
def sha(p):
 with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def remote(command,**kwargs):return subprocess.run(ssh+[command],env=env,check=True,**kwargs)
def query(command,timeout=90):return remote(command,capture_output=True,text=True,timeout=timeout).stdout.strip()
cache={}
def upload(p,target):
 h=sha(p)
 if cache.get(target)==h:return
 query('mkdir -p '+shlex.quote(str(Path(target).parent)))
 with Path(p).open('rb') as f:remote('cat > '+shlex.quote(target),stdin=f,timeout=180)
 assert query('sha256sum '+shlex.quote(target),timeout=180).split()[0]==h;cache[target]=h
assert os.environ.get('GPU_LAB_ALLOW_RK_REBOOT')=='1'
# Preserve actual SD2 bytes and the currently selected boot config before flash.
for name,cmd in [('sd2-boot-before.bin','dd if=/dev/mmcblk1 bs=512 count=24576 status=none'),('sd-kernel-before.img','dd if=/dev/mmcblk1p3 bs=1M status=none')]:
 with (out/name).open('xb') as f:remote(cmd,stdout=f,timeout=180)
 query('test "$(cat /sys/class/block/mmcblk1/device/type)" = SD')
backup=(out/'sd2-boot-before.bin').read_bytes()
old=E/'workspace/build/gpu-1170-20261114/firmware'
for name,offset in [('idbloader.img',32768),('u-boot.itb',8388608)]:
 data=(old/name).read_bytes();assert backup[offset:offset+len(data)]==data,'Unexpected starting firmware'
config=remote("debugfs -R 'cat /boot/extlinux/extlinux.conf' /dev/mmcblk1p3",capture_output=True,text=True).stdout
(out/'extlinux-before.conf').write_text(config)
(out/'restore-authority.json').write_text(json.dumps({'frozen_firmware':str(old),'sd2_boot_before_sha256':sha(out/'sd2-boot-before.bin'),'kernel_before_sha256':sha(out/'sd-kernel-before.img'),'extlinux_sha256':sha(out/'extlinux-before.conf')},indent=2)+'\n')
with (out/'firmware-deploy.log').open('w') as log:
 subprocess.run(['python3',str(R/'scripts/run/deploy-rmm-firmware.py'),'--firmware',str(S/'firmware'),'--run-id',parent],cwd=R,env=os.environ,stdout=log,stderr=subprocess.STDOUT,check=True)
rootfs={'graphics':'/root/GPU-SFTP/firecracker-bins/rootfs/rootfs-panfrost.ext4','models':'/root/gpu-comprehensive/rootfs-trained-r1.ext4'}
for kind,workload in [('graphics','gate-720p'),('models','C03')]:
 with (out/(kind+'-board-check.json')).open('w') as f:
  subprocess.run(['python3',str(R/'scripts/check/resolve-test-artifacts.py'),'--registry',str(S/'artifact-registry-candidate.json'),'--stack','1170','--workload',workload,'--check-board'],stdout=f,stderr=subprocess.STDOUT,check=True)
identities={k:query('stat -c %i:%s:%Y:%Z '+v) for k,v in rootfs.items()}
board='/root/gpu-1170-struct-opt-20261203/stage2';fixed=E/'workspace/build/gpu-1170-20261114';image=S/'payload/client-Image';receipt=json.loads((S/'build-receipt.json').read_text());assert sha(image)==receipt['client_image_sha256']
upload(image,board+'/firecracker-bins/kernels/realm-xshm/Image')
upload(fixed/'graphics-runtime/proxy-Image',board+'/firecracker-bins/kernels/realm-xshm/proxy/Image')
fc=R/'build/baselines/shared-rk3588-opp3/firecracker';assert sha(fc)=='fb2c3816d776a288d34b8c7f5b74b1e1722bb64d79079cac9c303319361310ec';upload(fc,board+'/firecracker-bins/bin/firecracker');query('chmod 755 '+board+'/firecracker-bins/bin/firecracker')
record=dict(status='RUNNING',source='frozen1170+Opt1+Opt2 MAP_BATCH',security='Direct BO cache test; final63 after1+2+3 per user',client_Image_sha256=sha(image),cases=[])
def save():(out/'stage-results.json').write_text(json.dumps(record,indent=2)+'\n')
def trial(case,source,profile,clients,memory,kind):
 run=parent+'-'+case;folder=R/'build/lab-runs'/run;folder.mkdir()
 text=(source/'runner.py').read_text();local=S/(case+'-runner.py');local.write_text(text)
 upload(local,board+'/runner.py');upload(source/'initrd.cpio',board+'/firecracker-bins/kernels/realm-xshm/initrd.cpio')
 assert query('stat -c %i:%s:%Y:%Z '+rootfs[kind])==identities[kind]
 command=['python3','-u',board+'/runner.py','--root',board,'--run-id',run,'--trusted-events','--parallel-boot','--performance','--transport','--gpu-flow','--pin-cpus','--memory-pages','2049','--clients',str(clients)]
 if case=='compute':command+=['--compute-rootfs',rootfs[kind]]
 else:command+=['--glmark-rootfs',rootfs[kind],'--benchmark-only','--suite','--profiles',profile,'--client-cpu-layout','round-robin','--cpu-frequency-khz','1800000','--experiment-memory-mib',str(memory),'--experiment-gpu-hz','600000000']
 row=dict(case=case,run_id=run,command=command,status='RUNNING');record['cases'].append(row);save()
 before=remote('dmesg',capture_output=True,text=True).stdout;(folder/'host-before.log').write_text(before)
 with (folder/'controller.log').open('w') as f:rc=subprocess.run(ssh+[shlex.join(command)],env=env,stdout=f,stderr=subprocess.STDOUT).returncode
 after=remote('dmesg',capture_output=True,text=True).stdout;(folder/'host-after.log').write_text(after)
 row.update(returncode=rc,status='PASS' if rc==0 else 'FAIL');save()
 with (folder/'board-evidence.tar').open('wb') as f:remote('tar -C '+shlex.quote(board+'/log/realm-xshm/'+run)+' -cf - .',stdout=f,timeout=180)
 with tarfile.open(folder/'board-evidence.tar') as tar:tar.extractall(folder/'board',filter='data')
 summary=json.loads((folder/'board/summary.json').read_text());row['summary']=summary;save()
 delta,proof=runpy.run_path(str(B.parent/'gpu-comprehensive-20261114/kernel_log_window.py'))['new_records'](before,after);(folder/'kernel-window.json').write_text(json.dumps(proof,indent=2)+'\n')
 errors=re.findall(r'[^\n]*(?:BUG:|Oops:|WARNING: CPU:|Kernel panic|Out of memory|RMM GPU release failed|GPU.*fault|Group submit fence[^\n]*timed out)[^\n]*',delta)
 assert rc==0 and summary['status']=='PASS' and not errors,(case,rc,errors)
 assert summary['vm_exit_codes']==[0]*(clients+1)
 if case=='compute':assert summary['two_client_compute_check']=='PASS'
 elif case=='gate720':
  metrics=summary['concurrent_ml'][0]['clients'];assert len(metrics)==1 and metrics[0]['score']>=1000 and metrics[0]['validation']==[26,1,6],metrics
  row['score']=metrics[0]['score']
 print(case,'PASS rc0',('score='+str(row['score'])) if 'score' in row else '',flush=True);save()
try:
 trial('compute',fixed/'compute-runtime',None,2,476,'graphics')
 graphics=B/'shared-graphics-accounting-v1/shared'
 trial('gate720',graphics,'ncnn-dual-G720',1,476,'graphics')
 # Updated user schedule: profile the two structural bottlenecks first;
 # C01 and dual1080p belong to the final1+2+3 formal matrix.
 for case in ('C03','C09'):
  origin=B/'shared-model-perf-v2'/case;m=json.loads((origin/'manifest.json').read_text())
  for name,h in m['shared_hashes'].items():assert sha(origin/'shared'/name)==h
  for item in m['assets'].values():assert sha(item['path'])==item['sha256']
  trial(case,origin/'shared','ncnn-dual-'+case+'-formal',2,768 if case=='C03' else 576,'models')
 record['status']='PASS_OPT12_COMPUTE_GATE_C03_C09';save()
except BaseException as error:record.update(status='FAIL',error=repr(error));save();raise
print(record['status'])
