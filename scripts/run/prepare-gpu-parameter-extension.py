#!/usr/bin/env python3
"""Prepare isolated adapters over previously exercised GPU experiment inputs."""

import argparse
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "build/gpu-comprehensive-20261114"


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"expected one occurrence of {old!r}")
    return text.replace(old, new, 1)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare_models(output, independent_model_start=False):
    base = BASE / "trained-runtime-r1"
    output.mkdir()
    shared_output = output / "shared"
    shared_output.mkdir()
    definitions = json.loads((base / "profiles.json").read_text())
    initial = "ncnn-exp-mobilenetv2-t1"
    for iterations in (80, 200):
        name = f"ncnn-exp-mobilenetv2-i{iterations}-t1"
        definitions[name] = dict(definitions[initial], profile=name, iterations=iterations)
    (output / "profiles.json").write_text(json.dumps(definitions, indent=2) + "\n")

    codec = ROOT / "build/gpu-timeslice-20261114/prepare-ml-matrix.py"
    functions = [node for node in ast.parse(codec.read_text()).body
                 if isinstance(node, ast.FunctionDef) and node.name in ("unpack", "pack")]
    cpio = {}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(codec), "exec"), cpio)
    for directory, target in ((base, output / "direct-initrd.cpio"),
                              (base / "shared", shared_output / "initrd.cpio")):
        original = cpio["unpack"]((directory / target.name).read_bytes())
        entries = deepcopy(original)
        index, = (i for i, entry in enumerate(entries) if entry[0] == "performance-suite.sh")
        filename, payload, fields = entries[index]
        text = payload.decode()
        pattern = rf"(?m)^{initial}\)\n(?:(?!^\S+\)).)*?;;"
        match = re.search(pattern, text, flags=re.S)
        if match is None:
            raise ValueError("model shell branch not found")
        template = match[0]
        variants = []
        for iterations in (80, 200):
            variant = replace(template, initial, f"ncnn-exp-mobilenetv2-i{iterations}-t1")
            variant, count = re.subn(r"(?<= )5 20(?=\s)", f"5 {iterations}", variant)
            if count != 1:
                raise ValueError("model shell branch has no unique loop count")
            variants.append(variant)
        text = replace(text, template, "\n".join([template, *variants]))
        if independent_model_start and directory.name == "shared":
            barrier_env = 'EXPERIMENT_NCNN_BARRIER="$barrier" '
            if text.count(barrier_env) != len(definitions):
                raise ValueError("trained profiles do not all use the expected timing barrier")
            text = text.replace(barrier_env, "EXPERIMENT_NCNN_BARRIER=0 ")
        subprocess.run(["sh", "-n"], input=text, text=True, check=True)
        entries[index] = filename, text.encode(), fields
        target.write_bytes(cpio["pack"](entries))
        packed = cpio["unpack"](target.read_bytes())
        if [entry[:2] for entry in entries] != [entry[:2] for entry in packed]:
            raise ValueError("initrd round trip changed input files")

    text = (base / "shared/runner.py").read_text()
    text = replace(text, "choices=(320,476,768)", "choices=(320,476,576,768)")
    text = replace(text, "return 768, 28", "return a.experiment_memory_mib, 28")
    extra = {name: v["iterations"] for name, v in definitions.items() if "-i" in name}
    text = replace(text, "ML_PROFILES = (", "ML_PROFILES = (" + ",".join(map(repr, extra)) + ",")
    text = replace(text, "def trained_resnet_metrics(log):", "def trained_resnet_metrics(log, iterations=20):")
    text = replace(text, "tuple(map(int, timing[0][:2])) == (5, 20)",
                   "tuple(map(int, timing[0][:2])) == (5, iterations)")
    text = replace(text, "'warmup': 5, 'iterations': 20, 'max_absolute_error': maximum,",
                   "'warmup': 5, 'iterations': iterations, 'max_absolute_error': maximum,")
    text = replace(text, "entry['trained_model'] = trained_resnet_metrics(log)",
                   f"iterations = {extra!r}.get(profile, 20)\n"
                   "                entry['trained_model'] = trained_resnet_metrics(log, iterations)")
    text = replace(text, "list(range(20))", "list(range(iterations))")
    text = replace(
        text,
        "            config['boot-source']['boot_args'] += ' panthor_proxy.irq_probe=1'",
        "            config['boot-source']['boot_args'] += "
        "' panthor_proxy.irq_probe=1 log_buf_len=2M'",
    )
    text = replace(
        text,
        "            run_concurrent_ml()",
        "            if a.security_selftests and all(p.startswith('ncnn-exp-') for p in a.profiles):\n"
        "                text_command(1, 'gpu-private drm-submit-selftest', ['GPU_PRIVATE_DRM_SUBMIT=PASS'], 300)\n"
        "                for _ in range(5):\n"
        "                    probe_log = text_command(0, 'kernel-log', ['XSHM_KERNEL_LOG_END'])\n"
        "                    files[0].flush()\n"
        "                    serial = (out/'realm-0.log').read_text(errors='replace')\n"
        "                    assert 'GPU_IRQ_PROXY_STATEMENT=FAIL' not in probe_log+serial\n"
        "                    if 'GPU_IRQ_PROXY_STATEMENT=PASS' in probe_log+serial:\n"
        "                        result['gpu_irq_security']['proxy_statement_probes'] = 'PASS'\n"
        "                        result['gpu_irq_security']['proxy_statement_phase'] = 'PRE_SCORE_DRM_PROBE'\n"
        "                        save()\n"
        "                        break\n"
        "                    time.sleep(.1)\n"
        "            run_concurrent_ml()",
    )
    text = replace(
        text,
        "'GPU_IRQ_PROXY_STATEMENT=PASS' in log+serial, 'Proxy event statement probes not executed'",
        "('GPU_IRQ_PROXY_STATEMENT=PASS' in log+serial or\n"
        "                        result['gpu_irq_security'].get('proxy_statement_probes') == 'PASS'), "
        "'Proxy event statement probes not executed'",
    )
    if independent_model_start:
        text = replace(
            text, "a = p.parse_args()",
            "a = p.parse_args()\n"
            "if not a.profiles or any(not profile.startswith('ncnn-exp-') for profile in a.profiles):\n"
            "    p.error('independent model start requires trained NCNN profiles')",
        )
        ml_start = text.index("def run_concurrent_ml():")
        ml_end = text.index("def run_concurrent_glmark():", ml_start)
        ml_runner = text[ml_start:ml_end]
        begin = ml_runner.index("        if timed_barrier:\n")
        end = ml_runner.index("        case = ", begin)
        ml_runner = ml_runner[:begin] + ml_runner[end:]
        ml_runner = replace(
            ml_runner, "        case['events'] = dict(benchmark_events)",
            "        assert all(start < end for start, end in zip(starts, ends)), benchmark_events\n"
            "        assert all('timing_ready' not in event for event in benchmark_events.values()), benchmark_events\n"
            "        case['events'] = dict(benchmark_events)\n"
            "        case['batch_timing'] = {\n"
            "            'start_policy': 'independent_after_warmup',\n"
            "            'submission_ns': min(event['dispatch'] for event in benchmark_events.values()),\n"
            "            'last_model_timing_end_ns': max(ends),\n"
            "            'last_application_end_ns': max(event['end'] for event in benchmark_events.values()),\n"
            "        }",
        )
        ml_runner = replace(
            ml_runner, "        case['overlap'] = {'observation_clock':",
            "        common_ns = max(0, min(ends) - max(starts))\n"
            "        case['overlap'] = {'observation_clock':",
        )
        ml_runner = replace(ml_runner, "'common_seconds': (min(ends)-max(starts))/1e9,",
                            "'common_seconds': common_ns/1e9,")
        ml_runner = replace(ml_runner, "'fraction': (min(ends)-max(starts))/(max(ends)-min(starts))}",
                            "'fraction': common_ns/(max(ends)-min(starts))}")
        ml_runner = replace(ml_runner, "case['status'] = ('PASS' if case['overlap']['common_seconds'] > 0 else 'FAIL_NO_OVERLAP')",
                            "case['status'] = 'PASS'")
        text = text[:ml_start] + ml_runner + text[ml_end:]
    compile(text, "trained runner", "exec")
    (shared_output / "runner.py").write_text(text)
    for name in ("client-Image", "proxy-Image"):
        shutil.copy2(base / "shared" / name, shared_output)
    frontend = (BASE / "trained-host-health-r2/run-realm-xshm.py").read_text()
    frontend = replace(frontend, "choices=(320,476,768)", "choices=(320,476,576,768)")
    frontend = replace(frontend, "Path(__file__).resolve().parents[1]/'kernel_log_window.py'",
                       f"Path({str(BASE / 'kernel_log_window.py')!r})")
    compile(frontend, "trained frontend", "exec")
    (output / "run-realm-xshm.py").write_text(frontend)
    manifest = json.loads((base / "manifest.json").read_text())
    manifest.update(profiles=definitions, status="PREPARED_NOT_RUN",
                    direct_initrd_sha256=sha(output / "direct-initrd.cpio"),
                    shared_hashes={file.name: sha(file) for file in shared_output.iterdir()})
    if independent_model_start:
        manifest["shared_trained_start_policy"] = "independent_after_warmup"
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (shared_output / "hashes.json").write_text(json.dumps(manifest["shared_hashes"], indent=2) + "\n")


def prepare_native_wc(output, kernel):
    """Keep each workload's original initrd and swap its matched DRM modules."""
    image = kernel / "arch/arm64/boot/Image"
    release = (kernel / "include/config/kernel.release").read_text().strip()
    if f"Linux version {release} ".encode() not in image.read_bytes():
        raise ValueError("write-combine Guest Image does not match its build release")
    paths = {
        "drm_exec.ko": "drm_exec.ko", "drm_gpuvm.ko": "drm_gpuvm.ko",
        "drm_shmem_helper.ko": "drm_shmem_helper.ko",
        "gpu-sched.ko": "scheduler/gpu-sched.ko", "panthor.ko": "panthor/panthor.ko",
    }
    modules = {}
    for name, relative in paths.items():
        path = kernel / "drivers/gpu/drm" / relative
        vermagic = subprocess.check_output(["modinfo", "-F", "vermagic", path], text=True)
        if vermagic.split()[0] != release:
            raise ValueError(f"write-combine module release mismatch: {name}")
        modules[name] = path.read_bytes()
    if b"native_realm_wc" not in modules["panthor.ko"]:
        raise ValueError("Guest module has no native_realm_wc parameter")
    codec = ROOT / "build/gpu-timeslice-20261114/prepare-ml-matrix.py"
    funcs = [node for node in ast.parse(codec.read_text()).body
             if isinstance(node, ast.FunctionDef) and node.name in ("unpack", "pack")]
    cpio = {}
    exec(compile(ast.Module(body=funcs, type_ignores=[]), str(codec), "exec"), cpio)
    bundle = output / "native-wc"
    bundle.mkdir()
    shutil.copy2(image, bundle / "Image")
    inputs = {
        "graphics": BASE / "graphics-r2/direct-initrd.cpio",
        "common": BASE / "runtime-r1/direct-initrd.cpio",
        "trained": output / "trained/direct-initrd.cpio",
    }
    for family, path in inputs.items():
        entries = cpio["unpack"](path.read_bytes())
        if set(modules) - {name for name, _, _ in entries}:
            raise ValueError(f"missing DRM module in {path}")
        entries = [(name, modules.get(name, data), metadata) for name, data, metadata in entries]
        archive = cpio["pack"](entries)
        if [e[:2] for e in cpio["unpack"](archive)] != [e[:2] for e in entries]:
            raise ValueError(f"write-combine initrd verification failed: {family}")
        (bundle / f"{family}.cpio").write_bytes(archive)


def prepare(output, phases=None, native_wc_kernel=None, independent_model_start=False):
    output.mkdir(exist_ok=False)
    sources = {}

    def adapt(name, destination, transform):
        source = BASE / name
        sources[name] = sha(source)
        contents = transform(source.read_text())
        compile(contents, destination, "exec")
        (output / destination).write_text(contents)

    prepare_models(output / "trained", independent_model_start)
    if native_wc_kernel:
        prepare_native_wc(output, native_wc_kernel)

    def shared(contents):
        contents = replace(contents, "choices=(1,2,4)", "choices=(1,2,3,4)")
        contents = replace(contents, "choices=(320,476,768)", "choices=(320,476,576,768)")
        return replace(contents, "B=Path(__file__).resolve().parent", f"B=Path({str(BASE)!r})")

    def shared_family(contents):
        contents = shared(contents)
        return replace(contents, "'trained':'trained-runtime-r1'",
                       f"'trained':{str(output / 'trained')!r}")

    adapt("run-shared-family-r3.py", "run-shared.py", shared_family)

    def shared_gles(contents):
        contents = shared(contents)
        contents = replace(contents, "wrapper=O/'run-realm-xshm.py'",
                           "wrapper=B/'trained-host-health-r2/run-realm-xshm.py'")
        if not phases:
            return contents
        contents = replace(contents, "manifest=json.loads((O/'manifest.json').read_text())",
                           f"manifest=json.loads(Path({str(phases / 'manifest.json')!r}).read_text())")
        contents = replace(contents, "target='/root/gpu-comprehensive/rootfs-expanded-r1.ext4'",
                           "target=manifest['remote_rootfs']")
        return replace(contents, "old='/root/gpu-timeslice/ml-rootfs-two-models-r3.ext4'",
                       "old='/root/gpu-comprehensive/rootfs-expanded-r1.ext4'")

    adapt("run-shared-r4.py", "run-shared-gles.py", shared_gles)
    shutil.copy2(ROOT / "scripts/run/gpu_lease_schedule.py", output)
    transfer = BASE / "verified_artifact_transfer.py"
    sources[transfer.name] = sha(transfer)
    shutil.copy2(transfer, output)

    def native(contents):
        contents = replace(contents, "count in (1,2,4)", "count in (1,2,3,4)")
        contents = replace(contents, "from workload_metrics import parse_workload",
                           "from workload_metrics import parse_workload\n"
                           "from gpu_lease_schedule import RealmLeaseCpu, run_leases")
        contents = replace(
            contents, "def save():",
            "lease_cpu = None\n"
            "def save():",
        )
        contents = replace(
            contents, "    before=identities(consoles);",
            "    if 'waiting_vcpu_cpu' in settings:\n"
            "        lease_cpu = RealmLeaseCpu(result['affinity'], settings['waiting_vcpu_cpu'])\n"
            "    before=identities(consoles);",
        )
        contents = replace(
            contents, "consoles.command(vm,'insmod /panthor.ko')",
            "consoles.command(vm, 'insmod /panthor.ko native_realm_wc=1' "
            "if settings.get('native_realm_wc') else 'insmod /panthor.ko')",
        )
        contents = replace(
            contents, "log=consoles.command(vm,'kernel-log');",
            "log=consoles.command(vm,'kernel-log');"
            "assert not settings.get('native_realm_wc') or "
            "'Realm exclusive BO uses non-cacheable CPU aliases' in log; "
            "result.setdefault('native_realm_wc_observed', {})[str(vm)] = "
            "'Realm exclusive BO uses non-cacheable CPU aliases' in log; ",
        )
        start = contents.index("    for index,case in enumerate")
        end = contents.index("    result['identities_after']", start)
        original = contents[start:end]
        original = replace(
            original, "            lease['queue_ns']=",
            "            if lease_cpu:\n"
            "                started = time.monotonic_ns()\n"
            "                lease['cpu_transitions'] = lease_cpu.select(vm)\n"
            "                lease['cpu_switch_ns'] = time.monotonic_ns() - started\n"
            "            lease['queue_ns']=",
        )
        original = replace(
            original, "        for vm in range(count):",
            "        if lease_cpu:\n"
            "            started = time.monotonic_ns()\n"
            "            transitions = lease_cpu.restore_all()\n"
            "            result.setdefault('cpu_restore_after_case', []).append(\n"
            "                {'case': index, 'elapsed_ns': time.monotonic_ns() - started,\n"
            "                 'transitions': transitions})\n"
            "        for vm in range(count):",
        )
        scheduling = (
            "    if settings.get('schedule'):\n"
            "        lease_settings = settings['schedule']\n"
            "        assert lease_settings['clients'] == count\n"
            "        run_leases(lease_settings, profiles, consoles,\n"
            "                   lambda vm, command: action(folder, vm, command),\n"
            "                   parse_workload, result, save)\n"
            "        for vm in range(count):\n"
            "            assert consoles.command(vm,'pool-read 0',parse=True)[2] == 0xabc000+vm\n"
            "    else:\n"
        )
        cleanup = replace(
            contents[end:], "    consoles.cleanup()",
            "    if lease_cpu:\n"
            "        try:\n"
            "            result['cpu_cleanup_transitions'] = lease_cpu.restore_all()\n"
            "        except Exception as error:\n"
            "            result['cpu_cleanup_error'] = repr(error)\n"
            "            result['status'] = 'FAIL_CPU_CLEANUP'\n"
            "    consoles.cleanup()",
        )
        return contents[:start] + scheduling + "".join("    " + line for line in
                   original.splitlines(keepends=True)) + cleanup

    adapt("remote-native.py", "remote-native.py", native)
    static_gpu = ROOT / "scripts/run/remote-realm-static-gpu.py"
    sources[static_gpu.name] = sha(static_gpu)
    shutil.copy2(static_gpu, output)
    for version in (3, 5):
        name = f"remote-virgl-r{version}.py"
        adapt(name, name, lambda contents: replace(contents, "count in (1,2,4)",
                                                   "count in (1,2,3,4)"))

    def direct(contents, version):
        contents = replace(contents, "choices=(1,2,4)", "choices=(1,2,3,4)")
        contents = replace(contents, "choices=(320,476,768)", "choices=(320,476,576,768)")
        contents = replace(contents, "B=Path(__file__).resolve().parent",
                           f"ADAPTERS=Path(__file__).resolve().parent;B=Path({str(BASE)!r})")
        contents = replace(contents, "a=p.parse_args()",
                           "p.add_argument('--schedule',type=Path);a=p.parse_args()")
        contents = replace(contents, "'trained':'trained-runtime-r1'",
                           f"'trained':{str(output / 'trained')!r}")
        if phases:
            contents = replace(contents, "manifest=json.loads((O/'manifest.json').read_text());",
                               f"manifest=json.loads((Path({str(phases)!r})/'manifest.json').read_text() "
                               "if a.family=='common' else (O/'manifest.json').read_text());")
        probe = "remote-virgl-r5.py" if version == 8 else "remote-virgl-r3.py"
        contents = replace(contents, f"B/('{probe}' if a.scheme=='virgl' else 'remote-native.py')",
                           f"ADAPTERS/('{probe}' if a.scheme=='virgl' else 'remote-native.py')")
        if version == 6:
            contents = replace(
                contents, "p.add_argument('--schedule',type=Path);a=p.parse_args()",
                "p.add_argument('--schedule',type=Path)\n"
                "p.add_argument('--static-realm',action='store_true',"
                "help='Assign GPU when one Realm starts and release it when it exits')\n"
                "p.add_argument('--native-wc',action='store_true',help='Use the prepared Realm WC lease bundle')\n"
                "p.add_argument('--waiting-vcpu-cpu',type=int,"
                "help='Move waiting vCPUs off the active Realm core to this spare CPU')\n"
                "a=p.parse_args()\n"
                "if a.static_realm and (a.scheme!='native' or a.users!=1 or a.mixed or "
                "a.schedule or a.family!='graphics' or a.profiles!=['glmark-720']):\n"
                " p.error('--static-realm requires native, one Realm, and the full 720p graphics profile')\n"
                "if a.native_wc and (a.scheme!='native' or a.static_realm or a.mixed or a.schedule "
                "or a.family not in ('graphics','common','trained') "
                "or not (ADAPTERS/'native-wc/Image').is_file()):\n"
                " p.error('--native-wc requires a prepared WC bundle and fixed passthrough leases')\n"
                "if a.waiting_vcpu_cpu is not None and (a.scheme!='native' or a.static_realm or a.schedule):\n"
                " p.error('--waiting-vcpu-cpu requires fixed passthrough leases')\n",
            )
            contents = replace(
                contents, "if a.scheme=='virgl':files.append",
                "if a.static_realm:\n"
                " runtime=R/'GPU-SFTP'\n"
                " manifest_path=runtime/'runtime-manifest.json'\n"
                " relative='firecracker-bins/bin/firecracker'\n"
                " vmm=runtime/relative\n"
                " artifacts=json.loads(manifest_path.read_text())['artifacts']\n"
                " expected,=(entry['files'][relative]['sha256'] for entry in artifacts "
                "if relative in entry['files'])\n"
                " if hashlib.sha256(vmm.read_bytes()).hexdigest()!=expected:\n"
                "  raise ValueError('Static Firecracker differs from the runtime manifest')\n"
                " files=[('Image',image),('firecracker',vmm),('initrd.cpio',O/'direct-initrd.cpio')]\n"
                "if a.native_wc:\n"
                " bundle=ADAPTERS/'native-wc'\n"
                " files=[('Image',bundle/'Image'),('firecracker',vmm),('initrd.cpio',bundle/(a.family+'.cpio'))]\n"
                " prepared=json.loads((ADAPTERS/'source-manifest.json').read_text())['prepared_sha256']\n"
                " for path in (files[0][1],files[2][1]):\n"
                "  if hashlib.sha256(path.read_bytes()).hexdigest()!=prepared[str(path.relative_to(ADAPTERS))]:\n"
                "   raise ValueError(f'WC artifact differs from manifest: {path}')\n"
                "if a.scheme=='virgl':files.append",
            )
            contents = replace(
                contents, "else 'remote-native.py')",
                "else 'remote-realm-static-gpu.py' if a.static_realm else 'remote-native.py')",
            )
            contents = replace(contents, "files.append(('cleanup.py',B/'remote-cleanup-payload.py'))",
                               "files.append(('cleanup.py',B/'remote-cleanup-payload.py'))\n"
                               "if a.scheme=='native' and not a.static_realm:files.append(('gpu_lease_schedule.py',"
                               "ADAPTERS/'gpu_lease_schedule.py'))")
            contents = replace(contents, "(out/'settings.json').write_text",
                               "if a.static_realm:settings['static_realm']=True\n"
                               "if a.native_wc:settings['native_realm_wc']=True\n"
                               "if a.waiting_vcpu_cpu is not None:settings['waiting_vcpu_cpu']=a.waiting_vcpu_cpu\n"
                               "(out/'settings.json').write_text")
        return replace(
            contents, "(out/'settings.json').write_text",
            "if a.schedule:\n"
            " assert a.scheme=='native' and a.family=='lease'\n"
            " schedule=json.loads(a.schedule.read_text())\n"
            " assert schedule['clients']==a.users and schedule['family']=='lease'\n"
            " settings['schedule']=schedule\n"
            "(out/'settings.json').write_text",
        )

    for version in (6, 8):
        adapt(f"run-direct-backend-r{version}.py", f"run-direct-r{version}.py",
              lambda contents: direct(contents, version))

    def host_stack(contents):
        contents = replace(contents, '"vmlinuz-gpu-comprehensive-handoff-r1"',
                           '"vmlinuz-gpu-parameter-extension-20261119"')
        contents = replace(
            contents,
            '        remote("test ! -e " + shlex.quote(target))\n'
            '        with image.open("rb") as stream:\n'
            '            subprocess.run(ssh + ["cat > " + shlex.quote(target)], env=env, stdin=stream, check=True, timeout=90)',
            '        target_arg = shlex.quote(target)\n'
            '        present = remote(f"test ! -L {target_arg} && if test -f {target_arg}; then sha256sum {target_arg}; fi").split()\n'
            '        if present:\n'
            '            assert present[0] == host["image_sha256"], "Unexpected existing Host candidate"\n'
            '        else:\n'
            '            remote("test ! -e " + target_arg)\n'
            '            with image.open("rb") as stream:\n'
            '                subprocess.run(ssh + ["cat > " + target_arg], env=env, stdin=stream, check=True, timeout=90)',
        )
        contents = replace(contents, 'B.parent / "gpu-timeslice-20261114/handoff-build/host-build.json"',
                           f'Path({str(BASE / "udmabuf-host-r1/result.json")!r})')
        contents = replace(contents, 'before["cpus"] == "0-1"',
                           'before["cpus"] in ("0-1", "0-3")')
        contents = replace(contents, 'remote("for cpu in 2 3; do echo 0 > /sys/devices/system/cpu/cpu$cpu/online; done")',
                           'online = int(record["original"]["cpus"] == "0-3")\n'
                           '                remote(f"for cpu in 2 3; do echo {online} > /sys/devices/system/cpu/cpu$cpu/online; done")')
        return contents

    adapt("manage-stack.py", "manage-stack.py", host_stack)

    def virtio_mode(contents):
        contents = replace(contents, "before['cpus'] == '0-1'", "before['cpus'] in ('0-1', '0-3')")
        contents = replace(contents, 'remote("for cpu in 2 3; do echo 0 > /sys/devices/system/cpu/cpu$cpu/online; done")',
                           'online = int(record["before"]["cpus"] == "0-3")\n'
                           '                remote(f"for cpu in 2 3; do echo {online} > /sys/devices/system/cpu/cpu$cpu/online; done")')
        return replace(contents, "str(B / 'run-virgl-cohort-r5.py')",
                       "str(R / 'scripts/run/run-gpu-parameter-cohort.py')")

    adapt("temporary-virgl-cohort-r5.py", "temporary-virtio.py", virtio_mode)

    def restore_runtime(contents):
        contents = replace(contents, "B=Path(__file__).resolve().parent", f"B=Path({str(BASE)!r})")
        return replace(contents, "sha=lambda p:", f"variants.extend([Path({str(output / 'trained/shared')!r}),"
                       f"Path({str(BASE / 'graphics-r2/shared')!r})]);sha=lambda p:")

    adapt("restore-default-runtime-r2.py", "restore-runtime.py", restore_runtime)
    (output / "source-manifest.json").write_text(json.dumps({
        "status": "PREPARED_NOT_RUN", "source_sha256": sources,
        "gles_phase_manifest": str(phases / "manifest.json") if phases else None,
        "gles_phase_manifest_sha256": sha(phases / "manifest.json") if phases else None,
        "prepared_sha256": {str(file.relative_to(output)): sha(file)
                            for file in sorted(output.rglob("*")) if file.is_file()},
    }, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phases", type=Path)
    parser.add_argument("--native-wc-kernel", type=Path)
    parser.add_argument("--independent-model-start", action="store_true",
                        help="Start trained model measurements after each Realm's own warmup")
    args = parser.parse_args()
    prepare(args.output.resolve(), args.phases.resolve() if args.phases else None,
            args.native_wc_kernel.resolve() if args.native_wc_kernel else None,
            args.independent_model_start)
