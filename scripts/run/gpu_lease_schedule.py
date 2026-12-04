"""Choose the next exclusive GPU lease at completed-request boundaries."""

from collections import deque
from dataclasses import dataclass, asdict
import os
import time


POLICIES = ("fifo", "round-robin", "shortest-aging")
ARRIVAL_PATTERNS = ("burst", "staggered")


class RealmLeaseCpu:
    """Move waiting vCPUs off the active Realm's core at lease boundaries."""

    def __init__(self, affinity, waiting_cpu):
        self.waiting_cpu = waiting_cpu
        self.threads = {}
        self.original = {}
        for client, threads in affinity.items():
            vcpu, = (thread for thread in threads if thread["name"].startswith("fc_vcpu"))
            cpu, = vcpu["cpus"]
            self.threads[int(client)] = vcpu["tid"]
            self.original[int(client)] = cpu
        if waiting_cpu < 0 or waiting_cpu in self.original.values():
            raise ValueError("waiting vCPU core must be separate from active cores")
        self.placement = self.original.copy()

    def move(self, client, cpu):
        start = time.monotonic_ns()
        thread = self.threads[client]
        previous = self.placement[client]
        os.sched_setaffinity(thread, {cpu})
        self.placement[client] = cpu
        if os.sched_getaffinity(thread) != {cpu}:
            raise RuntimeError(f"Realm {client} vCPU did not move to CPU {cpu}")
        return {"vm": client, "from_cpu": previous, "to_cpu": cpu,
                "elapsed_ns": time.monotonic_ns() - start}

    def select(self, client):
        transitions = []
        active_cpu = self.original[client]
        for peer, cpu in self.original.items():
            if peer != client and cpu == active_cpu:
                cpu = self.waiting_cpu
            if self.placement[peer] != cpu:
                transitions.append(self.move(peer, cpu))
        return transitions

    def restore_all(self):
        return [self.move(client, cpu) for client, cpu in self.original.items()
                if self.placement[client] != cpu]


@dataclass(frozen=True)
class Request:
    index: int
    client: int
    arrival_ns: int
    outputs: int


def request_trace(clients: int, pattern: str, reference_ns: int) -> list[Request]:
    if clients not in (3, 4) or pattern not in ARRIVAL_PATTERNS or reference_ns <= 0:
        raise ValueError("expected 3 or 4 clients, a known arrival pattern and a positive reference")
    requests = []
    lengths = (1, 4, 1, 16)
    for client in range(clients):
        for ordinal in range(len(lengths)):
            arrival = (
                0 if pattern == "burst" else (client + 2 * ordinal) * reference_ns // 2
            )
            requests.append(
                Request(len(requests), client, arrival, lengths[(client + ordinal) % len(lengths)])
            )
    return requests


class LeaseQueue:
    def __init__(self, requests: list[Request], clients: int, policy: str, aging_ns: int):
        if clients <= 0 or policy not in POLICIES or aging_ns <= 0:
            raise ValueError("expected valid client count, policy and aging interval")
        if len({job.index for job in requests}) != len(requests) or any(
            not 0 <= job.client < clients or job.arrival_ns < 0 or job.outputs < 1
            for job in requests
        ):
            raise ValueError("invalid or duplicate request")
        self.policy = policy
        self.aging_ns = aging_ns
        self.next_client = 0
        self.queues = [deque() for _ in range(clients)]
        for job in sorted(requests, key=lambda job: (job.arrival_ns, job.index)):
            self.queues[job.client].append(job)

    def next_arrival_ns(self) -> int | None:
        return min((queue[0].arrival_ns for queue in self.queues if queue), default=None)

    def pop(self, now_ns: int, *, held_client: int | None = None) -> Request | None:
        if held_client is not None:
            if self.policy != "round-robin":
                raise ValueError("lease coalescing is only compared under round-robin")
            if not 0 <= held_client < len(self.queues):
                raise ValueError("invalid current lease holder")
            queue = self.queues[held_client]
            return queue.popleft() if queue and queue[0].arrival_ns <= now_ns else None

        ready = [queue[0] for queue in self.queues if queue and queue[0].arrival_ns <= now_ns]
        if not ready:
            return None
        if self.policy == "round-robin":
            chosen = min(ready, key=lambda job: (job.client - self.next_client) % len(self.queues))
            self.next_client = (chosen.client + 1) % len(self.queues)
        else:
            oldest = min(ready, key=lambda job: (job.arrival_ns, job.index))
            if self.policy == "fifo" or now_ns - oldest.arrival_ns >= self.aging_ns:
                chosen = oldest
            else:
                chosen = min(ready, key=lambda job: (job.outputs, job.arrival_ns, job.index))
        return self.queues[chosen.client].popleft()


def run_leases(settings, profiles, consoles, action, parse_workload, result, save, *,
               now=time.monotonic_ns, sleep=time.sleep):
    """Run the frozen trace through the existing exclusive handoff interface."""
    clients = settings["clients"]
    policy = settings["policy"]
    limit = settings["requests_per_lease"]
    reference = settings["reference_ns"]
    requests = request_trace(clients, settings["arrival_pattern"], reference)
    if [asdict(request) for request in requests] != settings["trace"]:
        raise ValueError("trace differs from the frozen profile")
    if limit not in (1, 4) or (limit > 1 and policy != "round-robin"):
        raise ValueError("unsupported lease size for policy comparison")
    if settings["aging_ns"] != 2 * reference:
        raise ValueError("aging threshold differs from plan")
    names = {count: f"ml-exp-lease-gemm128-l{count}" for count in (1, 4, 16)}
    for count, name in names.items():
        profile = profiles[name]
        if (profile["kernel"], profile["size"], profile["channels"], profile["warmup"],
                profile["loops"], profile["batch"]) != ("gemm", 128, 1, 0, count, 1):
            raise ValueError(f"profile does not match trace work: {name}")

    queue = LeaseQueue(requests, clients, policy, settings["aging_ns"])
    origin = result["trace_start_ns"] = now()
    stages = result["schedule"] = []
    clock = lambda: now() - origin
    while (arrival := queue.next_arrival_ns()) is not None:
        remaining = arrival - clock()
        if remaining > 0:
            sleep(remaining / 1e9)
            continue
        job = queue.pop(clock())
        client = job.client
        lease = {"client": client, "start_ns": clock(), "requests": []}
        stages.append(lease)
        save()
        lease["acquire_ns"] = action(client, "GpuAcquire")
        start = clock()
        consoles.command(client, "insmod /panthor.ko")
        lease["driver_init_ns"] = clock() - start
        for index in range(limit):
            start = clock()
            record = dict(asdict(job), profile=names[job.outputs], started_ns=start,
                          selected_ns=lease["start_ns"] if index == 0 else start)
            lease["requests"].append(record)
            save()
            output = consoles.command(client, "performance " + record["profile"], timeout=2400)
            record["completed_ns"] = clock()
            if "PERFORMANCE_CASE_RESULT=PASS" not in output:
                raise RuntimeError(f"workload missing PASS marker for request {job.index}")
            record["metrics"] = parse_workload(output, profiles[record["profile"]])
            record["status"] = "PASS"
            if index + 1 == limit or (job := queue.pop(clock(), held_client=client)) is None:
                break
        start = clock()
        consoles.command(client, "rmmod panthor")
        lease["driver_stop_ns"] = clock() - start
        lease["release_ns"] = action(client, "GpuRelease")
        lease["end_ns"] = clock()
        lease["status"] = "PASS"
        save()
