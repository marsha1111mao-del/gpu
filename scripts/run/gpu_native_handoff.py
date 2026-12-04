"""Retained native-GPU handoff protocol and five requested experiment groups.

Transport supplies send(role, line), receive(timeout) -> (role, line), and
api(client, request) -> authoritative KVM JSON reply. Its console reader must
retain raw output and reject process/kernel failures. This module does not
acquire lab ownership or deploy payloads; the hardware entry point must do so.
"""
from dataclasses import dataclass
import time

GROUPS = (
    ('A', 10, 1, 1), ('B', 50, 1, 1), ('C', 100, 1, 1),
    ('D', 50, 8, 1), ('E', 50, 1, 8),
)
COUNTERS = ('handoffs', 'minimum_checks', 'full_checks', 'resets', 'recoveries',
            'revoke_ns', 'check_ns', 'reset_ns', 'contexts', 'policy',
            'fault_observations', 'drain_ns')


class RejectedNativeAction(RuntimeError):
    """A real kernel refusal, distinct from a missing/lost API response."""
    def __init__(self, errno, message):
        super().__init__(message)
        self.errno = errno


def validate_qualification(result, fingerprint, reset_interval):
    """Require physical evidence for these exact program/module inputs."""
    if result.get('scope') != 'PHYSICAL_RK3588_NATIVE_RETAINED_FUNCTIONAL' or result.get('status') != 'PASS_NATIVE_RETAINED_TRIAL':
        raise ValueError('Qualification is not a completed physical native trial')
    settings = result['settings']
    if settings['stack_fingerprint'] != fingerprint or settings['R'] != reset_interval:
        raise ValueError('Qualification uses different code or reset policy')
    if not settings.get('qualify_preservation') or not result.get('restoration', {}).get('restored'):
        raise ValueError('Qualification did not validate preservation and restoration')
    experiment = result['experiment']
    rows = experiment.get('qualification_handoffs', [])
    if len(rows) < 16 or any([entry.get('errno') for entry in row['rejected']] != [116, 16] for row in rows):
        raise ValueError('Missing repeated preservation/stale-owner kernel checks')
    if experiment['qualification_counter_delta']['handoffs'] != len(rows):
        raise ValueError('Qualification handoffs were not executed by RMM')
    if reset_interval > 1 and experiment['qualification_counter_delta']['resets'] < 2:
        raise ValueError('Qualification did not cover two periodic reset intervals')
    workloads = result['workloads']
    if len(workloads) != 2 or {row['input_seed'] for row in workloads.values()} != {0, 1}:
        raise ValueError('Qualification needs distinct fixed per-Client inputs')
    if len({row['cpu_reference_digest'] for row in workloads.values()}) != 2:
        raise ValueError('Qualification outputs are not distinguishable between Clients')
    if any(row.get('numerical_output_count') != 1000 for row in workloads.values()):
        raise ValueError('Missing full per-output numerical validation')
    return True


def key_values(line):
    return {key: int(value) for key, value in
            (part.split('=', 1) for part in line.split() if '=' in part)}


@dataclass(frozen=True)
class Policy:
    quantum_ms: int = 50
    check_interval: int = 1
    reset_interval: int = 1

    def validate(self, qualified_no_reset=False):
        if not 1 <= self.quantum_ms <= 1000:
            raise ValueError('Q must be in 1..1000 ms')
        if not 1 <= self.check_interval <= 255 or not 1 <= self.reset_interval <= 255:
            raise ValueError('K/R must be in 1..255')
        if self.reset_interval > 1 and not qualified_no_reset:
            raise ValueError('R > 1 requires exact-stack physical context/isolation qualification')


class Controller:
    def __init__(self, transport, policy, clients=2, *, qualified_no_reset=False,
                 qualification_cycles=0):
        policy.validate(qualified_no_reset)
        if not 1 <= clients <= 4:
            raise ValueError('Native context count must be 1..4')
        if qualification_cycles and (clients != 2 or qualification_cycles < 16 or
                                     qualification_cycles > 32 or qualification_cycles % clients):
            raise ValueError('Preservation qualification needs 16..32 balanced two-Client handoffs')
        self.qualification_cycles = qualification_cycles
        self.io, self.policy, self.clients = transport, policy, clients
        self.epochs = [0] * clients
        self.created = set()
        self.done = set()
        self.pending = []
        self.started = False
        self.records = {'status': 'IN_PROGRESS', 'policy': policy.__dict__,
                        'calls': [], 'handoffs': [], 'done_host_ns': {},
                        'metric_scope': 'Host call/console time and Guest observed firmware CSG ACK. CSG ACK is not an exact first GPU instruction timestamp.',
                        'physical_gpu_busy_ns': None}

    def call(self, client, action, **extra):
        request = {'action': action, 'epoch': self.epochs[client], **extra}
        if action == 'Query':
            request['epoch'] = 0
        start = time.monotonic_ns()
        record = {'client': client, 'request': request, 'start_ns': start}
        self.records['calls'].append(record)
        try:
            reply = self.io.api(client, request)
            record.update(reply=reply, end_ns=time.monotonic_ns())
            if reply['status'] or reply.get('flags', 0):
                # Even successful recovery leaves flags=lost. Recovery is
                # handled by abort(), never resumed as original execution.
                raise RuntimeError(f'Native context invalid: {reply}')
            if action in ('Create', 'Resume', 'Query'):
                if not reply['epoch']:
                    raise RuntimeError('Missing authoritative native epoch')
                self.epochs[client] = reply['epoch']
            return reply
        except Exception as error:
            record.update(error=str(error), end_ns=time.monotonic_ns())
            raise

    def receive(self, timeout=600):
        role, line = self.io.receive(timeout)
        if 'FATAL' in line:
            raise RuntimeError(f'{role}: {line}')
        if isinstance(role, int) and line.startswith('NATIVE_CLIENT_DONE '):
            if role in self.done or not self.started:
                raise RuntimeError('Duplicate or premature formal completion')
            reported = key_values(line)
            worker = self.records.get('workers', {}).get(role, {})
            if reported.get('status') != 0 or reported.get('pid') != worker.get('pid'):
                raise RuntimeError('Completion does not belong to the initialized model process')
            self.done.add(role)
            self.records['done_host_ns'][role] = time.monotonic_ns()
            self.io.send('system', f'done {role} 0')
            return self.receive(timeout)
        return role, line

    def expect(self, role, prefix):
        for index, event in enumerate(self.pending):
            if event[0] == role and event[1].startswith(prefix):
                return self.pending.pop(index)[1]
        while True:
            event = self.receive()
            if event[0] == role and event[1].startswith(prefix):
                return event[1]
            self.pending.append(event)
            if len(self.pending) > 1000:
                raise RuntimeError('Protocol event backlog')

    def suspend(self, client):
        self.io.send(client, f'suspend {self.epochs[client]}')
        metrics = key_values(self.expect(client, 'NATIVE_CLIENT_SUSPENDED '))
        if metrics.get('epoch') != self.epochs[client] or metrics.get('phase') != 2 or metrics.get('faulted'):
            raise RuntimeError('Guest did not certify a saved context')
        return metrics

    def resume(self, client):
        reply = self.call(client, 'Resume')
        if reply['phase'] != 2:
            raise RuntimeError('RMM did not activate the requested context')
        self.io.send(client, f'resume {self.epochs[client]}')
        metrics = key_values(self.expect(client, 'NATIVE_CLIENT_RESUMED '))
        if metrics.get('epoch') != self.epochs[client] or metrics.get('phase') != 0 or metrics.get('faulted'):
            raise RuntimeError('Guest did not restore the authorized context')
        return metrics

    def counters(self):
        return {name: self.call(0, 'Query', selector=selector)['value']
                for selector, name in enumerate(COUNTERS)}

    def checked_delta(self, before, after, handoffs):
        delta = {key: after[key] - before[key] for key in COUNTERS
                 if key not in ('contexts', 'policy')}
        if delta['handoffs'] != handoffs or delta['minimum_checks'] < handoffs:
            raise RuntimeError('Actual mandatory handoff/check count differs from the protocol')
        if after['contexts'] != self.clients or after['policy'] != (
                self.policy.check_interval | self.policy.reset_interval << 8):
            raise RuntimeError('Actual context/policy changed during the trial')
        for counter, interval in (('full_checks', self.policy.check_interval),
                                  ('resets', self.policy.reset_interval)):
            expected = after['handoffs'] // interval - before['handoffs'] // interval
            if counter == 'full_checks' and before['handoffs'] == 0 and interval > 1:
                expected += int(after['handoffs'] > 0)
            if delta[counter] != expected:
                raise RuntimeError(f'Actual {counter}={delta[counter]}, expected {expected}')
        if delta['recoveries'] or delta['fault_observations']:
            raise RuntimeError('Preserved execution required recovery or observed a fault')
        return delta

    def qualify(self):
        before = self.counters()
        rows = self.records['qualification_handoffs'] = []
        for index in range(self.qualification_cycles):
            client = index % self.clients
            prior = self.epochs[client]
            row = {'client': client, 'restore': self.resume(client), 'rejected': []}
            rows.append(row)
            # Exercise real kernel rejection while the correct owner remains
            # live. A rejected request must not detach its IRQs or mint epochs.
            other = 1 - client
            for target, request in ((client, {'action': 'Park', 'epoch': prior}),
                                    (other, {'action': 'Resume', 'epoch': self.epochs[other]})):
                expected_epochs = dict(enumerate(self.epochs))
                try:
                    self.io.api(target, request)
                except RejectedNativeAction as error:
                    expected_errno = 116 if target == client else 16
                    if error.errno != expected_errno:
                        raise RuntimeError('Unexpected refusal reason during preservation qualification') from error
                    row['rejected'].append({'client': target, 'request': request,
                                            'errno': error.errno, 'error': str(error)})
                else:
                    raise RuntimeError('Stale/foreign-owner mutation was unexpectedly accepted')
                current = self.call(client, 'Query')
                if current['phase'] != 2 or current['epoch'] != expected_epochs[client]:
                    raise RuntimeError('Rejected mutation changed the active owner')
                inactive = self.call(other, 'Query')
                if inactive['phase'] != 1 or inactive['epoch'] != expected_epochs[other]:
                    raise RuntimeError('Rejected mutation changed the parked context')
            row['save'] = self.suspend(client)
            self.call(client, 'Park')
        self.records['qualification_counter_delta'] = self.checked_delta(before, self.counters(), len(rows))

    def service_metrics(self):
        """Driver-ready to stopped windows; explicitly not hardware busy time."""
        rows = self.records['handoffs']
        per = {c: {'service_window_ns': 0, 'slices': 0, 'max_hold_ns': 0,
                   'max_slice_overrun_ns': 0, 'max_resume_wait_ns': 0} for c in range(self.clients)}
        previous = {}
        for index, row in enumerate(rows):
            client = row['client']
            ready = row['restore']['ready_rmm_ns']
            stopped = row['save']['stopped_rmm_ns']
            if not ready or stopped < ready:
                raise RuntimeError('Invalid trusted-clock service window')
            hold = stopped - ready
            row['driver_ready_to_stopped_ns'] = hold
            row['slice_overrun_ns'] = max(0, hold - self.policy.quantum_ms * 1000000)
            ack = row['save'].get('first_csg_ack_rmm_ns', 0)
            if index and ack:
                prev = rows[index - 1]['save']['stopped_rmm_ns']
                if ack < prev:
                    raise RuntimeError('CSG ACK precedes the previous owner stop')
                row['prior_stop_to_csg_ack_ns'] = ack - prev
            current = per[client]
            current['slices'] += 1
            current['service_window_ns'] += hold
            current['max_hold_ns'] = max(current['max_hold_ns'], hold)
            current['max_slice_overrun_ns'] = max(current['max_slice_overrun_ns'], row['slice_overrun_ns'])
            if client in previous:
                wait = ready - previous[client]
                if wait < 0:
                    raise RuntimeError('Resume precedes the prior stop')
                current['max_resume_wait_ns'] = max(current['max_resume_wait_ns'], wait)
            else:
                current['first_wait_host_ns'] = row['host_running_ns'] - self.records['unified_release_host_ns']
            previous[client] = stopped
        values = [p['service_window_ns'] for p in per.values()]
        denominator = len(values) * sum(v * v for v in values)
        return {'per_client': per, 'jain_service_window': sum(values) ** 2 / denominator if denominator else None,
                'scope': 'RMM-clock driver-ready to stopped device availability windows, including Client preparation/idle time. Resume wait excludes initial model loading. Not a GPU hardware busy counter.'}

    def initialize(self):
        p = self.policy
        self.io.send('system', f'config {p.quantum_ms} {p.check_interval} {p.reset_interval} {self.clients}')
        self.expect('system', 'NATIVE_SYSTEM_CONFIG ')
        for client in range(self.clients):
            self.created.add(client)
            self.call(client, 'Create', check_interval=p.check_interval, reset_interval=p.reset_interval)
        for client in range(self.clients):
            self.call(client, 'Resume')
            self.io.send(client, f'initialize {self.epochs[client]}')
            self.expect(client, 'NATIVE_CLIENT_INITIALIZED ')
            warmed = key_values(self.expect(client, 'NATIVE_CLIENT_WARMED '))
            self.records.setdefault('workers', {})[client] = warmed
            self.suspend(client)
            self.call(client, 'Park')
        if self.qualification_cycles:
            self.qualify()
        self.records['counters_before'] = self.counters()

    def run(self):
        try:
            self.records['cold_start_host_ns'] = time.monotonic_ns()
            self.initialize()
            for client in range(self.clients):
                self.io.send('system', f'enqueue {client}')
                self.expect('system', f'NATIVE_SYSTEM_ENQUEUED {client}')
            self.started = True
            self.records['unified_release_host_ns'] = time.monotonic_ns()
            for client in range(self.clients):
                self.io.send(client, 'begin')
            for client in range(self.clients):
                self.expect(client, 'NATIVE_CLIENT_STARTED ')
            self.io.send('system', 'start')
            self.expect('system', 'NATIVE_SYSTEM_STARTED')
            while True:
                if self.pending:
                    role, line = self.pending.pop(0)
                else:
                    role, line = self.receive()
                if role != 'system':
                    raise RuntimeError(f'Unexpected Client event: {role}: {line}')
                parts = line.split()
                event = parts[0]
                if event == 'NATIVE_SYSTEM_ACQUIRE':
                    client, generation = map(int, parts[1:3])
                    reply = self.call(client, 'Resume')
                    self.records['handoffs'].append({'client':client, 'generation':generation,
                        'epoch':reply['epoch'], 'host_acquired_ns':time.monotonic_ns()})
                    self.io.send('system', f'acquired {client} {generation} {reply["epoch"]}')
                elif event == 'NATIVE_SYSTEM_RESTORE':
                    client, generation, epoch = map(int, parts[1:4])
                    if epoch != self.epochs[client]:
                        raise RuntimeError('System grant epoch mismatch')
                    self.io.send(client, f'resume {epoch}')
                    metrics = key_values(self.expect(client, 'NATIVE_CLIENT_RESUMED '))
                    if metrics.get('epoch') != epoch or metrics.get('phase') != 0 or metrics.get('faulted'):
                        raise RuntimeError('Restore acknowledgement mismatch')
                    self.records['handoffs'][-1]['restore'] = metrics
                    self.io.send('system', f'ready {client} {generation}')
                elif event == 'NATIVE_SYSTEM_RUNNING':
                    self.records['handoffs'][-1]['host_running_ns'] = time.monotonic_ns()
                elif event == 'NATIVE_SYSTEM_EXPIRE':
                    self.records['handoffs'][-1]['system_deadline'] = key_values(line)
                    self.records['handoffs'][-1]['host_expired_ns'] = time.monotonic_ns()
                elif event == 'NATIVE_SYSTEM_STOP':
                    client, generation = map(int, parts[1:3])
                    record = self.records['handoffs'][-1]
                    if (client, generation) != (record['client'], record['generation']):
                        raise RuntimeError('Stop does not match current owner/generation')
                    record['save'] = self.suspend(client)
                    record['host_saved_ns'] = time.monotonic_ns()
                    self.call(client, 'Park')
                    record['host_parked_ns'] = time.monotonic_ns()
                    self.io.send('system', f'parked {client} {generation}')
                elif event == 'NATIVE_SYSTEM_COMPLETE':
                    break
                elif event not in ('NATIVE_SYSTEM_DONE', 'NATIVE_SYSTEM_PARKED'):
                    raise RuntimeError(f'Unexpected broker event: {line}')
            if len(self.done) != self.clients:
                raise RuntimeError('Broker completed before all outputs were validated')
            self.records['hot_wall_ns'] = max(self.records['done_host_ns'].values()) - self.records['unified_release_host_ns']
            self.records['cold_batch_ns'] = max(self.records['done_host_ns'].values()) - self.records['cold_start_host_ns']
            self.records['counters_after'] = self.counters()
            self.records['counter_delta'] = self.checked_delta(self.records['counters_before'],
                self.records['counters_after'], len(self.records['handoffs']))
            self.records['service_metrics'] = self.service_metrics()
            self.finalize()
            self.records['status'] = 'PASS_PROTOCOL_OUTPUTS_AND_CLEANUP'
            return self.records
        except Exception as error:
            self.records.update(status='FAIL', error=str(error))
            self.abort()
            raise

    def finalize(self):
        for client in range(self.clients):
            self.resume(client)
            self.io.send(client, 'cleanup')
            self.expect(client, 'NATIVE_CLIENT_EXIT ')
            self.suspend(client)
            self.call(client, 'Park')
            self.call(client, 'Retire')
            self.created.discard(client)

    def abort(self):
        # Never retry a mutating ioctl using a guessed generation. Query the
        # actual authority first, then recover/retire. Flags=lost are expected
        # in recovery and must not be reinterpreted as preserved state.
        self.records['recovery'] = []
        for client in sorted(self.created):
            result = {'client':client}
            try:
                current = self.io.api(client, {'action':'Query','epoch':0})
                if current['phase'] not in (0, 1):
                    self.io.api(client, {'action':'Recover','epoch':current['epoch']})
                if current['phase']:
                    self.io.api(client, {'action':'Retire','epoch':current['epoch']})
                result['status'] = 'RETIRED_EXECUTION_DISCARDED'
            except Exception as error:
                result.update(status='FAILED_STATE_UNKNOWN_DO_NOT_DROP_PINS',error=str(error))
            self.records['recovery'].append(result)
