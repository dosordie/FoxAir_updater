"""Run both shell implementations against isolated evidence fixtures."""
import os
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from updater.common.ota_completion_display import active_reboot_allowed, completion_display, completion_actions_allowed, display_confirmation_allowed

PAYLOAD = Path(__file__).resolve().parents[1] / "updater/dtu_ota/payload"
SUPERVISORS = [PAYLOAD / n for n in ("dtu_ota_supervisor.sh", "dtu_ota_supervisor_v10.sh")]
# Small real helpers every fragment may reach (identity, control lock).
HELPERS = ["process_identity", "service_identity_current", "control_lock_owner",
           "control_lock_acquire", "control_lock_release", "control_lock_or_exit",
           "capture_debugger_forensics", "capture_debugger_snapshot"]


# v0.5.5 helpers default to fail-closed stubs; a test extracts the real ones
# by name (extracted functions override these and the per-test setup).
V055_DEFAULTS = """RUN_ID=test SERVICE=/nonexistent EXPECTED_SERVICE_FIXED=none BOOT_ID=
LAST_TRANSFER_UPTIME=0 MAINBOARD_EVIDENCE=none MAINBOARD_VERSION_SOURCE=
DTU_RESTART_ALLOWED=false DTU_OPERATION_RESTORED=false
assess_mainboard_evidence() { :; }
mainboard_confirmed() { return 1; }
display_target_confirmed() { return 1; }
ram_target_identity() { return 1; }
record_board_identity_start() { :; }
run_binding_identity() { return 1; }
"""


def function(source, name):
    return name + "() {" + source.split(name + "() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"


@unittest.skipUnless(shutil.which("sh") and os.name != "nt", "POSIX shell required")
class EvidenceShellTests(unittest.TestCase):
    def test_inline_c544_requires_run_package_boot_uptime_and_no_conflict(self):
        setup = """
boot_fingerprint() { echo this-boot; }
uptime_seconds() { echo 200; }
completion_recovery_enabled() { test "$LAB" = true; }
completion_board_ready() { return 0; }
json_string() { case "$1" in wire_version) echo 0034;; software_code) echo 82400644;; target_ssid) echo 0063;; esac; }
STARTED_UPTIME=100 LAB=true PACKAGE_SHA_FILE="$RUN_DIR/package.sha256"
SHELL_BIN=/bin/sh HOOK=/never-launch-a-second-debugger
"""
        body = """
printf 'this-boot pinned-package 150\n' > "$HOOK_STATUS.lab-c544.context"
version_evidence
test "$TARGET_VERSION_CONFIRMED:$INLINE_VERSION_CURRENT" = true:true
probe_target_version
test ! -e "$RUN_DIR/version-probe.attempted"
for context in 'previous-boot pinned-package 150' 'this-boot other-package 150' 'this-boot pinned-package 99' 'this-boot pinned-package 201' 'this-boot pinned-package invalid' 'this-boot pinned-package 150 unexpected'; do
    printf '%s\n' "$context" > "$HOOK_STATUS.lab-c544.context"
    version_evidence
    test "$TARGET_VERSION_CONFIRMED:$INLINE_VERSION_CURRENT" = false:false
done
printf 'this-boot pinned-package 150\n' > "$HOOK_STATUS.lab-c544.context"
LAB=false; version_evidence; test "$TARGET_VERSION_CONFIRMED" = false
LAB=true
STARTED_UPTIME=0; version_evidence; test "$TARGET_VERSION_CONFIRMED" = false
STARTED_UPTIME=100
# Contradictory inline evidence must not be hidden by a matching later probe.
printf '0033' | dd of="$HOOK_STATUS.lab-c544" bs=1 seek=22 conv=notrunc 2>/dev/null
echo this-boot > "$RUN_DIR/version-probe.boot"
version_evidence
test "$TARGET_VERSION_CONFIRMED:$INLINE_VERSION_CURRENT" = false:true
"""
        frame = b"\x00\x63" + b"823003140000" + b"824006440034"
        self.run_both(setup, body, ["version_evidence", "probe_target_version"], {
            "package.sha256": b"pinned-package\n", "hook.lab-c544": frame,
            "version-probe.json.c544": frame,
        })

    def test_display_confirmation_atomically_publishes_the_file_it_wrote(self):
        setup = """
RUN_ID=test PID_FILE="$RUN_DIR/runner.pid"
completion_control_identity() { return 0; }
run_binding_identity() { return 0; }
assess_mainboard_evidence() { MAINBOARD_EVIDENCE=c36e5; }
status_bool() { echo false; }
load_status_state() { :; }
display_confirmation_ready() { return 0; }
runner_identity() { return 1; }
boot_fingerprint() { echo boot-a; }
status_string() { echo boot-a; }
json_string() { case "$1" in wire_version) echo 0034;; software_code) echo 82400644;; target_ssid) echo 0063;; esac; }
must_write_status() { :; }
BOARD_STEP=12
"""
        body = """
confirm_display_action confirm-display test 0034
test "$(cat "$RUN_DIR/display-version.confirm")" = '0034 run:test'
test "$TARGET_VERSION_CONFIRMED:$TARGET_VERSION_SOURCE" = true:display
for temporary in "$RUN_DIR"/display-version.confirm.tmp.*; do
    test ! -e "$temporary"
done
"""
        self.run_both(setup, body, ["display_target_confirmed", "version_evidence", "confirm_display_action"], {"runner.pid": b"0"})

    def run_both(self, setup, body, names, fixtures=None):
        outputs = []
        for path in SUPERVISORS:
            with self.subTest(version=path.name), tempfile.TemporaryDirectory() as temp:
                for name, value in (fixtures or {}).items():
                    (Path(temp) / name).write_bytes(value)
                script = ("set -eux\nRUN_DIR=" + shlex.quote(temp)
                          + '\nHOOK_STATUS="$RUN_DIR/hook"\nHOOK_RUNTIME="$RUN_DIR"\n'
                          + 'CONTROL_LOCK="$RUN_DIR/control.lock" CONTROL_LOCK_HELD=false SERVICE_IDENTITY= STORED_SERVICE_PID=0 STORED_HOOK_PID=0\n'
                          + 'FORENSICS_INTERVAL=0\n'
                          + V055_DEFAULTS
                          + setup + "\n"
                          + "\n".join(function(path.read_text(), n) for n in HELPERS + (["observe_board_events"] if "observe_completion" in names else []) + names) + body)
                result = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                outputs.append(result.stdout)
        return outputs

    def test_event_priority_repeated_poll_and_sticky_conflict(self):
        setup = """
uptime_seconds() { echo 200; }
log_event() { :; }
read_process_u8() { echo 12; }
# The fixture does not need a real Linux trace state for event ordering.
awk() {
    case "$*" in */proc/*/status*) echo 'S 0';; *) command awk "$@";; esac
}
OFFSET=100 LENGTH=100 MONO_LAST_OFFSET=100 TRANSFER_STARTED=true
LAST_TRANSFER_UPTIME=100 LAST_GDB_UPTIME=100 LAST_OTA_UPTIME=100
GDB_EVENT_COUNT=0 C36E_EVENT_COUNT=0 C36E_LAST_STATUS=0 C36E_INITIAL_STATUS=0
C36E_DUPLICATE_COUNT=0 C36E_STATUS=1 C36E_SEEN=true C36E_CONFLICT=false
BOARD_STEP=1 BOARD_OTA_STEP_ADDR=1 SERVICE_PID=$$
FINALIZE_SINCE=100 TRACE_SINCE=0 TRACE_IDENTITY=''
"""
        body = """
observe_completion
test "$C36E_STATUS:$BOARD_STEP:$BOARD_SUCCESS_REPORTED" = 5:12:true
for poll in 1 2 3; do
    C36E_STATUS=1 BOARD_STEP=1
    observe_completion
    test "$C36E_STATUS:$BOARD_STEP" = 5:12
done
test "$(wc -l < "$RUN_DIR/c36e-events.log")" -eq 3
printf '6 12\n' >> "$HOOK_STATUS.c36e"
observe_completion
test "$C36E_STATUS:$C36E_CONFLICT:$BOARD_SUCCESS_REPORTED" = 6:true:true
printf '5 12\n' >> "$HOOK_STATUS.c36e"
observe_completion
test "$C36E_CONFLICT:$BOARD_SUCCESS_REPORTED" = true:true
"""
        self.run_both(setup, body, ["observe_completion"], {"hook.c36e": b"1 12\n3 3\n5 3\n"})

    def test_c544_requires_fresh_boot_ssid_code_version_and_complete_payload(self):
        setup = """
boot_fingerprint() { echo this-boot; }
json_string() { case "$1" in wire_version) echo 0034;; software_code) echo 82400644;; target_ssid) echo 0063;; esac; }
"""
        body = """
version_evidence || true
test "$TARGET_VERSION_CONFIRMED" = false
echo this-boot > "$RUN_DIR/version-probe.boot"
version_evidence
test "$TARGET_VERSION_CONFIRMED:$TARGET_VERSION_SOURCE" = true:C544
echo previous-boot > "$RUN_DIR/version-probe.boot"
version_evidence || true
test "$TARGET_VERSION_CONFIRMED" = false
echo this-boot > "$RUN_DIR/version-probe.boot"
printf '\\000\\144' | dd of="$RUN_DIR/version-probe.json.c544" bs=1 conv=notrunc 2>/dev/null
version_evidence || true
test "$TARGET_VERSION_CONFIRMED" = false
printf '\\000\\143' | dd of="$RUN_DIR/version-probe.json.c544" bs=1 conv=notrunc 2>/dev/null
printf '0033' | dd of="$RUN_DIR/version-probe.json.c544" bs=1 seek=22 conv=notrunc 2>/dev/null
version_evidence || true
test "$TARGET_VERSION_CONFIRMED" = false
"""
        frame = b"\x00\x63" + b"823003140000" + b"824006440034"
        self.assertEqual(len(frame), 26)
        self.run_both(setup, body, ["display_target_confirmed", "version_evidence"], {"version-probe.json.c544": frame})

    def test_display_confirmation_cannot_override_contradictory_fresh_c544(self):
        setup = """
boot_fingerprint() { echo this-boot; }
json_string() { case "$1" in wire_version) echo 0034;; software_code) echo 82400644;; target_ssid) echo 0063;; esac; }
"""
        body = """
printf '0034 this-boot\n' > "$RUN_DIR/display-version.confirm"
version_evidence
test "$TARGET_VERSION_CONFIRMED:$TARGET_VERSION_SOURCE" = true:display
echo this-boot > "$RUN_DIR/version-probe.boot"
# Full fresh C544 for the same SSID reports a different version.
version_evidence
test "$TARGET_VERSION_CONFIRMED" = false
# A valid current C544 can confirm the target.
printf '0034' | dd of="$RUN_DIR/version-probe.json.c544" bs=1 seek=22 conv=notrunc 2>/dev/null
version_evidence
test "$TARGET_VERSION_CONFIRMED:$TARGET_VERSION_SOURCE" = true:C544
# Neither a stale C544 nor a stale display confirmation is sufficient.
echo previous-boot > "$RUN_DIR/version-probe.boot"
printf '0034 previous-boot\n' > "$RUN_DIR/display-version.confirm"
version_evidence
test "$TARGET_VERSION_CONFIRMED" = false
"""
        frame = b"\x00\x63" + b"823003140000" + b"824006440033"
        self.run_both(setup, body, ["display_target_confirmed", "version_evidence"], {"version-probe.json.c544": frame})

    def test_c544_requires_exact_payload_length_and_software_code(self):
        setup = """
boot_fingerprint() { echo this-boot; }
json_string() { case "$1" in wire_version) echo 0034;; software_code) echo 82400644;; target_ssid) echo 0063;; esac; }
"""
        body = """
echo this-boot > "$RUN_DIR/version-probe.boot"
version_evidence
test "$TARGET_VERSION_CONFIRMED" = false
# A 25-byte or 27-byte packet cannot be used as evidence.
printf '4' >> "$RUN_DIR/version-probe.json.c544"
version_evidence
test "$TARGET_VERSION_CONFIRMED:$TARGET_VERSION_SOURCE" = true:C544
printf 'X' >> "$RUN_DIR/version-probe.json.c544"
version_evidence
test "$TARGET_VERSION_CONFIRMED" = false
dd if="$RUN_DIR/version-probe.json.c544" of="$RUN_DIR/short" bs=1 count=26 2>/dev/null
mv "$RUN_DIR/short" "$RUN_DIR/version-probe.json.c544"
printf '82400645' | dd of="$RUN_DIR/version-probe.json.c544" bs=1 seek=14 conv=notrunc 2>/dev/null
version_evidence
test "$TARGET_VERSION_CONFIRMED" = false
"""
        frame = b"\x00\x63" + b"823003140000" + b"82400644003"
        self.run_both(setup, body, ["display_target_confirmed", "version_evidence"], {"version-probe.json.c544": frame})

    def test_partial_transfer_conflict_or_promotion_blocks_recovery(self):
        setup = """
json_number() { echo 289806; }
BOARD_SUCCESS_REPORTED=true BOARD_STEP=12 C36E_LAST_STATUS=5 C36E_CONFLICT=false
C5A8_SENT=true OFFSET=289800 LENGTH=289806
"""
        body = """
completion_board_ready
OFFSET=140000; ! completion_board_ready
OFFSET=289800 BOARD_STEP=3; ! completion_board_ready
BOARD_STEP=12 C36E_CONFLICT=true; ! completion_board_ready
C36E_CONFLICT=false C36E_LAST_STATUS=6; ! completion_board_ready
C36E_LAST_STATUS=5 LENGTH=289805; ! completion_board_ready
"""
        self.run_both(setup, body, ["completion_board_ready"])

    def test_c544_symbol_resolution_is_offline_and_fails_closed(self):
        for path in (PAYLOAD / "phnix_ota_runtime_hook", PAYLOAD / "phnix_ota_runtime_hook_v10"):
            with self.subTest(hook=path.name):
                resolver = function(path.read_text(), "resolve_c544_site")
                setup = """
GDB_BIN=mock_gdb SERVICE=/verified/original-elf
mock_gdb() {
    case "$*" in *"target remote"*) return 9;; esac
    printf '%s\n' "$SYMBOL_OUTPUT"
}
"""
                body = """
SYMBOL_OUTPUT=FOXAIR_C544_SITE=0x1c1bc
test "$(resolve_c544_site)" = 0x1c1bc
SYMBOL_OUTPUT=FOXAIR_C544_SITE=0x1c1bd
if resolve_c544_site; then exit 8; fi
SYMBOL_OUTPUT='missing symbol'
if resolve_c544_site; then exit 8; fi
SYMBOL_OUTPUT='FOXAIR_C544_SITE=0x1c1bc
FOXAIR_C544_SITE=0x1c1bc'
if resolve_c544_site; then exit 8; fi
"""
                result = subprocess.run(["sh", "-c", "set -eu\n" + setup + resolver + body],
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                source = path.read_text()
                probe = function(source, "version_probe_hook")
                self.assertLess(probe.index("resolve_c544_site"), probe.index("start_debug_server"))
                self.assertIn("FOXAIR_C544_PROBE", probe)
                self.assertIn("/data/foxair-lab-c544-observe", source)

    def test_step6_display_observation_does_not_authorize_recovery(self):
        setup = """
json_number() { echo 292986; }
completion_recovery_enabled() { test "$LAB" = true; }
status_bool() { echo false; }
status_string() { echo recovery-required; }
runner_identity() { return 1; }
boot_fingerprint() { echo "$CURRENT_BOOT"; }
read_process_u8() { echo "$BOARD_STEP"; }
uptime_seconds() { echo "$NOW"; }
BOARD_SUCCESS_REPORTED=true BOARD_STEP=6 C36E_LAST_STATUS=5 C36E_CONFLICT=false
C5A8_SENT=true OFFSET=292824 LENGTH=292986
RECOVERY=required TRANSFER_STARTED=true ORIGINAL_AUTH=true
RUN_ID=test PID_FILE="$RUN_DIR/runner.pid" BOOT_ID=boot-a CURRENT_BOOT=boot-a
SERVICE_PID=123 BOARD_OTA_STEP_ADDR=1 LAB=true NOW=200
LAST_TRANSFER_UPTIME=100 LAST_OTA_UPTIME=110 LAST_GDB_UPTIME=110 GDB_EVENT_COUNT=1
"""
        body = """
display_confirmation_ready
! completion_board_ready
NOW=169; ! display_confirmation_ready
NOW=200 OFFSET=140000; ! display_confirmation_ready
OFFSET=292824 C36E_CONFLICT=true; ! display_confirmation_ready
C36E_CONFLICT=false CURRENT_BOOT=boot-b; ! display_confirmation_ready
CURRENT_BOOT=boot-a LAB=false; ! display_confirmation_ready
LAB=true; echo new-event >> "$HOOK_STATUS.gdb-events"; ! display_confirmation_ready
"""
        self.run_both(setup, body, ["completion_board_ready", "display_confirmation_ready"],
                      {"runner.pid": b"0", "hook.gdb-events": b"event\n"})

    def test_sixty_second_tracing_boundary_attempts_only_cooperative_recovery(self):
        setup = """
uptime_seconds() { echo "$NOW"; }
log_event() { :; }
single_service_pid() { echo 999999; }
read_process_u8() { echo 12; }
version_evidence() { :; }
request_cooperative_detach() { echo attempted; return 1; }
guarded_result() { echo "guard:$3:$4"; exit 0; }
awk() {
  case "$*" in
    */proc/999999/status*) echo 't 111';;
    */proc/999999/stat*|*/proc/111/stat*) echo 9;;
    *) command awk "$@";;
  esac
}
OFFSET=100 LENGTH=100 MONO_LAST_OFFSET=100 TRANSFER_STARTED=true
LAST_TRANSFER_UPTIME=100 LAST_GDB_UPTIME=100 LAST_OTA_UPTIME=100
GDB_EVENT_COUNT=0 C36E_EVENT_COUNT=0 C36E_LAST_STATUS=0
C36E_INITIAL_STATUS=0 C36E_STATUS=1 BOARD_STEP=1 SERVICE_PID=999999
BOARD_OTA_STEP_ADDR=1 FINALIZE_SINCE=100 TRACE_SINCE=0 TRACE_IDENTITY=''
"""
        body = """
NOW=100; observe_completion
NOW=159; observe_completion
echo before-sixty
NOW=160; observe_completion
exit 2
"""
        lab = "completion_recovery_enabled() { return 0; }\n"
        for out in self.run_both(lab + setup, body, ["observe_completion"], {"gdbserver.pid": b"111\n"}):
            self.assertIn("before-sixty\nattempted\nguard:97:debugger_tracing_stalled", out)
        # Physical hardware: the same stall is guarded WITHOUT an automatic
        # debugger interrupt; only a user-requested manual action may detach.
        hardware = "completion_recovery_enabled() { return 1; }\n"
        for out in self.run_both(hardware + setup, body, ["observe_completion"], {"gdbserver.pid": b"111\n"}):
            self.assertIn("before-sixty\nguard:97:debugger_tracing_stalled", out)
            self.assertNotIn("attempted", out)

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/self/cmdline").is_file(), "Linux procfs required for real process identity fixture")
    def test_restart_gate_needs_run_bound_c36e5_not_45_minutes(self):
        # v0.5.5: a valid run-bound C36E 5 allows the DTU restart at once.
        # Without that evidence there is no restart path; boot, quiet debugger
        # and unchanged event counts are still rechecked.
        setup = """
run_binding_identity() { return 0; }
runner_identity() { return 1; }
load_status_state() { BOOT_ID=boot-a; }
assess_mainboard_evidence() { DTU_RESTART_ALLOWED=$ALLOWED; MAINBOARD_EVIDENCE=c36e5; }
status_bool() { echo false; }
status_string() { case "$1" in recovery) echo required;; phase) echo "$PHASE";; esac; }
status_number() { case "$1" in last_gdb_uptime) echo 200;; c36e_event_count|gdb_event_count) echo 1;; esac; }
boot_fingerprint() { echo "$BOOT"; }
uptime_seconds() { echo "$NOW"; }
save_completion_diagnostics() { return 0; }
log_event() { :; }
RUN_ID=test PID_FILE="$RUN_DIR/runner.pid" PHASE=recovery-required BOOT=boot-a ALLOWED=true
"""
        body = """
set +e
NOW=259; (reboot_check_action); test "$?" = 110 || exit 1
NOW=260; (reboot_check_action) | grep -qx FOXAIR_ACTIVE_REBOOT_ALLOWED || exit 2
test "$(cat "$RUN_DIR/reboot-authorized.boot")" = boot-a || exit 3
ALLOWED=false; (reboot_check_action); test "$?" = 110 || exit 4
ALLOWED=true BOOT=boot-b; (reboot_check_action); test "$?" = 110 || exit 5
BOOT=boot-a PHASE=reboot-detected; (reboot_check_action); test "$?" = 110 || exit 6
PHASE=runner-lost; (reboot_check_action) | grep -qx FOXAIR_ACTIVE_REBOOT_ALLOWED || exit 7
printf 'event\n' >> "$HOOK_STATUS.gdb-events"
(reboot_check_action); test "$?" = 110 || exit 8
exit 0
"""
        self.run_both(setup, body, ["reboot_check_action"], {
            "runner.pid": b"0", "hook.c36e": b"5 3\n", "hook.gdb-events": b"event\n",
        })

    def test_reboot_complete_needs_new_boot_and_confirmed_mainboard(self):
        # v0.5.5: after ANY DTU restart the run completes as mainboard-success
        # only with C36E 5 + target version or the C544 substitute. C36E 5
        # alone keeps the state (version still pending). DTU operation is
        # recorded separately and does not hold the lock.
        setup = """
run_binding_identity() { return 0; }
runner_identity() { return 1; }
load_status_state() { BOOT_ID=boot-a; }
status_bool() { echo false; }
status_string() { echo reboot-detected; }
boot_fingerprint() { echo "$BOOT"; }
assess_mainboard_evidence() { MAINBOARD_EVIDENCE=$EVID MAINBOARD_VERSION_SOURCE=$SRC; }
single_service_pid() { echo 4242; }
communication_cleanup_verified() { test "$COMM" = ok; }
terminal_result() { echo "terminal:$1:$TARGET_VERSION_SOURCE:$DTU_OPERATION_RESTORED"; exit 0; }
guarded_result() { echo "guard:$4"; exit 0; }
RUN_ID=test PID_FILE="$RUN_DIR/runner.pid" COMM=no
"""
        body = """
set +e
BOOT=boot-a EVID=c36e5-version SRC=ram-new-boot; (reboot_complete_action); echo "rc:$?"
BOOT=boot-b EVID=c36e5 SRC=; (reboot_complete_action)
BOOT=boot-b EVID=transfer-complete SRC=; (reboot_complete_action)
BOOT=boot-b EVID=c36e5-version SRC=ram-new-boot; (reboot_complete_action)
BOOT=boot-b EVID=c544 SRC=ram-new-boot COMM=ok; (reboot_complete_action)
"""
        for out in self.run_both(setup, body, ["mainboard_confirmed", "reboot_complete_action"], {"runner.pid": b"0"}):
            self.assertEqual(out.splitlines(), [
                "rc:110",
                "guard:mainboard_version_pending",
                "guard:mainboard_version_pending",
                "terminal:mainboard-success:ram-new-boot:false",
                "terminal:mainboard-success:ram-new-boot:true",
            ])

    def test_persisted_status_round_trips_completion_evidence_for_both_versions(self):
        globals_source = SUPERVISORS[0].read_text().split("TRANSFER_STARTED=false", 1)[1].split("load_status_state() {", 1)[0]
        setup = "TRANSFER_STARTED=false" + globals_source + """
SCHEMA=foxair-dtu-ota-run-v1 RUN_ID=test STATUS="$RUN_DIR/status.json"
OFFSET=289800 LENGTH=289806 BOARD_STEP=12 C36E_STATUS=5 C36E_LAST_STATUS=5
C36E_EVENT_COUNT=3 GDB_EVENT_COUNT=10 C36E_CONFLICT=true BOARD_SUCCESS_REPORTED=true
STARTED_UPTIME=100 LAST_GDB_UPTIME=2800
"""
        body = """
write_status running recovery-required false contradiction retained
C36E_STATUS=1 C36E_CONFLICT=false OFFSET=0
load_status_state
test "$C36E_STATUS:$C36E_CONFLICT:$OFFSET:$GDB_EVENT_COUNT" = 5:true:289800:10
cat "$STATUS"
"""
        names = ["json_escape", "status_string", "status_bool", "status_number", "write_status", "load_status_state"]
        for out in self.run_both(setup, body, names):
            record = json.loads(out)
            self.assertTrue(record["board_success_reported"])
            self.assertTrue(record["c36e_conflict"])
            self.assertFalse(record["target_version_confirmed"])
            self.assertEqual(record["started_uptime"], 100)
            self.assertEqual(record["completion_recovery_scope"], "unvalidated")

    def test_late_board_success_after_guard_is_read_only_and_keeps_recovery(self):
        setup = """
STATUS="$RUN_DIR/status.json" RUN_ID=test
status_bool() { echo false; }
status_string() { case "$1" in phase) echo recovery-required;; state) echo running;; esac; }
load_status_state() { :; }
boot_fingerprint() { echo boot-a; }
runner_identity() { return 1; }
single_service_pid() { echo $$; }
uptime_seconds() { echo 1200; }
read_process_u8() { echo 12; }
log_event() { :; }
must_write_status() { printf 'late:%s:%s:%s:%s\n' "$C36E_STATUS" "$BOARD_SUCCESS_REPORTED" "$BOARD_STEP" "$3"; }
release_lock() { echo unsafe; exit 42; }
request_cooperative_detach() { echo unsafe; exit 42; }
BOOT_ID=boot-a C36E_EVENT_COUNT=1 C36E_CONFLICT=false C36E_STATUS=1 C36E_LAST_STATUS=1
STORED_SERVICE_PID=$$
BOARD_STEP=1 BOARD_OTA_STEP_ADDR=1
"""
        for out in self.run_both(setup, "classify_action\n", ["observe_board_events", "classify_action"], {
            "status.json": b'{"runner_pid":0}', "hook.c36e": b"1 12\n5 3\n",
        }):
            self.assertIn("late:5:true:12:false", out)
            self.assertNotIn("unsafe", out)

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/self/status").is_file(), "Linux procfs required")
    def test_watchdog_forensics_are_read_only_and_identify_debugger_side(self):
        # Real /proc reads of live helper processes standing in for GDB/gdbserver.
        setup = """
uptime_seconds() { echo 4242; }
sleep 30 & GDB_STAND_IN=$!
sleep 30 & SERVER_STAND_IN=$!
kill -STOP "$SERVER_STAND_IN"
printf '%s\\n' "$GDB_STAND_IN" > "$RUN_DIR/gdb.pid"
printf '%s\\n' "$SERVER_STAND_IN" > "$RUN_DIR/gdbserver.pid"
printf 'PHNIX later-c36e status=5\\n' > "$RUN_DIR/gdb.log"
SERVICE_PID=$$
"""
        body = """
capture_debugger_forensics debugger_tracing_stalled
kill -0 "$GDB_STAND_IN" && kill -0 "$SERVER_STAND_IN"
test "$(awk '/^State:/ {print $2}' /proc/$SERVER_STAND_IN/status)" = T
kill -CONT "$SERVER_STAND_IN"; kill "$GDB_STAND_IN" "$SERVER_STAND_IN"
cat "$RUN_DIR/debugger-forensics.txt"
"""
        for out in self.run_both(setup, body, []):
            self.assertIn("uptime=4242 reason=debugger_tracing_stalled", out)
            self.assertRegex(out, r"gdbserver pid=\d+ identity=\d+:\d+")
            self.assertRegex(out, r"gdbserver pid=\d+[^\n]*\n(  [^\n]*\n)*?  State: T")
            self.assertIn("SigIgn:", out)
            self.assertIn("gdb.log: PHNIX later-c36e status=5", out)
            # Three time-shifted snapshots, each with per-thread detail of the
            # service, GDB and gdbserver (status, stat, wchan, syscall).
            for n in (1, 2, 3):
                self.assertIn(f"snapshot={n}/3", out)
            self.assertEqual(out.count("reason=debugger_tracing_stalled"), 3)
            for role in ("service", "gdb", "gdbserver"):
                self.assertRegex(out, rf"  thread {role} tid=\d+\n    wchan [^\n]*\n    syscall [^\n]*\n    stat \d+ \(")
            self.assertRegex(out, r"    status State:\s+T")
            self.assertRegex(out, r"    status SigBlk:\s+[0-9a-f]{16}")
            self.assertGreaterEqual(out.count("  thread service tid="), 3)

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/self/cmdline").is_file(), "Linux procfs required")
    def test_cooperative_detach_interrupts_each_debugger_at_most_once(self):
        # A second SIGINT to a GDB waiting on an unresponsive gdbserver drops
        # the connection without detach. Repeated GUI recovery requests must
        # therefore never re-interrupt the same debugger process.
        setup = """
completion_recovery_enabled() { return 0; }
completion_board_ready() { return 0; }
read_process_u8() { echo 12; }
status_string() { echo boot-a; }
boot_fingerprint() { echo boot-a; }
save_completion_diagnostics() { return 0; }
communication_cleanup_verified() { return 1; }
log_event() { echo "log: $1"; }
sleep() { :; }
echo 0 > "$RUN_DIR/tick"
uptime_seconds() { t=$(( $(cat "$RUN_DIR/tick") + 40 )); echo "$t" > "$RUN_DIR/tick"; echo "$t"; }
SERVICE_PID=$$ BOARD_OTA_STEP_ADDR=1
echo "$HOOK_STATUS" > "$RUN_DIR/runtime.gdb"
echo 0 > "$RUN_DIR/gdbserver.pid"
start_debugger() {
    python3 -I -c 'import signal, sys, time
n = 0
def hit(*_):
    global n
    n += 1
    open(sys.argv[1], "w").write(str(n))
signal.signal(signal.SIGINT, hit)
open(sys.argv[1] + ".ready", "w").write("1")
time.sleep(20)' "$1" gdb -x "$RUN_DIR/runtime.gdb" < /dev/null > /dev/null 2>&1 &
    DEBUGGER=$!
    while ! test -f "$1.ready"; do command sleep 0.05; done
    echo "$DEBUGGER" > "$RUN_DIR/gdb.pid"
}
"""
        body = """
start_debugger "$RUN_DIR/first.count"
request_cooperative_detach || true
request_cooperative_detach || true
request_cooperative_detach || true
command sleep 0.3
echo "first=$(cat "$RUN_DIR/first.count")"
kill "$DEBUGGER"
start_debugger "$RUN_DIR/second.count"
request_cooperative_detach || true
command sleep 0.3
echo "second=$(cat "$RUN_DIR/second.count")"
kill "$DEBUGGER"
"""
        for out in self.run_both(setup, body, ["request_cooperative_detach"]):
            self.assertIn("first=1", out)
            self.assertIn("second=1", out)
            self.assertEqual(out.count("not repeating"), 2, out)

class RebootPresentationTests(unittest.TestCase):
    def status(self):
        return dict(run_id="test", terminal=False, recovery="required", phase="recovery-required",
                    board_success_reported=True, c36e_last_status=5, c36e_conflict=False,
                    board_ota_step=12, target_version_confirmed=True, length=289806,
                    offset=289800, c5a8_sent=True, started_uptime=100, observed_uptime=2800,
                    last_gdb_uptime=2740, completion_recovery_scope="qemu-experimental", boot_id="boot-a", observed_boot_id="boot-a")

    def test_45_minutes_and_all_board_evidence_required(self):
        status = self.status()
        self.assertTrue(active_reboot_allowed(status))
        for key, value in [("observed_uptime", 2799), ("target_version_confirmed", False),
                           ("c36e_conflict", True), ("board_ota_step", 3), ("offset", 140000),
                           ("last_gdb_uptime", 2741), ("c36e_last_status", 6),
                           ("started_uptime", None), ("c5a8_sent", False)]:
            with self.subTest(key=key):
                self.assertFalse(active_reboot_allowed({**status, key: value}))
        self.assertFalse(active_reboot_allowed({**status, "observed_boot_id": "boot-b"}))
        self.assertFalse(active_reboot_allowed({**status, "completion_recovery_scope": "unvalidated"}))
        self.assertFalse(active_reboot_allowed({k: v for k, v in status.items() if k != "completion_recovery_scope"}))
        # Supported physical DTU: the same manual 45-minute gate applies.
        hardware = {**status, "completion_recovery_scope": "manual"}
        self.assertTrue(active_reboot_allowed(hardware))
        self.assertFalse(active_reboot_allowed({**hardware, "observed_uptime": 2799}))
        self.assertFalse(active_reboot_allowed({**hardware, "target_version_confirmed": False}))

    def test_conflict_remains_visible_despite_prior_success(self):
        display = completion_display({**self.status(), "c36e_conflict": True, "cleanup_confirmed": True})
        self.assertIn("widerspricht", display["headline"])
        self.assertIn("gesperrt", display["note"])


    def test_completion_controls_reject_observed_step6_timeout(self):
        status = self.status()
        self.assertTrue(completion_actions_allowed(status))
        for key, value in [("board_ota_step", 6), ("c36e_conflict", True),
                           ("c36e_last_status", 6), ("offset", 140000),
                           ("observed_boot_id", "boot-b"), ("terminal", True),
                           ("phase", "c5a8"), ("c5a8_sent", False)]:
            with self.subTest(key=key):
                self.assertFalse(completion_actions_allowed({**status, key: value}))
        # Manual evidence must remain possible without a fresh C544.
        self.assertTrue(completion_actions_allowed({**status, "target_version_confirmed": False}))


    def test_step6_display_evidence_only_for_new_lab_payload(self):
        status = {**self.status(), "board_ota_step": 6,
                  "display_evidence_only_supported": True,
                  "transfer_started": True, "original_service_authoritative": True,
                  "last_transfer_uptime": 2700, "last_ota_uptime": 2700}
        self.assertTrue(display_confirmation_allowed(status))
        self.assertFalse(completion_actions_allowed(status))
        self.assertFalse(active_reboot_allowed(status))
        for key, value in [("display_evidence_only_supported", False),
                           ("completion_recovery_scope", "unvalidated"),
                           ("last_gdb_uptime", 2741), ("offset", 140000),
                           ("observed_boot_id", "boot-b"), ("c36e_conflict", True)]:
            with self.subTest(key=key):
                self.assertFalse(display_confirmation_allowed({**status, key: value}))
