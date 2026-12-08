"""Issue #71 regression: a crash-resume run must not reuse the lost hook's exit status.

Lab runs issue71-v12-resume-v35-03 and issue71-v12-resume-dev12-01 ended in
``detach_unconfirmed`` although the resume hook exited 0 (kernel wait4 status
0, exit proof ``0 <pid>``). The packaged hook-exit branch stores the LOST
hook's status (1) in HOOK_EXIT_RC; the success boundary only calls ``wait``
while HOOK_EXIT_RC is empty, so it judged the resume hook by the first hook.

These tests execute the PACKAGED byte stream's own code fragments (exactly
what is pushed to the DTU) in a POSIX shell: the hook-exit branch's
assignment, the real ``start_resume_hook`` function and the success
boundary's wait. Both separately maintained supervisors are covered.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from updater.dtu_ota.package import shell_payload_bytes

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT / "updater/dtu_ota/payload"
SUPERVISORS = ("dtu_ota_supervisor.sh", "dtu_ota_supervisor_v10.sh")
SUCCESS_WAIT = (
    'if test -z "$HOOK_EXIT_RC"; then\n'
    '                        wait "$HOOK_PID" 2>/dev/null; HOOK_EXIT_RC=$?\n'
    '                    fi\n'
)


def packaged(name: str) -> str:
    return shell_payload_bytes(PAYLOAD / name).decode("utf-8")


def function(source: str, name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", source, re.S | re.M)
    if not match:
        raise AssertionError(f"{name} not found")
    return match.group(0)


def lost_hook_branch(source: str) -> str:
    block = source.split('if ! kill -0 "$HOOK_PID" 2>/dev/null; then\n', 1)[1]
    lines = block.splitlines(keepends=True)[:2]
    assert lines[0].strip() == 'wait "$HOOK_PID" 2>/dev/null; hook_rc=$?', lines
    assert lines[1].strip() == "HOOK_EXIT_RC=$hook_rc", lines
    return "".join(lines)


SHELL = shutil.which("sh") if os.name != "nt" else None


@unittest.skipUnless(SHELL, "POSIX sh required")
class ResumeExitStatusTests(unittest.TestCase):
    def run_sequence(self, source: str, resume_rc: int) -> str:
        self.assertIn(SUCCESS_WAIT, source)
        with tempfile.TemporaryDirectory() as temp:
            hook = Path(temp) / "hook.sh"
            # Outlives start_resume_hook's own 2 s liveness check.
            hook.write_text(f"sleep 3\nexit {resume_rc}\n", encoding="utf-8")
            script = "\n".join([
                "set -u",
                f"RUN_DIR='{temp}' HOOK_STATUS='{temp}/hook-status.json' HOOK_LOG='{temp}/hook.log'",
                f"SHELL_BIN='{SHELL}' HOOK='{hook}' EXPECTED_BUILD=x RECOVERY_ATTEMPTS=1",
                "HOOK_EXIT_RC=''",
                function(source, "start_resume_hook"),
                # First hook is lost with status 1 (debugger ended before terminal).
                f"'{SHELL}' -c 'exit 1' & HOOK_PID=$!",
                "while kill -0 \"$HOOK_PID\" 2>/dev/null; do x=$(cat /dev/null); sleep 0.1; done",
                lost_hook_branch(source),
                "start_resume_hook || { echo start-failed; exit 9; }",
                "while kill -0 \"$HOOK_PID\" 2>/dev/null; do x=$(cat /dev/null); sleep 0.1; done",
                SUCCESS_WAIT,
                'echo "rc=$HOOK_EXIT_RC"',
            ])
            result = subprocess.run([SHELL, "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip().splitlines()[-1]

    def test_resume_hook_exit_zero_is_read_from_resume_hook(self):
        for name in SUPERVISORS:
            with self.subTest(name):
                self.assertEqual(self.run_sequence(packaged(name), 0), "rc=0")

    def test_resume_hook_failure_still_fails_closed(self):
        for name in SUPERVISORS:
            with self.subTest(name):
                self.assertEqual(self.run_sequence(packaged(name), 3), "rc=3")

    def test_without_reset_the_lost_hook_status_leaks(self):
        # Mutation probe: removing the reset reproduces the lab failure.
        for name in SUPERVISORS:
            with self.subTest(name):
                source = packaged(name)
                reset = "    HOOK_EXIT_RC=\n"
                self.assertEqual(function(source, "start_resume_hook").count(reset), 1)
                mutated = source.replace(reset, "", 1)
                self.assertEqual(self.run_sequence(mutated, 0), "rc=1")


class ResumeExitStatusStaticTests(unittest.TestCase):
    def test_reset_follows_resume_hook_start_in_both_supervisors(self):
        for name in SUPERVISORS:
            with self.subTest(name):
                body = function(packaged(name), "start_resume_hook")
                self.assertLess(body.index("HOOK_PID=$!"), body.index("    HOOK_EXIT_RC=\n"))

    def test_success_boundary_logs_every_input_before_deciding(self):
        for name in SUPERVISORS:
            with self.subTest(name):
                source = packaged(name)
                log_at = source.index("                    log_completion_checks\n")
                decide_at = source.index('if test "$HOOK_EXIT_RC" != 0 || test "$detached" != true ||')
                self.assertLess(log_at, decide_at)
                line = function(source, "log_completion_checks")
                for field in ("wait_rc=", "exit_proof=", "hook_pid=", "service_pid=",
                              "current_identity=", "state_tracer=", "markers=", "mqtt_guard="):
                    self.assertIn(field, line)


if __name__ == "__main__":
    unittest.main()
