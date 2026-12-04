"""Shared serial, telemetry, and restoration primitives for experiment backends."""
from pathlib import Path
from kernel_log_window import new_records
import http.client,json,os,re,selectors,socket,subprocess,threading,time

class Consoles:
    def __init__(self,folder):
        self.folder=folder;self.selector=selectors.DefaultSelector();self.processes={};self.logs={};self.buffers={};self.commands=[]
    def add(self,vm,process):
        self.processes[vm]=process;self.logs[vm]=(self.folder/f'vm-{vm}.log').open('wb');self.buffers[vm]=b'';self.selector.register(process.stdout,selectors.EVENT_READ,vm)
    def pump(self,timeout=0.5):
        for key,_ in self.selector.select(timeout):
            data=os.read(key.fd,65536);vm=key.data
            if not data:self.selector.unregister(key.fileobj);continue
            self.logs[vm].write(data);self.logs[vm].flush();self.buffers[vm]+=data
    def receive(self,vm,marker,timeout=180):
        end=time.monotonic()+timeout
        while marker not in self.buffers[vm]:
            if time.monotonic()>=end:raise TimeoutError(f'VM{vm} missing {marker!r}')
            if self.processes[vm].poll() is not None:raise RuntimeError(f'VM{vm} exited {self.processes[vm].returncode} before {marker!r}')
            self.pump()
        before,self.buffers[vm]=self.buffers[vm].split(marker,1)
        return before
    def send(self,vm,text):
        self.processes[vm].stdin.write((text+'\n').encode());self.processes[vm].stdin.flush()
    def command(self,vm,text,timeout=180,parse=False):
        start=time.monotonic_ns();self.send(vm,text);data=self.receive(vm,b'XSHM_COMMAND_EXIT=',timeout);line=self.receive(vm,b'\n',15).strip();matched=re.fullmatch(rb'([0-9]{1,3})(?:\[\s*[0-9]+\.[0-9]+\].*)?',line);assert matched and int(matched[1])<=255,repr(line);code=int(matched[1])
        self.commands.append({'vm':vm,'command':text,'exit':code,'elapsed_ns':time.monotonic_ns()-start});assert code==0,self.commands[-1]
        decoded=data.decode(errors='replace').replace('\r','')
        if parse:
            matches=[]
            for row in decoded.splitlines():
                at=row.find('{"command":')
                if at>=0:matches.append(json.JSONDecoder().raw_decode(row[at:])[0])
            assert len(matches)==1 and matches[0]['status']==0
            return matches[0]['result']
        return decoded
    def finish(self,timeout=60):
        end=time.monotonic()+timeout
        while any(p.poll() is None for p in self.processes.values()):
            if time.monotonic()>=end:raise TimeoutError('VM exit timeout')
            self.pump()
        drain_end=time.monotonic()+10
        while self.selector.get_map():
            if time.monotonic()>=drain_end:raise RuntimeError('ExitedVMhasresidualconsolewriter')
            self.pump(0.05)
        result={str(v):p.returncode for v,p in self.processes.items()};assert all(x==0 for x in result.values()),result
        return result
    def cleanup(self):
        for p in self.processes.values():
            if p.poll() is None:
                p.terminate()
                try:p.wait(timeout=12)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=12)
        for f in self.logs.values():f.close()
        self.selector.close()

class Platform:
    def __init__(self,folder):
        self.folder=folder;self.gpu=Path('/sys/class/devfreq/fb000000.gpu');self.policy=Path('/sys/devices/system/cpu/cpufreq/policy0');self.stop=threading.Event();self.thread=None
        self.before={'cpus':{str(i):Path(f'/sys/devices/system/cpu/cpu{i}/online').read_text().strip() for i in (2,3)},'gpu':{n:(self.gpu/n).read_text().strip() for n in ('governor','cur_freq')},'policy':{n:(self.policy/n).read_text().strip() for n in ('scaling_min_freq','scaling_max_freq','scaling_governor')}}
        (folder/'platform-before.json').write_text(json.dumps(self.before,indent=2)+'\n')
        self.host_before=subprocess.check_output(['dmesg'],text=True);(folder/'host-before.log').write_text(self.host_before)
    def prepare(self,hz):
        for i in (2,3):Path(f'/sys/devices/system/cpu/cpu{i}/online').write_text('1')
        assert '1800000' in (self.policy/'scaling_available_frequencies').read_text().split()
        (self.policy/'scaling_max_freq').write_text('1800000');(self.policy/'scaling_min_freq').write_text('1800000');(self.policy/'scaling_governor').write_text('performance')
        assert str(hz) in (self.gpu/'available_frequencies').read_text().split();(self.gpu/'governor').write_text('userspace');(self.gpu/'userspace/set_freq').write_text(str(hz));assert int((self.gpu/'cur_freq').read_text())==hz
    def monitor(self,consoles):
        def sample():
            with (self.folder/'telemetry.jsonl').open('w') as f:
                while not self.stop.is_set():
                    row={'host_ns':time.monotonic_ns(),'gpu_selected_hz':(self.gpu/'cur_freq').read_text().strip(),'gpu_actual_hz':Path('/sys/kernel/debug/clk/clk_gpu/clk_rate').read_text().strip(),'thermal':{p.parent.name:p.read_text().strip() for p in Path('/sys/class/thermal').glob('thermal_zone*/temp')},'vms':{}}
                    for vm,p in list(consoles.processes.items()):
                        try:row['vms'][str(vm)]={'pid':p.pid,'stat':Path(f'/proc/{p.pid}/stat').read_text(),'status':Path(f'/proc/{p.pid}/status').read_text()}
                        except FileNotFoundError:pass
                    f.write(json.dumps(row)+'\n');f.flush();self.stop.wait(1)
        self.thread=threading.Thread(target=sample,daemon=True);self.thread.start()
    def restore(self):
        self.stop.set()
        if self.thread:self.thread.join(timeout=5)
        (self.gpu/'governor').write_text('userspace');(self.gpu/'userspace/set_freq').write_text(self.before['gpu']['cur_freq']);(self.gpu/'governor').write_text(self.before['gpu']['governor'])
        for n in ('scaling_min_freq','scaling_max_freq','scaling_governor'):(self.policy/n).write_text(self.before['policy'][n])
        for i,v in self.before['cpus'].items():Path(f'/sys/devices/system/cpu/cpu{i}/online').write_text(v)
        assert all((self.policy/n).read_text().strip()==v for n,v in self.before['policy'].items())
        assert all(Path(f'/sys/devices/system/cpu/cpu{i}/online').read_text().strip()==v for i,v in self.before['cpus'].items())
        restored_gpu={n:(self.gpu/n).read_text().strip() for n in ('governor','cur_freq')}
        assert restored_gpu==self.before['gpu'],restored_gpu
        after=subprocess.check_output(['dmesg'],text=True);(self.folder/'host-after.log').write_text(after);delta,window=new_records(self.host_before,after);(self.folder/'kernel-window.json').write_text(json.dumps(window,indent=2)+'\n')
        errors=re.findall(r'[^\n]*(?:BUG:|Oops:|WARNING: CPU:|Kernel panic|Out of memory|RMM GPU release failed|GPU.*fault)[^\n]*',delta);assert not errors,errors
        return {'policy':self.before,'gpu_after':restored_gpu,'host_errors':errors,'restored':True,'kernel_log_window':window}

class UnixHTTP(http.client.HTTPConnection):
    def __init__(self,path):self.path=str(path);super().__init__('localhost',timeout=45)
    def connect(self):self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.settimeout(45);self.sock.connect(self.path)

def action(folder,vm,name):
    start=time.monotonic_ns();c=UnixHTTP(folder/f'vm-{vm}.sock')
    try:
        c.request('PUT','/actions',json.dumps({'action_type':name}),{'Content-Type':'application/json'});r=c.getresponse();body=r.read().decode();assert r.status==204,(vm,name,r.status,body)
    finally:c.close()
    return time.monotonic_ns()-start

def cpu(vm):return 2+(vm%2)
def identities(consoles):return {str(vm):{'pid':p.pid,'start_ticks':Path(f'/proc/{p.pid}/stat').read_text().rsplit(')',1)[1].split()[19]} for vm,p in consoles.processes.items()}
def pin_firecracker(p,vm):
    rows=[]
    for thread in Path(f'/proc/{p.pid}/task').iterdir():
        name=(thread/'comm').read_text().strip();cpus={cpu(vm)} if name.startswith('fc_vcpu') else {0};os.sched_setaffinity(int(thread.name),cpus);rows.append({'tid':int(thread.name),'name':name,'cpus':sorted(cpus)})
    assert sum(x['name'].startswith('fc_vcpu') for x in rows)==1
    return rows
