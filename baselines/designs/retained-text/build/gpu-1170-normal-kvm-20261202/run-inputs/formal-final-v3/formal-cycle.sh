#!/usr/bin/env bash
set -euo pipefail
cd /home/mzh/gpu
experiment=$PWD/build/gpu-1170-normal-kvm-20261202
run_id=${RUN_ID:?lab-run must set RUN_ID}
inputs=${TASK_INPUTS:?immutable inputs required}
password_file=/home/mzh/.codex/skills/.private/gpu-lab-maintenance/ssh-password
remote=root@192.168.31.18
recovery_id=${run_id}-restore
evidence=$experiment/logs/board-evidence/$run_id
mkdir -p "$evidence"
restore() {
    status=$?
    trap - EXIT
    sshpass -f "$password_file" rsync -a "$remote:/root/gpu-1170-normal-kvm/log/$run_id/" "$evidence/" || true
    sshpass -f "$password_file" ssh -n "$remote" dmesg >"$evidence/host.dmesg" || true
    env RUN_ID="$recovery_id" python3 scripts/run/deploy-host-image.py \
        --image "$experiment/backup/frozen-1170-host-vmlinuz-6.12.0-opencca-pmthor-opp3" \
        --config "$experiment/configs/host-opp3.config" \
        --release 6.12.0-opencca-pmthor-opp3 --run-id "$recovery_id" \
        >"$experiment/logs/$recovery_id.log" 2>&1 || exit 90
    sshpass -f "$password_file" ssh "$remote" python3 - >"$experiment/logs/$recovery_id-health.json" <<'PY'
import fcntl, hashlib, json, os, platform, subprocess, tempfile
from pathlib import Path
fd=os.open('/dev/kvm',os.O_RDWR|os.O_CLOEXEC)
try: capability=fcntl.ioctl(fd,0xae03,300)
finally: os.close(fd)
driver=Path('/sys/bus/platform/devices/fb000000.gpu/driver').resolve().name
release=platform.release()
mountdir=tempfile.mkdtemp(prefix='formal-health-', dir='/tmp')
try:
    subprocess.run(['mount','-o','ro','/dev/mmcblk1p3',mountdir],check=True)
    try:
        matches=list(Path(mountdir).rglob('vmlinuz-'+release))
        assert len(matches)==1, matches
        sha=hashlib.sha256(matches[0].read_bytes()).hexdigest()
    finally:
        subprocess.run(['umount',mountdir],check=True)
finally:
    os.rmdir(mountdir)
online=Path('/sys/devices/system/cpu/online').read_text().strip()
vms=[]
for p in Path('/proc').glob('[0-9]*/comm'):
    try:
        if p.read_text().strip() in ('firecracker','vmshm-broker'): vms.append(int(p.parent.name))
    except FileNotFoundError: pass
record=dict(release=release,gpu_driver=driver,rme_capability=capability,online_cpus=online,image_sha256=sha,residual_vms=vms)
print(json.dumps(record))
assert release=='6.12.0-opencca-pmthor-opp3' and driver=='pmthor' and capability==1
assert sha=='f79105ad2809859801a39a1dd3f9db9768c41e6b8e8f4d129e78e60f8d90fbb1'
assert online=='0-3' and not vms
PY
    sshpass -f "$password_file" ssh -n "$remote" \
        "find /root/GPU-SFTP/log/host-deploy/$run_id /root/GPU-SFTP/log/host-deploy/$recovery_id -maxdepth 1 -type f \\( -name Image -o -name kernel-before \\) -delete"
    exit "$status"
}
trap restore EXIT
python3 scripts/run/deploy-host-image.py --image "$inputs/host-Image" \
    --config "$experiment/configs/host-opp3.config" --release 6.12.0-opencca-pmthor-opp3 --run-id "$run_id"
sshpass -f "$password_file" rsync -a "$inputs/runtime/firecracker-bins/" "$remote:/root/gpu-1170-normal-kvm/firecracker-bins/"
sshpass -f "$password_file" rsync -a "$inputs/formal-guest.sh" "$inputs/formal-remote.py" "$remote:/root/gpu-1170-normal-kvm/"
flags=()
if [[ ${QUAL_ONLY:-0} = 1 ]]; then flags+=(--qual-only); fi
if [[ ${QUAL_FIRST:-0} = 1 ]]; then flags+=(--qual-first); fi
sshpass -f "$password_file" ssh -n -o ServerAliveInterval=10 -o ServerAliveCountMax=3 "$remote" \
    python3 /root/gpu-1170-normal-kvm/formal-remote.py --run-id "$run_id" "${flags[@]}"
