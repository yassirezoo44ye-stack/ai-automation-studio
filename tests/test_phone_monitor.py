"""Finite local monitoring: no physical handset or new dependencies needed."""
import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "device_doctor", Path(__file__).resolve().parents[1] / "public/device-doctor.py"
)
doctor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(doctor)


def sample(second=0, key="a"):
    return {
        "schema": "flow.android.diagnostics.v1",
        "captured_at": f"2026-12-20T12:00:{second:02d}+00:00",
        "device_key": key * 64, "model": "Test phone", "android_version": "15",
        "storage": {"total_bytes": 1000, "used_bytes": 500, "free_bytes": 500, "used_percent": 50},
        "memory": None, "battery": None, "cpu_percent": 21, "thermal_status": 0,
        "apps": {"source": "android_diskstats_cached", "inconsistent": True,
                 "top": [{"package": "com.private.example", "data_bytes": 900}]},
        "unavailable": ["memory", "battery"],
    }


class PhoneMonitorTests(unittest.TestCase):
    def test_finite_monitor_removes_package_inventory_preserves_numeric_evidence(self):
        with patch.object(doctor, "collect", side_effect=[sample(0), sample(15), sample(30)]) as collect, \
                patch.object(doctor.time, "sleep") as sleep:
            report = doctor.collect_monitor(3, 15)
        self.assertEqual(collect.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_called_with(15)
        self.assertEqual(report["schema"], "flow.android.monitor.v1")
        self.assertEqual(len(report["samples"]), 3)
        self.assertNotIn("com.private.example", json.dumps(report))
        self.assertTrue(report["samples"][0]["apps"]["inconsistent"])
        self.assertIsNone(report["samples"][1]["memory"])
        self.assertEqual(report["samples"][2]["cpu_percent"], 21)

    def test_invalid_limits_never_scan(self):
        with patch.object(doctor, "collect") as collect:
            for args in [(0, 15), (11, 15), (2, 9), (2, 61), (2, True)]:
                with self.subTest(args=args), self.assertRaises(ValueError):
                    doctor.collect_monitor(*args)
            collect.assert_not_called()

    def test_rejects_device_capacity_and_clock_changes(self):
        changed_capacity = sample(15)
        changed_capacity["storage"]["total_bytes"] = 2000
        for changed in [sample(15, "b"), changed_capacity, sample(0)]:
            with self.subTest(changed=changed), patch.object(
                doctor, "collect", side_effect=[sample(0), changed]
            ), patch.object(doctor.time, "sleep"), self.assertRaises(ValueError):
                doctor.collect_monitor(2, 15)

    def test_failed_monitor_does_not_publish_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            with patch.object(doctor, "collect", side_effect=[sample(), ValueError("Disconnected")]), \
                    patch.object(doctor.time, "sleep"), patch("sys.argv", [
                        "device-doctor.py", "--samples", "2", "--output", str(output)
                    ]):
                self.assertEqual(doctor.main(), 1)
            self.assertFalse(output.exists())

    def test_cancelled_monitor_does_not_publish_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            with patch.object(doctor, "collect", return_value=sample()), \
                    patch.object(doctor.time, "sleep", side_effect=KeyboardInterrupt), patch("sys.argv", [
                        "device-doctor.py", "--samples", "2", "--output", str(output)
                    ]):
                self.assertEqual(doctor.main(), 130)
            self.assertFalse(output.exists())

    def test_cli_saves_monitor_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            with patch.object(doctor, "collect", side_effect=[sample(), sample(15)]) as collect, \
                    patch.object(doctor.time, "sleep"), patch("sys.argv", [
                        "device-doctor.py", "--samples", "2", "--output", str(output)
                    ]):
                self.assertEqual(doctor.main(), 0)
                original = output.read_bytes()
                self.assertEqual(doctor.main(), 1)
                self.assertEqual(output.read_bytes(), original)
                self.assertEqual(collect.call_count, 2)
            self.assertEqual(len(json.loads(original)["samples"]), 2)

    def test_single_snapshot_cli_schema_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            snapshot = sample()
            with patch.object(doctor, "collect", return_value=copy.deepcopy(snapshot)), patch(
                "sys.argv", ["device-doctor.py", "--output", str(output)]
            ):
                self.assertEqual(doctor.main(), 0)
            self.assertEqual(json.loads(output.read_text()), snapshot)


if __name__ == "__main__":
    unittest.main()
