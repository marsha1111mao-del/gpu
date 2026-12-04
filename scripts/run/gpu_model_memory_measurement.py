"""Validate Guest memory phase observations from the pinned NCNN probe."""

import re


MODEL_MEMORY_PHASES = ("load", "warmup", "execute", "output", "release")


def model_memory_measurements(log, metrics):
    memory = {}
    for name, count, available, rss in re.findall(
        r"^MODEL_MEMORY phase=(\w+) samples=(\d+) available_min_kib=(\d+) maxrss_kib=(\d+)$",
        log, re.MULTILINE,
    ):
        if name in memory or min(int(count), int(available), int(rss)) <= 0:
            raise ValueError(f"Invalid model memory observation for {name}")
        memory[name] = {
            "samples": int(count), "available_min_kib": int(available), "maxrss_kib": int(rss),
        }
    if tuple(memory) != MODEL_MEMORY_PHASES:
        raise ValueError(f"Unexpected model memory phases {tuple(memory)}")
    if any(right["maxrss_kib"] < left["maxrss_kib"]
           for left, right in zip(list(memory.values()), list(memory.values())[1:])):
        raise ValueError("Process high-water mark went backwards")
    return {**metrics, "guest_memory": memory}
