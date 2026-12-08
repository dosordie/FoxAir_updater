#!/usr/bin/env python3
"""PHNIX board peer for a dynamically staged local OTA image."""

import argparse
import hashlib
import json
import os
import selectors
import time
from pathlib import Path

try:
    from .serial_scheduler import WireScheduler
except ImportError:  # standalone installed lab tool
    try:
        from serial_scheduler import WireScheduler
    except ImportError:  # importlib-loaded test module from repository root
        from tools.testvm.work_lab.serial_scheduler import WireScheduler


class DtuFrameStream:
    """Split fragmented/coalesced DTU requests without dropping trailing frames."""
    def __init__(self):
        self.pending = bytearray()
        self.invalid_frames = 0

    def feed(self, data):
        self.pending.extend(data)
        while len(self.pending) >= 8:
            if self.pending[0] != 0x63 or self.pending[1] not in (3, 16):
                del self.pending[0]
                continue
            # FC03 requests and generic FC10 acknowledgements are eight bytes.
            if self.pending[1] == 3 or crc16_modbus(self.pending[:6]) == self.pending[6:8]:
                size = 8
            else:
                size = (15 if self.pending[2:4] == b'\xc5\xa8' else 9) + self.pending[6]
            if len(self.pending) < size:
                return
            frame = bytes(self.pending[:size])
            del self.pending[:size]
            if crc16_modbus(frame[:-2]) != frame[-2:]:
                # Like a Modbus receiver, ignore a damaged request without
                # taking down the peer or losing subsequent complete frames.
                self.invalid_frames += 1
                continue
            yield frame


def matching_status_ack(frame, status):
    return frame == frame_with_crc(
        bytes.fromhex('63 10 c3 7b 00 02 04 00 63') + status.to_bytes(2, 'big')
    )


DEVICE_INFO_REQUEST = bytes.fromhex("63 03 07 d1 00 5a 9c fe")
STATUS_HANDSHAKE_REQUEST = bytes.fromhex("63 03 00 06 00 01 6c 49")
SOFTWARE_INFO_REQUEST = bytes.fromhex("63 03 00 04 00 01 cd 89")
PRODUCT_KEY_ACK = bytes.fromhex("63 10 00 c8 00 10 48 79")
C544_STATUS_7 = bytes.fromhex("63 10 C3 7B 00 02 04 00 63 00 07 B5 A8")
C544_STATUS_7_CONFIRM = bytes.fromhex("63 10 C3 7B 00 02 05 D7")
DEVICE_ID = b"LABDEVICE001"
# V3.3 copies exactly eleven ProductKey bytes into a 32-byte FC10 block.  The
# remaining bytes are synthetic zero-initialised simulator padding; live data
# has not established that every board always clears this reserve area.
PRODUCT_KEY = b"a5cVutQfC8x" + bytes(21)
C350_CONFIRM = bytes.fromhex("63 10 C3 50 00 01 02 00 00 E8 6E")
C357_CONFIRM = bytes.fromhex("63 10 C3 57 00 01 02 00 00 E9 D9")
C36E_STATUS_1 = bytes.fromhex("63 10 C3 6E 00 03 06 00 63 00 01 00 A8 65 18")
C36E_STATUS_2 = bytes.fromhex("63 10 C3 6E 00 03 06 00 63 00 02 00 A8 95 18")
C36E_STATUS_3 = bytes.fromhex("63 10 C3 6E 00 03 06 00 63 00 03 00 A8 C4 D8")
C36E_STATUS_5 = bytes.fromhex("63 10 C3 6E 00 03 06 00 63 00 05 00 A8 24 D9")
TIMING_PROFILES = {
    # Existing developer-friendly behavior.
    "fast": {
        "minimum_block_period": 0.0,
        "staging_verify": 3.0,
        "status_visible": 3.0,
        "promotion": 12.0,
    },
    # Measured V3.3 -> V3.4 live update on 2026-08-28:
    # C5A8 28:56, final ACK -> status 3 about 2 s, status 3 -> status 5 about 5:14.
    "real-v34": {
        "minimum_block_period": 1736.0 / 1725.0,
        "staging_verify": 2.0,
        "status_visible": 3.0,
        "promotion": 311.0,
    },
}


def crc16_modbus(data: bytes) -> bytes:
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return bytes((crc & 0xFF, crc >> 8))


def frame_with_crc(data: bytes) -> bytes:
    return data + crc16_modbus(data)


def board_software_info_frame(board_version: str) -> bytes:
    if len(board_version) != 4 or not board_version.isdigit():
        raise ValueError("board version must be exactly four digits")
    payload = (
        b"\x00\x63" + b"82300314" + b"0000"
        + b"82400644" + board_version.encode("ascii")
    )
    return frame_with_crc(b"\x63\x10\xc5\x44\x00\x0d\x1a" + payload)


def completion_replay_ack(
    *, ssid: int, total: int, block: int, block_size: int,
    total_blocks: int, payload: bytes, firmware: bytes, padding: bytes = b"\xff",
) -> tuple[int, bytes]:
    """Validate an already completed C5A8 block and repeat its C371 ACK."""
    if (ssid, total, block_size) != (0x63, total_blocks, 168):
        raise RuntimeError(
            f"bad completion C5A8 header: ssid={ssid} total={total} "
            f"block={block} size={block_size}"
        )
    if block < 1 or block > total_blocks:
        raise RuntimeError(
            f"completion C5A8 block {block} outside 1..{total_blocks}"
        )
    start = (block - 1) * block_size
    expected = firmware[start:start + block_size]
    expected_padded = expected + padding * (block_size - len(expected))
    if payload != expected_padded:
        raise RuntimeError(f"firmware mismatch in completion replay block {block}")
    ack_b = 2 if block == total_blocks else 1
    ack = frame_with_crc(
        b"\x63\x10\xc3\x71\x00\x04\x08\x00\x63\x00\x01"
        + ack_b.to_bytes(2, "big")
        + block.to_bytes(2, "big")
    )
    return ack_b, ack


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--peer", required=True)
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--from-app", required=True)
    parser.add_argument("--to-app", required=True)
    parser.add_argument(
        "--v33-ota-handshake", action="store_true",
        help="enable only C350/C357 confirmations and C36E statuses 1/2; no block ACKs",
    )
    parser.add_argument(
        "--v33-full-transfer", action="store_true",
        help="validate every C5A8 block and ACK it; emulator never flashes",
    )
    parser.add_argument("--firmware", help="firmware staged by the updater; loaded after C357")
    parser.add_argument("--board-version", default="0033", help="installed four-digit wire version")
    parser.add_argument("--post-update-version-delay", type=float, default=3.0)
    parser.add_argument("--legacy-final-padding", action="store_true",
                        help="validate the V1.0 short final block with zero padding")
    parser.add_argument(
        "--timing-profile", default="fast", choices=tuple(TIMING_PROFILES),
        help="fast developer timing or measured V3.4 live-update timing",
    )
    parser.add_argument("--resume-state", help="persist next confirmed C5A8 block across LTE restarts")
    parser.add_argument("--resume-timing", choices=("off", "original", "fast"), default="off",
                        help="C5A8 inactivity -> fallback -> unsolicited C544; original 2x466.667s, fast 2x40s")
    parser.add_argument(
        "--fault-scenario", default="success",
        choices=("success", "c350-status0", "no-c350-status", "no-c357-status",
                 "no-block-ack", "wrong-block-ack", "wrong-ssid-ack", "drop-first-block-ack"),
    )
    parser.add_argument("--uart-frame-gap", type=float, default=0.2)
    parser.add_argument("--uart-status-gap", type=float, default=1.0,
                        help="quiet gap before/after non-C371 frames; DTU accumulates reads at 200ms")
    parser.add_argument("--uart-turnaround", type=float, default=0.04)
    parser.add_argument("--cancel-ack", action="store_true")
    return parser.parse_args()


def resolve_staged_firmware(configured: str, offered_size: int, offered_md5: str) -> bytes:
    """Resolve the one staged image that exactly matches C357 metadata.

    The legacy controller uses /data/phnix_local_ota, while the autonomous
    runner stages per run.  Selection happens once at C357 and is content
    pinned; old diagnostic runs therefore cannot substitute another image.
    """
    configured_path = Path(configured)
    candidates = [configured_path]
    parts = configured_path.parts
    try:
        data_index = parts.index("data")
    except ValueError:
        data_index = -1
    if data_index > 0:
        rootfs = Path(*parts[:data_index])
        runs = rootfs / "data/foxair_ota_runner/runs"
        candidates.extend(sorted(
            runs.glob("*/payload/firmware.bin"),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        ))
    seen = set()
    for candidate in candidates:
        try:
            identity = candidate.resolve()
            if identity in seen or candidate.stat().st_size != offered_size:
                continue
            seen.add(identity)
            payload = candidate.read_bytes()
        except OSError:
            continue
        if hashlib.md5(payload).hexdigest().lower() == offered_md5.lower():
            return payload
    raise RuntimeError(
        f"no staged firmware matches C357 size={offered_size} md5={offered_md5}"
    )


def main():
    args = parse_args()
    timing = TIMING_PROFILES[args.timing_profile]
    if args.v33_full_transfer and not args.firmware:
        raise SystemExit("--v33-full-transfer requires --firmware")
    expected_firmware = b""
    offered_version = ""
    offered_size = 0
    offered_md5 = ""
    total_blocks = 0
    fd = os.open(args.peer, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    selector = selectors.DefaultSelector()
    selector.register(fd, selectors.EVENT_READ)
    stream = DtuFrameStream()
    wire = WireScheduler(gap=args.uart_frame_gap, turnaround=args.uart_turnaround)
    phase_deadline = None
    final_ack = None
    device_id_sent = False
    product_key_sent = False
    c350_done = False
    c357_done = False
    next_block = 1
    resume = {}
    if args.resume_state and os.path.exists(args.resume_state):
        with open(args.resume_state, "r", encoding="utf-8") as state_file:
            resume = json.load(state_file)
        next_block = int(resume.get("next_block", 1))
        if next_block < 1:
            raise SystemExit(f"invalid persisted next_block: {next_block}")
    first_block_seen = 0
    reconstructed = bytearray()
    completion_state = "transfer"
    last_c5a8_seen_at = None
    post_version_report_at = None
    resume_last_block = resume.get("last_block_at")
    resume_stage = resume.get("resume_stage", "receiving")
    resume_interval = 1400.0 / 3 if args.resume_timing == "original" else 40.0

    def persist_resume():
        if not args.resume_state:
            return
        state_tmp = args.resume_state + ".new"
        with open(state_tmp, "w", encoding="utf-8") as state_file:
            json.dump({"next_block": next_block, "confirmed_offset": (next_block - 1) * 168,
                       "last_block_at": resume_last_block, "resume_stage": resume_stage}, state_file)
            state_file.flush()
            os.fsync(state_file.fileno())
        os.replace(state_tmp, args.resume_state)
    with open(args.transcript, "a", encoding="utf-8", buffering=1) as transcript, \
         open(args.from_app, "ab", buffering=0) as from_app, \
         open(args.to_app, "ab", buffering=0) as to_app:
        if args.v33_full_transfer:
            mode = (
                "dynamic validated OTA simulation; C5A8 ACK, status 3/5, "
                "promotion and commit enabled"
            )
        elif args.v33_ota_handshake:
            mode = "dynamic handshake only; C5A8 ACK disabled"
        else:
            mode = "identity-only; OTA disabled"
        transcript.write(
            f"{time.time():.6f} START {mode}; timing={args.timing_profile} "
            f"block-period-min={timing['minimum_block_period']:.3f}s "
            f"staging={timing['staging_verify']:.0f}s "
            f"promotion-total={timing['status_visible'] + timing['promotion']:.0f}s\n"
        )
        def send(payload, *, key=None, at=None):
            priority = 0 if payload[2:4] == b'\xc3\x71' else 1
            wire.enqueue(payload, priority=priority, key=key, at=at,
                         separation=args.uart_frame_gap if priority == 0 else args.uart_status_gap)

        while True:
            now = time.monotonic()
            if phase_deadline is not None and now >= phase_deadline:
                phase_deadline = None
                if completion_state == 'staging-verification':
                    send(C36E_STATUS_3, key='status3')
                    completion_state = 'status3-queued'
                elif completion_state == 'promotion-visible':
                    transcript.write(f"{time.time():.6f} PHASE promotion-start duration={timing['promotion']:.0f}s\n")
                    phase_deadline = now + timing['promotion']
                    completion_state = 'promotion'
                elif completion_state == 'promotion':
                    send(C36E_STATUS_5, key='status5')
                    completion_state = 'status5-queued'
            sent = wire.flush(lambda payload: os.write(fd, payload))
            if sent is not None:
                to_app.write(sent.payload)
                transcript.write(f"{time.time():.6f} BOARD -> DTU TX {sent.payload.hex(' ')}\n")
                if completion_state == 'await-final-ack' and sent.payload == final_ack:
                    completion_state = 'staging-verification'
                    phase_deadline = time.monotonic() + timing['staging_verify']
                    transcript.write(f"{time.time():.6f} PHASE staging-verification-start duration={timing['staging_verify']:.0f}s\n")
                elif sent.payload == C36E_STATUS_3 and completion_state == 'status3-queued':
                    completion_state = 'wait-status3-ack'
                elif sent.payload == C36E_STATUS_5 and completion_state == 'status5-queued':
                    completion_state = 'wait-status5-ack'
            if post_version_report_at is not None and time.monotonic() >= post_version_report_at:
                version_report = board_software_info_frame(args.board_version)
                send(version_report)

                transcript.write(f"{time.time():.6f} QUEUED BOARD -> DTU c544-post-update version={args.board_version} {version_report.hex(' ')}\n")
                post_version_report_at = None
            if args.resume_timing != "off" and resume_last_block is not None:
                idle = time.time() - resume_last_block
                if resume_stage == "receiving" and idle >= resume_interval:
                    resume_stage = "fallback"
                    c350_done = c357_done = False
                    persist_resume()
                    transcript.write(f"{time.time():.6f} RESUME interblock-timeout idle={idle:.3f}s staging-retained next_block={next_block}\n")
                if resume_stage == "fallback" and idle >= 2 * resume_interval and product_key_sent:
                    frame = board_software_info_frame(args.board_version)
                    send(frame)

                    resume_stage = "c544-sent"
                    persist_resume()
                    transcript.write(f"{time.time():.6f} QUEUED BOARD -> DTU c544-resume-timeout idle={idle:.3f}s {frame.hex(' ')}\n")
            timeout = wire.timeout()
            for deadline in (phase_deadline, post_version_report_at):
                if deadline is not None:
                    timeout = min(timeout, max(0, deadline - time.monotonic()))
            for _, _ in selector.select(timeout=timeout):
                try:
                    # The splitter retains fragmented tails and processes all
                    # complete requests, including ACK + next block in one read.
                    data = os.read(fd, 4096)
                except BlockingIOError:
                    continue
                if not data:
                    continue
                from_app.write(data)
                transcript.write(f"{time.time():.6f} DTU -> BOARD {data.hex(' ')}\n")
                previous_invalid = stream.invalid_frames
                for packet in stream.feed(data):
                    pending = bytearray(packet)
                    if not device_id_sent and DEVICE_INFO_REQUEST in pending:
                        board_data = DEVICE_ID + bytes(180 - len(DEVICE_ID))
                        device_response = frame_with_crc(b"\x63\x03\xb4" + board_data)
                        send(device_response)

                        transcript.write(
                            f"{time.time():.6f} QUEUED BOARD -> DTU device-id-response "
                            f"len={len(device_response)}\n"
                        )
                        device_id_sent = True
                        pending.clear()
                    elif device_id_sent and DEVICE_INFO_REQUEST in pending:
                        # Cloud-originated and cyclic status reads use the same
                        # FC03 request after initial board discovery.  Reply while
                        # an OTA is active as the physical board would; this lets
                        # tests observe whether phnixIot4G safely interleaves it.
                        board_data = DEVICE_ID + bytes(180 - len(DEVICE_ID))
                        device_response = frame_with_crc(b"\x63\x03\xb4" + board_data)
                        send(device_response)

                        transcript.write(
                            f"{time.time():.6f} QUEUED BOARD -> DTU status-block-response "
                            f"during={completion_state} len={len(device_response)}\n"
                        )
                        pending.clear()
                    elif device_id_sent and STATUS_HANDSHAKE_REQUEST in pending:
                        # Register 0x0006 is a vendor command, not a conventional
                        # holding-register value.  It triggers this unsolicited
                        # FC10 ProductKey push and has no FC03 response frame.
                        product_frame = frame_with_crc(
                            b"\x63\x10\x00\xc8\x00\x10\x20" + PRODUCT_KEY
                        )
                        send(product_frame)

                        transcript.write(
                            f"{time.time():.6f} QUEUED BOARD -> DTU product-key-frame "
                            f"trigger=fc03-0006 len={len(product_frame)} "
                            f"{product_frame.hex(' ')}\n"
                        )
                        product_key_sent = True
                        pending.clear()
                    elif PRODUCT_KEY_ACK in pending:
                        transcript.write(
                            f"{time.time():.6f} DTU -> BOARD product-key-ack "
                            f"{PRODUCT_KEY_ACK.hex(' ')}\n"
                        )
                        pending.clear()
                    elif SOFTWARE_INFO_REQUEST in pending:
                        if args.resume_timing != "off" and resume_last_block is not None and resume_stage != "complete":
                            transcript.write(f"{time.time():.6f} RESUME software-info-request deferred to timeout\n")
                            pending.clear()
                            continue
                        # Real V3.3 boards use the FC03 read only as a trigger and
                        # answer with a separate C544 FC10 software-info report.
                        # phnixIot4G needs this report after restart to compare the
                        # persisted target and schedule its C350/C357 resume path.
                        software_frame = board_software_info_frame(args.board_version)
                        send(software_frame)

                        transcript.write(
                            f"{time.time():.6f} QUEUED BOARD -> DTU c544-software-info "
                            f"softwareCode=82400644 version={args.board_version} "
                            f"{software_frame.hex(' ')}\n"
                        )
                        pending.clear()
                    elif C544_STATUS_7 in pending:
                        transcript.write(
                            f"{time.time():.6f} DTU -> BOARD c37b-status-7 "
                            f"{C544_STATUS_7.hex(' ')}\n"
                        )
                        send(C544_STATUS_7_CONFIRM)

                        transcript.write(
                            f"{time.time():.6f} QUEUED BOARD -> DTU c37b-status-7-confirm "
                            f"{C544_STATUS_7_CONFIRM.hex(' ')}\n"
                        )
                        pending.clear()
                    elif ((args.v33_ota_handshake or args.v33_full_transfer) and not c350_done
                          and b"\x63\x10\xc3\x50" in pending):
                        marker = pending.find(b"\x63\x10\xc3\x50")
                        if marker:
                            del pending[:marker]
                        if len(pending) < 23:
                            continue
                        request = bytes(pending[:23])
                        if request[6] != 14 or crc16_modbus(request[:-2]) != request[-2:]:
                            raise RuntimeError("invalid C350 update offer")
                        offered_ssid = int.from_bytes(request[7:9], "big")
                        offered_code = request[9:17].decode("ascii")
                        offered_version = request[17:21].decode("ascii")
                        transcript.write(
                            f"{time.time():.6f} PARSED c350 ssid={offered_ssid:04X} "
                            f"softwareCode={offered_code} version={offered_version} "
                            f"boardVersion={args.board_version}\n"
                        )
                        if args.fault_scenario == "no-c350-status":
                            send(C350_CONFIRM)

                            transcript.write(f"{time.time():.6f} QUEUED BOARD -> DTU c350-confirm-only; status deliberately omitted\n")
                            c350_done = True
                            pending.clear()
                            continue
                        status_frame = C36E_STATUS_1
                        status_label = "c36e-status-1-block-168"
                        if args.fault_scenario == "c350-status0" or offered_version == args.board_version:
                            status_frame = frame_with_crc(bytes.fromhex("63 10 C3 6E 00 02 04 00 63 00 00"))
                            status_label = "c36e-status-0"
                        for label, response in (
                            ("c350-minimal-confirm", C350_CONFIRM),
                            (status_label, status_frame),
                        ):
                            send(response)

                            transcript.write(
                                f"{time.time():.6f} QUEUED BOARD -> DTU {label} {response.hex(' ')}\n"
                            )
                            # The original UART receive path treats one read as one
                            # Modbus frame; keep replies out of the same PTY read.

                        c350_done = True
                        pending.clear()
                    elif ((args.v33_ota_handshake or args.v33_full_transfer) and c350_done
                          and not c357_done and b"\x63\x10\xc3\x57" in pending):
                        marker = pending.find(b"\x63\x10\xc3\x57")
                        if marker:
                            del pending[:marker]
                        if len(pending) < 47:
                            continue
                        request = bytes(pending[:47])
                        if request[6] != 38 or crc16_modbus(request[:-2]) != request[-2:]:
                            raise RuntimeError("invalid C357 firmware metadata")
                        offered_size = int.from_bytes(request[9:13], "big")
                        offered_md5 = request[13:45].decode("ascii").lower()
                        expected_firmware = resolve_staged_firmware(
                            args.firmware, offered_size, offered_md5,
                        )
                        actual_md5 = hashlib.md5(expected_firmware).hexdigest()
                        if len(expected_firmware) != offered_size or actual_md5 != offered_md5:
                            raise RuntimeError(
                                f"staged firmware differs from C357: size={len(expected_firmware)}/{offered_size} "
                                f"md5={actual_md5}/{offered_md5}"
                            )
                        total_blocks = (offered_size + 167) // 168
                        if next_block > total_blocks:
                            raise RuntimeError(f"persisted block {next_block} exceeds total {total_blocks}")
                        reconstructed = bytearray(expected_firmware[:(next_block - 1) * 168])
                        transcript.write(
                            f"{time.time():.6f} PARSED c357 size={offered_size} md5={offered_md5} "
                            f"blocks={total_blocks}\n"
                        )
                        if args.fault_scenario == "no-c357-status":
                            send(C357_CONFIRM)

                            transcript.write(f"{time.time():.6f} QUEUED BOARD -> DTU c357-confirm-only; status deliberately omitted\n")
                            c357_done = True
                            pending.clear()
                            continue
                        for label, response in (
                            ("c357-minimal-confirm", C357_CONFIRM),
                            ("c36e-status-2-block-168", C36E_STATUS_2),
                        ):
                            send(response)

                            transcript.write(
                                f"{time.time():.6f} QUEUED BOARD -> DTU {label} {response.hex(' ')}\n"
                            )

                        c357_done = True
                        pending.clear()
                    elif args.cancel_ack and b"\x63\x10\xc3\x6a" in pending:
                        cancel = frame_with_crc(bytes.fromhex("63 10 C3 6C 00 02 04 00 63 00 01"))
                        send(cancel)

                        transcript.write(f"{time.time():.6f} QUEUED BOARD -> DTU c36c-cancel-ack {cancel.hex(' ')}\n")
                        pending.clear()
                    elif b"\x63\x10\xc3\x7b" in pending:
                        expected_status = 3 if completion_state == 'wait-status3-ack' else 5
                        if completion_state not in {'wait-status3-ack', 'wait-status5-ack'} or not matching_status_ack(bytes(pending), expected_status):
                            transcript.write(f"{time.time():.6f} IGNORED c37b wrong phase/status/SSID/CRC for={completion_state}\n")
                            continue
                        transcript.write(f"{time.time():.6f} DTU -> BOARD c37b-status-ack for={completion_state} {pending.hex(' ')}\n")
                        wire.cancel(f'status{expected_status}')
                        if expected_status == 3:
                            phase_deadline = time.monotonic() + timing['status_visible']
                            completion_state = 'promotion-visible'
                        else:
                            completion_state = 'complete'
                            resume_stage = 'complete'
                            persist_resume()
                            args.board_version = offered_version
                            if args.post_update_version_delay >= 0:
                                post_version_report_at = time.monotonic() + args.post_update_version_delay
                            transcript.write(f"{time.time():.6f} VERIFIED promotion status=5 acked; staging-md5=ok copy=simulated target-md5=ok commit=simulated\n")
                    elif args.v33_full_transfer and c357_done:
                        marker = pending.find(b"\x63\x10\xc5\xa8")
                        if marker < 0:
                            if len(pending) > 8192:
                                del pending[:-3]
                            continue
                        if marker:
                            del pending[:marker]
                        if len(pending) < 7:
                            continue
                        block_size = pending[6]
                        frame_len = 13 + block_size + 2
                        if len(pending) < frame_len:
                            continue
                        frame = bytes(pending[:frame_len])
                        del pending[:frame_len]
                        if crc16_modbus(frame[:-2]) != frame[-2:]:
                            raise RuntimeError(f"bad C5A8 CRC at block {next_block}")
                        ssid = int.from_bytes(frame[7:9], "big")
                        total = int.from_bytes(frame[9:11], "big")
                        block = int.from_bytes(frame[11:13], "big")
                        padding = b"\0" if args.legacy_final_padding else b"\xff"
                        if args.legacy_final_padding:
                            count = int.from_bytes(frame[4:6], "big")
                            short_final = block == total_blocks and len(expected_firmware) % 168
                            if count != (0x54 if short_final else 0x57):
                                raise RuntimeError(f"bad V1.0 C5A8 register count at block {block}")
                        if completion_state != "transfer":
                            # A restarted phnixIot4G may reload its last durable
                            # 64-KiB OTA_INFO checkpoint after the board has
                            # already accepted the final block.  A physical board
                            # remains responsive here: it validates and ACKs the
                            # replayed C5A8 range without appending it a second
                            # time.  Previously the lab only accepted a replay of
                            # the final block, so a rollback to 0x40000 killed the
                            # board emulator at the completion boundary and left
                            # the runner looking permanently stuck at 99 percent.
                            replay_payload = frame[13:13 + block_size]
                            retry_ack_b, retry_ack = completion_replay_ack(
                                ssid=ssid, total=total, block=block,
                                block_size=block_size, total_blocks=total_blocks,
                                payload=replay_payload, firmware=expected_firmware, padding=padding,
                            )
                            send(retry_ack)

                            transcript.write(
                                f"{time.time():.6f} QUEUED BOARD -> DTU c371-ack completion-replay "
                                f"block={block}/{total} ackB={retry_ack_b} "
                                f"offset_unchanged={(next_block - 1) * 168}\n"
                            )
                            if block != total_blocks:
                                continue
                            if completion_state in {'wait-status3-ack', 'wait-status5-ack'}:
                                status = 3 if completion_state == 'wait-status3-ack' else 5
                                send(C36E_STATUS_3 if status == 3 else C36E_STATUS_5,
                                     key=f'status{status}', at=time.monotonic() + timing['staging_verify'])
                            continue
                        if (
                            args.fault_scenario in {"success", "drop-first-block-ack"}
                            and (ssid, total, block_size) == (0x63, total_blocks, 168)
                            and block == next_block - 1
                        ):
                            # The original service can repeat the most recently
                            # confirmed block when it has not consumed C371 before
                            # its retry tick. A physical board simply repeats the
                            # same ACK. Revalidate the bytes, but do not append or
                            # advance the persisted offset a second time.
                            duplicate_payload = frame[13:13 + block_size]
                            duplicate_start = (block - 1) * block_size
                            duplicate_expected = expected_firmware[
                                duplicate_start:duplicate_start + block_size
                            ]
                            duplicate_padded = duplicate_expected + padding * (
                                block_size - len(duplicate_expected)
                            )
                            if duplicate_payload != duplicate_padded:
                                raise RuntimeError(
                                    f"firmware mismatch in repeated block {block}"
                                )
                            duplicate_ack_b = 2 if block == total else 1
                            duplicate_ack = frame_with_crc(
                                b"\x63\x10\xc3\x71\x00\x04\x08\x00\x63\x00\x01"
                                + duplicate_ack_b.to_bytes(2, "big")
                                + block.to_bytes(2, "big")
                            )
                            send(duplicate_ack)
                            resume_last_block = time.time()
                            resume_stage = "receiving"
                            persist_resume()

                            transcript.write(
                                f"{time.time():.6f} QUEUED BOARD -> DTU c371-ack repeated "
                                f"block={block}/{total} ackB={duplicate_ack_b} "
                                f"expected_next={next_block} offset_unchanged="
                                f"{(next_block - 1) * 168}\n"
                            )
                            continue
                        if (ssid, total, block, block_size) != (0x63, total_blocks, next_block, 168):
                            raise RuntimeError(
                                f"bad C5A8 header: ssid={ssid} total={total} block={block} "
                                f"size={block_size} expected_block={next_block}"
                            )
                        payload = frame[13:13 + block_size]
                        start = (block - 1) * block_size
                        expected = expected_firmware[start:start + block_size]
                        expected_padded = expected + padding * (block_size - len(expected))
                        if payload != expected_padded:
                            raise RuntimeError(f"firmware mismatch at block {block}")
                        reconstructed.extend(payload[:len(expected)])
                        # The board emits ackB=2 for the final block. Sending it
                        # does not prove that the DTU worker accepted it or
                        # advanced its own durable offset: observe that separately.
                        first_block_seen += 1 if block == 1 else 0
                        if args.fault_scenario == "no-block-ack":
                            transcript.write(f"{time.time():.6f} FAULT no ACK for block={block}\n")
                            pending.clear()
                            continue
                        if args.fault_scenario == "drop-first-block-ack" and block == 1 and first_block_seen == 1:
                            transcript.write(f"{time.time():.6f} FAULT first ACK for block=1 dropped\n")
                            pending.clear()
                            continue
                        ack_b = 2 if block == total else 1
                        ack_block = block
                        ack_ssid = 0x63
                        if args.fault_scenario == "wrong-block-ack":
                            ack_block = block + 1
                        if args.fault_scenario == "wrong-ssid-ack":
                            ack_ssid = 0x64
                        ack_data = (
                            b"\x63\x10\xc3\x71\x00\x04\x08" + ack_ssid.to_bytes(2, "big") + b"\x00\x01"
                            + ack_b.to_bytes(2, "big") + ack_block.to_bytes(2, "big")
                        )
                        ack = frame_with_crc(ack_data)
                        block_seen_at = time.monotonic()
                        ack_at = block_seen_at
                        if last_c5a8_seen_at is not None:
                            ack_at = max(ack_at, last_c5a8_seen_at + timing['minimum_block_period'])
                        last_c5a8_seen_at = ack_at
                        if block == total:
                            final_ack = ack
                            completion_state = 'await-final-ack'
                        send(ack, at=ack_at)
                        next_block = block + 1
                        resume_last_block = time.time()
                        resume_stage = "complete" if block == total else "receiving"
                        persist_resume()
                        if block == 1 or block % 100 == 0 or block == total:
                            transcript.write(
                                f"{time.time():.6f} QUEUED BOARD -> DTU c371-ack block={block}/{total} "
                                f"ackB={ack_b} reconstructed={len(reconstructed)}\n"
                            )
                        if block == total:
                            digest = hashlib.sha256(reconstructed).hexdigest().upper()
                            if reconstructed != expected_firmware:
                                raise RuntimeError("final reconstructed firmware mismatch")
                            real_last_bytes = offered_size - start
                            if len(expected) != real_last_bytes or payload[real_last_bytes:] != padding * (168-real_last_bytes):
                                raise RuntimeError("unexpected final-block offset/length/padding")
                            transcript.write(
                                f"{time.time():.6f} VERIFIED final-block offset_before={start} "
                                f"real_bytes={len(expected)} {padding.hex()}_padding={block_size-len(expected)} "
                                f"offset_after_ack={start+block_size} ackB={ack_b}\n"
                                f"{time.time():.6f} VERIFIED transfer-complete bytes={len(reconstructed)} "
                                f"sha256={digest}; awaiting status 3/5 acknowledgements\n"
                            )
                    elif len(pending) > 8192:
                        del pending[:-256]
                if stream.invalid_frames != previous_invalid:
                    transcript.write(f"{time.time():.6f} IGNORED invalid DTU UART CRC count={stream.invalid_frames}\n")



if __name__ == "__main__":
    main()
