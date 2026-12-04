#!/usr/bin/env python3
"""Summarize completed parameter runs without assigning values to missing cells."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import runpy
from statistics import median


MODEL_METRICS = (Path(__file__).resolve().parents[2]
                 / "build/gpu-comprehensive-20261114/workload_metrics-r2.py")


def read(path):
    return json.loads(path.read_text())


def audit_collection(folder, receipt, prefix=""):
    for name, expected in read(folder / receipt).items():
        with (folder / (prefix + name)).open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"{folder.name}: collected bytes differ for {name}")


def phase_split(metrics):
    intervals = metrics.get("submit_finish_ns")
    if intervals is None:
        return {}
    samples = metrics["samples_ns"]
    if len(intervals) != metrics["loops"] or len(samples) != len(intervals):
        raise ValueError("phase sample count differs from workload")
    for sample, parts in zip(samples, intervals):
        if len(parts) != 2 or any(type(v) is not int or v < 0 for v in parts):
            raise ValueError("malformed submit/finish sample")
        if sample[0] != sum(parts):
            raise ValueError("submit and finish do not reconstruct execution interval")
    divisor = len(intervals) * metrics["batch"] * 1e6
    return {name: sum(p[i] for p in intervals) / divisor
            for i, name in enumerate(("submit_ms", "finish_ms"))}


def row_metrics(metrics):
    return {
        **{name: metrics[name] for name in (
            "score", "renderer", "mean_ms", "p95_ms", "context_ms", "compile_ms",
            "upload_ms", "application_total_ms", "device_setup_ms", "GPU_model_load_ms",
            "cpu_reference_and_load_ms", "input_prep_ms", "CPU_reference_infer_ms",
            "global_cleanup_ms", "scenes",
        ) if name in metrics},
        **{alias: metrics[name] for name, alias in (
            ("execute_ms_per_result", "submit_finish_ms"),
            ("readback_ms_per_result", "readback_ms"),
            ("validate_ms_per_result", "validate_ms"),
        ) if name in metrics},
        **phase_split(metrics),
    }


def numbers(folder, proof_root, run, case_settings, parse_trained):
    if (folder / "backend-result.json").is_file():
        audit_collection(folder, "backend-collection.json", prefix="backend-")
        d = read(folder / "backend-result.json")
        if not d["status"].startswith("PASS_"):
            raise ValueError(f"{run}: backend workload failed")
        if (d["identities_before"] != d["identities_after"]
                or any(d["vm_exits"].values()) or not d["restoration"]["restored"]
                or d["restoration"]["host_errors"]):
            raise ValueError(f"{run}: backend identity, health or restoration failed")
        if "schedule" in d:
            trace = {r["index"]: r for r in d["settings"]["schedule"]["trace"]}
            seen = set()
            end = 0
            limit = d["settings"]["schedule"]["requests_per_lease"]
            for index, lease in enumerate(d["schedule"]):
                jobs = lease["requests"]
                if not 1 <= len(jobs) <= limit or lease["start_ns"] < end:
                    raise ValueError(f"{run}: oversized or overlapping lease")
                if lease["status"] != "PASS" or lease["start_ns"] >= lease["end_ns"]:
                    raise ValueError(f"{run}: failed or invalid lease")
                end = lease["end_ns"]
                last = lease["start_ns"]
                for job in lease["requests"]:
                    expected = trace.get(job["index"])
                    if expected is None or job["index"] in seen or any(
                        job[key] != value for key, value in expected.items()
                    ):
                        raise ValueError(f"{run}: mismatched or repeated request")
                    if (job["client"] != lease["client"] or job["status"] != "PASS"
                            or job["metrics"]["loops"] != job["outputs"]
                            or job["metrics"]["batch"] != 1 or job["metrics"]["warmup"] != 0
                            or not max(last, job["arrival_ns"]) <= job["selected_ns"]
                            <= job["started_ns"] < job["completed_ns"] <= end):
                        raise ValueError(f"{run}: invalid request ownership, work or timeline")
                    last = job["completed_ns"]
                    seen.add(job["index"])
                    yield {
                        "client": job["client"], "profile": job["profile"], "lease": index,
                        "request": job["index"], "outputs": job["outputs"],
                        "arrival_ms": job["arrival_ns"] / 1e6,
                        "start_ms": job["started_ns"] / 1e6,
                        "application_complete_ms": job["completed_ns"] / 1e6,
                        "response_ms": (job["completed_ns"] - job["arrival_ns"]) / 1e6,
                        "queue_ms": (job["selected_ns"] - job["arrival_ns"]) / 1e6,
                        "lease_start_ms": lease["start_ns"] / 1e6,
                        "lease_end_ms": lease["end_ns"] / 1e6,
                        **{name.removesuffix("_ns") + "_ms": lease[name] / 1e6 for name in (
                            "acquire_ns", "driver_init_ns", "driver_stop_ns", "release_ns")},
                        **row_metrics(job["metrics"]),
                    }
            if seen != set(trace):
                raise ValueError(f"{run}: missing scheduled requests")
        elif "leases" in d:
            for entry in d["leases"]:
                yield {"client": entry["vm"], "profile": entry["profile"],
                       **{name.removesuffix("_ns") + "_ms": entry[name] / 1e6 for name in (
                           "queue_ns", "acquire_ns", "driver_init_ns", "workload_ns",
                           "driver_stop_ns", "release_ns", "response_ns")},
                       "dispatch_to_output_ms": (entry["work_end_ns"] - entry["submitted_ns"]) / 1e6,
                       **row_metrics(entry["metrics"])}
        else:
            for case in d["cases"]:
                for entry in case["clients"]:
                    reported = entry.get("received_end_ns")
                    timing = ({"dispatch_to_output_ms": (reported - case["submitted_ns"]) / 1e6}
                              if reported is not None else {})
                    yield {"client": entry["vm"], "profile": entry["profile"],
                           "observed_group_wall_ms": (case["end_ns"] - case["submitted_ns"]) / 1e6,
                           **timing, **row_metrics(entry["metrics"])}
        return
    path = proof_root / run / "summary.json"
    if not path.exists():
        return
    audit_collection(path.parent, "collection.json")
    d = read(path)
    if d["status"] != "PASS":
        raise ValueError(f"{run}: shared workload failed")
    if d.get("concurrent_glmark"):
        group_dispatch = min(event["dispatch"] for event in d["benchmark_events"].values())
    for entry in d.get("concurrent_glmark", []):
        if entry["returncode"] or not entry["pass_marker"]:
            raise ValueError(f"{run}: invalid completed graphics row")
        profile, = d["profiles"]
        event = d["benchmark_events"][str(entry["client"])]
        yield {"client": entry["client"], "profile": profile, **row_metrics(entry),
               "active_wall_ms": (event["end"] - event["start"]) / 1e6,
               "dispatch_to_output_ms": (event["end"] - group_dispatch) / 1e6}
    for case in d.get("concurrent_ml", []):
        profile = case["profile"]
        for entry in case["clients"]:
            metrics = entry.get("parameter_result") or entry.get("trained_model")
            if case_settings["family"] == "trained":
                log = path.with_name(f"{profile}-client-{entry['client']}.log")
                definition = {**case_settings, "threads": case_settings["model_threads"]}
                measured = parse_trained(log.read_text(), definition)
                for key in ("mean_ms", "p95_ms", "iterations"):
                    if measured[key] != metrics[key]:
                        raise ValueError(f"{run}: model summary and verified console disagree on {key}")
                metrics = measured
            if metrics is not None:
                row = {"client": entry["client"], "profile": profile, **row_metrics(metrics)}
                if "events" in case:
                    starts = [event.get("dispatch") for event in case["events"].values()]
                    ends = [event.get("timing_end") for event in case["events"].values()]
                    if starts and all(v is not None for v in starts + ends):
                        row["dispatch_to_last_timing_end_ms"] = (max(ends) - min(starts)) / 1e6
                yield row


def summarize_leases(rows):
    runs = {}
    for row in rows:
        if row["family"] == "lease":
            runs.setdefault(row["run_id"], []).append(row)
    summary = []
    for run, records in sorted(runs.items()):
        leases = {r["lease"]: r for r in records}
        handoff_phases = ("acquire_ms", "driver_init_ms", "driver_stop_ms", "release_ms")
        for lease in leases.values():
            handoff = sum(lease[name] for name in handoff_phases)
            duration = lease["lease_end_ms"] - lease["lease_start_ms"]
            if handoff < 0 or handoff > duration:
                raise ValueError(f"{run}: handoff intervals exceed lease duration")
        totals = {name + "_sum": sum(lease[name] for lease in leases.values())
                  for name in handoff_phases}
        responses = sorted(r["response_ms"] for r in records)
        origin = min(r["arrival_ms"] for r in records)
        wall = max(r["lease_end_ms"] for r in leases.values()) - origin
        outputs = sum(r["outputs"] for r in records)
        first = {}
        for r in records:
            first[r["client"]] = min(first.get(r["client"], math.inf), r["start_ms"])
        summary.append({
            **{key: records[0][key] for key in ("users", "policy", "arrivals", "requests_per_lease")},
            "run_id": run, "requests": len(records), "outputs": outputs,
            "leases": len(leases), "lease_window_s": wall / 1000, "outputs_per_s": outputs * 1000 / wall,
            "response_p50_ms": median(responses), "response_p95_ms": responses[math.ceil(.95 * len(responses)) - 1],
            "response_max_ms": responses[-1], "max_client_first_start_ms": max(first.values()) - origin,
            **{name + "_median": median(lease[name] for lease in leases.values())
               for name in handoff_phases},
            **totals,
            "handoff_total_ms": sum(totals.values()),
            "handoff_fraction_of_window": sum(totals.values()) / wall,
        })
    return summary


def summarize_graphics(rows):
    runs = {}
    for row in rows:
        if row["family"] == "graphics":
            runs.setdefault(row["run_id"], []).append(row)
    summary = []
    for run, clients in runs.items():
        scores = [row["score"] for row in clients]
        if len(scores) != clients[0]["users"]:
            raise ValueError(f"{run}: incomplete graphics results")
        last_output_ms = max(row["dispatch_to_output_ms"] for row in clients)
        summary.append({
            "id": clients[0]["id"], "run_id": run,
            "backend": clients[0]["backend"], "users": clients[0]["users"],
            "scores": scores, "median": median(scores),
            "last_output_s": last_output_ms / 1000,
            "last_device_release_s": (max(row["response_ms"] for row in clients) / 1000
                                      if clients[0]["backend"] == "timeslice" else None),
        })
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--runs", type=Path, default=Path("build/lab-runs"))
    parser.add_argument("--shared-results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cases = {case["id"]: case for case in read(args.plan)["runs"]}
    rows = []
    ledger = {name: "NOT_RUN" for name in cases}
    verified = {}
    parse_trained = runpy.run_path(str(MODEL_METRICS))["parse_trained"]
    for path in sorted(args.runs.glob("*/result.json")):
        r = read(path)
        case = r.get("settings") or {}
        name = case.get("id") if isinstance(case, dict) else None
        if name not in cases or case != cases[name]:
            continue
        run = r.get("run_id", path.parent.name)
        status = r["status"]
        if status != "COMPLETED" or r.get("returncode") != 0:
            if ledger[name] != "DATA_COLLECTED":
                ledger[name] = status
            continue
        measurements = list(numbers(path.parent, args.shared_results, run, case, parse_trained))
        if measurements:
            verified[name] = run, case, measurements
            ledger[name] = "DATA_COLLECTED"

    for name, (run, case, measurements) in verified.items():
        for values in measurements:
            row = {"run_id": run, "id": name, "backend": case["backend"],
                   "family": case["family"], "users": case["clients"],
                   "memory_mib": case["memory_mib"], **values}
            if case["family"] == "lease":
                row.update(policy=case["policy"], arrivals=case["arrival_pattern"],
                           requests_per_lease=case["requests_per_lease"])
            elif case["family"] == "trained":
                row.update(model=case["model"], iterations=case["iterations"])
            rows.append(row)

    args.out.mkdir(parents=True, exist_ok=True)
    scenes = []
    for row in rows:
        if row["family"] != "graphics":
            continue
        for index, scene in enumerate(row.pop("scenes"), start=1):
            scenes.append({
                **{key: row[key] for key in ("run_id", "backend", "users", "client")},
                "scene_index": index, "scene": scene["scene"].strip(),
                "fps": scene["fps"], "frame_ms": scene["frame_ms"],
            })
    if scenes:
        with (args.out / "graphics-scenes.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(scenes[0]))
            writer.writeheader()
            writer.writerows(scenes)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with (args.out / "parameter-results.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "coverage.json").write_text(json.dumps(ledger, indent=2) + "\n")
    (args.out / "lease-summary.json").write_text(json.dumps(summarize_leases(rows), indent=2) + "\n")
    graphics = summarize_graphics(rows)
    (args.out / "graphics-summary.json").write_text(json.dumps(graphics, indent=2) + "\n")
    print({row["id"]: {"scores": row["scores"], "median": row["median"],
                       "last_output_s": row["last_output_s"]} for row in graphics})


if __name__ == "__main__":
    main()
