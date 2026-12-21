"""Flow Phone Skills. Run locally with Python and Android platform-tools."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

SETTINGS_ACTIONS = {
    "storage": "android.settings.INTERNAL_STORAGE_SETTINGS",
    "battery": "android.settings.BATTERY_SAVER_SETTINGS",
    "apps": "android.settings.APPLICATION_SETTINGS",
    "wifi": "android.settings.WIFI_SETTINGS",
    "data": "android.settings.DATA_USAGE_SETTINGS",
}
SHARED_ROOTS = frozenset({"Download", "Documents", "Pictures", "DCIM", "Movies", "Music"})
MAX_BACKUP_BYTES = 2 * 1024**3
SKILLS = {
    "inventory": "List user-installed package IDs locally (read-only)",
    "settings storage": "Open the Android storage settings page",
    "settings battery": "Open the Android battery settings page",
    "settings apps": "Open the Android application settings page",
    "settings wifi": "Open the Android Wi-Fi settings page",
    "settings data": "Open Android mobile data usage settings",
    "network": "Read the system default network transport and validation state locally",
    "backup": "Copy one explicitly selected shared file to a new PC file; verify SHA-256",
}

NETWORK_TRANSPORTS = frozenset({
    "CELLULAR", "WIFI", "BLUETOOTH", "ETHERNET", "VPN", "WIFI_AWARE",
    "LOWPAN", "TEST", "USB", "THREAD", "SATELLITE",
})

def parse_network(raw):
    # AOSP's dumpsys format is not a public API and can differ by OEM.
    # Only interpret the current system-default network row, never historical
    # logs or another connected network. Never export raw dumpsys, SSID, IP,
    # UID, MAC, operator, network ID or other identifiers.
    result = {"default_network": "unknown", "transports": None,
              "android_validated": None, "internet_capability": None,
              "captive_portal": None, "metered": None}
    defaults = re.findall(r"^\s*Active default network:[ \t]*(none|[0-9]+)[ \t]*$", raw, re.M)
    if len(defaults) != 1:
        return result
    if defaults[0] == "none":
        result["default_network"] = "none"
        return result
    result["default_network"] = "present"
    sections = re.split(r"^\s*Current Networks:[ \t]*$", raw, flags=re.M)
    if len(sections) != 2:
        return result
    blocks = re.split(r"^[ \t]*(?:Network Requests|Network Offers|Network request info|Network Requests by UID):", sections[1],
                      maxsplit=1, flags=re.M)
    if len(blocks) != 2:
        return result
    current = blocks[0]
    rows = [line for line in current.splitlines()
            if re.match(r"^\s*NetworkAgentInfo\{", line)
            and re.search(r"\bnetwork\{" + re.escape(defaults[0]) + r"\}", line)]
    if len(rows) != 1:
        return result
    # Parse named capability tokens only, not substring matches or free text.
    matches = re.findall(r"\bnc\{\[\s*Transports:\s*([A-Z0-9_|]+)\s+Capabilities:\s*([A-Z0-9_&]+)(?=\s|\])", rows[0])
    if len(matches) != 1:
        return result
    transports = set(matches[0][0].split("|"))
    capabilities = set(matches[0][1].split("&"))
    result.update({
        "transports": sorted(t if t in NETWORK_TRANSPORTS else "OTHER" for t in transports),
        "android_validated": "VALIDATED" in capabilities,
        "internet_capability": "INTERNET" in capabilities,
        "captive_portal": "CAPTIVE_PORTAL" in capabilities,
        "metered": "NOT_METERED" not in capabilities,
    })
    # Output stays at enum/boolean granularity, with unsupported readings null.
    result["transports"] = sorted(set(result["transports"]))
    return result

def network_status(serial):
    recheck(serial)
    result = parse_network(adb("-s", serial, "shell", "dumpsys", "connectivity"))
    recheck(serial)
    return {"skill": "network", "status": "snapshot",
            "captured_at": dt.datetime.now(dt.timezone.utc).isoformat(), **result}

def adb(*args, timeout=25):
    """Fixed call sites; never run arbitrary user text as a shell command."""
    try:
        result = subprocess.run(
            ["adb", *args], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("ADB command failed; check authorization, USB, permissions or timeout") from exc
    if len(result.stdout) > 2_000_000:
        raise ValueError("Unexpectedly large ADB output")
    return result.stdout.strip()

def usb_serial():
    serial = adb("-d", "get-serialno")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", serial) or serial in {"unknown", "unauthorized", "offline"}:
        raise ValueError("Connect exactly one authorized USB Android device")
    return serial

def recheck(serial):
    if usb_serial() != serial:
        raise ValueError("USB target changed; stopped")

def inventory(serial):
    recheck(serial)
    raw = adb("-s", serial, "shell", "pm", "list", "packages", "-3")
    packages = []
    for line in raw.splitlines():
        if not re.fullmatch(r"package:[A-Za-z0-9._]{1,200}", line):
            raise ValueError("Incomplete or unexpected package inventory")
        packages.append(line.removeprefix("package:"))
    if len(packages) > 10000:
        raise ValueError("Package inventory exceeds limit")
    recheck(serial)
    return {"skill": "inventory", "status": "completed", "packages": sorted(set(packages))}

def confirm(message):
    """Require a local interactive decision before opening UI or copying a file."""
    if not sys.stdin.isatty():
        raise ValueError("This skill requires local interactive confirmation")
    print(message)
    if input("Type YES to proceed: ").strip() != "YES":
        raise ValueError("Cancelled by user")

def open_settings(serial, page):
    if page not in SETTINGS_ACTIONS:
        raise ValueError("Unsupported settings page")
    confirm(f"Open {page} settings on the attached phone. No settings will be changed.")
    recheck(serial)
    output = adb("-s", serial, "shell", "am", "start", "-W", "-a", SETTINGS_ACTIONS[page])
    recheck(serial)
    if not re.search(r"^Status:\s*ok\s*$", output, re.M) or re.search(r"^Error:", output, re.M | re.I):
        raise ValueError("Android did not acknowledge opening this settings page")
    return {"skill": "settings", "page": page, "status": "launch_acknowledged"}

def shared_source(value):
    # A narrowly scoped relative path; no absolute paths, traversal, wildcards,
    # shell metacharacters, private app folders, or directory copies.
    if not isinstance(value, str) or len(value) > 300 or "\\" in value:
        raise ValueError("Invalid shared-file path")
    parts = value.split("/")
    if len(parts) < 2 or parts[0] not in SHARED_ROOTS:
        raise ValueError("Choose a file under Download, Documents, Pictures, DCIM, Movies or Music")
    if any(part in {"", ".", ".."} or not re.fullmatch(r"[A-Za-z0-9 _.-]{1,120}", part) for part in parts):
        raise ValueError("Only simple filenames and paths are supported by this pilot")
    return "/sdcard/" + str(PurePosixPath(*parts))

def file_stat(serial, remote):
    # Quote even the restricted path, since adb shell joins its arguments.
    quoted = shlex.quote(remote)
    resolved = adb("-s", serial, "shell", "readlink", "-f", quoted)
    relative = remote.removeprefix("/sdcard/")
    if resolved not in {"/storage/emulated/0/" + relative, "/sdcard/" + relative}:
        raise ValueError("Cannot verify shared-file location")
    adb("-s", serial, "shell", "test", "-f", quoted)
    size_text = adb("-s", serial, "shell", "stat", "-c", "%s", quoted)
    if not re.fullmatch(r"[0-9]{1,12}", size_text):
        raise ValueError("Cannot verify file size")
    size = int(size_text)
    if size > MAX_BACKUP_BYTES:
        raise ValueError("This pilot supports one file up to 2 GiB")
    raw_hash = adb("-s", serial, "shell", "sha256sum", quoted, timeout=300)
    match = re.match(r"^([a-f0-9]{64})[ \t]", raw_hash)
    if not match:
        raise ValueError("Android could not verify SHA-256")
    return size, match.group(1)

def local_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def backup_file(serial, source, output):
    remote = shared_source(source)
    destination = Path(output).expanduser().absolute()
    if os.path.lexists(destination) or not destination.parent.is_dir():
        raise ValueError("Destination must be a new filename in an existing directory")
    recheck(serial)
    size, digest = file_stat(serial, remote)
    if shutil.disk_usage(destination.parent).free < size + 32 * 1024**2:
        raise ValueError("Insufficient local disk space")
    confirm(f"Copy {source} ({size} bytes) to {destination}. The source stays unchanged.")
    recheck(serial)
    # Temp path on the same filesystem. Publish atomically with a hard link
    # only after byte and SHA-256 verification. Never overwrite an existing file.
    with tempfile.TemporaryDirectory(prefix=".flow-backup-", dir=destination.parent) as folder:
        staged = Path(folder) / "copied-file"
        adb("-s", serial, "pull", remote, str(staged), timeout=600)
        recheck(serial)
        after_size, after_digest = file_stat(serial, remote)
        recheck(serial)
        if (after_size, after_digest) != (size, digest) or not staged.is_file():
            raise ValueError("Source changed or copy incomplete; no backup published")
        if staged.stat().st_size != size or local_hash(staged) != digest:
            raise ValueError("Copied bytes do not match; no backup published")
        try:
            os.link(staged, destination)
        except OSError as exc:
            raise ValueError("Cannot publish new backup without overwrite; use a local NTFS filesystem") from exc
    return {"skill": "backup", "status": "verified", "bytes": size, "sha256": digest, "destination": str(destination)}

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="skill", required=True)
    sub.add_parser("list", help="List skills (no device access)")
    sub.add_parser("inventory", help="Read user-installed package IDs")
    sub.add_parser("network", help="Read a redacted Android default-network snapshot")
    settings = sub.add_parser("settings", help="Open a fixed settings page with confirmation")
    settings.add_argument("page", choices=sorted(SETTINGS_ACTIONS))
    backup = sub.add_parser("backup", help="Copy one shared file with verification")
    backup.add_argument("--source", required=True, help="Relative shared path, e.g. Download/report.pdf")
    backup.add_argument("--output", required=True, type=Path, help="New PC destination")
    args = parser.parse_args(argv)
    try:
        if args.skill == "list":
            result = {"skills": SKILLS}
        else:
            serial = usb_serial()
            if args.skill == "inventory":
                result = inventory(serial)
            elif args.skill == "network":
                result = network_status(serial)
            elif args.skill == "settings":
                result = open_settings(serial, args.page)
            else:
                result = backup_file(serial, args.source, args.output)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, EOFError, OSError) as exc:
        print(f"Skill failed: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())

