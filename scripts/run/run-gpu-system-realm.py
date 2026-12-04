#!/usr/bin/env python3
"""Prepare and benchmark the cooperative System Realm GPU handoff."""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import signal
import subprocess
import sys

from gpu_arrival_cases import GEMM_PROFILE, gemm_arrival_cases
from gpu_experiment_rootfs import stage_rootfs

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
WORK = BUILD / "gpu-system-realm-timeslice-20261124"
PREVIOUS = BUILD / "gpu-wc-handoff-20261119"
ADAPTERS = PREVIOUS / "adapters"
COMMON = BUILD / "gpu-comprehensive-20261114"
TIMESLICE = BUILD / "gpu-timeslice-20261114"
SOURCE = ROOT / "GPU-SFTP/tests/gpu-system-realm/lease-init.c"
BACKEND = Path(__file__).with_name("remote-gpu-system-realm.py")
TRAINED_MODELS = (
    ("mobilenetv2", "ncnn-exp-mobilenetv2-i200-t1", 576),
    ("resnet50", "ncnn-exp-resnet50-t1", 768),
)
ML_POLICIES = [[0, 0], [0, 0], [2, 0], [0, 50]]


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def same_hash(path, expected):
    if digest(path) != expected:
        raise ValueError(f"Unexpected SHA-256 for {path}")


def chunk_profiles(suite, definitions):
    for model, profile, _ in TRAINED_MODELS:
        original = definitions[profile]
        assert original["iterations"] % 4 == 0 and original["warmup"] == 5
        iterations = original["iterations"] // 4
        header = f"\n{profile})\n"
        start = suite.index(header)
        end = suite.index("    exit \"$rc\" ;;\n", start) + len("    exit \"$rc\" ;;\n")
        case = suite[start:end]
        args = f"{model}-trained.bin 5 {original['iterations']} || rc=$?"
        assert case.count(args) == 1
        for label, warmup in (("first", 5), ("next", 0)):
            name = f"ncnn-exp-{model}-chunk-{label}-t1"
            definitions[name] = dict(original, profile=name, warmup=warmup, iterations=iterations)
            variant = case.replace(header, f"\n{name})\n").replace(
                args, f"{model}-trained.bin {warmup} {iterations} || rc=$?",
            )
            suite = suite[:end] + variant + suite[end:]
    return suite


def prepare(bundle, ml=False):
    bundle.mkdir(parents=True, exist_ok=False)
    pin = read_json(ADAPTERS / "source-manifest.json")["prepared_sha256"]
    binary = bundle / "lease-init"
    cmd = [
        os.environ.get("CROSS_COMPILE", "aarch64-linux-gnu-") + "gcc",
        "-O2", "-Wall", "-Wextra", "-Werror", "-static", str(SOURCE), "-o", str(binary),
    ]
    subprocess.run(cmd, check=True)
    origin = TIMESLICE / "prepare-ml-matrix.py"
    codec = {}
    functions = [node for node in ast.parse(origin.read_text()).body
                 if isinstance(node, ast.FunctionDef) and node.name in ("pack", "unpack")]
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(origin), "exec"), codec)
    files = {"lease-init": digest(binary)}
    families = ("trained",) if ml else ("graphics", "trained", "common")
    for family in families:
        relative = f"native-wc/{family}.cpio"
        base = ADAPTERS / relative
        same_hash(base, pin[relative])
        entries = codec["unpack"](base.read_bytes())
        if ml:
            definitions = read_json(ADAPTERS / "trained/profiles.json")
            entries = [
                (name, chunk_profiles(data.decode(), definitions).encode(), meta)
                if name == "performance-suite.sh" else (name, data, meta)
                for name, data, meta in entries
            ]
            write_json(bundle / "profiles.json", definitions)
            files["profiles.json"] = digest(bundle / "profiles.json")
        programs = [(role, binary.read_bytes(), [0, 0o100755, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0])
                    for role in ("lease-system", "lease-client")]
        initrd = bundle / (family + ".cpio")
        initrd.write_bytes(codec["pack"](entries + programs))
        assert [(name, data) for name, data, _ in codec["unpack"](initrd.read_bytes())] == [
            (name, data) for name, data, _ in entries + programs
        ]
        files[initrd.name] = digest(initrd)
    write_json(bundle / "manifest.json", {
        "lease_protocol": 2,
        "source_sha256": digest(SOURCE), "command": cmd, "files": files,
        "source_initrd": {f"native-wc/{name}.cpio": pin[f"native-wc/{name}.cpio"] for name in families},
    })


def stage_directory(run_id, suffix):
    stage_id = f"{run_id}-{suffix}"
    out = BUILD / "lab-runs" / stage_id
    out.mkdir()
    return stage_id, out


def stack_stage(run_id, manager, mode):
    stage_id, out = stage_directory(run_id, mode)
    command = [sys.executable, str(manager), mode]
    record = {"run_id": stage_id, "status": "RUNNING", "parent_run": run_id, "command": command}
    write_json(out / "result.json", record)
    with (out / "stack-command.log").open("w") as log:
        code = subprocess.run(command, env=dict(os.environ, RUN_ID=stage_id),
                              stdout=log, stderr=subprocess.STDOUT).returncode
    record.update(status="COMPLETED" if code == 0 else "FAILED", returncode=code)
    write_json(out / "result.json", record)
    if code:
        raise RuntimeError(f"GPU stack {mode} failed, see {out / 'stack-command.log'}")


def run_profile(ssh, env, fetch, run_id, bundle, name, profile, memory, batches, scheduling=None):
    if read_json(bundle / "manifest.json").get("lease_protocol") != 2:
        raise ValueError("Lease protocol 2 requires a freshly prepared System Realm bundle")
    _, out = stage_directory(run_id, name)
    family, definition, manifest_path = {
        "720p": ("graphics", COMMON / "graphics-r2", COMMON / "graphics-r2/manifest.json"),
        "scheduler": ("common", COMMON / "runtime-r1", BUILD / "gpu-parameter-phases-20261119-r6/manifest.json"),
    }.get("scheduler" if name.startswith("scale-") or name in ("arrival", "fence") else name,
          ("trained", ADAPTERS / "trained", ADAPTERS / "trained/manifest.json"))
    manifest = read_json(manifest_path)
    rootfs_name = {"render": "render", "fence": "fence"}.get(name)
    if name.endswith("-memory") or name.startswith("resnet50-m"):
        rootfs_name = "model-memory"
    if rootfs_name:
        selected = bundle / f"{rootfs_name}-rootfs.json"
        same_hash(selected, read_json(bundle / "manifest.json")["files"][selected.name])
        manifest = read_json(selected)
        write_json(out / "rootfs-stage.json", stage_rootfs(selected, ssh, env, run_id))
    settings = {
        "profile": profile, "batches": batches, "memory_mib": memory, "gpu_hz": 600000000,
        "rootfs": manifest.get("remote_rootfs", "/root/gpu-comprehensive/rootfs-trained-r1.ext4"),
    }
    if scheduling:
        settings.update(scheduling)
    write_json(out / "settings.json", settings)
    vmm = read_json(TIMESLICE / "handoff-build/vmm-build.json")
    firecracker = Path(vmm["binary"])
    image = ADAPTERS / "native-wc/Image"
    initrd = bundle / (family + ".cpio")
    same_hash(firecracker, vmm["sha256"])
    same_hash(image, read_json(ADAPTERS / "source-manifest.json")["prepared_sha256"]["native-wc/Image"])
    bundle_files = read_json(bundle / "manifest.json")["files"]
    same_hash(initrd, bundle_files[initrd.name])
    profiles = definition / "profiles.json"
    if "batch_workloads" in settings and family == "trained":
        profiles = bundle / "profiles.json"
        same_hash(profiles, bundle_files["profiles.json"])
    files = {
        "Image": image, "firecracker": firecracker, "initrd.cpio": initrd,
        "probe.py": BACKEND, "remote_common.py": COMMON / "remote-common-r2.py",
        "workload_metrics.py": COMMON / "workload_metrics-r2.py",
        "kernel_log_window.py": COMMON / "kernel_log_window.py",
        "gpu_experiment_memory.py": BACKEND.with_name("gpu_experiment_memory.py"),
        "gpu_fixed_frame_metrics.py": BACKEND.with_name("gpu_fixed_frame_metrics.py"),
        "gpu_fence_measurement.py": BACKEND.with_name("gpu_fence_measurement.py"),
        "gpu_model_memory_measurement.py": BACKEND.with_name("gpu_model_memory_measurement.py"),
        "cleanup.py": COMMON / "remote-cleanup-payload.py",
        "profiles.json": profiles, "settings.json": out / "settings.json",
    }
    assert profile in read_json(files["profiles.json"])
    folder = f"/root/gpu-comprehensive/{out.name}"
    expected = {}

    def remote(command, **kwargs):
        return subprocess.run(ssh + [command], env=env, check=True, **kwargs)

    def remote_hash(path):
        return remote("sha256sum " + shlex.quote(path), capture_output=True,
                      text=True, timeout=180).stdout.split()[0]

    assert remote_hash(settings["rootfs"]) == manifest["rootfs_sha256"]
    remote("mkdir -- " + shlex.quote(folder), timeout=30)
    for target, path in files.items():
        remote_path = f"{folder}/{target}"
        with path.open("rb") as stream:
            remote("cat > " + shlex.quote(remote_path), stdin=stream, timeout=90)
        sha = digest(path)
        assert remote_hash(remote_path) == sha
        expected[target] = {"sha256": sha, "bytes": path.stat().st_size}
    remote("chmod 755 " + shlex.quote(f"{folder}/firecracker"), timeout=30)
    write_json(out / "inputs.json", {"files": expected, "rootfs_sha256": manifest["rootfs_sha256"]})
    timeout = 4200 if "batch_workloads" in settings else 1800
    command = shlex.join(["timeout", str(timeout), "python3", "-u", f"{folder}/probe.py", folder])
    with (out / "backend.log").open("w") as log:
        code = subprocess.run(ssh + [command], env=env, stdin=subprocess.DEVNULL,
                              stdout=log, stderr=subprocess.STDOUT, timeout=timeout + 60).returncode
    write_json(out / "execution.json", {"parent_run": run_id, "command": command, "returncode": code})
    artifacts = ["result.json", "host-before.log", "host-after.log", "telemetry.jsonl",
                 "memory.jsonl", "memory-phases.jsonl",
                 "kernel-window.json", "platform-before.json"]
    artifacts += [f"vm-{i}.{suffix}" for i in range(settings.get("client_count", 2) + 1)
                  for suffix in ("json", "log")]
    transfer_records = []
    hashes = {}
    try:
        for artifact in artifacts:
            path = f"{folder}/{artifact}"
            if code and subprocess.run(ssh + ["test -f " + shlex.quote(path)], env=env,
                                       timeout=15).returncode:
                continue
            hashes[artifact] = fetch(ssh, env, path, out / ("backend-" + artifact), 3, transfer_records)
    finally:
        write_json(out / "collection.json", {"hashes": hashes, "attempts": transfer_records})
    if code:
        raise RuntimeError(f"{profile} failed with exit {code}, see {out / 'backend.log'}")
    result = read_json(out / "backend-result.json")
    assert result["status"] == "PASS_SYSTEM_REALM_HANDOFF"
    if name == "720p":
        assert all(task["metrics"]["score"] >= 1000 for batch in result["batches"]
                   for client in batch["clients"].values() for task in client["tasks"])
    if scheduling and scheduling.get("validate_comparison"):
        whole, quota, timed = result["batches"][-3:]
        assert len(whole["leases"]) == 2
        for batch, reason in ((quota, "task_limit"), (timed, "time_limit")):
            assert len(batch["leases"]) > len(whole["leases"])
            assert any(task["decision"] == reason for client in batch["clients"].values()
                       for task in client["tasks"])
    payloads = {key: expected[key] for key in ("Image", "firecracker", "initrd.cpio")}
    cleanup = shlex.join(["python3", f"{folder}/cleanup.py", folder, json.dumps(payloads)])
    cleaned = json.loads(remote(cleanup, capture_output=True, timeout=90).stdout)
    assert cleaned["status"] == "PASS_COMPLETED_OWNED_PAYLOAD_COPIES_REMOVED"
    write_json(out / "payload-cleanup.json", cleaned)
    print(f"PASS {profile} {out}", flush=True)


def model_spec(model, profile, memory):
    whole = {"tasks_per_client": 1, "profiles": [profile] * 2}
    split = {"tasks_per_client": 4, "profiles": [f"ncnn-exp-{model}-chunk-{part}-t1" for part in ("first", "next")]}
    return (model, profile, memory, len(ML_POLICIES), {
        "policies": ML_POLICIES, "batch_workloads": [whole, split, split, split], "validate_comparison": True,
    })


def mixed_model_specs():
    light = TRAINED_MODELS[0][1]
    heavy = TRAINED_MODELS[1][1]
    heavy_workload = {"profiles": [heavy, heavy]}
    light_workload = {"profiles": [light, light], "offset_ms": 30000}
    return (
        ("resnet50-solo", heavy, 768, 2,
         {"client_count": 1, "sample_idle": True}),
        ("model-mixed", heavy, 768, 2,
         {"sample_idle": True, "batch_workloads": [
             {"client_workloads": [heavy_workload, light_workload]},
             {"client_workloads": [light_workload, heavy_workload]},
         ]}),
    )


def benchmark(bundle, scheduling, ml=False, scale=False, model_mixed=False, arrival=False,
              render=False, probe=None, model_memory_part="all"):
    if read_json(bundle / "manifest.json").get("lease_protocol") != 2:
        raise ValueError("Prepare a lease protocol 2 bundle before installing a test stack")
    run_id = os.environ["RUN_ID"]
    assert run_id.startswith("gpu-wide-") and os.environ["GPU_LAB_ALLOW_RK_REBOOT"] == "1"
    out = BUILD / "lab-runs" / run_id
    assert read_json(out / "result.json")["status"] == "RUNNING"
    assert digest(SOURCE) == read_json(bundle / "manifest.json")["source_sha256"]
    ssh, env = runpy.run_path(str(ROOT / "scripts/maintenance/lab-resources.py"))["ssh"]("rk")
    fetch = runpy.run_path(str(ADAPTERS / "verified_artifact_transfer.py"))["fetch"]
    parent = WORK / run_id
    parent.mkdir()
    pin = read_json(ADAPTERS / "source-manifest.json")["prepared_sha256"]
    same_hash(PREVIOUS / "manage-stack.py", pin["manage-stack.py"])
    # The historical deployment script already validates the boot medium and inputs.
    # Give this run its own backup directory while preserving its root resolution.
    task_manager = WORK / f"manage-stack-{run_id}.py"
    source = (PREVIOUS / "manage-stack.py").read_text()
    old = 'record_dir = B / "deployment-r1"'
    assert source.count(old) == 1
    source = source.replace(old, f"record_dir = B / {run_id!r}")
    task_manager.write_text(source)

    def interrupt(signum, frame):
        raise KeyboardInterrupt(f"signal {signum}")

    signal.signal(signal.SIGTERM, interrupt)
    specs = (
        ("720p", "glmark-720", 476, 2),
        ("mobilenetv2", "ncnn-exp-mobilenetv2-i200-t1", 576, 1),
        ("resnet50", "ncnn-exp-resnet50-t1", 768, 1),
    )
    if render or probe == "fence":
        trace_path = bundle / "traces.json"
        same_hash(trace_path, read_json(bundle / "manifest.json")["files"][trace_path.name])
        traces = [{"name": name, "trace_requests": [
            {"vm": job["vm"], "offset_ms": job["arrival_ms"], "profiles": [job["profile"]] * 2}
            for job in requests
        ]} for name, requests in read_json(trace_path)]
        name, profile, memory = ("render", "fixed-frames", 768) if render else ("fence", GEMM_PROFILE, 476)
        if probe == "fence":
            for trace in traces:
                trace["probe"] = probe
        specs = ((name, profile, memory, len(traces),
                  {"sample_idle": True, "batch_workloads": traces}),)
    elif probe == "model-memory":
        light, heavy = TRAINED_MODELS
        model, profile, memory = light
        light_spec = (f"{model}-memory", profile, memory, 2, {
            "sample_idle": True, "batch_workloads": [{"probe": probe}, {"probe": probe}],
        })
        model, profile, memory = heavy
        _, _, _, batches, model_schedule = model_spec(model, profile, memory)
        model_schedule["sample_idle"] = True
        model_schedule["batch_workloads"] = [
            {**batch, "probe": probe} for batch in model_schedule["batch_workloads"]
        ]
        specs = (light_spec, (f"{model}-memory", profile, memory, batches, model_schedule))
        if model_memory_part == "rotation":
            model_schedule["policies"] = model_schedule["policies"][2:]
            model_schedule["batch_workloads"] = model_schedule["batch_workloads"][2:]
            model_schedule["validate_comparison"] = False
            specs = ((f"{model}-memory", profile, memory, 2, model_schedule),)
        elif model_memory_part == "budget":
            specs = tuple(
                (f"{model}-m{tier}", profile, tier, 2, {
                    "sample_idle": True, "batch_workloads": [{"probe": probe}] * 2,
                }) for tier in (704, 640, 576, 476)
            )
    elif arrival:
        traces = [{"name": name, "trace_requests": [
            {"vm": request["vm"], "offset_ms": request["arrival_ms"]} for request in requests
        ]} for name, requests in gemm_arrival_cases()]
        specs = (("arrival", GEMM_PROFILE, 476, len(traces),
                  {"sample_idle": True, "batch_workloads": traces}),)
    elif model_mixed:
        specs = mixed_model_specs()
    elif scale:
        specs = (("720p", "glmark-720", 476, 1),) + tuple(
            (f"scale-u{clients}", "ml-exp-gemm128-b1", 476, 3,
             {"client_count": clients, "sample_idle": True})
            for clients in range(1, 5)
        )
    elif ml:
        specs = tuple(model_spec(*model) for model in TRAINED_MODELS)
    elif scheduling:
        specs = (
            ("720p", "glmark-720", 476, 1),
            ("scheduler", "ml-exp-gemm128-b1", 476, len(scheduling["policies"]), scheduling),
        )
    try:
        print(f"Installing handoff stack under {run_id}", flush=True)
        stack_stage(run_id, task_manager, "install")
        for spec in specs:
            run_profile(ssh, env, fetch, run_id, bundle, *spec)
    finally:
        state = parent / "state.json"
        if state.is_file() and read_json(state).get("original_config_sha256"):
            print(f"Restoring baseline stack under {run_id}", flush=True)
            stack_stage(run_id, task_manager, "restore")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="The installed native backend reloads Panthor and resets on release. "
               "The timeslice sweep measures soft deadlines at workload completion boundaries. "
               "Persistent GPU contexts and independently periodic reset require a new backend ABI.",
    )
    parser.add_argument("mode", choices=(
        "prepare", "prepare-ml", "benchmark", "schedule", "ml-schedule", "scale", "model-mixed", "arrival", "render",
        "fence", "model-memory", "timeslice",
    ))
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--tasks-per-client", type=int, default=4)
    parser.add_argument("--task-limit", type=int)
    parser.add_argument("--quantum-ms", type=int)
    parser.add_argument("--time-slices-ms", type=int, nargs="+",
                        help="Time-only soft-deadline sweep, default 10 50 100 ms")
    parser.add_argument("--model-memory-part", choices=("all", "rotation", "budget"), default="all")
    args = parser.parse_args()
    if args.time_slices_ms is not None and args.mode != "timeslice":
        parser.error("--time-slices-ms requires timeslice mode")
    if args.model_memory_part != "all" and args.mode != "model-memory":
        parser.error("model-memory part requires model-memory mode")
    if not 1 <= args.tasks_per_client <= 64:
        parser.error("--tasks-per-client must be between 1 and 64")
    if args.mode not in ("schedule", "timeslice") and (
        args.tasks_per_client != 4 or args.task_limit is not None or args.quantum_ms is not None
    ):
        parser.error("scheduler settings require schedule mode")
    if args.mode == "timeslice" and (args.task_limit is not None or args.quantum_ms is not None):
        parser.error("timeslice uses only --time-slices-ms and never a task-count limit")
    for value in (args.task_limit, args.quantum_ms):
        if value is not None and not 0 <= value <= 600000:
            parser.error("policy bounds must be between 0 and 600000")
    if args.mode in ("prepare", "prepare-ml"):
        prepare(args.bundle, ml=args.mode == "prepare-ml")
        return
    scheduling = None
    if args.mode == "timeslice":
        quanta = args.time_slices_ms or [10, 50, 100]
        if any(not 1 <= value <= 600000 for value in quanta) or len(set(quanta)) != len(quanta):
            parser.error("time slices must be distinct values from 1 to 600000 ms")
        scheduling = {
            "policies": [[0, value] for value in quanta],
            "tasks_per_client": args.tasks_per_client,
            "validate_comparison": False,
            "handoff_backend": "driver-reload-reset",
        }
    if args.mode == "schedule":
        comparison = args.task_limit is None and args.quantum_ms is None
        if comparison and args.tasks_per_client < 3:
            parser.error("the three-policy comparison requires at least three tasks per Client")
        policies = [[0, 0], [2, 0], [0, 50]] if comparison else [[args.task_limit or 0, args.quantum_ms or 0]]
        scheduling = {
            "policies": policies, "tasks_per_client": args.tasks_per_client, "validate_comparison": comparison,
        }
    benchmark(args.bundle, scheduling, ml=args.mode == "ml-schedule", scale=args.mode == "scale",
              model_mixed=args.mode == "model-mixed", arrival=args.mode == "arrival",
              render=args.mode == "render",
              probe=args.mode if args.mode in ("fence", "model-memory") else None,
              model_memory_part=args.model_memory_part)


if __name__ == "__main__":
    main()
