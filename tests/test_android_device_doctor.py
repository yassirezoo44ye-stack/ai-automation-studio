"""Regression tests for the downloadable Android scanner (no phone needed)."""
import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

SPEC = importlib.util.spec_from_file_location(
    "device_doctor", Path(__file__).resolve().parents[1] / "public/device-doctor.py"
)
doctor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(doctor)


def storage(available):
    total = 233918464
    used = total - available
    percent = (used * 100 + total - 1) // total
    return f"Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/block/dm-27 {total} {used} {available} {percent}% /storage/emulated/0/Android/obb"


def apps():
    return 'Package Names: ["com.dubox.drive","example.small"]\nApp Data Sizes: [173011000000,1000]'


def test_real_case_storage_before_after():
    before = doctor.parse_storage(storage(5577212))
    after = doctor.parse_storage(storage(117572000))
    assert before["used_percent"] == 98
    assert after["used_percent"] == 50
    assert after["free_bytes"] - before["free_bytes"] == 111994788 * 1024


@pytest.mark.parametrize("raw", ["permission denied", storage(10) + "\n" + storage(20), "/dev/a 100 99 90 99% /data"])
def test_bad_storage_fails_closed(raw):
    with pytest.raises(ValueError):
        doctor.parse_storage(raw)


def test_terabox_cached_after_cleanup():
    before = doctor.parse_apps(apps(), doctor.parse_storage(storage(5577212))["used_bytes"])
    after = doctor.parse_apps(apps(), doctor.parse_storage(storage(117572000))["used_bytes"])
    assert before["top"][0] == {"package": "com.dubox.drive", "data_bytes": 173011000000}
    assert before["inconsistent"] is False
    assert after["inconsistent"] is True
    assert after["source"] == "android_diskstats_cached"


@pytest.mark.parametrize("raw", [
    'Package Names: ["com.a"]\nApp Data Sizes: []',
    'Package Names: ["com.a","com.a"]\nApp Data Sizes: [1,2]',
    'Package Names: ["com.a"]\nApp Data Sizes: [-1]',
    'Package Names: ["com.a"]\nApp Data Sizes: [true]',
    'Package Names: ["com.a"]\nApp Data Sizes: [[1]]',
])
def test_bad_app_data(raw):
    with pytest.raises(ValueError):
        doctor.parse_apps(raw, 100)


def test_memory():
    assert doctor.parse_memory("MemTotal: 11867180 kB\nMemAvailable: 5265832 kB") == {
        "total_bytes": 11867180 * 1024, "available_bytes": 5265832 * 1024
    }


def test_battery_and_cpu_and_thermal():
    assert doctor.parse_battery("  level: 45\n  scale: 100\n  temperature: 290") == {
        "percent": 45, "temperature_c": 29
    }
    assert doctor.parse_battery("level: 45")["percent"] is None
    assert doctor.parse_cpu("Load: 17.24 / 15.14 / 13.73\n  7.4% TOTAL: 4% user") == 7.4
    assert doctor.parse_cpu("Load: 17.24 / 15.14 / 13.73") is None
    assert doctor.parse_thermal("Thermal Status: 0") == 0


def test_scan_binds_commands_and_discloses_partial_data():
    calls = []
    response = {
        doctor.COMMANDS["storage"]: storage(117572000),
        doctor.COMMANDS["model"]: "BRC-NX1",
        doctor.COMMANDS["android"]: "15",
        doctor.COMMANDS["apps"]: apps(),
    }

    def fake_adb(*args):
        calls.append(args)
        if args == ("-d", "get-serialno"):
            return "owned-test-phone"
        assert args[:3] == ("-s", "owned-test-phone", "shell")
        if args[3:] not in response:
            raise ValueError("Unavailable")
        return response[args[3:]]

    with patch.object(doctor, "adb", fake_adb):
        report = doctor.collect()
    assert report["storage"]["used_percent"] == 50
    assert report["unavailable"] == ["memory", "battery", "cpu", "thermal"]
    assert report["device_key"] != "owned-test-phone"
    assert "owned-test-phone" not in str(report)
    assert calls[0] == calls[-1] == ("-d", "get-serialno")
    assert set(args[3:] for args in calls[1:-1]) == set(doctor.COMMANDS.values())


def test_disconnected_or_swapped_phone_aborts():
    with patch.object(doctor, "usb_serial", side_effect=["first", "second"]), patch.object(
        doctor, "adb", side_effect=[storage(117572000), "Model", "15"] + [""] * 5
    ):
        with pytest.raises(ValueError, match="USB device changed"):
            doctor.collect()


@pytest.mark.parametrize("serial", ["unknown", "unauthorized", "emulator:5555", "two\nphones"])
def test_bad_usb_target(serial):
    with patch.object(doctor, "adb", return_value=serial):
        with pytest.raises(ValueError):
            doctor.usb_serial()
