#!/usr/bin/env python3
"""Build a separate ARM64 glmark2 probe with fixed-frame timing."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "GPU-SFTP/runtime/glmark2-null-noop-source.tar.gz"
LIBM = ROOT / "build/submit-transfer-fusion-20261023/sysroot/lib/aarch64-linux-gnu/libm.so.6"


def change(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError(f"Unexpected glmark2 source layout in {path}")
    path.write_text(text.replace(before, after))


def prepare(output, meson_modules):
    output.mkdir(exist_ok=False)
    source = output / "source"
    source.mkdir()
    subprocess.run(["tar", "-xzf", str(SOURCE), "-C", str(source)], check=True)
    change(source / "meson.build", "if host_machine.system() == 'windows'\n    if cpp.get_id()",
           "if host_machine.system() in ['windows', 'linux']\n    if cpp.get_id()")
    change(source / "meson.build", "m_dep = cpp.find_library('m', required : false)",
           f"m_dep = declare_dependency(link_args : ['{LIBM}'])")
    change(source / "src/main-loop.h", "    unsigned int benchmarks_run_;",
           "    unsigned int benchmarks_run_;\n"
           "    uint64_t frame_setup_us_ = 0, first_frame_us_ = 0;\n"
           "    size_t frame_sample_capacity_ = 0;\n"
           "    std::vector<uint64_t> frame_samples_;")
    loop = source / "src/main-loop.cpp"
    change(loop, "#include <string>", "#include <cstdio>\n#include <string>")
    change(loop, "            before_scene_setup();",
           "            frame_setup_us_ = Util::get_timestamp_us();\n"
           "            first_frame_us_ = 0;\n"
           "            frame_samples_.clear();\n"
           "            before_scene_setup();")
    change(loop, "            after_scene_setup();\n            log_scene_info();",
           "            after_scene_setup();\n"
           "            frame_sample_capacity_ = Util::fromString<unsigned>(scene_->options().at(\"nframes\").value);\n"
           "            if (frame_sample_capacity_ > 100000)\n"
           "                frame_sample_capacity_ = 0;\n"
           "            frame_samples_.reserve(frame_sample_capacity_);\n"
           "            log_scene_info();")
    change(loop, "    if (scene_ ->running() && !should_quit)\n        draw();",
           "    if (scene_->running() && !should_quit) {\n"
           "        if (frame_samples_.size() < frame_sample_capacity_) {\n"
           "            const auto start = Util::get_timestamp_us();\n"
           "            draw();\n"
           "            const auto end = Util::get_timestamp_us();\n"
           "            if (frame_samples_.empty())\n"
           "                first_frame_us_ = end - frame_setup_us_;\n"
           "            frame_samples_.push_back(end - start);\n"
           "        } else {\n"
           "            draw();\n"
           "        }\n"
           "    }")
    change(loop, "        log_scene_result();\n        scene_ = 0;",
           "        log_scene_result();\n"
           "        if (!frame_samples_.empty()) {\n"
           "            std::printf(\"GLMARK_FRAME_TIMES_US scene=%s first=%llu frames=%zu samples=\",\n"
           "                        scene_->name().c_str(), static_cast<unsigned long long>(first_frame_us_),\n"
           "                        frame_samples_.size());\n"
           "            for (size_t i = 0; i < frame_samples_.size(); ++i)\n"
           "                std::printf(\"%s%llu\", i ? \",\" : \"\",\n"
           "                            static_cast<unsigned long long>(frame_samples_[i]));\n"
           "            std::puts(\"\");\n"
           "        }\n"
           "        scene_ = 0;")
    cross = output / "aarch64.ini"
    cross.write_text("""[binaries]
c = 'aarch64-linux-gnu-gcc'
cpp = 'aarch64-linux-gnu-g++'
ar = 'aarch64-linux-gnu-ar'
strip = 'aarch64-linux-gnu-strip'
[built-in options]
c_args = ['-DHAVE_UNISTD_H']
[host_machine]
system = 'linux'
cpu_family = 'aarch64'
cpu = 'aarch64'
endian = 'little'
""")
    build_dir = output / "build"
    commands = [
        ["python3", "-m", "mesonbuild.mesonmain", "setup", str(build_dir), str(source),
         "--cross-file", str(cross), "-Dflavors=null-glesv2", "--buildtype=release"],
        ["ninja", "-C", str(build_dir), "-j", "4", "src/glmark2-es2-null"],
    ]
    with (output / "build.log").open("wb") as log:
        for command in commands:
            subprocess.run(command, env=dict(os.environ, PYTHONPATH=str(meson_modules)), check=True,
                           stdout=log, stderr=subprocess.STDOUT)
    binary = build_dir / "src/glmark2-es2-null"
    version_info = subprocess.check_output(["aarch64-linux-gnu-readelf", "--version-info", binary], text=True)
    if any(version in version_info for version in ("GLIBC_2.42", "GLIBC_2.43")):
        raise ValueError("glibc requirements exceed the frozen Guest userspace")
    manifest = {
        "source_archive": str(SOURCE),
        "archive_sha256": hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        "binary": str(binary), "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "libm_sha256": hashlib.sha256(LIBM.read_bytes()).hexdigest(),
        "commands": commands,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--meson-modules", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.output.resolve(), args.meson_modules.resolve())
