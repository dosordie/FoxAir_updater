"""Real PTY exchange: target version appears only after status-5 acknowledgement."""
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "tools/testvm/work_lab/rs485_fault_emulator.py"
spec = importlib.util.spec_from_file_location("issue71_board", SOURCE)
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)


@unittest.skipIf(os.name == "nt", "POSIX PTY required")
class BoardCommitTests(unittest.TestCase):
    def test_committed_version_is_a_new_board_frame_not_the_offered_version_cache(self):
        import pty
        import select
        import tty
        master, slave = pty.openpty()
        tty.setraw(slave)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            firmware = bytes(range(174))
            (root / "firmware.bin").write_bytes(firmware)
            # Only the test peer's delays are compressed. Production runner
            # code, image validation and final status ordering are unchanged.
            code = ("import importlib.util; s=importlib.util.spec_from_file_location('b', "
                    + repr(str(SOURCE)) + "); b=importlib.util.module_from_spec(s); s.loader.exec_module(b); "
                    + "b.TIMING_PROFILES['fast']={k:0 for k in b.TIMING_PROFILES['fast']}; b.time.sleep=lambda _:None; b.main()")
            with (root / "error.log").open("w+") as errors:
                process = subprocess.Popen([sys.executable, "-c", code,
                    "--peer", os.ttyname(slave), "--transcript", str(root / "wire.txt"),
                    "--from-app", str(root / "from.bin"), "--to-app", str(root / "to.bin"),
                    "--firmware", str(root / "firmware.bin"), "--board-version", "0034",
                    "--v33-full-transfer", "--post-update-version-delay", "0.1"], stderr=errors)
                def exchange(frame, expected):
                    os.write(master, frame)
                    received = b""
                    deadline = time.monotonic() + 4
                    while time.monotonic() < deadline:
                        if select.select([master], [], [], .1)[0]:
                            received += os.read(master, 4096)
                            if expected in received:
                                return received
                        if process.poll() is not None:
                            break
                    errors.seek(0)
                    self.fail(f"missing {expected.hex()}: {errors.read()} transcript=" + (root / "wire.txt").read_text())
                try:
                    exchange(board.DEVICE_INFO_REQUEST, board.DEVICE_ID)
                    exchange(board.SOFTWARE_INFO_REQUEST, board.board_software_info_frame("0034"))
                    offer = board.frame_with_crc(bytes.fromhex("6310c35000070e0063") + b"824006440033")
                    exchange(offer, board.C36E_STATUS_1)
                    payload = b"\x00\x63" + len(firmware).to_bytes(4, "big") + hashlib.md5(firmware).hexdigest().encode()
                    exchange(board.frame_with_crc(bytes.fromhex("6310c357001326") + payload), board.C36E_STATUS_2)
                    exchange(board.SOFTWARE_INFO_REQUEST, board.board_software_info_frame("0034"))
                    for block in (1, 2):
                        data = firmware[(block - 1) * 168:block * 168].ljust(168, b"\xff")
                        header = bytes.fromhex("6310c5a80057a800630002") + block.to_bytes(2, "big")
                        exchange(board.frame_with_crc(header + data), b"\x63\x10\xc3\x71")
                    ack3 = board.frame_with_crc(bytes.fromhex("6310c37b00020400630003"))
                    # Wrong C37B status must not advance promotion.
                    wrong_ack = board.frame_with_crc(bytes.fromhex("6310c37b00020400630004"))
                    os.write(master, wrong_ack)
                    time.sleep(.3)
                    exchange(board.SOFTWARE_INFO_REQUEST, board.board_software_info_frame("0034"))
                    exchange(ack3, board.C36E_STATUS_5)
                    ack5 = board.frame_with_crc(bytes.fromhex("6310c37b00020400630005"))
                    # A CRC-invalid status-5 acknowledgement must not commit.
                    os.write(master, ack5[:-1] + bytes([ack5[-1] ^ 1]))
                    time.sleep(.3)
                    exchange(board.SOFTWARE_INFO_REQUEST, board.board_software_info_frame("0034"))
                    exchange(ack5, board.board_software_info_frame("0033"))
                    exchange(board.SOFTWARE_INFO_REQUEST, board.board_software_info_frame("0033"))
                finally:
                    process.terminate()
                    process.wait(timeout=3)
        os.close(master)
        os.close(slave)
