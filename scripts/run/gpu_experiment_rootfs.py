"""Stage a new, hash-verified experiment rootfs under the lab lease."""

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess


def stage_rootfs(manifest_path, ssh, environment, run_id):
    manifest = json.loads(manifest_path.read_text())
    image = Path(manifest["rootfs"])
    destination = PurePosixPath(manifest["remote_rootfs"])
    digest = manifest["rootfs_sha256"]
    if destination.parent != PurePosixPath("/root/gpu-comprehensive") or not re.fullmatch(
        r"rootfs-extended-[a-z0-9-]+\.ext4", destination.name
    ) or not re.fullmatch(r"gpu-wide-[A-Za-z0-9_-]+", run_id):
        raise ValueError("Unexpected experiment rootfs destination or run ID")
    with image.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Local rootfs hash differs for {image}")

    def remote(command, timeout=45):
        return subprocess.check_output(ssh + [command], env=environment, timeout=timeout, text=True)

    target = shlex.quote(str(destination))
    existing = remote(f"test ! -L {target} && if test -f {target}; then sha256sum {target}; "
                      f"else test ! -e {target}; fi", timeout=600).split()
    if existing:
        if existing[0] != digest:
            raise ValueError(f"Existing experiment rootfs has unexpected bytes at {destination}")
        return {"rootfs": str(destination), "sha256": digest, "reused": True}
    temporary = str(destination) + "." + run_id + ".partial"
    temp = shlex.quote(temporary)
    remote(f"test ! -e {temp} && test ! -L {temp} && test ! -e {target}")
    subprocess.run(
        ["rsync", "--sparse", "-e", shlex.join(ssh[:-1]), str(image), f"{ssh[-1]}:{temporary}"],
        env=environment, check=True, timeout=1200,
    )
    assert remote(f"sha256sum {temp}", timeout=600).split()[0] == digest
    remote(f"ln -- {temp} {target} && rm -- {temp}")
    return {"rootfs": str(destination), "sha256": digest, "reused": False}
