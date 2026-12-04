#!/usr/bin/env python3
"""Run an extended shared or virtio cohort and restore the accepted stack."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

from gpu_experiment_rootfs import stage_rootfs

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
RB = Path(__file__).with_name("run-gpu-parameter-cohort.py")
HISTORICAL = BUILD / "gpu-wc-handoff-20261119"
SYSTEM_WORK = BUILD / "gpu-system-realm-timeslice-20261124"


def read(path):
    return json.loads(path.read_text())


def execute(command, env):
    subprocess.run([sys.executable, str(command)], env=env, cwd=ROOT, check=True)


def restore_shared(run_id, adapters, env):
    stage_id = f"{run_id}-runtime-restore"
    folder = BUILD / "lab-runs" / stage_id
    folder.mkdir()
    command = adapters / "restore-runtime.py"
    if not command.is_file():
        command = HISTORICAL / "adapters/restore-runtime.py"
    state = {"status": "RUNNING", "run_id": stage_id, "parent_run": run_id,
             "command": [sys.executable, str(command)]}
    record = folder / "result.json"
    record.write_text(json.dumps(state, indent=2) + "\n")
    code = subprocess.run(state["command"], env=dict(env, RUN_ID=stage_id), cwd=ROOT).returncode
    state.update(status="COMPLETED" if not code else "FAILED", returncode=code)
    record.write_text(json.dumps(state, indent=2) + "\n")
    if code:
        raise RuntimeError(f"Shared runtime restore exited with {code}")


def run_shared(run_id, adapters, env):
    try:
        execute(RB, env)
    finally:
        restore_shared(run_id, adapters, env)


def run_virtio(run_id, adapters, env):
    if env.get("GPU_LAB_ALLOW_RK_REBOOT") != "1":
        raise ValueError("virtio cohort requires lab-run --allow-rk-reboot")
    original = HISTORICAL / "manage-stack.py"
    _, expected = next(
        (key, value) for key, value in read(HISTORICAL / "adapters/source-manifest.json")[
            "prepared_sha256"
        ].items() if key == "manage-stack.py"
    )
    text = original.read_text()
    assert hashlib.sha256(original.read_bytes()).hexdigest() == expected
    marker = 'record_dir = B / "deployment-r1"'
    assert text.count(marker) == 1
    script = SYSTEM_WORK / f"manage-stack-{run_id}.py"
    script.write_text(text.replace(marker, f"record_dir = B / {run_id!r}"))
    stack_stage = runpy.run_path(str(Path(__file__).with_name("run-gpu-system-realm.py")))["stack_stage"]
    try:
        stack_stage(run_id, script, "install")
        execute(adapters / "temporary-virtio.py", env)
    finally:
        deployment = SYSTEM_WORK / run_id / "state.json"
        if deployment.exists() and read(deployment).get("original_config_sha256"):
            stack_stage(run_id, script, "restore")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("shared", "virtio"))
    parser.add_argument("adapters", type=Path)
    parser.add_argument("--cases", type=Path)
    args = parser.parse_args()
    adapters = args.adapters.resolve()
    run_id = os.environ["RUN_ID"]
    if not run_id.startswith("gpu-wide-"):
        parser.error("run ID must use the existing gpu-wide- cleanup prefix")
    if read(BUILD / "lab-runs" / run_id / "result.json")["status"] != "RUNNING":
        parser.error("cohort requires an active lab-run")
    cases = args.cases.resolve() if args.cases else adapters / f"{args.backend}-memory.json"
    if not all(row["backend"] == args.backend for row in read(cases)["runs"]):
        parser.error("cases must share the selected GPU backend")
    for name, digest in read(adapters / "prepared-sha256.json").items():
        with (adapters / name).open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == digest, name
    env = dict(os.environ, GPU_PARAM_ADAPTERS=str(adapters), GPU_PARAM_COHORT=str(cases))
    manifests = [path for path in (
        adapters / "system-bundle/render-rootfs.json",
        adapters / "fence-rootfs.json",
        adapters / "model-memory-rootfs.json",
    ) if path.is_file()]
    if manifests:
        manifest, = manifests
        resources = runpy.run_path(str(ROOT / "scripts/maintenance/lab-resources.py"))
        ssh, environment = resources["ssh"]("rk")
        stage = stage_rootfs(manifest, ssh, environment, run_id)
        (BUILD / "lab-runs" / run_id / "rootfs-stage.json").write_text(
            json.dumps(stage, indent=2) + "\n"
        )
    if args.backend == "shared":
        run_shared(run_id, adapters, env)
    else:
        run_virtio(run_id, adapters, env)


if __name__ == "__main__":
    main()
