#!/usr/bin/env python3
"""Stage and run one resident GPU Realm under the lab lease."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys

from prepare import HERE, ROOT, OUT, checked, record
from models import MODEL_BUNDLE, MODEL_COUNTS
from burst import BUNDLE as BURST_BUNDLE, COUNTS as BURST_COUNTS

STACK = 'single-realm-passthrough'
RETAINED = HERE.parent/'retained-text/build/gpu-comprehensive-20261114'
RESOLVER = ROOT/'scripts/check/resolve-test-artifacts.py'
GRAPHICS = {'G01-qual', 'G01-720', 'G01-1080'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bundle', type=Path)
    p.add_argument('--case', action='append', required=True, help='One workload, or two separated by +')
    p.add_argument('--memory-mib', type=int, choices=(1152, 1536))
    a = p.parse_args()
    cases = [case.split('+') for case in a.case]
    if any(not 1 <= len(names) <= 2 or set(names)-(GRAPHICS | MODEL_COUNTS.keys() | BURST_COUNTS.keys()) for names in cases):
        p.error('requires one or two recognized jobs in each case')
    workloads = {name for names in cases for name in names}
    model_workloads = workloads & MODEL_COUNTS.keys()
    burst_workloads = workloads & BURST_COUNTS.keys()
    if burst_workloads and model_workloads:
        p.error('B01 and model cases use separate bundles')
    bundle_id = MODEL_BUNDLE if model_workloads else BURST_BUNDLE if burst_workloads else 'graphics-v1'
    memory = a.memory_mib or (1536 if workloads & {'C03', 'C04', 'D01', 'D01-qual'} else 1152)
    run_id = os.environ['RUN_ID']
    out = ROOT/'build/lab-runs'/run_id
    if not run_id.startswith('single-realm-') or json.loads((out/'result.json').read_text())['status'] != 'RUNNING':
        raise RuntimeError('Use lab-run.py with a unique single-realm-* run-id')
    manifest = json.loads(((a.bundle or OUT/bundle_id)/'manifest.json').read_text())
    inputs = {name: ROOT / row['path'] for name, row in manifest['artifacts'].items()}
    rootfs = {}
    graphics_checks = (workloads & GRAPHICS) or {'G01-qual'}
    for workload in (*sorted(graphics_checks), *sorted(model_workloads | burst_workloads)):
        probe = subprocess.run([sys.executable, str(RESOLVER), '--stack', STACK, '--workload', workload,
                                '--check-board'], capture_output=True, text=True)
        (out/f'preflight-{workload}.json').write_text(probe.stdout)
        probe.check_returncode()
        resolved = json.loads(probe.stdout)['resolved']
        bundle = resolved['bundle']
        if resolved['binding']['bundle_id'] == bundle_id and bundle['artifacts'] != manifest['artifacts']:
            raise ValueError('Bundle is not the registered one')
        if resolved['binding']['bundle_id'] != bundle_id and any(
                bundle['artifacts'][name]['sha256'] != manifest['artifacts'][name]['sha256']
                for name in ('Image', 'firecracker')):
            raise ValueError('Mixed run does not match the registered graphics boot stack')
        role = 'trained' if workload in MODEL_COUNTS else 'graphics'
        path = resolved['rootfs']['board_path']
        if rootfs.setdefault(role, path) != path:
            raise ValueError(f'more than one {role} rootfs for the same Realm')
    files = dict(inputs, **{'remote.py': HERE/'remote.py', 'metrics.py': HERE/'metrics.py',
                           'models.py': HERE/'models.py', 'burst.py': HERE/'burst.py',
                           'remote_common.py': RETAINED/'remote-common-r2.py',
                           'kernel_log_window.py': RETAINED/'kernel_log_window.py'})
    settings = dict(run_id=run_id, cases=cases, memory_mib=memory, rootfs=rootfs)
    (out/'settings.json').write_text(json.dumps(settings, indent=2)+'\n')
    files['settings.json'] = out/'settings.json'
    hashes = {name: record(path) for name, path in files.items()}
    for name, row in manifest['artifacts'].items():
        checked(inputs[name], row['sha256'])
    ssh, env = runpy.run_path(str(ROOT/'scripts/maintenance/lab-resources.py'))['ssh']('rk')
    fetch = runpy.run_path(str(RETAINED/'verified_artifact_transfer.py'))['fetch']
    folder = '/root/gpu-comprehensive/' + run_id
    q = shlex.quote
    remote = lambda command, **kwargs: subprocess.run(ssh+[command], env=env, timeout=120, **kwargs)
    result = dict(status='STAGING', inputs=hashes, transfers=[])
    owned = False
    try:
        budget = sum(row['size_bytes'] for row in hashes.values()) + 256*1024**2
        free = remote("stat -f -c '%a %S %d' /root/gpu-comprehensive", check=True, capture_output=True, text=True)
        blocks, block_size, inodes = map(int, free.stdout.split())
        if blocks*block_size-budget < 4*1024**3 or inodes-len(files) < 10000:
            raise RuntimeError('Insufficient board headroom after staging')
        remote('mkdir -m 700 -- '+q(folder), check=True)
        owned = True
        for name, path in files.items():
            dest = q(folder+'/'+name)
            with path.open('rb') as data:
                remote('tee -- '+dest, stdin=data, stdout=subprocess.DEVNULL, check=True)
            downloaded = remote('sha256sum -- '+dest, check=True, capture_output=True, text=True)
            if downloaded.stdout.split()[0] != hashes[name]['sha256']:
                raise ValueError('Remote staged digest mismatch: '+name)
        remote('chmod 700 -- '+q(folder+'/firecracker'), check=True)
        limit = 180 + 3600*len(cases)
        command = shlex.join(['timeout', '-k', '60', str(limit), 'python3', '-B', '-u', folder+'/remote.py', folder])
        result.update(status='RUNNING', command=command)
        (out/'controller.json').write_text(json.dumps(result, indent=2)+'\n')
        with (out/'board-command.log').open('wb') as log:
            exit_code = subprocess.run(ssh+[command], env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, timeout=limit+90).returncode
        result['returncode'] = exit_code
        evidence = ('result.json', 'vm-0.json', 'vm-0.log', 'telemetry.jsonl', 'kernel-window.json',
                    'platform-before.json', 'host-before.log', 'host-after.log')
        for name in evidence:
            source = folder+'/'+name
            if remote('test -f '+q(source)).returncode == 0:
                fetch(ssh, env, source, out/('board-'+name), 3, result['transfers'])
        if not (out/'board-result.json').exists():
            raise RuntimeError('Board runner produced no result')
        if exit_code or json.loads((out/'board-result.json').read_text())['status'] != 'PASS':
            raise RuntimeError('Board run failed; see collected evidence')
        result['status'] = 'PASS'
    except BaseException as error:
        result.update(status='FAIL', error=str(error))
        raise
    finally:
        try:
            if owned:
                # The synchronous board command has exited before normal cleanup.
                # Never erase evidence that was not collected, or a live run's files.
                verified = [row['remote'] for row in result['transfers'] if row.get('status') == 'VERIFIED_AND_PROMOTED']
                if 'returncode' in result and folder+'/result.json' in verified:
                    names = [folder+'/'+name for name in files]
                    names += verified
                    remote(shlex.join(['rm', '--', *names]), check=True)
                    remote('rmdir -- '+q(folder), check=True)
                    result['cleanup'] = 'PASS'
                else:
                    result['cleanup'] = 'RETAINED_FOR_AUDIT'
        finally:
            (out/'controller.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
