#!/usr/bin/env python3
"""Combine frozen model and graphics workloads in one isolated rootfs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
TRAINED = BUILD / "gpu-wc-handoff-20261119/adapters/trained/manifest.json"
GRAPHICS = BUILD / "gpu-comprehensive-20261114/graphics-r2/manifest.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_path(manifest, key, sha_key):
    path = Path(manifest[key])
    if digest(path) != manifest[sha_key]:
        raise ValueError(f"Hash mismatch for {path}")
    return path


def prepare(output, probe_manifest):
    model = json.loads(TRAINED.read_text())
    graphics = json.loads(GRAPHICS.read_text())
    probe = json.loads(probe_manifest.read_text())
    base = checked_path(model, "rootfs", "rootfs_sha256")
    render = checked_path(graphics, "rootfs", "rootfs_sha256")
    binary = checked_path(probe, "binary", "binary_sha256")
    output.mkdir(exist_ok=False)
    image = output / "rootfs.ext4"
    subprocess.run(["cp", "--reflink=auto", "--sparse=always", str(base), str(image)], check=True)
    contents = {}
    with tempfile.TemporaryDirectory(dir=output) as scratch, (output / "rootfs-edit.log").open("wb") as log:
        scratch = Path(scratch)
        subprocess.run(["debugfs", "-R", f'rdump /root/glmark2 "{scratch}"', str(render)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
        glmark = scratch / "glmark2"
        original = glmark / "bin/glmark2-es2-null-noop"
        if digest(original) != graphics["glmark_program_sha256"]:
            raise ValueError("Frozen graphics program hash mismatch")
        frame_probe = glmark / "bin/glmark2-frame-timing"
        shutil.copyfile(binary, frame_probe)
        frame_probe.chmod(0o755)
        commands = ['mkdir /root/glmark2']
        for directory, subdirs, names in os.walk(glmark):
            relative = Path(directory).relative_to(glmark)
            for name in sorted(subdirs):
                commands.append(f'mkdir "/root/glmark2/{relative / name}"')
            for name in sorted(names):
                path = Path(directory) / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"Unexpected graphics asset {path}")
                guest = f"/root/glmark2/{relative / name}"
                commands.append(f'write "{path}" "{guest}"')
                mode = path.stat().st_mode & 0o777
                commands.append(f'set_inode_field "{guest}" mode 0100{mode:03o}')
                contents[str(relative / name)] = digest(path)
        script = scratch / "debugfs.commands"
        script.write_text("\n".join(commands) + "\n")
        subprocess.run(["debugfs", "-w", "-f", str(script), str(image)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
        recovered = scratch / "roundtrip"
        recovered.mkdir()
        subprocess.run(["debugfs", "-R", f'rdump /root/glmark2 "{recovered}"', str(image)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
        actual = {
            str(path.relative_to(recovered / "glmark2")): digest(path)
            for path in (recovered / "glmark2").rglob("*") if path.is_file()
        }
        if actual != contents:
            raise ValueError("Rebuilt graphics tree does not match verified inputs")
        subprocess.run(["e2fsck", "-fy", "-E", "discard", str(image)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
        subprocess.run(["e2fsck", "-fn", str(image)], stdout=log, stderr=subprocess.STDOUT, check=True)
    manifest = {
        "rootfs": str(image), "rootfs_sha256": digest(image),
        "source_rootfs": str(base), "source_rootfs_sha256": model["rootfs_sha256"],
        "graphics_rootfs_sha256": graphics["rootfs_sha256"],
        "frame_probe_sha256": probe["binary_sha256"], "graphics_files_sha256": contents,
        "remote_rootfs": "/root/gpu-comprehensive/rootfs-extended-mixed-20261124.ext4",
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frame-probe", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.output.resolve(), args.frame_probe.resolve())
