// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/timerfd.h>
#include <time.h>
#include <unistd.h>

enum { MAX_CLIENTS = 4 };
enum phase { IDLE, ACQUIRING, RESTORING, RUNNING, STOPPING };
static uint64_t now_ns(void)
{
 struct timespec ts;
 if (clock_gettime(CLOCK_MONOTONIC, &ts)) exit(2);
 return (uint64_t)ts.tv_sec * 1000000000ULL + ts.tv_nsec;
}
static void fatal(const char *message)
{
 printf("NATIVE_SYSTEM_FATAL %s\n", message);
 for (;;) pause();
}
static void arm(int timer, unsigned int ms)
{
 struct itimerspec value = {0};
 value.it_value.tv_sec = ms / 1000;
 value.it_value.tv_nsec = (ms % 1000) * 1000000UL;
 if (timerfd_settime(timer, 0, &value, NULL)) fatal("timer arm");
}
int main(void)
{
 unsigned int quantum = 0, k = 0, r = 0, clients = 0;
 unsigned int queue[MAX_CLIENTS], queued = 0, owner = MAX_CLIENTS, enrolled = 0;
 bool seen[MAX_CLIENTS] = {0}, done[MAX_CLIENTS] = {0}, started = false, finished = false;
 uint64_t generation = 0, began = 0;
 enum phase phase = IDLE;
 char line[160], command[24], extra;
 int timer = timerfd_create(CLOCK_MONOTONIC, TFD_CLOEXEC | TFD_NONBLOCK);
 struct pollfd inputs[] = {{.fd = STDIN_FILENO, .events = POLLIN},
                           {.fd = timer, .events = POLLIN}};
 setvbuf(stdin, NULL, _IONBF, 0);
 setvbuf(stdout, NULL, _IOLBF, 0);
 if (timer < 0) fatal("timer create");
 puts("NATIVE_SYSTEM_READY 1");
 for (;;) {
  int ret = poll(inputs, 2, -1);
  if (ret < 0) {if (errno == EINTR) continue;fatal("poll");}
  if (inputs[1].revents & POLLIN) {
   uint64_t expirations;
   ssize_t count = read(timer, &expirations, sizeof(expirations));
   if (count == sizeof(expirations) && phase == RUNNING && !queued) {
    /* A completed peer cannot benefit from a handoff. Keep serving the
     * remaining owner; do not charge a reset/context restore to itself.
     */
    arm(timer, 0);
   } else if (count == sizeof(expirations) && phase == RUNNING) {
    const uint64_t held = now_ns() - began;
    phase = STOPPING;
    arm(timer, 0);
    printf("NATIVE_SYSTEM_EXPIRE %u %llu held_ns=%llu overrun_ns=%llu\n", owner,
     (unsigned long long)generation, (unsigned long long)held,
     (unsigned long long)(held > quantum * 1000000ULL ? held - quantum * 1000000ULL : 0));
    printf("NATIVE_SYSTEM_STOP %u %llu\n", owner, (unsigned long long)generation);
   } else if (count < 0 && errno != EAGAIN) fatal("timer read");
  }
  if (inputs[0].revents & (POLLERR | POLLNVAL)) fatal("console poll");
  if (!(inputs[0].revents & (POLLIN | POLLHUP))) continue;
  if (!fgets(line, sizeof(line), stdin)) fatal("console closed");
  if (!strchr(line, '\n')) fatal("truncated frame");
  unsigned int client = 0, value = 0;
  unsigned long long transaction = 0;
  if (!clients) {
   if (sscanf(line, "config %u %u %u %u %c", &quantum, &k, &r, &clients, &extra) != 4 ||
       !quantum || quantum > 1000 || !k || k > 255 || !r || r > 255 ||
       clients < 1 || clients > MAX_CLIENTS) fatal("config");
   printf("NATIVE_SYSTEM_CONFIG %u %u %u %u\n", quantum, k, r, clients);
   continue;
  }
  if (!strcmp(line, "start\n")) {
   if (started || finished || enrolled != clients || phase != IDLE) fatal("start barrier");
   started = true;
   puts("NATIVE_SYSTEM_STARTED");
  } else {
   const int fields = sscanf(line, "%23s %u %llu %u %c", command, &client, &transaction, &value, &extra);
   if (fields < 2 || client >= clients) fatal("frame");
   if (!strcmp(command, "enqueue") && fields == 2) {
    if (started || seen[client]) fatal("duplicate enqueue");
    seen[client] = true;enrolled++;queue[queued++] = client;
    printf("NATIVE_SYSTEM_ENQUEUED %u\n", client);
   } else if (!strcmp(command, "done") && fields == 3) {
    if (!started || !seen[client] || done[client] || transaction) fatal("done/status");
    done[client] = true;
    for (unsigned int i = 0; i < queued; i++) {
     if (queue[i] != client) continue;
     memmove(&queue[i], &queue[i+1], (queued-i-1)*sizeof(queue[0]));queued--;break;
    }
    printf("NATIVE_SYSTEM_DONE %u\n", client);
    if (owner == client && phase == RUNNING) {
     phase = STOPPING;arm(timer, 0);
     printf("NATIVE_SYSTEM_STOP %u %llu\n", owner, (unsigned long long)generation);
    }
   } else if (client != owner || transaction != generation) {
    fatal("owner/generation");
   } else if (!strcmp(command, "acquired") && fields == 4 && phase == ACQUIRING && value) {
    phase = RESTORING;
    printf("NATIVE_SYSTEM_RESTORE %u %llu %u\n", owner,(unsigned long long)generation,value);
   } else if (!strcmp(command, "ready") && fields == 3 && phase == RESTORING) {
    began = now_ns();phase = RUNNING;
    printf("NATIVE_SYSTEM_RUNNING %u %llu\n", owner, (unsigned long long)generation);
    if (done[owner]) {
     phase = STOPPING;
     printf("NATIVE_SYSTEM_STOP %u %llu\n",owner,(unsigned long long)generation);
    } else arm(timer, quantum);
   } else if (!strcmp(command, "parked") && fields == 3 && phase == STOPPING) {
    printf("NATIVE_SYSTEM_PARKED %u %llu held_and_stop_ns=%llu\n", owner,
     (unsigned long long)generation, (unsigned long long)(now_ns()-began));
    if (!done[owner]) {
     if (queued == MAX_CLIENTS) fatal("queue overflow");
     queue[queued++] = owner;
    }
    owner = MAX_CLIENTS;phase = IDLE;
   } else fatal("transition");
  }
  if (started && phase == IDLE) {
   if (!queued) {
    for (unsigned int i = 0; i < clients; i++) if (!done[i]) fatal("lost runnable");
    puts("NATIVE_SYSTEM_COMPLETE");started = false;finished = true;
   } else {
    owner = queue[0];memmove(queue,queue+1,(queued-1)*sizeof(queue[0]));queued--;
    if (generation == UINT64_MAX) fatal("generation exhausted");
    generation++;phase = ACQUIRING;
    printf("NATIVE_SYSTEM_ACQUIRE %u %llu\n", owner,(unsigned long long)generation);
   }
  }
 }
}
