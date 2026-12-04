"""Admission and timing for one or two in-Realm GPU processes."""
import re

import burst
from models import CLASSIFICATION, DETECTION_DIGESTS, MODEL_COUNTS

KNOWN_FAILURE = '[function] fragment-complexity=medium:fragment-steps=5: Validation: Failure'
ERROR = r'panfrost_batch_submit failed|PANTHOR_BO_CREATE failed|MESA: error|Set up failed|Kernel panic|Out of memory'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def get_log(text, phase, role):
    start = f'SR_LOG_BEGIN {phase} {role}\n'
    end = f'\nSR_LOG_END {phase} {role}\n'
    require(text.count(start) == 1 and text.count(end) == 1, f'incomplete {phase} log for worker {role}')
    return text.split(start, 1)[1].split(end, 1)[0]


def graphics(case, prep, measured):
    expected = 1 if case == 'G01-qual' else 33
    size = '1920x1080' if case == 'G01-1080' else '1280x720'
    failures = [line.strip() for line in prep.splitlines() if 'Validation: Failure' in line]
    successes = prep.count('Validation: Success')
    unknown = prep.count('Validation: Unknown')
    require(failures in ([], [KNOWN_FAILURE]) and successes + len(failures) == 27 and unknown == 6,
            'graphics validation differs from the established 33-scene rule')
    require(not re.search(ERROR, prep + measured), 'graphics driver or application error')
    renderer, = re.findall(r'GL_RENDERER:\s*([^\n]+)', measured)
    require('Mali-G610' in renderer and not re.search('llvmpipe|softpipe|swiftshader', renderer, re.I), renderer)
    require(re.findall(r'Surface Size:\s*(\d+x\d+)', measured) == [size], 'wrong surface size')
    require(measured.count('GLMARK_CONTROL_RESULT=PASS') == 1, 'glmark controller did not pass')
    score, = re.findall(r'glmark2 Score:\s*(\d+)', measured)
    hot, = map(int, re.findall(r'^GLMARK_HOT_BATCH wall_ns=(\d+)$', measured, re.M))
    rows = re.findall(r'^GLMARK_SCENE_ACCOUNTING index=(\d+) scene=(\S+) frames=(\d+) elapsed_ns=(\d+) clock_resolution_us=1$', measured, re.M)
    require([int(i) for i, *_ in rows] == list(range(1, expected+1)), 'missing measured scene counters')
    scenes = [dict(scene=scene, frames=int(frames), elapsed_ns=int(elapsed)) for _, scene, frames, elapsed in rows]
    require(all(row['frames'] > 0 and row['elapsed_ns'] > 0 for row in scenes), 'nonpositive scene counter')
    return dict(score=int(score), renderer=renderer, size=size, app_hot_ns=hot,
                validation=[successes, len(failures), unknown],
                actual_frames=sum(row['frames'] for row in scenes), scenes=scenes)


def model(case, role, pid, prep, text):
    warmup, iterations = MODEL_COUNTS[case]
    require(not re.search(ERROR + r'|DUAL_(?:MODEL|SEQUENCE)_RESULT=FAIL|vkWaitForFences failed', prep + text),
            'GPU model execution error')
    (renderer, driver), = re.findall(r'^DUAL_DEVICE name=(.+) driver=(\S+)(?: api=\d+)? precision=FP32 workers=1$', text, re.M)
    require('Mali-G610' in renderer and 'panvk' in driver.lower(), 'PanVK hardware not confirmed')
    require(re.findall(r'^DUAL_WARMUP iterations=(\d+) ns=\d+$', text, re.M) == [str(warmup)], 'wrong warmup')
    (count, wall, validation, measured_pid), = [tuple(map(int, row)) for row in
        re.findall(r'^DUAL_HOT_BATCH iterations=(\d+) wall_ns=(\d+) validation_ns=(\d+) pid=(\d+)$', text, re.M)]
    require(count == iterations and measured_pid == pid and wall > validation >= 0, 'invalid model hot batch')
    if case.startswith('D01'):
        require(text.count('DUAL_SEQUENCE_RESULT=PASS raw_outputs=ALL cpu_nms=CHECKED input=RAW_RGB decode=OFFLINE batch_includes_oracle_validation=1') == 1,
                'tensor or NMS correctness not verified')
        require(re.findall(r'^DUAL_SEQUENCE_OPTIONS lightmode=(\d+) packing=(\d+) fp16_storage=(\d+) fp16_arithmetic=(\d+) fp16_uniform=(\d+) winograd=(\d+)$', text, re.M)
                == [('0', '0', '0', '0', '0', '1')], 'wrong D01 Vulkan options')
        refs = re.findall(r'^DUAL_SEQUENCE_REFERENCE image=(\d+) outputs=1 elements=705600 digest=([0-9a-f]{16}) generated=0 boxes=\d+$', text, re.M)
        require(refs == list(zip(('0', '1'), DETECTION_DIGESTS)), 'D01 reference digest or shape mismatch')
        columns = ('index', 'image', 'request_start_ns', 'request_end_ns', 'preprocess_ns', 'network_ns', 'postprocess_ns', 'validation_ns')
        request_start, request_end = 'request_start_ns', 'request_end_ns'
        pattern = 'DUAL_DETECT_SAMPLE'
    else:
        _, _, elements, _, digests = CLASSIFICATION[case.split('-')[0]]
        require('DUAL_REFERENCE_RESULT=PASS' in prep and text.count('DUAL_MODEL_RESULT=PASS reference=CPU all_outputs=1') == 1,
                'model did not validate all outputs')
        refs = re.findall(r'^DUAL_REFERENCE result=PASS outputs=1 elements=(\d+) digest=([0-9a-f]{16}) cpu_or_read_ns=\d+ generated=0$', text, re.M)
        require(refs == [(str(elements), digests[role])], 'classification reference digest or shape mismatch')
        columns = ('index', 'start_ns', 'end_ns', 'validation_ns')
        request_start, request_end = 'start_ns', 'end_ns'
        pattern = 'DUAL_SAMPLE'
    pattern += ' ' + ' '.join(name + r'=(\d+)' for name in columns)
    samples = [dict(zip(columns, map(int, row))) for row in re.findall('^'+pattern+'$', text, re.M)]
    require([row['index'] for row in samples] == list(range(iterations)), 'missing or duplicate formal model samples')
    require(all(row[request_start] < row[request_end] for row in samples), 'nonpositive request timing')
    if case.startswith('D01'):
        require(all(row['image'] == (row['index']+role)%2 and row['network_ns'] > 0 and
                    row[request_end]-row[request_start] == row['preprocess_ns']+row['network_ns']+row['postprocess_ns']
                    for row in samples), 'D01 request phase mismatch')
    require(sum(row['validation_ns'] for row in samples) == validation, 'validation wall mismatch')
    require(samples[-1][request_end] + samples[-1]['validation_ns'] - samples[0][request_start] <= wall,
            'samples fall outside the measured batch')
    return dict(renderer=renderer, backend=driver, reference_digests=[row[1] for row in refs],
                app_hot_ns=wall, samples=samples, outputs=iterations, validation='PASS')


def parse_case(text, names):
    text = text.replace('\r', '').replace('\0', '')
    release, = map(int, re.findall(r'^SR_RELEASE_NS=(\d+)$', text, re.M))
    timing = re.findall(r'^SR_TIMING role=(\d+) spawn_ns=(\d+) done_ns=(\d+)$', text, re.M)
    ready = sorted(re.findall(r'^SR_READY role=(\d+) pid=(\d+) warmup=(\d+) iterations=(\d+)$', text, re.M))
    exits = re.findall(r'^SR_WORKER_EXIT role=(\d+) rc=(\d+)$', text, re.M)
    require(exits == [(str(i), '0') for i in range(len(names))], 'worker exits were not all zero')
    require(len(timing) == len(ready) == len(names), 'wrong number of workers')
    require(len({row[1] for row in ready}) == len(names), 'worker PIDs are not distinct')
    rows = []
    for role, case in enumerate(names):
        index, spawn, done = map(int, timing[role])
        ready_role, pid, warmup, iterations = map(int, ready[role])
        require(index == ready_role == role and spawn < release < done, 'invalid clock or role')
        require((warmup, iterations) == MODEL_COUNTS.get(case, burst.COUNTS.get(case, (0, 1))), 'wrong workload count')
        prep, measure = (get_log(text, phase, role) for phase in ('prepare', 'measure'))
        if case in MODEL_COUNTS:
            row = model(case, role, pid, prep, measure)
        elif case in burst.COUNTS:
            row = burst.metrics(case, measure, require)
        else:
            row = graphics(case, prep, measure)
        rows.append(dict(row, case=case, pid=pid, role=role, spawn_ns=spawn, done_ns=done,
                         elapsed_ns=done-release))
    end = max(row['done_ns'] for row in rows)
    wall = end-release
    result = dict(workers=rows, release_ns=release, hot_wall_ns=wall, cold_wall_ns=end-min(row['spawn_ns'] for row in rows))
    if any('actual_frames' in row for row in rows):
        result['aggregate_frames_per_second'] = sum(row.get('actual_frames', 0) for row in rows)*1e9/wall
    if any('outputs' in row for row in rows):
        result['aggregate_outputs_per_second'] = sum(row.get('outputs', 0) for row in rows)*1e9/wall
    return result
