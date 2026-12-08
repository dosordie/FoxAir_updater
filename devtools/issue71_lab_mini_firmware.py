#!/usr/bin/env python3
"""Build the LAB-ONLY mini test image "V4.56" for QEMU completion tests.

NOT FIRMWARE. NEVER FLASH ON REAL HARDWARE. The image only has to pass the
same validation path as a real mainboard image (Cortex-M vector table,
exactly one 82400644+00xy identity, size/MD5/SHA256 manifest, C350/C357/C5A8
transfer in the board emulator) so that the end of an OTA (C36E 3/5, detach,
terminal status) can be tested in about one minute instead of ten.

The protocol only carries one major and one minor digit (wire 00xy), so the
"V4.56" lab label maps to protocol version V4.5 / wire 0045. The image also
carries LAB_MARKER; both DTU supervisors refuse an image containing it unless
they run inside the QEMU lab (/data/phnixIot4G.tls-lab), so a mistaken GUI
selection on a real DTU fails closed before any OTA command is sent.

The output is deterministic: same arguments, same bytes.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

IMAGE_BASE = 0x08050000
SOFTWARE_CODE = b"82400644"
LAB_MARKER = b"FOXAIR-LAB-ONLY-TEST-IMAGE-NOT-FIRMWARE-DO-NOT-FLASH"
DEFAULT_SIZE = 24576          # 147 C5A8 blocks of 168 bytes
DISPLAY_VERSION = "V4.5"      # lab label V4.56, protocol has one minor digit
IDENTITY_RE = re.compile(rb"(?<![0-9A-Z])([0-9A-Z]{8})(00[0-9]{2})(?![0-9A-Z])")


def build(size: int, display_version: str) -> bytes:
    if not re.fullmatch(r"V[0-9]\.[0-9]", display_version):
        raise ValueError("display version must use the Vn.n form")
    wire = f"00{display_version[1]}{display_version[3]}".encode("ascii")
    if size < 4096 or size % 4:
        raise ValueError("size must be a multiple of 4 and at least 4096 bytes")
    image = bytearray()
    # Deterministic filler from SHA256 in counter mode; bytes that could form
    # an ASCII identity are masked below so the identity stays unambiguous.
    counter = 0
    while len(image) < size:
        image += hashlib.sha256(b"foxair-lab-mini-" + counter.to_bytes(4, "little")).digest()
        counter += 1
    del image[size:]
    for index, value in enumerate(image):
        if 0x30 <= value <= 0x5A:
            image[index] = value | 0x80
    # Cortex-M vector table: initial SP in SRAM, Thumb reset vector inside
    # the image, every other vector to the same handler.
    handler = IMAGE_BASE + 0x200
    image[0:4] = (0x20008000).to_bytes(4, "little")
    for vector in range(1, 64):
        image[vector * 4:vector * 4 + 4] = (handler | 1).to_bytes(4, "little")
    # Handler: "b ." (Thumb 0xE7FE). It never does anything if ever run.
    image[0x200:0x204] = bytes.fromhex("FEE7FEE7")
    text = b"\0" + LAB_MARKER + b" LABEL V4.56 \0"
    image[0x300:0x300 + len(text)] = text
    identity = b"\0" + SOFTWARE_CODE + wire + b"\0"
    image[0x400:0x400 + len(identity)] = identity
    matches = [m for m in IDENTITY_RE.finditer(bytes(image)) if m.group(2) != b"0000"]
    if len(matches) != 1 or matches[0].group(1) != SOFTWARE_CODE:
        raise AssertionError(f"identity is not unique: {matches}")
    return bytes(image)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--size", type=int, default=DEFAULT_SIZE)
    args = parser.parse_args()
    data = build(args.size, DISPLAY_VERSION)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    firmware = args.output_dir / "FW4.56-LAB-MINI.bin"
    firmware.write_bytes(data)
    manifest = {
        "schema": "foxair-firmware-v1",
        "firmware_file": firmware.name,
        "software_code": SOFTWARE_CODE.decode(),
        "display_version": DISPLAY_VERSION,
        "wire_version": f"00{DISPLAY_VERSION[1]}{DISPLAY_VERSION[3]}",
        "target_ssid": "0063",
        "size": len(data),
        "md5": hashlib.md5(data).hexdigest().upper(),
        "sha256": hashlib.sha256(data).hexdigest().upper(),
        "image_base": f"0x{IMAGE_BASE:08X}",
    }
    (args.output_dir / "FW4.56-LAB-MINI.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
