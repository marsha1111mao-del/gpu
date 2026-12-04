#!/usr/bin/env python3
"""Build the matched GLES phase probe and inject it into an isolated rootfs."""

import argparse
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "build/gpu-comprehensive-20261114"
HEADERS = ROOT / "build/ml-completion-20261022/ml-headers/extracted/usr/include"
KHR_HEADERS = ROOT / "build/glmark-optimization/glmark-source/src/glad/include"
SYSROOT = ROOT / "build/submit-transfer-fusion-20261023/sysroot"


def sha(path):
    with path.open("rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"unexpected probe layout: {before}")
    return source.replace(before, after, 1)


def build(output, fence=False):
    output.mkdir(exist_ok=False)
    original = BASE / "parameter-bench.c"
    source = original.read_text()
    changes = [
        ("uint64_t execute,readback,validate;", "uint64_t execute,readback,validate,submit;"),
        ("glFinish();uint64_t execute_ns=now_ns()-start,",
         "uint64_t submit_ns=now_ns()-start;\n  glFinish();uint64_t execute_ns=now_ns()-start,"),
        ("{execute_ns,readback_ns,validate_ns}", "{execute_ns,readback_ns,validate_ns,submit_ns}"),
        (' puts("]}");', r''' printf("],\"submit_finish_ns\":[");
 for (unsigned i=0;i<loops;i++) {
  printf("%s[%llu,%llu]", i?",":"",
         (unsigned long long)samples[i].submit,
         (unsigned long long)(samples[i].execute - samples[i].submit));
 }
 puts("]}");'''),
    ]
    if fence:
        changes += [
            ("#include <time.h>", "#include <time.h>\n#include <sys/resource.h>"),
            ("static unsigned bounded(", """static void memory_mark(const char *phase)
{
 FILE *file=fopen("/proc/meminfo","r");
 char key[64],line[128];
 unsigned long available=0,anon=0,shmem=0,cma_free=0,value;
 struct rusage usage={0};
 if(file) {
  while(fgets(line,sizeof(line),file)) {
   if(sscanf(line,"%63[^:]: %lu",key,&value)!=2)continue;
   if(!strcmp(key,"MemAvailable"))available=value;
   else if(!strcmp(key,"AnonPages"))anon=value;
   else if(!strcmp(key,"Shmem"))shmem=value;
   else if(!strcmp(key,"CmaFree"))cma_free=value;
  }
  fclose(file);
 }
 getrusage(RUSAGE_SELF,&usage);
 printf("EXPERIMENT_GUEST_MEMORY phase=%s time_ns=%llu available_kib=%lu anon_kib=%lu shmem_kib=%lu cma_free_kib=%lu maxrss_kib=%ld\\n",
        phase,(unsigned long long)now_ns(),available,anon,shmem,cma_free,usage.ru_maxrss);
}
static unsigned bounded("""),
            (" uint64_t total_start=now_ns(),cpu_start=total_start;",
             " memory_mark(\"before_alloc\");\n uint64_t total_start=now_ns(),cpu_start=total_start;"),
            ("GLuint targets[16],fbos[16];", "GLuint targets[16],fbos[16];GLsync fences[16];"),
            (" double max_error=0;", " memory_mark(\"resources_ready\");\n double max_error=0;"),
            ('   puts("ML_TIMING_START");', '   memory_mark("after_warmup");\n   puts("ML_TIMING_START");'),
            ("glDrawArrays(GL_TRIANGLES,0,3);}",
             "glDrawArrays(GL_TRIANGLES,0,3);"
             " fences[slot]=glFenceSync(GL_SYNC_GPU_COMMANDS_COMPLETE,0);REQUIRE(fences[slot]);}"),
            ("uint64_t submit_ns=now_ns()-start;\n  glFinish();",
             "glFlush();\n  uint64_t submit_ns=now_ns()-start;\n"
             "  for(unsigned slot=0;slot<batch;slot++) {\n"
             "   GLenum state=glClientWaitSync(fences[slot],0,3000000000ULL);\n"
             "   REQUIRE(state==GL_ALREADY_SIGNALED||state==GL_CONDITION_SATISFIED);\n"
             "   glDeleteSync(fences[slot]);\n"
             "  }"),
            ('puts("ML_TIMING_END");uint64_t cleanup_start',
             'puts("ML_TIMING_END");memory_mark("before_cleanup");uint64_t cleanup_start'),
            (" double times[1000],", " memory_mark(\"after_gpu_cleanup\");\n double times[1000],"),
            (' puts("]}");', ' printf("],\\"completion_api\\":\\"GLES3_FENCE\\",'
             '\\"output_bytes\\":%llu}\\n",(unsigned long long)count*16*batch);'),
        ]
    for before, after in changes:
        source = replace(source, before, after)
    control = source
    for before, after in reversed(changes):
        control = replace(control, after, before)
    if control != original.read_text():
        raise ValueError("phase probe changed the original workload")

    program = output / "parameter-bench.c"
    binary = output / "parameter-bench"
    program.write_text(source)
    link_root = output / "link-sysroot"
    subprocess.run(["cp", "-al", str(SYSROOT), str(link_root)], check=True)
    loader = link_root / "lib/ld-linux-aarch64.so.1"
    if not loader.exists() and not loader.is_symlink():
        loader.symlink_to("aarch64-linux-gnu/ld-linux-aarch64.so.1")
    libraries = link_root / "usr/lib/aarch64-linux-gnu"
    command = ["aarch64-linux-gnu-gcc", f"--sysroot={link_root}", "-std=gnu11", "-O2", "-Wall", "-Wextra",
               "-isystem", str(HEADERS), "-isystem", str(KHR_HEADERS), str(program), "-L" + str(libraries),
               "-Wl,-rpath-link," + str(libraries), "-lEGL", "-lGLESv2", "-lgbm",
               "-l:libm.so.6", "-o", str(binary)]
    subprocess.run(command, check=True)
    subprocess.run(["aarch64-linux-gnu-readelf", "-h", str(binary)], check=True,
                   stdout=subprocess.DEVNULL)

    base = json.loads((BASE / "runtime-r2/manifest.json").read_text())
    original_rootfs = Path(base["rootfs"])
    if sha(original_rootfs) != base["rootfs_sha256"]:
        raise ValueError("historical input rootfs hash has changed")
    rootfs = output / "rootfs.ext4"
    subprocess.run(["cp", "--reflink=auto", "--sparse=always", original_rootfs, rootfs], check=True)
    remote_binary = "/root/parameter-bench"
    extracted = output / "parameter-bench.roundtrip"
    with (output / "rootfs-edit.log").open("w") as log:
        for action in (f"rm {remote_binary}", f"write {shlex.quote(str(binary))} {remote_binary}",
                       f"set_inode_field {remote_binary} mode 0100755",
                       f"dump {remote_binary} {shlex.quote(str(extracted))}"):
            subprocess.run(["debugfs", "-w", "-R", action, rootfs], check=True,
                           stdout=log, stderr=subprocess.STDOUT)
    if sha(binary) != sha(extracted):
        raise ValueError("probe bytes inside rootfs differ")
    extracted.unlink()
    subprocess.run(["e2fsck", "-f", "-y", "-E", "discard", str(rootfs)], check=True)
    subprocess.run(["debugfs", "-R", f"dump {remote_binary} {shlex.quote(str(extracted))}", rootfs],
                   check=True, stdout=subprocess.DEVNULL)
    if sha(binary) != sha(extracted):
        raise ValueError("filesystem reclamation changed the embedded probe")
    extracted.unlink()
    shutil.copy2(BASE / "runtime-r2/profiles.json", output)
    base.update(
        status="PREPARED_NOT_RUN", rootfs=str(rootfs), source_rootfs=base["rootfs"],
        source_rootfs_sha256=base["rootfs_sha256"], rootfs_sha256=sha(rootfs),
        remote_rootfs=("/root/gpu-comprehensive/rootfs-extended-fence-20261124.ext4" if fence
                       else "/root/gpu-comprehensive/rootfs-param-phases-20261119.ext4"),
        probe_sha256=sha(binary), probe_source_sha256=sha(program), compile_command=command,
        timing_note=("Guest submission and glClientWaitSync wall time; no independent GPU timestamp." if fence
                     else "Guest API submission and glFinish wall time; no independent GPU timestamp."),
    )
    (output / "manifest.json").write_text(json.dumps(base, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fence", action="store_true")
    args = parser.parse_args()
    build(args.output.resolve(), fence=args.fence)
