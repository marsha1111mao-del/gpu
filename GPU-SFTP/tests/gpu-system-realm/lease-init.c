// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <ctype.h>
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/timerfd.h>
#include <time.h>
#include <unistd.h>

enum { CLIENTS = 4 };
enum stage { IDLE, ACQUIRING, RESTORING, OWNED, DRAINING, RELEASING };
enum decision { CONTINUE, TASK_LIMIT, TIME_LIMIT, FINISHED, FAILED };

struct request {
	unsigned int client;
	unsigned long id;
	unsigned int tasks, completed;
};

static void fail(const char *reason)
{
	printf("LEASE_FATAL %s\n", reason);
	for (;;)
		pause();
}

static void poweroff(void)
{
	reboot(RB_POWER_OFF);
	fail("poweroff");
}

static int same_request(struct request req, struct request owner)
{
	return req.client == owner.client && req.id == owner.id;
}

static uint64_t monotonic_ms(void)
{
	struct timespec now;

	if (clock_gettime(CLOCK_MONOTONIC, &now))
		fail("monotonic clock");
	return (uint64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static void arm_deadline(int timer, unsigned long quantum_ms)
{
	struct itimerspec timeout = {0};

	timeout.it_value.tv_sec = quantum_ms / 1000;
	timeout.it_value.tv_nsec = (quantum_ms % 1000) * 1000000;
	if (timerfd_settime(timer, 0, &timeout, NULL))
		fail("deadline timer");
}

static void expire_slice(int timer, struct request owner, unsigned int queued,
			uint64_t grant_ms, enum stage *stage, int expired)
{
	if (*stage != OWNED || !expired || !queued)
		return;
	*stage = DRAINING;
	arm_deadline(timer, 0);
	printf("LEASE_SYSTEM_EXPIRE %u %lu %llu %u\n", owner.client, owner.id,
	       (unsigned long long)(monotonic_ms() - grant_ms), queued);
}

static void system_realm(void)
{
	struct request queue[CLIENTS], owner = {0};
	unsigned long latest[CLIENTS] = {0};
	unsigned int head = 0, queued = 0;
	unsigned int task_limit = 0, tasks_this_lease = 0;
	unsigned long quantum_ms = 0;
	uint64_t grant_ms = 0;
	int expired = 0;
	int timer = timerfd_create(CLOCK_MONOTONIC, TFD_CLOEXEC | TFD_NONBLOCK);
	struct pollfd inputs[] = {
		{ .fd = STDIN_FILENO, .events = POLLIN },
		{ .fd = timer, .events = POLLIN },
	};
	enum decision decision = CONTINUE;
	enum stage stage = IDLE;
	char line[128], command[24], extra;

	if (timer < 0)
		fail("deadline timer create");
	puts("LEASE_SYSTEM_READY 2");
	for (;;) {
		struct request req = {0};
		unsigned int arg = 0, status = 0;
		int fields;
		int ready = poll(inputs, 2, -1);

		if (ready < 0) {
			if (errno == EINTR)
				continue;
			fail("deadline poll");
		}
		if (inputs[1].revents & POLLIN) {
			uint64_t ticks;

			if (read(timer, &ticks, sizeof(ticks)) == (ssize_t)sizeof(ticks))
				expired = 1;
			else if (errno != EAGAIN)
				fail("deadline timer read");
			expire_slice(timer, owner, queued, grant_ms, &stage, expired);
		}
		if (inputs[0].revents & (POLLERR | POLLNVAL))
			fail("system console poll");
		if (!(inputs[0].revents & (POLLIN | POLLHUP)))
			continue;
		if (!fgets(line, sizeof(line), stdin))
			break;

		if (!strcmp(line, "halt\n") && stage == IDLE && !queued)
			poweroff();
		fields = sscanf(line, "%23s %u %lu %u %u %c", command,
				&req.client, &req.id, &arg, &status, &extra);
		if (fields == 3 && !strcmp(command, "policy") && stage == IDLE && !queued) {
			if (req.client > 600000 || req.id > 600000)
				fail("policy bounds");
			task_limit = req.client;
			quantum_ms = req.id;
			printf("LEASE_SYSTEM_POLICY %u %lu\n", task_limit, quantum_ms);
			continue;
		}
		if (fields < 3 || req.client >= CLIENTS || !req.id)
			fail("system frame");

		if (fields == 4 && arg && !strcmp(command, "request")) {
			if (req.id <= latest[req.client] || queued == CLIENTS ||
			    (stage != IDLE && req.client == owner.client))
				fail("duplicate request");
			for (unsigned int i = 0; i < queued; i++)
				if (queue[(head + i) % CLIENTS].client == req.client)
					fail("client already queued");
			latest[req.client] = req.id;
			req.tasks = arg;
			queue[(head + queued) % CLIENTS] = req;
			queued++;
		} else if (!same_request(req, owner)) {
			fail("owner mismatch");
		} else if (fields == 3 && !strcmp(command, "acquired") && stage == ACQUIRING) {
			stage = RESTORING;
			tasks_this_lease = 0;
			expired = 0;
			printf("LEASE_SYSTEM_GRANT %u %lu\n", owner.client, owner.id);
		} else if (fields == 3 && !strcmp(command, "ready") && stage == RESTORING) {
			grant_ms = monotonic_ms();
			stage = OWNED;
			arm_deadline(timer, quantum_ms);
			printf("LEASE_SYSTEM_RUNNING %u %lu\n", owner.client, owner.id);
		} else if (fields == 5 && !strcmp(command, "checkpoint") &&
			   (stage == OWNED || (stage == DRAINING && expired))) {
			uint64_t elapsed = monotonic_ms() - grant_ms;

			if (arg != owner.completed + 1 || arg > owner.tasks)
				fail("out-of-order checkpoint");
			owner.completed = arg;
			tasks_this_lease++;
			decision = CONTINUE;
			if (status)
				decision = FAILED;
			else if (owner.completed == owner.tasks)
				decision = FINISHED;
			else if (queued && task_limit && tasks_this_lease >= task_limit)
				decision = TASK_LIMIT;
			else if (queued && quantum_ms && expired)
				decision = TIME_LIMIT;
			if (decision != CONTINUE) {
				stage = DRAINING;
				arm_deadline(timer, 0);
			}
			printf("LEASE_SYSTEM_DECISION %u %lu %u %u %llu %u\n",
			       owner.client, owner.id, arg, decision,
			       (unsigned long long)elapsed, queued);
		} else if (fields == 3 && !strcmp(command, "release") && stage == DRAINING) {
			stage = RELEASING;
			printf("LEASE_SYSTEM_RELEASE %u %lu\n", owner.client, owner.id);
		} else if (fields == 3 && !strcmp(command, "released") && stage == RELEASING) {
			stage = IDLE;
			printf("LEASE_SYSTEM_RETURNED %u %lu\n", owner.client, owner.id);
			if (decision == TASK_LIMIT || decision == TIME_LIMIT) {
				queue[(head + queued) % CLIENTS] = owner;
				queued++;
			}
		} else {
			fail("invalid ownership transition");
		}
		expire_slice(timer, owner, queued, grant_ms, &stage, expired);

		if (stage == IDLE && queued) {
			owner = queue[head];
			head = (head + 1) % CLIENTS;
			queued--;
			stage = ACQUIRING;
			printf("LEASE_SYSTEM_ACQUIRE %u %lu\n", owner.client, owner.id);
		}
	}
	fail("system console closed");
}

static FILE *guest_input, *guest_output;

static void start_workload_init(void)
{
	int to_guest[2], from_guest[2];
	char *line = NULL;
	size_t length = 0;
	pid_t pid;

	if (pipe(to_guest) || pipe(from_guest))
		fail("worker pipe");
	pid = fork();
	if (pid < 0)
		fail("worker fork");
	if (!pid) {
		if (dup2(to_guest[0], STDIN_FILENO) < 0 ||
		    dup2(from_guest[1], STDOUT_FILENO) < 0 ||
		    dup2(from_guest[1], STDERR_FILENO) < 0)
			_exit(126);
		close(to_guest[0]);
		close(to_guest[1]);
		close(from_guest[0]);
		close(from_guest[1]);
		execl("/init", "/init", NULL);
		_exit(127);
	}
	close(to_guest[0]);
	close(from_guest[1]);
	guest_input = fdopen(to_guest[1], "w");
	guest_output = fdopen(from_guest[0], "r");
	if (!guest_input || !guest_output)
		fail("worker fdopen");
	setvbuf(guest_output, NULL, _IONBF, 0);
	while (getline(&line, &length, guest_output) >= 0) {
		fputs(line, stdout);
		if (!strcmp(line, "XSHM_READY\n")) {
			free(line);
			return;
		}
	}
	fail("worker boot");
}

static int guest_command(const char *command)
{
	char *line = NULL;
	size_t length = 0;
	int status;
	char extra;

	if (fprintf(guest_input, "%s\n", command) < 0 || fflush(guest_input))
		fail("worker command");
	while (getline(&line, &length, guest_output) >= 0) {
		fputs(line, stdout);
		if (sscanf(line, "XSHM_COMMAND_EXIT=%d %c", &status, &extra) == 1) {
			free(line);
			return status;
		}
	}
	fail("worker closed");
	return 127;
}

static void expect_reply(const char *reply, unsigned long id)
{
	char line[128], expected[128];

	snprintf(expected, sizeof(expected), "%s %lu\n", reply, id);
	if (!fgets(line, sizeof(line), stdin) || strcmp(line, expected))
		fail("client reply mismatch");
}

static int continue_lease(unsigned long id)
{
	char line[128], command[24], extra;
	unsigned long received;

	if (!fgets(line, sizeof(line), stdin) ||
	    sscanf(line, "%23s %lu %c", command, &received, &extra) != 2 ||
	    received != id)
		fail("checkpoint reply mismatch");
	if (!strcmp(command, "continue"))
		return 1;
	if (strcmp(command, "yield"))
		fail("invalid checkpoint reply");
	return 0;
}

static void run_workload(unsigned long id, unsigned int tasks, const char *first,
			 const char *next)
{
	char command[96];
	unsigned int task = 0;
	int status = 0;

	printf("LEASE_CLIENT_REQUEST %lu\n", id);
	while (task < tasks && !status) {
		expect_reply("grant", id);
		if (guest_command("insmod /panthor.ko native_realm_wc=1"))
			fail("panthor load");
		printf("LEASE_CLIENT_DRIVER_READY %lu\n", id);
		expect_reply("start", id);
		for (;;) {
			snprintf(command, sizeof(command), "performance %s", task ? next : first);
			printf("LEASE_CLIENT_WORK_START %lu %u\n", id, task + 1);
			status = guest_command(command);
			printf("LEASE_CLIENT_WORK_END %lu %u %d\n", id, ++task, status);
			if (!continue_lease(id))
				break;
			if (status || task == tasks)
				fail("continuation without runnable task");
		}
		if (guest_command("rmmod panthor"))
			fail("panthor unload");
		printf("LEASE_CLIENT_RELEASE %lu\n", id);
		expect_reply("returned", id);
	}
	printf("LEASE_CLIENT_COMPLETE %lu %d\n", id, status);
}

static int valid_profile(const char *name)
{
	for (; *name; name++)
		if (!isalnum((unsigned char)*name) && *name != '-')
			return 0;
	return 1;
}

static void client_realm(void)
{
	const char *setup[] = {
		"register", "pool-source 4096", "pool-write 0 11255808",
		"insmod /drm_exec.ko", "insmod /drm_gpuvm.ko",
		"insmod /drm_shmem_helper.ko", "insmod /gpu-sched.ko",
	};
	unsigned long latest = 0;
	char line[192], first[64], next[64], extra;

	start_workload_init();
	for (size_t i = 0; i < sizeof(setup) / sizeof(setup[0]); i++)
		if (guest_command(setup[i]))
			fail("client setup");
	puts("LEASE_CLIENT_READY");
	while (fgets(line, sizeof(line), stdin)) {
		unsigned long id;
		unsigned int tasks;
		int fields;

		if (!strcmp(line, "halt\n"))
			poweroff();
		if (!strcmp(line, "audit\n")) {
			if (guest_command("pool-read 0") || guest_command("kernel-log"))
				fail("client audit");
			puts("LEASE_CLIENT_AUDIT");
			continue;
		}
		fields = sscanf(line, "run %lu %u %63s %63s %c", &id, &tasks,
				first, next, &extra);
		if ((fields != 3 && fields != 4) || id <= latest || !tasks)
			fail("client request");
		if (fields == 3)
			strcpy(next, first);
		if (!valid_profile(first) || !valid_profile(next))
			fail("invalid workload name");
		latest = id;
		run_workload(id, tasks, first, next);
	}
	fail("client console closed");
}

static void relay_write(int fd, const char *data, size_t length)
{
	while (length) {
		ssize_t written = write(fd, data, length);

		if (written < 0 && errno == EINTR)
			continue;
		if (written <= 0)
			fail("native relay write");
		data += written;
		length -= written;
	}
}

/* Reuse the accepted /init setup (mounts, rootfs and Vulkan environment),
 * then replace its command child with the persistent native agent. The
 * bootstrap relays consoles; inference never blocks delivery of EXPIRE.
 */
static void native_client_relay(const char *command)
{
	static const char * const setup[] = {
		"register",
		"insmod /drm_exec.ko", "insmod /drm_gpuvm.ko",
		"insmod /drm_shmem_helper.ko", "insmod /gpu-sched.ko",
	};
	char data[2048];
	struct pollfd inputs[2];

	if (strlen(command) > sizeof(data) - 2 || strchr(command, '\n'))
		fail("native bootstrap command");
	start_workload_init();
	for (size_t i = 0; i < sizeof(setup) / sizeof(setup[0]); i++)
		if (guest_command(setup[i]))
			fail("native dependency module");
	if (fprintf(guest_input, "%s\n", command) < 0 || fflush(guest_input))
		fail("native bootstrap start");
	inputs[0] = (struct pollfd){.fd = STDIN_FILENO, .events = POLLIN};
	inputs[1] = (struct pollfd){.fd = fileno(guest_output), .events = POLLIN};
	for (;;) {
		int ret = poll(inputs, 2, -1);

		if (ret < 0 && errno == EINTR)
			continue;
		if (ret < 0)
			fail("native relay poll");
		for (unsigned int i = 0; i < 2; i++) {
			if (inputs[i].revents & POLLIN) {
				ssize_t length = read(inputs[i].fd, data, sizeof(data));

				if (length <= 0)
					fail("native relay read");
				relay_write(i ? STDOUT_FILENO : fileno(guest_input), data, length);
			}
			if (inputs[i].revents & (POLLHUP | POLLERR | POLLNVAL))
				fail("native relay closed");
		}
	}
}

int main(int argc, char **argv)
{
	setvbuf(stdout, NULL, _IONBF, 0);
	/* poll() must see every unread control frame, including piped batches. */
	setvbuf(stdin, NULL, _IONBF, 0);
	if (!strcmp(argv[0], "/lease-native-client")) {
		char command[2048];
		FILE *config;

		if (argc == 1) {
			config = fopen("/native-client-command", "r");
			if (!config || !fgets(command, sizeof(command), config) ||
			    !strchr(command, '\n'))
				fail("native bootstrap config");
			fclose(config);
			*strchr(command, '\n') = 0;
			native_client_relay(command);
		} else if (argc == 2) {
			native_client_relay(argv[1]);
		} else {
			fail("native bootstrap arguments");
		}
	} else if (!strcmp(argv[0], "/lease-system"))
		system_realm();
	else
		client_realm();
	return 1;
}
