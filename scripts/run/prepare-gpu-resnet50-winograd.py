#!/usr/bin/env python3
"""Build the fixed FP32 224x224 ResNet50 experiment for Mali-G610/PanVK."""

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess

from importlib import import_module

digest = import_module("prepare-gpu-model-memory").digest

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / "build/gpu-normalization-20261114/research"
SOURCE = RESEARCH / "ncnn-trained-source"
FLAGS = RESEARCH / "ncnn-trained-arm64/src/CMakeFiles/ncnn.dir/flags.make"
PATCH = ROOT / "GPU-SFTP/tests/ncnn-bench/resnet50-fixed-winograd.patch"
PNNX = RESEARCH / "resnet50-converted/resnet50_v1_12.pnnx.param"
SOURCES = {
    "src/net.cpp": "066e644a2fbb834843a5936a7c455601fc5f733c45c915d93a2868f090e2b993",
    "src/layer/vulkan/convolution_vulkan.cpp": "5d5a5145a1cbd887f3fc8bab3c764c5846be3d2e031bcd4ef83120a84b8a6cd7",
}


def verify(path, expected):
    if digest(path) != expected:
        raise ValueError(f"Unexpected SHA-256 for {path}")


def convolution_shapes():
    verify(PNNX, "5466701471c1a560e4bf165c486610d0149b76ca46d80766f0c8481bd02c6b0b")
    for line in PNNX.read_text().splitlines():
        if line.startswith("nn.Conv2d "):
            input_dims, output_dims = re.findall(r"#\d+=\(1,(\d+),(\d+),(\d+)\)f32", line)
            channels, height, width = map(int, input_dims)
            vectors = {key: (int(a), int(b)) for key, a, b in
                       re.findall(r"([a-z_]+)=\((\d+),(\d+)\)", line)}
            pad_h, pad_w = vectors["padding"]
            yield (channels, int(output_dims[0]), vectors["kernel_size"], vectors["stride"],
                   vectors["dilation"], height + 2 * pad_h, width + 2 * pad_w)


def specialize_parameters(original, output):
    verify(original, "6facdd35e4ec0a63bd60fdeae284fef32aca45f5a4b7adb7cf7894183b07c18f")
    lines = original.read_text().splitlines()
    convolutions = [i for i, line in enumerate(lines) if line.startswith("Convolution ")]
    omitted = []
    for index, shape in zip(convolutions, convolution_shapes(), strict=True):
        channels, outputs, kernel, stride, dilation, height, width = shape
        line = lines[index]
        fields = {int(k): int(v) for k, v in re.findall(r"(?<!\S)(\d+)=(-?\d+)(?!\S)", line)}
        signature = (fields[0], (fields.get(11, fields[1]), fields[1]),
                     (fields.get(13, fields.get(3, 1)), fields.get(3, 1)),
                     (fields.get(12, fields.get(2, 1)), fields.get(2, 1)), fields[6])
        expected = (outputs, kernel, stride, dilation, channels * outputs * kernel[0] * kernel[1])
        if signature != expected or 31 in fields:
            raise ValueError(f"Unexpected convolution signature: {line}")
        if (kernel, stride, dilation) == ((3, 3), (1, 1), (1, 1)) and min(channels, outputs) >= 16:
            # PanVK reports an integrated device. This is NCNN's FP32 size rule for it.
            use23 = height <= 12 and width <= 12
            lines[index] += f" 31={1 << (25 if use23 else 24)}"
            omitted.append({"layer": line.split()[1], "padded_shape": [height, width],
                            "kept": "23" if use23 else "43",
                            "removed_weight_bytes": 4 * channels * outputs * (36 if use23 else 16)})
    if len(convolutions) != 53 or len(omitted) != 16:
        raise ValueError("Unexpected ResNet50 convolution counts")
    output.write_text("\n".join(lines) + "\n")
    return omitted


def build_probe(output, manifest):
    for name, expected in SOURCES.items():
        verify(SOURCE / name, expected)
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / name, target)
    subprocess.run(["patch", "--batch", "--forward", "-p1", "-i", str(PATCH)],
                   cwd=output, check=True)

    probe_command = manifest["probe_compile_command"]
    old_archive, = (Path(arg) for arg in probe_command if arg.endswith("/libncnn.a"))
    original_probe, = (Path(arg) for arg in probe_command if arg.endswith("/trained-threads.cpp"))
    verify(original_probe, manifest["probe_source_sha256"])
    verify(old_archive, "bb095b19e62d318e49854a50230de6d1d10c4fad9090cf12108669d08ece2c88")
    flag_text = FLAGS.read_text()
    flags = [arg for name in ("CXX_DEFINES", "CXX_INCLUDES", "CXX_FLAGS")
             for arg in shlex.split(re.search(fr"(?m)^{name} = (.*)$", flag_text)[1])]
    commands = []
    objects = []
    for name in SOURCES:
        obj = output / (Path(name).name + ".o")
        command = [probe_command[0], *flags, "-I" + str(SOURCE / "src/layer/vulkan"),
                   "-c", str(output / name), "-o", str(obj)]
        subprocess.run(command, check=True)
        commands.append(command)
        objects.append(obj)
    archive = output / "libncnn.a"
    shutil.copyfile(old_archive, archive)
    subprocess.run(["aarch64-linux-gnu-ar", "r", str(archive), *objects], check=True)
    binary = output / "trained-model-check"
    command = [str(archive) if item == str(old_archive) else
               str(binary) if Path(item).name == binary.name else item for item in probe_command]
    subprocess.run(command, check=True)
    manifest.update(probe_binary_sha256=digest(binary), probe_compile_command=command,
                    ncnn_library_sha256=digest(archive), ncnn_object_commands=commands,
                    original_ncnn_library_sha256=digest(old_archive),
                    ncnn_patch_sha256=digest(PATCH), pnnx_param_sha256=digest(PNNX))
    return binary


def prepare(output, manifest_path):
    manifest = json.loads(manifest_path.read_text())
    rootfs = Path(manifest["rootfs"])
    verify(rootfs, manifest["rootfs_sha256"])
    output.mkdir()
    binary = build_probe(output, manifest)

    def debugfs(image, operation, write=False):
        command = ["debugfs", "-w"] if write else ["debugfs"]
        subprocess.run([*command, "-R", operation, str(image)], cwd=output, check=True)

    model_path = "/root/ncnn/models/resnet50-trained.param"
    original = output / "original.param"
    fixed = output / "fixed.param"
    debugfs(rootfs.resolve(), f"dump {model_path} {original.name}")
    omitted = specialize_parameters(original, fixed)
    image = output / "rootfs.ext4"
    subprocess.run(["cp", "--reflink=auto", "--sparse=always", rootfs, image], check=True)
    readback = output / "readback"
    for target, source in ((model_path, fixed), ("/root/ncnn/bin/trained-threads-check", binary)):
        for command in (f"rm {target}", f"write {source.name} {target}",
                        f"set_inode_field {target} mode 0100755"):
            debugfs(image, command, write=True)
        debugfs(image, f"dump {target} {readback.name}")
        verify(readback, digest(source))
        readback.unlink()
    subprocess.run(["e2fsck", "-fy", "-E", "discard", image], check=True)
    manifest.update(rootfs=str(image), rootfs_sha256=digest(image), source_rootfs=str(rootfs),
                    source_rootfs_sha256=manifest["rootfs_sha256"],
                    remote_rootfs=f"/root/gpu-comprehensive/rootfs-extended-model-winograd-{digest(binary)[:12]}.ext4",
                    fixed_param_sha256=digest(fixed), omitted_winograd_weights=omitted)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new build output directory")
    parser.add_argument("--base-manifest", type=Path, default=ROOT / "build/gpu-extended-model-memory-20261124/manifest.json")
    args = parser.parse_args()
    prepare(args.output.resolve(), args.base_manifest)
