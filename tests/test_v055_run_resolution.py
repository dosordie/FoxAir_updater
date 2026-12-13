"""v0.5.5 host-side 'Lauf abschließen' / 'Lauf verwerfen' against a sandbox.

The fake ADB runs every shell command locally with the runner base redirected
into a temporary directory. Process memory and the service identity are
patched; no DTU is involved and OTA_INFO is never part of the sandbox writes.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from updater.dtu_ota import run_resolution as rr
from updater.dtu_ota.build_profiles import V12

BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip() if Path("/proc/sys/kernel/random/boot_id").exists() else ""
RUN = "20261212-153529-2900"
FIELD_C36E = "1 12\n2 12\n2 6\n3 12\n5 12\n"


class FakeAdb:
    def __init__(self, root):
        self.root = root

    def shell(self, command, check=True):
        done = subprocess.run(["sh", "-c", command], capture_output=True, text=True, timeout=30)
        return done.stdout.strip()

    def push(self, local, remote):
        shutil.copyfile(local, remote)


def field_status(**changes):
    status = {
        "schema": "foxair-dtu-ota-run-v1", "run_id": RUN, "state": "running", "phase": "reboot-detected",
        "terminal": False, "progress": 100, "offset": 292986, "length": 292986, "transfer_started": True,
        "original_service_authoritative": True, "abort_allowed": False, "recovery": "required",
        "reason": "reboot_detected", "result_type": "reboot-detected", "runner_pid": 0,
        "c36e_event_count": 5, "c36e_conflict": False, "c5a8_sent": True, "boot_id": "old-boot",
        "last_transfer_uptime": 2206, "service_identity": "0:",
    }
    status.update(changes)
    return status


@unittest.skipUnless(shutil.which("sh") and os.name != "nt" and Path("/proc/self/stat").is_file()
                     and BOOT, "POSIX shell and Linux procfs required (the DTU side is Linux)")
class RunResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.base = root / "runner"
        self.hook_state = root / "hook"
        self.run_dir = self.base / "runs" / RUN
        self.run_dir.mkdir(parents=True)
        self.hook_state.mkdir()
        package = {"run_id": RUN, "firmware_size": 292986, "software_code": "82400644",
                   "wire_version": "0035", "display_version": "V3.5",
                   "expected_service_sha256": V12.service_sha256.upper()}
        (self.run_dir / "package.json").write_text(json.dumps(package))
        (self.run_dir / "package.sha256").write_text(
            hashlib.sha256((self.run_dir / "package.json").read_bytes()).hexdigest() + "\n")
        (self.run_dir / "hook-status.json.c36e").write_text(FIELD_C36E)
        self.write_status(field_status())
        (self.base / "active.lock").mkdir()
        (self.base / "active.lock/run_id").write_text(RUN + "\n")
        (self.base / "active.lock/pid").write_text("4935\n")
        self.diag = root / "diag.zip"
        self.diag.write_bytes(b"zip")
        self.ram = ("82400644", "V3.5")
        patches = [
            mock.patch.object(rr, "REMOTE_BASE", str(self.base)),
            mock.patch.object(rr, "LEGACY_HOOK_STATE", str(self.hook_state)),
            mock.patch.object(rr, "identify_adb", lambda adb: V12),
            mock.patch.object(rr, "_service_pid", lambda adb: 4242),
            mock.patch.object(rr, "read_board_identity", lambda adb, pid, profile: self.ram),
            mock.patch.object(rr, "_debugger_processes", lambda adb: []),
            mock.patch.object(rr, "dtu_operation_restored", lambda adb: True),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.adb = FakeAdb(root)

    def tearDown(self):
        self.temp.cleanup()

    def write_status(self, status):
        (self.run_dir / "status.json").write_text(json.dumps(status, separators=(",", ":")) + "\n")

    def status(self):
        return json.loads((self.run_dir / "status.json").read_text())

    def test_field_run_after_reboot_completes_with_ram_version(self):
        item = rr.assess(self.adb)
        self.assertEqual((item.evidence, item.version_source), ("c36e5-version", "ram-new-boot"))
        result = rr.complete_run(self.adb, diagnostics=self.diag)
        self.assertEqual(result["result_type"], "mainboard-success")
        status = self.status()
        self.assertEqual((status["terminal"], status["result_type"], status["state"]),
                         (True, "mainboard-success", "completed"))
        self.assertEqual(status["mainboard_evidence"], "c36e5-version")
        self.assertFalse((self.base / "active.lock").exists())
        self.assertEqual(json.loads((self.run_dir / "result.json").read_text()), status)
        self.assertEqual(json.loads((self.run_dir / "resolution.json").read_text())["action"], "complete")
        self.assertFalse(list(self.run_dir.glob(".resolve*")))
        # single-line JSON keeps the supervisor's sed parsers working
        self.assertEqual(len((self.run_dir / "status.json").read_text().splitlines()), 1)

    def test_orphaned_lock_alone_proves_nothing(self):
        # Earlier boot, no debugger, offset == length, but no C36E history
        # and no board identity: no mainboard success can be claimed.
        (self.run_dir / "hook-status.json.c36e").write_text("")
        self.write_status(field_status(c36e_event_count=0))
        self.ram = None
        item = rr.assess(self.adb)
        self.assertEqual(item.evidence, "transfer-complete")
        self.assertFalse(item.mainboard_confirmed)
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, diagnostics=self.diag)
        self.assertTrue((self.base / "active.lock").exists())
        self.assertFalse(self.status()["terminal"])

    def test_c36e5_without_version_needs_display_fallback(self):
        self.ram = ("82400644", "V2.1")
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, diagnostics=self.diag)
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, diagnostics=self.diag, display_wire="0034")
        result = rr.complete_run(self.adb, diagnostics=self.diag, display_wire="0035")
        self.assertEqual(result["version_source"], "display")

    def test_c544_substitute_without_c36e5(self):
        (self.run_dir / "hook-status.json.c36e").write_text("1 12\n2 12\n3 12\n")
        self.write_status(field_status(c36e_event_count=3))
        item = rr.assess(self.adb)
        self.assertEqual((item.evidence, item.version_source), ("c544", "ram-new-boot"))
        (self.run_dir / "hook-status.json.c36e").write_text("1 12\n3 12\n6 12\n")
        self.assertEqual(rr.assess(self.adb).evidence, "transfer-complete")

    def test_late_c36e5_is_reconciled_by_the_runs_supervisor_first(self):
        # The runner exited after C36E 3; C36E 5 arrived later and is only in
        # the history file. The run's pinned supervisor (classify) counts it.
        self.write_status(field_status(boot_id=BOOT, phase="recovery-required", c36e_event_count=4))
        self.assertEqual(rr.assess(self.adb).evidence, "transfer-complete")  # no supervisor: unchanged
        payload = self.run_dir / "payload"
        payload.mkdir()
        (payload / "dtu_ota_supervisor.sh").write_text(
            'test "$1" = classify && test "$2" = "%s" || exit 9\n'
            "sed -i 's/\"c36e_event_count\":4/\"c36e_event_count\":5/' '%s'\n"
            % (RUN, self.run_dir / "status.json"))
        item = rr.assess(self.adb)
        self.assertEqual(self.status()["c36e_event_count"], 5)
        # Same boot, unchanged service process: C36E 5 without a version proof.
        self.assertEqual((item.evidence, item.dtu_restart_allowed), ("c36e5", True))

    def test_reconcile_failure_keeps_assess_fail_closed(self):
        self.write_status(field_status(c36e_event_count=4))
        payload = self.run_dir / "payload"
        payload.mkdir()
        (payload / "dtu_ota_supervisor.sh").write_text("echo broken >&2; exit 3\n")
        self.assertEqual(rr.assess(self.adb).evidence, "transfer-complete")

    def test_only_real_hook_processes_count(self):
        hook = Path(self.temp.name) / "payload" / "runtime_hook"
        hook.parent.mkdir()
        hook.write_text("while :; do sleep 1; done\n")
        mention = subprocess.Popen(["sh", "-c", "while :; do sleep 1; done; : phnix_ota_runtime_hook runtime_hook"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(mention.wait)
        self.addCleanup(mention.kill)
        self.assertEqual(rr._hook_processes(self.adb), [])
        real = subprocess.Popen(["sh", str(hook), "run", "--status", "x"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(real.wait)
        self.addCleanup(real.kill)
        self.assertIn(str(real.pid), rr._hook_processes(self.adb))

    def test_same_boot_old_process_needs_proven_change(self):
        self.write_status(field_status(boot_id=BOOT))
        with mock.patch.object(rr, "_start_uptime", lambda adb, pid: 100):
            self.assertEqual(rr.assess(self.adb).evidence, "c36e5")
        with mock.patch.object(rr, "_start_uptime", lambda adb, pid: 3000):
            self.assertEqual(rr.assess(self.adb).version_source, "ram-new-process")

    def test_diagnostics_are_mandatory(self):
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, diagnostics=None)
        with self.assertRaises(rr.RunResolutionError):
            rr.discard_run(self.adb, diagnostics=self.diag.with_name("missing.zip"))
        self.assertTrue((self.base / "active.lock").exists())

    def test_discard_never_claims_success_and_keeps_ota_info(self):
        self.ram = None
        # Scan only the sandbox markers, not unrelated host processes.
        marker_only = rr._no_debugger_script().split("done\n", 1)[1]
        self.enterContext(mock.patch.object(rr, "_no_debugger_script", lambda: marker_only))
        result = rr.discard_run(self.adb, diagnostics=self.diag)
        status = self.status()
        self.assertEqual((status["terminal"], status["result_type"], status["state"]), (True, "discarded", "failed"))
        self.assertNotIn("board_success_confirmed", {k for k, v in status.items() if v is True})
        self.assertFalse((self.base / "active.lock").exists())
        self.assertEqual(result["result_type"], "discarded")

    def test_discard_refuses_while_debugger_or_markers_remain(self):
        with mock.patch.object(rr, "_debugger_processes", lambda adb: ["123 gdbserver --attach"]):
            with self.assertRaises(rr.RunResolutionError):
                rr.discard_run(self.adb, diagnostics=self.diag)
        self.write_status(field_status(boot_id=BOOT))
        (self.hook_state / "run.active").write_text("")
        with self.assertRaises(rr.RunResolutionError):
            rr.discard_run(self.adb, diagnostics=self.diag)
        self.assertTrue((self.base / "active.lock").exists())

    def test_ram_read_error_is_no_ram_evidence_not_a_blocker(self):
        from updater.common.phnix_modem_info import ModemInfoReadError

        def broken(adb, pid, profile):
            raise ModemInfoReadError("short read")
        with mock.patch.object(rr, "read_board_identity", broken):
            item = rr.assess(self.adb)
            self.assertEqual(item.evidence, "c36e5")
            self.assertTrue(any("kein RAM-Nachweis" in note for note in item.notes))
            self.assertTrue(item.can_discard)
            self.assertEqual(rr.assess(self.adb, display_wire="0035").evidence, "c36e5-version")
        with mock.patch.object(rr, "identify_adb", lambda adb: (_ for _ in ()).throw(ModemInfoReadError("x"))):
            self.assertEqual(rr.assess(self.adb).evidence, "c36e5")

    def test_stale_markers_without_debugger_are_archived_on_discard(self):
        self.ram = None
        self.write_status(field_status(boot_id=BOOT))
        (self.hook_state / "run.active").write_text("")
        marker_only = rr._no_debugger_script().split("done\n", 1)[1]
        self.enterContext(mock.patch.object(rr, "_no_debugger_script", lambda: marker_only))
        with mock.patch.object(rr, "_hook_processes", lambda adb: ["77 sh phnix_ota_runtime_hook"]), \
                mock.patch.object(rr, "_service_traced", lambda adb: False):
            self.assertFalse(rr.assess(self.adb).can_discard)
        with mock.patch.object(rr, "_hook_processes", lambda adb: []), \
                mock.patch.object(rr, "_service_traced", lambda adb: True):
            with self.assertRaises(rr.RunResolutionError):
                rr.discard_run(self.adb, diagnostics=self.diag)
        with mock.patch.object(rr, "_hook_processes", lambda adb: []), \
                mock.patch.object(rr, "_service_traced", lambda adb: False):
            item = rr.assess(self.adb)
            self.assertTrue(item.stale_hook_markers and item.can_discard)
            rr.discard_run(self.adb, diagnostics=self.diag)
        self.assertFalse(self.hook_state.exists())
        archived = list(self.hook_state.parent.glob("hook.stale-*"))
        self.assertEqual(len(archived), 1)
        self.assertTrue((archived[0] / "run.active").exists())
        self.assertEqual(self.status()["result_type"], "discarded")

    def test_cleanup_only_for_host_discarded_runs(self):
        with self.assertRaises(rr.RunResolutionError):
            rr.cleanup_discarded(self.adb, RUN)
        self.ram = None
        marker_only = rr._no_debugger_script().split("done\n", 1)[1]
        self.enterContext(mock.patch.object(rr, "_no_debugger_script", lambda: marker_only))
        rr.discard_run(self.adb, diagnostics=self.diag)
        (self.base / "last_run_id").write_text(RUN + "\n")
        self.assertTrue(rr.cleanup_discarded(self.adb, RUN)["cleaned"])
        self.assertFalse(self.run_dir.exists())
        self.assertFalse((self.base / "last_run_id").exists())

    def test_live_runner_or_foreign_lock_blocks(self):
        runner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)",
                                   "dtu_ota_supervisor.sh", "run", RUN])
        try:
            self.write_status(field_status(boot_id=BOOT, runner_pid=runner.pid))
            with self.assertRaises(rr.RunResolutionError):
                rr.complete_run(self.adb, diagnostics=self.diag)
        finally:
            runner.terminate()
            runner.wait(timeout=5)
        (self.base / "active.lock/run_id").write_text("other-run\n")
        self.write_status(field_status())
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, RUN, diagnostics=self.diag)

    def test_status_change_between_assess_and_apply_is_refused(self):
        # The DTU re-checks the status digest under the control lock.
        original_push = self.adb.push

        def racing_push(local, remote):
            original_push(local, remote)
            if remote.endswith(".resolve.sh"):
                self.write_status(field_status(detail="changed meanwhile"))

        self.adb.push = racing_push
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, diagnostics=self.diag)
        self.assertTrue((self.base / "active.lock").exists())
        self.assertFalse(self.status()["terminal"])
        self.assertFalse(list(self.run_dir.glob(".resolve*")))

    def test_busy_control_lock_of_a_live_action_is_respected(self):
        lock = self.run_dir / "control.lock"
        lock.mkdir()
        ticks = Path(f"/proc/{os.getpid()}/stat").read_text().split(")")[-1].split()[19]
        (lock / "owner").write_text(f"{os.getpid()}:{ticks} {BOOT}\n")
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, diagnostics=self.diag)
        self.assertTrue((self.base / "active.lock").exists())
        # A lock left by a process of an earlier boot is reaped.
        (lock / "owner").write_text(f"{os.getpid()}:{ticks} other-boot\n")
        rr.complete_run(self.adb, diagnostics=self.diag)
        self.assertFalse((self.base / "active.lock").exists())

    def test_terminal_or_tampered_package_blocks(self):
        (self.run_dir / "package.sha256").write_text("0" * 64 + "\n")
        with self.assertRaises(rr.RunResolutionError):
            rr.complete_run(self.adb, diagnostics=self.diag)
        (self.run_dir / "package.sha256").write_text(
            hashlib.sha256((self.run_dir / "package.json").read_bytes()).hexdigest() + "\n")
        self.write_status(field_status(terminal=True))
        with self.assertRaises(rr.RunResolutionError):
            rr.discard_run(self.adb, diagnostics=self.diag)


if __name__ == "__main__":
    unittest.main()


class ClientCleanupRoutingTests(unittest.TestCase):
    def test_host_discarded_runs_use_host_cleanup(self):
        from updater.dtu_ota import client as client_mod
        client = client_mod.DtuOtaClient.__new__(client_mod.DtuOtaClient)
        client.adb = object()
        calls = []
        with mock.patch.object(client_mod.DtuOtaClient, "status",
                               lambda self, run_id, reconcile=True: {"result_type": "discarded", "resolved_by": "host-discard"}), \
                mock.patch.object(rr, "cleanup_discarded", lambda adb, run_id: calls.append(run_id)), \
                mock.patch.object(client_mod.DtuOtaClient, "_lifecycle", lambda *a: calls.append("supervisor")):
            client.cleanup(RUN)
        self.assertEqual(calls, [RUN])
        with mock.patch.object(client_mod.DtuOtaClient, "status",
                               lambda self, run_id, reconcile=True: {"result_type": "success"}), \
                mock.patch.object(client_mod.DtuOtaClient, "_lifecycle", lambda *a: calls.append("supervisor")):
            client.cleanup(RUN)
        self.assertEqual(calls, [RUN, "supervisor"])


class CompletionDisplayV055Tests(unittest.TestCase):
    def test_code_72_has_plain_text(self):
        from updater.common.ota_completion_display import readiness_failure_text
        self.assertIn("neu starten", readiness_failure_text("DTU package validation failed with code 72 before any service"))
        self.assertEqual(readiness_failure_text("failed with code 73 before"), "")

    def test_three_states_and_restart_gate(self):
        from updater.common.ota_completion_display import (
            active_reboot_allowed, completion_display, display_confirmation_allowed, readiness_failure_text)
        base = {"run_id": RUN, "terminal": False, "recovery": "required", "phase": "recovery-required",
                "completion_recovery_scope": "manual", "c36e_conflict": False, "boot_id": "a",
                "observed_boot_id": "a", "board_success_reported": True, "mainboard_evidence": "c36e5",
                "dtu_restart_allowed": True, "dtu_operation_restored": False}
        self.assertTrue(active_reboot_allowed(base))
        self.assertFalse(active_reboot_allowed({**base, "dtu_restart_allowed": False, "mainboard_evidence": "c36e3"}))
        self.assertFalse(active_reboot_allowed({**base, "observed_boot_id": "b"}))
        self.assertTrue(display_confirmation_allowed({**base, "observed_boot_id": "b"}))
        states = completion_display(base)["states"]
        self.assertEqual(states["dtu_operation"], "Neustart des LTE-Modems nötig und jetzt sicher")
        done = completion_display({**base, "terminal": True, "result_type": "mainboard-success",
                                   "mainboard_evidence": "c36e5-version", "dtu_operation_restored": True})
        self.assertEqual(done["headline"], "Mainboard-Update erfolgreich.")
        self.assertEqual(done["states"]["dtu_operation"], "wiederhergestellt")
        self.assertIn("Debugger", readiness_failure_text("validation failed with code 140 before"))
        self.assertEqual(readiness_failure_text("failed with code 66 before"), "")
