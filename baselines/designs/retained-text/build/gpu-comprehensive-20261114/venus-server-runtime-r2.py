"""Verify and observe the pinned, experiment-owned Venus render server."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import time


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def qemu_processes():
    rows = []
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            executable = (proc / 'exe').resolve(strict=True)
            if executable.name.startswith('qemu-system-'):
                rows.append(int(proc.name))
        except (OSError, RuntimeError):
            pass
    return sorted(rows)


class PinnedRenderServer:
    def __init__(self, manifest):
        self.manifest = json.loads(Path(manifest).read_text())
        self.path = Path(self.manifest['remote_server'])
        self.library = Path('/usr/lib/aarch64-linux-gnu/libvirglrenderer.so.1.9.0')
        assert digest(self.path) == self.manifest['server_sha256']
        assert digest(self.library) == self.manifest['Host_library_sha256']
        version = subprocess.check_output(['dpkg-query', '-W', '-f=${Version}', 'libvirglrenderer1'], text=True).strip()
        assert version == self.manifest['version'] == '1.1.0-2'
        assert self.manifest['allocator_mode']=='udmabuf'
        assert Path('/proc/version').read_text().strip()==self.manifest['Host_version']
        assert 'kvm_arm.mode=nvhe' in Path('/proc/cmdline').read_text()
        assert Path('/dev/udmabuf').is_char_device()
        self.record = {'allocator_mode':'udmabuf','Host_version':self.manifest['Host_version'],'Host_Image_sha256':self.manifest['Host_Image_sha256'],'udmabuf_before':True,'server_path': str(self.path), 'server_sha256': digest(self.path),
                       'library_path': str(self.library), 'library_before_sha256': digest(self.library),
                       'version': version, 'qemu_before': qemu_processes(), 'observations': []}
        assert not self.record['qemu_before'], 'Existing QEMU process; inspect ownership'
        self.record['before_active'] = self.active()
        assert not self.record['before_active'], 'Existing owned render server; inspect previous run'

    def active(self):
        rows = []
        for proc in Path('/proc').glob('[0-9]*'):
            try:
                if (proc / 'exe').resolve(strict=True) != self.path:
                    continue
                tail = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
                rows.append({'pid': int(proc.name), 'ppid': int(tail[1]), 'start_ticks': int(tail[19]),
                             'cpus': sorted(os.sched_getaffinity(int(proc.name)))})
            except (OSError, RuntimeError):
                pass
        return sorted(rows, key=lambda r: r['pid'])

    def environment(self, current):
        current['RENDER_SERVER_EXEC_PATH'] = str(self.path)
        current.pop('LD_PRELOAD', None)
        current['VKR_DEBUG']='udmabuf'
        return current

    def observe(self):
        rows = self.active()
        assert all(set(row['cpus']) <= {0, 1} for row in rows), rows
        self.record['observations'].append({'host_ns': time.monotonic_ns(), 'processes': rows})
        return rows

    def finish(self):
        deadline = time.monotonic() + 12
        while self.active() and time.monotonic() < deadline:
            time.sleep(.2)
        self.record['after_active'] = self.active()
        self.record['qemu_after'] = qemu_processes()
        self.record['library_after_sha256'] = digest(self.library)
        self.record['server_after_sha256'] = digest(self.path)
        assert not self.record['after_active'] and not self.record['qemu_after'], self.record
        assert self.record['library_before_sha256'] == self.record['library_after_sha256']
        assert self.record['server_sha256'] == self.record['server_after_sha256']
        self.record['udmabuf_after']=Path('/dev/udmabuf').is_char_device()
        assert self.record['udmabuf_after']
        assert Path('/proc/version').read_text().strip()==self.manifest['Host_version']
        self.record['cleanup_status'] = 'PASS_OWNED_SERVERS_AND_QEMU_EXITED_LIBRARY_UNCHANGED'
        return self.record
