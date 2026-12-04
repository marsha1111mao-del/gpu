"""Capture run-scoped memory samples around a shared or virtio GPU case."""

import contextlib
import json
import os
from pathlib import Path
import re
import runpy
import selectors
import shlex
import subprocess


ROOT = Path(__file__).resolve().parents[2]
MEMORY = Path(__file__).with_name("gpu_experiment_memory.py")
REMOTE_MAIN = """
import re
import select
import sys

def roles(run):
    owned = {}
    servers = []
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            argv = (entry / "cmdline").read_bytes().decode(errors="replace").split("\\0")
            comm = (entry / "comm").read_text().strip()
            pid = int(entry.name)
            if comm == "firecracker" and "--config-file" in argv:
                config = Path(argv[argv.index("--config-file") + 1])
                if run in config.parts:
                    match = re.fullmatch(r"realm-(\\d+)\\.json", config.name)
                    if match:
                        vm = int(match[1])
                        owned["proxy" if vm == 0 else f"client_{vm - 1}"] = pid
            elif comm.startswith("qemu-system-") and "-qmp" in argv:
                path = Path(argv[argv.index("-qmp") + 1].removeprefix("unix:").split(",")[0])
                if run in path.parts:
                    match = re.fullmatch(r"vm-(\\d+)\\.sock", path.name)
                    if match:
                        owned[f"client_{match[1]}"] = pid
            elif comm.startswith("virgl_render_se"):
                stat = (entry / "stat").read_text().rpartition(")")[2].split()
                servers.append((pid, int(stat[1])))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    for pid, ppid in servers:
        if ppid in owned.values():
            owned[f"venus_server_{pid}"] = pid
    return owned

def run_sampler(run):
    print(json.dumps({"status": "READY", "run_id": run, "host_ns": time.monotonic_ns()}), flush=True)
    while True:
        print(json.dumps({
            "host_ns": time.monotonic_ns(),
            "cpu_ticks_per_second": os.sysconf("SC_CLK_TCK"),
            "host_kib": fields(Path("/proc/meminfo"), MEMORY_KEYS, ":"),
            "vmstat": fields(Path("/proc/vmstat"), VMSTAT_KEYS, " "),
            "roles": {role: sample for role, pid in roles(run).items()
                      if (sample := read_process(pid)) is not None},
            **read_environment(),
        }), flush=True)
        if select.select([sys.stdin], [], [], 1.0)[0] and not sys.stdin.read(1):
            break

run_sampler(sys.argv[1])
"""


@contextlib.contextmanager
def sample_case(run, folder):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", run):
        raise ValueError("Invalid evidence run ID")
    ssh, environment = runpy.run_path(str(ROOT / "scripts/maintenance/lab-resources.py"))["ssh"]("rk")
    program = MEMORY.read_text() + "\n" + REMOTE_MAIN
    command = ssh + [shlex.join(["python3", "-u", "-c", program, run])]
    with (folder / "memory-sampler.stderr").open("wb") as error:
        process = subprocess.Popen(command, env=environment, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=error)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(20):
                    raise RuntimeError("RK memory sampler handshake timed out")
            hello = json.loads(process.stdout.readline())
            if hello["status"] != "READY" or hello["run_id"] != run:
                raise RuntimeError("Unexpected RK memory sampler handshake")
            # Copy while the workload runs. The port may otherwise fill during
            # a long model run and stop the sampler before its final phases.
            import threading

            def collect():
                with (folder / "memory.jsonl").open("wb") as evidence:
                    for row in process.stdout:
                        evidence.write(row)
                        evidence.flush()

            reader = threading.Thread(target=collect)
            reader.start()
            try:
                yield
            finally:
                process.stdin.close()
                try:
                    code = process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise
                finally:
                    reader.join(timeout=5)
                if code != 0 or reader.is_alive():
                    raise RuntimeError(f"RK memory sampler exited with status {code}")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
