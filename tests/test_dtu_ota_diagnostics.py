import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from updater.dtu_ota.diagnostics import create_bundle, redact_text


class FakeAdb:
    def __init__(self):
        ota_info = bytearray(b"\0" * 220)
        ota_info[212:216] = (287598).to_bytes(4, "little")
        ota_info[216:220] = (287598).to_bytes(4, "little")
        self.files = {
            "/data/foxair_ota_runner/last_run_id": b"run-42\n",
            "/data/foxair_ota_runner/runs/run-42/status.json": b'{"state":"completed","deviceCode":"860147058259753"}\n',
            "/data/foxair_ota_runner/runs/run-42/runner.log": b"service restart verified\n",
            "/data/foxair_ota_runner/runs/run-42/package.json": b'{"firmware_file":"firmware.bin"}\n',
            "/data/foxair_ota_runner/runs/run-42/state/OTA_INFO": b"RUN-BACKUP-MUST-NOT-BE-INCLUDED",
            "/data/foxair_ota_runner/runs/run-42/payload/firmware.bin": b"FIRMWARE-MUST-NOT-BE-INCLUDED",
            "/data/phnixIot_device_OTA_INFO": bytes(ota_info),
            "/tmp/phnix_ota_hook/gdb.log": b"Program received signal SIGSEGV\n",
            "/tmp/phnix_ota_hook/gdbserver.log": b"Remote debugging from host 127.0.0.1\n",
        }

    def shell(self, command, check=True):
        if command.startswith("cat /data/foxair_ota_runner/active.lock/run_id"):
            return ""
        if command.startswith("cat /data/foxair_ota_runner/last_run_id"):
            return "run-42"
        if command.startswith("ls -1 '/data/foxair_ota_runner/runs'"):
            return "run-42"
        if command.startswith("if [ -f '"):
            remote = command.split("'", 2)[1]
            return "PRESENT" if remote in self.files else "ABSENT"
        if "=== /proc/meminfo ===" in command:
            return (
                "=== capture ===\n"
                "service_pid=123\n"
                "=== /proc/loadavg ===\n0.10 0.20 0.30 1/40 123\n"
                "=== /proc/meminfo ===\nMemTotal: 162040 kB\nMemAvailable: 101088 kB\n"
                "=== ps ===\n123 root phnixIot4G\n"
                "=== /proc/123/status ===\nState:\tZ (zombie)\n"
                "=== dmesg tail (last 400 lines) ===\nno oom killer entry\n"
            )
        if "boot_id=$(" in command:
            return (
                "boot_id=test-boot\n"
                "uptime=123.00 45.00\n"
                "loadavg=0.10 0.20 0.30 1/40 123\n"
                "mem_total_kb=162040\n"
                "mem_free_kb=42016\n"
                "mem_available_kb=101088\n"
                "service_pids=123\n"
                "service_state=Z (zombie)\n"
                "service_tracer_pid=0\n"
            )
        return ""

    def read_file(self, remote):
        return self.files[remote]


class NoRunFakeAdb:
    """Represents a DTU after automatic ACK/cleanup removed the runner state."""

    def shell(self, command, check=True):
        if command.startswith("cat /data/foxair_ota_runner/active.lock/run_id"):
            return ""
        if command.startswith("cat /data/foxair_ota_runner/last_run_id"):
            return ""
        return ""


class SameDayFakeAdb(FakeAdb):
    RUN1 = "20260902-140000-0001"
    RUN2 = "20260902-145000-0002"
    OLD = "20260901-230000-0003"

    def __init__(self):
        super().__init__()
        self.files = {
            "/data/foxair_ota_runner/last_run_id": (self.RUN2 + "\n").encode(),
            f"/data/foxair_ota_runner/runs/{self.RUN1}/status.json": b'{"state":"failed"}\n',
            f"/data/foxair_ota_runner/runs/{self.RUN1}/runner.log": b"first attempt\n",
            f"/data/foxair_ota_runner/runs/{self.RUN2}/status.json": b'{"state":"completed"}\n',
            f"/data/foxair_ota_runner/runs/{self.RUN2}/runner.log": b"second attempt\n",
            f"/data/foxair_ota_runner/runs/{self.OLD}/status.json": b'{"state":"old"}\n',
        }

    def shell(self, command, check=True):
        if command.startswith("cat /data/foxair_ota_runner/active.lock/run_id"):
            return ""
        if command.startswith("cat /data/foxair_ota_runner/last_run_id"):
            return self.RUN2
        if command.startswith("ls -1 '/data/foxair_ota_runner/runs'"):
            return "\n".join((self.OLD, self.RUN2, self.RUN1))
        if command.startswith("if [ -f '"):
            remote = command.split("'", 2)[1]
            return "PRESENT" if remote in self.files else "ABSENT"
        if "=== /proc/meminfo ===" in command:
            return "=== /proc/meminfo ===\nMemAvailable: 100000 kB\n"
        if "boot_id=$(" in command:
            return "boot_id=test-boot\nservice_pids=123\nservice_tracer_pid=0"
        return ""


class DiagnosticBundleTests(unittest.TestCase):
    def test_redaction_masks_known_cloud_and_device_identifiers(self):
        text = 'device_secret=abc123 productKey:key123 IMEI:860147058259753 ccid=89330112407972705790'
        value = redact_text(text)
        self.assertNotIn("abc123", value)
        self.assertNotIn("key123", value)
        self.assertNotIn("860147058259753", value)
        self.assertNotIn("89330112407972705790", value)

    def test_redaction_keeps_procfs_kernel_values_but_not_identifiers(self):
        # Issue #71 forensics: signal masks, kernel stack addresses and
        # /proc/<pid>/stat counters must survive, as written by the supervisor
        # ("  SigBlk: ...", "    status SigBlk:\t...") and the runtime snapshot.
        kept = (
            "SigPnd:\t0000000000000000",
            "  SigBlk: 0000000000000000",
            "    status ShdPnd:\t0000000000000000",
            "CapBnd:\t0000003fffffffff",
            "stack [<0000000000000000>] ptrace_stop+0x1a4/0x220",
            "    stack [<00000000>] do_signal_stop+0x9c/0x1f0",
            "15548 (phnixIot4G) t 1 1 1 0 -1 1077936448 123 0 0 0 0 0 0 0 20 0 13 0 4096 112832512 1321 4294967295 1234567890123456",
            "    stat 15817 (phnixIot4G) S 1 1 1 0 -1 1077936448 9 0 0 0 0 0 0 0 20 0 13 0 4096 1 1 4294967295 1234567890123456",
        )
        for line in kept:
            with self.subTest(line=line):
                self.assertEqual(redact_text(line + "\n"), line + "\n")
        # Identifiers stay redacted, including look-alikes of the exempt forms.
        leaked = (
            "SigBlk:\t860147058259753",            # 15 digits: not a 16-hex mask
            "[15:33:01] SigBlk: 8601470582597531",  # free text before the label
            "SigBlk: 8601470582597531 imei",        # trailing text after the mask
            "deviceCode 8601470582597531",
            "[<8601470582597531>] free text",       # no kernel symbol+offset/size after it
            "123 (86014705825975312) S 1",          # ID hidden in an over-long comm
            "stat: 123 (x) S 1 imei 860147058259753",
        )
        for line in leaked:
            with self.subTest(line=line):
                self.assertIn("<REDACTED-ID>", redact_text(line))

    def test_bundle_uses_whitelist_and_includes_original_ota_info(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            host_log = root / "gui.log"
            host_log.write_text('deviceCode:860147058259753\nGUI line\n', encoding="utf-8")
            output = root / "diag.zip"
            result = create_bundle(FakeAdb(), output, host_log=host_log, app_version="0.4.0")
            self.assertTrue(result["ok"])
            with zipfile.ZipFile(output) as archive:
                names = set(archive.namelist())
                self.assertIn("dtu-run/status.json", names)
                self.assertIn("dtu-run/runner.log", names)
                self.assertIn("host/foxair-updater.log", names)
                self.assertIn("diagnostic_manifest.json", names)
                self.assertIn("dtu-state/phnixIot_device_OTA_INFO", names)
                self.assertIn("dtu-state/phnixIot_device_OTA_INFO.json", names)
                self.assertIn("dtu-state/runtime/gdb.log", names)
                self.assertIn("dtu-state/runtime/gdbserver.log", names)
                self.assertIn("dtu-state/runtime_snapshot.txt", names)
                self.assertNotIn("dtu-run/state/OTA_INFO", names)
                self.assertNotIn("dtu-run/payload/firmware.bin", names)
                self.assertEqual(len(archive.read("dtu-state/phnixIot_device_OTA_INFO")), 220)
                ota_summary = json.loads(archive.read("dtu-state/phnixIot_device_OTA_INFO.json"))
                self.assertEqual(ota_summary["board_offset"], 287598)
                self.assertEqual(ota_summary["board_down_cnt"], 287598)
                self.assertIn(
                    "Program received signal SIGSEGV",
                    archive.read("dtu-state/runtime/gdb.log").decode("utf-8"),
                )
                runtime_snapshot = archive.read("dtu-state/runtime_snapshot.txt").decode("utf-8")
                self.assertIn("MemAvailable: 101088 kB", runtime_snapshot)
                self.assertIn("State:\tZ (zombie)", runtime_snapshot)
                combined = "\n".join(
                    archive.read(name).decode("utf-8", errors="replace")
                    for name in names
                    if name.endswith((".json", ".log", ".txt"))
                )
                self.assertNotIn("860147058259753", combined)
                manifest = json.loads(archive.read("diagnostic_manifest.json"))
                self.assertFalse(manifest["privacy"]["firmware_included"])
                self.assertTrue(manifest["privacy"]["ota_info_binary_included"])
                self.assertFalse(manifest["privacy"]["statistics_binary_included"])

    def test_bundle_collects_all_runner_attempts_and_host_logs_from_same_day(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            log_dir = root / "Logs"
            log_dir.mkdir()
            (log_dir / "FoxAir_Update_20260902-140001.log").write_text("host first\n", encoding="utf-8")
            (log_dir / "FoxAir_Update_20260902-145001_LTE.log").write_text("host second\n", encoding="utf-8")
            (log_dir / "FoxAir_Update_20260901-230001.log").write_text("old host\n", encoding="utf-8")
            output = root / "diag.zip"
            result = create_bundle(
                SameDayFakeAdb(), output, host_log_dir=log_dir, app_version="0.4.0"
            )
            self.assertEqual(result["run_ids"], [SameDayFakeAdb.RUN1, SameDayFakeAdb.RUN2])
            self.assertEqual(len(result["host_logs"]), 2)
            with zipfile.ZipFile(output) as archive:
                names = set(archive.namelist())
                self.assertIn(f"dtu-runs/{SameDayFakeAdb.RUN1}/runner.log", names)
                self.assertIn(f"dtu-runs/{SameDayFakeAdb.RUN2}/runner.log", names)
                self.assertNotIn(f"dtu-runs/{SameDayFakeAdb.OLD}/status.json", names)
                self.assertIn("host/day/FoxAir_Update_20260902-140001.log", names)
                self.assertIn("host/day/FoxAir_Update_20260902-145001_LTE.log", names)
                self.assertNotIn("host/day/FoxAir_Update_20260901-230001.log", names)
                manifest = json.loads(archive.read("diagnostic_manifest.json"))
                self.assertEqual(manifest["schema"], "foxair-diagnostic-bundle-v2")
                self.assertEqual(manifest["run_day"], "20260902")
                self.assertEqual(manifest["run_ids"], [SameDayFakeAdb.RUN1, SameDayFakeAdb.RUN2])
                self.assertFalse(manifest["privacy"]["ota_info_binary_included"])

    def test_bundle_can_be_recreated_repeatedly_after_remote_run_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            log_dir = root / "Logs"
            log_dir.mkdir()
            run_id = "20260902-172931-6400"
            saved = log_dir / f"FoxAir_DTU_Logs_{run_id}.zip"
            with zipfile.ZipFile(saved, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("dtu-run/runner.log", "same-version complete\n")
                archive.writestr(
                    "diagnostic_manifest.json",
                    json.dumps({
                        "schema": "foxair-diagnostic-bundle-v2",
                        "run_id": run_id,
                        "run_day": "20260902",
                        "run_ids": [run_id],
                        "privacy": {
                            "firmware_included": False,
                            "ota_info_binary_included": False,
                            "statistics_binary_included": False,
                            "text_redaction_applied": True,
                        },
                    }),
                )
            (log_dir / "FoxAir_Update_20260902-172931.log").write_text(
                "automatic cleanup complete\n", encoding="utf-8"
            )
            host_log = root / "current-gui.log"
            host_log.write_text("manual diagnostic click\n", encoding="utf-8")

            first = root / "diag-1.zip"
            second = root / "diag-2.zip"
            result1 = create_bundle(
                NoRunFakeAdb(), first, host_log=host_log,
                host_log_dir=log_dir, app_version="0.4.0"
            )
            result2 = create_bundle(
                NoRunFakeAdb(), second, host_log=host_log,
                host_log_dir=log_dir, app_version="0.4.0"
            )

            for result, output in ((result1, first), (result2, second)):
                self.assertTrue(result["ok"])
                self.assertEqual(result["source"], "saved-local-dtu-archive")
                self.assertEqual(result["run_id"], run_id)
                with zipfile.ZipFile(output) as archive:
                    names = set(archive.namelist())
                    self.assertIn("dtu-run/runner.log", names)
                    self.assertIn("host/foxair-updater.log", names)
                    self.assertIn("host/day/FoxAir_Update_20260902-172931.log", names)
                    manifest = json.loads(archive.read("diagnostic_manifest.json"))
                    self.assertEqual(manifest["source"], "saved-local-dtu-archive")
                    self.assertEqual(manifest["run_id"], run_id)
                    self.assertFalse(manifest["privacy"]["ota_info_binary_included"])

    def test_bundle_without_dtu_or_saved_archive_still_saves_local_logs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            log_dir = root / "Logs"
            log_dir.mkdir()
            from datetime import datetime
            today = datetime.now().strftime("%Y%m%d")
            (log_dir / f"FoxAir_Update_{today}-101500.log").write_text(
                "backup failed: device 860147058259753 not found\n", encoding="utf-8"
            )
            host_log = root / "current-gui.log"
            host_log.write_text("manual diagnostic click without adb\n", encoding="utf-8")
            output = root / "diag.zip"

            result = create_bundle(
                NoRunFakeAdb(), output, host_log=host_log,
                host_log_dir=log_dir, app_version="0.6.0"
            )

            self.assertTrue(result["ok"])
            self.assertEqual(result["source"], "host-only")
            self.assertFalse(result["dtu_data_included"])
            self.assertEqual(result["run_ids"], [])
            with zipfile.ZipFile(output) as archive:
                names = set(archive.namelist())
                self.assertIn("host/foxair-updater.log", names)
                self.assertIn(f"host/day/FoxAir_Update_{today}-101500.log", names)
                self.assertFalse(any(name.startswith("dtu-") for name in names))
                day_log = archive.read(f"host/day/FoxAir_Update_{today}-101500.log").decode()
                self.assertNotIn("860147058259753", day_log)
                manifest = json.loads(archive.read("diagnostic_manifest.json"))
                self.assertEqual(manifest["source"], "host-only")
                self.assertFalse(manifest["dtu_data_included"])

    def test_explicit_run_id_never_falls_back_to_local_only_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(RuntimeError):
                create_bundle(NoRunFakeAdb(), root / "diag.zip", run_id="bad id!", host_log_dir=root)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/self/task").is_dir() and shutil.which("sh"),
                     "Linux procfs required")
class RuntimeSnapshotThreadTests(unittest.TestCase):
    def test_runtime_snapshot_dumps_every_thread_of_gdb_and_gdbserver(self):
        from updater.dtu_ota.diagnostics import runtime_snapshot

        with tempfile.TemporaryDirectory() as temp:
            gdb_stand_in = subprocess.Popen(["sleep", "30"])
            server_stand_in = subprocess.Popen(["sleep", "30"])
            try:
                Path(temp, "gdb.pid").write_text(f"{gdb_stand_in.pid}\n")
                Path(temp, "gdbserver.pid").write_text(f"{server_stand_in.pid}\n")

                class LocalAdb:
                    def shell(self, command, check=False):
                        command = command.replace("/tmp/phnix_ota_hook/", temp + "/")
                        return subprocess.run(["sh", "-c", command], capture_output=True, text=True, timeout=30).stdout

                out = runtime_snapshot(LocalAdb())
            finally:
                gdb_stand_in.kill(); server_stand_in.kill()
                gdb_stand_in.wait(); server_stand_in.wait()
        for role, proc in (("gdb", gdb_stand_in), ("gdbserver", server_stand_in)):
            self.assertIn(f"=== threads {role} pid={proc.pid} ===", out)
            self.assertIn(f"--- {role} pid={proc.pid} tid={proc.pid} ---", out)
        self.assertRegex(out, r"wchan: [^\n]*\nsyscall: [^\n]*\nstat: \d+ \(sleep\) ")
        self.assertRegex(out, r"\nSigBlk:\s+[0-9a-f]{16}\n")

    def test_snapshots_find_the_service_without_pidof(self):
        from updater.dtu_ota.diagnostics import runtime_snapshot, system_snapshot

        class LocalAdb:
            def shell(self, command, check=False):
                return subprocess.run(["sh", "-c", command], capture_output=True, text=True, timeout=30).stdout

        with tempfile.TemporaryDirectory() as temp:
            stand_in = Path(temp, "phnixIot4G")
            stand_in.symlink_to(shutil.which("sleep"))
            service = subprocess.Popen(["sleep", "30"], executable=str(stand_in))
            try:
                system = system_snapshot(LocalAdb())
                runtime = runtime_snapshot(LocalAdb())
            finally:
                service.kill()
                service.wait()
        self.assertRegex(system, rf"(?m)^service_pids=.*\b{service.pid}\b")
        self.assertRegex(system, r"(?m)^service_threads=1$")
        self.assertRegex(runtime, r"(?m)^service_pid=\d+$")
        self.assertIn(f"=== threads service pid={service.pid} ===", runtime)


class WatchdogCountTests(unittest.TestCase):
    """The vendor watchdog kills the service when "ps aux" shows its name too often."""

    def test_diagnostic_commands_never_show_the_service_name(self):
        from updater.common.dtu_device_diagnostics import read_dtu_diagnostics
        from updater.dtu_ota.build_profiles import SERVICE_SHA256_COMMAND

        commands = []

        class RecordingAdb(FakeAdb):
            def shell(self, command, check=True):
                commands.append(command)
                return super().shell(command, check)

        adb = RecordingAdb()
        with tempfile.TemporaryDirectory() as temp:
            create_bundle(adb, Path(temp) / "diag.zip")
        read_dtu_diagnostics(adb)
        self.assertIn(SERVICE_SHA256_COMMAND, commands)
        self.assertTrue(any("=== /proc/meminfo ===" in command for command in commands))
        for command in commands:
            self.assertNotIn("phnixIot4G", command)
