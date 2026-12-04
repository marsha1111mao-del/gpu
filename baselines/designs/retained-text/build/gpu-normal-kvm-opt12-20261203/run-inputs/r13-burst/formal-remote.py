#!/usr/bin/env python3
"""Run fixed normal-VM trials under the controller's existing lab lease."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path('/root/gpu-normal-kvm-opt12-20261203')
BIN = ROOT / 'firecracker-bins'
OLD = Path('/root/GPU-SFTP')
ASSETS = Path('/root/gpu-comprehensive/gpu-three-native-20261203-1105-C09')
BURST_WORKER = ASSETS/'assets/persistent-compute'
BASE = Path('/root/gpu-comprehensive/rootfs-trained-r1.ext4')
PROXY_ROOTFS = Path('/root/GPU-SFTP/firecracker-bins/rootfs/rootfs.ext2')
CASES = {
    'C09': dict(kind='model', model='resnet20', width=32, height=32, elements=10,
                iterations=1000, memory=576,
                digests=['ef6213176161d602', 'f9d3f2deca7492a7']),
    'C01': dict(kind='model', model='mobilenetv2', width=224, height=224, elements=1000,
                iterations=200, memory=576,
                digests=['0fcac7b56be82850', '72f095d4f68c9497']),
    'C03': dict(kind='model', model='resnet50', width=224, height=224, elements=1000,
                iterations=20, memory=768,
                digests=['8ebc2dfdbddf3d3c', '7adf4bad1f2eaedf']),
    'B01-d1': dict(kind='burst', size=128, groups=4096, depth=1, iterations=4096, memory=576),
    'B01-d2': dict(kind='burst', size=128, groups=2048, depth=2, iterations=4096, memory=576),
    'B01-d4': dict(kind='burst', size=128, groups=1024, depth=4, iterations=4096, memory=576),
    'B01-d8': dict(kind='burst', size=128, groups=512, depth=8, iterations=4096, memory=576),
    'B01-d16': dict(kind='burst', size=128, groups=256, depth=16, iterations=4096, memory=576),
    'B01-d32': dict(kind='burst', size=128, groups=128, depth=32, iterations=4096, memory=576),
    'G01': dict(kind='graphics', width=1920, height=1080, elements=0, iterations=0, memory=476),
    '720p': dict(kind='graphics', width=1280, height=720, elements=0, iterations=0, memory=476),
}
FAILURE_PATTERN = re.compile(
    r'private task failed|PRIVATE_BIND_ERROR|delayed (?:BO|GROUP)_DESTROY failed|'
    r'RPC timeout|Oops:|Kernel panic|BUG:|WARNING:|Group submit fence|job timeout|'
    r'gpu fault|translation fault|CSG \d+ update request timedout|FW ping timeout|'
    r'Out of memory|invoked oom-killer|vkWaitForFences failed|vkCreateDevice failed|'
    r'MESA: error|panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|'
    r'DRM_IOCTL_PANTHOR_VM_BIND failed|DUAL_MODEL_RESULT=FAIL', re.I)

def command(argv, **kwargs):
    return subprocess.run(argv, check=True, **kwargs)

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024*1024), b''): h.update(chunk)
    return h.hexdigest()

def write_json(path, data):
    path.write_text(json.dumps(data, indent=2)+'\n')

def frequencies():
    for policy in Path('/sys/devices/system/cpu/cpufreq').glob('policy*'):
        (policy/'scaling_governor').write_text('performance')
        (policy/'scaling_max_freq').write_text('1800000')
        (policy/'scaling_min_freq').write_text('1800000')
    gpu = Path('/sys/class/devfreq/fb000000.gpu')
    (gpu/'governor').write_text('userspace')
    (gpu/'userspace/set_freq').write_text('600000000')
    return dict(cpu_khz=[int((p/'scaling_cur_freq').read_text()) for p in
                         Path('/sys/devices/system/cpu/cpufreq').glob('policy*')],
                gpu_requested_hz=int((gpu/'cur_freq').read_text()),
                gpu_clock_hz=int(Path('/sys/kernel/debug/clk/clk_gpu/clk_rate').read_text()),
                temperatures_millic={p.parent.name:int(p.read_text()) for p in
                                    Path('/sys/class/thermal').glob('thermal_zone*/temp')},
                online=Path('/sys/devices/system/cpu/online').read_text().strip())

def prepare(case, out):
    """Keep the trained 1170 model/library bytes; inject only this harness."""
    if case['kind'] == 'burst':
        cache = ROOT/'burst-rootfs-cache.ext4'
        if cache.exists():
            mnt = out/'cache-mount'
            mnt.mkdir()
            command(['mount', '-o', 'loop,rw', str(cache), str(mnt)])
            try:
                env = {key.upper(): case[key] for key in
                       ('kind','width','height','elements','iterations','groups','depth') if key in case}
                (mnt/'root/normal-formal.env').write_text(
                    ''.join(f'{k}={v}\n' for k, v in env.items()))
            finally:
                command(['umount', str(mnt)])
            record = dict(rootfs=dict(path=str(cache), sha256=digest(cache),
                                      size_bytes=cache.stat().st_size,
                                      stack_id='normal-vm-kvm-opt12-r13', read_only=True,
                                      capabilities=['glmark2-shaders', 'gles']))
            record['env'] = env
            write_json(out/'prepared-rootfs.json', record['rootfs'])
            link = out/'burst-rootfs-link.ext4'
            link.symlink_to(cache)
            return link, record
    target = out/'rootfs.partial'
    command(['cp', '--reflink=auto', '--sparse=always',
             str(OLD/'firecracker-bins/rootfs/rootfs-panfrost.ext4'), str(target)])
    source_mount, target_mount = out/'source', out/'target'
    source_mount.mkdir(); target_mount.mkdir()
    source_live = target_live = False
    record = {}
    try:
        command(['mount', '-o', 'loop,ro', str(BASE), str(source_mount)])
        source_live = True
        command(['mount', '-o', 'loop,rw', str(target), str(target_mount)])
        target_live = True
        root = target_mount/'root'
        # Graphics and ncnn payloads in the trained baseline are authoritative.
        for name in ('ncnn/libs', 'glmark2'):
            source = source_mount/'root'/name
            if source.is_dir():
                shutil.copytree(source, root/name, dirs_exist_ok=True, symlinks=True)
        shutil.copy2(ROOT/'formal-guest.sh', root/'gpu-smoke.sh')
        os.chmod(root/'gpu-smoke.sh', 0o755)
        shutil.copy2(OLD/'tests/gpu-compute-smoke/init', target_mount/'init')
        os.chmod(target_mount/'init', 0o755)
        worker = ASSETS/'dual-model-bench'
        shutil.copy2(worker, root/'dual-model-bench')
        os.chmod(root/'dual-model-bench', 0o755)
        record['worker_sha256'] = digest(worker)
        if case['kind'] == 'model':
            for suffix in ('param', 'bin'):
                model = source_mount/'root/ncnn/models'/f'{case["model"]}-trained.{suffix}'
                if not model.is_file() and case['model'] == 'resnet20':
                    model = ASSETS/'assets'/f'resnet20.ncnn.{suffix}'
                if not model.is_file(): raise RuntimeError(f'model missing: {model}')
                shutil.copy2(model, root/f'normal-model.{suffix}')
                record[f'{suffix}_sha256'] = digest(model)
            for seed in range(2):
                reference = root/f'normal-reference-{seed}.bin'
                if reference.exists(): reference.unlink()
                env = dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin', LD_LIBRARY_PATH='/root/ncnn/libs', GPU_BENCH_WIDTH=str(case['width']),
                           GPU_BENCH_HEIGHT=str(case['height']), GPU_BENCH_CHANNELS='3',
                           GPU_BENCH_SEED=str(seed), GPU_BENCH_EXPECT_ELEMENTS=str(case['elements']),
                           GPU_BENCH_CLASSIFICATION='1', GPU_BENCH_REFERENCE_ONLY='1',
                           GPU_BENCH_REFERENCE=f'/root/normal-reference-{seed}.bin')
                argv = ['chroot', str(target_mount), '/root/dual-model-bench',
                        '/root/normal-model.param', '/root/normal-model.bin', '0', '1']
                generated = subprocess.run(argv, env=env, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True, timeout=600)
                (out/f'reference-{seed}.log').write_text(generated.stdout)
                if generated.returncode: raise RuntimeError(f'reference {seed} generation failed')
                match = re.search(r'DUAL_REFERENCE result=PASS outputs=(\d+) elements=(\d+) digest=([0-9a-f]{16}) cpu_or_read_ns=(\d+) generated=1', generated.stdout)
                if not match or match[3] != case['digests'][seed]:
                    raise RuntimeError(f'reference {seed} digest mismatch')
                record[f'reference_{seed}_sha256'] = digest(reference)
                record[f'reference_{seed}_digest'] = match[3]
        elif case['kind'] == 'burst':
            if not BURST_WORKER.is_file(): raise RuntimeError(f'burst worker missing: {BURST_WORKER}')
            shutil.copy2(BURST_WORKER, root/'persistent-compute')
            (root/'persistent-compute').chmod(0o755)
            record['worker_sha256'] = digest(root/'persistent-compute')
        (root/'gpu-smoke.env').write_text('GPU_SMOKE_AFTER_RUN=shell\n')
        env = {key.upper(): case[key] for key in ('kind','width','height','elements','iterations','groups','depth') if key in case}
        (root/'normal-formal.env').write_text(''.join(f'{k}={v}\n' for k,v in env.items()))
        libs = root/'ncnn/libs/libvulkan_panfrost.so'
        if libs.is_file(): record['vulkan_sha256'] = digest(libs)
        record['glmark_sha256'] = digest(root/'glmark2/bin/glmark2-es2-null-noop')
        command(['sync', '-f', str(target_mount)])
    finally:
        if target_live: command(['umount', str(target_mount)])
        if source_live: command(['umount', str(source_mount)])
    sha256 = digest(target)
    image = out/f'{out.name.lower()}-{sha256[:12]}.ext4'
    target.rename(image)
    record['rootfs'] = dict(path=str(image), sha256=sha256, size_bytes=image.stat().st_size,
                            stack_id='normal-vm-kvm-opt12-r7', read_only=True,
                            capabilities=(['glmark2-shaders', 'gles'] if case['kind']=='graphics'
                                          else ['trained-weights', 'panvk', 'ncnn-libs']))
    write_json(out/'prepared-rootfs.json', record['rootfs'])
    if case['kind'] == 'burst':
        cache = ROOT/'burst-rootfs-cache.ext4'
        if cache.exists():
            cache.unlink()
        image.rename(cache)
        record['rootfs']['path'] = str(cache)
        write_json(out/'prepared-rootfs.json', record['rootfs'])
        link = out/'burst-rootfs-link.ext4'
        link.symlink_to(cache)
        return link, record
    return image, record


def parse_dual(log, case, seed):
    text = log.replace('\r', '').replace('\x00', '')
    if re.search(r'DUAL_MODEL_RESULT=FAIL|vkWaitForFences failed|MESA: error|panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|DRM_IOCTL_PANTHOR_VM_BIND failed', text):
        raise RuntimeError('worker or GPU failure')
    def one(pattern):
        rows = re.findall('^' + pattern + '$', text, re.M)
        if len(rows) != 1: raise RuntimeError('missing/ambiguous marker: ' + pattern)
        return rows[0]
    one(r'DUAL_MODEL_RESULT=PASS reference=CPU all_outputs=1 scope=NUMERICAL_EXECUTION_NOT_DATASET_ACCURACY')
    device = one(r'DUAL_DEVICE name=(.+) driver=(\S+) api=(\d+) precision=FP32 workers=1')
    if 'Mali-G610' not in device[0] or device[1] != 'panvk':
        raise RuntimeError('GPU identity mismatch')
    shape = one(r'DUAL_INPUT width=(\d+) height=(\d+) channels=(\d+) seed=(\d+) kind=(\S+)')
    if tuple(map(int, shape[:3])) != (case['width'], case['height'], 3) or int(shape[3]) != seed:
        raise RuntimeError('input shape/seed mismatch')
    reference = one(r'DUAL_REFERENCE result=PASS outputs=(\d+) elements=(\d+) digest=([0-9a-f]{16}) cpu_or_read_ns=(\d+) generated=(\d+)')
    if int(reference[1]) != case['elements'] or int(reference[4]) != 0:
        raise RuntimeError('reference provenance/elements mismatch')
    if reference[2] != case['digests'][seed]:
        raise RuntimeError('reference digest mismatch')
    outputs = re.findall(r'^DUAL_OUTPUT name=(\S+) w=(\d+) h=(\d+) d=(\d+) c=(\d+) elements=(\d+)$', text, re.M)
    if len(outputs) != int(reference[0]) or len({o[0] for o in outputs}) != len(outputs):
        raise RuntimeError('output set mismatch')
    if sum(int(o[5]) for o in outputs) != int(reference[1]):
        raise RuntimeError('output element count mismatch')
    if any(math.prod(map(int, o[1:5])) != int(o[5]) for o in outputs):
        raise RuntimeError('output shape mismatch')
    warmup = one(r'DUAL_WARMUP iterations=(\d+) ns=(\d+)')
    if int(warmup[0]) != 5: raise RuntimeError('warmup count mismatch')
    hot = one(r'DUAL_HOT_BATCH iterations=(\d+) wall_ns=(\d+) validation_ns=(\d+) pid=(\d+)')
    n = case['iterations']
    if int(hot[0]) != n or int(hot[1]) <= 0: raise RuntimeError('hot batch mismatch')
    samples = [dict(zip(('index', 'start_ns', 'end_ns', 'validation_ns'), map(int, row)))
               for row in re.findall(r'^DUAL_SAMPLE index=(\d+) start_ns=(\d+) end_ns=(\d+) validation_ns=(\d+)$', text, re.M)]
    if [s['index'] for s in samples] != list(range(n)): raise RuntimeError('sample sequence mismatch')
    if any(s['end_ns'] <= s['start_ns'] for s in samples): raise RuntimeError('sample time mismatch')
    if any(b['start_ns'] < a['end_ns'] + a['validation_ns'] for a, b in zip(samples, samples[1:])):
        raise RuntimeError('sample overlap')
    if sum(s['validation_ns'] for s in samples) != int(hot[2]): raise RuntimeError('validation sum mismatch')
    if samples[-1]['end_ns'] + samples[-1]['validation_ns'] - samples[0]['start_ns'] > int(hot[1]):
        raise RuntimeError('sample window exceeds hot batch')
    timing = one(r'DUAL_TIMING count=(\d+) mean_ns=([\d.]+) p50_ns=(\d+) p95_ns=(\d+) outputs=(\d+) elements=(\d+)')
    ordered = sorted(s['end_ns'] - s['start_ns'] for s in samples)
    p50, p95 = ordered[(n + 1) // 2 - 1], ordered[(95 * n + 99) // 100 - 1]
    if tuple(map(int, (timing[0], timing[2], timing[3], timing[4], timing[5]))) != (n, p50, p95, len(outputs), case['elements']):
        raise RuntimeError('timing summary mismatch')
    mean = sum(ordered) / n
    if abs(float(timing[1]) - mean) > 0.01: raise RuntimeError('mean mismatch')
    return dict(device=device[0], count=n, mean_ms=mean / 1e6, p50_ms=p50 / 1e6,
                p95_ms=p95 / 1e6, internal_hot_wall_s=int(hot[1]) / 1e9,
                validation_s=int(hot[2]) / 1e9, reference_digest=reference[2],
                outputs=len(outputs), elements=int(reference[1]), samples=samples)

def percentile(values, p):
    assert values
    return sorted(values)[math.ceil(p * len(values)) - 1]

def parse_compute(text, definition, backend):
    text = text.replace('\r', '').replace('\x00', '')
    assert backend in ('native', 'shared', 'system', 'virgl')
    assert text.count('COMPUTE_CONTROL_RESULT=PASS') == 1
    assert not re.search(r'EXPERIMENT_(?:FAILURE|NUMERICAL_FAIL|SHADER_FAIL)|COMPUTE_CONTROL_RESULT=FAIL|'
                         r'panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|MESA: error|'
                         r'BUG:|Oops:|Kernel panic|Out of memory', text)
    devices = re.findall(r'^EXPERIMENT_DEVICE=(.+) version=(.+)$', text, re.M)
    assert len(devices) == 1
    renderer, version = devices[0]
    assert 'Mali-G610' in renderer and not re.search(r'llvmpipe|softpipe|swiftshader', renderer, re.I)
    assert ('virgl' in renderer.lower()) == (backend == 'virgl')
    raw = re.findall(r'^EXPERIMENT_RESULT=(\{[^\n]+\})$', text, re.M)
    assert len(raw) == 1
    result = json.loads(raw[0], parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    assert result['status'] == 'PASS' and result['kernel'] == 'gemm'
    assert result['completion_api'] == 'GLES3_FENCE'
    n, groups, depth, warmup = (definition[k] for k in ('size', 'groups', 'depth', 'iterations'))
    warmup = 5
    assert n in (128, 256, 512, 1024) and depth in (1, 2, 4, 8, 16, 32)
    assert 1 <= groups <= 65536 and 0 <= warmup <= 100
    assert (result['size'], result['width'], result['height'], result['channels'],
            result['loops'], result['batch'], result['warmup']) == (n, n, n, 1, groups, depth, warmup)
    assert result['checked_values'] == (groups + warmup) * depth * n * n
    assert result['output_bytes'] == n * n * 16 * depth
    assert math.isfinite(result['max_abs']) and result['max_abs'] >= 0
    samples, split, timeline = (result[k] for k in ('samples_ns', 'submit_finish_ns', 'group_timeline_ns'))
    assert len(samples) == len(split) == len(timeline) == groups
    durations, submit_fence = [], []
    previous_end = 0
    for phases, parts, stamps in zip(samples, split, timeline):
        assert len(phases) == 3 and len(parts) == len(stamps) == 2
        assert all(type(x) is int and x > 0 for x in phases + parts + stamps)
        execute, readback, validate = phases
        assert sum(parts) == execute
        start, end = stamps
        assert start >= previous_end and end > start
        assert end - start >= execute + readback + validate
        previous_end = end
        durations.append(end - start)
        submit_fence.append(execute)
    wall_ns = result['measured_window_ms'] * 1e6
    assert wall_ns > 0 and wall_ns + 1 >= timeline[-1][1] - timeline[0][0]
    assert wall_ns + 1 >= sum(durations)
    outputs = groups * depth
    return dict(status='PASS_VALIDATED_PERSISTENT_GLES_GEMM', backend=backend,
                renderer=renderer, version=version, definition=definition,
                outputs=outputs, checked_values=result['checked_values'],
                local_hot_wall_seconds=wall_ns / 1e9,
                checked_outputs_per_second=outputs * 1e9 / wall_ns,
                accumulated_submit_fence_outputs_per_second=outputs * 1e9 / sum(submit_fence),
                accumulated_submit_fence_scope='Excludes between-group readback/validation; not whole-application wall throughput',
                group_p50_ms=percentile(durations, .50) / 1e6,
                group_p95_ms=percentile(durations, .95) / 1e6,
                group_latency_scope='First submit through last readback/CPU validation; actual local intervals, includes pauses',
                samples_ns=samples, submit_finish_ns=split, group_timeline_ns=timeline,
                max_abs=result['max_abs'])

def parse_burst(log, case, seed):
    row = parse_compute(log, case, 'shared')
    assert row['max_abs'] == 0, row['max_abs']
    return dict(device=row['renderer'], count=row['outputs'],
                mean_ms=row['group_p50_ms'], p50_ms=row['group_p50_ms'],
                p95_ms=row['group_p95_ms'],
                internal_hot_wall_s=row['local_hot_wall_seconds'],
                validation_s=0.0, reference_digest='gemm-max-abs-0',
                outputs=row['outputs'], elements=row['checked_values'],
                samples=row['samples_ns'],
                checked_outputs_per_second=row['checked_outputs_per_second'],
                max_abs=row['max_abs'])

def trial(name, case, clear, out):
    out.mkdir(parents=True, exist_ok=False)
    result = dict(name=name, definition=case, clear_reused_bo=clear, profile=0,
                  status='PREPARING', command=[], exit_codes={})
    processes, descriptors, logs = {}, {}, {}
    rootfs = None
    def save(): write_json(out/'summary.json', result)
    def text(role):
        path = out/f'{role}.log'
        return path.read_text(errors='replace') if path.is_file() else ''
    def wait_for(marker, roles, seconds=900):
        deadline = time.monotonic()+seconds
        pending = set(roles)
        while pending:
            for role in list(pending):
                log = text(role)
                if marker in log:
                    pending.remove(role)
                elif ('NORMAL_WORKLOAD_RC=' in log or 'GPU_SMOKE_RESULT=FAIL' in log or processes[role].poll() is not None or
                      FAILURE_PATTERN.search(log)):
                    raise RuntimeError(f'{role} stopped before {marker}')
            if time.monotonic() > deadline: raise RuntimeError(f'timeout {marker}: {pending}')
            if pending: time.sleep(.005)
    def send(roles, message):
        for role in roles: os.write(descriptors[role], (message+'\n').encode())
    def launch(role, config, cpu):
        cfg = out/f'{role}.json'; write_json(cfg, config)
        fifo = out/f'{role}.input'; os.mkfifo(fifo)
        fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK); descriptors[role] = fd
        log = (out/f'{role}.log').open('wb'); logs[role] = log
        argv = ['taskset','-c',str(cpu),str(BIN/'bin/firecracker'),'--no-api',
                '--no-seccomp','--config-file',str(cfg)]
        result['command'].append(argv)
        process = subprocess.Popen(argv, stdin=fd, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True, close_fds=True)
        processes[role] = process
        (out/f'{role}.pid').write_text(str(process.pid)+'\n')
        # Match frozen 1170: VCPU on its assigned core, VMM IO on CPU0.
        deadline = time.monotonic()+15
        while time.monotonic() < deadline:
            tasks = list(Path(f'/proc/{process.pid}/task').glob('*'))
            if any((t/'comm').read_text().startswith('fc_vcpu') for t in tasks):
                affinity = []
                for task in tasks:
                    title = (task/'comm').read_text().strip()
                    os.sched_setaffinity(int(task.name), {cpu if title.startswith('fc_vcpu') else 0})
                    affinity.append(dict(tid=int(task.name),name=title,cpus=sorted(os.sched_getaffinity(int(task.name)))))
                result.setdefault('affinity', {})[role] = affinity
                return
            if process.poll() is not None: raise RuntimeError(f'{role} launch failed')
            time.sleep(.01)
        raise RuntimeError(f'{role}: VCPU thread not found')
    def config(image, rootfs, memory, args, passthrough=False):
        return {'boot-source': {'kernel_image_path': str(image), 'boot_args': args},
                'drives':[dict(drive_id='rootfs',path_on_host=str(rootfs),
                               is_root_device=False,is_read_only=True)],
                'machine-config':dict(vcpu_count=1,mem_size_mib=memory,
                                      cpu_template=None,gpu_passthrough=passthrough)}
    save()
    try:
        rootfs, identities = prepare(case, out)
        result['input_hashes'] = identities
        result['input_hashes'].update({str(p):digest(p) for p in (
            BIN/'kernels/normal/proxy/Image',BIN/'kernels/normal/client/Image',
            BIN/'bin/firecracker',ROOT/'formal-guest.sh',ROOT/'formal-remote.py')})
        result['frequencies_before'] = frequencies()
        common = 'console=ttyS0 quiet loglevel=3 root=/dev/vda ro rootfstype=ext4 panic=-1 '
        proxy_args = common+'init=/bin/sh cma=36M swiotlb=8192 realm_xshm.vmid=0 realm_xshm.provider=1 realm_xshm.channels=2 realm_xshm.channel=1 realm_xshm.pages=2049'
        launch('proxy', config(BIN/'kernels/normal/proxy/Image', PROXY_ROOTFS, 308, proxy_args, True), 1)
        time.sleep(8)
        send(['proxy'], 'mount -t sysfs sysfs /sys')
        count = 1 if name.startswith('720p') else 2
        roles = [f'client{i}' for i in range(count)]
        for i, role in enumerate(roles):
            args = common+f'init=/init cma=0 swiotlb=8192 gpu_smoke_seed={i} gpu_smoke_after_run=shell realm_xshm.vmid={i+1} realm_xshm.provider=0 realm_xshm.window=0x24000000 realm_xshm.pages=2049 realm_gpu.clear_reused_bo={clear} realm_gpu.bo_stats=0 panthor_client.private_stats=0 client_comm_vmshm.rpc_stats=0'
            launch(role, config(BIN/'kernels/normal/client/Image', rootfs, case['memory'], args), i+2)
        result['status'] = 'RUNNING'; save()
        is_workload = case['kind'] in ('model', 'detection', 'burst')
        if case['kind'] == 'burst':
            ready = 'READY pid='
            done = 'DONE status=0'
            start_message = 'START'
        elif is_workload:
            ready = 'DUAL_CONTROL_READY'
            done = 'DUAL_CONTROL_DONE status=0'
            start_message = 'DUAL_CONTROL_START'
        else:
            ready = 'NORMAL_GRAPHICS_READY'
            done = 'NORMAL_GRAPHICS_DONE rc=0'
            start_message = 'NORMAL_GRAPHICS_START'
        wait_for(ready, roles)
        start = time.monotonic_ns()
        send(roles, start_message)
        if case['kind'] == 'burst':
            wait_for(done, roles, seconds=3600)
            send(roles, 'CLEANUP')
            wait_for('COMPUTE_CONTROL_RESULT=PASS', roles, seconds=120)
        else:
            wait_for(done, roles, seconds=3600)
        end = time.monotonic_ns()
        result['hot_wall_s'] = (end-start)/1e9
        result['hot_start_host_ns'] = start; result['hot_end_host_ns'] = end
        if case['kind'] in ('model', 'detection'):
            send(roles, 'DUAL_CONTROL_REPORT')
            wait_for('DUAL_CONTROL_REPORTED', roles)
            send(roles, 'DUAL_CONTROL_CLEANUP')
        wait_for('NORMAL_WORKLOAD_RC=0', roles)
        send(['proxy'], "for parameter in /sys/module/panthor/parameters/submit_stats /sys/module/panthor/parameters/job_irq_stats /sys/module/panthor_proxy/parameters/rpc_stats; do echo NORMAL_PROXY_PROFILE parameter=$parameter value=$(cat $parameter); done; dmesg; printf 'NORMAL_PROXY_%s\\n' DMESG_DONE")
        wait_for('NORMAL_PROXY_DMESG_DONE', ['proxy'], seconds=30)
        result['clients'] = []
        for i, role in enumerate(roles):
            log = text(role)
            if f'NORMAL_CLEAR_REUSED_BO={"Y" if clear else "N"}' not in log: raise RuntimeError('clear semantics mismatch')
            for parameter in ('realm_gpu/parameters/bo_stats','panthor_client/parameters/private_stats','client_comm_vmshm/parameters/rpc_stats'):
                if not re.search(r'NORMAL_PROFILE parameter=/sys/module/'+parameter+r' value=(?:0|N)$',log,re.M):
                    raise RuntimeError('profiling enabled or unverified: '+parameter)
            if FAILURE_PATTERN.search(log):
                raise RuntimeError(f'{role}: driver failure in completed trial')
            if is_workload:
                if not re.search(r'^NORMAL_WORKER_RC=0$',log,re.M): raise RuntimeError('worker exit code missing/nonzero')
                metrics = (parse_burst(log, case, i) if case['kind']=='burst' else
                           parse_detection(log, case, i) if case['kind']=='detection' else
                           parse_dual(log, case, i))
                sample_path = out/f'{role}.samples.json'
                sample_path.write_text(json.dumps(metrics.pop('samples')) + '\n')
                metrics['samples_sha256'] = digest(sample_path)
                metrics['sample_file'] = str(sample_path)
                result['clients'].append(dict(client=i, **metrics))
            else:
                score = re.search(r'^GLMARK_SCORE=(\d+)$', log, re.M)
                scenes = re.search(r'^GLMARK_SCENES=(\d+)$', log, re.M)
                errors = re.search(r'^GLMARK_SUBMIT_ERRORS=(\d+)$', log, re.M)
                renderer = re.search(r'^GLMARK_RENDERER=(.+)$', log, re.M)
                size = re.search(r'^GLMARK_SIZE=(\d+x\d+)$', log, re.M)
                validation = re.search(r'^NORMAL_VALIDATION success=26 failure=1 unknown=6 rc=0$', log, re.M)
                if not all((score, scenes, errors, renderer, size, validation)): raise RuntimeError('graphics markers incomplete')
                if int(score[1])<=0 or int(scenes[1]) != 33 or int(errors[1]) != 0 or 'Mali-G610' not in renderer[1]: raise RuntimeError('graphics execution incomplete')
                if size[1] != f'{case["width"]}x{case["height"]}': raise RuntimeError('graphics size mismatch')
                if name.startswith('720p') and int(score[1]) < 1000: raise RuntimeError('720p admission below 1000')
                result['clients'].append(dict(client=i, score=int(score[1]), scenes=int(scenes[1]), renderer=renderer[1], size=size[1], validation='26/1/6'))
        if FAILURE_PATTERN.search(text('proxy')): raise RuntimeError('Proxy failure')
        for parameter in ('panthor/parameters/submit_stats','panthor/parameters/job_irq_stats','panthor_proxy/parameters/rpc_stats'):
            if not re.search(r'NORMAL_PROXY_PROFILE parameter=/sys/module/'+parameter+r' value=(?:0|N)$',text('proxy'),re.M):
                raise RuntimeError('Proxy profiling enabled or unverified: '+parameter)
        if is_workload:
            if result['hot_wall_s'] < max(c['internal_hot_wall_s'] for c in result['clients']): raise RuntimeError('Host timing excludes part of the hot batch')
            result['throughput_outputs_per_s']=len(roles)*case['iterations']/result['hot_wall_s']
        result['frequencies_after'] = frequencies()
        result['status'] = 'PASS'
    except Exception as error:
        result.update(status='FAIL',error=str(error))
    finally:
        for role in ('client0','client1','proxy'):
            process = processes.get(role)
            if not process: continue
            process.terminate()
            try: process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=30)
            result['exit_codes'][role] = process.returncode
        for stream in logs.values(): stream.close()
        for role, fd in descriptors.items():
            os.close(fd); (out/f'{role}.input').unlink()
        if rootfs is not None:
            rootfs.unlink()
        result['ended_host_ns'] = time.monotonic_ns(); save()
    print(json.dumps(dict(trial=name,status=result['status'],hot_wall_s=result.get('hot_wall_s'),error=result.get('error'))),flush=True)
    return result['status']=='PASS'

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--run-id',required=True)
    parser.add_argument('--qual-only',action='store_true')
    parser.add_argument('--qual-first',action='store_true'); args=parser.parse_args()
    out=ROOT/'log'/args.run_id; out.mkdir(parents=True,exist_ok=False)
    plan = [('B01-d1',CASES['B01-d1'],1), ('B01-d2',CASES['B01-d2'],1),
            ('B01-d4',CASES['B01-d4'],1), ('B01-d8',CASES['B01-d8'],1),
            ('B01-d16',CASES['B01-d16'],1), ('B01-d32',CASES['B01-d32'],1)]
    if args.qual_first:
        plan = [('C09-qual', dict(CASES['C09'],iterations=2),1)] + plan
    matrix={name:dict(status='NOT_RUN',clear_reused_bo=clear,definition=case) for name,case,clear in plan}
    write_json(out/'matrix.json',matrix)
    for name,case,clear in plan:
        ok=trial(name,case,clear,out/name)
        matrix[name]=json.loads((out/name/'summary.json').read_text())
        write_json(out/'matrix.json',matrix)
        if not ok: return 1
    return 0

if __name__=='__main__': raise SystemExit(main())
