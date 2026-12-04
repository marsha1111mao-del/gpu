"""Build an isolated Host Image with only the standard UDMABUF option enabled."""
from pathlib import Path
import hashlib
import json
import re
import subprocess

B = Path(__file__).resolve().parent
R = B.parents[1]
base = R / 'build/gpu-timeslice-20261114/handoff-build'
source = base / 'workspace/Linux-Host-GPU'
original = base / 'host'
out = B / 'udmabuf-host-r1'
out.mkdir(exist_ok=False)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
inputs = [original / '.config', original / 'arch/arm64/boot/Image', original / 'vmlinux.symvers',
          source / 'drivers/dma-buf/udmabuf.c', source / 'drivers/dma-buf/Kconfig']
before = {str(p.relative_to(R)): sha(p) for p in inputs}
assert sha(original / 'arch/arm64/boot/Image') == '0f99818450b46f5f2b9b3e0457ad85dd60640de6a9843f6c9f2440a4a3b24843'
build = out / 'host'
subprocess.run(['cp', '-a', '--reflink=auto', str(original), str(build)], check=True, timeout=180)
subprocess.run([str(source / 'scripts/config'), '--file', str(build / '.config'), '--enable', 'UDMABUF'], check=True)
common = ['make', '-C', str(source), 'O=' + str(build), 'ARCH=arm64',
          'CROSS_COMPILE=aarch64-linux-gnu-', 'LOCALVERSION=-opencca-pmthor-opp3']
commands = []
for name, suffix in (('olddefconfig', ['olddefconfig']), ('Image', ['-j12', 'Image'])):
    command = common + suffix
    with (out / (name + '.log')).open('w') as stream:
        result = subprocess.run(command, cwd=R, stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
    commands.append({'command': command, 'exit': result.returncode})
    assert result.returncode == 0, name
    if name == 'olddefconfig':
        expected = (original / '.config').read_text().replace('# CONFIG_UDMABUF is not set', 'CONFIG_UDMABUF=y')
        assert (build / '.config').read_text() == expected, 'Review any additional config change before building/deploying'
image = build / 'arch/arm64/boot/Image'
banners = re.findall(rb'Linux version [^\x00\n]+', image.read_bytes())
banner = next(x.decode().strip() for x in reversed(banners) if re.search(rb'#\d+ SMP', x))
assert banner.split()[2] == (original / 'include/config/kernel.release').read_text().strip() == '6.12.0-opencca-pmthor-opp3'
assert 'CONFIG_UDMABUF=y' in (build / '.config').read_text()
for name, digest in before.items():
    assert sha(R / name) == digest, name
record = {'status': 'PASS_ISOLATED_HOST_UDMABUF_ONLY_BUILD_NOT_DEPLOYED', 'commands': commands,
          'image': str(image), 'image_sha256': sha(image), 'embedded_release': banner.split()[2],
          'embedded_banner': banner, 'config_sha256': sha(build / '.config'),
          'configuration_change': {'UDMABUF': ['not set', 'y']},
          'original_inputs_unchanged_SHA256': before,
          'scope': 'Same frozen kernel source/toolchain/LOCALVERSION, only standard builtin UDMABUF enabled. No RMM, Guest, GPU driver, library or benchmark source change. Qualification and matched model comparisons required before any performance conclusion.'}
(out / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
print(record['status'], record['image_sha256'], banner)
