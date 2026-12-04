#!/usr/bin/env python3
"""Build a phase-sampled NCNN probe in a separate, verified rootfs."""

import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "build/gpu-comprehensive-20261114/trained-r1"
BASE = ROOT / "build/gpu-extended-comparison-20261124-r2/trained/manifest.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


INSTRUMENTATION = r'''
#include <array>
#include <atomic>
#include <climits>
#include <sys/resource.h>
#include <thread>

enum MemoryPhase {
    Load, Warmup, Execute, Output, Release, MemoryPhaseCount
};

class ModelMemory {
public:
    ModelMemory() : worker([this] {
        while (!stopping) {
            sample();
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
        }
    }) {}

    ~ModelMemory() {
        stopping = true;
        worker.join();
        static const char *names[] = {"load", "warmup", "execute", "output", "release"};
        for (size_t i = 0; i < phases.size(); ++i) {
            const auto &p = phases[i];
            if (p.count)
                std::printf("MODEL_MEMORY phase=%s samples=%u available_min_kib=%lu maxrss_kib=%ld\n",
                            names[i], p.count, p.available, p.rss);
        }
    }

    void enter(MemoryPhase next) {
        phase = next;
        sample();
    }

private:
    void sample() {
        std::lock_guard<std::mutex> guard(lock);
        const auto selected = phase.load();
        FILE *file = std::fopen("/proc/meminfo", "r");
        if (!file)
            return;
        char line[128];
        unsigned long available = 0;
        while (std::fgets(line, sizeof(line), file))
            if (std::sscanf(line, "MemAvailable: %lu kB", &available) == 1)
                break;
        std::fclose(file);
        struct rusage usage {};
        if (!available || getrusage(RUSAGE_SELF, &usage))
            return;
        auto &p = phases[selected];
        p.available = std::min(p.available, available);
        p.rss = std::max(p.rss, usage.ru_maxrss);
        ++p.count;
    }

    struct Sample {
        unsigned long available = ULONG_MAX;
        long rss = 0;
        unsigned count = 0;
    };
    std::array<Sample, MemoryPhaseCount> phases;
    std::mutex lock;
    std::atomic<MemoryPhase> phase {Load};
    std::atomic<bool> stopping {false};
    std::thread worker;
};
'''


def replace(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"Unexpected NCNN probe anchor {before!r}")
    return text.replace(before, after, 1)


def prepare(output, blob_block_mib=None):
    output.mkdir(exist_ok=False)
    manifest = json.loads(BASE.read_text())
    rootfs = Path(manifest["rootfs"])
    assert digest(rootfs) == manifest["rootfs_sha256"]
    build = json.loads((SOURCE / "build.json").read_text())
    original = SOURCE / "trained-threads.cpp"
    assert digest(original) == build["source_sha256"]
    text = replace(original.read_text(), "static int run(",
                   "#include <mutex>\n" + INSTRUMENTATION + "\nstatic int run(ModelMemory &memory, ")
    for before, after in (
        ("\tconst auto model_loaded = Clock::now();", "\tconst auto model_loaded = Clock::now();\n\tmemory.enter(Warmup);"),
        ('\t\t\tstd::puts("ML_TIMING_START");', '\t\t\tmemory.enter(Execute);\n\t\t\tstd::puts("ML_TIMING_START");'),
        ('\tstd::puts("ML_TIMING_END");', '\tstd::puts("ML_TIMING_END");\n\tmemory.enter(Output);'),
        ("\tconst int ret = run(argv[1],", "\tModelMemory memory;\n\tconst int ret = run(memory, argv[1],"),
        ("\tncnn::destroy_gpu_instance();", "\tmemory.enter(Release);\n\tncnn::destroy_gpu_instance();\n\tmemory.enter(Release);"),
    ):
        text = replace(text, before, after)
    if blob_block_mib is not None:
        text = replace(text, "std::vector<float> &values, double &milliseconds)",
                       "std::vector<float> &values, double &milliseconds,\n"
                       "\t\t ncnn::VkAllocator *blob = nullptr)")
        text = replace(text, "\tncnn::Extractor extractor = net.create_extractor();",
                       "\tncnn::Extractor extractor = net.create_extractor();\n"
                       "\tif (blob) {\n"
                       "\t\textractor.set_blob_vkallocator(blob);\n"
                       "\t\textractor.set_workspace_vkallocator(blob);\n"
                       "\t}")
        text = replace(text, "\tncnn::Net gpu;",
                       f"\tncnn::VkBlobAllocator blob(ncnn::get_gpu_device(0), {blob_block_mib}u * 1024 * 1024);\n"
                       "\tncnn::Net gpu;")
        text = replace(text, "infer(gpu, input, values, elapsed)",
                       "infer(gpu, input, values, elapsed, &blob)")
    modified = output / "trained-threads.cpp"
    modified.write_text(text)
    binary = output / "trained-model-check"
    command = [str(modified) if item == str(original) else
               str(binary) if item == str(SOURCE / binary.name) else item
               for item in build["command"]]
    command.append("-pthread")
    with (output / "build.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    image = output / "rootfs.ext4"
    subprocess.run(["cp", "--reflink=auto", "--sparse=always", str(rootfs), str(image)], check=True)
    restored = output / "roundtrip"
    target = "/root/ncnn/bin/trained-threads-check"
    with (output / "rootfs-edit.log").open("w") as log:
        for expression in (f"rm {target}", f"write {shlex.quote(str(binary))} {target}",
                           f"set_inode_field {target} mode 0100755"):
            subprocess.run(["debugfs", "-w", "-R", expression, str(image)],
                           stdout=log, stderr=subprocess.STDOUT, check=True)
        subprocess.run(["e2fsck", "-fy", "-E", "discard", str(image)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
        subprocess.run(["debugfs", "-R", f"dump {target} {shlex.quote(str(restored))}", str(image)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    assert digest(restored) == digest(binary)
    restored.unlink()
    label = "memory" if blob_block_mib is None else f"blob{blob_block_mib}"
    manifest.update(
        rootfs=str(image), rootfs_sha256=digest(image),
        source_rootfs=str(rootfs), source_rootfs_sha256=digest(rootfs),
        remote_rootfs=f"/root/gpu-comprehensive/rootfs-extended-model-{label}-20261124.ext4",
        probe_binary_sha256=digest(binary), probe_source_sha256=digest(modified),
        probe_compile_command=command, blob_block_mib=blob_block_mib,
    )
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--blob-block-mib", type=int, choices=(4, 8, 16),
                        help="Preferred NCNN Vulkan inference buffer block size")
    args = parser.parse_args()
    prepare(args.output.resolve(), args.blob_block_mib)
