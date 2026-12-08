import subprocess
import unittest
from unittest.mock import patch

from updater.common.dtu_reboot import reboot_idle_dtu
from updater.dtu_ota.build_profiles import V12


class RebootTests(unittest.TestCase):
    def test_multiple_devices_are_rejected_before_any_shell_command(self):
        with patch("updater.common.dtu_reboot.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "List of devices attached\na device\nb device\n", "")
            with self.assertRaises(RuntimeError):
                reboot_idle_dtu("adb", None)
            self.assertEqual(run.call_count, 1)

    def test_active_update_denial_keeps_selected_serial_and_never_reconnects(self):
        responses = [
            subprocess.CompletedProcess([], 0, "List of devices attached\nDTU123 device\n", ""),
            subprocess.CompletedProcess([], 0, V12.service_sha256, ""),
            subprocess.CompletedProcess([], 0, "11111111-2222-3333-4444-555555555555", ""),
            subprocess.CompletedProcess([], 72, "", ""),
        ]
        with patch("updater.common.dtu_reboot.subprocess.run", side_effect=responses) as run:
            with self.assertRaises(RuntimeError):
                reboot_idle_dtu("adb", None)
            self.assertEqual(run.call_count, 4)
            for call in run.call_args_list[1:]:
                self.assertEqual(call.args[0][:3], ["adb", "-s", "DTU123"])
