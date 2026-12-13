"""LAB ONLY: a QEMU service still at its GDB stub gets the idle readiness tuple."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.testvm.fake_adb import qemu_permissive_backend as permissive

work = permissive.work


class ReadinessSeedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.binary = Path(temp.name) / "phnixIot4G"
        self.binary.write_bytes(b"lab-service")
        self.mem = Path(temp.name) / "mem"
        self.mem.write_bytes(bytes(64))
        digest = hashlib.sha256(self.binary.read_bytes()).hexdigest()
        self.fields = ((10, b"\x0b"), (11, b"\x04"), (20, b"\x0c"), (32, b"\0\0\0\0"))
        real_open = os.open
        self.enterContext(mock.patch.dict(work._LAB_READINESS_TUPLES, {digest: self.fields}))
        self.enterContext(mock.patch.object(work, "root_path", lambda remote: self.binary))
        self.enterContext(mock.patch.object(work.os, "open",
                                            lambda path, flags: real_open(self.mem, flags)))

    def byte(self, offset):
        return self.mem.read_bytes()[offset]

    def test_uninitialised_service_is_seeded(self):
        self.assertTrue(work.seed_uninitialized_readiness(123))
        self.assertEqual((self.byte(10), self.byte(11), self.byte(20)), (11, 4, 12))

    def test_running_service_is_left_alone(self):
        data = bytearray(self.mem.read_bytes()); data[10] = 7; data[20] = 6
        self.mem.write_bytes(bytes(data))
        self.assertFalse(work.seed_uninitialized_readiness(123))
        self.assertEqual((self.byte(10), self.byte(11), self.byte(20)), (7, 0, 6))

    def test_unknown_service_build_is_left_alone(self):
        self.binary.write_bytes(b"other build")
        self.assertFalse(work.seed_uninitialized_readiness(123))
        self.assertEqual(self.mem.read_bytes(), bytes(64))

    def test_preflight_seeds_only_through_the_guarded_path(self):
        calls = []
        with mock.patch.object(permissive, "service_pids", lambda: [42]), \
                mock.patch.object(work, "seed_uninitialized_readiness", calls.append):
            permissive._seed_paused_qemu_service_readiness(
                "SH=/bin/sh; \"$SH\" '/data/x/payload/dtu_ota_supervisor.sh' preflight 'r1'")
            permissive._seed_paused_qemu_service_readiness("cat /data/x/payload/dtu_ota_supervisor.sh")
        self.assertEqual(calls, [42])


if __name__ == "__main__":
    unittest.main()
