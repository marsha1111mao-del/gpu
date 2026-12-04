#!/usr/bin/env python3
"""Summarize explicit fence, buffering, and Guest memory observations."""

import argparse
import json
from math import ceil
from pathlib import Path


def read_trace(folder):
    report = folder / "backend-result.json"
    if report.is_file():
        return json.loads(report.read_text())
    text = (folder / "controller.log").read_text()
    return json.JSONDecoder().raw_decode(text[text.index('{\n  "run_id":'):])[0]


def p95(values):
    return sorted(values)[ceil(len(values) * 0.95) - 1]


def summarize(folder):
    trace = read_trace(folder)
    system = "batches" in trace
    assert trace["status"].startswith("PASS")
    memory_path = folder / ("backend-memory.jsonl" if system else "memory.jsonl")
    memory = [json.loads(line) for line in memory_path.read_text().splitlines()]
    batches = trace["batches"] if system else trace.get("cases", trace.get("concurrent_ml"))
    for ordinal, batch in enumerate(batches, 1):
        if system:
            start = batch["submitted_ns"]
            end = start + batch["wall_ns"]
            jobs = [task["metrics"] for job in batch["requests"] for task in job["tasks"]]
        else:
            assert batch["status"] == "PASS"
            start, end = batch["trace_start_ns"], batch["end_ns"]
            jobs = [job["metrics"] for job in batch["requests"] if job["status"] == "PASS"]
        assert len(jobs) == 2 and all(job["completion_api"] == "GLES3_FENCE" for job in jobs)
        profile = batch.get("name", batch.get("id"))
        width, height, in_flight = (jobs[0][key] for key in ("width", "height", "batch"))
        assert all((job["width"], job["height"], job["batch"]) == (width, height, in_flight)
                   for job in jobs)
        outputs = sum(job["loops"] * in_flight for job in jobs)
        samples = [sample[0] / 1e6 for job in jobs for sample in job["samples_ns"]]
        wait = [pair[1] / 1e6 for job in jobs for pair in job["submit_finish_ns"]]
        guest = [phase for job in jobs for phase in job["guest_memory"].values()]
        host = [row["host_kib"]["MemAvailable"] for row in memory if start <= row["host_ns"] <= end]
        yield {
            "profile": profile, "ordinal": ordinal, "in_flight_per_client": in_flight,
            "output_mib_per_client": jobs[0]["output_bytes"] / (1024 * 1024),
            "wall_s": (end - start) / 1e9,
            "outputs_per_second": outputs * 1e9 / (end - start),
            "submit_to_fence_p95_ms": p95(samples),
            "after_submit_wait_p95_ms": p95(wait),
            "upload_ms_by_client": [job["upload_ms"] for job in jobs],
            "guest_available_min_mib": min(phase["available_kib"] for phase in guest) / 1024,
            "guest_process_maxrss_mib": max(phase["maxrss_kib"] for phase in guest) / 1024,
            "host_available_min_mib": min(host) / 1024 if host else None,
            "host_samples": len(host),
            "shared_counters": [job.get("shared_counters") for job in jobs],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(list(summarize(parser.parse_args().folder)), indent=2))
