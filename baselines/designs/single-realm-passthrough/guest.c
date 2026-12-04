// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static const char *const modules[] = {
	"drm_exec", "drm_gpuvm", "drm_shmem_helper", "gpu-sched", "panthor",
};

static unsigned long long now_ns(void)
{
	struct timespec time;
	if (clock_gettime(CLOCK_MONOTONIC, &time))
		abort();
	return (unsigned long long)time.tv_sec * 1000000000 + time.tv_nsec;
}

static int load_gpu(void)
{
	char path[80];
	for (size_t i = 0; i < sizeof(modules) / sizeof(*modules); i++) {
		snprintf(path, sizeof(path), "/%s.ko", modules[i]);
		int fd = open(path, O_RDONLY | O_CLOEXEC);
		if (fd < 0)
			return -1;
		int rc = syscall(SYS_finit_module, fd,
				 !strcmp(modules[i], "panthor") ? "native_realm_wc=1" : "", 0);
		close(fd);
		if (rc) {
			perror(path);
			return -1;
		}
	}
	return access("/dev/dri/renderD128", R_OK | W_OK);
}

static int setup_root(const char *dir, const char *device)
{
	char target[128];
	if (mkdir(dir, 0755) || mount(device, dir, "ext4", MS_RDONLY, "noload"))
		return -1;
	const char *const binds[] = {"/dev", "/proc", "/sys"};
	for (size_t i = 0; i < sizeof(binds) / sizeof(*binds); i++) {
		snprintf(target, sizeof(target), "%s%s", dir, binds[i]);
		if (mount(binds[i], target, NULL, MS_BIND | MS_REC, NULL))
			return -1;
	}
	snprintf(target, sizeof(target), "%s/tmp", dir);
	if (mount("tmpfs", target, "tmpfs", MS_NOSUID | MS_NODEV, "size=256m,mode=1777"))
		return -1;
	snprintf(target, sizeof(target), "%s/tmp/bundle", dir);
	if (mkdir(target, 0755) || mount("/bundle", target, NULL, MS_BIND, NULL) ||
	    mount(NULL, target, NULL, MS_REMOUNT | MS_BIND | MS_RDONLY, NULL))
		return -1;
	snprintf(target, sizeof(target), "%s/tmp/runtime-root", dir);
	return mkdir(target, 0700);
}

struct worker {
	const char *workload;
#ifdef ENABLE_MODELS
	unsigned long long case_id;
#endif
	pid_t pid;
	int socket;
	char log[120];
	unsigned long long spawn_ns, done_ns;
};

static int wait_child(pid_t pid)
{
	int status;
	pid_t got;
	do {
		got = waitpid(pid, &status, 0);
	} while (got < 0 && errno == EINTR);
	return got == pid && WIFEXITED(status) ? WEXITSTATUS(status) : 125;
}

static int start_worker(struct worker *worker, int role, const char *phase, int control)
{
	int pair[2] = {-1, -1};
	const char *root = worker->workload[0] == 'G' ? "/graphics" : "/trained";
#ifdef ENABLE_BURST
	if (worker->workload[0] == 'B')
		root = "/graphics";
#endif
	char script[64], fd[16], index[4];
	snprintf(script, sizeof(script), "/tmp/bundle/%s.sh", worker->workload);
	snprintf(index, sizeof(index), "%d", role);
	snprintf(worker->log, sizeof(worker->log), "/%s-%d.log", phase, role);
	int log = open(worker->log, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	if (log < 0)
		return -1;
	if (control && socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)) {
		close(log);
		return -1;
	}
	worker->spawn_ns = now_ns();
	worker->pid = fork();
	if (!worker->pid) {
		cpu_set_t affinity;
		CPU_ZERO(&affinity);
		CPU_SET(role, &affinity);
		if (dup2(log, STDOUT_FILENO) < 0 || dup2(log, STDERR_FILENO) < 0)
			_exit(126);
		if (setpgid(0, 0) || sched_setaffinity(0, sizeof(affinity), &affinity) ||
		    chroot(root) || chdir("/")) {
			perror("worker setup");
			_exit(126);
		}
		if (control) {
			if (fcntl(pair[1], F_SETFD, 0))
				_exit(126);
			snprintf(fd, sizeof(fd), "%d", pair[1]);
			if (setenv("GPU_NATIVE_CONTROL_FD", fd, 1) || setenv("GPU_BENCH_CONTROL", "socket", 1))
				_exit(126);
		}
#ifdef ENABLE_MODELS
		char case_id[24];
		snprintf(case_id, sizeof(case_id), "%llu", worker->case_id);
		if (setenv("SR_CASE_ID", case_id, 1))
			_exit(126);
#endif
		execl("/bin/sh", "sh", script, phase, index, NULL);
		perror("worker exec");
		_exit(127);
	}
	close(log);
	if (pair[1] >= 0)
		close(pair[1]);
	worker->socket = pair[0];
	return worker->pid < 0 ? -1 : 0;
}

static int dump_log(const struct worker *worker, int role, const char *phase)
{
	char data[4096];
	FILE *log = fopen(worker->log, "r");
	if (!log)
		return -1;
	size_t got;
	printf("SR_LOG_BEGIN %s %d\n", phase, role);
	while ((got = fread(data, 1, sizeof(data), log)))
		fwrite(data, 1, got, stdout);
	int rc = ferror(log);
	fclose(log);
	printf("\nSR_LOG_END %s %d\n", phase, role);
	unlink(worker->log);
	return rc ? -1 : 0;
}

static int await(struct worker *workers, int count, int ready)
{
	struct pollfd fds[2];
	unsigned long long end = now_ns() + (ready ? 600ULL : 1500ULL) * 1000000000;
	for (int i = 0; i < count; i++)
		fds[i] = (struct pollfd){.fd = workers[i].socket, .events = POLLIN};
	for (int pending = count; pending;) {
		if (now_ns() >= end)
			return -1;
		int n = poll(fds, count, 1000);
		if (n < 0 && errno != EINTR)
			return -1;
		if (n <= 0)
			continue;
		for (int i = 0; i < count; i++) {
			if (!fds[i].revents)
				continue;
			char frame[128];
			ssize_t len = recv(fds[i].fd, frame, sizeof(frame) - 1, 0);
			if (len <= 0)
				return -1;
			frame[len] = '\0';
			if (ready) {
				int pid, warmup, iterations, used = 0;
				if (sscanf(frame, "READY pid=%d warmup=%d iterations=%d\n%n",
					   &pid, &warmup, &iterations, &used) != 3 ||
				    used != len || pid != workers[i].pid || warmup < 0 || iterations < 1)
					return -1;
				printf("SR_READY role=%d pid=%d warmup=%d iterations=%d\n",
				       i, pid, warmup, iterations);
			} else {
				if (strcmp(frame, "DONE status=0\n"))
					return -1;
				workers[i].done_ns = now_ns();
			}
			fds[i].fd = -1;
			pending--;
		}
	}
	return 0;
}

static int send_all(struct worker *workers, int count, const char *frame)
{
	size_t len = strlen(frame);
	for (int i = 0; i < count; i++)
		if (send(workers[i].socket, frame, len, MSG_NOSIGNAL) != (ssize_t)len)
			return -1;
	return 0;
}

static int run_case(char *names[], int count)
{
	struct worker workers[2] = {{.socket = -1}, {.socket = -1}};
	int rc = 1;
#ifdef ENABLE_MODELS
	static unsigned long long case_id;
	case_id++;
#endif
	for (int i = 0; i < count; i++) {
		workers[i].workload = names[i];
#ifdef ENABLE_MODELS
		workers[i].case_id = case_id;
#endif
		if (start_worker(&workers[i], i, "prepare", 0))
			return 1;
		int status = wait_child(workers[i].pid);
		workers[i].pid = 0;
		if (dump_log(&workers[i], i, "prepare") || status)
			return 1;
	}
	for (int i = 0; i < count; i++)
		if (start_worker(&workers[i], i, "measure", 1))
			goto cleanup;
	if (await(workers, count, 1))
		goto cleanup;
	unsigned long long start = now_ns();
	if (send_all(workers, count, "START\n") || await(workers, count, 0))
		goto cleanup;
	printf("SR_RELEASE_NS=%llu\n", start);
	for (int i = 0; i < count; i++)
		printf("SR_TIMING role=%d spawn_ns=%llu done_ns=%llu\n",
		       i, workers[i].spawn_ns, workers[i].done_ns);
	rc = send_all(workers, count, "CLEANUP\n") != 0;
cleanup:
	for (int i = 0; i < count; i++) {
		if (workers[i].socket >= 0)
			close(workers[i].socket);
		if (workers[i].pid <= 0)
			continue;
		if (rc) {
			kill(-workers[i].pid, SIGKILL);
			kill(workers[i].pid, SIGKILL);
		}
		int status = wait_child(workers[i].pid);
		printf("SR_WORKER_EXIT role=%d rc=%d\n", i, status);
		rc |= (dump_log(&workers[i], i, "measure") || status) != 0;
	}
	return rc;
}

static int valid(const char *name)
{
	if (strlen(name) > 12)
		return 0;
	for (const unsigned char *p = (const unsigned char *)name; *p; p++)
		if (!isalnum(*p) && *p != '-')
			return 0;
	return 1;
}

int main(void)
{
	char line[80];
	setbuf(stdout, NULL);
	setbuf(stdin, NULL);
	mkdir("/proc", 0755);
	mkdir("/sys", 0755);
	mkdir("/dev", 0755);
	if (mount("proc", "/proc", "proc", 0, NULL) || mount("sysfs", "/sys", "sysfs", 0, NULL) ||
	    mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) || load_gpu() ||
	    setup_root("/graphics", "/dev/vda") ||
	    (!access("/dev/vdb", F_OK) && setup_root("/trained", "/dev/vdb"))) {
		perror("single-Realm initialization");
		puts("SR_BOOT_FAILED");
		goto halt;
	}
	puts("SR_READY_FOR_CASES");
	while (fgets(line, sizeof(line), stdin)) {
		char *save, *op = strtok_r(line, " \r\n", &save);
		if (!op)
			continue;
		if (!strcmp(op, "halt"))
			break;
		char *names[] = {strtok_r(NULL, " \r\n", &save), strtok_r(NULL, " \r\n", &save)};
		if (strcmp(op, "run") || !names[0] || !valid(names[0]) ||
		    (names[1] && !valid(names[1])) || strtok_r(NULL, " \r\n", &save)) {
			puts("SR_CASE_EXIT=2");
			continue;
		}
		printf("SR_CASE_EXIT=%d\n", run_case(names, names[1] ? 2 : 1));
	}
	if (syscall(SYS_delete_module, "panthor", O_NONBLOCK))
		perror("panthor unload");
	else
		puts("SR_GPU_UNLOADED");
halt:
	reboot(RB_POWER_OFF);
	for (;;)
		pause();
}
