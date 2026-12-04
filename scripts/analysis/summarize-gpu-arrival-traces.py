#!/usr/bin/env python3
"""Summarize aligned GPU traces using each request's original arrival."""

import argparse
import csv
import json
from math import ceil
from pathlib import Path
import sys


def percentile(samples, level):
    return sorted(samples)[ceil(len(samples) * level / 100) - 1]


def read_report(folder):
    report = folder / "backend-result.json"
    if report.is_file():
        return json.loads(report.read_text())
    log = (folder / "controller.log").read_text()
    offset = log.index('{\n  "run_id":')
    return json.JSONDecoder().raw_decode(log[offset:])[0]


def peak_between(jobs, start, end):
    changes = [(job[start], 1) for job in jobs if start in job]
    changes.extend((job[end], -1) for job in jobs if end in job)
    count = peak = 0
    for _, change in sorted(changes, key=lambda event: (event[0], -event[1])):
        count += change
        peak = max(peak, count)
    return peak


def system_request(job):
    request = {"arrival_ns": job["scheduled_ns"]}
    if "dispatch_ns" in job:
        request["dispatch_ns"] = job["dispatch_ns"]
    if "complete_ns" in job:
        request.update(status="PASS", completed_ns=job["tasks"][-1]["work_end_ns"])
    return request


def rows(folder):
    run = read_report(folder)
    if "batches" in run:
        traces = [(b["name"], [system_request(job) for job in b["requests"]]) for b in run["batches"]]
    else:
        traces = [(b["id"], b["requests"]) for b in run.get("cases", run.get("concurrent_ml"))]
    for name, jobs in traces:
        passed = [job for job in jobs if job.get("status") == "PASS"]
        latency = [(job["completed_ns"] - job["arrival_ns"]) / 1e6 for job in passed]
        origin = min(job["arrival_ns"] for job in jobs)
        wall = (max(job["completed_ns"] for job in passed) - origin) / 1e9 if passed else 0
        yield {
            "run_id": folder.name, "trace": name, "submitted": len(jobs), "completed": len(passed),
            "timed_out": sum(job.get("status") == "timeout" for job in jobs),
            "unfinished_or_failed": len(jobs) - len(passed),
            "completed_per_second": round(len(passed) / wall, 3) if wall else "",
            **{f"p{n}_ms": round(percentile(latency, n), 3) if latency else "" for n in (50, 95, 99)},
            "peak_not_dispatched": peak_between(jobs, "arrival_ns", "dispatch_ns"),
            "peak_in_flight": peak_between(jobs, "dispatch_ns", "completed_ns"),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    args = parser.parse_args()
    results = [row for folder in args.folders for row in rows(folder)]
    writer = csv.DictWriter(sys.stdout, fieldnames=results[0].keys())
    writer.writeheader()
    writer.writerows(results)


if __name__ == "__main__":
    main()
