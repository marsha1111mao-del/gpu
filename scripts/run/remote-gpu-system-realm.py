"""Run persistent Client Realms and a separate GPU lease broker Realm."""

import base64
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from remote_common import Consoles, Platform, action, identities
from workload_metrics import parse_workload
from gpu_experiment_memory import MemorySampler
from gpu_fixed_frame_metrics import parse_fixed_frames
from gpu_fence_measurement import fence_measurements
from gpu_model_memory_measurement import model_memory_measurements

FRAME = re.compile(rb"LEASE_(?:([A-Z_]+) ([0-9 ]+)|FATAL ([^\r\n]+))\r*\n")
CONTINUE, TASK_LIMIT, TIME_LIMIT, FINISHED, FAILED = range(5)
DECISIONS = ("continue", "task_limit", "time_limit", "finished", "failed")
SYSTEM_EVENTS = {"ACQUIRE", "GRANT", "RUNNING", "EXPIRE", "DECISION", "RETURNED"}


def launch(folder, consoles, vm, settings, system):
    cpu = 1 if system else 2 + vm % 2
    role = "system" if system else "client"
    config = {
        "boot-source": {
            "kernel_image_path": str(folder / "Image"),
            "initrd_path": str(folder / "initrd.cpio"),
            "boot_args": (
                f"console=ttyS0 rdinit=/lease-{role} panic=-1 loglevel=6 "
                f"cma={'0' if system else '28M'} swiotlb=8192 panthor.rmm_service=0"
            ),
        },
        "machine-config": {
            "vcpu_count": 1,
            "mem_size_mib": 192 if system else settings["memory_mib"],
            "realm_config": {
                "hash_algorithm": "SHA256",
                "personalization_value": base64.b64encode(bytes([91 + vm]) * 64).decode(),
            },
        },
        "drives": [],
    }
    env = os.environ.copy()
    if not system:
        config["machine-config"]["gpu_passthrough"] = True
        config["drives"].append({
            "drive_id": "workload", "path_on_host": settings["rootfs"],
            "is_root_device": False, "is_read_only": True,
        })
        env.update(FC_ALLOW_TRUSTED_GPU_REALM="1", FC_GPU_RUNTIME_HANDOFF="1")
    path = folder / f"vm-{vm}.json"
    path.write_text(json.dumps(config, indent=2) + "\n")
    command = [
        "taskset", "-c", str(cpu), str(folder / "firecracker"), "--no-seccomp",
        "--api-sock", str(folder / f"vm-{vm}.sock"), "--config-file", str(path),
    ]
    process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    consoles.add(vm, process)
    consoles.receive(vm, f"LEASE_{role.upper()}_READY".encode(), timeout=90)
    affinity = {}
    for thread in (Path("/proc") / str(process.pid) / "task").iterdir():
        name = (thread / "comm").read_text().strip()
        target = cpu if name.startswith("fc_vcpu") else 0
        os.sched_setaffinity(int(thread.name), {target})
        affinity[thread.name] = {"role": name, "cpu": target}
    assert sum(a["role"].startswith("fc_vcpu") for a in affinity.values()) == 1
    return {"command": command, "affinity": affinity, "role": role}


def event(consoles, release_at=None):
    deadline = release_at if release_at is not None else time.monotonic() + 600
    while time.monotonic() < deadline:
        for vm, buffer in consoles.buffers.items():
            match = FRAME.search(buffer)
            if match:
                consoles.buffers[vm] = buffer[match.end():]
                if match[3]:
                    raise RuntimeError(f"Realm {vm}: {match[3].decode()}")
                return vm, match[1].decode(), list(map(int, match[2].split())), buffer[:match.start()]
        for vm, process in consoles.processes.items():
            if process.poll() is not None:
                raise RuntimeError(f"Realm {vm} exited early with {process.returncode}")
        consoles.pump(min(0.5, max(0, deadline - time.monotonic())))
    if release_at is not None:
        return None
    raise TimeoutError("Realm lease event timed out")


def run_batch(folder, consoles, definitions, batch, save, system_vm, client_vms, memory):
    task_limit, quantum_ms = batch["policy"]
    consoles.send(system_vm, f"policy {task_limit} {quantum_ms}")
    source, operation, fields, _ = event(consoles)
    assert (source, operation, fields) == (system_vm, "SYSTEM_POLICY", [task_limit, quantum_ms])
    trace = batch.get("trace_requests")
    if trace is None:
        workloads = batch.get("client_workloads", [{} for _ in client_vms])
        assert len(workloads) == len(client_vms)
        workloads = [dict(workload, vm=vm) for vm, workload in zip(client_vms, workloads)]
    else:
        workloads = sorted(trace, key=lambda item: item.get("offset_ms", 0))
    assert 0 < len(workloads) < 1000
    jobs = [
        {
            "id": 1000 * batch["index"] + i + 1,
            "phase": "start", "tasks": [], "offset_ms": 0,
            "tasks_per_client": batch["tasks_per_client"], "profiles": batch["profiles"],
            **workload,
        }
        for i, workload in enumerate(workloads)
    ]
    if trace is None:
        batch["clients"] = {job["vm"]: job for job in jobs}
    else:
        batch["requests"] = jobs
    batch["leases"] = []
    batch["submitted_ns"] = time.monotonic_ns()
    memory.mark("batch_start", batch=batch["index"])
    for job in jobs:
        assert job["vm"] in client_vms and job["offset_ms"] >= 0 and job["tasks_per_client"] > 0
        assert all(profile in definitions for profile in job["profiles"])
        job["scheduled_ns"] = batch["submitted_ns"] + job["offset_ms"] * 1000000
    arrivals = sorted(jobs, key=lambda job: (job["scheduled_ns"], job["id"]))
    active = {}
    owner = None
    complete = 0
    queue = []
    while complete < len(jobs):
        now = time.monotonic_ns()
        for client in arrivals[:]:
            vm = client["vm"]
            if client["scheduled_ns"] > now or vm in active:
                continue
            arrivals.remove(client)
            active[vm] = client
            first, next_profile = client["profiles"]
            client["dispatch_ns"] = time.monotonic_ns()
            consoles.send(vm, f"run {client['id']} {client['tasks_per_client']} {first} {next_profile}")
            memory.mark("client_dispatched", batch=batch["index"], vm=vm)
        next_arrival = min((job["scheduled_ns"] for job in arrivals if job["vm"] not in active),
                           default=None)
        frame = event(consoles, next_arrival / 1e9 if next_arrival is not None else None)
        if frame is None:
            continue
        source, operation, fields, output = frame
        now = time.monotonic_ns()
        system = source == system_vm
        assert operation.startswith("SYSTEM_" if system else "CLIENT_")
        vm = fields.pop(0) if system else source
        client = active[vm]
        count = client["tasks_per_client"]
        first, next_profile = client["profiles"]
        assert fields.pop(0) == client["id"]
        phase = client["phase"]
        command = operation.split("_", 1)[1]
        if command != "RELEASE":
            assert system == (command in SYSTEM_EVENTS), operation
        expected_fields = {"WORK_START": 1, "WORK_END": 2, "EXPIRE": 2,
                           "DECISION": 4, "COMPLETE": 1}
        assert len(fields) == expected_fields.get(command, 0)
        transaction = f"{vm} {client['id']}"
        if command == "EXPIRE":
            elapsed, waiters = fields
            assert owner == vm and phase in ("driver_ready", "work_end")
            assert quantum_ms and elapsed >= quantum_ms and waiters
            assert "expiry_observed_ns" not in lease
            lease.update(expiry_observed_ns=now, expiry_elapsed_ms=elapsed,
                         expiry_waiters=waiters)
            save()
            continue
        if command == "REQUEST" and phase == "start":
            client["request_ns"] = now
            queue.append(vm)
            assert "dispatch_ns" in client
            consoles.send(system_vm, f"request {transaction} {count}")
        elif command == "ACQUIRE" and phase in ("request", "queued"):
            assert owner is None and queue and queue.pop(0) == vm
            owner = vm
            lease = {"vm": vm, "request_id": client["id"], "acquire_ns": now, "task_indices": []}
            batch["leases"].append(lease)
            lease["acquire_api_ns"] = action(folder, vm, "GpuAcquire")
            lease["acquire_ack_ns"] = time.monotonic_ns()
            consoles.send(system_vm, f"acquired {transaction}")
        elif command == "GRANT" and phase == "acquire" and owner == vm:
            lease["grant_ns"] = now
            consoles.send(vm, f"grant {client['id']}")
        elif command == "DRIVER_READY" and phase == "grant":
            assert owner == vm
            lease["driver_ready_ns"] = now
            consoles.send(system_vm, f"ready {transaction}")
            command = "RESTORING"
            memory.mark("driver_ready", batch=batch["index"], vm=vm)
        elif command == "RUNNING" and phase == "restoring":
            assert owner == vm
            lease["running_ns"] = now
            consoles.send(vm, f"start {client['id']}")
            command = "DRIVER_READY"
        elif command == "WORK_START" and phase == "driver_ready":
            index, = fields
            assert owner == vm and index == len(client["tasks"]) + 1
            assert "pending_work" not in client
            client["pending_work"] = {"index": index, "start_observed_ns": now}
            lease.setdefault("first_work_start_ns", now)
            command = "DRIVER_READY"
        elif command == "WORK_END" and phase == "driver_ready":
            index, status = fields
            assert owner == vm and index == len(client["tasks"]) + 1 and index <= count
            log = output.decode(errors="replace").replace("\r", "")
            # Guest printk can share a serial line with workload stdout.
            log = re.sub(r"\[\s*\d+\.\d+\] random: crng init done(?=\n)", "", log)
            pending = client.pop("pending_work")
            assert pending["index"] == index
            task = {**pending, "work_end_ns": now, "exit": status, "waiters": len(queue)}
            if not status:
                assert "PERFORMANCE_CASE_RESULT=PASS" in log
                definition = definitions[first if index == 1 else next_profile]
                parser = parse_fixed_frames if definition.get("type") == "fixed-frame" else parse_workload
                metrics = parser(log, definition)
                if batch.get("probe") == "fence":
                    metrics = fence_measurements(log, metrics)
                elif batch.get("probe") == "model-memory":
                    metrics = model_memory_measurements(log, metrics)
                task["metrics"] = metrics
            client["tasks"].append(task)
            lease["task_indices"].append(index)
            consoles.send(system_vm, f"checkpoint {transaction} {index} {status}")
            memory.mark("task_end", batch=batch["index"], vm=vm, task=index, exit=status)
        elif command == "DECISION" and phase == "work_end" and owner == vm:
            index, decision, elapsed, waiters = fields
            assert index == len(client["tasks"]) and decision < len(DECISIONS)
            task = client["tasks"][-1]
            assert waiters == task["waiters"]
            if task["exit"]:
                expected = FAILED
            elif index == count:
                expected = FINISHED
            elif waiters and task_limit and len(lease["task_indices"]) >= task_limit:
                expected = TASK_LIMIT
            elif waiters and quantum_ms and "expiry_observed_ns" in lease:
                expected = TIME_LIMIT
            else:
                expected = CONTINUE
            assert decision == expected, (decision, expected)
            task.update(decision=DECISIONS[decision], elapsed_ms=elapsed, decision_ns=now)
            if quantum_ms and elapsed >= quantum_ms:
                lease["quantum_overrun_ms"] = elapsed - quantum_ms
            lease["last_work_end_ns"] = task["work_end_ns"]
            reply = "continue" if decision == CONTINUE else "yield"
            consoles.send(vm, f"{reply} {client['id']}")
            command = "DRIVER_READY" if decision == CONTINUE else "DRAINING"
        elif command == "RELEASE" and owner == vm:
            if not system and phase == "draining":
                consoles.send(system_vm, f"release {transaction}")
                command = "RELEASE_REQUEST"
                lease["release_request_ns"] = now
            elif system and phase == "release_request":
                lease["release_ns"] = now
                lease["release_api_ns"] = action(folder, vm, "GpuRelease")
                lease["release_ack_ns"] = time.monotonic_ns()
                owner = None
                consoles.send(system_vm, f"released {transaction}")
                memory.mark("device_released", batch=batch["index"], vm=vm)
            else:
                raise RuntimeError((vm, command, phase))
        elif command == "RETURNED" and phase == "release":
            consoles.send(vm, f"returned {client['id']}")
            if client["tasks"][-1]["decision"] in ("task_limit", "time_limit"):
                queue.append(vm)
                command = "QUEUED"
        elif command == "COMPLETE" and phase == "returned":
            assert fields == [0] and len(client["tasks"]) == count
            client["complete_ns"] = now
            del active[vm]
            complete += 1
        else:
            raise RuntimeError((vm, command, phase, owner))
        client["phase"] = command.lower()
        save()
    assert owner is None and not queue and not active and not arrivals
    batch["wall_ns"] = max(job["tasks"][-1]["work_end_ns"] for job in jobs) - batch["submitted_ns"]
    batch["order"] = [lease["vm"] for lease in batch["leases"]]
    batch["handoff"] = {
        "backend": "driver-reload-reset",
        "preemption": "completed-workload-boundary",
        "quantum_clock": "System Realm CLOCK_MONOTONIC after DRIVER_READY",
        "native_release_required": True,
        "reset_policy": "required-by-native-release",
        "preserves_application_gpu_context": False,
        "gpu_execution_gap_ns": None,
        "check_ns": None,
        "reset_ns": None,
        "transitions": [
            {"from_vm": old["vm"], "to_vm": new["vm"],
             "application_handoff_gap_ns": new["first_work_start_ns"] - old["last_work_end_ns"],
             "release_api_ns": old["release_api_ns"],
             "acquire_api_ns": new["acquire_api_ns"],
             "driver_restore_observed_ns": new["driver_ready_ns"] - new["grant_ns"],
             "drain_to_release_observed_ns": old["release_request_ns"] - old["last_work_end_ns"]}
            for old, new in zip(batch["leases"], batch["leases"][1:])
        ],
    }
    memory.mark("batch_end", batch=batch["index"])
    save()


def main(folder):
    settings = json.loads((folder / "settings.json").read_text())
    if settings.get("handoff_backend", "driver-reload-reset") != "driver-reload-reset":
        raise ValueError("The installed native handoff ABI requires driver reload and reset")
    count = settings.get("client_count", 2)
    if count not in range(1, 5):
        raise ValueError("System Realm supports one to four Clients")
    client_vms = tuple(range(count))
    system_vm = count
    definitions = json.loads((folder / "profiles.json").read_text())
    assert "kvm_arm.mode=protected" in Path("/proc/cmdline").read_text()
    assert Path("/sys/bus/platform/devices/fb000000.gpu/driver").resolve().name == "pmthor"
    consoles = Consoles(folder)
    platform = Platform(folder)
    result = {"status": "RUNNING", "settings": settings, "batches": [], "launches": {}}

    def save():
        temporary = folder / "result.tmp"
        temporary.write_text(json.dumps(result, indent=2) + "\n")
        temporary.replace(folder / "result.json")

    def role_pids():
        return {
            ("system_realm" if vm == system_vm else f"client_{vm}"): process.pid
            for vm, process in list(consoles.processes.items()) if process.poll() is None
        }

    memory = MemorySampler(folder, role_pids)
    try:
        platform.prepare(settings["gpu_hz"])
        memory.__enter__()
        memory.mark("host_idle")
        time.sleep(memory.interval + 0.1)
        for vm in (system_vm, *client_vms):
            result["launches"][vm] = launch(folder, consoles, vm, settings, vm == system_vm)
            memory.mark("realm_ready", vm=vm, role=result["launches"][vm]["role"])
            if settings.get("sample_idle"):
                time.sleep(memory.interval + 0.1)
        result["identities_before"] = identities(consoles)
        platform.monitor(consoles)
        policies = settings.get("policies", [[0, 0]] * settings["batches"])
        for index, policy in enumerate(policies):
            batch = {
                "index": index, "policy": policy,
                "tasks_per_client": settings.get("tasks_per_client", 1),
                "profiles": [settings["profile"]] * 2,
            }
            if "batch_workloads" in settings:
                batch.update(settings["batch_workloads"][index])
            result["batches"].append(batch)
            run_batch(folder, consoles, definitions, batch, save, system_vm, client_vms, memory)
            if settings.get("sample_idle"):
                time.sleep(memory.interval + 0.1)
        result["identities_after"] = identities(consoles)
        assert result["identities_after"] == result["identities_before"]
        result["handoff_order"] = [vm for batch in result["batches"] for vm in batch["order"]]
        if settings["batches"] == 2 and count == 2 and "batch_workloads" not in settings:
            order = result["handoff_order"]
            assert any(a == c and a != b for a, b, c in zip(order, order[1:], order[2:])) or (
                order[0] == order[-1] and order[1] == order[2] and order[0] != order[1]
            ), order
        for vm in client_vms:
            consoles.send(vm, "audit")
            log = consoles.receive(vm, b"LEASE_CLIENT_AUDIT", 30).decode(errors="replace")
            assert re.search(r'"result":\[\d+,4096,11255808,\d+\]', log)
            assert "Realm exclusive BO uses non-cacheable CPU aliases" in log
            assert not re.search(r"BUG:|Oops:|WARNING: CPU:|Kernel panic|translation fault|Out of memory|GPU.*fault", log)
        for vm in (system_vm, *client_vms):
            consoles.send(vm, "halt")
        result["vm_exits"] = consoles.finish()
        memory.mark("all_realms_exited")
        time.sleep(memory.interval + 0.1)
        memory.__exit__(None, None, None)
        result["status"] = "PASS_SYSTEM_REALM_HANDOFF"
    except Exception as error:
        result.update(status="FAIL", error=repr(error))
        raise
    finally:
        try:
            if memory.thread is not None and memory.thread.is_alive():
                memory.__exit__(*sys.exc_info())
            consoles.cleanup()
        finally:
            try:
                result["restoration"] = platform.restore()
            except Exception as error:
                result.update(status="FAIL_RESTORATION", restoration_error=repr(error))
                raise
            finally:
                save()
    print(result["status"])


if __name__ == "__main__":
    def terminate(signum, frame):
        raise RuntimeError(f"Remote runner received signal {signum}")

    signal.signal(signal.SIGTERM, terminate)
    main(Path(sys.argv[1]))
