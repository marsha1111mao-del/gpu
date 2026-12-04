#!/usr/bin/env python3
"""Summarize comparable Host memory samples and their evidence windows."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median
import sys


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def summarize(directory):
    memory_path = directory / "backend-memory.jsonl"
    if memory_path.is_file():
        result = json.loads((directory / "backend-result.json").read_text())
    else:
        memory_path = directory / "memory.jsonl"
        result = json.loads((directory / "result.json").read_text())
    samples = rows(memory_path)
    assert all(a["host_ns"] < b["host_ns"] for a, b in zip(samples, samples[1:]))
    observed = [i for i, row in enumerate(samples) if row["roles"]]
    if not observed:
        raise ValueError(f"No run-owned processes sampled in {directory}")
    active = samples[observed[0]:observed[-1] + 1]
    phase_path = directory / "backend-memory-phases.jsonl"
    if phase_path.is_file():
        phases = rows(phase_path)
        start = min(p["host_ns"] for p in phases if p["phase"] == "batch_start")
        end = max(p["host_ns"] for p in phases if p["phase"] == "batch_end")
        window = [row for row in active if start <= row["host_ns"] <= end]
    else:
        window = active
    assert window
    role_peaks = {}
    for row in active:
        for role, process in row["roles"].items():
            pss = process["memory_kib"].get("Pss")
            if pss is None:
                continue
            role_peaks[role] = max(pss, role_peaks.get(role, 0))
    if not role_peaks:
        raise ValueError(f"No process PSS samples in {directory}")

    def available(sequence):
        return [row["host_kib"]["MemAvailable"] for row in sequence]

    before = available(samples[:observed[0]])
    after = available(samples[observed[-1] + 1:])
    return {
        "run_id": result.get("run_id", directory.name),
        "status": result["status"],
        "window": "batch_start_to_batch_end" if phase_path.is_file() else "observed_process_lifetime",
        "sample_count": len(window),
        "idle_before_kib": round(median(before)) if before else "",
        "active_min_kib": min(available(window)),
        "idle_after_kib": round(median(after)) if after else "",
        "role_peak_pss_kib": json.dumps(role_peaks, sort_keys=True),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    ranges = [summarize(path) for path in parser.parse_args().runs]
    writer = csv.DictWriter(sys.stdout, fieldnames=ranges[0].keys())
    writer.writeheader()
    writer.writerows(ranges)


if __name__ == "__main__":
    main()
