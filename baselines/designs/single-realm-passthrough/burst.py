"""B01: equal output count, varying submission depth, same whole-batch clock."""
import json
import math
import re
import stat

DEPTHS = {f'B01-d{depth}': depth for depth in (1, 2, 4, 8, 16, 32)}
COUNTS = {case: (5, 4096//depth) for case, depth in DEPTHS.items()}
BUNDLE = 'burst-v2'


def entries(dual, checked):
    worker = dual/'persistent-compute-v3/persistent-compute'
    inputs = {'burst-worker': checked(worker, '107cedb9c9293c9b4b8bfab3ee8927824692640641326c74eaf2047c8bd6aa38')}
    files = [('bundle/burst-worker', worker.read_bytes(), stat.S_IFREG | 0o755)]
    for name, depth in DEPTHS.items():
        warmup, groups = COUNTS[name]
        script = ('#!/bin/sh\nset -eu\n'
                  'if [ "$1" = prepare ]; then exit 0; fi\n'
                  'unset GPU_BENCH_CONTROL\n'
                  'export LD_LIBRARY_PATH=/root/glmark2/libs MESA_SHADER_CACHE_DISABLE=true '
                  'LIBGL_ALWAYS_SOFTWARE=0 XDG_RUNTIME_DIR=/tmp/runtime-root\n'
                  f'exec /tmp/bundle/burst-worker gemm 128 1 {warmup} {groups} {depth} 0\n')
        files.append((f'bundle/{name}.sh', script.encode(), stat.S_IFREG | 0o755))
    return inputs, files


def metrics(case, text, require):
    require(text.count('COMPUTE_CONTROL_RESULT=PASS') == 1 and
            not re.search(r'EXPERIMENT_(?:FAILURE|NUMERICAL_FAIL|SHADER_FAIL)|COMPUTE_CONTROL_RESULT=FAIL|'
                          r'panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|MESA: error', text),
            'Burst worker did not validate successfully')
    renderer, = re.findall(r'^EXPERIMENT_DEVICE=(.+) version=.+$', text, re.M)
    require('Mali-G610' in renderer and not re.search('llvmpipe|softpipe|swiftshader|virgl', renderer, re.I), renderer)
    raw, = re.findall(r'^EXPERIMENT_RESULT=(\{[^\n]+\})$', text, re.M)
    data = json.loads(raw)
    warmup, groups = COUNTS[case]
    depth, size = DEPTHS[case], 128
    require([data[key] for key in ('status', 'kernel', 'completion_api', 'width', 'height', 'channels', 'loops', 'batch', 'warmup')]
            == ['PASS', 'gemm', 'GLES3_FENCE', size, size, 1, groups, depth, warmup], 'Burst workload mismatch')
    require(data['checked_values'] == (groups+warmup)*depth*size*size and data['output_bytes'] == size*size*16*depth
            and math.isfinite(data['max_abs']), 'Burst oracle coverage mismatch')
    phases, split, timeline = (data[key] for key in ('samples_ns', 'submit_finish_ns', 'group_timeline_ns'))
    require(len(phases) == len(split) == len(timeline) == groups, 'Burst samples missing')
    require(all(len(t) == 2 and t[0] < t[1] and len(p) == 3 and len(s) == 2 and min(p+s) > 0
                and sum(s) == p[0] and t[1]-t[0] >= sum(p) for t, p, s in zip(timeline, phases, split)),
            'Burst phase clocks inconsistent')
    require(all(a[1] <= b[0] for a, b in zip(timeline, timeline[1:])), 'Burst timeline overlaps')
    wall = round(data['measured_window_ms']*1e6)
    require(wall+1 >= timeline[-1][1]-timeline[0][0], 'Burst samples outside hot wall')
    return dict(renderer=renderer, validation='PASS', app_hot_ns=wall, outputs=groups*depth,
                checked_values=data['checked_values'], depth=depth, group_timeline_ns=timeline,
                samples_ns=phases, submit_finish_ns=split)
