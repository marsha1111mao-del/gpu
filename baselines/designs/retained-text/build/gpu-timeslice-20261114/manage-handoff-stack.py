"""Install/restore isolated Host+RMM under one lab lease; SD2 only."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import runpy
import shlex
import subprocess
import sys
import time

B = Path(__file__).resolve().parent
R = B.parents[1]
p = argparse.ArgumentParser()
p.add_argument("mode", choices=("install", "restore"))
a = p.parse_args()
out = R / "build/lab-runs" / os.environ["RUN_ID"]
assert os.environ["GPU_LAB_ALLOW_RK_REBOOT"] == "1"
assert json.loads((out / "result.json").read_text())["status"] == "RUNNING"
record_dir = B / "deployment-r1"
record_dir.mkdir(exist_ok=True)
record_path = record_dir / "state.json"
record = json.loads(record_path.read_text()) if record_path.exists() else {"status": "PREPARING"}
sys.path.insert(0, str(R / "scripts/run"))
from pi_uart import PiUartCapture
ssh, env = runpy.run_path(str(R / "scripts/maintenance/lab-resources.py"))["ssh"]("rk")
mountpoint = "/root/gpu-timeslice/" + os.environ["RUN_ID"] + "/kernel"
cfg_path = mountpoint + "/boot/extlinux/extlinux.conf"
candidate_name = "vmlinuz-gpu-native-handoff-r1"
old_fw = R / "build/gpu-normalization-20261114/phase2/normalized-combination-r2/firmware"
new_fw = B / "handoff-firmware-r1/firmware"
uart = PiUartCapture(out / "stack-uart.log", "/tmp/" + os.environ["RUN_ID"] + "-uart-stop", seconds=900)
mounted = capture = False

def save():
    record_path.write_text(json.dumps(record, indent=2) + "\n")
    (out / "stack.json").write_text(json.dumps(record, indent=2) + "\n")

def remote(command, timeout=45):
    return subprocess.check_output(ssh + [command], env=env, text=True, timeout=timeout)

def snapshot():
    code = "import json,os,fcntl;from pathlib import Path;fd=os.open('/dev/kvm',os.O_RDWR);r={'boot':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'cmdline':Path('/proc/cmdline').read_text().strip(),'kernel':os.uname().release,'version':os.uname().version,'cpus':Path('/sys/devices/system/cpu/online').read_text().strip(),'driver':Path('/sys/bus/platform/devices/fb000000.gpu/driver').resolve().name,'realm':fcntl.ioctl(fd,0xae03,300),'libc':os.confstr('CS_GNU_LIBC_VERSION')};os.close(fd);print(json.dumps(r))"
    return json.loads(remote("python3 -c " + shlex.quote(code)))

def mount():
    global mounted
    remote("mkdir -p " + shlex.quote(mountpoint) + " && mount /dev/mmcblk1p3 " + shlex.quote(mountpoint))
    mounted = True

def unmount():
    global mounted
    remote("umount " + shlex.quote(mountpoint))
    mounted = False

def install_config(text):
    code = "from pathlib import Path;import os,hashlib;p=Path(" + repr(cfg_path) + ");q=p.with_name('extlinux.conf.handoff-tmp');assert not q.exists();q.write_bytes(" + repr(text.encode()) + ");f=q.open('rb');os.fsync(f.fileno());f.close();os.replace(q,p);os.sync();print(hashlib.sha256(p.read_bytes()).hexdigest())"
    assert remote("python3 -c " + shlex.quote(code)).strip() == hashlib.sha256(text.encode()).hexdigest()

def wait_boot(previous):
    deadline = time.monotonic() + 210
    while time.monotonic() < deadline:
        try:
            state = snapshot()
            if state["boot"] != previous and "kvm_arm.mode=protected" in state["cmdline"]:
                remote("for cpu in 2 3; do echo 0 > /sys/devices/system/cpu/cpu$cpu/online; done")
                return snapshot()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
            pass
        time.sleep(2)
    raise RuntimeError("Host did not boot expected protected stack; preserve UART/SD backups")

def reboot(previous):
    code = "import subprocess;subprocess.Popen(['sh','-c','sleep 1; sync; echo b > /proc/sysrq-trigger'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)"
    remote("python3 -c " + shlex.quote(code), timeout=15)
    return wait_boot(previous)

def flash_firmware(folder):
    command = ["python3", "scripts/run/deploy-rmm-firmware.py", "--firmware", str(folder), "--run-id", os.environ["RUN_ID"]]
    with (out / "firmware-deploy.log").open("w") as stream:
        subprocess.run(command, cwd=R, check=True, stdout=stream, stderr=subprocess.STDOUT)
    fw_record = json.loads((R / "build/firmware-runs" / os.environ["RUN_ID"] / "summary.json").read_text())
    assert fw_record["status"] == "DEPLOYED_HOST_RECOVERED"
    # Verify actual SD bytes, independently of successful flash-tool exit.
    checks = {}
    for name, sector in (("idbloader.img", 64), ("u-boot.itb", 16384)):
        path = folder / name
        code = "import hashlib;f=open('/dev/mmcblk1','rb');f.seek(" + str(sector * 512) + ");print(hashlib.sha256(f.read(" + str(path.stat().st_size) + ")).hexdigest())"
        actual = remote("python3 -c " + shlex.quote(code)).strip()
        assert actual == hashlib.sha256(path.read_bytes()).hexdigest()
        checks[name] = actual
    return checks

save()
try:
    before = snapshot()
    assert before["cpus"] == "0-1" and before["driver"] == "pmthor" and before["realm"] == 1
    assert "kvm_arm.mode=protected" in before["cmdline"]
    remote('test "$(findmnt -no SOURCE /)" = /dev/mmcblk1p4 && test "$(cat /sys/class/block/mmcblk1/device/type)" = SD && test "$(lsblk -no PARTLABEL /dev/mmcblk1p3)" = kernel && ! findmnt -rn -S /dev/mmcblk1p3')
    if a.mode == "install":
        assert "original" not in record
        host = json.loads((B / "handoff-build/host-build.json").read_text())
        image = Path(host["image"])
        banner = re.search(rb"Linux version [^\x00\n]+", image.read_bytes()).group().decode()
        assert banner.split()[2] == before["kernel"] == host["embedded_release"]
        assert hashlib.sha256(image.read_bytes()).hexdigest() == host["image_sha256"]
        assert tuple(map(int, before["libc"].split()[-1].split("."))) >= (2, 38)
        record.update(original=before, candidate_banner=banner, candidate_host_sha256=host["image_sha256"])
        for name, command, size in (("sd-kernel-before.img", "dd if=/dev/mmcblk1p3 bs=1M status=none", 128 * 1024 * 1024),
                                    ("sd-boot-before.bin", "dd if=/dev/mmcblk1 bs=512 count=24576 status=none", 24576 * 512)):
            path = record_dir / name
            with path.open("xb") as stream:
                subprocess.run(ssh + [command], env=env, stdout=stream, check=True, timeout=100)
            assert path.stat().st_size == size
            record.setdefault("backups", {})[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        boot = (record_dir / "sd-boot-before.bin").read_bytes()
        for name, sector in (("idbloader.img", 64), ("u-boot.itb", 16384)):
            data = (old_fw / name).read_bytes()
            assert boot[sector*512:sector*512+len(data)] == data, "Actual rollback firmware differs"
        mount()
        original_config = remote("cat " + shlex.quote(cfg_path))
        (record_dir / "extlinux-original.conf").write_text(original_config)
        record["original_config_sha256"] = hashlib.sha256(original_config.encode()).hexdigest()
        sections = original_config.split("\nlabel ")
        assert sections[0].startswith("default l0\n") and sections[1].startswith("l0\n")
        sections[1], count = re.subn(r"(?m)^(\s*linux\s+)\S+", lambda m: m[1] + "/boot/" + candidate_name, sections[1])
        assert count == 1
        candidate_config = "\nlabel ".join(sections)
        (record_dir / "extlinux-candidate.conf").write_text(candidate_config)
        target = mountpoint + "/boot/" + candidate_name
        remote("test ! -e " + shlex.quote(target))
        with image.open("rb") as stream:
            subprocess.run(ssh + ["cat > " + shlex.quote(target)], env=env, stdin=stream, check=True, timeout=90)
        assert remote("sha256sum " + shlex.quote(target)).split()[0] == host["image_sha256"]
        record["status"] = "BACKED_UP_READY"
        save()
        # Leave extlinux unchanged until matching firmware has booted.
        unmount()
        record["candidate_firmware_on_sd"] = flash_firmware(new_fw)
        record["status"] = "NEW_RMM_OLD_HOST_BOOTED"
        save()
        mount()
        assert remote("cat " + shlex.quote(cfg_path)) == original_config
        install_config(candidate_config)
        unmount()
        uart.start()
        capture = True
        record["candidate"] = reboot(snapshot()["boot"])
        record["candidate_proc_version"] = remote("cat /proc/version").strip()
        assert banner == record["candidate_proc_version"]
        assert all(record["candidate"][key] == before[key] for key in ("cmdline", "kernel", "driver", "cpus", "realm"))
        record["status"] = "CANDIDATE_STACK_DEPLOYED_NOT_YET_GPU_TESTED"
    else:
        assert record.get("original") and record.get("original_config_sha256")
        original_config = (record_dir / "extlinux-original.conf").read_text()
        assert hashlib.sha256(original_config.encode()).hexdigest() == record["original_config_sha256"]
        mount()
        install_config(original_config)
        unmount()
        record["restored_firmware_on_sd"] = flash_firmware(old_fw)
        record["restored"] = snapshot()
        assert all(record["restored"][key] == record["original"][key] for key in ("cmdline", "kernel", "version", "cpus", "driver", "realm"))
        record["status"] = "ACCEPTED_STACK_RESTORED"
except Exception as error:
    record["status"] = "FAIL_" + a.mode.upper()
    record["error"] = str(error)
    raise
finally:
    if mounted:
        unmount()
    if capture:
        uart.stop()
    save()
print(json.dumps(record, indent=2))
