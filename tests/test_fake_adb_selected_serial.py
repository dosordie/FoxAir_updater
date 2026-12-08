"""Smart-socket queries made by real adb -s before selecting transport."""
import importlib.util
from pathlib import Path
import unittest

PATH = Path(__file__).resolve().parents[1] / "tools/testvm/fake_adb/foxair_fake_adb_server.py"
spec = importlib.util.spec_from_file_location("issue71_fake_adb_server", PATH)
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class Writer:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    async def drain(self):
        pass


class SelectedSerialTests(unittest.IsolatedAsyncioTestCase):
    async def test_pinned_serial_features_and_identity_queries(self):
        service = object.__new__(server.FakeAdbServer)
        service.serial = "foxair-vm"
        service.transport_available = lambda: True
        service.device_state = lambda: "device"
        for query, answer in (("features", "shell_v2"), ("get-state", "device"), ("get-serialno", "foxair-vm")):
            writer = Writer()
            self.assertEqual(await service.host_service(f"host-serial:foxair-vm:{query}", writer), (True, False))
            self.assertTrue(writer.data.startswith(b"OKAY"))
            self.assertEqual(writer.data[8:].decode(), answer)
        for selected, online in (("other-device", True), ("foxair-vm", False)):
            service.transport_available = lambda: online
            writer = Writer()
            await service.host_service(f"host-serial:{selected}:features", writer)
            self.assertTrue(writer.data.startswith(b"FAIL"))
