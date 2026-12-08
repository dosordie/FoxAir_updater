"""Exercise the complete board peer on a PTY, including phase-time repeats."""
import hashlib
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest

from tools.testvm.work_lab import rs485_fault_emulator as board


class StreamTests(unittest.TestCase):
    def test_bad_crc_is_ignored_without_losing_the_next_valid_request(self):
        good = board.frame_with_crc(bytes.fromhex('63 10 c3 7b 00 02 04 00 63 00 03'))
        bad = good[:-1] + bytes([good[-1] ^ 1])
        stream = board.DtuFrameStream()
        self.assertEqual(list(stream.feed(bad + good)), [good])
        self.assertEqual(stream.invalid_frames, 1)

    def test_fragmented_and_coalesced_requests_preserve_every_frame(self):
        frames = [board.DEVICE_INFO_REQUEST, board.PRODUCT_KEY_ACK,
                  board.frame_with_crc(bytes.fromhex('63 10 c3 7b 00 02 04 00 63 00 03'))]
        stream = board.DtuFrameStream()
        self.assertEqual(list(stream.feed(b''.join(frames)[:5])), [])
        self.assertEqual(list(stream.feed(b''.join(frames)[5:])), frames)

    def test_status_ack_requires_exact_status_ssid_and_crc(self):
        good = board.frame_with_crc(bytes.fromhex('63 10 c3 7b 00 02 04 00 63 00 03'))
        self.assertTrue(board.matching_status_ack(good, 3))
        self.assertFalse(board.matching_status_ack(good, 5))
        wrong_ssid = board.frame_with_crc(good[:-2].replace(b'\x00\x63', b'\x00\x64'))
        self.assertFalse(board.matching_status_ack(wrong_ssid, 3))
        self.assertFalse(board.matching_status_ack(good[:-1] + bytes([good[-1] ^ 1]), 3))


@unittest.skipUnless(sys.platform.startswith('linux'), 'requires Linux PTYs')
class NonblockingBoardTests(unittest.TestCase):
    def exercise(self, legacy):
        import pty
        import tty
        master, slave = pty.openpty()
        tty.setraw(slave)
        try:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                firmware = bytes(range(169))
                (root / 'fw').write_bytes(firmware)
                # Short deterministic lab deadlines, without changing production
                # fast/real profiles or accepting any synthetic DTU state.
                entry = ('from tools.testvm.work_lab import rs485_fault_emulator as b; '
                         'b.TIMING_PROFILES["fast"].update(staging_verify=2,status_visible=.2,promotion=2); b.main()')
                command = [sys.executable, '-c', entry, '--peer', os.ttyname(slave),
                           '--transcript', str(root/'trace'), '--from-app', str(root/'rx'),
                           '--to-app', str(root/'tx'), '--v33-full-transfer', '--firmware', str(root/'fw'),
                           '--post-update-version-delay', '.1', '--uart-status-gap', '.2']
                if legacy:
                    command.append('--legacy-final-padding')
                proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                received = bytearray()
                def send(frame):
                    os.write(master, frame)
                def await_frame(expected, timeout=2):
                    deadline = time.monotonic() + timeout
                    while time.monotonic() < deadline:
                        position = received.find(expected)
                        if position >= 0:
                            del received[:position + len(expected)]
                            return
                        if proc.poll() is not None:
                            self.fail(proc.stderr.read().decode())
                        if select.select([master], [], [], .02)[0]:
                            received.extend(os.read(master, 8192))
                    self.fail(f'No frame {expected.hex()} ({received.hex()})')
                def status_ack(status):
                    return board.frame_with_crc(bytes.fromhex('63 10 c3 7b 00 02 04 00 63') + status.to_bytes(2,'big'))
                try:
                    offer = board.frame_with_crc(bytes.fromhex('63 10 c3 50 00 07 0e 00 63') + b'824006440034')
                    send(offer)
                    await_frame(board.C36E_STATUS_1)
                    metadata = board.frame_with_crc(bytes.fromhex('63 10 c3 57 00 13 26 00 63') + len(firmware).to_bytes(4,'big') + hashlib.md5(firmware).hexdigest().encode())
                    send(metadata)
                    await_frame(board.C36E_STATUS_2)
                    blocks = []
                    for block in (1, 2):
                        payload = firmware[(block-1)*168:block*168].ljust(168, b'\0' if legacy else b'\xff')
                        count = 0x54 if legacy and block == 2 else 0x57
                        frame = board.frame_with_crc(b'\x63\x10\xc5\xa8' + count.to_bytes(2,'big') + b'\xa8\x00\x63\x00\x02' + block.to_bytes(2,'big') + payload)
                        blocks.append(frame)
                        send(frame)
                        _, ack = board.completion_replay_ack(ssid=99,total=2,block=block,block_size=168,total_blocks=2,payload=payload,firmware=firmware,padding=b'\0' if legacy else b'\xff')
                        await_frame(ack)
                    # During staging, repeated final data must be ACKed promptly,
                    # rather than sitting behind the two-second phase wait.
                    send(blocks[-1])
                    await_frame(ack, timeout=1)
                    await_frame(board.C36E_STATUS_3, timeout=3)
                    send(status_ack(5))  # valid CRC, wrong phase: no promotion
                    send(blocks[-1])
                    await_frame(ack, timeout=1)
                    self.assertNotIn('promotion-start', (root/'trace').read_text())
                    send(status_ack(3))
                    send(blocks[-1])  # must also stay responsive during promotion
                    await_frame(ack, timeout=1)
                    await_frame(board.C36E_STATUS_5, timeout=4)
                    send(status_ack(5))
                    await_frame(board.board_software_info_frame('0034'))
                    # Ordinary reads still work after completion.
                    send(board.DEVICE_INFO_REQUEST)
                    await_frame(board.frame_with_crc(b'\x63\x03\xb4' + board.DEVICE_ID + bytes(180-len(board.DEVICE_ID))))
                    trace = (root/'trace').read_text()
                    self.assertIn('VERIFIED promotion status=5 acked', trace)
                    tx_times = [float(line.split()[0]) for line in trace.splitlines() if ' BOARD -> DTU TX ' in line]
                    self.assertTrue(all(b-a >= .19 for a,b in zip(tx_times, tx_times[1:])), tx_times)
                finally:
                    proc.terminate()
                    proc.wait(timeout=3)
                    proc.stderr.close()
        finally:
            os.close(master)
            os.close(slave)

    def test_v12_phase_timers_do_not_block_uart(self):
        self.exercise(False)

    def test_v10_short_final_block_and_phase_timers(self):
        self.exercise(True)
