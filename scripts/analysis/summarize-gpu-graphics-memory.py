#!/usr/bin/env python3
"""Compute separate render, preparation, and memory observation windows."""

import argparse
import json
from pathlib import Path
import re


def read_trace(folder):
    report = folder / "backend-result.json"
    if report.is_file():
        return json.loads(report.read_text())
    text = (folder / "controller.log").read_text()
    return json.JSONDecoder().raw_decode(text[text.index('{\n  "run_id":'):])[0]


def snapshot_memory(samples, start, end):
    window = [row for row in samples if start <= row["host_ns"] < end]
    if not window:
        return None
    peaks = {}
    for row in window:
        for role, data in row["roles"].items():
            pss = data["memory_kib"].get("Pss")
            if pss is not None:
                peaks[role] = max(peaks.get(role, 0), pss)
    return {
        "samples": len(window),
        "available_min_kib": min(row["host_kib"]["MemAvailable"] for row in window),
        "role_pss_peak_kib": peaks,
    }


def times(trace):
    if "concurrent_glmark" in trace:
        events = list(trace["benchmark_events"].values())
        return (
            min(row["dispatch"] for row in events), min(row["start"] for row in events),
            max(row["end"] for row in events), trace["concurrent_glmark"],
        )
    if "cases" in trace:
        case, = trace["cases"]
        return case["submitted_ns"], case["release_ns"], case["end_ns"], [
            row["metrics"] for row in case["clients"]
        ]
    batch, = trace["batches"]
    start = batch["submitted_ns"]
    return start, None, start + batch["wall_ns"], [
        task["metrics"] for job in batch["clients"].values() for task in job["tasks"]
    ]


def guest_samples(path):
    text = path.read_text(errors="replace")
    rows = re.findall(
        r"^GLMARK_PROGRESS phase=(\S+) .*?rss_kib=(\d+).*?mem_available_kib=(\d+)",
        text, re.MULTILINE,
    )
    phases = {}
    for name, rss, memory in rows:
        phases.setdefault(name, []).append((int(rss), int(memory)))
    for memory, rss in re.findall(
        r"^VIRTIO_GLMARK_MEMORY available_kib=(\d+) rss_kib=(\d+)$", text, re.MULTILINE,
    ):
        phases.setdefault("benchmark", []).append((int(rss), int(memory)))
    return {
        name: {"samples": len(values), "max_rss_kib": max(rss for rss, _ in values),
               "min_available_kib": min(memory for _, memory in values)}
        for name, values in phases.items()
    }


def summarize(folder):
    trace = read_trace(folder)
    assert trace["status"].startswith("PASS")
    dispatched, render, end, jobs = times(trace)
    assert len(jobs) == 2 and all(len(job["scenes"]) == 33 for job in jobs)
    path = folder / ("backend-memory.jsonl" if "batches" in trace else "memory.jsonl")
    samples = [json.loads(line) for line in path.read_text().splitlines()]
    assert samples
    guests = [p for p in sorted(folder.glob("backend-vm-*.log")) if p.name != "backend-vm-2.log"]
    guests += sorted(folder.glob("verified-realm-*.log"))
    return {
        "path": str(folder),
        "scores": [job["score"] for job in jobs],
        "validation": [job["validation"] for job in jobs],
        "host_available_combined": snapshot_memory(samples, dispatched, end),
        "host_available_preparation": snapshot_memory(samples, dispatched, render) if render else None,
        "host_available_render": snapshot_memory(samples, render, end) if render else None,
        "host_available_after_output": snapshot_memory(samples, end, samples[-1]["host_ns"] + 1),
        "guest_samples_by_console": {p.name: guest_samples(p) for p in guests},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps([summarize(path) for path in parser.parse_args().folders], indent=2))
