#!/usr/bin/env python3
"""Assemble retained-native handoff payloads from verified local build receipts.

No board writes, rootfs copies, kernel builds or performance experiments.
The default rootfs/model provenance is the recorded trained-workload adapter.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT/'build/system-realm-persistent-20261127'


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def receipt(path, status):
    result=json.loads(path.read_text())
    if result['status']!=status:
        raise ValueError(f'Build not accepted: {path}: {result["status"]}')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--build-dir',default=DEFAULT,type=Path)
    parser.add_argument('--warmup',type=int,default=5)
    parser.add_argument('--iterations',type=int,default=200)
    args=parser.parse_args()
    if not 0<=args.warmup<=100 or not 1<=args.iterations<=1000:
        parser.error('Warmup/iterations outside supported bounds')
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    build=args.build_dir.resolve()
    guest=receipt(build/'guest-build.json','PASS_GUEST_ARM64_BUILD_NOT_DEPLOYED')
    vmm=receipt(build/'vmm-build.json','PASS_VMM_ARM64_BUILD_NOT_DEPLOYED')
    worker=receipt(build/'worker-build.json','PASS_PERSISTENT_WORKER_ARM64_BUILD_NOT_RUN')
    host=receipt(build/'host-build.json','PASS_HOST_ARM64_BUILD_NOT_DEPLOYED')
    rmm=receipt(build/'rmm-build.json','PASS_RMM_ARM64_BUILD_NOT_DEPLOYED')
    for path,sha in guest['outputs'].items():
        if digest(path)!=sha:raise ValueError(f'Guest build output changed: {path}')
    if digest(vmm['binary'])!=vmm['sha256'] or digest(host['image'])!=host['image_sha256'] or digest(rmm['elf'])!=rmm['sha256']:
        raise ValueError('Stack output changed')
    if digest(build/'trained-model-check')!=worker['sha256']:
        raise ValueError('Worker output changed')
    checks=[(ROOT/'Linux-Guest-GPU',guest['source_hashes']),
            (ROOT/'Linux-Host-GPU',host['source_hashes']),
            (ROOT/'opencca/tf-rmm',rmm['source_hashes']),
            (ROOT/'firecracker/Firecracker-CCA-MZH',vmm['sources'])]
    for base,hashes in checks:
        for name,sha in hashes.items():
            if digest(base/name)!=sha:raise ValueError(f'Source changed since build: {base/name}')
    adapter=ROOT/'build/gpu-wc-handoff-20261119/adapters'
    base=adapter/'native-wc/trained.cpio'
    pin=json.loads((adapter/'source-manifest.json').read_text())['prepared_sha256']['native-wc/trained.cpio']
    if digest(base)!=pin:raise ValueError('Pinned base initrd changed')
    codec_source=ROOT/'build/gpu-timeslice-20261114/prepare-ml-matrix.py'
    functions=[n for n in ast.parse(codec_source.read_text()).body
               if isinstance(n,ast.FunctionDef) and n.name in ('pack','unpack')]
    codec={};exec(compile(ast.Module(body=functions,type_ignores=[]),str(codec_source),'exec'),codec)
    entries=codec['unpack'](base.read_bytes())
    entries=[(n,d,m) for n,d,m in entries if not n.endswith('.ko') and n not in ('init','lease-system','lease-client')]
    commands=[];programs={}
    sources={
        'init':ROOT/'GPU-SFTP/tests/realm-xshm/init.c',
        'lease-native-client':ROOT/'GPU-SFTP/tests/gpu-system-realm/lease-init.c',
        'native-client':ROOT/'GPU-SFTP/tests/gpu-system-realm/native-client.c',
        'native-system':ROOT/'GPU-SFTP/tests/gpu-system-realm/native-system.c',
    }
    try:
        for name,source in sources.items():
            command=[os.environ.get('CROSS_COMPILE','aarch64-linux-gnu-')+'gcc',
                     '-std=c11','-O2','-Wall','-Wextra','-Werror','-static',str(source),'-o',str(out/name)]
            with (out/(name+'-build.log')).open('w') as log:
                run=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT)
            commands.append({'command':command,'returncode':run.returncode,'source_sha256':digest(source)})
            if run.returncode:raise RuntimeError(f'Native program build failed: {name}')
            programs[name]=out/name
        guest_out=Path(next(path for path in guest['outputs'] if path.endswith('/arch/arm64/boot/Image'))).parents[3]
        programs.update({
            'drm_exec.ko':guest_out/'drivers/gpu/drm/drm_exec.ko',
            'drm_gpuvm.ko':guest_out/'drivers/gpu/drm/drm_gpuvm.ko',
            'drm_shmem_helper.ko':guest_out/'drivers/gpu/drm/drm_shmem_helper.ko',
            'gpu-sched.ko':guest_out/'drivers/gpu/drm/scheduler/gpu-sched.ko',
            'native-panthor.ko':guest_out/'drivers/gpu/drm/panthor/panthor.ko',
            'native-trained-model-check':build/'trained-model-check',
        })
        metadata=[0,0o100755,0,0,1,0,0,0,0,0,0,0,0]
        for name,path in programs.items():
            if name.endswith('.ko') and b'vermagic='+guest['release'].encode() not in path.read_bytes():
                raise ValueError(f'Module release mismatch: {path}')
            entries.append((name,path.read_bytes(),metadata.copy()))
        command=('native-persistent /native-panthor.ko /native-trained-model-check '
                 '/root/ncnn/models/mobilenetv2-trained.param '
                 f'/root/ncnn/models/mobilenetv2-trained.bin {args.warmup} {args.iterations}\n')
        entries.append(('native-client-command',command.encode(),[0,0o100444,0,0,1,0,0,0,0,0,0,0,0]))
        initrd=out/'native.cpio';initrd.write_bytes(codec['pack'](entries))
        assert [(n,d) for n,d,_ in codec['unpack'](initrd.read_bytes())]==[(n,d) for n,d,_ in entries]
        stack={name:{'receipt':str(build/(name+'-build.json')),'sha256':digest(build/(name+'-build.json'))}
               for name in ('guest','host','rmm','vmm','worker')}
        manifest={'status':'PREPARED_NOT_DEPLOYED','protocol':'native-retained-v1',
                  'warmup':args.warmup,'iterations':args.iterations,
                  'initrd':str(initrd),'initrd_sha256':digest(initrd),
                  'Image':str(guest_out/'arch/arm64/boot/Image'),
                  'Image_sha256':digest(guest_out/'arch/arm64/boot/Image'),
                  'firecracker':vmm['binary'],'firecracker_sha256':vmm['sha256'],
                  'stack_receipts':stack,'programs':{n:digest(p) for n,p in programs.items()},
                  'commands':commands,'base_initrd':str(base),'base_initrd_sha256':pin,
                  'rootfs_provenance':str(adapter/'trained/manifest.json'),
                  'scheduling_groups':[['A',10,1,1],['B',50,1,1],['C',100,1,1],['D',50,8,1],['E',50,1,8]],
                  'no_reset_gate':'E is disabled until exact-stack physical preservation/isolation qualification.',
                  'performance':'NOT_MEASURED','hardware':'NOT_RUN'}
        (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
        print(manifest['status'])
    except Exception as error:
        (out/'failure.json').write_text(json.dumps({'status':'FAIL','error':str(error),'commands':commands},indent=2)+'\n')
        raise


if __name__=='__main__':main()
