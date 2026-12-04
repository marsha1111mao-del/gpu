"""Host memory and CPU sampling for GPU experiment backends."""

import json
import os
from pathlib import Path
import threading
import time


MEMORY_KEYS = (
    "MemTotal", "MemAvailable", "MemFree", "Cached", "Shmem", "Slab",
    "SReclaimable", "Unevictable", "PageTables", "CmaTotal", "CmaFree", "SwapFree",
)
PROCESS_KEYS = ("Rss", "Pss", "Pss_Anon", "Pss_File", "Pss_Shmem", "Private_Hugetlb", "Shared_Hugetlb")
VMSTAT_KEYS = ("pgscan_direct", "pgsteal_direct", "oom_kill", "pgmajfault")


def read_environment():
    gpu = Path("/sys/kernel/debug/clk/clk_gpu/clk_rate")
    try:
        frequency = int(gpu.read_text().strip())
    except (FileNotFoundError, PermissionError, ValueError):
        frequency = None
    temperatures = {}
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            name = (zone / "type").read_text().strip()
            temperatures[f"{zone.name}:{name}"] = int((zone / "temp").read_text())
        except (FileNotFoundError, PermissionError, ValueError):
            continue
    return {"gpu_clock_hz": frequency, "temperatures_millic": temperatures}


def fields(path, keys, separator):
    values = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition(separator)
        if sep and key in keys:
            values[key] = int(value.split()[0])
    return values


def read_process(pid):
    path = Path(f"/proc/{pid}")
    try:
        comm, _, stat = (path / "stat").read_text().rpartition(")")
        values = stat.split()
        memory = fields(path / "smaps_rollup", PROCESS_KEYS, ":")
        status = fields(path / "status", ("voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"), ":")
        after = (path / "stat").read_text().rpartition(")")[2].split()
        if values[19] != after[19]:
            return None
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return None
    return {
        "pid": pid, "comm": comm.partition("(")[2], "start_ticks": int(values[19]),
        "cpu_ticks": int(values[11]) + int(values[12]),
        "memory_kib": memory, "context_switches": status,
    }


class MemorySampler:
    def __init__(self, directory, processes, interval=1.0):
        self.directory = directory
        self.processes = processes
        self.interval = interval
        self.stop = threading.Event()
        self.thread = None
        self.error = None

    def __enter__(self):
        self.thread = threading.Thread(target=self.sample_loop, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.stop.set()
        self.thread.join(timeout=10)
        if exc is None and (self.thread.is_alive() or self.error):
            raise RuntimeError("Host memory sampling failed") from self.error

    def mark(self, phase, **details):
        with (self.directory / "memory-phases.jsonl").open("a") as stream:
            stream.write(json.dumps({"host_ns": time.monotonic_ns(), "phase": phase, **details}) + "\n")

    def sample_loop(self):
        try:
            with (self.directory / "memory.jsonl").open("w") as stream:
                while not self.stop.is_set():
                    row = {
                        "host_ns": time.monotonic_ns(),
                        "cpu_ticks_per_second": os.sysconf("SC_CLK_TCK"),
                        "host_kib": fields(Path("/proc/meminfo"), MEMORY_KEYS, ":"),
                        "vmstat": fields(Path("/proc/vmstat"), VMSTAT_KEYS, " "),
                        "roles": {},
                        **read_environment(),
                    }
                    for role, pid in self.processes().items():
                        value = read_process(pid)
                        if value is not None:
                            row["roles"][role] = value
                    stream.write(json.dumps(row) + "\n")
                    stream.flush()
                    self.stop.wait(self.interval)
        except Exception as error:
            self.error = error
