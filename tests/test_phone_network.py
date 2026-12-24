"""Network diagnostics export only known enums and booleans, never raw logs."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "phone_skills", Path(__file__).resolve().parents[1] / "public/phone-skills.py"
)
skills = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(skills)


def row(network_id, transports, capabilities):
    return (
        f'  NetworkAgentInfo{{network{{{network_id}}} ni{{extra: "PrivateWifi"}} '
        f'lp{{InterfaceName: wlan0 LinkAddresses: [192.0.2.10/24]}} '
        f'nc{{[ Transports: {transports} Capabilities: {capabilities} ]}} Score{{60}} }}'
    )


def dump(default, *rows):
    return f"Active default network: {default}\nCurrent Networks:\n" + "\n".join(rows) + "\nNetwork Requests:\n"


class NetworkSkillTests(unittest.TestCase):
    def test_wifi_validated(self):
        state = skills.parse_network(dump("104", row(104, "WIFI", "NOT_METERED&INTERNET&VALIDATED")))
        self.assertEqual(state, {"default_network": "present", "transports": ["WIFI"],
                                 "android_validated": True, "internet_capability": True,
                                 "captive_portal": False, "metered": False})

    def test_only_uses_default_network_not_other_connected_network(self):
        state = skills.parse_network(dump("105", row(104, "WIFI", "INTERNET&VALIDATED"),
                                           row(105, "CELLULAR", "INTERNET&CAPTIVE_PORTAL")))
        self.assertEqual(state["transports"], ["CELLULAR"])
        self.assertFalse(state["android_validated"])
        self.assertTrue(state["captive_portal"])
        self.assertTrue(state["metered"])

    def test_vpn_transport_and_exact_capability_tokens(self):
        state = skills.parse_network(dump("104", row(104, "VPN|WIFI", "INTERNET&NOT_VALIDATED")))
        self.assertEqual(state["transports"], ["VPN", "WIFI"])
        self.assertFalse(state["android_validated"])

    def test_missing_unsupported_and_ambiguous_formats_never_claim_offline_or_validated(self):
        for raw in ["Permission denied", dump("104"), dump("104", row(104, "WIFI", "VALIDATED")) + "\nActive default network: 105",
                    dump("104", row(104, "WIFI", "VALIDATED"), row(104, "CELLULAR", "VALIDATED")),
                    "Active default network: 104\nCurrent Networks:\n" + row(104, "WIFI", "VALIDATED")]:
            with self.subTest(raw=raw):
                self.assertIsNone(skills.parse_network(raw)["android_validated"])

    def test_no_system_default_is_distinct_from_unknown(self):
        self.assertEqual(skills.parse_network(dump("none"))["default_network"], "none")
        self.assertIsNone(skills.parse_network(dump("none"))["android_validated"])
        self.assertEqual(skills.parse_network("")["default_network"], "unknown")

    def test_ignores_historical_data_and_redacts_identifiers(self):
        raw = dump("104") + row(104, "WIFI", "VALIDATED")
        self.assertIsNone(skills.parse_network(raw)["android_validated"])
        raw = dump("104", row(104, "UNRECOGNIZEDPRIVATE", "INTERNET&VALIDATED"))
        report = skills.parse_network(raw)
        self.assertEqual(report["transports"], ["OTHER"])
        for secret in ["PrivateWifi", "192.0.2.10", "UNRECOGNIZEDPRIVATE", "104"]:
            self.assertNotIn(secret, json.dumps(report))

    def test_usb_bound_command_and_device_switch(self):
        with patch.object(skills, "recheck") as recheck, patch.object(
            skills, "adb", return_value=dump("104", row(104, "WIFI", "INTERNET&VALIDATED"))
        ) as adb:
            report = skills.network_status("test-device")
        adb.assert_called_once_with("-s", "test-device", "shell", "dumpsys", "connectivity")
        self.assertEqual(recheck.call_count, 2)
        self.assertEqual(report["status"], "snapshot")
        self.assertNotIn("test-device", json.dumps(report))
        with patch.object(skills, "recheck", side_effect=[None, ValueError("changed")]), patch.object(skills, "adb", return_value=""):
            with self.assertRaises(ValueError):
                skills.network_status("test-device")

    def test_mobile_settings_requires_local_confirmation(self):
        with patch.object(skills, "confirm", side_effect=ValueError("cancelled")), patch.object(skills, "adb") as adb:
            with self.assertRaises(ValueError):
                skills.open_settings("test-device", "data")
        adb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
