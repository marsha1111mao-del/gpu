"""Board side: one static assignment, one VM, zero device handoffs."""
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from metrics import parse_case
from remote_common import Consoles, Platform


def save(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2)+'\n')
    tmp.replace(path)


def pin(process):
    rows = {}
    for thread in Path(f'/proc/{process.pid}/task').iterdir():
        name = (thread/'comm').read_text().strip()
        number = re.fullmatch(r'fc_vcpu (\d+)', name)
        cpu = 2 + int(number[1]) if number else 0
        os.sched_setaffinity(int(thread.name), {cpu})
        rows[thread.name] = dict(name=name, cpus=sorted(os.sched_getaffinity(int(thread.name))))
    if sorted(row['cpus'] for row in rows.values() if row['name'].startswith('fc_vcpu')) != [[2], [3]]:
        raise RuntimeError(f'Expected exactly two pinned vCPUs: {rows}')
    return rows


def main(folder):
    settings = json.loads((folder/'settings.json').read_text())
    driver = Path('/sys/bus/platform/devices/fb000000.gpu/driver')
    if 'kvm_arm.mode=protected' not in Path('/proc/cmdline').read_text().split() or driver.resolve().name != 'pmthor':
        raise RuntimeError('Static assignment requires protected KVM and pmthor')
    with open('/dev/kvm', 'rb') as kvm:
        if fcntl.ioctl(kvm, 0xae03, 300) != 1:
            raise RuntimeError('Realm KVM capability unavailable')
    config = {
        'boot-source': {'kernel_image_path': str(folder/'Image'), 'initrd_path': str(folder/'initrd.cpio'),
                        'boot_args': 'console=ttyS0 rdinit=/init panic=-1 loglevel=7 cma=28M swiotlb=8192 panthor.rmm_service=0'},
        'machine-config': {'vcpu_count': 2, 'mem_size_mib': settings['memory_mib'], 'gpu_passthrough': True,
                           'realm_config': {'hash_algorithm': 'SHA256',
                                            'personalization_value': base64.b64encode(os.urandom(64)).decode()}},
        'drives': [dict(drive_id=role, path_on_host=path, is_root_device=False, is_read_only=True)
                   for role, path in settings['rootfs'].items()],
    }
    save(folder/'vm-0.json', config)
    command = ['taskset', '-c', '0,2,3', str(folder/'firecracker'), '--no-api', '--no-seccomp',
               '--config-file', str(folder/'vm-0.json')]
    environment = {key: value for key, value in os.environ.items() if not key.startswith('FC_GPU_')}
    environment['FC_ALLOW_TRUSTED_GPU_REALM'] = '1'
    platform = Platform(folder)
    consoles = Consoles(folder)
    result = dict(settings=settings, command=command, binding='startup-to-exit', cases=[], status='RUNNING')

    def stop(signum, _frame):
        raise InterruptedError(f'signal {signum}')

    signal.signal(signal.SIGTERM, stop)
    try:
        platform.prepare(600000000)
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env=environment, start_new_session=True)
        consoles.add(0, process)
        consoles.receive(0, b'SR_READY_FOR_CASES', timeout=120)
        consoles.receive(0, b'\n', timeout=10)
        result['affinity'] = pin(process)
        platform.monitor(consoles)
        for names in settings['cases']:
            row = dict(workloads=names, command='run ' + ' '.join(names), status='RUNNING')
            result['cases'].append(row)
            save(folder/'result.json', result)
            start = time.monotonic_ns()
            consoles.send(0, row['command'])
            data = consoles.receive(0, b'SR_CASE_EXIT=', timeout=3600).decode(errors='replace')
            row['serial_wall_ns'] = time.monotonic_ns()-start
            row['guest_exit'] = int(consoles.receive(0, b'\n', timeout=10).strip())
            if row['guest_exit'] != 0:
                raise RuntimeError(f'Guest case failed: {names}')
            row.update(parse_case(data, names), status='PASS')
            save(folder/'result.json', result)
        consoles.send(0, 'halt')
        consoles.receive(0, b'SR_GPU_UNLOADED', timeout=45)
        result['vm_exits'] = consoles.finish()
        log = (folder/'vm-0.log').read_text(errors='replace')
        if 'Realm exclusive BO uses non-cacheable CPU aliases' not in log:
            raise RuntimeError('Guest did not confirm the static WC mapping mode')
        if re.search(r'BUG:|Oops:|WARNING: CPU:|Kernel panic|translation fault|Out of memory|GPU.*fault', log):
            raise RuntimeError('Guest kernel health check failed')
        result['status'] = 'PASS'
    except Exception as error:
        result.update(status='FAIL', error=str(error))
        for row in result['cases']:
            if row['status'] == 'RUNNING':
                row['status'] = 'FAIL'
    finally:
        try:
            consoles.cleanup()
        finally:
            try:
                result['restore'] = platform.restore()
                if driver.resolve().name != 'pmthor':
                    raise RuntimeError('pmthor was not restored')
            except Exception as error:
                result.update(status='FAIL_RESTORATION', restore_error=str(error))
            save(folder/'result.json', result)
    print(result['status'])
    return int(result['status'] != 'PASS')


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])))
