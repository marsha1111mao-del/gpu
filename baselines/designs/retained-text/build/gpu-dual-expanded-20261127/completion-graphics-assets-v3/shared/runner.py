#!/usr/bin/env python3
"""Real three-Realm endpoint/event test. Run on idle RK under the lab lease."""
import argparse
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import selectors
import subprocess
import threading
import time

"""Demultiplex complete timestamped printk records from native control input.

This changes only the parser's copy. Consoles keeps every original byte in the
raw VM log. A printk can interrupt a UART control write even within a number.
Removing the entire recognized record joins the original interrupted frame;
incomplete or non-timestamped text is never guessed away.
"""
import re

PRINTK = re.compile(rb'\[\s*\d+\.\d+\] [^\r\n]*\r?\n')


def control_bytes(raw):
    return PRINTK.sub(b'', raw)


PERFORMANCE_PROFILES = ('glmark-720', 'glmark-1080')
ML_PROFILES = ('ncnn-dual-W3-GATE720', 'ncnn-dual-W3-G02-qual', 'ncnn-dual-W3-G02-formal', 'ncnn-dual-W3-G03-qual', 'ncnn-dual-W3-G03-formal', 'ncnn-dual-W3-G04-qual', 'ncnn-dual-W3-G04-formal') + ('ncnn-dual-G720','ncnn-dual-G1080','ncnn-dual-GSHORT','ncnn-dual-C01-qual','ncnn-dual-C01-formal','ncnn-exp-mobilenetv2-i80-t1','ncnn-exp-mobilenetv2-i200-t1','ncnn-exp-resnet50-t1','ncnn-exp-resnet50-t2','ncnn-exp-mobilenetv2-t1','ncnn-exp-mobilenetv2-t2','ml-exp-gemm64-b1','ml-exp-gemm128-b1','ml-exp-gemm256-b1','ml-exp-gemm512-b1','ml-exp-conv32c4-b1','ml-exp-conv64c8-b1','ml-exp-conv128c8-b1','ml-exp-depthwise64c8-b1','ml-exp-softmax256x256-b1','ml-exp-copy256-b1','ml-exp-copy1280-b1','ml-exp-copy1920-b1','ml-exp-gemm128-b4','ml-exp-gemm128-b16','ml-exp-conv64c8-b4','ml-exp-conv64c8-b16','ml-exp-copy256-b4','ml-exp-copy256-b16', 'ml-all', 'ml-portable-gemm', 'ml-portable-conv', 'attention-320', 'ncnn-mobilenet_v2',
               'ncnn-mobilenet_v3', 'ncnn-resnet50', 'ncnn-trained-resnet50', 'ncnn-trained-mobilenetv2', 'ml-gemm', 'ml-conv',
               'ml-depthwise', 'ml-reduction', 'ml-softmax', 'ml-attention')

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--run-id', required=True)
p.add_argument('--memory-pages', type=int, default=0)
p.add_argument('--profiles', nargs='+', choices=tuple(dict.fromkeys(PERFORMANCE_PROFILES + ML_PROFILES)), help='Explicit subset of --suite; omitted cases are not tested')
p.add_argument('--trusted-events', action='store_true', help='Require RMM-owned actual virtual IRQ delivery and negative/coalescing checks')
p.add_argument('--transport', action='store_true', help='Bind the RMM pool to real kernel control queues')
p.add_argument('--parallel-boot', action='store_true', help='Exercise concurrent Host Realm population')
p.add_argument('--gpu-flow', action='store_true', help='Assign GPU to provider and exercise Client DRM over the RMM pool')
p.add_argument('--session-quota', type=int, default=0, help='Check the actual per-Client DRM session limit before the workload')
p.add_argument('--security-selftests', action='store_true', help='Run Client-owned RMM group/observation boundary checks before the workload')
p.add_argument('--glmark-rootfs', type=Path, help='Read-only prepared Panfrost rootfs for the complete glmark suite')
p.add_argument('--compute-rootfs', type=Path, help='Read-only rootfs for concurrent actual compute in two Clients')
p.add_argument('--clients', type=int, choices=(1, 2, 3, 4), default=1)
p.add_argument('--pin-cpus', action='store_true', help='Explicit RK CPU 0 Proxy / CPU 1 active Client placement')
p.add_argument('--performance', action='store_true', help='600 MHz OPP, separate CPUs, concurrent RPC and bounded Client reply polling')
p.add_argument('--notify-trace', action='store_true', help='Record bounded RMM/notification/receive physical-counter samples')
p.add_argument('--benchmark-only', action='store_true', help='Two Realms and full glmark; defer the broader lifecycle/API suite')
p.add_argument('--suite', action='store_true', help='Run selected full glmark or ML/NCNN profiles')
p.add_argument('--rpc-stats', action='store_true', help='Report current Client/Proxy RPC transport timing (adds overhead)')
p.add_argument('--client-cpu-layout', choices=('shared', 'round-robin'), default='shared')
p.add_argument('--cpu-frequency-khz', type=int, help='Lock Host CPU policy0 for a controlled performance comparison')
p.add_argument('--experiment-mixed', action='store_true')
p.add_argument('--experiment-gpu-hz', type=int, choices=(300000000,600000000), default=600000000)
p.add_argument('--experiment-memory-mib', type=int, choices=(320,476,576,768,1024), default=476)
p.add_argument('--root', type=Path, default=Path('/root/GPU-SFTP'))
a = p.parse_args()
# Versioned together with the only supported private Client/Proxy protocol.
SHARED_GPU_ABI = 6
if a.profiles and not a.suite:
    p.error('--profiles requires --suite')
if not a.run_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in a.run_id):
    p.error('invalid run-id')
bins = a.root/'firecracker-bins'
out = a.root/'log/realm-xshm'/a.run_id
if not 0 <= a.memory_pages <= 65536:
    p.error('memory-pages exceeds the bounded control/transport pool')
if a.transport and a.memory_pages < 256:
    p.error('--transport requires at least 256 memory pages')
if a.gpu_flow and (not a.transport or not a.trusted_events or a.memory_pages < 1025):
    p.error('--gpu-flow requires --transport --trusted-events and at least 1025 control pages')
if not 0 <= a.session_quota <= 64 or (a.session_quota and not a.gpu_flow):
    p.error('--session-quota requires GPU flow and a limit between 1 and 64')
if a.security_selftests and not a.gpu_flow:
    p.error('--security-selftests requires GPU flow')
if a.glmark_rootfs and not a.gpu_flow:
    p.error('--glmark-rootfs requires --gpu-flow')
if a.compute_rootfs and (not a.gpu_flow or a.clients != 2):
    p.error('--compute-rootfs requires --gpu-flow --clients 2')
if a.glmark_rootfs and a.compute_rootfs:
    p.error('select only one workload rootfs')
if a.clients > 1 and (not a.gpu_flow or (not a.benchmark_only and a.clients != 2)):
    p.error('multiple Clients require GPU flow and either benchmark-only or the two-Client compute suite')
if a.suite and not a.benchmark_only:
    p.error('--suite requires --benchmark-only')
if a.benchmark_only and not a.glmark_rootfs:
    p.error('--benchmark-only requires --glmark-rootfs')
if a.performance and not a.gpu_flow:
    p.error('--performance requires --gpu-flow')
if a.suite and (not a.profiles or not (
        a.profiles in (['glmark-720'], ['glmark-1080']) or
        all(profile in ML_PROFILES for profile in a.profiles))):
    p.error('GPU suite requires one full glmark profile or explicit ML profiles')
if a.benchmark_only and a.clients > 1 and not a.suite:
    p.error('concurrent benchmarks require an explicit suite')
if a.client_cpu_layout != 'shared' and not (
        a.performance and a.benchmark_only and a.suite and a.profiles and
        (a.profiles in (['glmark-720'], ['glmark-1080']) or
         all(profile in ML_PROFILES for profile in a.profiles))):
    p.error('controlled CPU placement requires a private GPU performance suite')
if a.cpu_frequency_khz is not None and not (
        a.cpu_frequency_khz > 0 and a.performance and a.benchmark_only and
        (a.profiles in (['glmark-720'], ['glmark-1080']) or all(x.startswith(('ml-exp-','ncnn-exp-','ncnn-dual-')) for x in (a.profiles or [])))):
    p.error('controlled CPU frequency requires a full glmark performance run')
vm_count = a.clients + 1 if a.benchmark_only else 3
workload_rootfs = a.glmark_rootfs or a.compute_rootfs
out.mkdir(parents=True, exist_ok=False)
processes, files, buffers, commands, grants, bindings = [], [], {}, [], [], []
sel = selectors.DefaultSelector()
result = {'run_id': a.run_id, 'status': 'RUNNING', 'commands': commands,
          'memory_pages': a.memory_pages, 'transport': a.transport,
          'trusted_events': a.trusted_events,
          'parallel_boot': a.parallel_boot, 'gpu_flow': a.gpu_flow,
          'clients': a.clients, 'pin_cpus': a.pin_cpus,
          'performance': a.performance, 'benchmark_only': a.benchmark_only,
          'compute_rootfs': str(a.compute_rootfs) if a.compute_rootfs else None,
          'glmark_rootfs': str(a.glmark_rootfs) if a.glmark_rootfs else None,
          'rpc_stats': a.rpc_stats,
          'notify_trace': a.notify_trace,
          'suite': a.suite, 'shared_gpu_abi': SHARED_GPU_ABI,
          'profiles': a.profiles}
result['client_cpu_layout'] = a.client_cpu_layout
result['cpu_frequency_khz'] = a.cpu_frequency_khz
result['private_gpu'] = {'enabled': a.gpu_flow, 'bootstrap': 'NOT_RUN',
                         'drm_probes': {}, 'shared_data_fallback': False,
                         'gpu_completion_eventfd': 'NOT_RUN',
                         'isolation_attacks': 'NOT_RUN', 'dynamic_tiler_growth': 'NOT_VERIFIED'}
result['inputs'] = {}
inputs = [Path(__file__), bins/'bin/firecracker',
          bins/'kernels/realm-xshm/Image', bins/'kernels/realm-xshm/initrd.cpio']
if a.gpu_flow:
    inputs.append(bins/'kernels/realm-xshm/proxy/Image')
if workload_rootfs:
    inputs.append(workload_rootfs)
for path in inputs:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    result['inputs'][str(path)] = digest.hexdigest()
(out/'runner.py').write_bytes(Path(__file__).read_bytes())
command_log = (out/'commands.jsonl').open('w')
host_restore = {}
benchmark_events = {}
monitor_stop = threading.Event()
monitor_thread = None


def slow_hint_witness(text):
    """Validate every closed DRM file from one fresh kernel-log snapshot."""
    pairs = []
    pending = None
    for line in text.splitlines():
        if 'panthor-client: PRIVATE_SLOW_HINT ' in line:
            match = re.fullmatch(r'.*panthor-client: PRIVATE_SLOW_HINT enabled=1 watches=(\d+) early=(\d+) ns=(\d+)', line)
            assert match and pending is None, 'Malformed/interleaved slow-hint record'
            pending = list(map(int, match.groups()))
        elif 'panthor-client: PRIVATE_LIVE_DISPATCH ' in line:
            match = re.fullmatch(r'.*panthor-client: PRIVATE_LIVE_DISPATCH enabled=1 accepted=(\d+) misses=(\d+)', line)
            assert match and pending is not None, 'Unpaired task-credit record'
            watches, early, wall_ns = pending
            accepted, misses = map(int, match.groups())
            assert 0 <= early <= watches <= accepted + misses, 'Per-file hint credit exceeds task count'
            assert (wall_ns > 0) == (watches > 0), 'Inconsistent slow-hint duration'
            if watches or accepted or misses:
                pairs.append({'watches': watches, 'early': early, 'wall_ns': wall_ns,
                              'tasks': accepted + misses})
            pending = None
    assert pending is None and pairs, 'Incomplete/inactive slow-hint records'
    totals = {key: sum(row[key] for row in pairs) for key in ['watches', 'early', 'wall_ns']}
    assert 0 < totals['early'] <= totals['watches'] and totals['wall_ns'] > 0, 'Slow hint path inactive'
    return dict(totals, files=pairs, observation='One kernel snapshot; each DRM file credit checked separately')


def observer_witness(text, allow_fallback=False):
    rows = []
    pending = None
    for line in text.splitlines():
        if 'panthor-client: PRIVATE_OBSERVER ' in line:
            match = re.fullmatch(r'.*panthor-client: PRIVATE_OBSERVER enabled=([01]) waits=(\d+) errors=(\d+) ns=(\d+)', line)
            assert match and pending is None, 'Malformed/interleaved S3 observer activation record'
            pending = list(map(int, match.groups()))
        elif 'panthor-client: PRIVATE_LIVE_DISPATCH ' in line:
            match = re.fullmatch(r'.*panthor-client: PRIVATE_LIVE_DISPATCH enabled=1 accepted=(\d+) misses=(\d+)', line)
            assert match and pending is not None, 'Unpaired S3 task-credit record'
            enabled, waits, errors, wall = pending
            accepted, misses = map(int, match.groups())
            assert errors <= waits <= accepted + misses and (wall > 0) == (waits > 0)
            if waits:
                assert enabled == 1
                rows.append({'waits': waits, 'errors': errors, 'ns': wall, 'tasks': accepted + misses})
            pending = None
    assert pending is None and rows and sum(row['waits'] for row in rows) > 1000, 'S3 observer path not exercised'
    fallback_errors = sum(row['errors'] for row in rows)
    if not allow_fallback:
        assert fallback_errors == 0, 'S3 observer requests failed'
    return {'activation_witness': 'PASS', 'files': rows, 'not_completion_evidence': True,
            'advisory_fallback_errors': fallback_errors, 'fallback_allowed': allow_fallback,
            'fallback_contract': 'Original Client FINISH still required after any hint result or error'}


S8_LOCAL_MODE = 1

def local_irq_work_witness(text):
    files = []
    for line in text.splitlines():
        if 'panthor-client: LOCAL_IRQ_WORK ' not in line:
            continue
        match = re.fullmatch(r'.*panthor-client: LOCAL_IRQ_WORK enabled=([01]) signals=(\d+) scopes=(\d+) queued=(\d+) drained=(\d+) spilled=(\d+) coalesced=(\d+) native_calls=(\d+) native_samples=(\d+) native_ns=(\d+)', line)
        assert match, 'Malformed local IRQ-work report'
        row = dict(zip(['enabled','signals','scopes','queued','drained','spilled','coalesced','native_calls','native_samples','native_ns'], map(int, match.groups())))
        assert row['enabled'] == S8_LOCAL_MODE, 'S8 boot mode was not applied'
        assert row['scopes'] <= row['signals'] and row['queued'] == row['drained'] + row['spilled']
        assert row['drained'] <= 64 * row['scopes'] and row['native_samples'] <= row['native_calls']
        if not row['native_samples']:
            assert not row['native_ns']
        if not S8_LOCAL_MODE:
            assert not any(row[key] for key in ['queued','drained','spilled','coalesced'])
        if row['signals']:
            files.append(row)
    assert sum(row['signals'] for row in files) > 1000, 'S8 signal scope was not exercised'
    if S8_LOCAL_MODE:
        assert sum(row['queued'] for row in files) > 1000 and sum(row['drained'] for row in files) > 1000, 'Local batch not exercised'
    else:
        assert sum(row['native_calls'] for row in files) > 1000 and sum(row['native_samples'] for row in files) > 100, 'Shared control did not exercise original IRQ queue'
    return {'activation_witness': 'PASS', 'mode': S8_LOCAL_MODE, 'files': files, 'not_completion_evidence': True}


def monitor_resources():
    with (out/'runtime-samples.jsonl').open('w') as stream:
        while not monitor_stop.is_set():
            sample = {'monotonic_ns': time.monotonic_ns()}
            sample['gpu_selected_hz'] = Path('/sys/class/devfreq/fb000000.gpu/cur_freq').read_text().strip()
            sample['gpu_actual_hz'] = Path('/sys/kernel/debug/clk/clk_gpu/clk_rate').read_text().strip()
            sample['temperatures'] = {p.parent.name: p.read_text().strip() for p in Path('/sys/class/thermal').glob('thermal_zone*/temp')}
            stream.write(json.dumps(sample)+'\n')
            stream.flush()
            monitor_stop.wait(1)


def realm_memory(vm):
    if a.gpu_flow and vm and any(x.startswith('ml-exp-') for x in (a.profiles or [])):
        return a.experiment_memory_mib, 28
    if a.gpu_flow and vm and any(x.startswith(('ncnn-trained-','ncnn-exp-','ncnn-dual-')) for x in (a.profiles or [])):
        return a.experiment_memory_mib, 28
    if a.gpu_flow:
        # Only RPC/control pools use CMA. Private BOs and the donated arena
        # use ordinary alloc_page backing, so shared-mode CMA sizing cannot
        # be used as their memory budget. These are admission estimates, not
        # runtime reservations or guarantees that a workload fits.
        if vm > a.clients:
            return 256, 16  # Unbound outsider in the three-Realm suite.
        control_mib = (a.memory_pages + 255) // 256
        cma_mib = control_mib * (a.clients if vm == 0 else 1) + 16
        # CMA uses 4 MiB allocation alignment on this 4 KiB-page kernel.
        # Round up without borrowing from the ordinary/private data budget.
        cma_mib = (cma_mib + 3) & ~3
        ordinary_mib = (208 + 32 * a.clients if vm == 0 else
                        192 + (384 if 'ncnn-resnet50' in (a.profiles or []) else 256))
        # Firecracker's Realm FDT requires a 2 MiB-aligned memory size.
        return (cma_mib + ordinary_mib + 1) & ~1, cma_mib
    return 512, None



def isolate_vmm_io(vm):
    process = processes[vm]
    threads = []
    vcpus = []
    for task in sorted(Path(f'/proc/{process.pid}/task').iterdir()):
        name = (task/'comm').read_text().strip()
        tid = int(task.name)
        if name.startswith('fc_vcpu'):
            vcpus.append(tid)
        else:
            os.sched_setaffinity(tid, {0})
        threads.append({'tid': tid, 'name': name, 'cpus': sorted(os.sched_getaffinity(tid))})
    assert len(vcpus) == 1, threads
    result.setdefault('thread_affinity', {})[str(vm)] = threads
    save()


def save():
    (out/'summary.json').write_text(json.dumps(result, indent=2)+'\n')




def host_snapshot():
    gpu = Path('/sys/class/devfreq/fb000000.gpu')
    return {'online': Path('/sys/devices/system/cpu/online').read_text().strip(),
            'governor': (gpu/'governor').read_text().strip(),
            'selected_hz': int((gpu/'cur_freq').read_text()),
            'actual_hz': int(Path('/sys/kernel/debug/clk/clk_gpu/clk_rate').read_text())}


def prepare_performance():
    gpu = Path('/sys/class/devfreq/fb000000.gpu')
    assert Path('/sys/bus/platform/devices/fb000000.gpu/driver').resolve().name == 'pmthor'
    assert str(a.experiment_gpu_hz) in (gpu/'available_frequencies').read_text().split()
    host_restore['before'] = host_snapshot()
    host_restore['cpus'] = {}
    # Record restoration data before the first mutation, including partial setup.
    for cpu in (2, 3):
        path = Path(f'/sys/devices/system/cpu/cpu{cpu}/online')
        host_restore['cpus'][str(path)] = path.read_text().strip()
        path.write_text('1')
    if a.cpu_frequency_khz:
        policy = Path('/sys/devices/system/cpu/cpufreq/policy0')
        assert str(a.cpu_frequency_khz) in (policy/'scaling_available_frequencies').read_text().split()
        host_restore['cpu_policy'] = {name: (policy/name).read_text().strip() for name in
            ('scaling_governor', 'scaling_min_freq', 'scaling_max_freq')}
        (policy/'scaling_max_freq').write_text(str(a.cpu_frequency_khz))
        (policy/'scaling_min_freq').write_text(str(a.cpu_frequency_khz))
        (policy/'scaling_governor').write_text('performance')
    request = (gpu/'userspace/set_freq').read_text().strip()
    host_restore['request'] = request if request.isdigit() else str(host_restore['before']['selected_hz'])
    (gpu/'governor').write_text('userspace')
    (gpu/'userspace/set_freq').write_text(str(a.experiment_gpu_hz))
    result['host_performance'] = {'before': host_restore['before'], 'selected': host_snapshot()}
    assert result['host_performance']['selected']['selected_hz'] == a.experiment_gpu_hz, 'GPU OPP constrained'
    save()


def restore_performance():
    gpu = Path('/sys/class/devfreq/fb000000.gpu')
    if 'request' in host_restore:
        (gpu/'governor').write_text('userspace')
        (gpu/'userspace/set_freq').write_text(host_restore['request'])
        (gpu/'governor').write_text(host_restore['before']['governor'])
    if 'cpu_policy' in host_restore:
        policy = Path('/sys/devices/system/cpu/cpufreq/policy0')
        for name in ('scaling_min_freq', 'scaling_max_freq', 'scaling_governor'):
            (policy/name).write_text(host_restore['cpu_policy'][name])
        assert all((policy/name).read_text().strip() == value
                   for name, value in host_restore['cpu_policy'].items())
    for name, value in host_restore.get('cpus', {}).items():
        Path(name).write_text(value)
    if host_restore:
        result.setdefault('host_performance', {})['restored'] = host_snapshot()
        assert result['host_performance']['restored']['online'] == host_restore['before']['online']
        assert result['host_performance']['restored']['governor'] == host_restore['before']['governor']


def receive(vm, marker, timeout=120, demux=False):
    if demux:
        buffers[vm] = control_bytes(buffers[vm])
    deadline = time.monotonic() + timeout
    while marker not in buffers[vm]:
        if marker in (b'GLMARK_BENCHMARK_READY', b'ML_BENCHMARK_READY', b'ML_TIMING_READY', b'DUAL_CONTROL_READY', b'DUAL_CONTROL_DONE status=0'):
            for target in range(1, vm_count):
                if (b'XSHM_COMMAND_EXIT=' in buffers[target] and
                        marker not in buffers[target]):
                    raise RuntimeError(f'Realm {target}: workload exited before benchmark barrier')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f'Realm {vm}: timeout waiting for {marker!r}')
        for key, _ in sel.select(min(remaining, 1)):
            target = key.data
            data = os.read(key.fd, 65536)
            if not data:
                sel.unregister(key.fd)
                raise RuntimeError(f'Realm {target} exited during test: {processes[target].poll()}')
            files[target].write(data)
            files[target].flush()
            if demux and target > 0:
                buffers[target] = control_bytes(buffers[target] + data)
            else:
                buffers[target] += data
            if b'DUAL_CONTROL_DONE status=0' in buffers[target]:
                dual_done_observed.setdefault(target, time.monotonic_ns())
            for label, token in (('ready', b'GLMARK_BENCHMARK_READY'),
                                 ('start', b'GLMARK_PROGRESS_START '),
                                 ('end', b'== glmark2 output =='),
                                 ('ready', b'ML_BENCHMARK_READY'),
                                 ('start', b'ML_BENCHMARK_START'),
                                 ('end', b'ML_BENCHMARK_END'),
                                 ('timing_ready', b'ML_TIMING_READY'),
                                 ('timing_start', b'ML_TIMING_START'),
                                 ('timing_end', b'ML_TIMING_END')):
                if token in buffers[target]:
                    benchmark_events.setdefault(str(target), {}).setdefault(label, time.monotonic_ns())
    before, buffers[vm] = buffers[vm].split(marker, 1)
    return before


def parse_command_exit(line):
    # printk may follow the integer on the same serial line. Accept only
    # the exact decimal token before an identifiable printk prefix.
    match = re.fullmatch(rb'([0-9]{1,3})(?:\[\s*[0-9]+\.[0-9]+\].*)?', line)
    if not match or int(match[1]) > 255:
        raise RuntimeError(f'Malformed command exit line: {line!r}')
    return int(match[1])


def call(vm, command, expected=0):
    proc = processes[vm]
    buffers[vm] = b''
    proc.stdin.write((command+'\n').encode())
    proc.stdin.flush()
    data = receive(vm, b'XSHM_COMMAND_EXIT=')
    # Preserve command exit codes as well as the RMM response.
    exit_line = receive(vm, b'\n').strip().strip(b'\r')
    responses = []
    for line in data.splitlines():
        start = line.find(b'{"command":')
        if start >= 0:
            # Kernel printk may append a message after a complete JSON
            # object on the serial line. Decode exactly that object, keeping
            # the original line in the raw log for review.
            response, _ = json.JSONDecoder().raw_decode(line[start:].decode())
            responses.append(response)
    if len(responses) != 1:
        raise RuntimeError(f'Realm {vm}: missing/ambiguous response to {command!r}')
    response = responses[0]
    if response['command'] != command.split()[2 if command.startswith('--pool ') else 0]:
        raise RuntimeError('serial response does not match command')
    entry = {'realm': vm, 'command': command, 'expected_status': expected,
             'response': response, 'returncode': parse_command_exit(exit_line)}
    commands.append(entry)
    command_log.write(json.dumps(entry)+'\n')
    command_log.flush()
    if (expected is not None and response['status'] != expected) or entry['returncode'] != (0 if response['status'] == 0 else (1 if response['status'] < 0 else 3)):
        raise RuntimeError(f'Unexpected Realm response: {entry}')
    return response['result']


def memory_operation(vm, command, expected_state):
    response = call(vm, command, None)
    grant = response[0]
    if command.startswith('mem-offer ') and grant:
        grants.append((vm, grant))
    for _ in range(3*a.memory_pages//64 + 16):
        status = commands[-1]['response']['status']
        if status == 0:
            assert response[1] == expected_state
            if command.startswith('mem-revoke ') and (vm, grant) in grants:
                grants.remove((vm, grant))
            return grant
        assert status == 3
        response = call(vm, f'mem-continue {grant}', None)
    raise RuntimeError('memory operation failed to make bounded progress')


def text_command(vm, command, markers, timeout=120, sent=False):
    if not sent:
        buffers[vm] = b''
        processes[vm].stdin.write((command+'\n').encode())
        processes[vm].stdin.flush()
    data = receive(vm, b'XSHM_COMMAND_EXIT=', timeout)
    code = parse_command_exit(receive(vm, b'\n').strip().strip(b'\r'))
    entry = {'realm': vm, 'command': command, 'returncode': code,
             'markers': {marker: marker.encode() in data for marker in markers}}
    commands.append(entry)
    command_log.write(json.dumps(entry)+'\n')
    command_log.flush()
    if code or not all(entry['markers'].values()):
        raise RuntimeError(f'GPU workload failed: {entry}')
    return data.decode(errors='replace')


def gpu_mode_boot_args(vm):
    if not a.gpu_flow:
        return ''
    return '' if vm else ' panthor.rmm_service=1'


def bootstrap_private_gpu():
    # Actual driver parameters catch old Images which ignore unknown boot
    # args. Bootstrap independently requires RMM-observed MMIO handoff and
    # fixed firmware verification. No retry/reset on partial failure.
    for vm in range(vm_count):
        role = 'client' if vm else 'proxy'
        text_command(vm, f'gpu-private mode-check {role}',
                     [f'GPU_PRIVATE_MODE=PASS role={role}'])
    result['private_gpu']['bootstrap'] = 'ATTEMPTED'
    save()
    text_command(0, 'gpu-private service-bootstrap /mali_csffw.bin',
                 ['GPU_RMM_SERVICE_BOOTSTRAP=CONFIGURED'], 300)
    result['private_gpu']['bootstrap'] = 'CONFIGURED'
    save()


def test_private_event_irq(endpoints):
    """Force armed events independently of RPC polling and GPU completion."""
    checks = []
    for client in range(1, a.clients + 1):
        channel = call(0, f'offer {endpoints[client][1]}')[0]
        call(client, f'accept {channel}')
        for sender, receiver in ((0, client), (client, 0)):
            before = [call(vm, 'irq-stats')[0] for vm in range(vm_count)]
            call(receiver, f'arm {channel} 0')
            for outsider in range(vm_count):
                if outsider not in (sender, receiver):
                    call(outsider, f'notify {channel}', 1)
            denied = [call(vm, 'irq-stats')[0] for vm in range(vm_count)]
            assert denied == before, 'unauthorized private control event injected IRQ'
            first = call(sender, f'notify {channel}')
            second = call(sender, f'notify {channel}')
            assert first[:3] == [1, endpoints[receiver][1], 1], first
            assert second[:3] == [2, endpoints[receiver][1], 0], second
            after = [call(vm, 'irq-stats')[0] for vm in range(vm_count)]
            expected = before.copy()
            expected[receiver] += 1
            assert after == expected, 'private control IRQ missing, misrouted or not coalesced'
            assert call(receiver, f'query {channel}')[:2] == [2, 0]
            call(receiver, f'ack {channel} 2')
            checks.append({'sender': sender, 'receiver': receiver, 'before': before,
                           'after_two_notifications': after, 'outsider_denied': True})
        call(0, f'close {channel}')
    result['event_irq'] = {'intid': 127, 'controlled_armed_events': checks,
                           'negative_and_coalescing': 'PASS',
                           'scope': 'Realm control notification; not physical GPU completion IRQ'}
    save()


def test_private_gpu():
    """Exercise private data through ordinary DRM; pools carry RPC control only."""
    endpoints = [call(vm, 'register') for vm in range(vm_count)]
    assert len({endpoint[1] for endpoint in endpoints}) == vm_count
    assert all(endpoint[2] & 16 for endpoint in endpoints)
    for vm in range(vm_count):
        assert call(vm, 'irq-bind')[0] == 127
    # Exercise real armed delivery before timing. A short benchmark can
    # legally complete all RPCs in the bounded poll path without new IRQs.
    test_private_event_irq(endpoints)
    before = [call(vm, 'irq-stats')[0] for vm in range(vm_count)]
    active = []
    size = a.memory_pages * 4096
    for vm in range(1, a.clients + 1):
        channel = call(0, f'offer {endpoints[vm][1]}')[0]
        call(vm, f'accept {channel}')
        source = call(0, f'pool-source {size}')[0]
        target = call(vm, f'pool-target {size}')[0]
        grant = memory_operation(0, f'mem-offer {channel} {source} {size}', 2)
        memory_operation(vm, f'mem-attach {grant} {target}', 5)
        for other in range(1, vm_count):
            if other != vm:
                call(other, f'mem-describe {grant}', 1)
        for member in (0, vm):
            call(member, f'pool-bind {grant}')
            bindings.append((member, grant))
        active.append((vm, channel, grant))
    result['private_gpu']['control_pool_bytes_per_client'] = size
    result['simultaneous_client_bindings'] = a.clients
    save()
    for vm, channel, grant in active:
        if a.session_quota:
            text_command(vm, f'session-quota {a.session_quota}',
                         [f'GPU_PROXY_SESSION_QUOTA=PASS limit={a.session_quota}'], 180)
        if a.security_selftests:
            text_command(vm, f'gpu-private group-selftest {channel} 2',
                         ['GPU_GROUP_MEMORY=PASS', 'GPU_TASK_OBSERVATION=PASS',
                          'GPU_IRQ_SECURITY_SELFTEST=PASS'], 300)
    def irq_status():
        vm, channel, _ = active[0]
        text = text_command(vm, f'gpu-private irq-status {channel}', ['GPU_IRQ_STATUS='])
        match = re.search(r'GPU_IRQ_STATUS=(\{[^\r\n]+\})', text)
        assert match, 'RMM IRQ status missing'
        return json.loads(match[1])
    # Activation/accounting only. These counts never establish GPU completion.
    def queue_publication_status():
        vm, channel, _ = active[0]
        data = text_command(vm, f'gpu-private call 73 2 {channel}', ['{"operation":'])
        lines = re.findall(r'(\{"operation":\d+,"status":\d+,"result":\[[^\r\n]+\]\})', data)
        assert len(lines) == 1, 'Queue-publication status response incomplete/ambiguous'
        response = json.loads(lines[0])
        assert response['operation'] == 73 and response['status'] == 0
        values = response['result']
        assert len(values) == 4 and values[2:] == [1, 4], 'Expected C4 queue-publication counter schema'
        return values
    fast_before = queue_publication_status()
    result['gpu_queue_publication'] = {'before': fast_before, 'not_completion_evidence': True}
    # Diagnostic evidence only: exact root comparisons still authorize nothing.
    def root_comparison_status():
        vm, channel, _ = active[0]
        data = text_command(vm, f'gpu-private call 73 3 {channel}', ['{"operation":'])
        rows = re.findall(r'(\{"operation":\d+,"status":\d+,"result":\[[^\r\n]+\]\})', data)
        assert len(rows) == 1
        response = json.loads(rows[0])
        assert response['operation'] == 73 and response['status'] == 0
        values = response['result']
        assert len(values) == 4 and values[3] == 9 and values[0] == values[1] + values[2]
        return values
    def as_mask_status():
        vm, channel, _ = active[0]
        data = text_command(vm, f'gpu-private call 73 4 {channel}', ['{"operation":'])
        rows = re.findall(r'(\{"operation":\d+,"status":\d+,"result":\[[^\r\n]+\]\})', data)
        assert len(rows) == 1
        response = json.loads(rows[0])
        assert response['operation'] == 73 and response['status'] == 0
        values = response['result']
        assert len(values) == 4 and values[3] == 9
        assert 0 <= values[2] < 65536 and (values[0] == 0 or values[2] & 1)
        return values
    root_before = root_comparison_status()
    result['gpu_root_comparison'] = {'before':root_before, 'not_completion_evidence':True}
    as_before = as_mask_status()
    result['gpu_as_mask_scan'] = {'before':as_before, 'not_completion_evidence':True}
    # Activation/accounting only. These counts never establish GPU completion.
    def fast_view_status():
        vm, channel, _ = active[0]
        data = text_command(vm, f'gpu-private call 73 5 {channel}', ['{"operation":'])
        lines = re.findall(r'(\{"operation":\d+,"status":\d+,"result":\[[^\r\n]+\]\})', data)
        assert len(lines) == 1, 'Fast-view status response incomplete/ambiguous'
        response = json.loads(lines[0])
        assert response['operation'] == 73 and response['status'] == 0
        values = response['result']
        assert len(values) == 4 and values[2:] == [1, 2], 'Expected protected-view registration/internal ABI2'
        return values
    mirror_before = fast_view_status()
    result['gpu_irq_fast_view'] = {'before': mirror_before, 'not_completion_evidence': True}
    # Activation evidence only: a new RMM alias is never task completion.
    def control_view_status():
        vm, channel, _ = active[0]
        data = text_command(vm, f'gpu-private call 73 6 {channel}', ['{"operation":'])
        rows = re.findall(r'(\{"operation":\d+,"status":\d+,"result":\[[^\r\n]+\]\})', data)
        assert len(rows) == 1, 'Control view response incomplete/ambiguous'
        response = json.loads(rows[0])
        assert response['operation'] == 73 and response['status'] == 0
        values = response['result']
        assert len(values) == 4 and values[3] == 7 and 0 < values[2] <= 4096
        return values
    view_before = control_view_status()
    result['gpu_control_cpu_view'] = {'before':view_before, 'not_completion_evidence':True}
    irq_before = irq_status()
    result['gpu_irq_security'] = {'before': irq_before,
                                  'simulation_selftest': a.security_selftests}
    result['private_gpu']['session_quota'] = a.session_quota or 'NOT_RUN'
    result['private_gpu']['observation_selftests'] = 'PASS' if a.security_selftests else 'NOT_RUN'
    save()
    if a.benchmark_only:
        if a.profiles and all(profile in ML_PROFILES for profile in a.profiles):
            if a.security_selftests and all(p.startswith('ncnn-exp-') for p in a.profiles):
                text_command(1, 'gpu-private drm-submit-selftest', ['GPU_PRIVATE_DRM_SUBMIT=PASS'], 300)
                for _ in range(5):
                    probe_log = text_command(0, 'kernel-log', ['XSHM_KERNEL_LOG_END'])
                    files[0].flush()
                    serial = (out/'realm-0.log').read_text(errors='replace')
                    assert 'GPU_IRQ_PROXY_STATEMENT=FAIL' not in probe_log+serial
                    if 'GPU_IRQ_PROXY_STATEMENT=PASS' in probe_log+serial:
                        result['gpu_irq_security']['proxy_statement_probes'] = 'PASS'
                        result['gpu_irq_security']['proxy_statement_phase'] = 'PRE_SCORE_DRM_PROBE'
                        save()
                        break
                    time.sleep(.1)
            run_concurrent_ml()
        elif a.suite:
            run_concurrent_glmark()
        else:
            glmark(1)
        # The optimization admission threshold is a single-Client baseline
        # requirement. Concurrent Clients share GPU/CPU resources; their
        # valid per-Client scores must not each be required to exceed 1000.
        if a.clients == 1 and (a.profiles == ['glmark-720'] or not a.suite):
            scores = ([item['score'] for item in result['concurrent_glmark']]
                      if a.suite else [result['glmark']['score']])
            result['private_gpu']['glmark_720_gate'] = {
                'threshold': 1000, 'scores': scores,
                'status': 'PASS' if all(score >= 1000 for score in scores) else 'FAIL'}
            save()
    else:
        for vm in range(1, a.clients + 1):
            text_command(vm, 'gpu-private drm-selftest', ['GPU_PRIVATE_DRM=PASS'], 300)
            text_command(vm, 'gpu-private drm-submit-selftest', ['GPU_PRIVATE_DRM_SUBMIT=PASS'], 300)
            result['private_gpu']['drm_probes'][str(vm)] = 'PASS'
            save()
        if a.compute_rootfs:
            result['private_gpu']['gpu_completion_eventfd'] = 'ATTEMPTED'
            save()
            for vm in range(1, a.clients + 1):
                buffers[vm] = b''
                processes[vm].stdin.write(b'compute-eventfd\n')
                processes[vm].stdin.flush()
            for vm in range(1, a.clients + 1):
                data = text_command(vm, 'compute-eventfd', ['COMPUTE_CHECK=PASS count=65536 samples=16',
                                    'GPU_COMPLETION_EVENTFD=PASS iterations=4 values_per_iteration=65536 binary=1 timeline=1 source=PRIVATE_GPU_SYNC_FILE',
                                    'GL_RENDERER=Mali-G610'], 300, sent=True)
                assert 'alu_iters=64' in data
            result['private_gpu']['gpu_completion_eventfd'] = 'PASS'
            result['two_client_compute_check'] = 'PASS'
        if a.glmark_rootfs:
            glmark(1)
    fast_after = queue_publication_status()
    assert fast_after[0] > fast_before[0] and fast_after[1] >= fast_before[1], 'Queue notification inactive or counter regressed'
    result['gpu_queue_publication']['after'] = fast_after
    result['gpu_queue_publication']['activation_witness'] = 'PASS'
    root_after = root_comparison_status()
    assert all(root_after[i] >= root_before[i] for i in range(3))
    assert root_after[1] > root_before[1], 'Conditional root HI bypass inactive'
    result['gpu_root_comparison']['after'] = root_after
    result['gpu_root_comparison']['activation_witness'] = 'PASS'
    as_after = as_mask_status()
    assert as_after[0] > as_before[0] and as_after[1] > as_before[1], 'Hardware-absent AS bypass inactive'
    result['gpu_as_mask_scan']['after'] = as_after
    result['gpu_as_mask_scan']['activation_witness'] = 'PASS' 
    mirror_after = fast_view_status()
    assert mirror_after[0] > mirror_before[0] and mirror_after[1] >= mirror_before[1], 'Fast path inactive or counter regressed'
    result['gpu_irq_fast_view']['after'] = mirror_after
    result['gpu_irq_fast_view']['activation_witness'] = 'PASS'
    view_after = control_view_status()
    assert view_after[0] > view_before[0] and view_after[1] >= view_before[1], 'Persistent view inactive/regressed'
    assert view_after[2] == view_before[2], 'Control page accounting changed during workload'
    result['gpu_control_cpu_view']['after'] = view_after
    result['gpu_control_cpu_view']['activation_witness'] = 'PASS'
    irq_after = irq_status()
    result['gpu_irq_security']['after'] = irq_after
    result['gpu_irq_security']['provenance'] = (
        'EL3_PHYSICAL_IRQ' if irq_after['physical'] > irq_before['physical'] else
        'ROOT_DEVICE_SAMPLING' if irq_after['root_samples'] > irq_before['root_samples'] else
        'NO_DEVICE_EVENT')
    assert not irq_after['lost'], 'Monitor/RMM event history incomplete'
    assert irq_after['overflows'] == irq_before['overflows'], 'new event overflow during workload'
    assert result['gpu_irq_security']['provenance'] != 'NO_DEVICE_EVENT', 'GPU workload has no trusted device events'
    assert irq_after['claims'] > irq_before['claims'], 'Proxy made no accepted event statements'
    save()
    gate = result['private_gpu'].get('glmark_720_gate')
    if gate:
        assert gate['status'] == 'PASS', 'private full-720p score below 1000'
    after = [call(vm, 'irq-stats')[0] for vm in range(vm_count)]
    # Require delivery/ownership/coalescing in the controlled test above;
    # incidental workload traffic may finish without ever arming an IRQ.
    result['event_irq'].update(before=before, after_workloads=after)
    save()
    for vm, channel, grant in reversed(active):
        for member in (vm, 0):
            call(member, f'pool-unbind {grant}')
            bindings.remove((member, grant))
        memory_operation(vm, f'mem-detach {grant}', 2)
        memory_operation(0, f'mem-revoke {grant}', 0)
        call(0, f'close {channel}')
    for vm in range(vm_count):
        call(vm, 'unregister')
    result['private_gpu']['control_transport_cleanup'] = 'PASS'
    # GPU arena retirement and dead-Realm cleanup are separate obligations;
    # successful pool teardown is not proof of whole-device reclamation.
    result['private_gpu']['trusted_device_reclamation'] = 'NOT_VERIFIED'


def kernel_issues(log):
    patterns = {
        'csg_update_timeout': r'CSG \d+ update request timedout',
        'fw_ping_timeout': r'FW ping timeout',
        'gpu_translation_fault': r'(?:TRANSLATION_FAULT|translation fault|Translation fault)',
        'kernel_warning': r'WARNING:',
        'kernel_oops': r'Oops:',
        'kernel_panic': r'Kernel panic',
        'rcu_stall': r'rcu:.*(?:detected.*stall|kthread.*starved|timer wakeup didn.t happen)',
        'cpu_lockup': r'(?i)(?:soft lockup|hard lockup)',
        'hung_task': r'INFO: task .* blocked for more than',
        'out_of_memory': r'(?:Out of memory|invoked oom-killer|oom-kill:)',
    }
    lines = re.split(r'[\r\n]', log)
    return {name: sorted({line for line in lines if re.search(pattern, line)})
            for name, pattern in patterns.items()}






def glmark(vm):
    data = text_command(vm, 'glmark', ['GLMARK_VALIDATE=PASS',
                        'GLMARK_CLEAN_RESULT=PASS', 'GLMARK_RESULT=PASS',
                        'GPU_SMOKE_RESULT=PASS', 'COMPUTE_CHECK=PASS'], 900)
    renderer = re.search(r'GLMARK_RENDERER=([^\r\n]+)', data)
    score = re.search(r'GLMARK_SCORE=(\d+)', data)
    validation = re.search(r'GLMARK_VALIDATE_SUCCESS=(\d+) FAILURE=(\d+) UNKNOWN=(\d+)', data)
    scenes = re.findall(r'^\[[^\r\n]+\].*FPS:\s*\d+', data, re.MULTILINE)
    submission_errors = re.findall(r'[^\r\n]*panfrost_batch_submit failed[^\r\n]*', data)
    # Keep measured evidence even when validation below rejects the run.
    result['glmark'] = {'score': int(score[1]) if score else None,
                       'renderer': renderer[1] if renderer else None,
                       'scenes': len(scenes),
                       'validation': list(map(int, validation.groups())) if validation else None,
                       'submission_errors': submission_errors}
    assert not submission_errors, f'GPU submission failed: {submission_errors}'
    assert renderer and ('Mali' in renderer[1] or 'Panfrost' in renderer[1])
    assert score and int(score[1]) > 0 and validation
    assert len(scenes) == 33, f'Expected all 33 benchmark scenes, got {len(scenes)}'


def parse_glmark(data):
    renderer = re.search(r'GLMARK_RENDERER=([^\r\n]+)', data)
    size = re.search(r'GLMARK_SIZE=([^\r\n]+)', data)
    score = re.search(r'GLMARK_SCORE=(\d+)', data)
    validation = re.search(r'GLMARK_VALIDATE_SUCCESS=(\d+) FAILURE=(\d+) UNKNOWN=(\d+)', data)
    scenes = [{'scene': match[1], 'fps': int(match[2]), 'frame_ms': float(match[3])}
              for match in re.finditer(r'^(\[[^\r\n]+\].*?)FPS:\s*(\d+)\s+FrameTime:\s*([0-9.]+)', data, re.MULTILINE)]
    errors = re.findall(r'[^\r\n]*(?:panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|DRM_IOCTL_PANTHOR_VM_BIND failed|MESA: error: export failed)[^\r\n]*', data)
    measured = {'score': int(score[1]) if score else None,
                'size': size[1] if size else None,
                'renderer': renderer[1] if renderer else None,
                'validation': list(map(int, validation.groups())) if validation else None,
                'scenes': scenes, 'errors': errors}
    assert score and int(score[1]) > 0 and renderer and ('Mali' in renderer[1] or 'Panfrost' in renderer[1]), measured
    assert len(scenes) == 33 and measured['validation'] == [26, 1, 6] and not errors, measured
    expected_size = '1920x1080' if a.profiles == ['glmark-1080'] else '1280x720'
    assert measured['size'] == expected_size, measured
    return measured


def trained_resnet_metrics(log, iterations=20):
    assert 'TRAINED_MODEL_RESULT=FAIL' not in log and 'TRAINED_MODEL_NUMERICAL=FAIL' not in log
    assert 'TRAINED_MODEL_CPU_REFERENCE=PASS count=1000' in log
    assert 'TRAINED_MODEL_RESULT=PASS source=REAL_WEIGHTS reference=CLIENT_CPU output=ALL_1000' in log
    device = re.findall(r'^TRAINED_MODEL_DEVICE=([^\n]+) driver=([^ ]+) api=(\d+)$', log, re.M)
    assert len(device) == 1 and 'Mali-G610' in device[0][0] and device[0][1] == 'panvk'
    numeric = re.findall(r'^TRAINED_MODEL_NUMERICAL=PASS count=1000 max_abs=([0-9.eE+-]+) relative_l2=([0-9.eE+-]+) cosine=([0-9.eE+-]+) top1=(\d+)$', log, re.M)
    assert len(numeric) == 1
    maximum, relative, cosine = map(float, numeric[0][:3])
    assert all(__import__('math').isfinite(x) for x in [maximum, relative, cosine])
    assert maximum >= 0 and 0 <= relative <= .005 and .999 <= cosine <= 1.000001 and int(numeric[0][3]) < 1000
    timing = re.findall(r'^TRAINED_MODEL_TIMING warmup=(\d+) iterations=(\d+) min_ms=([0-9.]+) median_ms=([0-9.]+) p95_ms=([0-9.]+) max_ms=([0-9.]+) mean_ms=([0-9.]+)$', log, re.M)
    assert len(timing) == 1 and tuple(map(int, timing[0][:2])) == (5, iterations)
    low, median, p95, high, mean = map(float, timing[0][2:])
    assert all(__import__('math').isfinite(x) for x in [low, median, p95, high, mean])
    assert 0 < low <= median <= p95 <= high and low <= mean <= high
    return {'mean_ms': mean, 'median_ms': median, 'p95_ms': p95, 'min_ms': low, 'max_ms': high,
            'warmup': 5, 'iterations': iterations, 'max_absolute_error': maximum, 'relative_l2': relative,
            'cosine': cosine, 'top1': int(numeric[0][3]), 'scope': 'All1000 compared to actual Client CPU; not dataset accuracy'}


def portable_metrics(log):
    assert 'PORTABLE_ML_RESULT=PASS api=GLES3_FRAGMENT_FP32' in log
    assert 'PORTABLE_ML_NUMERICAL=PASS' in log and 'PORTABLE_ML_CPU_REFERENCE=PASS' in log
    assert 'PORTABLE_ML_CHECK_FAIL' not in log and 'NUMERICAL=FAIL' not in log
    assert re.search(r'PORTABLE_ML_DEVICE=.*Mali-G610', log)
    matches = re.findall(r'PORTABLE_ML_TIMING kernel=(\S+) warmup=(\d+) iterations=(\d+) min_ms=([0-9.]+) median_ms=([0-9.]+) p95_ms=([0-9.]+) max_ms=([0-9.]+) mean_ms=([0-9.]+)', log)
    assert len(matches) == 1
    row = matches[0]
    assert tuple(map(int, row[1:3])) == (5, 20)
    low, median, p95, high, mean = map(float, row[3:])
    assert 0 < low <= median <= p95 <= high and low <= mean <= high
    return {'kernel': row[0], 'warmup': 5, 'iterations': 20, 'min_ms': low, 'median_ms': median, 'p95_ms': p95, 'max_ms': high, 'mean_ms': mean}


import math

def parameter_metrics(log, expected=None):
    assert not re.search(r'EXPERIMENT_(?:FAILURE|NUMERICAL_FAIL|SHADER_FAIL)|MESA: error|vkWaitForFences failed|panfrost_batch_submit failed',log), 'Failed workload in raw log'
    devices=re.findall(r'^EXPERIMENT_DEVICE=([^\n]+)',log,re.M)
    assert len(devices)==1 and 'Mali-G610' in devices[0] and not re.search(r'llvmpipe|softpipe|lavapipe',devices[0],re.I)
    rows=re.findall(r'^EXPERIMENT_RESULT=(\{[^\n]+\})',log,re.M)
    assert len(rows)==1,'Missing/ambiguous workload result'
    row=json.loads(rows[0]);assert row['status']=='PASS'
    if expected:
        for key in ('kernel','size','channels','batch','warmup','loops'):
            assert row[key]==expected[key],(key,row[key],expected[key])
    assert row['checked_values']==row['width']*row['height']*row['batch']*(row['warmup']+row['loops'])
    assert len(row['samples_ns'])==row['loops'] and all(len(x)==3 and all(isinstance(v,int) and v>0 for v in x) for x in row['samples_ns'])
    times=sorted((x[0]+x[1])/1e6/row['batch'] for x in row['samples_ns']);mean=sum(times)/len(times)
    assert abs(row['mean_ms']-mean)<=0.000001
    assert abs(row['median_ms']-times[len(times)//2])<=0.000001
    assert abs(row['p95_ms']-times[(95*len(times)+99)//100-1])<=0.000001
    for name in ('mean_ms','median_ms','p95_ms','min_ms','max_ms','cpu_reference_ms','context_ms','compile_ms','upload_ms','cleanup_ms','measured_window_ms','total_ms','execute_ms_per_result','readback_ms_per_result','validate_ms_per_result'):
        assert math.isfinite(row[name]) and row[name]>0,name
    assert math.isfinite(row['max_abs']) and row['max_abs']>=0
    assert row['measured_window_ms']+1e-3>=sum(sum(x) for x in row['samples_ns'])/1e6
    assert row['total_ms']>=row['measured_window_ms']
    return dict(row,renderer=devices[0])


"""Strict full/short persistent glmark evidence, same qualification rules."""
import re

def parse_graphics(text,size,full=True,backend='panfrost'):
    text=text.replace('\r','').replace('\x00','')
    assert text.count('GLMARK_VALIDATION_BEGIN')==1 and text.count('GLMARK_VALIDATION_END')==1
    measured=text.split('GLMARK_VALIDATION_END',1)[1]
    assert measured.count('GLMARK_CONTROL_RESULT=PASS')==1 and 'GLMARK_CONTROL_RESULT=FAIL' not in text
    assert not re.search(r'panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|DRM_IOCTL_PANTHOR_VM_BIND failed|MESA: error|Set up failed|Unsupported',text)
    renderer=re.findall(r'GL_RENDERER:\s*([^\n]+)',measured);assert len(renderer)==1
    assert ('virgl' in renderer[0].lower() if backend=='virgl' else 'Mali-G610' in renderer[0])
    dimensions=re.findall(r'Surface Size:\s*(\d+x\d+)',measured);assert dimensions==[size],dimensions
    assert text.count('GLMARK_VALIDATION_BEGIN')==1 and text.count('GLMARK_VALIDATION_END')==1
    validation=text.split('GLMARK_VALIDATION_BEGIN')[1].split('GLMARK_VALIDATION_END')[0]
    successes=validation.count('Validation: Success');unknowns=validation.count('Validation: Unknown')
    failures=[x.strip() for x in validation.splitlines() if 'Validation: Failure' in x]
    allowed='[function] fragment-complexity=medium:fragment-steps=5: Validation: Failure'
    assert unknowns==6 and successes+len(failures)==27 and len(failures)<=1 and all(x==allowed for x in failures),(successes,unknowns,failures)
    score=re.findall(r'glmark2 Score:\s*(\d+)',measured);assert len(score)==1 and int(score[0])>0
    # Upstream writes scene caption before drawing and its FPS later. The
    # retained controller may print an ownership event between those writes.
    # Pair each known caption with exactly one FPS before the next caption;
    # retain raw segments, and still reject all GPU errors/extra/missing scenes.
    tags=list(re.finditer(r'^\[(?:build|texture|shading|bump|effect2d|pulsar|desktop|buffer|ideas|jellyfish|terrain|shadow|refract|conditionals|function|loop|clear)\][^\n]*',measured,re.M))
    scenes=[]
    for i,tag in enumerate(tags):
        end=tags[i+1].start() if i+1<len(tags) else len(measured)
        segment=measured[tag.start():end]
        fps=re.findall(r'FPS:\s*(\d+)\s+FrameTime:\s*([0-9.]+)',segment)
        assert len(fps)==1,segment
        caption=tag[0].split('FPS:',1)[0].split('NATIVE_',1)[0]
        caption=re.split(r'(?:suspend|resume|initialize) \d+',caption)[0].rstrip(': ')
        scenes.append({'scene':caption,'fps':int(fps[0][0]),'frame_ms':float(fps[0][1])})

    assert len(scenes)==(33 if full else 1),len(scenes)
    wall=re.findall(r'GLMARK_HOT_BATCH wall_ns=(\d+)',measured);assert len(wall)==1 and int(wall[0])>0
    return dict(score=int(score[0]),renderer=renderer[0],size=size,scenes=scenes,hot_wall_ns=int(wall[0]),validation=[successes,len(failures),unknowns],scope='GRAPHICS_NOT_CLASSIFICATION')

GRAPHICS_PROFILES={'ncnn-dual-W3-GATE720': {'size': '1280x720', 'full': True, 'benchmark': None, 'expected_frames': None}, 'ncnn-dual-W3-G02-qual': {'case': 'G02', 'phase': 'qual', 'size': '1920x1080', 'full': False, 'benchmark': 'terrain:nframes=2:duration=600', 'expected_frames': 2, 'fixed_definition': {'id': 'G02', 'scene': '[terrain] <default>', 'size': '1920x1080', 'frames_per_client': 544, 'qualifier_frames_per_client': 2, 'benchmark': 'terrain:nframes=544:duration=6060', 'qualifier_benchmark': 'terrain:nframes=2:duration=600', 'fastest_observed_native_counter_fps': 35.32977056647953, 'slowest_observed_any_counter_fps': 0.3619015065145438, 'fastest_linear_seconds_for_budget_only': 15.39777901971831, 'slowest_linear_seconds_for_budget_only': 1503.171416, 'duration_seconds_not_early_stop_target': 6060, 'trial_timeout_seconds': 6960, 'count_basis': 'Roundup32(maxof10Nativeprocessmeasurements*15seconds); sameNforall4', 'expected_actual_frames_must_equal': 544}}, 'ncnn-dual-W3-G02-formal': {'case': 'G02', 'phase': 'formal', 'size': '1920x1080', 'full': False, 'benchmark': 'terrain:nframes=544:duration=6060', 'expected_frames': 544, 'fixed_definition': {'id': 'G02', 'scene': '[terrain] <default>', 'size': '1920x1080', 'frames_per_client': 544, 'qualifier_frames_per_client': 2, 'benchmark': 'terrain:nframes=544:duration=6060', 'qualifier_benchmark': 'terrain:nframes=2:duration=600', 'fastest_observed_native_counter_fps': 35.32977056647953, 'slowest_observed_any_counter_fps': 0.3619015065145438, 'fastest_linear_seconds_for_budget_only': 15.39777901971831, 'slowest_linear_seconds_for_budget_only': 1503.171416, 'duration_seconds_not_early_stop_target': 6060, 'trial_timeout_seconds': 6960, 'count_basis': 'Roundup32(maxof10Nativeprocessmeasurements*15seconds); sameNforall4', 'expected_actual_frames_must_equal': 544}}, 'ncnn-dual-W3-G03-qual': {'case': 'G03', 'phase': 'qual', 'size': '1920x1080', 'full': False, 'benchmark': 'refract:nframes=2:duration=600', 'expected_frames': 2, 'fixed_definition': {'id': 'G03', 'scene': '[refract] <default>', 'size': '1920x1080', 'frames_per_client': 1504, 'qualifier_frames_per_client': 2, 'benchmark': 'refract:nframes=1504:duration=7380', 'qualifier_benchmark': 'refract:nframes=2:duration=600', 'fastest_observed_native_counter_fps': 98.41027483115302, 'slowest_observed_any_counter_fps': 0.8199934072530057, 'fastest_linear_seconds_for_budget_only': 15.282957014198784, 'slowest_linear_seconds_for_budget_only': 1834.1610879999998, 'duration_seconds_not_early_stop_target': 7380, 'trial_timeout_seconds': 8280, 'count_basis': 'Roundup32(maxof10Nativeprocessmeasurements*15seconds); sameNforall4', 'expected_actual_frames_must_equal': 1504}}, 'ncnn-dual-W3-G03-formal': {'case': 'G03', 'phase': 'formal', 'size': '1920x1080', 'full': False, 'benchmark': 'refract:nframes=1504:duration=7380', 'expected_frames': 1504, 'fixed_definition': {'id': 'G03', 'scene': '[refract] <default>', 'size': '1920x1080', 'frames_per_client': 1504, 'qualifier_frames_per_client': 2, 'benchmark': 'refract:nframes=1504:duration=7380', 'qualifier_benchmark': 'refract:nframes=2:duration=600', 'fastest_observed_native_counter_fps': 98.41027483115302, 'slowest_observed_any_counter_fps': 0.8199934072530057, 'fastest_linear_seconds_for_budget_only': 15.282957014198784, 'slowest_linear_seconds_for_budget_only': 1834.1610879999998, 'duration_seconds_not_early_stop_target': 7380, 'trial_timeout_seconds': 8280, 'count_basis': 'Roundup32(maxof10Nativeprocessmeasurements*15seconds); sameNforall4', 'expected_actual_frames_must_equal': 1504}}, 'ncnn-dual-W3-G04-qual': {'case': 'G04', 'phase': 'qual', 'size': '1920x1080', 'full': False, 'benchmark': 'build:use-vbo=true:nframes=2:duration=600', 'expected_frames': 2, 'fixed_definition': {'id': 'G04', 'scene': '[build] use-vbo=true', 'size': '1920x1080', 'frames_per_client': 14528, 'qualifier_frames_per_client': 2, 'benchmark': 'build:use-vbo=true:nframes=14528:duration=1440', 'qualifier_benchmark': 'build:use-vbo=true:nframes=2:duration=600', 'fastest_observed_native_counter_fps': 966.4645983097768, 'slowest_observed_any_counter_fps': 41.118727345592475, 'fastest_linear_seconds_for_budget_only': 15.032107772398097, 'slowest_linear_seconds_for_budget_only': 353.31832811594205, 'duration_seconds_not_early_stop_target': 1440, 'trial_timeout_seconds': 2340, 'count_basis': 'Roundup32(maxof10Nativeprocessmeasurements*15seconds); sameNforall4', 'expected_actual_frames_must_equal': 14528}}, 'ncnn-dual-W3-G04-formal': {'case': 'G04', 'phase': 'formal', 'size': '1920x1080', 'full': False, 'benchmark': 'build:use-vbo=true:nframes=14528:duration=1440', 'expected_frames': 14528, 'fixed_definition': {'id': 'G04', 'scene': '[build] use-vbo=true', 'size': '1920x1080', 'frames_per_client': 14528, 'qualifier_frames_per_client': 2, 'benchmark': 'build:use-vbo=true:nframes=14528:duration=1440', 'qualifier_benchmark': 'build:use-vbo=true:nframes=2:duration=600', 'fastest_observed_native_counter_fps': 966.4645983097768, 'slowest_observed_any_counter_fps': 41.118727345592475, 'fastest_linear_seconds_for_budget_only': 15.032107772398097, 'slowest_linear_seconds_for_budget_only': 353.31832811594205, 'duration_seconds_not_early_stop_target': 1440, 'trial_timeout_seconds': 2340, 'count_basis': 'Roundup32(maxof10Nativeprocessmeasurements*15seconds); sameNforall4', 'expected_actual_frames_must_equal': 14528}}}
"""Performance-only phase CPU accounting; memory analysis disabled by user scope."""
from pathlib import Path
import os,time


def phase_snapshot(label,processes):
    """processes maps semantic role -> actual owned Popen or verified integer PID."""
    result={'label':label,'host_begin_ns':time.monotonic_ns(),'clock_ticks_per_second':os.sysconf('SC_CLK_TCK'),'roles':{}}
    for role,process in processes.items():
        pid=process if isinstance(process,int) else process.pid
        at=time.monotonic_ns()
        try:
            stat=Path(f'/proc/{pid}/stat').read_text();parts=stat.rsplit(')',1)[1].split()
            row={'pid':pid,'start_ticks':int(parts[19]),'user_ticks':int(parts[11]),'system_ticks':int(parts[12]),'sample_host_ns':at}
            result['roles'][str(role)]=row
        except (FileNotFoundError,ProcessLookupError):result['roles'][str(role)]={'pid':pid,'status':'EXITED_DURING_SAMPLE'}
    result['memory_collection']='DISABLED_PER_USER_PERFORMANCE_SCOPE'
    result['host_end_ns']=time.monotonic_ns()
    return result


def phase_cpu_delta(before,after):
    """These are process/VMM CPU windows, not sums of nested Guest+RMM time."""
    hz=before['clock_ticks_per_second'];assert hz==after['clock_ticks_per_second'];result={}
    for role,a in before['roles'].items():
        b=after['roles'].get(role,{})
        if a.get('start_ticks') is None or b.get('start_ticks')!=a['start_ticks'] or b.get('pid')!=a['pid']:
            result[role]={'status':'UNAVAILABLE_PROCESS_IDENTITY_NOT_STABLE'};continue
        user=b['user_ticks']-a['user_ticks'];system=b['system_ticks']-a['system_ticks'];assert min(user,system)>=0
        result[role]={'status':'MEASURED','user_seconds':user/hz,'system_seconds':system/hz,'total_seconds':(user+system)/hz,'window_host_begin_ns':a['sample_host_ns'],'window_host_end_ns':b['sample_host_ns'],'quantization_seconds':1/hz,'scope':'Owned process CPU; VMM includes vCPU and I/O threads. Boundary offsets retained; no Guest/RMM/PSS double counting.'}
    return result

"""Validate actual existing glmark frame counters against its displayed metrics."""
import math
import re



"""Strict full/short persistent glmark evidence, same qualification rules."""
import re

def parse_graphics(text,size,full=True,backend='panfrost'):
    text=text.replace('\r','').replace('\x00','')
    assert text.count('GLMARK_VALIDATION_BEGIN')==1 and text.count('GLMARK_VALIDATION_END')==1
    measured=text.split('GLMARK_VALIDATION_END',1)[1]
    assert measured.count('GLMARK_CONTROL_RESULT=PASS')==1 and 'GLMARK_CONTROL_RESULT=FAIL' not in text
    assert not re.search(r'panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|DRM_IOCTL_PANTHOR_VM_BIND failed|MESA: error|Set up failed|Unsupported',text)
    renderer=re.findall(r'GL_RENDERER:\s*([^\n]+)',measured);assert len(renderer)==1
    assert ('virgl' in renderer[0].lower() if backend=='virgl' else 'Mali-G610' in renderer[0])
    assert 'Mali-G610' in renderer[0] and not re.search(r'llvmpipe|softpipe|swiftshader',renderer[0],re.I), 'Software renderer not accepted'
    dimensions=re.findall(r'Surface Size:\s*(\d+x\d+)',measured);assert dimensions==[size],dimensions
    assert text.count('GLMARK_VALIDATION_BEGIN')==1 and text.count('GLMARK_VALIDATION_END')==1
    validation=text.split('GLMARK_VALIDATION_BEGIN')[1].split('GLMARK_VALIDATION_END')[0]
    successes=validation.count('Validation: Success');unknowns=validation.count('Validation: Unknown')
    failures=[x.strip() for x in validation.splitlines() if 'Validation: Failure' in x]
    allowed='[function] fragment-complexity=medium:fragment-steps=5: Validation: Failure'
    assert unknowns==6 and successes+len(failures)==27 and len(failures)<=1 and all(x==allowed for x in failures),(successes,unknowns,failures)
    score=re.findall(r'glmark2 Score:\s*(\d+)',measured);assert len(score)==1 and int(score[0])>=0
    # Upstream writes scene caption before drawing and its FPS later. The
    # retained controller may print an ownership event between those writes.
    # Pair each known caption with exactly one FPS before the next caption;
    # retain raw segments, and still reject all GPU errors/extra/missing scenes.
    tags=list(re.finditer(r'^\[(?:build|texture|shading|bump|effect2d|pulsar|desktop|buffer|ideas|jellyfish|terrain|shadow|refract|conditionals|function|loop|clear)\][^\n]*',measured,re.M))
    scenes=[]
    for i,tag in enumerate(tags):
        end=tags[i+1].start() if i+1<len(tags) else len(measured)
        segment=measured[tag.start():end]
        fps=re.findall(r'FPS:\s*(\d+)\s+FrameTime:\s*([0-9.]+)',segment)
        assert len(fps)==1,segment
        caption=tag[0].split('FPS:',1)[0].split('NATIVE_',1)[0]
        caption=re.split(r'(?:suspend|resume|initialize) \d+',caption)[0].rstrip(': ')
        assert int(fps[0][0])>0 and float(fps[0][1])>0, 'No positive completed scene measurement'
        scenes.append({'scene':caption,'fps':int(fps[0][0]),'frame_ms':float(fps[0][1]),'fps_from_rounded_frame_ms':1000/float(fps[0][1])})

    assert len(scenes)==(33 if full else 1),len(scenes)
    wall=re.findall(r'GLMARK_HOT_BATCH wall_ns=(\d+)',measured);assert len(wall)==1 and int(wall[0])>0
    return dict(score=int(score[0]),renderer=renderer[0],size=size,scenes=scenes,hot_wall_ns=int(wall[0]),validation=[successes,len(failures),unknowns],scope='GRAPHICS_NOT_CLASSIFICATION')

"""Parser-only demultiplexing of kernel and complete Firecracker log records.

All original bytes remain in raw VM logs. Timestamped Host VMM log writes can
also interrupt the Guest UART writer. Remove complete recognized records only.
"""
import re

PRINTK = re.compile(rb'\[\s*\d+\.\d+\] [^\r\n]*\r?\n')
VMM_LOG = re.compile(rb'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+ \[[^\]\r\n]+\] [^\r\n]*\r?\n')
VMM_DEBUG = re.compile(rb'\[/[^\]\r\n]+\.rs:\d+:\d+\] [^\r\n]*\r?\n')


def control_bytes(raw):
    return VMM_DEBUG.sub(b'', VMM_LOG.sub(b'', PRINTK.sub(b'', raw)))

"""Validate actual existing glmark frame counters against its displayed metrics."""
import math
import re


def attach_scene_accounting(metrics, text, expected_frames=None):
    text = text.replace('\r', '').replace('\x00', '')
    measured = text.split('GLMARK_VALIDATION_END', 1)[1]
    records = re.findall(r'^GLMARK_SCENE_ACCOUNTING index=(\d+) scene=(\S+) frames=(\d+) elapsed_ns=(\d+) clock_resolution_us=1$', measured, re.M)
    assert len(records) == len(metrics['scenes']), 'Missing or duplicate actual frame counters'
    assert [int(row[0]) for row in records] == list(range(1, len(records) + 1))
    assert measured.index('GLMARK_SCENE_ACCOUNTING ') > measured.index('GLMARK_HOT_BATCH '), 'Counter delivery entered measured hot interval'
    scenes = []
    for old, (index, name, frames, elapsed) in zip(metrics['scenes'], records):
        frames, elapsed = int(frames), int(elapsed)
        assert frames > 0 and elapsed > 0
        assert old['scene'].split(']', 1)[0].removeprefix('[') == name
        if expected_frames is not None:
            assert frames == expected_frames, 'Timed cutoff ended a supposedly fixed-frame scene'
        # The original FPS is ceil(N/time). elapsed_ns rounds the same existing
        # double clock interval; include its half-nanosecond output rounding.
        low = math.ceil(frames * 1e9 / (elapsed + 0.51))
        high = math.ceil(frames * 1e9 / max(0.01, elapsed - 0.51))
        assert low <= old['fps'] <= high, 'Frame count and original FPS disagree'
        assert abs(old['frame_ms'] - elapsed / frames / 1e6) <= 0.00051, 'Frame count and rounded frame time disagree'
        scenes.append(dict(old, actual_frames=frames, measured_scene_elapsed_ns=elapsed,
                           source_clock_resolution_us=1))
    return dict(metrics, scenes=scenes, actual_frames_total=sum(s['actual_frames'] for s in scenes),
                counter_source='Existing Scene counters; output after DONE and cleanup permission',
                frame_count_scope='Actual application frames, not GPU jobs; scene workloads differ')

_parse_graphics_original=parse_graphics
def parse_graphics(text,size,full=True,backend='panfrost',allow_zero_score=True):
    assert not re.search(r'panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|DRM_IOCTL_PANTHOR_VM_BIND failed|MESA: error|Set up failed|Unsupported|BUG:|Oops:|Kernel panic|Out of memory|GPU.*fault',text)
    clean=control_bytes(text.encode()).decode(errors='replace')
    return attach_scene_accounting(_parse_graphics_original(clean,size,full,backend),clean)


"""Validate actual fixed-N frames and Worker2 draw-duration samples."""
import math
import re



def parse_fixed_graphics(text, definition, phase, backend='panfrost'):
    assert phase in ('qual', 'formal', 'pilot')
    n = definition['qualifier_frames_per_client'] if phase == 'qual' else definition['frames_per_client']
    clean = control_bytes(text.encode()).decode(errors='replace')
    metrics = parse_graphics(clean, definition['size'], full=False, backend=backend)
    assert metrics['actual_frames_total'] == n, 'Duration cutoff or wrong requestedN'
    scene = metrics['scenes'][0]
    expected_name = definition['scene'].split(']', 1)[0].removeprefix('[')
    assert scene['scene'].startswith('[' + expected_name + ']')
    benchmark = definition['qualifier_benchmark'] if phase == 'qual' else definition['benchmark']
    parts = benchmark.split(':')
    assert parts[0] == expected_name
    requested_options = dict(part.split('=', 1) for part in parts[1:])
    observed_options = dict(re.findall(r'([\w-]+)=([^:\s]+)', scene['scene']))
    assert observed_options == requested_options, 'Scene options differ from registered fixed-N workload'
    measured = clean.split('GLMARK_VALIDATION_END', 1)[1]
    rows = re.findall(r'^GLMARK_FRAME_TIMES_US scene=(\S+) first=(\d+) frames=(\d+) samples=([0-9,]+)$', measured, re.M)
    assert len(rows) == 1 and rows[0][0] == expected_name
    assert measured.index('GLMARK_FRAME_TIMES_US ') > measured.index('GLMARK_HOT_BATCH ')
    samples = [int(value) for value in rows[0][3].split(',')]
    assert len(samples) == int(rows[0][2]) == n
    assert all(value > 0 for value in samples)
    first = int(rows[0][1])
    assert first >= samples[0]
    ordered = sorted(samples)
    p50, p95 = ordered[math.ceil(.5 * n) - 1], ordered[math.ceil(.95 * n) - 1]
    return dict(metrics, requested_frames=n, actual_frames=n,
                draw_sample_count=n, draw_samples_us=samples,
                mean_draw_ms=sum(samples) / n / 1000,
                p50_draw_ms=p50 / 1000, p95_draw_ms=p95 / 1000,
                first_draw_since_scene_setup_ms=first / 1000,
                source_clock_resolution_us=1,
                draw_timing_scope='Worker2 times MainLoop.draw(), not a new full inter-frame sampling implementation',
                first_draw_scope='Relative to frame_setup_us before scene setup; not asserted identical to controller release-to-first-frame',
                counter_timing_scope='OriginalsceneN/elapsed retained separately; do not force samplemean to equal sceneelapsed/N',
                performance_scope='Sameframecount and standard scene code; original real-time animation, not asserted samepixels/GPUinstructioncount')

"""Strict Worker3 complete-frame intervals; keep Worker2 data separate."""
import math
import re




def parse_completion_graphics(text, definition, phase, backend='panfrost', frame_budget_ms=1000 / 60):
    assert frame_budget_ms > 0
    metrics = parse_fixed_graphics(text, definition, phase, backend)
    n = metrics['actual_frames']
    assert n >= 2
    clean = control_bytes(text.encode()).decode(errors='replace')
    measured = clean.split('GLMARK_VALIDATION_END', 1)[1]
    rows = re.findall(r'^GLMARK_FRAME_COMPLETIONS_US scene=(\S+) release=(\d+) frames=(\d+) ends=([0-9,]+)$', measured, re.M)
    assert len(rows) == 1 and int(rows[0][2]) == n
    scene = definition['scene'].split(']', 1)[0].removeprefix('[')
    assert rows[0][0] == scene
    assert measured.index('GLMARK_FRAME_COMPLETIONS_US ') > measured.index('GLMARK_HOT_BATCH ')
    release = int(rows[0][1])
    ends = [int(value) for value in rows[0][3].split(',')]
    assert len(ends) == n and release > 0 and ends[0] > release
    intervals = [b - a for a, b in zip(ends, ends[1:])]
    assert all(value > 0 for value in intervals)
    assert ends[-1] - release <= metrics['hot_wall_ns'] / 1000 + 1
    # Each interval includes the next draw plus all between-frame work/pause.
    assert all(interval >= draw for interval, draw in zip(intervals, metrics['draw_samples_us'][1:]))
    first = ends[0] - release
    assert first >= metrics['first_draw_since_scene_setup_ms'] * 1000
    ordered = sorted(intervals)
    count = len(ordered)
    exceed = sum(value / 1000 > frame_budget_ms for value in intervals)
    return dict(metrics, benchmark_release_us=release, frame_completion_us=ends,
                first_frame_since_local_benchmark_release_ms=first / 1000,
                first_frame_release_scope='Local steadybenchmarkstart captured after START returns. Host-unified-release delay/clockalignment must be established separately.',
                frame_interval_samples_us=intervals, frame_interval_count=count,
                mean_frame_interval_ms=sum(intervals) / count / 1000,
                p50_frame_interval_ms=ordered[math.ceil(.5 * count) - 1] / 1000,
                p95_frame_interval_ms=ordered[math.ceil(.95 * count) - 1] / 1000,
                frame_budget_ms=frame_budget_ms, frame_intervals_over_budget=exceed,
                frame_interval_over_budget_fraction=exceed / count,
                frame_interval_scope='Successive completed-frame timestamps include draw/update/finish, loop overhead and pauses; firstframe/setup delay reported separately.',
                budget_scope='Offscreen intervals over target budget, not asserted physical display-dropped frames',
                worker_scope='CompletionWorker3 only; do not mix into finished Worker2 G01 formal series')

dual_done_observed = {}

def run_concurrent_ml():
    def receive_workload(vm, marker, timeout=120):
        return receive(vm, marker, timeout, demux=True)
    result['concurrent_ml'] = []
    for profile in a.profiles:
        definition = GRAPHICS_PROFILES[profile]
        roles={('proxy_vmm' if vm==0 else f'client_{vm-1}_vmm'):p for vm,p in enumerate(processes)}
        phases=[]
        dual_done_observed.clear()
        prepared = {}
        events = {}
        for vm in range(1, vm_count):
            buffers[vm] = b''
            processes[vm].stdin.write(f'performance {profile}-seed{vm-1}\n'.encode())
            processes[vm].stdin.flush()
        for vm in range(1, vm_count):
            prepared[vm] = receive_workload(vm, b'DUAL_CONTROL_READY', 900)
            prepared[vm] += receive_workload(vm, b'\n')
            validation=prepared[vm].decode(errors='replace').replace('\r','').split('GLMARK_VALIDATION_BEGIN',1)[1].split('GLMARK_VALIDATION_END',1)[0]
            bad=[line.strip() for line in validation.splitlines() if 'Validation: Failure' in line]
            assert validation.count('Validation: Success')+len(bad)==27 and validation.count('Validation: Unknown')==6 and len(bad)<=1 and all(x=='[function] fragment-complexity=medium:fragment-steps=5: Validation: Failure' for x in bad)
            events[str(vm)] = {'ready_observed_ns': time.monotonic_ns()}
        phases.append(phase_snapshot('all_ready_before_release',roles))
        release = time.monotonic_ns()
        for vm in range(1, vm_count):
            events[str(vm)]['release_ns'] = time.monotonic_ns()
            processes[vm].stdin.write(b'DUAL_CONTROL_START\n')
            processes[vm].stdin.flush()
        for vm in range(1, vm_count):
            prepared[vm] += receive_workload(vm, b'DUAL_CONTROL_DONE status=0', 1200 if definition['full'] or definition['phase']=='qual' else definition['fixed_definition']['trial_timeout_seconds'])
            prepared[vm] += receive_workload(vm, b'\n')
            events[str(vm)]['done_observed_ns'] = dual_done_observed[vm]
        wall = max(e['done_observed_ns'] for e in events.values()) - release
        phases.append(phase_snapshot('all_done_before_report',roles))
        for vm in range(1, vm_count):
            processes[vm].stdin.write(b'DUAL_CONTROL_REPORT\n')
            processes[vm].stdin.flush()
        for vm in range(1, vm_count):
            prepared[vm] += receive_workload(vm, b'DUAL_CONTROL_REPORTED', 120)
            prepared[vm] += receive_workload(vm, b'\n')
        for vm in range(1, vm_count):
            processes[vm].stdin.write(b'DUAL_CONTROL_CLEANUP\n')
            processes[vm].stdin.flush()
        case = {'profile': profile, 'clients': [], 'events': events, 'hot_wall_seconds': wall/1e9,
                'observation_clock': 'Host CLOCK_MONOTONIC serial observation; DONE before samples and destruction',
                'release_skew_ns': max(e['release_ns'] for e in events.values())-min(e['release_ns'] for e in events.values())}
        case['resource_phases']=phases
        case['role_cpu']=phase_cpu_delta(*phases)
        result['concurrent_ml'].append(case)
        for vm in range(1, vm_count):
            data = prepared[vm] + receive_workload(vm, b'XSHM_COMMAND_EXIT=', 900)
            code = parse_command_exit(receive_workload(vm, b'\n').strip().strip(b'\r'))
            (out/f'{profile}-client-{vm}.log').write_bytes(data)
            assert code == 0, f'Client {vm} worker failed: {code}'
            log = data.decode(errors='replace')
            assert 'PERFORMANCE_CASE_RESULT=PASS' in log
            metrics=attach_scene_accounting(parse_graphics(log,definition['size'],True),log) if definition['full'] else parse_completion_graphics(log,definition['fixed_definition'],definition['phase'])
            if a.clients==1 and profile=='ncnn-dual-W3-GATE720':assert metrics['score']>=1000,'Common worker gate below1000'
            case['clients'].append({'client':vm,'returncode':code,**metrics})
        case['status'] = 'PASS'
        save()

def run_concurrent_glmark():
    profile = a.profiles[0]
    command = f'performance {profile}-barrier'
    result['concurrent_glmark'] = []
    prepared = {}
    for vm in range(1, vm_count):
        buffers[vm] = b''
        benchmark_events[str(vm)] = {'dispatch': time.monotonic_ns()}
        processes[vm].stdin.write((command+'\n').encode())
        processes[vm].stdin.flush()
    for vm in range(1, vm_count):
        prepared[vm] = receive(vm, b'GLMARK_BENCHMARK_READY', 900)
        receive(vm, b'\n')
        assert b'GLMARK_VALIDATE=PASS' in prepared[vm], f'Realm {vm}: validation missing before barrier'
    result['benchmark_start_barrier'] = True
    for vm in range(1, vm_count):
        benchmark_events[str(vm)]['release'] = time.monotonic_ns()
        processes[vm].stdin.write(b'GLMARK_BENCHMARK_GO\n')
        processes[vm].stdin.flush()
    for vm in range(1, vm_count):
        data = prepared[vm] + receive(vm, b'XSHM_COMMAND_EXIT=', 2400)
        code = parse_command_exit(receive(vm, b'\n').strip().strip(b'\r'))
        (out/f'{profile}-client-{vm}.log').write_bytes(data)
        entry = {'client': vm, 'returncode': code,
                 'pass_marker': all(marker in data for marker in
                     (b'PERFORMANCE_CASE_RESULT=PASS', b'GLMARK_RESULT=PASS',
                      b'GLMARK_VALIDATE=PASS', b'GLMARK_CLEAN_RESULT=PASS'))}
        result['concurrent_glmark'].append(entry)
        save()
        assert not code and entry['pass_marker'], entry
        entry.update(parse_glmark(data.decode(errors='replace').replace('\r', '').replace('\x00', '')))
        save()
        print('CONCURRENT_GLMARK', vm, entry['score'], flush=True)
    result['benchmark_events'] = benchmark_events
    starts = [benchmark_events[str(vm)]['start'] for vm in range(1, vm_count)]
    ends = [benchmark_events[str(vm)]['end'] for vm in range(1, vm_count)]
    result['benchmark_overlap'] = {'observation_clock': 'Host CLOCK_MONOTONIC serial receive',
        'common_seconds': (min(ends)-max(starts))/1e9,
        'union_seconds': (max(ends)-min(starts))/1e9,
        'fraction': (min(ends)-max(starts))/(max(ends)-min(starts)),
        'dispatch_spread_ms': (max(event['dispatch'] for event in benchmark_events.values())-
                               min(event['dispatch'] for event in benchmark_events.values()))/1e6}
    assert result['benchmark_overlap']['fraction'] >= 0.9, result['benchmark_overlap']


def test_memory(channel):
    size = a.memory_pages * 4096
    source = call(0, f'pool-source {size}')[0]
    target = call(1, f'pool-target {size}')[0]
    seed = 0x1122334455000000
    assert call(0, f'pool-fill-pages {seed}')[2] == a.memory_pages
    grant = memory_operation(0, f'mem-offer {channel} {source} {size}', 2)
    call(2, f'mem-attach {grant} {target}', 1)
    call(2, f'mem-revoke {grant}', 1)
    memory_operation(1, f'mem-attach {grant} {target}', 5)
    call(0, f'close {channel}', 2)
    call(1, 'unregister', 2)
    call(1, f'mem-offer {channel} {target} {size}', 1)
    # Check every page, including both sides of every 64-page SMC boundary.
    assert call(1, f'pool-check-pages {seed} {grant}')[2] == a.memory_pages
    call(1, f'pool-write {size-8} 1234567 {grant}')
    assert call(0, f'pool-read {size-8}')[2] == 1234567
    if a.transport:
        # This creates real comm platform devices using only RMM identity.
        provider = call(0, f'mem-describe {grant}')
        borrower = call(1, f'mem-describe {grant}')
        assert provider[:3] == borrower[:3]
        assert provider[0] == channel and provider[3] == source
        assert borrower[3] == target
        call(2, f'mem-describe {grant}', 1)
        call(2, f'pool-bind {grant}', -6)  # No prepared pool: ENXIO.
        for iteration in range(2):
            pending_provider = call(0, f'query {channel}')[0]
            pending_borrower = call(1, f'query {channel}')[0]
            bind = 'pool-bind'
            call(0, f'{bind} {grant}')
            bindings.append((0, grant))
            call(1, f'{bind} {grant}')  # Probe includes a real HELLO/ACK RPC.
            bindings.append((1, grant))
            assert call(1, f'pool-unbind-busy {grant}')[2] == 16
            assert call(0, f'pool-unbind-busy {grant} /dev/proxy_comm_vmshm')[2] == 16
            assert call(1, 'pool-info')[3] == grant
            call(0, f'mem-revoke {grant}', -16)
            call(1, f'mem-detach {grant}', -16)
            call(1, f'pool-write 0 999 {grant}', -16)
            # Require new publications after each fresh binding.
            assert call(0, f'query {channel}')[0] > pending_provider
            assert call(1, f'query {channel}')[0] > pending_borrower
            call(1, f'pool-unbind {grant}')
            bindings.remove((1, grant))
            call(0, f'pool-unbind {grant}')
            bindings.remove((0, grant))
        # Queue initialization consumed the control window. Restore the two
        # data probes used by the subsequent grant lifecycle checks.
        call(0, f'pool-write 0 {seed}')
        call(0, f'pool-write {size-8} 1234567')
        result['transport_check'] = 'PASS'
    memory_operation(1, f'mem-detach {grant}', 2)
    memory_operation(1, f'mem-attach {grant} {target}', 5)
    assert call(1, f'pool-read {size-8} {grant}')[2] == 1234567
    memory_operation(0, f'mem-revoke {grant}', 0)
    call(1, f'mem-status {grant}', 2)
    # Reuse the same borrower IPA for a different provider's distinct DATA
    # pages. Reattaching the old grant alone cannot expose a stale PA/TLB.
    other = call(2, f'pool-source {size}')[0]
    peer = call(1, 'register')[1]
    other_channel = call(2, f'offer {peer}')[0]
    call(1, f'accept {other_channel}')
    probes = sorted({0, (a.memory_pages // 2) * 4096, size - 8})
    for offset in probes:
        call(2, f'pool-write {offset} {seed+size+offset}')
    other_grant = memory_operation(2, f'mem-offer {other_channel} {other} {size}', 2)
    memory_operation(1, f'mem-attach {other_grant} {target}', 5)
    for offset in probes:
        assert call(1, f'pool-read {offset} {other_grant}')[2] == seed+size+offset
    assert call(0, 'pool-read 0')[2] == seed
    call(0, f'mem-revoke {other_grant}', 1)
    memory_operation(1, f'mem-detach {other_grant}', 2)
    memory_operation(2, f'mem-revoke {other_grant}', 0)
    call(2, f'close {other_channel}')
    result['provider_replacement_check'] = 'PASS'
    result['memory_check'] = 'PASS'




save()
try:
    memory_plan = [realm_memory(vm) for vm in range(vm_count)]
    available_kib = next(int(line.split()[1]) for line in Path('/proc/meminfo').read_text().splitlines()
                         if line.startswith('MemAvailable:'))
    result['memory_plan'] = {'realm_mib': [memory[0] for memory in memory_plan],
                             'cma_mib': [memory[1] for memory in memory_plan],
                             'swiotlb_mib': 16 if a.gpu_flow else None,
                             'host_headroom_mib': 256, 'available_mib': available_kib / 1024}
    admission_mib = sum(memory[0] for memory in memory_plan)
    assert admission_mib + 256 <= available_kib / 1024, result['memory_plan']
    save()
    monitor_thread = threading.Thread(target=monitor_resources, daemon=True)
    monitor_thread.start()
    if a.performance:
        prepare_performance()
    for vm in range(vm_count):
        config = {
            'boot-source': {
                'kernel_image_path': str(bins/'kernels/realm-xshm/Image'),
                'initrd_path': str(bins/'kernels/realm-xshm/initrd.cpio'),
                'boot_args': 'console=ttyS0 rdinit=/init panic=-1 loglevel=6',
            },
            'drives': [],
            'machine-config': {
                'vcpu_count': 1, 'mem_size_mib': memory_plan[vm][0],
                'realm_config': {
                    'hash_algorithm': 'SHA256',
                    'personalization_value': base64.b64encode(bytes([vm+1])*64).decode(),
                },
            },
        }
        path = out/f'realm-{vm}.json'
        if memory_plan[vm][1] is not None:
            config['boot-source']['boot_args'] += f' cma={memory_plan[vm][1]}M swiotlb={16 * 512}'
        config['boot-source']['boot_args'] += gpu_mode_boot_args(vm)
        if a.gpu_flow and vm == 0:
            if a.clients == 4:
                config['boot-source']['boot_args'] += ' panthor.max_inflight_jobs=3'
            config['machine-config']['gpu_passthrough'] = True
            config['boot-source']['kernel_image_path'] = str(bins/'kernels/realm-xshm/proxy/Image')
            if a.rpc_stats:
                config['boot-source']['boot_args'] += (
                    ' panthor_proxy.rpc_stats=1')
        if a.performance and vm:
            config['boot-source']['boot_args'] += (
                ' client_comm_vmshm.realm_poll_us=1000 client_comm_vmshm.concurrent_rpc=1')
        if a.notify_trace:
            config['boot-source']['boot_args'] += ' realm_xshm.notify_trace=1'
        if vm:
            config['boot-source']['boot_args'] += ' panthor_client.local_fence_work=1'
        if a.rpc_stats and vm:
            config['boot-source']['boot_args'] += ' client_comm_vmshm.rpc_stats=1'
        if a.security_selftests and vm == 0:
            config['boot-source']['boot_args'] += ' panthor_proxy.irq_probe=1 log_buf_len=2M'
        if workload_rootfs and (a.benchmark_only and vm or vm == 1 or (a.clients == 2 and vm == 2)):
            config['drives'] = [{'drive_id': 'workload', 'path_on_host': str(workload_rootfs),
                                 'is_root_device': False, 'is_read_only': True}]
        path.write_text(json.dumps(config, indent=2)+'\n')
        command = [str(bins/'bin/firecracker'), '--no-api', '--no-seccomp', '--config-file', str(path),
                   '--id', f'xshm-{vm}']
        if a.pin_cpus or a.performance:
            cpu = ('1' if vm == 0 else '2,3') if a.performance and a.benchmark_only and a.clients > 1 else str(vm + 1 if a.performance else (1 if vm else 0))
            if vm and a.client_cpu_layout == 'round-robin':
                cpu = str(2 + (vm - 1) % 2)
            command = ['taskset', '-c', str(cpu)] + command
        env = os.environ.copy()
        if a.gpu_flow and vm == 0:
            # Explicit opt-in for the existing RK3588 trusted local GPU model.
            # This does not provide a physical SMMU/GPC isolation boundary.
            env['FC_ALLOW_TRUSTED_GPU_REALM'] = '1'
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, start_new_session=True, env=env)
        processes.append(proc)
        buffers[vm] = b''
        files.append((out/f'realm-{vm}.log').open('wb'))
        sel.register(proc.stdout, selectors.EVENT_READ, vm)
        if not a.parallel_boot:
            receive(vm, b'XSHM_READY')
            if a.performance and a.benchmark_only and a.clients > 1:
                isolate_vmm_io(vm)
    if a.parallel_boot:
        for vm in range(vm_count):
            receive(vm, b'XSHM_READY')
            if a.performance and a.benchmark_only and a.clients > 1:
                isolate_vmm_io(vm)
    if a.notify_trace:
        for vm in range(vm_count):
            assert call(vm, 'register')[2] & 64, 'RMM notification timing capability missing'
    if a.gpu_flow:
        bootstrap_private_gpu()
        test_private_gpu()
    else:
        ea = call(0, 'register')
        eb = call(1, 'register')
        ec = call(2, 'register')
        assert len({ea[1], eb[1], ec[1]}) == 3
        assert ea[0] == eb[0] == ec[0] == 1
        assert all(x[2] & 3 == 3 for x in (ea, eb, ec))
        if a.trusted_events:
            assert all(x[2] & 16 for x in (ea, eb, ec)), 'RMM IRQ capability missing'
            for vm in range(3):
                assert call(vm, 'irq-bind')[0] == 127
            irq_before = [call(vm, 'irq-stats')[0] for vm in range(3)]
        channel = call(0, f'offer {eb[1]}')[0]
        call(2, f'accept {channel}', 1)
        call(0, f'accept {channel}', 1)
        call(0, f'notify {channel}', 2)
        if a.notify_trace:
            call(0, f'notify-timed {channel}', 2)
        call(1, f'accept {channel}')
        for operation in ('query', 'notify', 'close', 'ack'):
            call(2, f'{operation} {channel}'+(' 0' if operation == 'ack' else ''), 1)
        if a.notify_trace:
            call(2, f'notify-timed {channel}', 1)
        if a.trusted_events:
            assert [call(vm, 'irq-stats')[0] for vm in range(3)] == irq_before, 'unauthorized event injected an IRQ'
        call(1, f'arm {channel} 0')
        wake = call(0, f'notify {channel}')
        assert wake[:3] == [1, eb[1], 1]
        wake = call(0, f'notify {channel}')
        assert wake[:3] == [2, eb[1], 0]
        if a.trusted_events:
            irq_after = [call(vm, 'irq-stats')[0] for vm in range(3)]
            assert irq_after == [irq_before[0], irq_before[1] + 1, irq_before[2]], 'IRQ ownership/coalescing failure'
            result['event_irq'] = {'before': irq_before, 'after_two_notifications': irq_after,
                                   'intid': 127, 'negative_and_coalescing': 'PASS'}
        state = call(1, f'query {channel}')
        assert state[:2] == [2, 0]
        call(1, f'ack {channel} 3', 1)
        call(1, f'arm {channel} 2', 1)
        call(1, f'ack {channel} 1')
        assert call(1, f'arm {channel} 1')[2] & 2 == 0
        call(1, f'ack {channel} 2')
        assert call(1, f'arm {channel} 2')[2] & 2
        if a.notify_trace:
            timed = call(0, f'notify-timed {channel}')
            assert 0 < timed[0] <= timed[1] <= timed[2]
            assert timed[3] >> 32 > 0 and timed[3] & 1
            assert call(1, f'query {channel}')[:2] == [3, 2]
            coalesced = call(0, f'notify-timed {channel}')
            assert 0 < coalesced[0] <= coalesced[1] <= coalesced[2]
            assert coalesced[3] >> 32 == timed[3] >> 32
            assert coalesced[3] & 1 == 0
            assert call(1, f'query {channel}')[:2] == [4, 2]
            call(1, f'ack {channel} 4')
            assert call(1, f'arm {channel} 4')[2] & 2
            result['timed_notify_abi'] = {'status': 'PASS', 'armed': timed,
                                          'coalesced': coalesced,
                                          'inactive_and_outsider_denied': True}
        if a.memory_pages:
            test_memory(channel)
        if a.trusted_events:
            result['event_irq']['after_workloads'] = [call(vm, 'irq-stats')[0] for vm in range(3)]
            for vm in range(2 if a.clients == 1 else 3):
                if a.transport:
                    assert result['event_irq']['after_workloads'][vm] > irq_after[vm], 'workload did not use event IRQ'
        call(0, f'close {channel}')
        call(0, f'notify {channel}', 2)
        if a.notify_trace:
            call(0, f'notify-timed {channel}', 2)
        call(1, 'unregister')
        replacement = call(1, 'register')[1]
        assert replacement != eb[1]
        call(0, f'offer {eb[1]}', 1)
        new_channel = call(0, f'offer {replacement}')[0]
        assert new_channel != channel
        call(1, f'accept {new_channel}')
        assert call(1, f'query {new_channel}')[:2] == [0, 0]
        call(1, f'close {new_channel}')
        for vm in range(3):
            call(vm, 'unregister')
    if a.notify_trace:
        for vm in range(vm_count):
            trace = text_command(vm, 'notify-trace', ['XSHM_NOTIFY_TRACE_END'])
            (out/f'notify-realm-{vm}.log').write_text(trace)
    kernel_logs = {}
    if a.gpu_flow:
        result['kernel_health'] = {}
        for vm in range(vm_count):
            log = text_command(vm, 'kernel-log', ['XSHM_KERNEL_LOG_END'])
            kernel_logs[vm] = log
            # Errors/warnings are also printed on the serial console;
            # retain these even if the kernel ring wrapped during the suite.
            files[vm].flush()
            serial = (out/f'realm-{vm}.log').read_text(errors='replace')
            if vm == 0 and a.security_selftests:
                assert ('GPU_IRQ_PROXY_STATEMENT=PASS' in log+serial or
                        result['gpu_irq_security'].get('proxy_statement_probes') == 'PASS'), 'Proxy event statement probes not executed'
                assert 'GPU_IRQ_PROXY_STATEMENT=FAIL' not in log+serial, 'Proxy event statement probe failed'
                result['gpu_irq_security']['proxy_statement_probes'] = 'PASS'
            issues = kernel_issues(log+'\n'+serial)
            result['kernel_health'][str(vm)] = issues
            assert not any(issues.values()), f'Realm {vm}: kernel faults: '+str(
                {name: len(lines) for name, lines in issues.items() if lines})
    if a.gpu_flow and a.benchmark_only and a.profiles == ['glmark-720']:
        result['gpu_slow_hint_wait'] = {'clients': [], 'not_completion_evidence': True}
        for vm in range(1, vm_count):
            result.setdefault('gpu_observer_wait', {})[str(vm)] = observer_witness(kernel_logs[vm], allow_fallback=a.clients > 1)
            result.setdefault('gpu_local_irq_work', {})[str(vm)] = local_irq_work_witness(kernel_logs[vm])
            observed = slow_hint_witness(kernel_logs[vm])
            result['gpu_slow_hint_wait']['clients'].append(dict(vm=vm, **observed))
        result['gpu_slow_hint_wait']['activation_witness'] = 'PASS'
    result['status'] = ('FAIL' if any(c['returncode'] or not c['pass_marker'] for c in result.get('performance_cases', [])) or
                        any(case['status'] != 'PASS' for case in result.get('concurrent_ml', [])) else 'PASS')
except (Exception, KeyboardInterrupt) as exc:
    result['status'] = 'FAIL'
    result['error'] = str(exc) or type(exc).__name__
    for vm, process in enumerate(processes):
        if process.poll() is not None:
            continue
        try:
            failure_log = text_command(vm, 'kernel-log', ['XSHM_KERNEL_LOG_END'], 120)
            (out/f'failure-kernel-{vm}.log').write_text(failure_log)
        except Exception as diagnostic_error:
            result.setdefault('failure_log_errors', []).append(str(diagnostic_error))
finally:
    for vm, grant in reversed(bindings):
        try:
            call(vm, f'pool-unbind {grant}')
        except Exception as exc:
            result.setdefault('transport_cleanup_errors', []).append(str(exc))
    # Drop only grants created by this test before terminating their Realms.
    for provider, grant in list(grants):
        try:
            memory_operation(provider, f'mem-revoke {grant}', 0)
        except Exception as exc:
            result.setdefault('grant_cleanup_errors', []).append(str(exc))
    # Touch only processes created by this invocation.
    for proc in reversed(processes):
        if proc.poll() is None:
            try:
                proc.stdin.write(b'halt\n')
                proc.stdin.flush()
                proc.wait(timeout=10)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    result['vm_exit_codes'] = [proc.returncode for proc in processes]
    try:
        restore_performance()
    except Exception as exc:
        result['status'] = 'FAIL'
        result['host_restore_error'] = str(exc)
    monitor_stop.set()
    if monitor_thread is not None:
        monitor_thread.join(timeout=5)
    if result['status'] == 'PASS' and any(code != 0 for code in result['vm_exit_codes']):
        result['status'] = 'FAIL'
        result['error'] = 'Realm did not shut down cleanly'
    for stream in files:
        stream.close()
    sel.close()
    command_log.close()
    save()
print(json.dumps(result, indent=2))
raise SystemExit(0 if result['status'] == 'PASS' else 1)
