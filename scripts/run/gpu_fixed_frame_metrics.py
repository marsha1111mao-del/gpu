"""Shared command and result contract for the fixed-frame glmark2 probe."""

import re
import shlex
from math import ceil


FRAME_PROFILE = {
    "type": "fixed-frame",
    "size": "1280x720",
    "scenes": {
        "terrain": {"frames": 120, "options": ""},
        "refract": {"frames": 120, "options": ""},
        "build": {"frames": 120, "options": "use-vbo=true:"},
    },
    "frame_budget_us": 16667,
}


def fixed_frame_command(definition):
    args = [
        "env", "LD_LIBRARY_PATH=/root/glmark2/libs",
        "MESA_SHADER_CACHE_DISABLE=true", "LIBGL_ALWAYS_SOFTWARE=0",
        "/root/glmark2/bin/glmark2-frame-timing", "--off-screen=3",
        "--size", definition["size"], "--frame-end", "finish",
        "--data-path", "/root/glmark2/share/glmark2",
    ]
    for scene, setup in definition["scenes"].items():
        args.extend(["--benchmark",
                     f"{scene}:{setup['options']}nframes={setup['frames']}:duration=300"])
    return shlex.join(args)


def parse_fixed_frames(log, definition):
    renderers = re.findall(r"^\s*GL_RENDERER:\s*(.+)$", log, re.MULTILINE)
    if len(renderers) != 1 or "Mali-G610" not in renderers[0] or re.search(
        r"llvmpipe|softpipe|GPU.*fault|failed to submit|MESA: error", log, re.IGNORECASE
    ):
        raise ValueError("Fixed-frame workload did not finish on the intended GPU")
    size = re.findall(r"^[ \t]*Surface Size:[ \t]*(\d+x\d+)(?:[ \t]+(?:windowed|fullscreen))?[ \t]*$", log, re.MULTILINE)
    if size != [definition["size"]]:
        raise ValueError(f"Unexpected fixed-frame surface size {size}")
    metrics = {}
    for name, first, count, samples in re.findall(
        r"^GLMARK_FRAME_TIMES_US scene=(\w+) first=(\d+) frames=(\d+) samples=([\d,]+)$",
        log, re.MULTILINE,
    ):
        if name in metrics or name not in definition["scenes"]:
            raise ValueError(f"Unexpected fixed-frame scene {name}")
        values = [int(value) for value in samples.split(",")]
        if len(values) != int(count) or len(values) != definition["scenes"][name]["frames"]:
            raise ValueError(f"Incomplete frame sample count for {name}")
        if any(value < 1 for value in values) or int(first) < values[0]:
            raise ValueError(f"Invalid frame samples for {name}")
        metrics[name] = {
            "samples_us": values,
            "first_from_scene_setup_us": int(first),
            "p95_us": sorted(values)[ceil(0.95 * len(values)) - 1],
            "above_frame_budget": sum(value > definition["frame_budget_us"] for value in values),
        }
    if metrics.keys() != definition["scenes"].keys():
        raise ValueError("One or more fixed-frame scenes did not produce samples")
    return {"renderer": renderers[0], "size": size[0], "scenes": metrics}
