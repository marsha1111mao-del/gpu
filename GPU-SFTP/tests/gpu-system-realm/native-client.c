// SPDX-License-Identifier: GPL-2.0-only
// Run inside the existing initialized workload Guest userspace. Console
// commands are consumed independently of the persistent model process.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <limits.h>
#include <poll.h>
#include <sched.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/mount.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

static char sysfs[PATH_MAX];
static void fatal(const char *message)
{
 printf("NATIVE_CLIENT_FATAL %s errno=%d\n",message,errno);
 // Parent recovery destroys the Realm. Exiting here would tear down objects
 // while its MMIO is parked or uncertain; never fabricate successful cleanup.
 for (;;) pause();
}
static unsigned int number(const char *text, unsigned int limit)
{
 char *end;errno=0;unsigned long value=strtoul(text,&end,10);
 if (errno || !*text || *end || value > limit) fatal("numeric argument");
 return value;
}
static void load_module(const char *path)
{
 int fd=open(path,O_RDONLY|O_CLOEXEC);
 if (fd < 0 || syscall(SYS_finit_module,fd,"native_handoff=1",0)) fatal("module load");
 close(fd);
 glob_t matches={0};
 if (glob("/sys/bus/platform/devices/*.gpu/native_handoff",0,NULL,&matches) || matches.gl_pathc!=1) fatal("native sysfs identity");
 if (snprintf(sysfs,sizeof(sysfs),"%s",matches.gl_pathv[0]) >= (int)sizeof(sysfs)) fatal("sysfs path");
 globfree(&matches);
}

static void workload_root(const char *binary)
{
 // Keep module control in the initrd. Only the model child enters the
 // immutable recorded workload root, with this trial's binary bind-mounted
 // from the initrd into its private tmpfs. No duplicate rootfs is required.
 if (unshare(CLONE_NEWNS) || mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL)) fatal("worker mount namespace");
 mkdir("/work",0755);
 if (mount("/dev/vda","/work","ext4",MS_RDONLY,NULL) ||
     mount("/dev","/work/dev",NULL,MS_BIND|MS_REC,NULL) ||
     mount("/proc","/work/proc",NULL,MS_BIND,NULL) ||
     mount("/sys","/work/sys",NULL,MS_BIND,NULL) ||
     mount("tmpfs","/work/tmp","tmpfs",0,"size=256m")) fatal("worker mounts");
 int fd=open("/work/tmp/native-trained-model-check",O_WRONLY|O_CREAT|O_EXCL,0700);
 if (fd < 0) fatal("worker bind target");
 close(fd);
 if (mount(binary,"/work/tmp/native-trained-model-check",NULL,MS_BIND,NULL) ||
     chroot("/work") || chdir("/")) fatal("worker root");
 if (setenv("LD_LIBRARY_PATH","/root/ncnn/libs",1) ||
     setenv("NCNN_VULKAN_DRIVER","/root/ncnn/libs/libvulkan_panfrost.so",1) ||
     setenv("MESA_SHADER_CACHE_DISABLE","true",1) ||
     setenv("XDG_RUNTIME_DIR","/tmp/runtime-root",1)) fatal("worker environment");
 if (mkdir("/tmp/runtime-root",0700) && errno!=EEXIST) fatal("worker runtime directory");
}
static void state(unsigned int expected_phase,unsigned int expected_epoch,const char *event)
{
 char data[1024];unsigned int phase,epoch,faulted;
 FILE *file=fopen(sysfs,"r");
 if (!file || !fgets(data,sizeof(data),file)) fatal("read native state");
 if (fclose(file)) fatal("close native state");
 if (sscanf(data,"phase=%u epoch=%u faulted=%u",&phase,&epoch,&faulted)!=3 ||
     phase!=expected_phase || epoch!=expected_epoch || faulted) fatal("native state mismatch");
 printf("NATIVE_CLIENT_%s %s",event,data);
}
static void transition(const char *command,unsigned int epoch,unsigned int phase,const char *event)
{
 int fd=open(sysfs,O_WRONLY|O_CLOEXEC);char frame[64];
 int length=snprintf(frame,sizeof(frame),"%s %u\n",command,epoch);
 if (fd<0 || write(fd,frame,length)!=length) fatal("native transition");
 if (close(fd)) fatal("close native transition");
 state(phase,epoch,event);
}
static void send_command(int fd,const char *command)
{
 const size_t length=strlen(command);
 ssize_t sent;
 do {sent=send(fd,command,length,MSG_NOSIGNAL);} while(sent<0 && errno==EINTR);
 if (sent!=(ssize_t)length) fatal("worker command");
}
int main(int argc,char **argv)
{
 if (argc!=7) return 2;
 setvbuf(stdin,NULL,_IONBF,0);setvbuf(stdout,NULL,_IOLBF,0);
 const unsigned int warmup=number(argv[5],100),iterations=number(argv[6],1000);
 if (!iterations) fatal("zero iterations");
 pid_t worker=-1;int control=-1;unsigned int epoch=0;
 bool active=false,warmed=false,started=false,done=false,cleanup=false,exited=false;
 puts("NATIVE_CLIENT_BOOT_READY 1");
 for (;;) {
  struct pollfd inputs[]={{.fd=STDIN_FILENO,.events=POLLIN},{.fd=control,.events=POLLIN}};
  int ready=poll(inputs,2,100);
  if (ready<0) {if(errno==EINTR)continue;fatal("poll");}
  if (worker>0 && !exited) {
   int status;pid_t reaped=waitpid(worker,&status,WNOHANG);
   if (reaped<0) fatal("worker wait");
   if (reaped==worker) {
    if (!cleanup || !WIFEXITED(status) || WEXITSTATUS(status)) fatal("worker failed");
    printf("NATIVE_CLIENT_EXIT pid=%ld status=0\n",(long)worker);
    exited=true;close(control);control=-1;inputs[1].revents=0;
   }
  }
  if (inputs[1].revents & POLLIN) {
   char data[160];struct iovec iov={data,sizeof(data)-1};struct msghdr message={0};
   message.msg_iov=&iov;message.msg_iovlen=1;
   ssize_t length;
   do {length=recvmsg(control,&message,0);} while(length<0 && errno==EINTR);
   if (!length && cleanup) {
    close(control);control=-1;
    continue; /* EOF can precede waitpid observing the successful exit. */
   }
   if (length<=0 || (message.msg_flags & MSG_TRUNC)) fatal("worker frame");
   data[length]=0;
   long pid;unsigned int reported_warm,reported_iterations;char extra;
   if (!warmed && sscanf(data,"READY pid=%ld warmup=%u iterations=%u %c",&pid,&reported_warm,&reported_iterations,&extra)==3) {
    if (pid!=(long)worker || reported_warm!=warmup || reported_iterations!=iterations) fatal("worker identity");
    warmed=true;printf("NATIVE_CLIENT_WARMED epoch=%u pid=%ld warmup=%u iterations=%u\n",epoch,pid,warmup,iterations);
   } else if (warmed && started && !done && !strcmp(data,"DONE status=0\n")) {
    done=true;printf("NATIVE_CLIENT_DONE epoch=%u pid=%ld status=0\n",epoch,(long)worker);
   } else fatal("worker protocol");
  }
  if ((inputs[1].revents & (POLLERR|POLLHUP|POLLNVAL)) && !cleanup) fatal("worker disconnected");
  if (inputs[0].revents & (POLLERR|POLLNVAL)) fatal("console poll");
  if (!(inputs[0].revents & (POLLIN|POLLHUP))) continue;
  char line[128],command[24],extra;unsigned int requested=0;
  if (!fgets(line,sizeof(line),stdin) || !strchr(line,'\n')) fatal("console frame");
  int fields=sscanf(line,"%23s %u %c",command,&requested,&extra);
  if (fields==2 && requested && !strcmp(command,"initialize") && worker<0) {
   epoch=requested;load_module(argv[1]);state(0,epoch,"INITIALIZED");active=true;
   int sockets[2];
   if (socketpair(AF_UNIX,SOCK_SEQPACKET,0,sockets)) fatal("worker socketpair");
   worker=fork();
   if (worker<0) fatal("worker fork");
   if (!worker) {
    close(sockets[0]);char fd[32];snprintf(fd,sizeof(fd),"%d",sockets[1]);
    if (setenv("GPU_NATIVE_CONTROL_FD",fd,1)) _exit(126);
    int null=open("/dev/null",O_RDONLY);
    if (null<0 || dup2(null,STDIN_FILENO)<0) _exit(126);
    if (null!=STDIN_FILENO) close(null);
    workload_root(argv[2]);
    execv("/tmp/native-trained-model-check",&argv[2]);_exit(127);
   }
   close(sockets[1]);control=sockets[0];
  } else if (fields==2 && requested==epoch && active && warmed && (!cleanup || exited) && !strcmp(command,"suspend")) {
   transition("suspend",epoch,2,"SUSPENDED");active=false;
  } else if (fields==2 && requested>epoch && !active && warmed && (!cleanup || exited) && !strcmp(command,"resume")) {
   transition("resume",requested,0,"RESUMED");epoch=requested;active=true;
  } else if (fields==1 && !strcmp(command,"begin") && warmed && !started) {
   send_command(control,"START\n");started=true;
   printf("NATIVE_CLIENT_STARTED pid=%ld\n",(long)worker);
  } else if (fields==1 && !strcmp(command,"cleanup") && done && active && !cleanup) {
   send_command(control,"CLEANUP\n");cleanup=true;
  } else fatal("invalid transition");
 }
}
