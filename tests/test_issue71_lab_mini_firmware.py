"""LAB-ONLY mini test image: real validation path, deterministic, fenced off real DTUs."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from tools.phnix_ota.create_firmware_manifest import _analyse_firmware_identity
from updater.common.firmware_manifest import FirmwareManifest
from updater.dtu_ota.package import shell_payload_bytes

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mini", ROOT / "devtools/issue71_lab_mini_firmware.py")
mini = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mini)


class LabMiniFirmwareTests(unittest.TestCase):
    def test_image_passes_the_real_firmware_identity_and_manifest_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            data = mini.build(mini.DEFAULT_SIZE, mini.DISPLAY_VERSION)
            self.assertEqual(_analyse_firmware_identity(data, 0x08050000)[:3],
                             ("82400644", "0045", "V4.5"))
            out = Path(temp)
            (out / "FW4.56-LAB-MINI.bin").write_bytes(data)
            manifest = {
                "schema": "foxair-firmware-v1", "firmware_file": "FW4.56-LAB-MINI.bin",
                "software_code": "82400644", "display_version": "V4.5", "wire_version": "0045",
                "target_ssid": "0063", "size": len(data),
                "md5": hashlib.md5(data).hexdigest().upper(),
                "sha256": hashlib.sha256(data).hexdigest().upper(), "image_base": "0x08050000",
            }
            (out / "FW4.56-LAB-MINI.json").write_text(json.dumps(manifest))
            loaded = FirmwareManifest.load(out / "FW4.56-LAB-MINI.json")
            loaded.resolve_firmware(out / "FW4.56-LAB-MINI.json", None)

    def test_image_is_deterministic_small_and_marked(self):
        first = mini.build(mini.DEFAULT_SIZE, mini.DISPLAY_VERSION)
        self.assertEqual(first, mini.build(mini.DEFAULT_SIZE, mini.DISPLAY_VERSION))
        self.assertEqual(len(first), 24576)
        self.assertEqual(-(-len(first) // 168), 147)  # enough blocks for a 10 % crash point
        self.assertEqual(first.count(mini.LAB_MARKER), 1)

    def test_both_supervisors_refuse_the_marked_image_outside_the_lab(self):
        for name in ("dtu_ota_supervisor.sh", "dtu_ota_supervisor_v10.sh"):
            with self.subTest(name):
                source = shell_payload_bytes(ROOT / "updater/dtu_ota/payload" / name).decode()
                fence = ('    if grep -q FOXAIR-LAB-ONLY-TEST-IMAGE "$FIRMWARE" 2>/dev/null; then\n'
                         '        test -f /data/phnixIot4G.tls-lab || return 77\n')
                self.assertIn(fence, source)
                self.assertIn(b"FOXAIR-LAB-ONLY-TEST-IMAGE", mini.LAB_MARKER)
                # Fence runs during package validation, before any hook, service or OTA action.
                self.assertLess(source.index(fence), source.index("|| return 59"))


if __name__ == "__main__":
    unittest.main()
