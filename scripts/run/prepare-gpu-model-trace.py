#!/usr/bin/env python3
"""Make timed cohorts from verified shared and virtio GPU adapters."""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil

from gpu_arrival_cases import GEMM_PROFILE, gemm_arrival_cases
from gpu_fixed_frame_metrics import FRAME_PROFILE, fixed_frame_command

ROOT = Path(__file__).resolve().parents[2]
COMMON = ROOT / "build/gpu-comprehensive-20261114"
HISTORICAL = ROOT / "build/gpu-wc-handoff-20261119/adapters"
TRACE = Path(__file__).with_name("gpu_request_trace.py")
FRAME_METRICS = TRACE.with_name("gpu_fixed_frame_metrics.py")
FENCE_METRICS = TRACE.with_name("gpu_fence_measurement.py")
MODEL_MEMORY_METRICS = TRACE.with_name("gpu_model_memory_measurement.py")
HEAVY = "ncnn-exp-resnet50-t1"
LIGHT = "ncnn-exp-mobilenetv2-i200-t1"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text())


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def rewritten(text, head, tail, replacement):
    start = text.index(head)
    end = text.index(tail, start + len(head))
    return text[:start] + replacement + text[end:]


def job(vm, profile, offset=0):
    return {"vm": vm, "profile": profile, "arrival_ms": offset}


def scale_traces():
    return [
        (f"scale-u{clients}-t{trial}", [job(vm, GEMM_PROFILE) for vm in range(clients)])
        for clients in range(1, 5) for trial in range(1, 4)
    ]


def fence_traces():
    return [(profile, [job(vm, profile) for vm in range(2)]) for profile in (
        "ml-exp-gemm64-b1", "ml-exp-gemm128-b1", "ml-exp-gemm512-b1",
        "ml-exp-copy256-b1", "ml-exp-copy256-b4", "ml-exp-copy256-b16",
        "ml-exp-copy1920-b1", "ml-exp-copy256-b1",
    )]


def model_memory_traces():
    return [
        (f"{model}-memory-{trial}", [job(vm, profile) for vm in range(2)])
        for model, profile in (("mobilenetv2", LIGHT), ("resnet50", HEAVY))
        for trial in range(1, 3)
    ]


def build_shared(output, traces, family, fence=False, model_memory=False):
    bundle = output / family
    runner = bundle / "shared/runner.py"
    source = runner.read_text()
    profiles = read(bundle / "profiles.json")
    helper = "\n".join(path.read_text() for path in (
        TRACE, COMMON / "workload_metrics-r2.py", FRAME_METRICS,
    ))
    if fence:
        helper += "\n" + FENCE_METRICS.read_text()
    if model_memory:
        helper += "\n" + MODEL_MEMORY_METRICS.read_text()
    body = """
class TraceConsole:
    buffers = buffers

    def pump(self, timeout):
        for key, _ in sel.select(timeout):
            vm = key.data
            data = os.read(key.fd, 65536)
            if not data:
                raise RuntimeError(f"Realm {vm} stopped during workload")
            files[vm].write(data)
            files[vm].flush()
            buffers[vm] += data


def run_concurrent_ml():
    definitions = PROFILES
    cases = TRACES
    result["concurrent_ml"] = []

    def submit(job):
        stream = processes[job["vm"]].stdin
        stream.write(f'performance {job["profile"]}\\n'.encode())
        stream.flush()

    def parse(log, job):
        assert "PERFORMANCE_CASE_RESULT=PASS" in log
        definition = definitions[job["profile"]]
        if definition.get("type") == "fixed-frame":
            return parse_fixed_frames(log, definition)
        metrics = parse_workload(log, definition, backend="panvk")
        return FENCE_RESULT

    for name, requests in cases:
        if max(item["vm"] for item in requests) + 1 != a.clients:
            continue
        if name.startswith(("mobilenetv2-memory-", "resnet50-memory-")) and requests[0]["profile"] not in a.profiles:
            continue
        case = {"id": name}
        result["concurrent_ml"].append(case)

        def progress(state):
            case.update(state)
            save()

        selected = [dict(item, vm=item["vm"] + 1) for item in requests]
        run_trace(selected, TraceConsole(), submit, parse, b"XSHM_COMMAND_EXIT=", progress)
    assert result["concurrent_ml"], "No traces for the requested Client count"


"""
    body = body.replace("PROFILES", repr(profiles)).replace("TRACES", repr(traces))
    check = "fence_measurements" if fence else "model_memory_measurements" if model_memory else None
    body = body.replace("FENCE_RESULT", f"{check}(log, metrics)" if check else "metrics")
    text = rewritten(source, "def run_concurrent_ml():", "def run_concurrent_glmark():",
                     helper + "\n" + body)
    compile(text, str(runner), "exec")
    runner.unlink()
    runner.write_text(text)
    manifest = read(bundle / "manifest.json")
    manifest["shared_hashes"]["runner.py"] = sha(runner)
    write(bundle / "manifest.json", manifest)
    write(bundle / "shared/hashes.json", manifest["shared_hashes"])


def build_virtio(output, traces, family, fence=False, model_memory=False):
    runner = output / ("remote-virgl-r5.py" if family == "trained" else "remote-virgl-r3.py")
    source = runner.read_text()
    extra = TRACE.read_text() + "\n" + FRAME_METRICS.read_text() + "\n" + """
def submit_request(job):
    definition = profiles[job["profile"]]
    if definition.get("type") == "fixed-frame":
        consoles.send(job["vm"], fixed_frame_command(definition) + FRAME_COMMAND_EXIT)
        return
    command, _, _ = command_for(definition, job["index"])
    if definition.get("type") == "trained":
        before = "EXPERIMENT_NCNN_BARRIER=1"
        assert command.count(before) == 1
        command = command.replace(before, "EXPERIMENT_NCNN_BARRIER=0")
    else:
        before = " 1; status=$?"
        assert command.count(before) == 1
        command = command.replace(before, " 0; status=$?")
    consoles.send(job["vm"], command)


def parse_request(log, job):
    definition = profiles[job["profile"]]
    trained = definition.get("type") == "trained"
    if definition.get("type") == "fixed-frame":
        metrics = parse_fixed_frames(log, definition)
    else:
        metrics = parse_workload(log, definition, backend="venus" if trained else "panvk")
    if not trained:
        assert "virgl" in metrics["renderer"].lower()
    return metrics


"""
    marker = "; status=$?; printf 'EXPERIMENT_%s=%s\\n' COMMAND_EXIT \"$status\""
    extra = extra.replace("FRAME_COMMAND_EXIT", repr(marker))
    if fence:
        extra = FENCE_METRICS.read_text() + "\n" + extra.replace(
            "    return metrics\n", "    return fence_measurements(log, metrics)\n", 1,
        )
    if model_memory:
        extra = MODEL_MEMORY_METRICS.read_text() + "\n" + extra.replace(
            "    return metrics\n", "    return model_memory_measurements(log, metrics)\n", 1,
        )
    position = source.index("try:\n")
    source = source[:position] + extra + source[position:]
    body = """
    traces = TRACES
    for name, requests in traces:
        if max(item["vm"] for item in requests) + 1 != count:
            continue
        if name.startswith(("mobilenetv2-memory-", "resnet50-memory-")) and not any(
            item["profile"] == requests[0]["profile"] for item in settings["cases"]
        ):
            continue
        case = {"id": name}
        result["cases"].append(case)

        def progress(state):
            case.update(state)
            save()

        run_trace(requests, consoles, submit_request, parse_request, b"EXPERIMENT_COMMAND_EXIT=", progress)
    assert result["cases"], "No traces for the requested Client count"
"""
    body = body.replace("TRACES", repr(traces))
    source = rewritten(source, "    for index,case in enumerate(settings['cases']):",
                       "    result['identities_after']", body)
    compile(source, str(runner), "exec")
    runner.write_text(source)


def build_render_initrd(original, destination, profiles):
    codec_path = ROOT / "build/gpu-timeslice-20261114/prepare-ml-matrix.py"
    codec = {}
    definitions = [n for n in ast.parse(codec_path.read_text()).body
                   if isinstance(n, ast.FunctionDef) and n.name in ("pack", "unpack")]
    exec(compile(ast.Module(body=definitions, type_ignores=[]), str(codec_path), "exec"), codec)
    entries = []
    for name, data, metadata in codec["unpack"](original.read_bytes()):
        if name == "performance-suite.sh":
            suite = data.decode()
            before = "\n" + HEAVY + ")\n"
            for profile in ("fixed-frames", "continuous-terrain"):
                command = fixed_frame_command(profiles[profile])
                case = f"""
{profile})
    rc=0
    {command} || rc=$?
    if [ "$rc" = 0 ]; then echo PERFORMANCE_CASE_RESULT=PASS; else echo PERFORMANCE_CASE_RESULT=FAIL; fi
    exit "$rc" ;;
"""
                assert suite.count(before) == 1
                suite = suite.replace(before, case + before)
            data = suite.encode()
        entries.append((name, data, metadata))
    destination.unlink(missing_ok=True)
    destination.write_bytes(codec["pack"](entries))


def point_virtio_trained(output, trained):
    adapter = output / "run-direct-r8.py"
    source = adapter.read_text()
    expected = repr(str(HISTORICAL / "trained"))
    assert source.count(expected) == 1
    source = source.replace(expected, repr(str(trained)))
    compile(source, str(adapter), "exec")
    adapter.write_text(source)


def render_inputs(output, image_manifest):
    trained = output / "trained"
    profiles = read(trained / "profiles.json")
    profiles["fixed-frames"] = FRAME_PROFILE
    profiles["continuous-terrain"] = dict(
        FRAME_PROFILE, scenes={"terrain": {"frames": 900, "options": ""}},
    )
    write(trained / "profiles.json", profiles)
    manifest = read(trained / "manifest.json")
    manifest.update(read(image_manifest))
    initrd = trained / "shared/initrd.cpio"
    build_render_initrd(initrd, initrd, profiles)
    manifest["shared_hashes"]["initrd.cpio"] = sha(initrd)
    write(trained / "manifest.json", manifest)
    write(trained / "shared/hashes.json", manifest["shared_hashes"])
    point_virtio_trained(output, trained)
    traces = [
        ("fixed-frames", [job(0, "fixed-frames"), job(1, "fixed-frames")]),
        ("graphics-with-ml", [job(0, "continuous-terrain"), *[
            job(1, "ncnn-exp-mobilenetv2-t1", ms) for ms in (1000, 7000, 13000, 19000)
        ]]),
    ]
    broker_bundle = ROOT / "build/gpu-system-realm-timeslice-20261124/payload-extended-ml"
    broker_manifest = read(broker_bundle / "manifest.json")
    original = broker_bundle / "trained.cpio"
    assert sha(original) == broker_manifest["files"]["trained.cpio"]
    system = output / "system-bundle"
    system.mkdir()
    build_render_initrd(original, system / "trained.cpio", profiles)
    write(system / "profiles.json", profiles)
    write(system / "render-rootfs.json", read(image_manifest))
    write(system / "traces.json", traces)
    broker_manifest["files"] = {path.name: sha(path) for path in system.iterdir()}
    write(system / "manifest.json", broker_manifest)
    return traces


def prepare_fence_rootfs(output, fence_manifest):
    manifest = read(fence_manifest)
    gles = output / "gles"
    installed = read(gles / "manifest.json")
    installed.update({name: manifest[name] for name in (
        "rootfs", "rootfs_sha256", "source_rootfs", "source_rootfs_sha256", "remote_rootfs",
    )})
    write(gles / "manifest.json", installed)
    write(output / "fence-rootfs.json", manifest)
    previous = repr(str(ROOT / "build/gpu-parameter-phases-20261119-r6/manifest.json"))
    adapter = output / "run-shared-gles.py"
    source = adapter.read_text()
    assert source.count(f"Path({previous})") == 1
    source = source.replace(f"Path({previous})", "(O/'manifest.json')")
    compile(source, str(adapter), "exec")
    adapter.write_text(source)

    broker = ROOT / "build/gpu-system-realm-timeslice-20261124/payload-extended-scale"
    broker_manifest = read(broker / "manifest.json")
    source = broker / "common.cpio"
    assert sha(source) == broker_manifest["files"][source.name]
    system = output / "system-bundle"
    system.mkdir()
    os.link(source, system / source.name)
    write(system / "fence-rootfs.json", manifest)
    write(system / "traces.json", fence_traces())
    broker_manifest["files"] = {path.name: sha(path) for path in system.iterdir()}
    write(system / "manifest.json", broker_manifest)
    adapter = output / "run-direct-r6.py"
    source = adapter.read_text()
    key = "manifest=json.loads("
    assert source.count(key) == 1
    source = rewritten(source, key, "\nif a.scheme==",
                       "manifest=json.loads((ADAPTERS/'gles/manifest.json').read_text());"
                       "definitions=json.loads((O/'profiles.json').read_text());"
                       "assert all(x in definitions for x in a.profiles)")
    compile(source, str(adapter), "exec")
    adapter.write_text(source)


def prepare_model_memory(output, memory_manifest):
    manifest = read(memory_manifest)
    trained = output / "trained"
    selected = read(trained / "manifest.json")
    selected.update({key: manifest[key] for key in (
        "rootfs", "rootfs_sha256", "source_rootfs", "source_rootfs_sha256", "remote_rootfs",
    )})
    write(trained / "manifest.json", selected)
    point_virtio_trained(output, trained)
    write(output / "model-memory-rootfs.json", manifest)

    broker = ROOT / "build/gpu-system-realm-timeslice-20261124/payload-extended-ml"
    broker_manifest = read(broker / "manifest.json")
    system = output / "system-bundle"
    system.mkdir()
    for name in ("trained.cpio", "profiles.json"):
        source = broker / name
        assert sha(source) == broker_manifest["files"][name]
        os.link(source, system / name)
    write(system / "model-memory-rootfs.json", manifest)
    broker_manifest["files"] = {path.name: sha(path) for path in system.iterdir()}
    write(system / "manifest.json", broker_manifest)


def enable_memory_tiers(output):
    for relative in ("run-shared.py", "run-direct-r8.py", "trained/run-realm-xshm.py",
                     "trained/shared/runner.py"):
        path = output / relative
        text = path.read_text()
        original = "choices=(320,476,576,768)"
        assert text.count(original) == 1, relative
        text = text.replace(original, "choices=(320,476,576,640,704,768)")
        compile(text, str(path), "exec")
        path.write_text(text)
    trained = output / "trained"
    manifest = read(trained / "manifest.json")
    manifest["shared_hashes"]["runner.py"] = sha(trained / "shared/runner.py")
    write(trained / "manifest.json", manifest)
    write(trained / "shared/hashes.json", manifest["shared_hashes"])


def prepare(base, output, arrival=False, render_manifest=None, scale=False,
            fence_manifest=None, model_memory_manifest=None):
    original = read(base / "prepared-sha256.json")
    for relative, expected in original.items():
        assert sha(base / relative) == expected, relative
    output.mkdir(exist_ok=False)
    for relative in original:
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        source = base / relative
        if target.name.endswith("-Image") or target.name == "initrd.cpio":
            os.link(source, target)
        else:
            shutil.copyfile(source, target)

    traces = [
        ("solo-a", [job(0, HEAVY)]), ("solo-b", [job(0, HEAVY)]),
        ("heavy-a", [job(0, HEAVY), job(1, LIGHT, 30000)]),
        ("heavy-b", [job(1, HEAVY), job(0, LIGHT, 30000)]),
    ]
    family = "gles" if arrival or scale or fence_manifest else "trained"
    if arrival:
        traces = gemm_arrival_cases()
    elif scale:
        traces = scale_traces()
    elif fence_manifest:
        traces = fence_traces()
        prepare_fence_rootfs(output, fence_manifest)
    elif render_manifest:
        traces = render_inputs(output, render_manifest)
    elif model_memory_manifest:
        traces = model_memory_traces()
        prepare_model_memory(output, model_memory_manifest)
    checks = {"fence": fence_manifest is not None, "model_memory": model_memory_manifest is not None}
    build_shared(output, traces, family, **checks)
    build_virtio(output, traces, family, **checks)
    if model_memory_manifest:
        enable_memory_tiers(output)
    restore = (HISTORICAL / "restore-runtime.py").read_text()
    insert = "base=R/'build/gpu-normalization-20261114/phase2/normalized-combination-r2/graphics-runtime';"
    assert restore.count(insert) == 1
    restore = restore.replace(
        "for name,rel in",
        f"variants.append(Path(__file__).resolve().parent/{family + '/shared'!r})\nfor name,rel in",
        1,
    )
    compile(restore, "restore-runtime.py", "exec")
    (output / "restore-runtime.py").write_text(restore)

    for backend in ("shared", "virtio"):
        rows = [
            {"id": label, "backend": backend, "family": "trained", "clients": clients,
             "memory_mib": 768, "sample_memory": True, "model": "resnet50", "iterations": 20}
            for label, clients in (("solo", 1), ("staggered", 2))
        ]
        if arrival:
            rows = [{"id": "arrival", "backend": backend, "family": family, "clients": 2,
                     "memory_mib": 476, "sample_memory": True, "profiles": [GEMM_PROFILE]}]
        if scale or fence_manifest:
            rows = [{"id": f"scale-u{clients}" if scale else "fence-pressure",
                     "backend": backend, "family": family, "clients": clients,
                     "memory_mib": 476, "sample_memory": True, "profiles": [GEMM_PROFILE]}
                    for clients in (range(1, 5) if scale else (2,))]
        if render_manifest:
            rows = [row for row in rows if row["id"] == "staggered"]
            rows[0]["id"] = "fixed-and-mixed"
        if model_memory_manifest:
            rows = [
                {"id": f"{model}-memory", "backend": backend, "family": family, "clients": 2,
                 "memory_mib": memory, "sample_memory": True, "model": model, "iterations": iterations}
                for model, memory, iterations in (("mobilenetv2", 576, 200), ("resnet50", 768, 20))
            ]
            write(output / f"{backend}-budget.json", {"runs": [
                {**rows[1], "id": f"resnet50-m{memory}", "memory_mib": memory}
                for memory in (704, 640, 576, 476)
            ]})
        label = ("arrival" if arrival else "render" if render_manifest else
                 "scale" if scale else "fence" if fence_manifest else
                 "model-memory" if model_memory_manifest else "mixed")
        write(output / f"{backend}-{label}.json", {"runs": rows})
    write(output / "prepared-sha256.json", {
        str(p.relative_to(output)): sha(p) for p in output.rglob("*") if p.is_file()
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--arrival", action="store_true")
    modes.add_argument("--render-manifest", type=Path)
    modes.add_argument("--scale", action="store_true")
    modes.add_argument("--fence-manifest", type=Path)
    modes.add_argument("--model-memory-manifest", type=Path)
    args = parser.parse_args()
    prepare(args.base.resolve(), args.output.resolve(), arrival=args.arrival,
            render_manifest=args.render_manifest, scale=args.scale, fence_manifest=args.fence_manifest,
            model_memory_manifest=args.model_memory_manifest)
