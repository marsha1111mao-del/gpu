#!/usr/bin/env python3
"""Build an isolated single-Realm initrd from pinned experiment inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shlex
import stat
import subprocess

import burst
import models

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STATIC = ROOT / 'build/gpu-static-realm-nc'
DUAL = ROOT / 'build/gpu-dual-expanded-20261127'
OUT = ROOT / 'build/gpu-single-realm-passthrough-20261204'
MODULES = ('drm_exec', 'drm_gpuvm', 'drm_shmem_helper', 'gpu-sched', 'panthor')
BOOT = {
    'Image': (STATIC/'kernel/arch/arm64/boot/Image', '361e778ddc451d09380c38824c6060e0828c21c5ec9f5ee064b1575298d4371b'),
    'firecracker': (ROOT/'GPU-SFTP/firecracker-bins/bin/firecracker', '1da45f6ad565434ff4bef82f8e1c15faed17f940ae8297a7a05bfc7278be6b66'),
    'base-initrd': (STATIC/'measured-initrd.cpio', 'e26d68a06c4e3bac2e90d2e55945c53d7a94b8e8b55352d163c557f44dac6b8c'),
    'glmark': (DUAL/'persistent-glmark-accounting-v2/build/src/glmark2-es2-null', '27fd99e1ec96ac8244c423145ed360a2e2a34325843b380dd57dfbd7d8e8c435'),
}


def record(path):
    with path.open('rb') as f:
        return dict(path=str(path.relative_to(ROOT)), sha256=hashlib.file_digest(f, 'sha256').hexdigest(),
                    size_bytes=path.stat().st_size)


def checked(path, want):
    row = record(path)
    if row['sha256'] != want:
        raise ValueError(f'Byte identity mismatch: {path}')
    return row


def graphics(size, short=False):
    common = 'exec /tmp/bundle/glmark --frame-end finish --data-path /root/glmark2/share/glmark2'
    return ('#!/bin/sh\nset -eu\n'
            'export LD_LIBRARY_PATH=/root/glmark2/libs MESA_SHADER_CACHE_DISABLE=true '
            'EGL_PLATFORM=surfaceless XDG_RUNTIME_DIR=/tmp/runtime-root\n'
            f'if [ "$1" = prepare ]; then {common} --off-screen=1 --size 800x600 --validate; fi\n'
            f'{common} --off-screen=3 --size {size}'
            + (' --benchmark terrain:duration=1' if short else '') + '\n').encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    family = parser.add_mutually_exclusive_group()
    family.add_argument('--models', action='store_true', help='Include the pinned classification and detection inputs')
    family.add_argument('--burst', action='store_true', help='Include the pinned B01 GEMM128 worker')
    args = parser.parse_args()
    out = (args.output or OUT/(models.MODEL_BUNDLE if args.models else burst.BUNDLE if args.burst else 'graphics-v1')).resolve()
    if not out.is_relative_to(OUT):
        parser.error(f'output must be under {OUT}')
    inputs = {name: checked(path, sha) for name, (path, sha) in BOOT.items()}
    tool = runpy.run_path(str(ROOT/'scripts/run/run-guest-iommu-probe.py'))
    original = tool['parse_newc_entries'](BOOT['base-initrd'][0].read_bytes())
    expected = {name+'.ko' for name in MODULES} | {'dev', 'dev/console'}
    entries = [(fields, name.removeprefix('./').lstrip('/'), data) for fields, name, data in original]
    found = {name for _, name, _ in entries if name in expected}
    if found != expected:
        raise ValueError(f'Existing initrd lacks: {expected - found}')
    out.mkdir(parents=True)
    compile_cmd = ['aarch64-linux-gnu-gcc', '-static', '-O2', '-Wall', '-Wextra', '-Werror',
                   str(HERE/'guest.c'), '-o', str(out/'init')]
    if args.burst:
        compile_cmd.insert(1, '-DENABLE_BURST')
    if args.models:
        compile_cmd.insert(1, '-DENABLE_MODELS')
    subprocess.run(compile_cmd, check=True)
    new = [('init', (out/'init').read_bytes(), stat.S_IFREG | 0o755),
           ('bundle', b'', stat.S_IFDIR | 0o755),
           ('bundle/glmark', BOOT['glmark'][0].read_bytes(), stat.S_IFREG | 0o755)]
    for name, size, short in (('G01-qual', '1280x720', True), ('G01-720', '1280x720', False),
                              ('G01-1080', '1920x1080', False)):
        new.append((f'bundle/{name}.sh', graphics(size, short), stat.S_IFREG | 0o755))
    if args.models:
        model_inputs, model_entries = models.entries(DUAL, checked)
        inputs.update(model_inputs)
        new.extend(model_entries)
    if args.burst:
        burst_inputs, burst_entries = burst.entries(DUAL, checked)
        inputs.update(burst_inputs)
        new.extend(burst_entries)
    base = [(fields, name, data) for fields, name, data in entries if name in expected]
    for name, data, mode in new:
        base.append(([0x53520000 + len(base), mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0], name, data))
    stream = b''.join(tool['newc_raw_entry'](fields, name, data) for fields, name, data in base)
    stream += tool['newc_trailer']()
    stream += b'\0' * (-len(stream) % 4096)
    if [item[1:] for item in tool['parse_newc_entries'](stream)] != [item[1:] for item in base]:
        raise ValueError('initrd verification failed')
    (out/'initrd.cpio').write_bytes(stream)
    for name in ('Image', 'firecracker'):
        (out/name).write_bytes(BOOT[name][0].read_bytes())
    (out/'manifest.json').write_text(json.dumps(dict(inputs=inputs, build_command=compile_cmd,
        artifacts={name: record(out/name) for name in ('Image', 'firecracker', 'initrd.cpio')}), indent=2)+'\n')
    print(out/'manifest.json')


if __name__ == '__main__':
    main()
