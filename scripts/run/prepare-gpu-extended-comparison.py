#!/usr/bin/env python3
"""Prepare pinned shared and virtio inputs for the extended comparison."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
COMMON = BUILD / "gpu-comprehensive-20261114"
HISTORICAL = BUILD / "gpu-wc-handoff-20261119" / "adapters"
FROZEN = BUILD / "gpu-normalization-20261114/phase2/normalized-combination-r2/graphics-runtime"
FAMILIES = {
    "graphics": COMMON / "graphics-r2",
    "gles": COMMON / "runtime-r2",
    "trained": HISTORICAL / "trained",
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text())


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def prepare_shared(output):
    frozen_hashes = read(FROZEN / "hashes.json")
    for family, origin in FAMILIES.items():
        folder = output / family
        shared = folder / "shared"
        shared.mkdir(parents=True)
        manifest = read(origin / "manifest.json")
        paths = {}
        for name in ("client-Image", "proxy-Image", "initrd.cpio", "runner.py"):
            if name.endswith("-Image"):
                path, expected = FROZEN / name, frozen_hashes[name]
            else:
                path, expected = origin / "shared" / name, manifest["shared_hashes"][name]
            assert sha(path) == expected, path
            os.link(path, shared / name)
            paths[name] = expected
        write(shared / "hashes.json", paths)
        manifest["shared_hashes"] = paths
        write(folder / "manifest.json", manifest)
        for name in ("profiles.json", "run-realm-xshm.py"):
            shutil.copyfile(origin / name, folder / name)
    source = (HISTORICAL / "run-shared.py").read_text()
    line = next(row for row in source.splitlines() if row.startswith("O=B/{"))
    source = source.replace(line, "O=Path(__file__).resolve().parent / a.family")
    compile(source, "run-shared.py", "exec")
    (output / "run-shared.py").write_text(source)
    source = (HISTORICAL / "run-shared-gles.py").read_text().replace(
        "O=B/'runtime-r2'", "O=Path(__file__).resolve().parent/'gles'",
    ).replace(
        "wrapper=B/'trained-host-health-r2/run-realm-xshm.py'",
        "wrapper=O/'run-realm-xshm.py'",
    )
    compile(source, "run-shared-gles.py", "exec")
    (output / "run-shared-gles.py").write_text(source)


def plans(output):
    for backend in ("shared", "virtio"):
        def case(label, family, clients=2, memory=476, **options):
            return dict(id=label, backend=backend, family=family, clients=clients,
                        memory_mib=memory, sample_memory=True, **options)

        rows = [
            case("720p-u1", "graphics", clients=1, profiles=["glmark-720"]),
            case("720p-u2", "graphics", profiles=["glmark-720"]),
            *[case(f"scale-u{clients}", "gles", clients=clients,
                   profiles=["ml-exp-gemm128-b1"]) for clients in range(1, 5)],
            case("mobilenetv2-u2", "trained", memory=576, model="mobilenetv2", iterations=200),
            case("resnet50-u2", "trained", memory=768, model="resnet50", iterations=20),
        ]
        write(output / f"{backend}-memory.json", {"runs": rows})


def instrument_virtio_graphics(output):
    runner = output / "remote-virgl-r3.py"
    source = runner.read_text()
    marker = "            command,_,_=command_for(d,index)\n"
    assert source.count(marker) == 1
    before = "try:\n    bind('panthor');"
    assert source.count(before) == 1
    source = source.replace(before, r'''
def sampled_graphics_command(definition, index):
    command, _, _ = command_for(definition, index)
    ending = f' > /tmp/graphics-score-{index}.log 2>&1; status=$?'
    assert command.count(ending) == 1
    measurement = (
        f' > /tmp/graphics-score-{index}.log 2>&1 & bench_pid=$!; '
        """(while kill -0 "$bench_pid" 2>/dev/null; do """
        """avail=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo); """
        """rss=$(awk '/^VmRSS:/{print $2}' "/proc/$bench_pid/status" 2>/dev/null); """
        """if [ -n "$rss" ]; then printf 'VIRTIO_GLMARK_%s available_kib=%s rss_kib=%s\\n' MEMORY "$avail" "$rss"; fi; """
        """sleep 1; done) & sampler_pid=$!; wait "$bench_pid"; status=$?; wait "$sampler_pid" """
    )
    return command.replace(ending, measurement)

def strip_sampled_echo(log, definition, index):
    echo = "# " + sampled_graphics_command(definition, index) + "\n"
    assert log.count(echo) <= 1
    return log.replace(echo, "", 1)

''' + before)
    source = source.replace(marker, marker + (
        "            if d.get('type') == 'graphics':\n"
        "                command = sampled_graphics_command(d, index)\n"
    ))
    before = "            profile=case['profiles'][vm] if 'profiles' in case else case['profile'];metrics=parse_workload"
    assert source.count(before) == 1
    source = source.replace(before, (
        "            profile=case['profiles'][vm] if 'profiles' in case else case['profile']\n"
        "            if profiles[profile].get('type') == 'graphics':\n"
        "                output = strip_sampled_echo(output, profiles[profile], index)\n"
        "            metrics=parse_workload"
    ))
    before = "            for case in settings['cases']:\n"
    assert source.count(before) == 1
    source = source.replace(before, "            for index, case in enumerate(settings['cases']):\n")
    before = "                raw=normalize_graphics_console(raw,profiles[profile])"
    assert source.count(before) == 1
    source = source.replace(before, "                raw=strip_sampled_echo(raw, profiles[profile], index)\n" + before)
    compile(source, str(runner), "exec")
    runner.write_text(source)
    write(output / "virtio-guest-graphics.json", {"runs": [{
        "id": "720p", "backend": "virtio", "family": "graphics", "clients": 2,
        "memory_mib": 476, "sample_memory": True, "profiles": ["glmark-720"],
    }]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--virtio-guest-graphics-memory", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.parent != BUILD:
        parser.error("output must be a new directory immediately under build")
    output.mkdir(exist_ok=False)
    prepare_shared(output)
    for name in ("run-direct-r6.py", "run-direct-r8.py", "remote-virgl-r3.py",
                 "remote-virgl-r5.py", "temporary-virtio.py", "verified_artifact_transfer.py"):
        shutil.copyfile(HISTORICAL / name, output / name)
    plans(output)
    if args.virtio_guest_graphics_memory:
        instrument_virtio_graphics(output)
    manifest = {
        str(path.relative_to(output)): sha(path)
        for path in sorted(output.rglob("*")) if path.is_file()
    }
    write(output / "prepared-sha256.json", manifest)


if __name__ == "__main__":
    main()
