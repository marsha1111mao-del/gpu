#!/usr/bin/env python3
"""Board-side retained-native handoff driver. Invoke only under lab-run ownership.

Uses one process/model per Client, real System Realm timerfd rotation and
RMM/KVM context APIs. Hardware qualification is separate from performance.
"""
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from remote_common import Consoles, Platform, UnixHTTP, identities
from gpu_native_handoff import Controller, Policy, RejectedNativeAction, validate_qualification

FRAME=re.compile(rb'NATIVE_(?:SYSTEM|CLIENT)_[A-Z_]+(?: [^\r\n]*)?\r?\n')


def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


class Transport:
    def __init__(self,folder,consoles,clients):
        self.folder=folder;self.consoles=consoles;self.clients=clients

    def send(self,role,line):
        self.consoles.send(self.clients if role=='system' else role,line)

    def receive(self,timeout):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            for vm,buffer in self.consoles.buffers.items():
                match=FRAME.search(buffer)
                if match:
                    self.consoles.buffers[vm]=buffer[match.end():]
                    line=match[0].decode().strip()
                    expected='NATIVE_SYSTEM_' if vm==self.clients else 'NATIVE_CLIENT_'
                    if not line.startswith(expected):raise RuntimeError('Console role mismatch: '+line)
                    return ('system' if vm==self.clients else vm),line
            for vm,process in self.consoles.processes.items():
                if process.poll() is not None:raise RuntimeError(f'Realm {vm} exited unexpectedly: {process.returncode}')
            self.consoles.pump(min(.1,max(0,deadline-time.monotonic())))
        raise TimeoutError('Native handoff console event timeout')

    def api(self,client,request):
        connection=UnixHTTP(self.folder/f'vm-{client}.sock')
        try:
            connection.request('PUT','/actions',json.dumps({'action_type':'GpuContext','gpu_context':request}),
                               {'Content-Type':'application/json'})
            response=connection.getresponse();body=response.read().decode()
            if response.status!=200:
                error=re.search(r'os error (\d+)',body)
                if response.status==400 and error:
                    raise RejectedNativeAction(int(error[1]),body)
                raise RuntimeError(f'Native API {client} {request}: HTTP {response.status}: {body}')
            reply=json.loads(body)
            if reply['version']!=1 or reply['reserved0'] or reply['reserved']!=[0,0]:raise RuntimeError('Native ABI mismatch')
            return reply
        finally:connection.close()


def launch(folder,consoles,client,settings,system):
    role='system' if system else 'client'
    config={'boot-source':{'kernel_image_path':str(folder/'Image'),
            'initrd_path':str(folder/'initrd.cpio'),
            'boot_args':f'console=ttyS0 rdinit={"/native-system" if system else "/lease-native-client"} panic=-1 loglevel=6 cma={"0" if system else "28M"} swiotlb=8192 panthor.rmm_service=0 GPU_NATIVE_INPUT_SEED={client if not system else 0}'},
            'machine-config':{'vcpu_count':1,'mem_size_mib':192 if system else settings['memory_mib'],
            'realm_config':{'hash_algorithm':'SHA256','personalization_value':base64.b64encode(bytes([121+client])*64).decode()}},'drives':[]}
    env=os.environ.copy()
    if not system:
        config['machine-config']['gpu_passthrough']=True
        config['drives'].append({'drive_id':'workload','path_on_host':settings['rootfs'],'is_root_device':False,'is_read_only':True})
        env.update(FC_ALLOW_TRUSTED_GPU_REALM='1',OPENCCA_GPU_PERSISTENT_HANDOFF='1')
    path=folder/f'vm-{client}.json';path.write_text(json.dumps(config,indent=2)+'\n')
    cpu=1 if system else 2+client%2
    command=['taskset','-c',str(cpu),str(folder/'firecracker'),'--api-sock',str(folder/f'vm-{client}.sock'),'--config-file',str(path)]
    process=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    consoles.add(client,process)
    stat=Path(f'/proc/{process.pid}/stat').read_text().rsplit(')',1)[1].split()
    owned=folder/'owned-processes.json'
    rows=json.loads(owned.read_text()) if owned.exists() else []
    rows.append({'vm':client,'pid':process.pid,'start_ticks':stat[19]})
    temporary=folder/'owned-processes.tmp'
    temporary.write_text(json.dumps(rows,indent=2)+'\n');temporary.replace(owned)
    consoles.receive(client,b'NATIVE_SYSTEM_READY 1' if system else b'NATIVE_CLIENT_BOOT_READY 1',timeout=120)
    # Consume the trailing newline so no boot-frame suffix can be mistaken for
    # a protocol frame. All raw output remains in vm-N.log.
    consoles.receive(client,b'\n',timeout=10)
    affinity={}
    for thread in (Path('/proc')/str(process.pid)/'task').iterdir():
        name=(thread/'comm').read_text().strip();target=cpu if name.startswith('fc_vcpu') else 0
        os.sched_setaffinity(int(thread.name),{target});affinity[thread.name]={'role':name,'cpu':target}
    if sum(v['role'].startswith('fc_vcpu') for v in affinity.values())!=1:raise RuntimeError('Unexpected vCPU count')
    return {'command':command,'role':role,'affinity':affinity}


def workload_metrics(path,iterations):
    text=path.read_text(errors='replace')
    if text.count('TRAINED_MODEL_RESULT=PASS ')!=1 or 'TRAINED_MODEL_RESULT=FAIL' in text or 'TRAINED_MODEL_NUMERICAL=FAIL' in text:
        raise RuntimeError(f'Invalid numerical result: {path}')
    samples=[(int(i),int(a),int(b),float(ms)) for i,a,b,ms in re.findall(
        r'TRAINED_MODEL_SAMPLE index=(\d+) start_ns=(\d+) end_ns=(\d+) inference_ms=([0-9.]+)',text)]
    if len(samples)!=iterations or [s[0] for s in samples]!=list(range(iterations)):
        raise RuntimeError('Missing/duplicate formal inference samples')
    if any(b<a or not math.isfinite(ms) or ms<0 for _,a,b,ms in samples):raise RuntimeError('Invalid inference timing')
    values=sorted(s[3] for s in samples)
    batch=re.findall(r'TRAINED_MODEL_HOT_BATCH iterations=(\d+) wall_ms=([0-9.]+) pid=(\d+)',text)
    if len(batch)!=1 or int(batch[0][0])!=iterations:raise RuntimeError('Missing hot-batch boundary')
    seeds=re.findall(r'TRAINED_MODEL_INPUT seed=(\d+)',text)
    if len(seeds)!=1:raise RuntimeError('Missing deterministic input seed')
    reference=re.findall(r'TRAINED_MODEL_CPU_REFERENCE=PASS count=1000 top1=\d+ digest=([0-9a-f]{16})',text)
    if len(reference)!=1 or 'TRAINED_MODEL_NUMERICAL=PASS count=1000 ' not in text:
        raise RuntimeError('Missing distinguishable full CPU/GPU output validation')
    return {'samples':samples,'input_seed':int(seeds[0]),'cpu_reference_digest':reference[0],
            'numerical_output_count':1000,'formal_mean_ms':sum(values)/iterations,
            'formal_p50_ms':values[math.ceil(.50*iterations)-1],
            'formal_p95_ms':values[math.ceil(.95*iterations)-1],
            'hot_wall_ms':float(batch[0][1]),'pid':int(batch[0][2]),'percentile':'nearest-rank'}


def main():
    folder=Path(sys.argv[1]).resolve();settings=json.loads((folder/'settings.json').read_text())
    if not settings.get('lab_run_id') or settings['lab_run_id']!=os.getenv('RUN_ID'):
        raise RuntimeError('Remote backend requires the matching lab-run identity')
    if 'kvm_arm.mode=protected' not in Path('/proc/cmdline').read_text():raise RuntimeError('Host is not protected KVM')
    if Path('/sys/bus/platform/devices/fb000000.gpu/driver').resolve().name!='pmthor':raise RuntimeError('Host GPU driver is not pmthor')
    if sha(settings['rootfs'])!=settings['rootfs_sha256']:raise RuntimeError('Recorded workload rootfs changed')
    for name,expected in settings['payload_sha256'].items():
        if sha(folder/name)!=expected:raise RuntimeError('Payload changed: '+name)
    policy=Policy(settings['Q_ms'],settings['K'],settings['R'])
    qualified=False
    if settings['R']>1:
        validate_qualification(settings['prior_qualification'],settings['stack_fingerprint'],
                               1 if settings.get('qualify_preservation') else settings['R'])
        qualified=True
    policy.validate(qualified)
    clients=settings.get('clients',2)
    if clients!=2:raise ValueError('Initial native hardware entry supports exactly two Clients')
    consoles=Consoles(folder);platform=Platform(folder);result={'status':'RUNNING','settings':settings,'launches':{},
        'scope':'PHYSICAL_RK3588_NATIVE_RETAINED_FUNCTIONAL'}
    def interrupted(signum,frame):raise KeyboardInterrupt(f'signal {signum}')
    signal.signal(signal.SIGTERM,interrupted)
    controller=None
    def save():
        if controller:result['experiment']=controller.records
        path=folder/'result.tmp';path.write_text(json.dumps(result,indent=2)+'\n');path.replace(folder/'result.json')
    try:
        save();platform.prepare(settings['gpu_hz'])
        for vm in (clients,*range(clients)):
            result['launches'][vm]=launch(folder,consoles,vm,settings,vm==clients)
        result['identities_before']=identities(consoles);platform.monitor(consoles)
        controller=Controller(Transport(folder,consoles,clients),policy,clients,
            qualified_no_reset=qualified,qualification_cycles=20 if settings.get('qualify_preservation') else 0)
        controller.run()
        result['identities_after']=identities(consoles)
        if result['identities_before']!=result['identities_after']:raise RuntimeError('Realm was restarted during retained-state trial')
        # The model processes have completed cleanup while active. Their VMs
        # are now retired/parked and are terminated without unowned shutdown
        # MMIO. KVM still performs its final trusted lifecycle cleanup.
        consoles.cleanup()
        result['workloads']={str(vm):workload_metrics(folder/f'vm-{vm}.log',settings['iterations']) for vm in range(clients)}
        for vm,row in result['workloads'].items():
            expected=controller.records['workers'][int(vm)]
            if row['pid']!=expected['pid']:raise RuntimeError('Model process identity changed')
            if expected['warmup']!=settings['warmup'] or expected['iterations']!=settings['iterations']:
                raise RuntimeError('Model warmup/output count changed')
            if row['input_seed']!=int(vm):raise RuntimeError('Per-Client fixed input changed')
        result['status']='PASS_NATIVE_RETAINED_TRIAL'
    except BaseException as error:
        result.update(status='FAIL',error=repr(error));raise
    finally:
        consoles.cleanup()
        try:result['restoration']=platform.restore()
        except Exception as error:result.update(status='FAIL_RESTORE',restoration_error=str(error))
        save()
    if result['status']!='PASS_NATIVE_RETAINED_TRIAL':raise RuntimeError(result['status'])
    print(result['status'])


if __name__=='__main__':main()
