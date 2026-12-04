"""Fixed input/count/oracle contract from the dual Client comparison."""
import json
from pathlib import Path
import stat

CLASSIFICATION = {
    'C01': ('mobilenetv2', 224, 1000, 200, ('0fcac7b56be82850', '72f095d4f68c9497')),
    'C02': ('squeezenet', 224, 1000, 200, ('961d2ae90895383d', '5b1f0dcc43726f38')),
    'C03': ('resnet50', 224, 1000, 20, ('8ebc2dfdbddf3d3c', '7adf4bad1f2eaedf')),
    'C04': ('resnet50', 448, 1000, 20, ('e42c8547a6f20047', '3b773c31260e41b8')),
    'C09': ('resnet20', 32, 10, 1000, ('ef6213176161d602', 'f9d3f2deca7492a7')),
}
DETECTION_DIGESTS = ('7ca25c6b4ab7f0fa', 'e261071f4a06d178')
MODEL_COUNTS = {key: (5, item[3]) for key, item in CLASSIFICATION.items()}
MODEL_COUNTS.update({'D01': (5, 50), 'C01-qual': (5, 2), 'D01-qual': (5, 2)})
MODEL_BUNDLE = 'models-v3'
MODEL_PINS = {
    'dual-model-bench': ('dual-model-bench', 'ae23294ad00d510746b9a68090439916ef47c456c6af52b6814c8343549d7873'),
    'squeezenet.param': ('models/squeezenet-torchvision/squeezenet.ncnn.param', '6544eb08611e7c5f00a8d8a4769fa61efd6331d18207a8b53b955f8e37234927'),
    'squeezenet.bin': ('models/squeezenet-torchvision/squeezenet.ncnn.bin', '062b00862b43abdd71bef38508cb9ea890c157c1b00a549aac1d341fd5a42864'),
    'resnet20.param': ('models/resnet20/resnet20.ncnn.param', 'd18a370e07cf06e5587655926cf1df5fb3d7287db440e536fc886580e4237706'),
    'resnet20.bin': ('models/resnet20/resnet20.ncnn.bin', 'a541cf0c7a428211a2a5cbc25592adedb68a13d4c757f2153f2b2736bd04cf8f'),
}
VULKAN = ('#!/bin/sh\nset -eu\n'
          'export LD_LIBRARY_PATH=/root/ncnn/libs NCNN_VULKAN_DRIVER=/root/ncnn/libs/libvulkan_panfrost.so '
          'MESA_SHADER_CACHE_DISABLE=true XDG_RUNTIME_DIR=/tmp/runtime-root GPU_BENCH_BACKEND=panvk\n'
          'export GPU_BENCH_SEED="$2"\n')


def script(case):
    warmup, iterations = MODEL_COUNTS[case]
    if case.startswith('D01'):
        return (VULKAN + 'if [ "$1" = prepare ]; then exit 0; fi\n'
                'export GPU_BENCH_WIDTH=640 GPU_BENCH_HEIGHT=640 GPU_BENCH_EXPECT_ELEMENTS=705600 '
                'GPU_BENCH_CLASSIFICATION=0 GPU_BENCH_FRAME_ROOT=/tmp/bundle GPU_BENCH_REFERENCE_ROOT=/tmp/bundle\n'
                f'exec /tmp/bundle/D01-worker /tmp/bundle/D01.param /tmp/bundle/D01.bin {warmup} {iterations}\n').encode()
    model, width, elements, _, _ = CLASSIFICATION[case.split('-')[0]]
    if model in ('mobilenetv2', 'resnet50'):
        param = f'/root/ncnn/models/{model}-trained.param'
        weights = f'/root/ncnn/models/{model}-trained.bin'
    else:
        param = f'/tmp/bundle/{model}.param'
        weights = f'/tmp/bundle/{model}.bin'
    common = f'exec /tmp/bundle/dual-model-bench {param} {weights}'
    return (VULKAN + f'export GPU_BENCH_WIDTH={width} GPU_BENCH_HEIGHT={width} '
            f'GPU_BENCH_EXPECT_ELEMENTS={elements} GPU_BENCH_CLASSIFICATION=1 '
            f'GPU_BENCH_REFERENCE="/tmp/reference-{case}-${{SR_CASE_ID}}-$2.bin"\n'
            f'if [ "$1" = prepare ]; then export GPU_BENCH_REFERENCE_ONLY=1; {common} 0 1; fi\n'
            f'{common} {warmup} {iterations}\n').encode()


def entries(dual, checked):
    registry = dual/'detection-v2-arm-qualified-cases.json'
    inputs = {'D01-input-manifest': checked(registry, 'c9af5da70d02b705d49e7a9b22d8b87f3af055b439737e99e46bbf2c8feee832')}
    detection = json.loads(registry.read_text())['cases']['D01']
    if tuple(detection['reference_digests']) != DETECTION_DIGESTS:
        raise ValueError('D01 reference mismatch')
    files = {name: (dual/path, sha) for name, (path, sha) in MODEL_PINS.items()}
    for name, key in (('D01-worker', 'worker'), ('D01.param', 'param'), ('D01.bin', 'weights'),
                      ('image-0.rgb', 'image-0'), ('image-1.rgb', 'image-1')):
        meta = detection['assets'][key]
        files[name] = Path(meta['path']), meta['sha256']
    for role, meta in detection['arm_references'].items():
        files[f'reference-{role}.bin'] = Path(meta['path']), meta['sha256']
    result = []
    for name, (path, sha) in files.items():
        inputs[name] = checked(path, sha)
        mode = 0o755 if name in ('dual-model-bench', 'D01-worker') else 0o644
        result.append((f'bundle/{name}', path.read_bytes(), stat.S_IFREG | mode))
    for case in MODEL_COUNTS:
        result.append((f'bundle/{case}.sh', script(case), stat.S_IFREG | 0o755))
    return inputs, result
