"""Hardware and resource checks for Flow's native video engines.

Nothing heavy runs before ``check_model`` confirms the host can carry it, so a
small web server never tries to load a multi-gigabyte video model.
"""
from __future__ import annotations

import ctypes
import gc
import os
import resource
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from importlib.util import find_spec
from typing import Any, Iterator

from app.core.child_env import child_env


@dataclass
class HostResources:
    cpu_count: int
    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    gpus: list[dict[str, Any]] = field(default_factory=list)
    tools: dict[str, bool] = field(default_factory=dict)

    @property
    def gpu_vram_gb(self) -> float:
        return max((g.get("vram_gb", 0.0) for g in self.gpus), default=0.0)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["gpu_vram_gb"] = self.gpu_vram_gb
        return data


def _meminfo() -> tuple[float, float]:
    total = available = 0.0
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                key, value = line.split(":", 1)
                kb = float(value.strip().split()[0])
                if key == "MemTotal":
                    total = kb / 1048576
                elif key == "MemAvailable":
                    available = kb / 1048576
    except (OSError, ValueError, IndexError):
        pass
    return round(total, 2), round(available, 2)


def _file_cache(limit_file: str) -> int:
    """Cached file pages count as "used" but the kernel frees them on demand."""
    try:
        with open(os.path.join(os.path.dirname(limit_file), "memory.stat"), encoding="ascii") as handle:
            stat = dict(line.split() for line in handle)
        return int(stat.get("total_inactive_file") or stat.get("inactive_file") or 0)
    except (OSError, ValueError):
        return 0


def _cgroup_limit() -> tuple[float, float] | None:
    """Container memory limit and usage in GB (cgroup v2, then v1), if any."""
    for limit_f, used_f in (("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
                            ("/sys/fs/cgroup/memory/memory.limit_in_bytes",
                             "/sys/fs/cgroup/memory/memory.usage_in_bytes")):
        try:
            raw = open(limit_f, encoding="ascii").read().strip()
            used = int(open(used_f, encoding="ascii").read().strip())
        except (OSError, ValueError):
            continue
        if raw == "max" or int(raw) > 1 << 50:
            return None
        return int(raw) / 1e9, max(0, used - _file_cache(limit_f)) / 1e9
    return None


def _nvidia_gpus() -> list[dict[str, Any]]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
            env=child_env(),
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        name, _, mem = line.rpartition(",")
        try:
            gpus.append({"name": name.strip(), "vram_gb": round(float(mem) / 1024, 1)})
        except ValueError:
            continue
    return gpus


def probe() -> HostResources:
    total, available = _meminfo()
    limit = _cgroup_limit()
    if limit:   # inside a container the host's free memory is not ours to use
        total = round(min(total or limit[0], limit[0]), 2)
        available = round(max(0.0, min(available or limit[0], limit[0] - limit[1])), 2)
    try:
        disk = shutil.disk_usage(os.environ.get("FLOW_VIDEO_WORKDIR") or "/tmp").free / 1e9
    except OSError:
        disk = 0.0
    tools = {
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ffprobe": bool(shutil.which("ffprobe")),
        "espeak_ng": bool(shutil.which("espeak-ng")),
        "blender": bool(shutil.which("blender")),
        "opencv": find_spec("cv2") is not None,
        "onnxruntime": find_spec("onnxruntime") is not None,
        "torch": find_spec("torch") is not None,
        "diffusers": find_spec("diffusers") is not None,
        "piper": find_spec("piper_tts") is not None,
    }
    return HostResources(
        cpu_count=os.cpu_count() or 1, ram_total_gb=total, ram_available_gb=available,
        disk_free_gb=round(disk, 1), gpus=_nvidia_gpus(), tools=tools,
    )


@dataclass
class Feasibility:
    runnable: bool
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {"runnable": self.runnable, "reasons": self.reasons}


def check_requirements(req: dict[str, Any], host: HostResources) -> Feasibility:
    """Compare a model's declared requirements with this host."""
    reasons: list[str] = []
    vram = float(req.get("min_vram_gb") or 0)
    if vram and host.gpu_vram_gb < vram:
        reasons.append(
            f"needs a GPU with {vram:g} GB VRAM; this host has "
            + (f"{host.gpu_vram_gb:g} GB" if host.gpus else "no GPU")
        )
    ram = float(req.get("min_ram_gb") or 0)
    if ram and host.ram_available_gb < ram:
        reasons.append(f"needs {ram:g} GB free RAM; {host.ram_available_gb:g} GB available")
    disk = float(req.get("disk_gb") or 0)
    if disk and host.disk_free_gb < disk:
        reasons.append(f"needs {disk:g} GB disk for weights; {host.disk_free_gb:g} GB free")
    for tool in req.get("tools", []):
        if not host.tools.get(tool):
            reasons.append(f"{tool} is not installed")
    return Feasibility(not reasons, reasons)


def release_memory() -> None:
    """Return freed memory to the system: without this Python keeps it between scenes."""
    gc.collect()
    upscale = sys.modules.get("app.cinema.upscale")
    if upscale:
        upscale._SESSION = None
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):   # not glibc
        pass


def peak_rss_mb() -> float:
    """Peak resident memory of this process and finished children, in MB."""
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    kids = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(max(own, kids) / 1024, 1)


@contextmanager
def measure(metrics: dict[str, Any], key: str) -> Iterator[None]:
    """Record wall time and CPU time of a block into ``metrics[key]``."""
    start, cpu = time.perf_counter(), time.process_time()
    kids_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    try:
        yield
    finally:
        kids_after = resource.getrusage(resource.RUSAGE_CHILDREN)
        child_cpu = (kids_after.ru_utime + kids_after.ru_stime) - (kids_before.ru_utime + kids_before.ru_stime)
        metrics[key] = {
            "seconds": round(time.perf_counter() - start, 3),
            "cpu_seconds": round(time.process_time() - cpu + child_cpu, 3),
            "peak_rss_mb": peak_rss_mb(),
        }
