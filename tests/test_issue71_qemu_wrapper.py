"""Lab transport isolation: never select timeout/chroot or an unrelated socket."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

PATH = Path(__file__).resolve().parents[1] / "tools/testvm/work_lab/qemu_gdb_wrapper.py"
spec = importlib.util.spec_from_file_location("issue71_qemu_wrapper", PATH)
wrapper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wrapper)


@unittest.skipIf(os.name == "nt", "POSIX /proc symlink fixture")
class QemuWrapperTests(unittest.TestCase):
    def test_only_the_emulator_executable_is_a_target(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            for pid, executable in ((1, "/usr/bin/timeout"), (2, "/usr/bin/qemu-arm-static")):
                path = proc / str(pid)
                path.mkdir()
                (path / "exe").symlink_to(executable)
                (path / "cmdline").write_bytes(b"\0".join((b"qemu-arm-static", b"-g", b"12345", b"/data/phnixIot4G.tls-lab")))
                (path / "stat").write_text(f"{pid} (qemu-arm) " + " ".join(["S"] + ["0"] * 18 + ["777"]))
            self.assertIsNone(wrapper.qemu_identity(1, proc))
            self.assertEqual(wrapper.qemu_identity(2, proc), "777")

    def test_interrupt_requires_the_debuggers_own_loopback_connection(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            path = proc / "10"
            (path / "fd").mkdir(parents=True)
            (path / "net").mkdir()
            (path / "fd/4").symlink_to("socket:[999]")
            table = path / "net/tcp"
            row = "0: 0100007F:ABCD 0100007F:3039 01 0:0 00:0 0 0 0 999\n"
            table.write_text("header\n" + row)
            self.assertTrue(wrapper.owns_gdb_socket(10, proc))
            table.write_text("header\n" + row.replace(" 999", " 111"))
            self.assertFalse(wrapper.owns_gdb_socket(10, proc))
            table.write_text("header\n" + row.replace("0100007F:3039", "0100007F:303A"))
            self.assertFalse(wrapper.owns_gdb_socket(10, proc))
