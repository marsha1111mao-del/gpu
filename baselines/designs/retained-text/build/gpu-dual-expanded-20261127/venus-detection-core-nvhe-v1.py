"""Run real Venus models with pinned udmabuf Host in nVHE; restore original boot exactly."""
from pathlib import Path
import hashlib
import json
import os
import re
import runpy
import signal
import shlex
import subprocess
import sys
import time

B = Path(__file__).resolve().parent
R = B.parents[1]
out = R / 'build/lab-runs' / os.environ['RUN_ID']
assert os.environ['GPU_LAB_ALLOW_RK_REBOOT'] == '1'
assert json.loads((out / 'result.json').read_text())['status'] == 'RUNNING'
sys.path.insert(0, str(R / 'scripts/run'))
from pi_uart import PiUartCapture

ssh, environment = runpy.run_path(str(R / 'scripts/maintenance/lab-resources.py'))['ssh']('rk')
mountpoint = '/root/gpu-native/' + os.environ['RUN_ID'] + '/boot'
config_path = mountpoint + '/boot/extlinux/extlinux.conf'
record = {'status': 'PREPARING', 'comparison_mode': 'nvhe',
          'scope': 'Actual Venus dual VMs under pinned udmabuf Host in ordinary nVHE; original Host kernel/config/protected boot restored.'}
uart = PiUartCapture(out / 'mode-uart.log', '/tmp/' + os.environ['RUN_ID'] + '-mode-uart-stop', seconds=21600)
mounted = modified = capture = False
candidate_file = None
candidate_owned = False

def interrupted(signum, frame):
    raise KeyboardInterrupt('mode wrapper interrupted; restoring original boot')

signal.signal(signal.SIGTERM, interrupted)

def remote(command, timeout=40):
    return subprocess.check_output(ssh + [command], env=environment, text=True, timeout=timeout)

def save():
    (out / 'venus-mode.json').write_text(json.dumps(record, indent=2) + '\n')

def snapshot():
    script = "import json,os,fcntl;from pathlib import Path;fd=os.open('/dev/kvm',os.O_RDWR);r={'boot':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'cmdline':Path('/proc/cmdline').read_text().strip(),'kernel':os.uname().release,'version':Path('/proc/version').read_text().strip(),'cpus':Path('/sys/devices/system/cpu/online').read_text().strip(),'driver':Path('/sys/bus/platform/devices/fb000000.gpu/driver').resolve().name,'realm':fcntl.ioctl(fd,0xae03,300)};os.close(fd);print(json.dumps(r))"
    return json.loads(remote('python3 -c ' + shlex.quote(script)))

def mount():
    global mounted
    remote('mkdir -p ' + shlex.quote(mountpoint) + ' && mount /dev/mmcblk1p3 ' + shlex.quote(mountpoint))
    mounted = True

def unmount():
    global mounted
    remote('umount ' + shlex.quote(mountpoint))
    mounted = False

def install(text):
    script = "from pathlib import Path;import os,hashlib;p=Path(" + repr(config_path) + ");q=p.with_name('extlinux.conf.virtio-comparison');assert not q.exists();q.write_bytes(" + repr(text.encode()) + ");f=q.open('rb');os.fsync(f.fileno());f.close();os.replace(q,p);os.sync();print(hashlib.sha256(p.read_bytes()).hexdigest())"
    assert remote('python3 -c ' + shlex.quote(script)).strip() == hashlib.sha256(text.encode()).hexdigest()

def remove_candidate():
    global candidate_file, candidate_owned
    if not candidate_owned:
        candidate_file = None
        return
    # This unique path was absent before this run staged it. A failed upload
    # can leave a partial file; preserve its hash, then remove only that file.
    script="from pathlib import Path;import hashlib,json;p=Path("+repr(candidate_file)+");assert not p.is_symlink();print(json.dumps({'exists':p.exists(),'sha256':hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None,'bytes':p.stat().st_size if p.exists() else 0}))"
    metadata=json.loads(remote('python3 -c '+shlex.quote(script)))
    record['candidate_cleanup']=metadata
    if metadata['exists']:
        remote('test -f '+shlex.quote(candidate_file)+' && rm -- '+shlex.quote(candidate_file))
    candidate_file=None

def reboot_wait(previous, mode):
    # SysRq is used only after sync, with this run's VMs already stopped.
    script = "import subprocess;subprocess.Popen(['sh','-c','sleep 1; sync; echo b > /proc/sysrq-trigger'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)"
    remote('python3 -c ' + shlex.quote(script), timeout=15)
    deadline = time.monotonic() + 210
    while time.monotonic() < deadline:
        try:
            state = snapshot()
            if state['boot'] != previous and 'kvm_arm.mode=' + mode in state['cmdline']:
                online = int(record["before"]["cpus"] == "0-3")
                remote(f"for cpu in 2 3; do echo {online} > /sys/devices/system/cpu/cpu$cpu/online; done")
                return snapshot()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
            pass
        time.sleep(2)
    raise RuntimeError('Failed to boot expected mode: ' + mode)

code = 1
save()
try:
    before = snapshot()
    record['before'] = before
    assert before['driver'] == 'pmthor' and before['cpus'] in ('0-1', '0-3') and before['realm'] == 1
    assert 'kvm_arm.mode=protected' in before['cmdline']
    remote('test "$(cat /sys/class/block/mmcblk1/device/type)" = SD && test "$(lsblk -no PARTLABEL /dev/mmcblk1p3)" = kernel && ! findmnt -rn -S /dev/mmcblk1p3')
    backup = out / 'sd-kernel-before-virtio-mode.img'
    with backup.open('xb') as f:
        subprocess.run(ssh + ['dd if=/dev/mmcblk1p3 bs=1M status=none'], env=environment, stdout=f, check=True, timeout=90)
    assert backup.stat().st_size == 128 * 1024 * 1024
    record['backup_sha256'] = hashlib.sha256(backup.read_bytes()).hexdigest()
    mount()
    original = remote('cat ' + shlex.quote(config_path))
    (out / 'extlinux-original.conf').write_text(original)
    sections = original.split('\nlabel ')
    assert sections[0].startswith('default l0\n') and sections[1].startswith('l0\n')
    sections[1], count = re.subn('kvm_arm.mode=protected', 'kvm_arm.mode=nvhe', sections[1])
    assert count == 1
    candidate = '\nlabel '.join(sections)
    selected_kernel = re.search(r'(?m)^\s*linux\s+(\S+)', sections[1]).group(1)
    kernel_path = mountpoint + selected_kernel
    record['host_image_sha256'] = remote('sha256sum ' + shlex.quote(kernel_path)).split()[0]
    host_receipt = json.loads((R/'build/gpu-comprehensive-20261114/udmabuf-host-r1/result.json').read_text())
    server_receipt = json.loads((R/'build/gpu-comprehensive-20261114/udmabuf-host-r1/venus-server-config.json').read_text())
    image = Path(host_receipt['image'])
    assert hashlib.sha256(image.read_bytes()).hexdigest() == host_receipt['image_sha256'] == server_receipt['Host_Image_sha256']
    free_bytes = int(remote('python3 -c ' + shlex.quote('import os;s=os.statvfs('+repr(mountpoint)+');print(s.f_bavail*s.f_frsize)')).strip())
    assert free_bytes >= image.stat().st_size + 1024*1024, 'SD kernel partition lacks temporary-image headroom'
    candidate_name = 'vmlinuz-' + os.environ['RUN_ID']
    assert all(c.isalnum() or c in '-_' for c in candidate_name)
    candidate_file = mountpoint + '/boot/' + candidate_name
    remote('test ! -e ' + shlex.quote(candidate_file) + ' && test ! -L ' + shlex.quote(candidate_file))
    candidate_owned = True
    record['candidate_image_sha256'] = host_receipt['image_sha256']
    with image.open('rb') as data:
        subprocess.run(ssh + ['cat > ' + shlex.quote(candidate_file)], env=environment, stdin=data,check=True,timeout=90)
    assert remote('sha256sum ' + shlex.quote(candidate_file)).split()[0] == host_receipt['image_sha256']
    record['candidate_image_sha256'] = host_receipt['image_sha256']
    sections[1], count = re.subn(r'(?m)^(\s*linux\s+)\S+',lambda m:m[1]+'/boot/'+candidate_name,sections[1])
    assert count == 1
    candidate = '\nlabel '.join(sections)

    uart.start()
    capture = True
    modified = True
    install(candidate)
    unmount()
    record['nvhe'] = reboot_wait(before['boot'], 'nvhe')
    assert record['nvhe']['kernel'] == before['kernel'] and record['nvhe']['driver'] == 'pmthor'
    assert record['nvhe']['version'] == server_receipt['Host_version']
    remote('test -c /dev/udmabuf')
    save()
    code = subprocess.run(['python3', str(B / 'venus-detection-core-body-v1.py')], cwd=R, env=dict(os.environ,GPU_DUAL_DETECTION_BACKEND='venus')).returncode
    record['probe_returncode'] = code
    record['status'] = 'PASS_VENUS_WITH_ORIGINAL_HOST_AND_PROTECTED_BOOT_RESTORED' if code == 0 else 'FAIL_PROBE'
finally:
    if modified:
        if not mounted:
            mount()
        install(original)
        assert remote('cat ' + shlex.quote(config_path)) == original
        assert remote('sha256sum ' + shlex.quote(kernel_path)).split()[0] == record['host_image_sha256']
        if candidate_file:
            remove_candidate()

        unmount()
        current = snapshot()
        after = reboot_wait(current['boot'], 'protected')
        assert all(after[key] == before[key] for key in ['cmdline', 'kernel', 'version', 'cpus', 'driver', 'realm'])
        record['protected_restored'] = after
        record['boot_config_restore'] = 'PASS'
    if candidate_file:
        if not mounted:
            mount()
        remove_candidate()
    if mounted:
        unmount()
    if capture:
        uart.stop()
    save()
print(record['status'])
raise SystemExit(code)
