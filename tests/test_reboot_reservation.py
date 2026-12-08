"""Issue #71: the DTU reboot reservation must never orphan and block updates.

Runs the real reboot shell script, the real host-side probe and the real
supervisor predicate against live processes, with the device paths redirected
into a temporary directory.
"""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from updater.common.dtu_reboot import REBOOT_IDLE, RESERVATION_LOCK, RESERVATION_PROBE

PAYLOAD = Path(__file__).resolve().parents[1] / "updater/dtu_ota/payload"
SUPERVISORS = [PAYLOAD / "dtu_ota_supervisor.sh", PAYLOAD / "dtu_ota_supervisor_v10.sh"]


def boot():
    return Path("/proc/sys/kernel/random/boot_id").read_text().replace("\n", "").replace(" ", "")


def ticks(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def function(source, name):
    return name + "() {" + source.split(name + "() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"


@unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/sys/kernel/random/boot_id").exists()
                     and shutil.which("sh"), "Linux procfs required")
class RebootReservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="reboot-reservation-"))
        self.lock = self.temp / "foxair-dtu-reboot.lock"
        self.active = self.temp / "active.lock"
        self.owner = subprocess.Popen(["sleep", "300"])

    def tearDown(self):
        self.owner.kill()
        self.owner.wait()
        shutil.rmtree(self.temp, ignore_errors=True)

    def script(self, text, blocking_check=None):
        text = text.replace(RESERVATION_LOCK, str(self.lock))
        text = text.replace("/data/foxair_ota_runner/active.lock", str(self.active))
        text = text.replace("/tmp/phnix_ota_hook/", str(self.temp / "hook-") + "/")
        if blocking_check:
            text = text.replace("test ! -e " + str(self.active) + " || exit 72", blocking_check)
        # Never reach the real reboot command in a test.
        return text.replace("command -v reboot >/dev/null || exit 74", "exit 74")

    def reserve(self, owner):
        self.lock.mkdir()
        if owner is not None:
            (self.lock / "owner").write_text(owner)

    def live_owner(self):
        return f"{self.owner.pid}:{ticks(self.owner.pid)} {boot()}\n"

    def probe(self):
        return subprocess.run(["sh", "-c", self.script(RESERVATION_PROBE)], capture_output=True,
                              text=True, timeout=10).stdout.strip()

    def supervisor_active(self, path):
        source = path.read_text()
        script = "set -u\n" + "".join(function(source, n) for n in (
            "boot_fingerprint", "process_identity", "reboot_reservation_active"))
        script = script.replace("/tmp/foxair-dtu-reboot.lock", str(self.lock))
        script += "if reboot_reservation_active; then echo ACTIVE; else echo INACTIVE; fi\n"
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=10).stdout.strip()

    def test_probe_and_supervisor_agree_for_every_owner_state(self):
        cases = {
            "free": (None, "FREE", "INACTIVE"),
            "live": ("live", "RESERVED", "ACTIVE"),
            "legacy-no-owner": ("", "RESERVED", "ACTIVE"),
            "malformed": ("x y z\n", "RESERVED", "ACTIVE"),
            "other-boot": ("other-boot", "STALE", "INACTIVE"),
            "dead-owner": ("dead", "STALE", "INACTIVE"),
            "reused-pid": ("reused", "STALE", "INACTIVE"),
        }
        for label, (kind, probe, active) in cases.items():
            with self.subTest(label=label):
                shutil.rmtree(self.lock, ignore_errors=True)
                if kind is not None:
                    owner = {
                        "live": self.live_owner(),
                        "": None,
                        "other-boot": f"{self.owner.pid}:{ticks(self.owner.pid)} 00000000-other\n",
                        "dead": f"999999999:1 {boot()}\n",
                        "reused": f"{self.owner.pid}:1 {boot()}\n",
                    }.get(kind, kind)
                    self.reserve(owner)
                self.assertEqual(self.probe(), probe)
                for path in SUPERVISORS:
                    self.assertEqual(self.supervisor_active(path), active, path.name)

    def test_reboot_script_reaps_only_stale_reservations_and_releases_on_refusal(self):
        self.active.mkdir()  # an OTA lock exists -> the script refuses (72) after reserving
        self.reserve(f"999999999:1 {boot()}\n")
        result = subprocess.run(["sh", "-c", self.script(REBOOT_IDLE)], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 72)
        self.assertFalse(self.lock.exists(), "refusal must release the reservation")
        self.assertFalse(Path(str(self.lock) + ".reap").exists())
        for owner in (self.live_owner(), None):
            with self.subTest(owner=owner):
                self.reserve(owner)
                result = subprocess.run(["sh", "-c", self.script(REBOOT_IDLE)], capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 71)
                self.assertTrue(self.lock.is_dir(), "a live or unknown owner must never be reaped")
                shutil.rmtree(self.lock)

    def test_dropped_adb_session_before_reboot_releases_the_reservation(self):
        marker = self.temp / "waiting"
        script = self.script(REBOOT_IDLE, blocking_check=f"touch {marker}; sleep 30")
        shell = subprocess.Popen(["sh", "-c", script], start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(marker.exists())
        self.assertEqual(self.probe(), "RESERVED")
        os.killpg(shell.pid, signal.SIGHUP)  # adbd closes the session
        shell.wait(timeout=10)
        self.assertFalse(self.lock.exists(), "hang-up before reboot must not orphan the reservation")

    def test_owner_killed_hard_leaves_a_stale_not_a_blocking_reservation(self):
        marker = self.temp / "waiting"
        script = self.script(REBOOT_IDLE, blocking_check=f"touch {marker}; sleep 30")
        shell = subprocess.Popen(["sh", "-c", script], start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.killpg(shell.pid, signal.SIGKILL)
        shell.wait(timeout=10)
        self.assertTrue(self.lock.exists())
        self.assertEqual(self.probe(), "STALE")
        for path in SUPERVISORS:
            self.assertEqual(self.supervisor_active(path), "INACTIVE", path.name)


if __name__ == "__main__":
    unittest.main()
