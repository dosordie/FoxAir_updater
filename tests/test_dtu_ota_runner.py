import hashlib
import json
import os
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from updater.dtu_ota.client import DtuOtaClient, RunnerClientError
from updater.dtu_ota.package import (
    DtuOtaPackage, PackageError, ota_command_bytes, shell_payload_bytes,
)
from tools.testvm.fake_adb import qemu_work_lab_backend
from tools.testvm.work_lab.rs485_fault_emulator import (
    board_software_info_frame,
    crc16_modbus,
    resolve_staged_firmware,
)
from updater.common.adb_transport import TransportError
from updater.common.firmware_manifest import FirmwareManifest


class FakeAdb:
    def __init__(self):
        self.commands = []
        self.files = {}
        self.active = ""

    def shell(self, command, check=True):
        self.commands.append((command, check))
        if command.startswith("cat '") and "/status.json'" in command:
            run_id = command.split("/runs/", 1)[1].split("/", 1)[0]
            return json.dumps({
                "schema": "foxair-dtu-ota-run-v1", "run_id": run_id,
                "state": "prepared", "phase": "dry-run-complete", "terminal": False,
                "updated_at": 1, "transfer_started": False,
                "original_service_authoritative": False, "abort_allowed": True,
                "recovery": "not-required",
                "service_restart_requested": False, "service_restart_verified": False,
                "mqtt_isolation_requested": False, "mqtt_isolated": False,
                "boot_id": "boot-test",
            })
        if "last_run_id" in command and command.startswith("cat "):
            return "run-1"
        if "active.lock/run_id" in command and command.startswith("cat "):
            return self.active
        return ""

    def push(self, local, remote):
        self.files[remote] = Path(local).read_bytes()


class DtuOtaPackageTests(unittest.TestCase):
    def make_inputs(self, root: Path):
        firmware = root / "FW3.4.bin"
        firmware.write_bytes(b"safe-test-firmware")
        hook = root / "runtime_hook"
        hook.write_text("hook")
        runner = root / "runner.sh"
        runner.write_text("runner")
        manifest = FirmwareManifest(
            schema="foxair-firmware-v1", firmware_file=firmware.name,
            software_code="82400644", display_version="V3.4", wire_version="0034",
            target_ssid="0063", size=firmware.stat().st_size,
            md5=hashlib.md5(firmware.read_bytes()).hexdigest().upper(),
            sha256=hashlib.sha256(firmware.read_bytes()).hexdigest().upper(),
            image_base="0x08050000",
        )
        return firmware, hook, runner, manifest

    def test_package_pins_every_uploaded_executable_and_command(self):
        with tempfile.TemporaryDirectory() as temp:
            firmware, hook, runner, manifest = self.make_inputs(Path(temp))
            package = DtuOtaPackage.build(
                run_id="run-1", manifest=manifest, firmware=firmware,
                hook=hook, supervisor=runner, restart_service_before_update=True,
            )
            value = package.value
            self.assertEqual(value["firmware_sha256"], manifest.sha256)
            self.assertEqual(value["command_sha256"], hashlib.sha256(ota_command_bytes(manifest)).hexdigest().upper())
            self.assertEqual(value["hook_sha256"], hashlib.sha256(hook.read_bytes()).hexdigest().upper())
            self.assertEqual(value["runner_sha256"], hashlib.sha256(runner.read_bytes()).hexdigest().upper())
            self.assertTrue(value["restart_service_before_update"])
            self.assertEqual(json.loads(package.canonical_bytes()), value)

    def test_shell_payloads_are_normalized_before_hash_and_upload(self):
        with tempfile.TemporaryDirectory() as temp:
            firmware, hook, runner, manifest = self.make_inputs(Path(temp))
            hook.write_bytes(b"#!/bin/sh\r\nset -eu\r\n")
            runner.write_bytes(b"#!/bin/sh\r\necho runner\r\n")
            manifest_path = Path(temp) / "FW3.4.json"
            manifest_path.write_text(json.dumps(asdict(manifest)), encoding="utf-8")
            adb = FakeAdb()
            client = DtuOtaClient(adb, source_root=Path(temp))
            client.hook = hook
            client.supervisor = runner
            client.prepare(
                manifest_path=manifest_path, firmware_path=firmware, run_id="lf-test",
            )
            uploaded_hook = adb.files["/data/foxair_ota_runner/runs/lf-test/payload/runtime_hook"]
            uploaded_runner = adb.files["/data/foxair_ota_runner/runs/lf-test/payload/dtu_ota_supervisor.sh"]
            self.assertNotIn(b"\r", uploaded_hook)
            self.assertNotIn(b"\r", uploaded_runner)
            package = json.loads(
                adb.files["/data/foxair_ota_runner/runs/lf-test/package.json"]
            )
            self.assertEqual(
                package["hook_sha256"], hashlib.sha256(uploaded_hook).hexdigest().upper()
            )
            self.assertEqual(
                package["runner_sha256"], hashlib.sha256(uploaded_runner).hexdigest().upper()
            )
            self.assertEqual(shell_payload_bytes(hook), uploaded_hook)

    def test_package_rejects_unsafe_target_and_bad_run_id(self):
        with tempfile.TemporaryDirectory() as temp:
            firmware, hook, runner, manifest = self.make_inputs(Path(temp))
            with self.assertRaises(PackageError):
                DtuOtaPackage.build(
                    run_id="../bad", manifest=manifest, firmware=firmware,
                    hook=hook, supervisor=runner,
                )
            package = DtuOtaPackage.build(
                run_id="ok", manifest=manifest, firmware=firmware,
                hook=hook, supervisor=runner,
            )
            package.value["target_ssid"] = "0001"
            with self.assertRaises(PackageError):
                package.validate()

    def test_status_contract_rejects_wrong_run(self):
        adb = FakeAdb()
        client = DtuOtaClient(adb)
        valid = client.status("run-1", reconcile=False)
        self.assertEqual(valid["phase"], "dry-run-complete")
        original = adb.shell

        def wrong(command, check=True):
            if command.startswith("cat '"):
                value = valid.copy()
                value["run_id"] = "other"
                return json.dumps(value)
            return original(command, check)

        adb.shell = wrong
        with self.assertRaises(RunnerClientError):
            client.status("run-1", reconcile=False)

    def test_client_uses_canonical_runner_payload_sources(self):
        client = DtuOtaClient(FakeAdb())
        self.assertEqual(
            client.supervisor,
            client.source_root / "updater/dtu_ota/payload/dtu_ota_supervisor.sh",
        )
        self.assertEqual(
            client.hook,
            client.source_root / "updater/dtu_ota/payload/phnix_ota_runtime_hook",
        )
        self.assertTrue(client.supervisor.is_file())
        self.assertTrue(client.hook.is_file())

    def test_active_run_is_independent_from_stale_last_run(self):
        adb = FakeAdb()
        client = DtuOtaClient(adb)
        self.assertIsNone(client.active_run_id())
        self.assertEqual(client.current_run_id(), "run-1")

    def test_current_prefers_plausible_active_run(self):
        adb = FakeAdb()
        adb.active = "active-2"
        client = DtuOtaClient(adb)
        self.assertEqual(client.current_run_id(), "active-2")

    def test_prepare_is_side_effect_free_while_active_run_exists(self):
        with tempfile.TemporaryDirectory() as temp:
            firmware, _, _, manifest = self.make_inputs(Path(temp))
            manifest_path = Path(temp) / "FW3.4.json"
            manifest_path.write_text(json.dumps(asdict(manifest)), encoding="utf-8")
            adb = FakeAdb()
            adb.active = "active-2"
            client = DtuOtaClient(adb)
            with self.assertRaisesRegex(RunnerClientError, "active-2"):
                client.prepare(manifest_path=manifest_path, firmware_path=firmware)
            self.assertEqual(adb.files, {})

    def test_prepare_reports_persisted_preflight_reason(self):
        with tempfile.TemporaryDirectory() as temp:
            firmware, hook, runner, manifest = self.make_inputs(Path(temp))
            manifest_path = Path(temp) / "FW3.4.json"
            manifest_path.write_text(json.dumps(asdict(manifest)), encoding="utf-8")
            adb = FakeAdb()
            original = adb.shell

            def rejected(command, check=True):
                if " preflight 'run-rejected'" in command:
                    raise TransportError("empty adb error")
                if command.startswith("cat '") and command.endswith("/status.json'"):
                    return json.dumps({
                        "schema": "foxair-dtu-ota-run-v1", "run_id": "run-rejected",
                        "state": "failed", "phase": "package-preflight", "terminal": True,
                        "updated_at": 1, "transfer_started": False,
                        "original_service_authoritative": False, "abort_allowed": True,
                        "recovery": "not-required", "reason": "package_validation_failed",
                        "service_restart_requested": False, "service_restart_verified": False,
                        "mqtt_isolation_requested": False, "mqtt_isolated": False,
                        "boot_id": "boot-test",
                        "detail": "DTU package validation failed with code 72 before any service action.",
                    })
                return original(command, check)

            adb.shell = rejected
            client = DtuOtaClient(adb, source_root=Path(temp))
            client.hook = hook
            client.supervisor = runner
            with self.assertRaisesRegex(RunnerClientError, "code 72"):
                client.prepare(
                    manifest_path=manifest_path, firmware_path=firmware,
                    run_id="run-rejected",
                )

    def test_board_peer_resolves_content_pinned_runner_firmware(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "rootfs"
            legacy = root / "data/phnix_local_ota/phnixIot_device_OTA.bin"
            staged = root / "data/foxair_ota_runner/runs/run-1/payload/firmware.bin"
            staged.parent.mkdir(parents=True)
            payload = b"new-autonomous-runner-image"
            staged.write_bytes(payload)
            actual = resolve_staged_firmware(
                str(legacy), len(payload), hashlib.md5(payload).hexdigest(),
            )
            self.assertEqual(actual, payload)

    def test_restart_at_half_preserves_only_proven_resume_state(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            data.mkdir()
            info = bytearray(220)
            info[212:216] = (145000).to_bytes(4, "little")
            info[216:220] = (289806).to_bytes(4, "little")
            (data / "phnixIot_device_OTA_INFO").write_bytes(info)
            (data / "foxair_board_ota_resume.json").write_text('{"next_block":864}')
            original = qemu_work_lab_backend.root_path
            qemu_work_lab_backend.root_path = lambda remote: root / remote.lstrip("/")
            try:
                state = {"scenario": "restart-at-50-resume"}
                self.assertTrue(qemu_work_lab_backend._resume_restart_ready(
                    "scenario", "restart-at-50-resume", state,
                ))
                self.assertFalse(qemu_work_lab_backend._resume_restart_ready(
                    "scenario", "success", state,
                ))
                (data / "foxair_board_ota_resume.json").unlink()
                self.assertFalse(qemu_work_lab_backend._resume_restart_ready(
                    "scenario", "restart-at-50-resume", state,
                ))
            finally:
                qemu_work_lab_backend.root_path = original

    def test_resume_software_info_frame_matches_live_c544_layout(self):
        frame = board_software_info_frame("0033")
        self.assertEqual(frame[:7], bytes.fromhex("63 10 C5 44 00 0D 1A"))
        self.assertEqual(frame[7:9], bytes.fromhex("00 63"))
        self.assertEqual(frame[9:17], b"82300314")
        self.assertEqual(frame[17:21], b"0000")
        self.assertEqual(frame[21:29], b"82400644")
        self.assertEqual(frame[29:33], b"0033")
        self.assertEqual(frame[-2:], crc16_modbus(frame[:-2]))

    def test_qemu_watchdog_restarts_only_after_external_service_death(self):
        with (
            mock.patch.object(qemu_work_lab_backend, "_ota_restart_blocked", return_value=False),
            mock.patch.object(qemu_work_lab_backend, "_intentional_stop_active", return_value=False),
            mock.patch.object(qemu_work_lab_backend, "_runner_prestart_netns_pid", return_value=None),
            mock.patch.object(
                qemu_work_lab_backend, "_schedule_idle_service_restart",
            ) as restart,
        ):
            observed = qemu_work_lab_backend._service_watchdog_transition((), (4100,))
            self.assertEqual(observed, (4100,))
            observed = qemu_work_lab_backend._service_watchdog_transition(observed, ())
            self.assertEqual(observed, ())
            restart.assert_called_once_with((4100,), reuse_netns_pid=None)

        # Controlled restart before an update: the replacement must come up in
        # the waiting supervisor's network namespace (its hook needs the stub).
        with (
            mock.patch.object(qemu_work_lab_backend, "_ota_restart_blocked", return_value=False),
            mock.patch.object(qemu_work_lab_backend, "_intentional_stop_active", return_value=False),
            mock.patch.object(qemu_work_lab_backend, "_runner_prestart_netns_pid", return_value=4321),
            mock.patch.object(
                qemu_work_lab_backend, "_schedule_idle_service_restart",
            ) as restart,
        ):
            qemu_work_lab_backend._service_watchdog_transition((4100,), ())
            restart.assert_called_once_with((4100,), reuse_netns_pid=4321)

        with (
            mock.patch.object(qemu_work_lab_backend, "_ota_restart_blocked", return_value=True),
            mock.patch.object(
                qemu_work_lab_backend, "_runner_recovery_restart_requested",
                return_value=False,
            ),
            mock.patch.object(
                qemu_work_lab_backend, "_schedule_idle_service_restart",
            ) as restart,
        ):
            observed = qemu_work_lab_backend._service_watchdog_transition((4150,), ())
            self.assertEqual(observed, ())
            restart.assert_not_called()

        with (
            mock.patch.object(qemu_work_lab_backend, "_ota_restart_blocked", return_value=True),
            mock.patch.object(
                qemu_work_lab_backend, "_runner_recovery_restart_requested",
                return_value=True,
            ),
            mock.patch.object(
                qemu_work_lab_backend, "_runner_recovery_netns_pid",
                return_value=4300,
            ),
            mock.patch.object(
                qemu_work_lab_backend, "_schedule_idle_service_restart",
            ) as restart,
        ):
            observed = qemu_work_lab_backend._service_watchdog_transition((), ())
            self.assertEqual(observed, ())
            restart.assert_called_once_with(
                (), resume_boot=True, reuse_netns_pid=4300,
            )

    def test_recovery_reads_status_from_exact_active_runner_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runner = root / "data/foxair_ota_runner"
            (runner / "active.lock").mkdir(parents=True)
            (runner / "active.lock/run_id").write_text("run-42\n", encoding="utf-8")
            run = runner / "runs/run-42"
            run.mkdir(parents=True)
            (run / "status.json").write_text(json.dumps({
                "terminal": False,
                "phase": "recovery-service-restart",
                "original_service_authoritative": True,
                "runner_pid": 4300,
            }), encoding="utf-8")
            with (
                mock.patch.object(
                    qemu_work_lab_backend.base, "root_path",
                    side_effect=lambda remote: root / remote.lstrip("/"),
                ),
                mock.patch.object(
                    qemu_work_lab_backend.base, "state_root", return_value=root,
                ),
            ):
                candidates = qemu_work_lab_backend._runner_status_candidates()
                self.assertEqual(candidates[0], run / "status.json")
                self.assertTrue(
                    qemu_work_lab_backend._runner_recovery_restart_requested()
                )

        qemu_work_lab_backend._INTENTIONAL_RUNNER_STOP.set()
        try:
            with mock.patch.object(
                qemu_work_lab_backend, "_schedule_idle_service_restart",
            ) as restart, mock.patch.object(
                qemu_work_lab_backend, "_ota_restart_blocked", return_value=False
            ):
                observed = qemu_work_lab_backend._service_watchdog_transition((4200,), ())
                self.assertEqual(observed, ())
                restart.assert_not_called()
        finally:
            qemu_work_lab_backend._INTENTIONAL_RUNNER_STOP.clear()

    def test_cross_process_intentional_stop_marker_blocks_watchdog(self):
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "intentional-stop"
            with mock.patch.object(
                qemu_work_lab_backend, "_intentional_stop_marker", return_value=marker
            ):
                marker.write_text(str(time.time() + 60), encoding="ascii")
                with mock.patch.object(
                    qemu_work_lab_backend, "_schedule_idle_service_restart"
                ) as restart, mock.patch.object(
                    qemu_work_lab_backend, "_ota_restart_blocked", return_value=False
                ):
                    observed = qemu_work_lab_backend._service_watchdog_transition((4100,), ())
                self.assertEqual(observed, ())
                restart.assert_not_called()

    def test_qemu_stop_removes_only_stale_lab_device_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dev = root / "dev"
            dev.mkdir(parents=True)
            with (
                mock.patch.object(qemu_work_lab_backend, "qemu_rootfs", return_value=root),
                mock.patch.object(
                    Path, "is_symlink", autospec=True,
                    side_effect=lambda path: path.name in {"ttyGS0", "smd8"},
                ),
                mock.patch.object(Path, "unlink", autospec=True) as unlink,
            ):
                qemu_work_lab_backend._remove_stale_lab_device_links()
            self.assertEqual(
                {call.args[0].name for call in unlink.call_args_list},
                {"ttyGS0", "smd8"},
            )

    def test_qemu_runner_log_is_current_run_only(self):
        backend = Path("tools/testvm/fake_adb/qemu_work_lab_backend.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('log_handle = log_path.open("wb", buffering=0)', backend)
        self.assertIn('"socat",', backend)

    def test_vm_reset_removes_fake_adb_tmp_authority_markers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "rootfs/data"
            data.mkdir(parents=True)
            (data / "phnixIot_device_OTA_INFO").write_bytes(b"old")
            (data / "phnixIot_device_statisic").write_bytes(b"stats")
            device_tmp = root / "device-tmp"
            hook = device_tmp / "phnix_ota_hook"
            hook.mkdir(parents=True)
            (hook / "transfer-started").touch()
            reboot_lock = device_tmp / "foxair-dtu-reboot.lock"
            reboot_lock.mkdir()
            unrelated = device_tmp / "keep-me"
            unrelated.write_text("untouched", encoding="utf-8")
            with (
                mock.patch.object(
                    qemu_work_lab_backend, "root_path",
                    side_effect=lambda remote: root / "rootfs" / remote.lstrip("/"),
                ),
                mock.patch.object(
                    qemu_work_lab_backend.base, "state_root", return_value=root
                ),
                mock.patch.dict(os.environ, {"FOXAIR_FAKE_ADB_TMP": str(device_tmp)}),
            ):
                qemu_work_lab_backend.reset_ota_runtime()
                qemu_work_lab_backend.reset_ota_runtime()  # repeat reset is harmless
            self.assertFalse(hook.exists())
            self.assertFalse(reboot_lock.exists())
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "untouched")

    def test_mqtt_ota_debug_offer_matches_known_original_contract(self):
        self.assertIn("ota-update", qemu_work_lab_backend.MQTT_INJECTION_KINDS)
        payload = qemu_work_lab_backend.ota_update_debug_payload()
        self.assertEqual(len(payload), 231)
        message = json.loads(payload)
        self.assertEqual(message["cmd"], "CMD_OTA")
        self.assertEqual(message["code"], "0033")
        self.assertEqual(message["param"], {
            "softwareCode": "82400644",
            "softwareVer": "V3.3",
            "ssid": "0063",
            "fileMD5": "CEB6A4BF386FF644E23E410023E74673",
            "fileSize": 287598,
            "otaFileDownloadAddr": "http://127.0.0.1:8081/phnixIot_device_OTA",
        })
        translated = qemu_work_lab_backend._scenario_to_lab_env(
            "mqtt-debug", "ota-update"
        )
        self.assertIsNotNone(translated)
        environment, label = translated
        self.assertEqual(environment["MQTT_DEBUG_MODE"], "1")
        self.assertNotIn("AUTONOMOUS_DTU_RUNNER", environment)
        self.assertEqual(label, "foxair-adb-mqtt-debug-ota-update")

    def test_mqtt_ota_v34_debug_offer_uses_known_release_metadata(self):
        self.assertIn("ota-update-v34", qemu_work_lab_backend.MQTT_INJECTION_KINDS)
        payload = qemu_work_lab_backend.ota_update_debug_payload("V3.4")
        self.assertEqual(len(payload), 231)
        message = json.loads(payload)
        self.assertEqual(message["code"], "0033")
        self.assertEqual(message["param"], {
            "softwareCode": "82400644",
            "softwareVer": "V3.4",
            "ssid": "0063",
            "fileMD5": "149A586EDE6F035B385762EA48C71605",
            "fileSize": 289806,
            "otaFileDownloadAddr": "http://127.0.0.1:8081/phnixIot_device_OTA",
        })
        environment, label = qemu_work_lab_backend._scenario_to_lab_env(
            "mqtt-debug", "ota-update-v34"
        )
        self.assertEqual(environment["MQTT_DEBUG_MODE"], "1")
        self.assertEqual(environment["FIRMWARE_HTTP_ONLY"], "1")
        self.assertEqual(environment["FIRMWARE_HTTP_SIZE"], "289806")
        self.assertEqual(
            environment["FIRMWARE_HTTP_MD5"],
            "149A586EDE6F035B385762EA48C71605",
        )
        self.assertTrue(environment["FIRMWARE_HTTP_FILE"].endswith(
            "/fixtures/phnixIot_device_OTA.v3.4"
        ) or environment["FIRMWARE_HTTP_FILE"].endswith(
            "\\fixtures\\phnixIot_device_OTA.v3.4"
        ))
        self.assertEqual(environment["RS485_USE_DOWNLOADED_CACHE"], "1")
        self.assertEqual(label, "foxair-adb-mqtt-debug-ota-update-v34")

    def test_v34_http_fixture_is_rejected_when_missing_or_wrong(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixtures = root / "fixtures"
            fixtures.mkdir()
            with mock.patch.object(qemu_work_lab_backend, "lab_root", return_value=root):
                ok, message = qemu_work_lab_backend.validate_v34_http_fixture()
                self.assertFalse(ok)
                self.assertIn("Firmware fehlt", message)
                (fixtures / qemu_work_lab_backend.V34_FIXTURE_NAME).write_bytes(b"wrong")
                ok, message = qemu_work_lab_backend.validate_v34_http_fixture()
                self.assertFalse(ok)
                self.assertIn("stimmt nicht", message)

    def test_explicit_vm_reset_removes_autonomous_runner_state(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runner = root / "data/foxair_ota_runner"
            (runner / "active.lock").mkdir(parents=True)
            (runner / "active.lock/run_id").write_text("old-run", encoding="utf-8")
            unrelated = root / "data/keep-me"
            unrelated.write_text("safe", encoding="utf-8")
            with (
                mock.patch.object(
                    qemu_work_lab_backend, "root_path",
                    side_effect=lambda remote: root / remote.lstrip("/"),
                ),
                mock.patch.object(Path, "iterdir", return_value=iter(())),
            ):
                qemu_work_lab_backend.reset_autonomous_runner_state()
            self.assertFalse(runner.exists())
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "safe")

    def test_qemu_runtime_hook_injects_inside_yield_breakpoint_commands(self):
        hook = Path("updater/dtu_ota/payload/phnix_ota_runtime_hook").read_text(encoding="utf-8")
        qemu = hook.split("SIGFPE_POLICY=nopass", 1)[1].split("else\n", 1)[0]
        commands = qemu.split("commands 1", 1)[1].split("end\n", 1)[0]
        self.assertIn('set {char[512]} 0x94ab4 = "$ESCAPED"', commands)
        self.assertIn("set \\$pc = 0x19958", commands)
        self.assertIn("continue", commands)
        self.assertIn("commands 2", qemu)

    def test_autonomous_qemu_runner_installs_arm_shell_overlay(self):
        backend = Path(
            "tools/testvm/fake_adb/qemu_work_lab_backend.py"
        ).read_text(encoding="utf-8")
        self.assertIn(
            'kind == "scenario"\n        and extra_env.get("AUTONOMOUS_DTU_RUNNER") == "1"',
            backend,
        )
        self.assertIn("shell_ok, shell_message = _ensure_rootfs_busybox()", backend)

    def test_work_qemu_provides_persisted_progress_busybox_applets(self):
        source = Path(
            "tools/testvm/fake_adb/qemu_work_lab_backend.py"
        ).read_text(encoding="utf-8")
        ensure = source.split("def _ensure_rootfs_busybox", 1)[1].split(
            "def _remove_rootfs_busybox_overlay", 1
        )[0]
        for applet in ("od", "tr", "wc"):
            self.assertIn(f'"{applet}"', ensure)

    def test_runner_p0_guards_are_persistent_and_side_effect_free(self):
        runner = Path("updater/dtu_ota/payload/dtu_ota_supervisor.sh").read_text(
            encoding="utf-8"
        )
        terminal = runner.split("terminal_result() {", 1)[1].split("guarded_result() {", 1)[0]
        guarded = runner.split("guarded_result() {", 1)[1].split("runner_identity() {", 1)[0]
        run = runner.split("run_action() {", 1)[1].split("classify_action() {", 1)[0]
        classify = runner.split("classify_action() {", 1)[1].split("ack_action() {", 1)[0]
        self.assertNotIn('write_status "$state" "$phase" true "$reason" "$detail" || true', terminal)
        self.assertNotIn("release_lock", guarded)
        self.assertNotIn("stop_http", guarded)
        self.assertLess(run.index('status_string state'), run.index("acquire_lock"))
        self.assertIn("restore_original_confirmed", run)
        authority = classify.split('if test "$TRANSFER_STARTED" = true', 1)[1].split("else", 1)[0]
        self.assertNotIn("rm -f \"$LOCK", authority)
        self.assertIn("boot_fingerprint", classify)
        self.assertIn("hook ended: hook_pid=", run)
        self.assertIn("debugger_reason=", run)

    def test_runner_status_distinguishes_requested_and_verified_flags(self):
        runner = Path("updater/dtu_ota/payload/dtu_ota_supervisor.sh").read_text(
            encoding="utf-8"
        )
        for field in (
            "service_restart_requested", "service_restart_verified",
            "mqtt_isolation_requested", "mqtt_isolated", "boot_id",
        ):
            self.assertIn(f'"{field}"', runner)
        self.assertIn("mqtt_guard_active", runner)


if __name__ == "__main__":
    unittest.main()
