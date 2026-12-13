"""v0.5.5: graded mainboard evidence, passive C544 identity and readiness.

Runs the real shell functions of both supervisors against isolated fixtures.
Process memory is simulated through a ``dd`` stub; nothing touches a DTU.
"""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

PAYLOAD = Path(__file__).resolve().parents[1] / "updater/dtu_ota/payload"
SUPERVISORS = [PAYLOAD / n for n in ("dtu_ota_supervisor.sh", "dtu_ota_supervisor_v10.sh")]
REAL_OTA_INFO = None  # built below from the documented layout

V055 = ["hex_of", "board_identity_hex", "wire_to_display_hex", "expected_identity_hex",
        "process_start_uptime", "ram_target_identity", "display_target_confirmed",
        "transfer_complete_ok", "c36e_has", "c36e_history_ok", "assess_mainboard_evidence",
        "mainboard_confirmed", "ota_info_crc_ok", "ota_info_readiness", "service_idle_flags_ok",
        "readiness_preflight", "process_identity"]


def function(source, name):
    return name + "() {" + source.split("\n" + name + "() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"


def x25(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def ota_info(offset, length, code=b"82400644", wire=b"0035", crc_ok=True, size=220):
    body = bytearray(216)
    body[0xC6 - 4:0xC6 - 4 + 9] = code + b"\0"
    body[0xCF - 4:0xCF - 4 + 5] = wire + b"\0"
    body[212 - 4:216 - 4] = offset.to_bytes(4, "little")
    body[216 - 4:220 - 4] = length.to_bytes(4, "little")
    crc = x25(bytes(body)) ^ (0 if crc_ok else 1)
    return (crc.to_bytes(4, "little") + bytes(body))[:size] if size <= 220 else (crc.to_bytes(4, "little") + bytes(body) + b"\0" * (size - 220))


# Package of the fixture run: target 82400644 V3.5, 292986 bytes.
COMMON = """
json_string() { case "$1" in wire_version) echo 0035;; software_code) echo 82400644;; esac; }
json_number() { echo 292986; }
log_event() { :; }
RUN_ID=test SERVICE="$RUN_DIR/service" EXPECTED_SERVICE_FIXED=$(sha256sum "$RUN_DIR/service" | awk '{print toupper($1)}')
BOARD_SW_CODE_ADDR=1000 BOARD_SW_VERSION_ADDR=2000
OFFSET=292986 LENGTH=292986 C5A8_SENT=true C36E_CONFLICT=false C36E_EVENT_COUNT=5
BOOT_ID=boot-a LAST_TRANSFER_UPTIME=2206 SERVICE_PID=4242 OTA_INFO_FILE="$RUN_DIR/ota_info"
single_service_pid() { echo 4242; }
boot_fingerprint() { echo "$BOOT"; }
process_identity() { echo "4242:$TICKS"; }
# /proc/4242/stat field 22 (start ticks) and /proc/4242/mem via stubs.
awk() { case "$*" in *"/proc/4242/stat"*) echo "$TICKS";; *) command awk "$@";; esac; }
dd() {
    case "$*" in
        *skip=1000*) printf '%s\\000' "$RAM_CODE" ;;
        *skip=2000*) printf '%s\\000' "$RAM_VER" ;;
        *) command dd "$@" ;;
    esac
}
BOOT=boot-a TICKS=10000 RAM_CODE=82400644 RAM_VER=V3.5
"""
FIELD_C36E = b"1 12\n2 12\n2 6\n3 12\n5 12\n"


@unittest.skipUnless(shutil.which("sh") and os.name != "nt", "POSIX shell required")
class MainboardEvidenceTests(unittest.TestCase):
    def run_both(self, setup, body, fixtures=None):
        for path in SUPERVISORS:
            with self.subTest(version=path.name), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / "service").write_bytes(b"service-binary")
                for name, value in (fixtures or {}).items():
                    (Path(temp) / name).write_bytes(value)
                source = path.read_text()
                script = ("set -eu\nRUN_DIR=" + shlex.quote(temp) + '\nHOOK_STATUS="$RUN_DIR/hook"\n'
                          + COMMON + setup + "\n"
                          + "\n".join(function(source, n) for n in V055 if n != "process_identity")
                          + "\n" + body)
                result = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_graded_evidence_levels(self):
        body = """
check() { assess_mainboard_evidence; test "$MAINBOARD_EVIDENCE:$MAINBOARD_VERSION_SOURCE:$DTU_RESTART_ALLOWED" = "$1" || { echo "got $MAINBOARD_EVIDENCE:$MAINBOARD_VERSION_SOURCE:$DTU_RESTART_ALLOWED want $1"; exit 1; }; }
# Field run: C36E 5 in the run's own (pre-transfer) process, RAM still old.
RAM_VER=V2.1; check c36e5::true
# 100 % alone: no success, no restart.
OFFSET=292986 C5A8_SENT=false; check none::false; C5A8_SENT=true
printf '1 12\\n2 12\\n3 12\\n' > "$HOOK_STATUS.c36e"; C36E_EVENT_COUNT=3; check c36e3::false
printf '1 12\\n' > "$HOOK_STATUS.c36e"; C36E_EVENT_COUNT=1; check transfer-complete::false
printf '1 12\\n2 12\\n2 6\\n3 12\\n5 12\\n' > "$HOOK_STATUS.c36e"; C36E_EVENT_COUNT=5
# After a DTU restart the new process holds the C544 identity.
BOOT=boot-b RAM_VER=V3.5; check c36e5-version:ram-new-boot:true
# Same boot, service started after the transfer end (2206 s).
BOOT=boot-a TICKS=220700; check c36e5-version:ram-new-process:true
# Same boot, run's own process: only a proven change from the start value.
TICKS=10000; check c36e5::true
printf '4242:10000 %s\\n' "$(hex_of 82400644)00:$(hex_of V2.1)00" > "$RUN_DIR/board-identity.start"; check c36e5-version:ram-changed:true
printf '4242:10000 %s\\n' "$(hex_of 82400644)00:$(hex_of V3.5)00" > "$RUN_DIR/board-identity.start"; check c36e5::true
printf '4242:99 %s\\n' "$(hex_of 82400644)00:$(hex_of V2.1)00" > "$RUN_DIR/board-identity.start"; check c36e5::true
# Display only as fallback, bound to this run.
printf '0035 run:test\\n' > "$RUN_DIR/display-version.confirm"; check c36e5-version:display:true
printf '0034 run:test\\n' > "$RUN_DIR/display-version.confirm"; check c36e5::true
printf '0035 run:other\\n' > "$RUN_DIR/display-version.confirm"; check c36e5::true
rm -f "$RUN_DIR/display-version.confirm"
# Wrong code or version never confirms.
BOOT=boot-b RAM_CODE=82400645; check c36e5::true
RAM_CODE=82400644 RAM_VER=V3.4; check c36e5::true
RAM_VER=; check c36e5::true
"""
        self.run_both("", body, {"hook.c36e": FIELD_C36E})

    def test_c544_substitute_without_c36e5(self):
        body = """
check() { assess_mainboard_evidence; test "$MAINBOARD_EVIDENCE:$MAINBOARD_VERSION_SOURCE" = "$1" || { echo "got $MAINBOARD_EVIDENCE:$MAINBOARD_VERSION_SOURCE want $1"; exit 1; }; }
BOOT=boot-b C36E_EVENT_COUNT=2; check c544:ram-new-boot
# Needs C350 accepted (C36E 1) in this run.
printf '2 12\\n3 12\\n' > "$HOOK_STATUS.c36e"; C36E_EVENT_COUNT=2; check transfer-complete:
# No 4/6 after 3.
printf '1 12\\n3 12\\n6 12\\n' > "$HOOK_STATUS.c36e"; C36E_EVENT_COUNT=3; check transfer-complete:
printf '1 12\\n3 12\\n4 12\\n' > "$HOOK_STATUS.c36e"; check transfer-complete:
# Truncated history or a recorded conflict blocks.
printf '1 12\\n3 12\\n' > "$HOOK_STATUS.c36e"; C36E_EVENT_COUNT=3; check transfer-complete:
C36E_EVENT_COUNT=2 C36E_CONFLICT=true; check transfer-complete:
C36E_CONFLICT=false; check c544:ram-new-boot
# Incomplete transfer or another package size: no evidence at all.
OFFSET=100000; check none:
OFFSET=292986 LENGTH=292000; check none:
LENGTH=292986
# Same process before transfer end: a matching value alone is not fresh.
BOOT=boot-a TICKS=10000; check c36e3:
# Unsupported service binary: no RAM evidence.
BOOT=boot-b EXPECTED_SERVICE_FIXED=OTHER; check c36e3:
"""
        self.run_both("", body, {"hook.c36e": b"1 12\n3 12\n"})

    def test_orphaned_lock_debugger_free_or_offset_equal_length_prove_nothing(self):
        # Only transfer counters and a new boot, no C36E history and no RAM.
        body = """
BOOT=boot-b RAM_VER=; rm -f "$HOOK_STATUS.c36e"; C36E_EVENT_COUNT=0
assess_mainboard_evidence
test "$MAINBOARD_EVIDENCE:$DTU_RESTART_ALLOWED" = transfer-complete:false
mainboard_confirmed && exit 1
exit 0
"""
        self.run_both("", body)

    def test_ota_info_readiness_is_read_only_and_follows_re_13_3(self):
        cases = [
            ("zero", ota_info(0, 0), "0"),
            ("historic", ota_info(292986, 292986), "1"),
            ("beyond", ota_info(300000, 292986), "1"),
            ("crc", ota_info(0, 0, crc_ok=False), "145"),
            ("short", ota_info(0, 0, size=219), "145"),
            ("long", ota_info(0, 0, size=230), "145"),
            ("resume-same-version", ota_info(100, 292986, wire=b"0035"), "0"),
            ("resume-other-code", ota_info(100, 292986, code=b"82400699"), "0"),
            ("resume-auto", ota_info(100, 292986, wire=b"0036"), "146"),
        ]
        for label, data, expected in cases:
            with self.subTest(case=label):
                body = f"""
OI_FILE="$RUN_DIR/ota_info"
before=$(sha256sum "$OI_FILE")
set +e
ota_info_readiness; rc=$?
set -e
test "$rc" = {expected} || {{ echo "rc=$rc"; exit 1; }}
test "$(sha256sum "$OI_FILE")" = "$before"
"""
                self.run_both("", body, {"ota_info": data})
        # Unknown board version with a resumable state fails closed.
        body = """
RAM_VER=
set +e; ota_info_readiness; rc=$?; set -e
test "$rc" = 146
"""
        self.run_both("", body, {"ota_info": ota_info(100, 292986)})

    def test_readiness_preflight_codes_fail_closed(self):
        setup = """
debugger_processes_running() { test "$DBG" = yes; }
watchdogs_stopped() { test "$WD" = stopped; }
mqtt_guard_active() { test "$GUARD" = yes; }
foreign_run_http_running() { test "$HTTP" = yes; }
service_mqtt_connected() { test "$MQTT" = yes; }
read_process_u8() { case "$2" in 7) echo "$STEP";; 8) echo "$RUN";; *) echo "$FLAG";; esac; }
BOARD_OTA_STEP_ADDR=7 DTU_RUN_STEP_ADDR=8 OTA_IDLE_FLAG_ADDRS="9 10"
DBG=no WD=ok GUARD=no HTTP=no MQTT=yes STEP=12 RUN=11 FLAG=0 RESTART_SERVICE=false REQUIRE_MQTT_READY=false
"""
        body = """
expect() { set +e; readiness_preflight; rc=$?; set -e; test "$rc" = "$1" || { echo "rc=$rc want $1"; exit 1; }; }
expect 0
DBG=yes; expect 140; DBG=no
WD=stopped; expect 141; WD=ok
GUARD=yes; expect 142; GUARD=no
HTTP=yes; expect 143; HTTP=no
STEP=5; expect 144; STEP=12
RUN=7; expect 144; RUN=11
FLAG=2; expect 144
# A configured service restart resets RAM; the ready check re-validates.
RESTART_SERVICE=true; expect 0; RESTART_SERVICE=false FLAG=0
REQUIRE_MQTT_READY=true MQTT=no; expect 144; MQTT=yes; expect 0
printf x > "$RUN_DIR/ota_info"; expect 145
"""
        self.run_both(setup, body, {"ota_info": ota_info(292986, 292986)})


@unittest.skipUnless(shutil.which("sh") and os.name != "nt", "POSIX shell required")
class StaleHookMarkerTests(unittest.TestCase):
    """Markers of an aborted hook are archived only when provably stale (code 72 otherwise)."""

    def run_both(self, body):
        for path in SUPERVISORS:
            with self.subTest(version=path.name), tempfile.TemporaryDirectory() as temp:
                source = path.read_text()
                script = ("set -eu\nRUN_DIR=" + shlex.quote(temp) + "\nHOOK_RUNTIME=$RUN_DIR/hook\n"
                          + "debugger_processes_running() { test \"$DBG\" = yes; }\n"
                          + "awk() { case \"$*\" in *TracerPid*) echo \"$TRACER\";; *) command awk \"$@\";; esac; }\n"
                          + "DBG=no TRACER=0\n"
                          + "".join(function(source, n) for n in
                                    ("hook_runtime_markers_present", "hook_argv_is_hook", "hook_process_running", "hook_runtime_stale",
                                     "archive_stale_hook_runtime"))
                          + "check() { if hook_runtime_markers_present; then hook_runtime_stale 4242 && archive_stale_hook_runtime || return 72; fi; return 0; }\n"
                          + "expect() { set +e; check; rc=$?; set -e; test \"$rc\" = \"$1\" || { echo \"rc=$rc want $1\"; exit 1; }; }\n"
                          + body)
                # Run from a file like on the DTU: an "sh -c" command line would
                # contain the hook name and match the process scan itself.
                script_file = Path(temp) / "check.sh"
                script_file.write_text(script)
                result = subprocess.run(["sh", str(script_file)], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertIn("return 72", source.split("hook_runtime_markers_present; then", 1)[1][:200])

    def test_stale_markers(self):
        self.run_both("""
expect 0
mkdir -p "$HOOK_RUNTIME"; : > "$HOOK_RUNTIME/run.active"
DBG=yes; expect 72; DBG=no
TRACER=812; expect 72; TRACER=0
test -e "$HOOK_RUNTIME/run.active"
expect 0
test ! -e "$HOOK_RUNTIME"
archived=$(cat "$RUN_DIR/stale-hook-runtime-archived")
test -e "$archived/run.active"
expect 0
""")

    @unittest.skipUnless(Path("/proc/self/cmdline").is_file(), "Linux procfs required for live process scan")
    def test_only_real_hook_processes_block(self):
        # A command line that merely mentions the hook name (a shell -c
        # string, a viewer) must not block; a process running the hook does.
        self.run_both("""
mkdir -p "$HOOK_RUNTIME" "$RUN_DIR/payload"; : > "$HOOK_RUNTIME/run.active"
printf 'while :; do sleep 1; done\\n' > "$RUN_DIR/payload/runtime_hook"
sh -c 'while :; do sleep 1; done; : phnix_ota_runtime_hook runtime_hook' >/dev/null 2>&1 & mention=$!
sh "$RUN_DIR/payload/runtime_hook" run --status x >/dev/null 2>&1 & real=$!
sleep 1
expect 72
kill "$real"; wait "$real" 2>/dev/null || true
expect 0
test ! -e "$HOOK_RUNTIME"
kill "$mention"; wait "$mention" 2>/dev/null || true
""")

    def test_cleanup_accepts_discarded(self):
        for path in SUPERVISORS:
            line = [l for l in path.read_text().splitlines() if "mainboard-success|same-version" in l][0]
            self.assertIn("|discarded)", line)


if __name__ == "__main__":
    unittest.main()
