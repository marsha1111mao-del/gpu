"""Stage a same-version runtime helper under the experiment's lab lease."""
from pathlib import Path
import hashlib
import json
import os
import runpy
import shlex
import subprocess

B = Path(__file__).resolve().parent
R = B.parents[1]
out = R / 'build/lab-runs' / os.environ['RUN_ID']
assert json.loads((out / 'result.json').read_text())['status'] == 'RUNNING'
manifest = json.loads((B / 'venus-server-r1/manifest.json').read_text())
source = Path(manifest['server_local'])
assert hashlib.sha256(source.read_bytes()).hexdigest() == manifest['server_sha256']
ssh, env = runpy.run_path(str(R / 'scripts/maintenance/lab-resources.py'))['ssh']('rk')


def remote(code):
    return subprocess.check_output(ssh + ['python3 -c ' + shlex.quote(code)], env=env, text=True, timeout=45)


before_code = '''from pathlib import Path
import hashlib,json,subprocess
library=Path('/usr/lib/aarch64-linux-gnu/libvirglrenderer.so.1.9.0')
active=[]
for proc in Path('/proc').glob('[0-9]*'):
 try:
  exe=(proc/'exe').resolve(strict=True)
  if exe.name.startswith('qemu-system-') or exe.name=='virgl_render_server':active.append(int(proc.name))
 except (OSError,RuntimeError):pass
assert not active,active
assert 'kvm_arm.mode=protected' in Path('/proc/cmdline').read_text()
assert Path('/sys/bus/platform/devices/fb000000.gpu/driver').resolve().name=='pmthor'
assert Path('/sys/devices/system/cpu/online').read_text().strip()=='0-1'
version=subprocess.check_output(['dpkg-query','-W','-f=${Version}','libvirglrenderer1'],text=True).strip()
assert version=='1.1.0-2'
print(json.dumps(dict(version=version,library_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),
                     active_processes=active,system_default_server_exists=Path('/usr/libexec/virgl_render_server').exists())))
'''
before = json.loads(remote(before_code))
target = manifest['remote_server']
subprocess.run(ssh + ['test ! -e ' + shlex.quote(str(Path(target).parent)) + ' && mkdir ' + shlex.quote(str(Path(target).parent))], env=env, check=True, timeout=30)
with source.open('rb') as stream:
    subprocess.run(ssh + ['cat > ' + shlex.quote(target)], env=env, stdin=stream, check=True, timeout=60)
code = '''from pathlib import Path
import hashlib,json,subprocess
p=Path(TARGET);p.chmod(0o755)
dependencies=subprocess.run(['ldd',str(p)],text=True,capture_output=True,timeout=20)
assert dependencies.returncode==0 and 'not found' not in dependencies.stdout,dependencies.stdout+dependencies.stderr
print(json.dumps(dict(server_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                     dependencies=dependencies.stdout,library_sha256=hashlib.sha256(Path('/usr/lib/aarch64-linux-gnu/libvirglrenderer.so.1.9.0').read_bytes()).hexdigest())))
'''.replace('TARGET', repr(target))
after = json.loads(remote(code))
assert after['server_sha256'] == manifest['server_sha256']
assert after['library_sha256'] == before['library_sha256']
runtime = dict(manifest, status='PASS_PINNED_RENDER_SERVER_STAGED_DEPENDENCIES_PRESENT_NO_GPU_RUN',
               Host_library_sha256=before['library_sha256'], before=before, staged=after,
               staging_run=os.environ['RUN_ID'], retention='REPEAT_TEST: pinned helper for this experiment only; system package/default path unchanged')
(B / 'venus-server-r1/runtime.json').write_text(json.dumps(runtime, indent=2) + '\n')
(out / 'venus-server-stage.json').write_text(json.dumps(runtime, indent=2) + '\n')
print(runtime['status'])
