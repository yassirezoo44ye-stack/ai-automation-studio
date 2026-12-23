"""Host resource checks. Nothing heavy runs unless the host can hold it."""
from __future__ import annotations

import os
import platform
import shutil


class InsufficientResources(RuntimeError):
    pass


def host_profile() -> dict:
    import psutil
    flags = ""
    try:
        with open("/proc/cpuinfo") as f:
            flags = next((ln for ln in f if ln.startswith("flags")), "")
    except OSError:
        pass
    gpu = None
    try:
        import torch
        if torch.cuda.is_available():
            p = torch.cuda.get_device_properties(0)
            gpu = {"name": p.name, "vram_gb": round(p.total_memory / 1e9, 1)}
    except Exception:
        gpu = None
    vm = psutil.virtual_memory()
    return {
        "cpus": os.cpu_count(), "machine": platform.machine(),
        "ram_total_gb": round(vm.total / 1e9, 2), "ram_available_gb": round(vm.available / 1e9, 2),
        "bf16_cpu": "avx512_bf16" in flags or "amx_bf16" in flags,
        "gpu": gpu, "ffmpeg": shutil.which("ffmpeg") is not None,
        "disk_free_gb": round(shutil.disk_usage(models_dir_root()).free / 1e9, 1),
    }


def models_dir_root() -> str:
    path = os.getenv("FLOW_MODELS_DIR", os.path.expanduser("~/.cache/flow-models"))
    os.makedirs(path, exist_ok=True)
    return path


def require(*, ram_gb: float, gpu: bool = False) -> dict:
    """Raise InsufficientResources unless the host can run a job of this size."""
    prof = host_profile()
    if gpu and not prof["gpu"]:
        raise InsufficientResources("this model needs a GPU worker; none is available")
    if not gpu and prof["ram_available_gb"] < ram_gb:
        raise InsufficientResources(
            f"needs ~{ram_gb:.1f} GB free RAM, host has {prof['ram_available_gb']:.1f} GB available")
    return prof
