"""Validate the extra evidence emitted by the bounded GLES fence probe."""

import re


MEMORY_PHASES = (
    "before_alloc", "resources_ready", "after_warmup", "before_cleanup", "after_gpu_cleanup",
)


def fence_measurements(log, metrics):
    if metrics.get("completion_api") != "GLES3_FENCE":
        raise ValueError("Expected explicit GLES3 fence measurements")
    pairs = metrics["submit_finish_ns"]
    if len(pairs) != metrics["loops"] or any(
        len(pair) != 2 or min(pair) <= 0 or sum(pair) != sample[0]
        for pair, sample in zip(pairs, metrics["samples_ns"])
    ):
        raise ValueError("Fence timestamps do not account for the reported execution interval")
    if metrics["output_bytes"] != metrics["width"] * metrics["height"] * 16 * metrics["batch"]:
        raise ValueError("Fence probe output allocation differs from the selected profile")
    memory = {}
    for line in log.splitlines():
        prefix = "EXPERIMENT_GUEST_MEMORY "
        if line.startswith(prefix):
            fields = dict(field.split("=", 1) for field in line.removeprefix(prefix).split())
            name = fields.pop("phase")
            if name in memory:
                raise ValueError(f"Repeated Guest memory phase {name}")
            memory[name] = {key: int(value) for key, value in fields.items()}
    if tuple(memory) != MEMORY_PHASES or any(
        row["available_kib"] <= 0 or row["maxrss_kib"] <= 0 for row in memory.values()
    ):
        raise ValueError("Incomplete Guest memory observations")
    counters = {
        "completion_worker_calls": [
            int(n) for n in re.findall(r"panthor-client: PRIVATE_PHASE phase=2 calls=(\d+)", log)
        ],
        "proxy_observer_waits": [
            int(n) for n in re.findall(r"panthor-client: PRIVATE_OBSERVER enabled=\d+ waits=(\d+)", log)
        ],
        "slow_hint_waits": [
            int(n) for n in re.findall(r"panthor-client: PRIVATE_SLOW_HINT enabled=1 watches=(\d+)", log)
        ],
    }
    metrics["guest_memory"] = memory
    if any(counters.values()):
        metrics["shared_counters"] = counters
    return metrics
