"""Tests for the downloadable local USB skills; no physical device needed."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "phone_skills", Path(__file__).resolve().parents[1] / "public/phone-skills.py"
)
skills = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(skills)


class PhoneSkillsTests(unittest.TestCase):
    def test_list_never_touches_adb(self):
        with patch.object(skills, "adb", side_effect=AssertionError("ADB called")):
            self.assertEqual(skills.main(["list"]), 0)

    def test_source_path_scope(self):
        self.assertEqual(skills.shared_source("Download/My File.pdf"), "/sdcard/Download/My File.pdf")
        for value in ("../data", "/sdcard/Download/test", "Download/../secret", "Android/data/a",
                      "Download/a;whoami", "Download/a*", "Download/a\\b", "Download/", "Download/."):
            with self.subTest(value=value), self.assertRaises(ValueError):
                skills.shared_source(value)

    def test_inventory_uses_fixed_command(self):
        with patch.object(skills, "recheck"), patch.object(skills, "adb", return_value="package:example.b\npackage:example.a") as cmd:
            report = skills.inventory("test-device")
        cmd.assert_called_once_with("-s", "test-device", "shell", "pm", "list", "packages", "-3")
        self.assertEqual(report["packages"], ["example.a", "example.b"])

    def test_inventory_invalid_output_fails(self):
        with patch.object(skills, "recheck"), patch.object(skills, "adb", return_value="Permission denied"):
            with self.assertRaises(ValueError):
                skills.inventory("test-device")

    def test_settings_requires_confirmation_before_command(self):
        with patch.object(skills, "confirm", side_effect=ValueError("cancelled")), patch.object(skills, "adb") as cmd:
            with self.assertRaises(ValueError):
                skills.open_settings("test-device", "wifi")
        cmd.assert_not_called()

    def test_settings_fixed_actions(self):
        for page, action in skills.SETTINGS_ACTIONS.items():
            with self.subTest(page=page), patch.object(skills, "confirm"), patch.object(skills, "recheck"), patch.object(skills, "adb", return_value="Status: ok") as cmd:
                result = skills.open_settings("test-device", page)
                self.assertEqual(result["status"], "launch_acknowledged")
                cmd.assert_called_once_with("-s", "test-device", "shell", "am", "start", "-W", "-a", action)

    def test_settings_failed_ack(self):
        with patch.object(skills, "confirm"), patch.object(skills, "recheck"), patch.object(skills, "adb", return_value="Error: unable to resolve Intent"):
            with self.assertRaises(ValueError):
                skills.open_settings("test-device", "storage")

    def test_settings_unknown_action_not_executed(self):
        with patch.object(skills, "adb") as cmd:
            with self.assertRaises(ValueError):
                skills.open_settings("test-device", "shell anything")
            cmd.assert_not_called()

    def test_device_switch_stops(self):
        with patch.object(skills, "usb_serial", return_value="different"):
            with self.assertRaises(ValueError):
                skills.recheck("original")

    def test_stat_rejects_path_escape(self):
        with patch.object(skills, "adb", return_value="/data/private"):
            with self.assertRaises(ValueError):
                skills.file_stat("test-device", "/sdcard/Download/file.txt")

    def test_stat_quoted_and_verified(self):
        digest = "a" * 64
        with patch.object(skills, "adb", side_effect=[
            "/storage/emulated/0/Download/My File.txt", "", "10", digest + "  /sdcard/Download/My File.txt",
        ]) as cmd:
            self.assertEqual(skills.file_stat("test-device", "/sdcard/Download/My File.txt"), (10, digest))
        self.assertTrue(all("'/sdcard/Download/My File.txt'" in call.args for call in cmd.call_args_list))

    def test_backup_verified_bytes_and_no_overwrite(self):
        content = b"flow-backup-test"
        digest = hashlib.sha256(content).hexdigest()

        def pull(*args, **_kwargs):
            self.assertEqual(args[:4], ("-s", "test-device", "pull", "/sdcard/Download/test.txt"))
            Path(args[-1]).write_bytes(content)
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "backup.txt"
            with patch.object(skills, "confirm"), patch.object(skills, "recheck"), patch.object(
                skills, "file_stat", return_value=(len(content), digest)
            ), patch.object(skills, "adb", side_effect=pull):
                result = skills.backup_file("test-device", "Download/test.txt", output)
                self.assertEqual(result["status"], "verified")
                self.assertEqual(output.read_bytes(), content)
                with self.assertRaises(ValueError):
                    skills.backup_file("test-device", "Download/test.txt", output)
                self.assertEqual(output.read_bytes(), content)

    def test_backup_corrupted_copy_never_published(self):
        content = b"right"
        digest = hashlib.sha256(content).hexdigest()

        def pull(*args, **_kwargs):
            Path(args[-1]).write_bytes(b"wrong")
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "backup.txt"
            with patch.object(skills, "confirm"), patch.object(skills, "recheck"), patch.object(
                skills, "file_stat", return_value=(len(content), digest)
            ), patch.object(skills, "adb", side_effect=pull):
                with self.assertRaises(ValueError):
                    skills.backup_file("test-device", "Download/test.txt", output)
            self.assertFalse(output.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_backup_changed_source_never_published(self):
        content = b"right"
        digest = hashlib.sha256(content).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "backup.txt"
            with patch.object(skills, "confirm"), patch.object(skills, "recheck"), patch.object(
                skills, "adb"
            ), patch.object(skills, "file_stat", side_effect=[(len(content), digest), (len(content), "b"*64)]):
                with self.assertRaises(ValueError):
                    skills.backup_file("test-device", "Download/test.txt", output)
            self.assertFalse(output.exists())

    def test_backup_cancel_never_pulls(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "backup.txt"
            with patch.object(skills, "confirm", side_effect=ValueError("cancelled")), patch.object(
                skills, "recheck"
            ), patch.object(skills, "file_stat", return_value=(10, "a"*64)), patch.object(skills, "adb") as cmd:
                with self.assertRaises(ValueError):
                    skills.backup_file("test-device", "Download/test.txt", output)
            cmd.assert_not_called()
            self.assertFalse(output.exists())
