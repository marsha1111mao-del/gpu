#!/usr/bin/env python3
"""Summarize the matched GEMM128 runs for one through four Clients."""

import argparse
import json
from pathlib import Path
from statistics import median


def read_trace(folder):
    report = folder / "backend-result.json"
    if report.is_file():
        return json.loads(report.read_text())
    text = (folder / "controller.log").read_text()
    return json.JSONDecoder().raw_decode(text[text.index('{\n  "run_id":'):])[0]


def windows(trace):
    if "batches" in trace:
        for batch in trace["batches"]:
            start = batch["submitted_ns"]
            yield start, [(task["work_end_ns"], task["metrics"])
                          for job in batch["clients"].values() for task in job["tasks"]]
    else:
        for batch in trace.get("cases", trace.get("concurrent_ml")):
            assert batch["status"] == "PASS"
            yield batch["trace_start_ns"], [(job["completed_ns"], job["metrics"])
                                           for job in batch["requests"] if job["status"] == "PASS"]


def resource_window(samples, environment, begin, end, output_count):
    window = [sample for sample in samples if begin <= sample["host_ns"] <= end]
    if not window:
        return {"sample_count": 0}
    first = next((sample for sample in reversed(samples) if sample["host_ns"] <= begin), window[0])
    last = next((sample for sample in samples if sample["host_ns"] >= end), window[-1])
    cpu = {}
    ticks_per_second = first["cpu_ticks_per_second"]
    for role, previous in first["roles"].items():
        current = last["roles"].get(role)
        if current and current["pid"] == previous["pid"] and current["start_ticks"] == previous["start_ticks"]:
            ticks = current["cpu_ticks"] - previous["cpu_ticks"]
            assert ticks >= 0
            cpu[role] = round(1000 * ticks / (ticks_per_second * output_count), 3)
    environment_window = [sample for sample in environment if begin <= sample["host_ns"] <= end]
    temperature = [int(value) for sample in environment_window
                   for value in sample.get("temperatures_millic", sample.get("thermal", {})).values()]
    clocks = {int(value) for sample in environment_window
              if (value := sample.get("gpu_clock_hz") or sample.get("gpu_actual_hz"))}
    return {
        "sample_count": len(window),
        "host_available_min_kib": min(sample["host_kib"]["MemAvailable"] for sample in window),
        "cpu_ms_per_output_by_role": cpu,
        "cpu_window_ns": [first["host_ns"], last["host_ns"]],
        "cpu_brackets_workload": first["host_ns"] <= begin <= end <= last["host_ns"],
        "gpu_clocks_hz": sorted(clocks),
        "max_thermal_zone_c": max(temperature) / 1000 if temperature else None,
    }


def memory_snapshot(sample):
    return {
        "host_ns": sample["host_ns"],
        "available_kib": sample["host_kib"]["MemAvailable"],
        "role_pss_kib": {name: role["memory_kib"].get("Pss")
                         for name, role in sample["roles"].items()},
    }


def startup(samples, first_begin):
    before = [sample for sample in samples if sample["host_ns"] < first_begin]
    assert before
    result = {"pre_dispatch": memory_snapshot(before[-1]), "role_first_seen": {}}
    for sample in before:
        for role in sample["roles"]:
            result["role_first_seen"].setdefault(role, memory_snapshot(sample))
    return result


def summarize(folder, clients):
    trace = read_trace(folder)
    memory_path = folder / "backend-memory.jsonl"
    if not memory_path.is_file():
        memory_path = folder / "memory.jsonl"
    samples = [json.loads(line) for line in memory_path.read_text().splitlines()]
    telemetry = folder / "backend-telemetry.jsonl"
    environment = [json.loads(line) for line in telemetry.read_text().splitlines()] if telemetry.is_file() else samples
    assert all(a["host_ns"] < b["host_ns"] for a, b in zip(samples, samples[1:]))
    trials = []
    batch_windows = list(windows(trace))
    for begin, completed in batch_windows:
        assert len(completed) == clients
        assert all(metrics["kernel"] == "gemm" and metrics["size"] == 128
                   and metrics["loops"] == 30 and metrics["batch"] == 1 for _, metrics in completed)
        end = max(stamp for stamp, _ in completed)
        latency_s = [(stamp - begin) / 1e9 for stamp, _ in completed]
        through = 30 * clients / max(latency_s)
        trials.append({
            "wall_s": max(latency_s), "client_gap_s": max(latency_s) - min(latency_s),
            "outputs_per_second": through,
            **resource_window(samples, environment, begin, end, 30 * clients),
        })
    assert len(trials) == 3, f"Expected three scale trials for {folder}"
    observed = [row for row in samples if row["roles"]]
    assert observed
    initial = [row["host_kib"]["MemAvailable"] for row in samples if row["host_ns"] < observed[0]["host_ns"]]
    return {
        "directory": str(folder), "clients": clients,
        "median_outputs_per_second": median(trial["outputs_per_second"] for trial in trials),
        "median_client_gap_s": median(trial["client_gap_s"] for trial in trials),
        "host_idle_kib": round(median(initial)) if initial else None,
        "host_observed_vm_min_kib": min(row["host_kib"]["MemAvailable"] for row in observed),
        "startup": startup(samples, batch_windows[0][0]),
        "trials": trials,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stem", type=Path)
    stem = parser.parse_args().stem
    print(json.dumps([summarize(stem.with_name(f"{stem.name}-scale-u{clients}"), clients)
                      for clients in range(1, 5)], indent=2))
