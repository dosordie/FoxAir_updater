"""Local shell regressions for both separate completion watchdogs."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("sh") and os.name != "nt", "POSIX shell required")
class CompletionTests(unittest.TestCase):
    def exercise(self, offset, length, elapsed):
        results = []
        for name in ("dtu_ota_supervisor.sh", "dtu_ota_supervisor_v10.sh"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                source = (ROOT / "updater/dtu_ota/payload" / name).read_text()
                function = "observe_board_events() {" + source.split("observe_board_events() {", 1)[1].split("\nrefresh_progress()", 1)[0]
                script = f"""
HOOK_STATUS='{temp}/hook'
HOOK_RUNTIME='{temp}'
RUN_DIR='{temp}'
MONO_NOW=0 MONO_LAST_OFFSET=0 LAST_TRANSFER_UPTIME=0
LAST_GDB_UPTIME=0 LAST_OTA_UPTIME=0 GDB_EVENT_COUNT=0
C36E_EVENT_COUNT=0 C36E_LAST_STATUS=0 C36E_INITIAL_STATUS=0
FINALIZE_SINCE=100 TRACE_SINCE=0 TRACE_IDENTITY=''
SERVICE_PID=$$ TRANSFER_STARTED=true OFFSET={offset} LENGTH={length}
uptime_seconds() {{ echo {100 + elapsed}; }}
log_event() {{ :; }}
guarded_result() {{ echo "guard:$4"; exit 86; }}
{function}
observe_completion
echo ok
"""
                result = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
                results.append(result)
        return results

    def test_complete_transfer_times_out_without_terminal_evidence(self):
        for result in self.exercise(100, 100, 900):
            self.assertEqual(result.returncode, 86, result.stderr)
            self.assertIn("board_completion_timeout", result.stdout)

    def test_partial_transfer_stays_with_transfer_watchdog(self):
        for result in self.exercise(99, 100, 1000):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("ok", result.stdout)

    def test_short_finalization_wait_is_allowed(self):
        for elapsed in (20, 899):
            for result in self.exercise(100, 100, elapsed):
                self.assertEqual(result.returncode, 0, result.stderr)

