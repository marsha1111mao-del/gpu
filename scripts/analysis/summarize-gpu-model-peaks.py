#!/usr/bin/env python3
"""Align Guest model phases with Host memory and process-lifetime samples."""

import argparse
import json
from pathlib import Path
from statistics import median


PHASES = ("load", "warmup", "execute", "output", "release")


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
            yield {
                "begin_ns": start, "end_ns": start + batch["wall_ns"],
                "jobs": [task["metrics"] for job in batch["clients"].values() for task in job["tasks"]],
                "clients": len(batch["clients"]), "policy": batch["policy"],
                "leases": len(batch["leases"]),
            }
    else:
        for batch in trace.get("cases", trace.get("concurrent_ml")):
            assert batch["status"] == "PASS"
            yield {
                "begin_ns": batch["trace_start_ns"], "end_ns": batch["end_ns"],
                "jobs": [job["metrics"] for job in batch["requests"] if job["status"] == "PASS"],
                "clients": len({job["vm"] for job in batch["requests"]}),
                "policy": None, "leases": None,
            }


def available(sample):
    return sample["host_kib"]["MemAvailable"]


def recovery(samples, end, baseline):
    if not samples:
        return {"samples": 0}
    lower = baseline - 64 * 1024
    hit = next((a for a, b, c in zip(samples, samples[1:], samples[2:])
                if min(available(a), available(b), available(c)) >= lower), None)
    return {
        "samples": len(samples),
        "observed_s": (samples[-1]["host_ns"] - end) / 1e9,
        "final_kib": available(samples[-1]),
        "within_64mib_of_baseline_s": (hit["host_ns"] - end) / 1e9 if hit else None,
    }


def summarize(folder, completed_prefix=False):
    trace = read_trace(folder)
    assert trace["status"].startswith("PASS") or (
        completed_prefix and "batches" in trace and trace["status"] == "FAIL"
        and trace["restoration"]["restored"]
    )
    path = folder / ("backend-memory.jsonl" if "batches" in trace else "memory.jsonl")
    samples = [json.loads(line) for line in path.read_text().splitlines()]
    assert all(a["host_ns"] < b["host_ns"] for a, b in zip(samples, samples[1:]))
    running = [sample for sample in samples if sample["roles"]]
    assert running
    first, last = running[0]["host_ns"], running[-1]["host_ns"]
    idle = [available(sample) for sample in samples if sample["host_ns"] < first]
    recorded = trace
    if completed_prefix and trace["status"] == "FAIL":
        prefix = []
        for batch in trace["batches"]:
            if "wall_ns" not in batch:
                break
            prefix.append(batch)
        assert prefix and len(prefix) < len(trace["batches"])
        recorded = {**trace, "batches": prefix}
    batches = list(windows(recorded))
    result = {
        "folder": str(folder), "status": trace["status"], "batches": [],
        "idle_before_kib": round(median(idle)) if idle else None,
    }
    for index, batch in enumerate(batches):
        start, end, jobs = batch["begin_ns"], batch["end_ns"], batch["jobs"]
        assert jobs and all(tuple(job["guest_memory"]) == PHASES for job in jobs)
        phases = {
            phase: {
                "available_min_kib": min(job["guest_memory"][phase]["available_min_kib"] for job in jobs),
                "process_hwm_max_kib": max(job["guest_memory"][phase]["maxrss_kib"] for job in jobs),
                "samples": sum(job["guest_memory"][phase]["samples"] for job in jobs),
            }
            for phase in PHASES
        }
        inside = [available(sample) for sample in samples if start <= sample["host_ns"] <= end]
        previous = [available(sample) for sample in running if sample["host_ns"] <= start]
        if index + 1 < len(batches):
            next_begin = batches[index + 1]["begin_ns"]
        elif recorded is not trace:
            next_begin = trace["batches"][index + 1]["submitted_ns"]
        else:
            next_begin = last
        after = [sample for sample in running if end < sample["host_ns"] < next_begin]
        result["batches"].append({
            "clients": batch["clients"], "applications": len(jobs),
            "policy": batch["policy"], "leases": batch["leases"],
            "timed_inferences": sum(job["iterations"] for job in jobs),
            "wall_s": (end - start) / 1e9,
            "guest_phases": phases, "host_available_min_kib": min(inside) if inside else None,
            "host_after_app": recovery(after, end, previous[-1]) if previous else None,
        })
    after = [sample for sample in samples if sample["host_ns"] > last]
    result["host_after_vms"] = recovery(after, last, median(idle)) if idle else None
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--completed-prefix", action="store_true")
    args = parser.parse_args()
    print(json.dumps([summarize(folder, args.completed_prefix) for folder in args.folders], indent=2))
