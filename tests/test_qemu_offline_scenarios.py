"""LAB ONLY: scenarios for a DTU without mobile service."""
import hashlib
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.testvm.fake_adb import qemu_permissive_backend as permissive
from tools.testvm.work_lab import qmux_stub

work = permissive.work
V12 = "7c573431f0a67620d473419644a83a4f4dc04b8a91bde5923c74a63ba1eaedb7"
RUNNER = Path(__file__).resolve().parents[1] / "tools/testvm/work_lab/run_scenario_lab.sh"


class OfflineScenarioTests(unittest.TestCase):
    def env(self, value):
        return work._scenario_to_lab_env("scenario", value)[0]

    def test_scenarios_switch_off_only_the_mobile_service(self):
        online = self.env("success")
        self.assertNotIn("LTE_SERVICE", online)
        self.assertEqual(online["CREDENTIAL_STUB"], "1")
        for value, service in work.OFFLINE_SCENARIOS.items():
            self.assertIn(value, work.base.MAIN_SCENARIOS)
            env = self.env(value)
            self.assertEqual(env["LTE_SERVICE"], service)
            self.assertEqual(env["CREDENTIAL_STUB"], "0")
            self.assertEqual(env["FAULT_SCENARIO"], "success")
        self.assertEqual(self.env("offline-no-network-real-timing")["OTA_TIMING_PROFILE"], "real-v34")
        self.assertNotIn("OTA_TIMING_PROFILE", self.env("offline-no-network"))
        self.assertIn("BOARD_RESUME_STATE", self.env("offline-restart-at-50-resume"))

    def nas(self, registered):
        qmi = struct.pack("<BHHH", 0, 7, 0x24, 0)
        frame = bytearray(40) + qmi
        struct.pack_into("<I", frame, 32, 3)
        return qmux_stub.build_qmi_service_response(bytes(frame), "1" * 20, "1" * 15, registered)

    def test_nas_reply_registered_and_searching(self):
        self.assertIn(bytes((1, 6, 0, 1, 1, 1, 2, 1, 8)), self.nas(True)[0])
        response, label = self.nas(False)
        self.assertEqual(response[-8:], bytes((1, 5, 0, 2, 2, 2, 0, 0)))
        self.assertIn("not-registered", label)

    def test_seed_is_the_offline_idle_tuple(self):
        with tempfile.TemporaryDirectory() as temp:
            mem = Path(temp) / "mem"
            mem.write_bytes(bytes(626000))
            real_open = os.open
            digest = mock.Mock(hexdigest=lambda: V12)
            with mock.patch.object(work, "scenario_state", lambda: {"scenario": "offline-no-data"}), \
                    mock.patch.object(work, "root_path", lambda remote: mem), \
                    mock.patch.object(hashlib, "sha256", lambda data: digest), \
                    mock.patch.object(work.os, "open", lambda path, flags: real_open(mem, flags)):
                self.assertTrue(work.seed_uninitialized_readiness(1))
            data = mem.read_bytes()
        self.assertEqual((data[624899], data[624900], data[625300]), (5, 1, 12))
        self.assertEqual(data[609976:609988], b"a5cVutQfC8x\0")

    def test_modem_info_shows_the_missing_connection(self):
        def memory(scenario, address):
            with tempfile.TemporaryDirectory() as temp, \
                    mock.patch.object(permissive, "scenario_state", lambda: {"scenario": scenario}), \
                    mock.patch.object(permissive, "_runtime_sim_home", lambda: Path(temp)), \
                    mock.patch.object(permissive, "root_path", lambda remote: Path(temp) / remote.lstrip("/")):
                return int.from_bytes(permissive._simulated_process_memory(address, 4), "little")
        mqtt_init, registration = 0x936A8, 0x981B4
        self.assertEqual((memory("success", mqtt_init), memory("success", registration)), (1, 1))
        self.assertEqual((memory("offline-no-data", mqtt_init), memory("offline-no-data", registration)), (0, 1))
        self.assertEqual((memory("offline-no-network", mqtt_init), memory("offline-no-network", registration)), (0, 2))

    def test_v10_service_has_no_offline_tuple(self):
        with mock.patch.object(work, "scenario_state", lambda: {"scenario": "offline-no-network"}):
            self.assertIsNone(work.lab_readiness_fields(
                "57b415b0143f598e81bccb9d5d5c4ee848df817b79dc1493c3cfdb6d8c96409c"))

    def test_online_scenario_keeps_the_online_tuple(self):
        with mock.patch.object(work, "scenario_state", lambda: {"scenario": "success"}):
            self.assertIs(work.lab_readiness_fields(V12), work._LAB_READINESS_TUPLES[V12])

    def test_only_the_online_tuple_marks_a_cloud_connection(self):
        # MQTT_init_signal: the updater refuses its offline mode when it is set.
        self.assertEqual(dict(work._LAB_READINESS_TUPLES[V12])[0x936A8], b"\x01\0\0\0")
        self.assertNotIn(0x936A8, dict(work._LAB_OFFLINE_READINESS_TUPLES[V12]))

    def test_runner_script_parses_and_keeps_mqtt_peer_online_only(self):
        subprocess.run(["bash", "-n", str(RUNNER)], check=True)
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn('"${MQTT_TLS_STUB:-0}" == 1 && "$LTE_SERVICE" == full', source)
        self.assertIn("--nas-registration searching", source)


if __name__ == "__main__":
    unittest.main()
