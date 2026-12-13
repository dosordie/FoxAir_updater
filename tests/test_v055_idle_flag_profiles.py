"""Pin the per-DTU idle-flag and readiness addresses (RE FoxAir_private b66ee20).

V1.0 keeps ota_info separate from sys_para and shifts the app layout, so the
V1.2 offsets must never be reused on the V1.0 base.
"""
import re
import unittest
from pathlib import Path

PAYLOAD = Path(__file__).resolve().parents[1] / "updater" / "dtu_ota" / "payload"


def _constants(name):
    text = (PAYLOAD / name).read_text(encoding="utf-8")
    values = {}
    for key in ("DTU_RUN_STEP_ADDR", "DTU_STA_ADDR", "BOARD_OTA_STEP_ADDR",
                "UART_SEND_FLAG_ADDR", "BOARD_SW_CODE_ADDR", "BOARD_SW_VERSION_ADDR",
                "OTA_IDLE_FLAG_ADDRS", "REQUIRE_MQTT_READY"):
        match = re.search(r"^%s=(.*)$" % key, text, re.M)
        assert match, key
        values[key] = match.group(1).strip().strip('"')
    return values


class IdleFlagProfileTests(unittest.TestCase):
    def test_v12_constants(self):
        c = _constants("dtu_ota_supervisor.sh")
        self.assertEqual(c["OTA_IDLE_FLAG_ADDRS"].split(),
                         [str(0x98A7C), str(0x98A7C + 0x0A), str(0x98A7C + 0x16), str(0x988FC), str(0x988FC + 1)])
        self.assertEqual(c["BOARD_OTA_STEP_ADDR"], str(0x98A7C + 0x18))
        self.assertEqual(c["DTU_RUN_STEP_ADDR"], str(0x988FC + 7))
        self.assertEqual(c["REQUIRE_MQTT_READY"], "false")

    def test_v10_constants_use_separate_ota_info_and_shifted_app(self):
        c = _constants("dtu_ota_supervisor_v10.sh")
        ota_info, app = 0x1292E4, 0x129180
        self.assertEqual(c["OTA_IDLE_FLAG_ADDRS"].split(),
                         [str(ota_info), str(ota_info + 0x0A), str(ota_info + 0x16), str(app + 2), str(app + 3)])
        self.assertEqual(c["BOARD_OTA_STEP_ADDR"], str(ota_info + 0x18))
        self.assertEqual(c["DTU_RUN_STEP_ADDR"], str(app + 9))
        self.assertEqual(c["DTU_STA_ADDR"], str(app + 10))
        self.assertEqual(c["BOARD_SW_CODE_ADDR"], str(0xA0C7D))
        self.assertEqual(c["BOARD_SW_VERSION_ADDR"], str(0xA0C86))
        self.assertEqual(c["REQUIRE_MQTT_READY"], "true")

    def test_v10_never_reuses_v12_addresses(self):
        v10 = set(_constants("dtu_ota_supervisor_v10.sh")["OTA_IDLE_FLAG_ADDRS"].split())
        v12 = set(_constants("dtu_ota_supervisor.sh")["OTA_IDLE_FLAG_ADDRS"].split())
        self.assertFalse(v10 & v12)


if __name__ == "__main__":
    unittest.main()
