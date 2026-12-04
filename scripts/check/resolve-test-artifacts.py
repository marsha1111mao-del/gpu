#!/usr/bin/env python3
"""Resolve exact GPU test artifacts and optionally inspect the board read-only."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]


def local_path(path):
    path = Path(path)
    return path if path.is_absolute() else ROOT/path


def digest(stream):
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def records(value):
    if isinstance(value, dict):
        if {'path', 'sha256', 'size_bytes'} <= value.keys():
            yield value
        for item in value.values():
            yield from records(item)
    elif isinstance(value, list):
        for item in value:
            yield from records(item)


def validate_local(value):
    failures, checked, seen = [], [], set()
    for record in records(value):
        path = local_path(record['path'])
        key = (str(path), record.get('archive_member'), record['sha256'])
        if key in seen:
            continue
        seen.add(key)
        label = str(path) + ('#'+record['archive_member'] if 'archive_member' in record else '')
        try:
            if 'archive_member' in record:
                with path.open('rb') as source:
                    archive_sha = digest(source)
                if archive_sha != record['archive_sha256']:
                    raise ValueError('archive SHA-256 mismatch')
                with tarfile.open(path) as archive:
                    member = archive.getmember(record['archive_member'])
                    if not member.isfile():
                        raise ValueError('registered archive member is not a regular file')
                    with archive.extractfile(member) as source:
                        actual = digest(source)
                    size = member.size
            else:
                with path.open('rb') as source:
                    actual = digest(source)
                size = path.stat().st_size
            if size != record['size_bytes'] or actual != record['sha256']:
                raise ValueError(f'expected {record["sha256"]}/{record["size_bytes"]}, actual {actual}/{size}')
            checked.append(label)
        except (OSError, ValueError, KeyError, tarfile.TarError) as error:
            failures.append(dict(layer='local_artifact', path=label, error=str(error),
                                 authority_source=str(path)))
    return checked, failures


def resolve(registry, stack_id, workload, bundle_id=None):
    if stack_id not in registry['stacks']:
        raise ValueError('unknown stack: '+stack_id)
    candidates = [item for item in registry['workload_bindings'].get(workload, [])
                  if item['stack_id'] == stack_id and
                  (bundle_id is None or item['bundle_id'] == bundle_id)]
    if len(candidates) != 1:
        raise ValueError(f'expected one legal binding for {stack_id}/{workload}; found {len(candidates)}')
    binding = copy.deepcopy(candidates[0])
    family = binding.get('workload_family',workload)
    stack = copy.deepcopy(registry['stacks'][stack_id])
    bundle = stack['bundles'][binding['bundle_id']]
    rootfs = copy.deepcopy(registry['rootfs_catalog'][binding['rootfs_id']])
    if rootfs['kind'] != 'rootfs' or family in rootfs['forbidden_workloads']:
        raise ValueError('rootfs capability policy rejects '+binding['rootfs_id']+' for '+workload)
    graphics = family in ('gate-720p', 'G01', 'G02', 'G03', 'G04')
    if graphics and 'glmark2-shaders' not in rootfs['capabilities']:
        raise ValueError('graphics workload requires glmark2-shaders')
    if family in ('C01', 'C02', 'C03', 'C04', 'C09', 'D01', 'M01') and 'trained-weights' not in rootfs['capabilities']:
        raise ValueError('model workload requires trained-weights')
    if family=='compute' and 'gles' not in rootfs['capabilities']:
        raise ValueError('GLES compute requires GLES libraries, not a minimal Proxy boot rootfs')
    assets = copy.deepcopy(registry['rootfs_catalog'][binding['assets_id']]) if binding['assets_id'] else None
    if assets and assets['kind'] != 'assets':
        raise ValueError('assets binding must use an assets disk')
    stack['host'] = bundle.get('host_override', stack['host'])
    stack['required_devices'] += bundle.get('additional_required_devices', [])
    del stack['bundles']
    return dict(binding=binding, stack=stack, bundle=bundle, rootfs=rootfs, assets=assets,
                rootfs_arguments=['--rootfs', rootfs['board_path'], '--rootfs-sha256', rootfs['sha256']],
                entry_command=[sys.executable,str(local_path(bundle['entrypoint']['path'])),*binding.get('entry_arguments',[])],
                entry_environment=binding.get('entry_environment',{}),
                run_requires_allow_rk_reboot=bundle.get('run_requires_allow_rk_reboot',stack['allow_rk_reboot']),
                mode_transition_requires_allow_rk_reboot=bundle.get('mode_transition_requires_allow_rk_reboot',stack['allow_rk_reboot']),
                materialization_required=bundle.get('materialization_required',False),
                deployment_authorized=False,
                note='Read-only resolution only. A mismatch never triggers repair, reboot, install or a hardware test.')


def inspect_board(resolved):
    stack = resolved['stack']
    image = stack['host']
    rootfs = resolved['rootfs']
    firmware = {name: dict(device=row['board_device'],offset=row['board_offset_bytes'],size=row['size_bytes'])
                for name,row in stack['firmware'].items() if 'board_offset_bytes' in row}
    request = dict(rootfs=rootfs['board_path'], devices=stack['required_devices'],
                   kernel_partition=image['board_kernel_partition'], kernel_path=image['board_image_path'], firmware=firmware)
    # This program opens files/devices read-only and runs debugfs without -w.
    # It never creates files, mounts filesystems, takes a lease, or changes state.
    program = '''import fcntl,hashlib,json,os,subprocess
from pathlib import Path
q=json.loads(__import__('sys').argv[1]);r={}
for k,p in [('proc_version','/proc/version'),('cmdline','/proc/cmdline'),('online_cpus','/sys/devices/system/cpu/online')]:r[k]=Path(p).read_text().strip()
r['release']=os.uname().release
r['gpu_driver']=Path('/sys/bus/platform/devices/fb000000.gpu/driver').resolve().name
r['devices']={p:Path(p).exists() for p in q['devices']}
f=os.open('/dev/kvm',os.O_RDONLY|os.O_CLOEXEC)
try:r['rme_capability']=fcntl.ioctl(f,0xae03,300)
finally:os.close(f)
try:
 with open(q['rootfs'],'rb') as f:r['rootfs_sha256']=hashlib.file_digest(f,'sha256').hexdigest()
 r['rootfs_size_bytes']=Path(q['rootfs']).stat().st_size
except OSError as e:r['rootfs_error']=str(e)
try:
 command=['debugfs','-R','cat '+q['kernel_path'],q['kernel_partition']]
 with subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
  r['host_image_sha256']=hashlib.file_digest(p.stdout,'sha256').hexdigest()
  error=p.stderr.read().decode(errors='replace');r['kernel_reader_rc']=p.wait()
  if r['kernel_reader_rc']:r['kernel_reader_error']=error
except OSError as e:r['kernel_reader_error']=str(e)
r['firmware_sha256']={}
for name,x in q['firmware'].items():
 try:
  with open(x['device'],'rb') as f:f.seek(x['offset']);data=f.read(x['size'])
  if len(data)!=x['size']:raise OSError('short read')
  r['firmware_sha256'][name]=hashlib.sha256(data).hexdigest()
 except OSError as e:r['firmware_sha256'][name]={'error':str(e)}
print(json.dumps(r))
'''
    config = runpy.run_path(str(ROOT/'scripts/maintenance/lab-resources.py'))
    ssh, env = config['ssh']('rk')
    fallback=Path('/home/mzh/.codex/skills/.private/gpu-lab-maintenance/ssh-password')
    if ssh[0]=='ssh' and ssh[-1]=='root@192.168.31.18' and fallback.is_file():
        # AGENTS.md fallback applies only to this documented lab account.
        ssh=['sshpass','-f',str(fallback),*ssh]
    command = shlex.join(['python3', '-c', program, json.dumps(request)])
    response = subprocess.run(ssh+[command],env=env,capture_output=True,text=True,timeout=600)
    if response.returncode:
        raise RuntimeError(f'read-only board probe rc={response.returncode}: {response.stderr.strip()}')
    actual = json.loads(response.stdout)
    mismatches = []
    def check(layer, expected, observed, authority):
        if expected != observed:
            mismatches.append(dict(layer=layer, expected=expected, actual=observed,authority_source=authority))
    check('host.release', image['release'], actual['release'],image['image']['path'])
    check('host.proc_version', image['proc_version'], actual['proc_version'],image['image']['path'])
    check('host.Image.sha256',image['image']['sha256'],actual.get('host_image_sha256'),image['image']['path'])
    mode = re.search(r'(?:^|\s)kvm_arm.mode=(\S+)',actual['cmdline'])
    check('host.kvm_arm.mode',stack['kvm_arm_mode'],mode[1] if mode else None,'Host boot configuration; this checker never changes it')
    check('host.rme_capability',stack['rme_capability'],actual['rme_capability'],image['image']['path'])
    check('host.gpu_driver',stack['gpu_driver'],actual['gpu_driver'],image['image']['path'])
    for device,exists in actual['devices'].items():
        check('device:'+device,True,exists,image['image']['path'])
    check('rootfs.sha256',rootfs['sha256'],actual.get('rootfs_sha256',actual.get('rootfs_error')),rootfs['authority_source'])
    check('rootfs.size_bytes',rootfs['size_bytes'],actual.get('rootfs_size_bytes'),rootfs['authority_source'])
    for name,observed in actual['firmware_sha256'].items():
        file=stack['firmware'][name]
        check('SD2.firmware:'+name,file['sha256'],observed,file['path'])
    return dict(operation='READ_ONLY_SSH_NO_LOCK_NO_WRITES',actual=actual,mismatches=mismatches)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry',type=Path,default=ROOT/'baselines/artifact-registry.json')
    parser.add_argument('--stack')
    parser.add_argument('--workload')
    parser.add_argument('--bundle')
    parser.add_argument('--check-board',action='store_true')
    parser.add_argument('--board-image-path', help='Exact selected Image path inside the SD kernel partition; expected SHA-256 is unchanged')
    parser.add_argument('--validate-all',action='store_true',help='Offline: validate all artifacts and workload bindings')
    args=parser.parse_args()
    try:
        registry=json.loads(args.registry.read_text())
        if registry['schema_version'] != 1:
            raise ValueError('unsupported registry schema')
        if args.validate_all:
            if args.check_board:parser.error('--validate-all is offline only')
            checked,failures=validate_local(registry)
            count=0
            for workload,bindings in registry['workload_bindings'].items():
                for binding in bindings:
                    resolve(registry,binding['stack_id'],workload,binding['bundle_id']);count+=1
            output=dict(status='PASS' if not failures else 'FAIL',scope='OFFLINE_NOT_HARDWARE',
                        checked_artifacts=len(checked),checked_bindings=count,mismatches=failures)
        else:
            if not args.stack or not args.workload:parser.error('--stack and --workload are required')
            result=resolve(registry,args.stack,args.workload,args.bundle)
            if args.board_image_path:
                from pathlib import PurePosixPath
                selected=PurePosixPath(args.board_image_path)
                if not args.check_board or not selected.is_absolute() or '..' in selected.parts or selected.parts[:2]!=('/','boot'):
                    parser.error('--board-image-path requires --check-board and an absolute /boot/ Image path without ..')
                result['stack']['host']['board_image_path']=str(selected)
            checked,failures=validate_local(result)
            output=dict(status='PASS' if not failures else 'FAIL',scope='OFFLINE_NOT_HARDWARE',
                        checked_artifacts=len(checked),resolved=result,mismatches=failures)
            if args.check_board and not failures:
                output['board']=inspect_board(result)
                output['mismatches']+=output['board']['mismatches']
                output['status']='FAIL' if output['mismatches'] else 'PASS'
                output['scope']='READ_ONLY_BOARD_PREFLIGHT_NOT_A_GPU_TEST'
        print(json.dumps(output,indent=2,ensure_ascii=False))
        return 0 if output['status']=='PASS' else 1
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as error:
        print(json.dumps(dict(status='FAIL',error=str(error),deployment_performed=False),ensure_ascii=False,indent=2))
        return 1


if __name__=='__main__':
    sys.exit(main())
