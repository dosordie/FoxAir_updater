"""Issue #71: late hook completion after a completion guard, executed for real.

Each case runs an UNMODIFIED-logic copy of the real DTU supervisor (V1.2 and
V1.0) as its own process via ``classify``/``confirm-display``. Only absolute
device paths and the pinned service hash/address constants are redirected
into a sandbox. Status parsing/writing, package/hash identity, run lock,
control lock, /proc process identity and /proc/PID/mem board-step reads are
the real supervisor code. A stand-in process named ``phnixIot4G`` holds the
board-step byte in its own memory.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT / "updater/dtu_ota/payload"
VARIANTS = {
    "v12": (PAYLOAD / "dtu_ota_supervisor.sh", "af4dcae12639bedce833ee5efa5da009777b6319", "625300"),
    "v10": (PAYLOAD / "dtu_ota_supervisor_v10.sh", "d25ea21f8c4edc95c820c570da4a3399d8bd1cbc", "1217276"),
}
RUN_ID = "issue71-late-01"
SERVICE_STAND_IN = """
import ctypes, sys, time
# Yama ptrace_scope=1 (e.g. GitHub Ubuntu runners, non-root) only lets the
# parent read /proc/PID/mem; the supervisor is a sibling. On the DTU it runs
# as root. PR_SET_PTRACER = 0x59616d61, PR_SET_PTRACER_ANY = -1.
try:
    ctypes.CDLL(None, use_errno=True).prctl(0x59616d61, ctypes.c_ulong(-1 & 0xFFFFFFFFFFFFFFFF), 0, 0, 0)
except (OSError, AttributeError):
    pass
step = ctypes.create_string_buffer(bytes([int(sys.argv[1])]) * 16)
print(ctypes.addressof(step), flush=True)
time.sleep(600)
"""


def boot_fingerprint():
    return Path("/proc/sys/kernel/random/boot_id").read_text().replace("\n", "").replace(" ", "")


def start_ticks(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest().upper()


@unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/self/mem").exists()
                     and shutil.which("pidof") and shutil.which("sha256sum")
                     and Path("/proc/sys/kernel/random/boot_id").exists(),
                     "Linux procfs, pidof and sha256sum required for the real supervisor sandbox")
class LateFinalizeSandboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="issue71-late-"))
        self.processes = []
        # A process whose name and argv[0] are "phnixIot4G" (pidof match).
        stand_in = self.temp / "bin" / "phnixIot4G"
        stand_in.parent.mkdir()
        stand_in.symlink_to(os.path.realpath(sys.executable))
        script = self.temp / "bin" / "service_stand_in.py"
        script.write_text(SERVICE_STAND_IN)
        self.service = self.spawn([str(stand_in), "-I", str(script), "12"], stdout=subprocess.PIPE)
        self.step_addr = int(self.service.stdout.readline())
        self.watchdog = self.spawn(["sleep", "600"])

    def tearDown(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.wait()
            if process.stdout:
                process.stdout.close()
        shutil.rmtree(self.temp, ignore_errors=True)

    def spawn(self, argv, **kwargs):
        process = subprocess.Popen(argv, **kwargs)
        self.processes.append(process)
        return process

    def dead_pid(self):
        process = subprocess.Popen(["true"])
        process.wait()
        return process.pid

    def set_step(self, value):
        with open(f"/proc/{self.service.pid}/mem", "r+b", buffering=0) as mem:
            mem.seek(self.step_addr)
            mem.write(bytes([value]) * 16)

    # ------------------------------------------------------------------ fixture
    def build(self, variant, **overrides):
        source, build_id, step_addr = VARIANTS[variant]
        root = self.temp / variant
        if root.exists():
            shutil.rmtree(root)
        base = root / "base"
        run_dir = base / "runs" / RUN_ID
        payload = run_dir / "payload"
        runtime = root / "hookrt"
        payload.mkdir(parents=True)
        runtime.mkdir()
        service_file = root / "phnixIot4G.bin"
        service_file.write_bytes(b"pinned original service fixture")
        text = source.read_text()
        replacements = {
            "BASE=/data/foxair_ota_runner": f"BASE={base}",
            "SERVICE=/data/phnixIot4G\n": f"SERVICE={service_file}\n",
            "HOOK_RUNTIME=/tmp/phnix_ota_hook": f"HOOK_RUNTIME={runtime}",
            f"BOARD_OTA_STEP_ADDR={step_addr}\n": f"BOARD_OTA_STEP_ADDR={self.step_addr}\n",
            "/data/phnixIot4G.tls-lab": str(root / "absent-tls-lab-marker"),
            "/tmp/foxair-dtu-reboot.lock": str(root / "reboot.lock"),
        }
        for old, new in replacements.items():
            self.assertIn(old, text)
            text = text.replace(old, new)
        fixed = [line for line in text.splitlines() if line.startswith("EXPECTED_SERVICE_FIXED=")][0]
        text = text.replace(fixed, "EXPECTED_SERVICE_FIXED=" + sha(service_file))
        supervisor = payload / "dtu_ota_supervisor.sh"
        supervisor.write_text(text)
        hook = payload / "runtime_hook"
        hook.write_text("#!/bin/sh\n# hook fixture\n")
        package = {
            "schema": "foxair-dtu-ota-package-v1", "run_id": RUN_ID,
            "expected_service_sha256": sha(service_file), "expected_service_build_id": build_id,
            "hook_sha256": sha(hook), "runner_sha256": sha(supervisor),
            "wire_version": "0035", "software_code": "82400644", "target_ssid": "0063",
            "firmware_size": 292986,
        }
        (run_dir / "package.json").write_text(json.dumps(package, separators=(",", ":")) + "\n")
        (run_dir / "package.sha256").write_text(sha(run_dir / "package.json") + "\n")
        lock = base / "active.lock"
        lock.mkdir()
        (lock / "run_id").write_text(RUN_ID + "\n")
        (lock / "pid").write_text(f"{self.dead_pid()}\n")
        hook_pid = overrides.pop("hook_pid", self.dead_pid())
        status = {
            "schema": "foxair-dtu-ota-run-v1", "run_id": RUN_ID, "state": "running",
            "phase": "recovery-required", "terminal": False, "progress": 99, "offset": 292824,
            "length": 292986, "transfer_started": True, "original_service_authoritative": True,
            "abort_allowed": False, "recovery": "required", "recovery_attempts": 0,
            "reason": "board_completion_timeout", "result_type": "recovery-required",
            "runner_pid": self.dead_pid(), "hook_pid": hook_pid, "service_pid": self.service.pid,
            "boot_id": boot_fingerprint(), "board_ota_step": 12, "c36e_seen": True,
            "c36e_status": 5, "c36e_last_status": 5, "c36e_event_count": 2,
            "board_success_reported": True, "board_success_report_step": 12,
            "c36e_conflict": False, "c5a8_sent": True, "board_success_confirmed": False,
            "cleanup_confirmed": False, "package_sha256": sha(run_dir / "package.json"),
            "service_identity": f"{self.service.pid}:{start_ticks(self.service.pid)}",
        }
        status.update(overrides.pop("status", {}))
        (run_dir / "status.json").write_text(json.dumps(status, separators=(",", ":")) + "\n")
        (run_dir / "hook-status.json").write_text(overrides.pop(
            "hook_status", '{"phase":"success","terminal":true,"board_ota_step":12}') + "\n")
        (run_dir / "hook-status.json.c36e").write_text(overrides.pop("c36e", "1 12\n5 12\n"))
        exit_record = overrides.pop("exit_record", f"0 {hook_pid}\n")
        if exit_record is not None:
            (run_dir / "hook-status.json.exit").write_text(exit_record)
        guard = overrides.pop("guard", "board_completion_timeout\n")
        if guard is not None:
            (run_dir / "completion-guard").write_text(guard)
        (runtime / "watchdogs.pids").write_text(f"{self.watchdog.pid}\n")
        self.assertEqual(overrides, {})
        return run_dir

    def run_action(self, run_dir, action="classify", *extra, env=None, background=False):
        argv = ["sh", str(run_dir / "payload/dtu_ota_supervisor.sh"), action, RUN_ID, *extra]
        if background:
            return self.spawn(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return subprocess.run(argv, capture_output=True, text=True, timeout=60, env=env)

    def status(self, run_dir):
        return json.loads((run_dir / "status.json").read_text())

    def assert_finalized(self, run_dir, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        status = self.status(run_dir)
        self.assertIs(status["terminal"], True, status)
        self.assertEqual(status["result_type"], "success")
        self.assertIs(status["cleanup_confirmed"], True)
        self.assertIs(status["board_success_confirmed"], True)
        self.assertEqual(json.loads((run_dir / "result.json").read_text())["result_type"], "success")
        self.assertFalse((run_dir.parents[1] / "active.lock").exists())
        self.assertFalse((run_dir / "control.lock").exists())

    def assert_retained(self, run_dir, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        status = self.status(run_dir)
        self.assertIs(status["terminal"], False, status)
        self.assertEqual(status["phase"], "recovery-required")
        self.assertFalse((run_dir / "result.json").exists())
        self.assertTrue((run_dir.parents[1] / "active.lock").is_dir())
        self.assertFalse((run_dir / "control.lock").exists())

    # -------------------------------------------------------------------- cases
    def test_late_regular_hook_completion_is_finalized_with_both_runners(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant)
                hook_pid = self.status(run_dir)["hook_pid"]
                self.assert_finalized(run_dir, self.run_action(run_dir))
                status = self.status(run_dir)
                self.assertEqual(status["hook_pid"], hook_pid)
                self.assertEqual(status["service_pid"], self.service.pid)

    def test_tracing_guard_reason_is_also_eligible(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant, guard="debugger_tracing_stalled\n")
                self.assert_finalized(run_dir, self.run_action(run_dir))

    def test_late_evidence_update_preserves_hook_and_service_identity(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                # First poll: hook still unfinished (no exit proof) but a delayed
                # C36E5 arrives and is persisted by classify itself.
                run_dir = self.build(variant, exit_record=None, c36e="1 12\n5 12\n",
                                     status={"c36e_event_count": 1, "c36e_last_status": 1,
                                             "c36e_status": 1, "board_success_reported": False})
                before = self.status(run_dir)
                self.assert_retained(run_dir, self.run_action(run_dir))
                after = self.status(run_dir)
                self.assertEqual(after["reason"], "completion_evidence_updated")
                self.assertEqual(after["c36e_event_count"], 2)
                self.assertIs(after["board_success_reported"], True)
                for key in ("hook_pid", "service_pid", "service_identity", "boot_id"):
                    self.assertEqual(after[key], before[key], key)
                # Second poll: the same hook has now exited regularly.
                (run_dir / "hook-status.json.exit").write_text(f"0 {before['hook_pid']}\n")
                self.assert_finalized(run_dir, self.run_action(run_dir))

    def test_phnix_pid_change_blocks_and_is_not_masked_by_evidence_updates(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                original = self.dead_pid()
                run_dir = self.build(variant, c36e="1 12\n5 12\n5 12\n", status={
                    "service_pid": original, "service_identity": f"{original}:12345"})
                self.assert_retained(run_dir, self.run_action(run_dir))
                status = self.status(run_dir)
                self.assertEqual(status["reason"], "completion_evidence_updated")
                self.assertEqual(status["service_pid"], original)
                self.assertEqual(status["service_identity"], f"{original}:12345")
                self.assert_retained(run_dir, self.run_action(run_dir))

    def test_reused_service_pid_with_other_start_time_blocks(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant, status={"service_identity": f"{self.service.pid}:1"})
                self.assert_retained(run_dir, self.run_action(run_dir))

    def test_missing_unknown_or_unclean_service_identity_blocks(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant, status={"service_identity": ""})
                self.assert_retained(run_dir, self.run_action(run_dir))

    def test_missing_failed_foreign_or_malformed_hook_exit_proof_blocks(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                for record in (None, "1 {pid}\n", "0 {other}\n", "0 {pid} extra\n", "", "x {pid}\n"):
                    with self.subTest(record=record):
                        hook_pid = self.dead_pid()
                        value = None if record is None else record.format(pid=hook_pid, other=hook_pid + 1)
                        run_dir = self.build(variant, hook_pid=hook_pid, exit_record=value)
                        self.assert_retained(run_dir, self.run_action(run_dir))

    def test_hook_still_alive_blocks_even_with_an_exit_record(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant)
                hook = str(run_dir / "payload/runtime_hook")
                # A live process carrying this run's hook path (still finishing).
                alive = self.spawn([sys.executable, "-I", "-c", "import time; time.sleep(600)", hook])
                run_dir = self.build(variant, hook_pid=alive.pid)
                self.assert_retained(run_dir, self.run_action(run_dir))

    def test_hook_not_successful_or_not_step12_blocks(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                for hook_status in ('{"phase":"c5a8","terminal":false}',
                                    '{"phase":"success","terminal":true,"board_ota_step":6}',
                                    '{"phase":"error","terminal":true,"message":"x"}'):
                    with self.subTest(hook_status=hook_status):
                        run_dir = self.build(variant, hook_status=hook_status)
                        self.assert_retained(run_dir, self.run_action(run_dir))

    def test_live_board_step_other_than_12_blocks(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                self.set_step(6)
                try:
                    run_dir = self.build(variant)
                    self.assert_retained(run_dir, self.run_action(run_dir))
                finally:
                    self.set_step(12)

    def test_contradictory_c36e_evidence_blocks(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                for c36e, count in (("1 12\n5 12\n6 12\n", 2), ("1 12\n5 12\n6 12\n5 12\n", 2), ("1 12\n", 2)):
                    with self.subTest(c36e=c36e):
                        run_dir = self.build(variant, c36e=c36e, status={"c36e_event_count": count})
                        self.assert_retained(run_dir, self.run_action(run_dir))
                        self.assertIs(self.status(run_dir)["c36e_conflict"], True)

    def test_other_or_missing_guard_reason_blocks(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                for guard in (None, "detach_unconfirmed\n", "missing_step12\n"):
                    with self.subTest(guard=guard):
                        run_dir = self.build(variant, guard=guard)
                        self.assert_retained(run_dir, self.run_action(run_dir))

    def test_boot_change_or_missing_boot_id_never_finalizes(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant, status={"boot_id": "previous-boot"})
                result = self.run_action(run_dir)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.status(run_dir)["phase"], "reboot-detected")
                self.assertFalse((run_dir / "result.json").exists())
                run_dir = self.build(variant, status={"boot_id": ""})
                self.assert_retained(run_dir, self.run_action(run_dir))

    def test_runtime_leftovers_or_stopped_watchdog_block(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                for leftover in ("run.active", "gdb.pid", "gdbserver.pid"):
                    with self.subTest(leftover=leftover):
                        run_dir = self.build(variant)
                        (run_dir.parents[2] / "hookrt" / leftover).write_text("1\n")
                        self.assert_retained(run_dir, self.run_action(run_dir))
                run_dir = self.build(variant)
                os.kill(self.watchdog.pid, 19)  # SIGSTOP: watchdog not resumed
                try:
                    self.assert_retained(run_dir, self.run_action(run_dir))
                finally:
                    os.kill(self.watchdog.pid, 18)

    def test_live_control_lock_defers_and_dead_owner_is_reaped(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant)
                lock = run_dir / "control.lock"
                lock.mkdir()
                owner = self.watchdog.pid
                (lock / "owner").write_text(f"{owner}:{start_ticks(owner)} {boot_fingerprint()}\n")
                result = self.run_action(run_dir)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(self.status(run_dir)["terminal"])
                self.assertTrue(lock.is_dir(), "a live owner's lock must never be removed")
                # Completion/recovery actions are refused while the run is owned.
                refused = self.run_action(run_dir, "confirm-display", "0035")
                self.assertEqual(refused.returncode, 110)
                self.assertIn("another completion or recovery action", refused.stderr)
                # Owner gone (different start time) -> reaped, then finalized.
                (lock / "owner").write_text(f"{owner}:1 {boot_fingerprint()}\n")
                self.assert_finalized(run_dir, self.run_action(run_dir))
                # A lock left behind across a reboot is reaped as well.
                run_dir = self.build(variant)
                (run_dir / "control.lock").mkdir()
                (run_dir / "control.lock" / "owner").write_text(f"{owner}:{start_ticks(owner)} other-boot\n")
                self.assert_finalized(run_dir, self.run_action(run_dir))

    def test_parallel_status_reads_finalize_exactly_once(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant)
                workers = [self.run_action(run_dir, background=True) for _ in range(8)]
                outputs = [worker.communicate(timeout=60) for worker in workers]
                for worker, (_, err) in zip(workers, outputs):
                    self.assertEqual(worker.returncode, 0, err)
                status = self.status(run_dir)
                self.assertEqual(status["result_type"], "success")
                self.assertIs(status["terminal"], True)
                log = (run_dir / "runner.log").read_text()
                self.assertEqual(log.count("late terminal result=success"), 1, log)
                self.assertFalse((run_dir / "control.lock").exists())
                self.assertFalse((run_dir / "control.lock.reap").exists())

    def test_terminal_status_persistence_failure_keeps_lock_and_state(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                run_dir = self.build(variant)
                fake_bin = self.temp / f"failing-mv-{variant}"
                fake_bin.mkdir()
                real_mv = shutil.which("mv")
                (fake_bin / "mv").write_text(
                    "#!/bin/sh\ncase \"$2\" in */status.json) exit 1;; esac\nexec " + real_mv + " \"$@\"\n")
                (fake_bin / "mv").chmod(0o755)
                env = dict(os.environ, PATH=f"{fake_bin}:{os.environ['PATH']}")
                result = self.run_action(run_dir, env=env)
                self.assertEqual(result.returncode, 111, result.stderr)
                self.assertTrue((run_dir / "status-persistence-failed").exists())
                status = self.status(run_dir)
                self.assertIs(status["terminal"], False)
                self.assertFalse((run_dir / "result.json").exists())
                self.assertTrue((run_dir.parents[1] / "active.lock").is_dir())
                self.assertFalse((run_dir / "control.lock").exists())


if __name__ == "__main__":
    unittest.main()
