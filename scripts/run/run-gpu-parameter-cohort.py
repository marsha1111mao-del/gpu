#!/usr/bin/env python3
"""Run one Host-mode cohort inside the existing exclusive lab lease."""

import json
from contextlib import nullcontext
import os
from pathlib import Path
import runpy
import subprocess

from gpu_cohort_memory import sample_case


ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "build/lab-runs"


def read(path):
    return json.loads(path.read_text())


def write(path, document):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(document, indent=2) + "\n")
    temporary.replace(path)


def command_for(case, adapters, folder):
    family = case["family"]
    users = str(case["clients"])
    memory = str(case["memory_mib"])
    profiles = case.get("profiles")
    if family == "trained":
        iterations = case["iterations"]
        count = "" if iterations == 20 else f"-i{iterations}"
        profiles = [f"ncnn-exp-{case['model']}{count}-t1"]
    if case["backend"] == "shared":
        if family == "gles":
            name, extra = "run-shared-gles.py", []
        else:
            name, extra = "run-shared.py", ["--family", family]
        return ["python3", str(adapters / name), *extra, "--clients", users,
                "--memory", memory, "--profiles", *profiles]
    name = "run-direct-r8.py" if family == "trained" and case["backend"] == "virtio" else "run-direct-r6.py"
    args = ["python3", str(adapters / name),
            "--scheme", "virgl" if case["backend"] == "virtio" else "native",
            "--family", "common" if family == "gles" else family,
            "--users", users, "--memory", memory, "--profiles", *profiles]
    if case.get("native_realm_wc"):
        if case["backend"] != "timeslice":
            raise ValueError("native_realm_wc requires time-sliced passthrough")
        args.append("--native-wc")
    if family == "lease" and case.get("policy"):
        if not case.get("trace"):
            raise ValueError("lease reference must be measured before scheduling cases")
        schedule = folder / "schedule-input.json"
        write(schedule, case)
        args.extend(["--schedule", str(schedule)])
    return args


def missed_proxy_probe(case, folder):
    if case["backend"] != "shared" or case["family"] != "trained":
        return False
    log = (folder / "controller.log").read_text(errors="replace")
    start = log.find("{\n  \"run_id\":")
    if start < 0:
        return False
    try:
        summary, _ = json.JSONDecoder().raw_decode(log[start:])
    except json.JSONDecodeError:
        return False
    if (summary.get("error") != "Proxy event statement probes not executed"
            or summary.get("vm_exit_codes") != [0] * (case["clients"] + 1)
            or any(result.get("status") != "PASS"
                   for result in summary.get("concurrent_ml", []))):
        return False
    assessment = folder / "host-kernel-health.json"
    if not assessment.is_file():
        return False
    health = read(assessment)
    if (health.get("status") != "PASS" or health.get("realm_runner_returncode") != 1
            or health.get("errors") or not health.get("kernel_log_window")):
        return False
    if health["kernel_log_window"].get("mode") == "UNPROVEN":
        return False
    resources = runpy.run_path(str(ROOT / "scripts/maintenance/lab-resources.py"))
    device = resources["audit"]("rk")
    return (not resources["violations"](device) and not device["active_lab_processes"]
            and device["gpu_driver"] == "/sys/bus/platform/drivers/pmthor"
            and device["loops"]["rc"] == 0 and not device["loops"]["stdout"])


def main():
    parent = os.environ["RUN_ID"]
    parent_dir = RUNS / parent
    if read(parent_dir / "result.json")["status"] != "RUNNING":
        raise SystemExit("cohort requires lab-run")
    adapters = Path(os.environ["GPU_PARAM_ADAPTERS"]).resolve()
    cases = read(Path(os.environ["GPU_PARAM_COHORT"]))["runs"]
    state = {"parent": parent, "status": "RUNNING", "children": []}
    report = parent_dir / "parameter-cohort.json"
    failures = 0
    contained_failures = 0
    for case in cases:
        run = f"{parent}-{case['id']}"
        folder = RUNS / run
        folder.mkdir(exist_ok=False)
        command = command_for(case, adapters, folder)
        child = {"run_id": run, "parent_run": parent, "status": "RUNNING",
                 "command": command, "settings": case}
        state["children"].append(child)
        write(folder / "result.json", child)
        write(report, state)
        print(f"Starting {run}", flush=True)
        sampling = sample_case(run, folder) if case.get("sample_memory") else nullcontext()
        with sampling, (folder / "controller.log").open("w") as output:
            code = subprocess.run(command, env=dict(os.environ, RUN_ID=run), cwd=ROOT,
                                  stdout=output, stderr=subprocess.STDOUT).returncode
        child.update(status="COMPLETED" if code == 0 else "FAILED", returncode=code)
        write(folder / "result.json", child)
        write(report, state)
        print(f"{run} exited {code}", flush=True)
        if code:
            if missed_proxy_probe(case, folder):
                contained_failures += 1
                child["failure_reason"] = "PROXY_STATEMENT_MARKER_MISSING"
                write(folder / "result.json", child)
                write(report, state)
                continue
            failures += 1
            break
    state["status"] = ("FAIL" if failures else
                       "COMPLETED_WITH_FAILED_CELLS" if contained_failures else
                       "COMPLETED_REQUIRES_AUDIT")
    write(report, state)
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
