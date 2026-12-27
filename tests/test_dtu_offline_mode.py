"""Offline mode (DTU V1.2 without mobile service): own payloads, regular ones unchanged."""
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from tests import test_dtu_ota_runner as runner_tests
from updater.common.ota_completion_display import completion_display, offline_hint_text, readiness_failure_text
from updater.common.phnix_modem_info import MQTT_INIT_SIGNAL_ADDRESS, SERVING_SYSTEM_ADDRESS
from updater.dtu_ota import offline
from updater.dtu_ota.build_profiles import SERVICE_SHA256_COMMAND, V10, V12
from updater.dtu_ota.client import DtuOtaClient, RunnerClientError
from updater.dtu_ota.connectivity import dtu_connection
from updater.dtu_ota.diagnostics import TEXT_FILES
from updater.dtu_ota.package import (
    DtuOtaPackage, PackageError, payload_pair_bytes, shell_payload_bytes,
)

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT / "updater/dtu_ota/payload"
HOOK = PAYLOAD / "phnix_ota_runtime_hook"
SUPERVISOR = PAYLOAD / "dtu_ota_supervisor.sh"


def make_inputs(root):
    firmware, _hook, _runner, manifest = runner_tests.DtuOtaPackageTests.make_inputs(None, root)
    return firmware, manifest


def offline_pair():
    hook, supervisor = payload_pair_bytes(HOOK, SUPERVISOR, offline_mode=True)
    return hook.decode(), supervisor.decode()


class OfflinePackageTests(unittest.TestCase):
    def build(self, **kwargs):
        with tempfile.TemporaryDirectory() as temp:
            firmware, manifest = make_inputs(Path(temp))
            return DtuOtaPackage.build(
                run_id="test-1", manifest=manifest, firmware=firmware,
                hook=HOOK, supervisor=SUPERVISOR, **kwargs)

    def test_regular_package_is_unchanged(self):
        package = self.build()
        self.assertNotIn("offline_mode", package.value)
        for field, path in (("hook_sha256", HOOK), ("runner_sha256", SUPERVISOR)):
            self.assertEqual(package.value[field],
                             hashlib.sha256(shell_payload_bytes(path)).hexdigest().upper())
        for path in (HOOK, SUPERVISOR):
            self.assertFalse(b"offline_guard" in shell_payload_bytes(path), path.name)

    def test_offline_package_pins_the_offline_payloads(self):
        package = self.build(offline_mode=True)
        self.assertIs(package.value["offline_mode"], True)
        hook, supervisor = offline_pair()
        self.assertEqual(package.value["hook_sha256"], hashlib.sha256(hook.encode()).hexdigest().upper())
        self.assertEqual(package.value["runner_sha256"], hashlib.sha256(supervisor.encode()).hexdigest().upper())

    def test_offline_mode_is_v12_only(self):
        with self.assertRaisesRegex(PackageError, "V1.2"):
            with tempfile.TemporaryDirectory() as temp:
                firmware, manifest = make_inputs(Path(temp))
                DtuOtaPackage.build(
                    run_id="test-1", manifest=manifest, firmware=firmware, offline_mode=True,
                    hook=PAYLOAD / "phnix_ota_runtime_hook_v10",
                    supervisor=PAYLOAD / "dtu_ota_supervisor_v10.sh",
                    expected_service_sha256=V10.service_sha256.upper(),
                    expected_service_build_id=V10.elf_build_id)

    def test_changed_regular_payload_refuses_a_partial_offline_build(self):
        hook = shell_payload_bytes(HOOK)
        with self.assertRaises(offline.OfflinePayloadError):
            offline.offline_hook_bytes(hook.replace(b"    disable 4\n", b"    disable 7\n"))
        with self.assertRaises(offline.OfflinePayloadError):
            offline.offline_hook_bytes(offline.offline_hook_bytes(hook))

    def test_client_refuses_v10_before_any_upload(self):
        adb = runner_tests.FakeAdb()
        original = adb.shell
        adb.shell = lambda command, check=True: (
            V10.service_sha256 if command == SERVICE_SHA256_COMMAND else original(command, check))
        with tempfile.TemporaryDirectory() as temp:
            _firmware, manifest = make_inputs(Path(temp))
            manifest_path = Path(temp) / "manifest.json"
            manifest_path.write_text(json.dumps(dataclasses.asdict(manifest)))
            with self.assertRaisesRegex(RunnerClientError, "V1.2"):
                DtuOtaClient(adb, source_root=ROOT).prepare(manifest_path=manifest_path, offline_mode=True)
        self.assertEqual(adb.files, {})

    def test_unconfirmed_restart_keeps_the_success_and_tells_the_user(self):
        status = {"terminal": True, "result_type": "success", "cleanup_confirmed": True,
                  "board_success_reported": True, "board_success_confirmed": True}
        self.assertEqual(completion_display(status)["note"], "")
        self.assertEqual(completion_display({**status, "offline_restore": "restarted"})["note"], "")
        value = completion_display({**status, "offline_restore": "required"})
        self.assertIn("erfolgreich", value["headline"])
        self.assertIn("neu starten", value["note"])

    def test_diagnostics_collect_the_offline_files(self):
        for name in ("offline-mode.log", "offline-guard.state"):
            self.assertIn(name, TEXT_FILES)

    def test_user_text_for_missing_product_key(self):
        self.assertIn("normale Firmwareupdate", readiness_failure_text("failed with code 149 before"))
        self.assertIn("Wärmepumpe", readiness_failure_text("DTU package validation failed with code 148 before"))


class DtuConnectionHintTests(unittest.TestCase):
    """The preflight explains an offline DTU; it never decides about the run."""

    def adb(self, init_signal, registration, pids="812"):
        def shell(command, check=True):
            if command.startswith("pidof"):
                return pids
            value = {MQTT_INIT_SIGNAL_ADDRESS: init_signal, SERVING_SYSTEM_ADDRESS: registration}
            address = int(command.split("skip=")[1].split()[0])
            return value[address].to_bytes(4, "little").hex(" ")
        return mock.Mock(shell=shell)

    def test_states(self):
        self.assertEqual(dtu_connection(self.adb(1, 0), V12), "connected")
        self.assertEqual(dtu_connection(self.adb(0, 1), V12), "no-cloud")
        self.assertEqual(dtu_connection(self.adb(0, 2), V12), "no-network")
        self.assertEqual(dtu_connection(self.adb(0, 0), V12), "no-network")

    def test_unclear_state_gives_no_hint(self):
        self.assertEqual(dtu_connection(self.adb(0, 0), V10), "unknown")
        self.assertEqual(dtu_connection(self.adb(0, 0, pids=""), V12), "unknown")
        self.assertEqual(dtu_connection(self.adb(0, 0, pids="1 2"), V12), "unknown")
        self.assertEqual(dtu_connection(mock.Mock(shell=mock.Mock(side_effect=OSError)), V12), "unknown")
        for state in ("connected", "unknown", "", None):
            self.assertEqual(offline_hint_text(state), "")

    def test_prepare_reports_the_state_only_for_regular_runs(self):
        for offline_mode in (False, True):
            with tempfile.TemporaryDirectory() as temp, \
                    mock.patch("updater.dtu_ota.client.dtu_connection", return_value="no-network"):
                _firmware, manifest = make_inputs(Path(temp))
                path = Path(temp) / "manifest.json"
                path.write_text(json.dumps(dataclasses.asdict(manifest)))
                result = DtuOtaClient(runner_tests.FakeAdb(), source_root=ROOT).prepare(
                    manifest_path=path, offline_mode=offline_mode)
            self.assertEqual(result.get("dtu_connection"), None if offline_mode else "no-network")

    def test_hint_names_cause_and_way_out(self):
        for state in ("no-network", "no-cloud"):
            text = offline_hint_text(state)
            self.assertIn("offline", text)
            self.assertIn("Offline-Modus", text)
        self.assertIn("SIM", offline_hint_text("no-cloud"))


@unittest.skipIf(os.name == "nt", "DTU shell payload")
class OfflinePayloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hook, cls.supervisor = offline_pair()

    def test_payloads_parse_with_posix_sh(self):
        for text in (self.hook, self.supervisor):
            result = subprocess.run(["sh", "-n"], input=text, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def gdb_script(self, *, resume):
        """Generate the real GDB script of the offline hook without a DTU."""
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            command = temp / "command.json"
            command.write_text('{"cmd":"CMD_OTA","code":"0033"}')
            # Definitions only: everything before the command line parsing.
            functions = self.hook.split("\ncmd=", 1)[0].split("\nACTION=", 1)[0]
            start = functions.index("offline_wait_for_yield() {")
            end = functions.index("\nrun_hook() {")
            script = (
                "set -eu\n"
                f"STATUS={temp}/status STATE_DIR={temp} GDB_SCRIPT={temp}/out.gdb COMMAND={command}\n"
                "SAFE_TO_CLEAN=$STATE_DIR/safe INJECTION_STARTED=$STATE_DIR/injected\n"
                "ORIGINAL_SERVICE_OWNS=$STATE_DIR/owns TRANSFER_STARTED=$STATE_DIR/transfer\n"
                f"PID=1 RESUME_MODE={int(resume)} YIELD_BREAK_CONDITION=\n"
                + functions[start:end] + "\nmake_gdb_script\n")
            subprocess.run(["sh", "-c", script], check=True, capture_output=True, text=True)
            return (temp / "out.gdb").read_text()

    def test_start_uses_the_offline_wait_loops_and_parks_the_cloud_thread(self):
        text = self.gdb_script(resume=False)
        start, rest = text.split('printf "PHNIX first-c36e', 1)
        for site in ("0x1fc74", "0x1fce0", "0x1fd78", "0x1fdd0", "0x1fe40"):
            self.assertIn(f"break *{site}\n", start)
        self.assertIn('set {char[512]} 0x94ab4 = "{\\"cmd\\":\\"CMD_OTA\\",\\"code\\":\\"0033\\"}"', start)
        # Order: all preconditions, run step and reboot counter, then the call.
        order = ["$offline_ready == 0\n  shell echo '{\"phase\":\"precondition-rejected\"",
                 "injected\n", "set {unsigned int}0x9892c = 0", "set $lr = 0x1fe40", "set $pc = 0x19958",
                 # Run step 11 only after the parser returned with a complete
                 # order: earlier, the other thread can overwrite its SSID.
                 "break *0x1c4bc", "if $offline_order == 0", "set $r0 = 11", "set $pc = 0x1d2f8"]
        self.assertNotIn("set {unsigned char}0x98903 = 11", start)
        positions = [start.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        # Fixed breakpoint numbers of the online script must not survive.
        self.assertNotIn("disable 4", rest)
        self.assertNotIn("disable 5", rest)
        self.assertIn("disable $bp_c357", rest)
        self.assertIn("disable $bp_c5a8", rest)
        self.assertIn("set {unsigned int}0x9892c = 0", rest)

    def test_handover_checks_the_complete_idle_state_and_a_dtu_that_was_never_online(self):
        text = self.gdb_script(resume=False)
        condition = next(line for line in text.splitlines() if line.startswith("    if *(unsigned int *)0x930dc"))
        self.assertIn("*(int *)0x936a8 == 0", condition)
        flags = self.supervisor.split('OTA_IDLE_FLAG_ADDRS="', 1)[1].split('"', 1)[0].split()
        self.assertEqual(len(flags), 5)
        for address in flags:
            self.assertIn(f"*(unsigned char *){int(address):#x} == 0", condition)
        for offset in range(8):
            self.assertIn(f"*(unsigned char *){0x94eb8 + offset:#x} >= 0x30", condition)
        # A restore replaces the process only when this marker exists.
        self.assertLess(text.index("injected\n"), text.index("set {unsigned char}0x98903 = 5"))

    def test_resume_enables_the_ota_state_without_a_second_injection(self):
        start = self.gdb_script(resume=True).split('printf "PHNIX first-c36e', 1)[0]
        self.assertIn("set {unsigned char}0x98903 = 11", start)
        self.assertIn("set $pc = 0x1fe40", start)
        self.assertNotIn("0x19958", start)
        self.assertNotIn("CMD_OTA", start)

    def test_success_criteria_stay_identical(self):
        regular = shell_payload_bytes(SUPERVISOR).decode()
        for name in ("completion_board_ready", "assess_mainboard_evidence", "observe_board_events",
                     "observe_completion", "ram_target_identity", "ota_info_readiness"):
            body = regular.split(f"\n{name}() {{", 1)[1].split("\n}\n", 1)[0]
            self.assertEqual(self.supervisor.count(f"\n{name}() {{{body}\n}}\n"), 1, name)


@unittest.skipUnless(shutil.which("dd") and os.path.exists("/proc/self/mem"), "needs Linux /proc")
class OfflineSupervisorShellTests(unittest.TestCase):
    """Run the real shell functions against the memory of a helper process."""

    def run_shell(self, body, pokes, layout=4096 * 2):
        helper = (
            "import ctypes,sys,time\n"
            # The DTU runs as root. An unprivileged CI user needs this opt-in,
            # because Yama ptrace_scope=1 blocks /proc/PID/mem of a sibling.
            "ctypes.CDLL(None).prctl(0x59616D61,ctypes.c_ulong(-1),0,0,0)\n"
            f"b=ctypes.create_string_buffer({layout})\n"
            f"for o,v in {pokes!r}: b[o:o+len(v)]=v\n"
            "print(ctypes.addressof(b),flush=True)\ntime.sleep(60)\n")
        process = subprocess.Popen(["python3", "-c", helper], stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        base = int(process.stdout.readline())
        base = (base + 15) // 16 * 16
        _hook, supervisor = offline_pair()
        functions = supervisor.split('\ncase "$ACTION" in\n    offline-guard)', 1)[0]
        with tempfile.TemporaryDirectory() as temp:
            script = Path(temp) / "supervisor.sh"
            script.write_text(
                functions.replace("BASE=/data/foxair_ota_runner", f"BASE={temp}", 1)
                + f"\nmkdir -p \"$RUN_DIR\"\nPID={process.pid} B={base}\n" + body)
            result = subprocess.run(["sh", str(script), "run", "t1"], capture_output=True, text=True)
        return result.stdout.strip(), base

    def test_reboot_counter_is_reset_and_verified(self):
        out, _ = self.run_shell(
            "OFFLINE_COUNTER_ADDR=$((B + 64))\n"
            "offline_guard_reset $PID; read_process_u32 $PID $((B + 64)); read_process_u32 $PID $((B + 68))\n",
            [(i, b"\x2c\x01\x00\x00") for i in range(0, 256, 4)])
        self.assertEqual(out.split(), ["300", "0", "300"])

    def test_unwritable_counter_fails_closed(self):
        out, _ = self.run_shell("offline_guard_reset 999999999 || echo refused\n", [])
        self.assertEqual(out, "refused")

    def readiness(self, run_step, board_step=12, key=b"a5cVutQfC8x\0"):
        out, _ = self.run_shell(
            "python3 - $PID $B <<'PY'\n"
            "import os,sys\n"
            "fd=os.open(f'/proc/{sys.argv[1]}/mem',os.O_RDWR); b=int(sys.argv[2])\n"
            f"os.pwrite(fd,bytes([{run_step}]),b+32); os.pwrite(fd,bytes([{board_step}]),b+33)\n"
            f"os.pwrite(fd,{key!r},b+48)\n"
            "PY\n"
            "DTU_RUN_STEP_ADDR=$((B+32)) BOARD_OTA_STEP_ADDR=$((B+33)) OFFLINE_PRODUCT_KEY_ADDR=$((B+48))\n"
            "OTA_IDLE_FLAG_ADDRS=\"$((B+100)) $((B+101))\"\n"
            "service_idle_flags_ok $PID && echo ready || echo refused\n", [])
        return out

    GUARD = (
        "OFFLINE_COUNTER_ADDR=$((B + 64)); OFFLINE_GUARD_WANTED=true\n"
        "single_service_pid() { echo $PID; }\nprocess_identity() { echo $1:1; }\n"
        "offline_service_build_ok() { :; }\nuptime_seconds() { echo 1000; }\n"
        "offline_guard_start() { echo started; }\n")
    COUNTER = [(i, b"\x2c\x01\x00\x00") for i in range(0, 256, 4)]

    def test_running_guard_needs_a_recent_reset(self):
        body = (self.GUARD + "ga_pid=999999999\noffline_guard_alive() { :; }\n"
                "echo \"999999999 %d $PID 5\" > $OFFLINE_GUARD_STATE\n"
                "offline_guard_ensure; read_process_u32 $PID $((B + 64)); offline_last_reset\n")
        out, _ = self.run_shell(body % 950, self.COUNTER)
        self.assertEqual(out.split(), ["300", "950"])
        # Same live process, but its last reset is too old: reset here, replace it.
        out, _ = self.run_shell(body % 800, self.COUNTER)
        self.assertEqual(out.split(), ["started", "0", "1000"])

    def test_failing_reset_is_reported_and_not_counted(self):
        out, _ = self.run_shell(
            self.GUARD + "offline_guard_alive() { :; }\noffline_guard_reset() { return 1; }\n"
            "echo \"1 700 $PID 5\" > $OFFLINE_GUARD_STATE\n"
            "offline_guard_ensure; offline_last_reset; cat $OFFLINE_LOG\n", [])
        self.assertEqual(out.split()[0], "700")
        self.assertIn("WARNING reboot counter could not be reset; last success 300s ago", out)

    def test_online_dtu_is_refused(self):
        for value, expected in ((b"\0\0\0\0", "offline"), (b"\1\0\0\0", "online")):
            out, _ = self.run_shell(
                "OFFLINE_MQTT_INIT_ADDR=$((B + 64))\n"
                "offline_never_connected $PID && echo offline || echo online\n",
                [(i, value) for i in range(0, 256, 4)])
            self.assertEqual(out, expected)
        out, _ = self.run_shell("offline_never_connected 999999999 && echo offline || echo refused\n", [])
        self.assertEqual(out, "refused")

    def terminal(self, result, *, new_pid, active, step=12, restart=0, hook=True, action="run"):
        """Run the real terminal_result with a simulated service."""
        out, _ = self.run_shell(
            f"ACTION={action} HOOK_PID=0 SERVICE_PID=10\n"
            + ("touch $RUN_DIR/hook.pid\n" if hook else "")
            + "sleep() { :; }\ndebugger_processes_running() { return 1; }\nassess_mainboard_evidence() { :; }\n"
            f"CURRENT={new_pid} ACTIVE={active}\nsingle_service_pid() {{ echo $CURRENT; }}\n"
            f"read_process_u8() {{ echo {step}; }}\nservice_local_state() {{ echo 11 1 {step} 0; }}\n"
            "read_process_u32() { echo 0; }\nversion_evidence() { TARGET_VERSION_CONFIRMED=true; }\n"
            "offline_mode_active() { test $ACTIVE = 1; }\ncommunication_cleanup_verified() { :; }\n"
            f"restart_service() {{ echo restart >&2; test {restart} = 0 || return {restart}; ACTIVE=0 SERVICE_PID=20; }}\n"
            "release_lock() { :; }\nstop_http() { cat $STATUS; }\n"
            f"terminal_result {result} failed somephase 7 somereason somedetail\n", [])
        return json.loads(out)

    def test_every_result_after_the_hook_start_ends_the_offline_mode(self):
        for result in ("success", "failed", "same-version", "recovery-completed", "recovery-required"):
            status = self.terminal(result, new_pid=10, active=1)
            self.assertEqual((status["result_type"], status["reason"], status["detail"], status["phase"]),
                             (result, "somereason", "somedetail", "somephase"))
            self.assertEqual(status["offline_restore"], "restarted", result)
            self.assertIs(status["dtu_operation_restored"], True)
            self.assertIs(status["terminal"], True)
        # Offline, the service stays in step 10 after an equal version.
        self.assertEqual(self.terminal("same-version", new_pid=10, active=1, step=10)["offline_restore"], "restarted")
        manual = self.terminal("recovery-completed", new_pid=10, active=1, action="recover-communication")
        self.assertEqual(manual["offline_restore"], "restarted")

    def test_restore_keeps_the_result_when_the_restart_fails(self):
        for kwargs in ({"restart": 1}, {"step": 6}):
            status = self.terminal("success", new_pid=10, active=1, **kwargs)
            self.assertEqual(status["result_type"], "success")
            self.assertEqual(status["offline_restore"], "required")
            self.assertIs(status["dtu_operation_restored"], False)

    def test_restore_leaves_a_fresh_service_alone(self):
        self.assertEqual(self.terminal("aborted-before-transfer", new_pid=30, active=0)["offline_restore"],
                         "not-needed")
        self.assertEqual(self.terminal("failed", new_pid=10, active=1, hook=False)["offline_restore"], "")

    def deadline(self, uptime, *, owned=False, restored=0):
        out, _ = self.run_shell(
            "HOOK_PID=$PID phase=waiting-for-yield-loop terminal=false HOOK_RUNTIME=$RUN_DIR/hook\nmkdir $HOOK_RUNTIME\n"
            + ("touch $HOOK_RUNTIME/original-service-owns\n" if owned else "")
            + f"OFFLINE_HOOK_SINCE=100\nuptime_seconds() {{ echo {uptime}; }}\n"
            f"restore_original_confirmed() {{ return {restored}; }}\n"
            "terminal_result() { echo $1 $5; exit; }\nguarded_result() { echo $1 $4; exit; }\n"
            "offline_start_deadline; echo continue\n", [])
        return out

    def test_start_phase_has_a_time_limit(self):
        self.assertEqual(self.deadline(699), "continue")
        self.assertEqual(self.deadline(700), "recovery-completed offline_start_timeout")
        self.assertEqual(self.deadline(700, restored=1), "recovery-required restore_unconfirmed")
        self.assertEqual(self.deadline(700, restored=1, owned=True), "continue")

    def test_readiness_without_cloud_needs_product_key_and_idle_board(self):
        for step in (5, 7, 11):
            self.assertEqual(self.readiness(step), "ready", step)
        self.assertEqual(self.readiness(4), "refused")
        self.assertEqual(self.readiness(0), "refused")
        self.assertEqual(self.readiness(5, board_step=6), "refused")
        self.assertEqual(self.readiness(5, key=bytes(12)), "refused")


if __name__ == "__main__":
    unittest.main()
