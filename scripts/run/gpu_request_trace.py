"""Dispatch timed, independent GPU requests on provisioned guest consoles."""

import re
import time


def run_trace(requests, console, submit, parse, marker, save, timeout=2400):
    """Schedule one active command per guest and preserve each arrival time."""
    if not requests:
        raise ValueError("request trace is empty")
    jobs = [
        dict(request, index=index, status="pending")
        for index, request in enumerate(requests)
    ]
    for job in jobs:
        if job["arrival_ms"] < 0 or job["vm"] not in console.buffers:
            raise ValueError(f"Invalid request {job}")
    pending = sorted(jobs, key=lambda job: (job["arrival_ms"], job["index"]))
    active = {}
    expression = re.compile(re.escape(marker) + rb"(\d{1,3})(?:\[[^\r\n]*)?\r*\n")
    origin = time.monotonic_ns()
    for job in jobs:
        job["arrival_ns"] = origin + job["arrival_ms"] * 1000000
    summary = {"trace_start_ns": origin, "requests": jobs, "status": "RUNNING"}
    save(summary)

    while pending or active:
        now = time.monotonic_ns()
        for job in pending[:]:
            vm = job["vm"]
            if job["arrival_ns"] > now or vm in active:
                continue
            pending.remove(job)
            job.update(dispatch_ns=time.monotonic_ns(), status="running")
            active[vm] = job
            console.buffers[vm] = b""
            submit(job)

        delay = min((job["arrival_ns"] - now for job in pending if job["vm"] not in active),
                    default=100000000)
        console.pump(max(0, min(0.1, delay / 1e9)))
        for vm, job in list(active.items()):
            now = time.monotonic_ns()
            data = console.buffers[vm]
            match = expression.search(data)
            if match is None:
                if now - job["dispatch_ns"] > timeout * 1000000000:
                    job.update(status="timeout", observed_ns=now)
                    save(summary)
                    raise TimeoutError(f"GPU request {job['index']} on Client {vm}")
                continue
            code = int(match[1])
            job.update(completed_ns=now, returncode=code, status="failed")
            console.buffers[vm] = data[match.end():]
            save(summary)
            if code:
                raise RuntimeError(f"GPU request {job['index']} exited with {code}")
            log = data[:match.start()].decode(errors="replace").replace("\r", "")
            job["metrics"] = parse(log, job)
            job["status"] = "PASS"
            del active[vm]
            save(summary)

    summary["end_ns"] = max(job["completed_ns"] for job in jobs)
    summary["status"] = "PASS"
    save(summary)
    return summary
