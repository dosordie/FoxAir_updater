import subprocess
import unittest
from unittest.mock import patch

from updater.common.dtu_reboot import reboot_idle_dtu, completion_reboot_script
from updater.dtu_ota.build_profiles import V12


class RebootTests(unittest.TestCase):
    def test_completion_check_is_inside_the_remote_reservation_and_never_starts_ota(self):
        script = completion_reboot_script("run-71")
        self.assertLess(script.index('mkdir "$lock"'), script.index("reboot-check run-71"))
        self.assertLess(script.index("reboot-check run-71"), script.index("echo FOXAIR_REBOOT_REQUESTED"))
        self.assertNotIn(" start ", script)
        with self.assertRaises(ValueError):
            completion_reboot_script("run;reboot")

    def test_completion_reconnect_closes_the_original_run_only(self):
        def result(value="", code=0):
            return subprocess.CompletedProcess([], code, value, "")
        responses = [
            result("List of devices attached\nDTU123 device\n"),
            result(V12.service_sha256),
            result("11111111-2222-3333-4444-555555555555"),
            result("FOXAIR_REBOOT_REQUESTED\n", 1),  # adbd disappeared after accepting reboot
            result("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
            result(), result(V12.service_sha256), result(),
        ]
        with patch("updater.common.dtu_reboot.subprocess.run", side_effect=responses) as run, patch("updater.common.dtu_reboot.time.sleep"):
            message = reboot_idle_dtu("adb", None, run_id="run-71")
            self.assertIn("Ursprünglicher Updatevorgang abgeschlossen", message)
            self.assertIn("reboot-complete run-71", run.call_args.args[0][-1])
            self.assertTrue(all(call.args[0][:3] == ["adb", "-s", "DTU123"] for call in run.call_args_list[1:]))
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
