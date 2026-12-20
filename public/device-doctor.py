"""Flow Device Doctor: explicit, local, read-only Android report collector."""
import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

COMMANDS = {
    "model": ("getprop", "ro.product.model"),
    "android": ("getprop", "ro.build.version.release"),
    "storage": ("df", "-k", "/data"),
    "memory": ("cat", "/proc/meminfo"),
    "battery": ("dumpsys", "battery"),
    "cpu": ("dumpsys", "cpuinfo"),
    "thermal": ("dumpsys", "thermalservice"),
    "apps": ("dumpsys", "diskstats"),
}

def adb(*args):
    # No shell, remote endpoint, user-supplied command, or raw error dump.
    try:
        result = subprocess.run(
            ["adb", *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=25, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("ADB unavailable, unauthorized, busy, or disconnected") from exc
    if len(result.stdout) > 4_000_000:
        raise ValueError("ADB output exceeds scan limit")
    return result.stdout.strip()

def usb_serial():
    serial = adb("-d", "get-serialno")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", serial) or serial in {"unknown", "offline", "unauthorized"}:
        raise ValueError("Connect exactly one authorized USB Android device")
    return serial

def parse_storage(raw):
    # Android df -k uses 1024-byte blocks. Use live filesystem accounting.
    matches = re.findall(r"^\S+\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)%\s+\S+", raw, re.M)
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous /data filesystem")
    total, used, free, percent = map(int, matches[0])
    if not (total > 0 and 0 <= used <= total and 0 <= free <= total
            and used + free <= total and 0 <= percent <= 100):
        raise ValueError("Invalid filesystem accounting")
    return {"total_bytes": total * 1024, "used_bytes": used * 1024,
            "free_bytes": free * 1024, "used_percent": percent}

def field(raw, pattern, convert, valid):
    match = re.search(pattern, raw, re.M)
    if match:
        value = convert(match.group(1))
        if valid(value):
            return value
    return None

def parse_memory(raw):
    total = field(raw, r"^MemTotal:\s+(\d+)\s+kB", int, lambda n: n > 0)
    available = field(raw, r"^MemAvailable:\s+(\d+)\s+kB", int, lambda n: n >= 0)
    if total is None or available is None or available > total:
        raise ValueError("Memory data missing or inconsistent")
    return {"total_bytes": total * 1024, "available_bytes": available * 1024}

def parse_battery(raw):
    level = field(raw, r"^\s*level:\s*(\d+)\s*$", int, lambda n: n >= 0)
    scale = field(raw, r"^\s*scale:\s*(\d+)\s*$", int, lambda n: n > 0)
    temp = field(raw, r"^\s*temperature:\s*(-?\d+)\s*$", int, lambda n: -500 <= n <= 1500)
    return {"percent": round(level * 100 / scale, 1) if level is not None and scale and level <= scale else None,
            "temperature_c": temp / 10 if temp is not None else None}

def parse_cpu(raw):
    # TOTAL is the aggregate CPU utilization of dumpsys's sampled window,
    # not a live load-average percentage.
    return field(raw, r"^\s*(\d+(?:\.\d+)?)%\s+TOTAL:", float, lambda n: 0 <= n <= 100)

def parse_thermal(raw):
    return field(raw, r"^\s*Thermal Status:\s*(\d+)\s*$", int, lambda n: 0 <= n <= 6)

def parse_apps(raw, live_used):
    labels = ("Package Names", "App Data Sizes")
    arrays = []
    for label in labels:
        match = re.search(r"^" + label + r":\s*(\[.*\])\s*$", raw, re.M)
        if not match:
            raise ValueError("Missing cached application size array")
        array = json.loads(match.group(1))
        if not isinstance(array, list):
            raise ValueError("Invalid application size array")
        arrays.append(array)
    names, data = arrays
    if len(names) != len(data) or len(names) > 10000:
        raise ValueError("Mismatched cached applications")
    if not all(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9._]{1,200}", name) for name in names):
        raise ValueError("Invalid package name")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate cached applications")
    if not all(type(size) is int and 0 <= size <= 2**53 - 1 for size in data):
        raise ValueError("Invalid application size")
    rows = sorted(zip(names, data), key=lambda pair: pair[1], reverse=True)
    return {"source": "android_diskstats_cached", "inconsistent": sum(data) > live_used,
            "top": [{"package": name, "data_bytes": size} for name, size in rows[:20]]}

def collect():
    serial = usb_serial()
    # Bind every operation to the explicitly authorized USB target.
    def read(key):
        return adb("-s", serial, "shell", *COMMANDS[key])

    storage = parse_storage(read("storage"))
    report = {
        "schema": "flow.android.diagnostics.v1",
        "captured_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "device_key": hashlib.sha256(("flow-device-doctor:" + serial).encode()).hexdigest(),
        "model": read("model")[:120] or "Android",
        "android_version": read("android")[:40] or "Unknown",
        "storage": storage,
        "memory": None, "battery": None, "cpu_percent": None, "thermal_status": None,
        "apps": None, "unavailable": [],
    }
    parsers = {
        "memory": ("memory", parse_memory),
        "battery": ("battery", parse_battery),
        "cpu": ("cpu_percent", parse_cpu),
        "thermal": ("thermal_status", parse_thermal),
        "apps": ("apps", lambda raw: parse_apps(raw, storage["used_bytes"])),
    }
    for key, (target, parser) in parsers.items():
        try:
            report[target] = parser(read(key))
            if report[target] is None or (key == "battery" and None in report[target].values()):
                report["unavailable"].append(key)
        except (ValueError, TypeError):
            report["unavailable"].append(key)
    # If device was unplugged/swapped, don't export a mixed or misleading report.
    if usb_serial() != serial:
        raise ValueError("USB device changed during scan")
    return report

def collect_monitor(samples, interval):
    """Finite local measurement run, with no package inventory exported."""
    if type(samples) is not int or not 2 <= samples <= 10:
        raise ValueError("Monitor requires 2–10 samples")
    if type(interval) is not int or not 10 <= interval <= 60:
        raise ValueError("Monitor interval must be 10–60 seconds")
    reports = []
    for index in range(samples):
        if index:
            time.sleep(interval)
        report = collect()
        if reports and (
            report["device_key"] != reports[0]["device_key"]
            or report["storage"]["total_bytes"] != reports[0]["storage"]["total_bytes"]
            or dt.datetime.fromisoformat(report["captured_at"]) <= dt.datetime.fromisoformat(reports[-1]["captured_at"])
        ):
            raise ValueError("Device, capacity or clock changed during monitoring")
        # Keep cache consistency evidence, but do not repeat private package IDs.
        if report["apps"] is not None:
            report["apps"]["top"] = []
        reports.append(report)
        print(f"Sample {index + 1}/{samples} captured", flush=True)
    return {"schema": "flow.android.monitor.v1", "samples": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New JSON report path")
    parser.add_argument("--samples", type=int, default=1, choices=range(1, 11),
                        help="1 snapshot, or 2–10 finite monitoring samples")
    parser.add_argument("--interval", type=int, default=15, choices=range(10, 61),
                        help="Seconds between completed scans (monitor only)")
    args = parser.parse_args()
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("Choose a new output filename")
        report = collect() if args.samples == 1 else collect_monitor(args.samples, args.interval)
        # Never overwrite an existing file or automatically send data.
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
    except KeyboardInterrupt:
        print("Scan cancelled", file=sys.stderr)
        return 130
    except (ValueError, OSError) as exc:
        print(f"Scan failed: {exc}", file=sys.stderr)
        return 1
    print(f"Report saved: {args.output}")
    return 0

if __name__ == "__main__":
    sys.exit(main())

