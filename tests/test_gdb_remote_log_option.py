"""Research-only GDB remote-protocol log: off by default, inert for the OTA flow."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PAYLOAD = Path(__file__).resolve().parents[1] / "updater/dtu_ota/payload"
HOOKS = [PAYLOAD / n for n in ("phnix_ota_runtime_hook", "phnix_ota_runtime_hook_v10")]


def function(source, name):
    return name + "() {" + source.split(name + "() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"


class GdbRemoteLogOptionTests(unittest.TestCase):
    def test_enable_marker_is_a_fixed_runner_path(self):
        for hook in HOOKS:
            with self.subTest(hook=hook.name):
                self.assertIn("GDB_REMOTE_LOG_ENABLE=/data/foxair_ota_runner/gdb-remote-log.enable\n", hook.read_text())

    def test_only_main_and_resume_sessions_get_the_option(self):
        for hook in HOOKS:
            with self.subTest(hook=hook.name):
                text = hook.read_text()
                self.assertEqual(text.count("$(gdb_remote_log_args "), 2)
                self.assertIn('"$GDB_BIN" -q -batch $(gdb_remote_log_args main) -x "$GDB_SCRIPT" > "$STATE_DIR/gdb.log" 2>&1 &', text)
                self.assertIn('"$GDB_BIN" -q -batch $(gdb_remote_log_args resume) -x "$GDB_SCRIPT" > "$STATE_DIR/gdb-resume.log" 2>&1 &', text)

    @unittest.skipUnless(shutil.which("sh") and os.name != "nt", "POSIX shell required")
    def test_disabled_adds_nothing_and_enabled_writes_session_log_script(self):
        for hook in HOOKS:
            with self.subTest(hook=hook.name), tempfile.TemporaryDirectory() as temp:
                fn = function(hook.read_text(), "gdb_remote_log_args")
                script = (f'STATE_DIR={temp}\nGDB_REMOTE_LOG_ENABLE={temp}/enable\n{fn}\n'
                          'printf "off=[%s]\\n" "$(gdb_remote_log_args main)"\n'
                          'test ! -e "$STATE_DIR/gdb-remote-main.gdb"\n'
                          'touch "$GDB_REMOTE_LOG_ENABLE"\n'
                          'printf "on=[%s]\\n" "$(gdb_remote_log_args resume)"\n'
                          'cat "$STATE_DIR/gdb-remote-resume.gdb"\n')
                out = subprocess.run(["sh", "-ec", script], capture_output=True, text=True, timeout=10)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn("off=[]", out.stdout)
                self.assertIn(f"on=[-x {temp}/gdb-remote-resume.gdb]", out.stdout)
                self.assertIn(f"set remotelogfile {temp}/gdb-remote-resume.log", out.stdout)


if __name__ == "__main__":
    unittest.main()
