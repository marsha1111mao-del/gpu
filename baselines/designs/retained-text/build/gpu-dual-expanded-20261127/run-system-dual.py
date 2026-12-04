#!/usr/bin/env python3
"""Run one retained-native trial, always restoring the frozen 1170 boot stack.

Prepare the payload first. Hardware execution requires lab-run.py with
--allow-rk-reboot; this entry never acquires a second nested lab lease.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import signal
import subprocess
import sys

sys.path.insert(0,'/home/mzh/gpu/scripts/run')
from gpu_native_handoff import GROUPS, Policy, validate_qualification

ROOT=Path('/home/mzh/gpu')
DUAL_BUILD=Path('/home/mzh/gpu/build/gpu-dual-expanded-20261127')
sys.path.insert(0,str(ROOT/"scripts/run"))
DEFAULT=ROOT/'build/system-realm-persistent-20261127'


def digest(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def write(path,value):path.write_text(json.dumps(value,indent=2)+'\n')


def manager_source(build,run_id):
    old=ROOT/'build/gpu-timeslice-20261114/manage-handoff-stack.py'
    text=old.read_text()
    changes={
        'record_dir = B / "deployment-r1"':f'record_dir = B / {run_id+"-deployment"!r}',
        'candidate_name = "vmlinuz-gpu-native-handoff-r1"':f'candidate_name = {"vmlinuz-"+run_id!r}',
        'new_fw = B / "handoff-firmware-r1/firmware"':'new_fw = B / "firmware-package/firmware"',
        'host = json.loads((B / "handoff-build/host-build.json").read_text())':'host = json.loads((B / "host-build.json").read_text())',
        'host["embedded_release"]':'host["release"]',
        'assert before["cpus"] == "0-1" and before["driver"] == "pmthor" and before["realm"] == 1':'assert before["cpus"] in ("0-1", "0-3") and before["driver"] == "pmthor" and before["realm"] == 1',
        'remote("for cpu in 2 3; do echo 0 > /sys/devices/system/cpu/cpu$cpu/online; done")':'remote("for cpu in 2 3; do echo " + ("1" if record["original"]["cpus"] == "0-3" else "0") + " > /sys/devices/system/cpu/cpu$cpu/online; done")',
    }
    for old_fragment,new in changes.items():
        if text.count(old_fragment)!=1:raise ValueError('Historical stack manager no longer matches: '+old_fragment)
        text=text.replace(old_fragment,new)
    marker='        record["status"] = "ACCEPTED_STACK_RESTORED"'
    assert text.count(marker)==1
    cleanup='''        mount()
        target = mountpoint + "/boot/" + candidate_name
        assert remote("sha256sum " + shlex.quote(target)).split()[0] == record["candidate_host_sha256"]
        remote("rm -- " + shlex.quote(target))
        unmount()
'''+marker
    text=text.replace(marker,cleanup)
    # Recent kernels embed an EFI/template banner as well as linux_banner.
    # Match the complete running /proc/version against exact Image strings.
    old_banner='banner = re.search(rb"Linux version [^\\x00\\n]+", image.read_bytes()).group().decode()'
    new_banner='banners = [value.decode().strip() for value in re.findall(rb"Linux version [^\\x00\\n]+", image.read_bytes())]; banner = banners[0]'
    if text.count(old_banner)!=1:raise ValueError('Banner extraction no longer matches the accepted manager')
    text=text.replace(old_banner,new_banner)
    text=text.replace('assert banner == record["candidate_proc_version"]',
                      'assert record["candidate_proc_version"] in banners; record["candidate_banner"] = record["candidate_proc_version"]')
    path=build/(f'manage-native-{run_id}.py')
    if path.exists():raise ValueError('Do not reuse a prior deployment run-id')
    path.write_text(text)
    return path


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bundle',type=Path,required=True)
    p.add_argument('--build-dir',type=Path,default=DEFAULT)
    p.add_argument('--group',choices=[g[0] for g in GROUPS],default='B')
    p.add_argument('--memory-mib',type=int,default=576)
    p.add_argument('--rootfs',default='/root/gpu-comprehensive/rootfs-trained-r1.ext4')
    p.add_argument('--qualify-preservation',action='store_true',
                   help='20 repeated idle handoffs plus <=4 formal outputs, including stale/foreign-owner syscall checks')
    p.add_argument('--qualification',type=Path,
                   help='Completed exact-stack R1 proof for an R8 probe, or R8 proof for a normal E trial')
    p.add_argument('--plan',action='store_true')
    a=p.parse_args();build=a.build_dir.resolve();bundle=a.bundle.resolve()
    _,q,k,r=next(g for g in GROUPS if g[0]==a.group)
    if not 384<=a.memory_mib<=768:p.error('Initial two-Client budget must be 384..768 MiB per Client')
    manifest=json.loads((bundle/'manifest.json').read_text())
    if manifest['protocol']!='native-retained-v1' or manifest['status']!='PREPARED_NOT_DEPLOYED':raise ValueError('Wrong payload protocol/status')
    for path,sha in [(manifest['initrd'],manifest['initrd_sha256']),
                     (manifest['Image'],manifest['Image_sha256']),
                     (manifest['firecracker'],manifest['firecracker_sha256'])]:
        if digest(path)!=sha:raise ValueError('Payload changed: '+path)
    for rec in manifest['stack_receipts'].values():
        if digest(rec['receipt'])!=rec['sha256']:raise ValueError('Build receipt changed; prepare a new bundle')
    firmware=json.loads((build/'firmware-package/result.json').read_text())
    if firmware['status']!='PACKAGED_NATIVE_NOT_BOOT_TESTED':raise ValueError('Candidate firmware not packaged')
    if firmware['rmm_receipt_sha256']!=digest(build/'rmm-build.json'):raise ValueError('Firmware uses a different RMM')
    rootfs=json.loads(Path(manifest['rootfs_provenance']).read_text())
    if a.qualify_preservation and (a.group not in ('B','E') or manifest['warmup']!=5 or manifest['iterations']>4):
        p.error('Preservation qualification uses B/E, 5 warmup and <=4 formal outputs')
    host=json.loads((build/'host-build.json').read_text());rmm=json.loads((build/'rmm-build.json').read_text())
    fingerprint={'host_Image':host['image_sha256'],'rmm_elf':rmm['sha256'],
                 'Guest_Image':manifest['Image_sha256'],'firecracker':manifest['firecracker_sha256'],
                 'programs':manifest['programs'],'rootfs':rootfs['rootfs_sha256'],
                 'controller':digest((ROOT/'scripts/run/gpu_native_handoff.py')),
                 'backend':digest((DUAL_BUILD/'remote-system-dual.py'))}
    qualified=False;prior=None
    if r>1:
        if not a.qualification:p.error('E requires an exact-stack preservation qualification receipt')
        prior=json.loads(a.qualification.read_text())
        validate_qualification(prior,fingerprint,1 if a.qualify_preservation else r)
        qualified=True
    Policy(q,k,r).validate(qualified)
    settings={'Q_ms':q,'K':k,'R':r,'group':a.group,'clients':2,'memory_mib':a.memory_mib,
              'gpu_hz':600000000,'warmup':manifest['warmup'],'iterations':manifest['iterations'],
              'rootfs':a.rootfs,'rootfs_sha256':rootfs['rootfs_sha256']}
    settings.update(stack_fingerprint=fingerprint,qualify_preservation=a.qualify_preservation)
    settings['dual_definition']=manifest['dual_definition']
    if digest(manifest['common_worker_receipt'])!=manifest['common_worker_receipt_sha256']:raise ValueError('Common worker receipt changed')
    if prior:settings['prior_qualification']=prior
    if a.plan:
        print(json.dumps({'status':'PLAN_ONLY_NO_HARDWARE_WRITES','settings':settings,
                          'restore':'Actual original Host boot config and hash-verified frozen1170 SD firmware',
                          'scope':'One trial only; R>1 performance remains gated.'},indent=2));return
    run_id=os.getenv('RUN_ID','')
    if not run_id.startswith('system-native-') or os.getenv('GPU_LAB_ALLOW_RK_REBOOT')!='1':p.error('Use lab-run.py --allow-rk-reboot and a system-native-* run-id')
    out=ROOT/'build/lab-runs'/run_id
    if json.loads((out/'result.json').read_text())['status']!='RUNNING':raise ValueError('No active lab-run owner')
    if not all(c.isalnum() or c in '-_' for c in run_id):raise ValueError('Invalid run-id')
    ssh,env=runpy.run_path(str(ROOT/'scripts/maintenance/lab-resources.py'))['ssh']('rk')
    fetch=runpy.run_path(str(ROOT/'build/gpu-comprehensive-20261114/verified_artifact_transfer.py'))['fetch']
    manager=manager_source(build,run_id);folder='/root/gpu-comprehensive/'+run_id
    record={'status':'PREPARING','run_id':run_id,'settings':settings,'stack_stages':[],'transfers':[]}
    settings['lab_run_id']=run_id
    files={'Image':Path(manifest['Image']),'firecracker':Path(manifest['firecracker']),
           'initrd.cpio':Path(manifest['initrd']),
           'probe.py':(DUAL_BUILD/'remote-system-dual.py'),
           'cleanup-owned.py':ROOT/'scripts/maintenance/cleanup-system-native-run.py',
           'gpu_native_handoff.py':(ROOT/'scripts/run/gpu_native_handoff.py'),
           'remote_common.py':ROOT/'build/gpu-comprehensive-20261114/remote-common-r2.py',
           'kernel_log_window.py':ROOT/'build/gpu-comprehensive-20261114/kernel_log_window.py'}
    settings['payload_sha256']={n:digest(path) for n,path in files.items()}
    write(out/'native-settings.json',settings);files['settings.json']=out/'native-settings.json'
    def remote(command,**kwargs):return subprocess.run(ssh+[command],env=env,check=True,**kwargs)
    def save():write(out/'native-execution.json',record)
    def stage(mode):
        stage_id=run_id+'-'+mode;directory=ROOT/'build/lab-runs'/stage_id;directory.mkdir()
        write(directory/'result.json',{'status':'RUNNING','parent_run':run_id})
        command=[sys.executable,str(manager),mode]
        with (directory/'manager.log').open('w') as log:
            rc=subprocess.run(command,env=dict(os.environ,RUN_ID=stage_id),stdout=log,stderr=subprocess.STDOUT).returncode
        record['stack_stages'].append({'run_id':stage_id,'command':command,'returncode':rc})
        write(directory/'result.json',{'status':'PASS' if rc==0 else 'FAIL','parent_run':run_id,'returncode':rc})
        save()
        if rc:raise RuntimeError(f'Stack {mode} failed; inspect {directory}')
    installed_attempted=False;remote_started=False
    def interrupted(signum,frame):raise KeyboardInterrupt(f'signal {signum}')
    signal.signal(signal.SIGTERM,interrupted)
    try:
        save()
        actual=remote('sha256sum '+shlex.quote(a.rootfs),capture_output=True,text=True,timeout=180).stdout.split()[0]
        if actual!=settings['rootfs_sha256']:raise ValueError('Existing remote trained rootfs changed')
        remote('mkdir -- '+shlex.quote(folder),timeout=30)
        for name,path in files.items():
            target=folder+'/'+name
            with path.open('rb') as stream:remote('cat > '+shlex.quote(target),stdin=stream,timeout=90)
            actual=remote('sha256sum '+shlex.quote(target),capture_output=True,text=True,timeout=90).stdout.split()[0]
            if actual!=digest(path):raise ValueError('Remote staged payload mismatch: '+name)
        remote('chmod 755 '+shlex.quote(folder+'/firecracker'),timeout=30)
        installed_attempted=True;stage('install')
        record['status']='RUNNING_ONE_NATIVE_TRIAL';save()
        command=shlex.join(['env','RUN_ID='+run_id,'timeout','900','python3','-u',folder+'/probe.py',folder])
        remote_started=True
        with (out/'native-backend.log').open('w') as log:
            rc=subprocess.run(ssh+[command],env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=960).returncode
        record.update(command=command,returncode=rc);save()
        # Completed remote artifacts are immutable. Retry only reads, never
        # rerun a measured workload to repair a failed copy.
        for name in ['result.json','platform-before.json','host-before.log','host-after.log','kernel-window.json','telemetry.jsonl',
                     *[f'vm-{vm}.{suffix}' for vm in range(3) for suffix in ('json','log')]]:
            exists=subprocess.run(ssh+['test -f '+shlex.quote(folder+'/'+name)],env=env,timeout=15).returncode==0
            if exists:fetch(ssh,env,folder+'/'+name,out/('native-'+name),3,record['transfers'])
        if rc:raise RuntimeError('Native hardware trial failed')
        result=json.loads((out/'native-result.json').read_text())
        if result['status']!='PASS_NATIVE_RETAINED_TRIAL':raise RuntimeError('Native result not PASS')
        record['status']='PASS_ONE_NATIVE_RETAINED_TRIAL'
    except BaseException as error:
        record.update(status='FAIL',error=repr(error));raise
    finally:
        # The task manager owns only this run's mountpoints/VMs. A restore
        # failure is retained explicitly and must never become performance PASS.
        if remote_started:
            try:
                command=shlex.join(['python3',folder+'/cleanup-owned.py',folder])
                record['owned_cleanup']=json.loads(remote(command,capture_output=True,text=True,timeout=90).stdout)
            except BaseException as error:record['owned_cleanup_error']=repr(error)
        state=build/(run_id+'-deployment')/'state.json'
        rollback_ready=state.exists() and json.loads(state.read_text()).get('original_config_sha256')
        if installed_attempted and rollback_ready:
            try:stage('restore')
            except BaseException as error:record.update(status='FAIL_BASELINE_RESTORE',restore_error=repr(error))
        if record.get('stack_stages') and record['stack_stages'][-1]['returncode']==0 and record['stack_stages'][-1]['run_id'].endswith('-restore'):
            cleanup_code='from pathlib import Path;import hashlib,json;root=Path('+repr(folder)+');expected='+repr({n:settings['payload_sha256'][n] for n in ('Image','firecracker','initrd.cpio')})+';removed=[]\nfor name,sha in expected.items():\n p=root/name\n if p.exists():\n  assert not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==sha\n  p.unlink();removed.append(name)\nprint(json.dumps(removed))'
            try:record['rebuildable_payloads_removed']=json.loads(remote('python3 -c '+shlex.quote(cleanup_code),capture_output=True,text=True,timeout=90).stdout)
            except BaseException as error:record['payload_cleanup_error']=repr(error)
        record['remote_started']=remote_started;save()
    if record['status']!='PASS_ONE_NATIVE_RETAINED_TRIAL':raise RuntimeError(record['status'])
    print(record['status'])


if __name__=='__main__':main()
