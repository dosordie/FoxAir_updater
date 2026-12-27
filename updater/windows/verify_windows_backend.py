from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from prepare_runtime_hook import RUNTIME_HEADER, runtime_hook_bytes


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_equal(source: Path, copied: Path) -> None:
    if not copied.is_file():
        raise RuntimeError(f"Backend-Datei fehlt: {copied}")
    if sha256(source) != sha256(copied):
        raise RuntimeError(f"Backend-Datei weicht ab: {source} -> {copied}")


def require_normalized_hook(source: Path, copied: Path) -> None:
    if not copied.is_file():
        raise RuntimeError(f"Runtime-Hook fehlt: {copied}")
    expected = runtime_hook_bytes(source.read_bytes())
    raw = copied.read_bytes()
    if raw != expected:
        raise RuntimeError(
            f"Runtime-Hook entspricht nicht der LF-normalisierten kanonischen Quelle: {copied}"
        )
    if not raw.startswith(RUNTIME_HEADER):
        raise RuntimeError(f"Runtime-Hook hat keinen exakten LF-Header #!/bin/sh: {copied}")
    if b"\r" in raw:
        raise RuntimeError(f"Runtime-Hook enthält weiterhin CR-Zeilenenden: {copied}")


def verify(root: Path, out: Path) -> None:
    pairs = [
        (root / "tools/phnix_ota/create_firmware_manifest.py", out / "backend/tools/phnix_ota/create_firmware_manifest.py"),
        (root / "tools/phnix_traffic/foxair_traffic_trace", out / "backend/tools/phnix_traffic/foxair_traffic_trace"),
        (root / "updater/dtu_ota/payload/dtu_ota_supervisor.sh", out / "backend/updater/dtu_ota/payload/dtu_ota_supervisor.sh"),
        (root / "updater/dtu_ota/payload/dtu_ota_supervisor_v10.sh", out / "backend/updater/dtu_ota/payload/dtu_ota_supervisor_v10.sh"),
        (root / "updater/dtu_ota/payload/dtu_offline_supervisor_part.sh", out / "backend/updater/dtu_ota/payload/dtu_offline_supervisor_part.sh"),
        (root / "updater/dtu_ota/payload/dtu_offline_hook_part.sh", out / "backend/updater/dtu_ota/payload/dtu_offline_hook_part.sh"),
    ]
    pairs.extend(
        (path, out / "backend/updater/dtu_ota" / path.name)
        for path in sorted((root / "updater/dtu_ota").glob("*.py"))
    )
    pairs.extend(
        (path, out / "backend/updater/common" / path.name)
        for path in sorted((root / "updater/common").glob("*.py"))
    )
    for source, copied in pairs:
        require_equal(source, copied)

    for name in ("phnix_ota_runtime_hook", "phnix_ota_runtime_hook_v10"):
        require_normalized_hook(
            root / "updater/dtu_ota/payload" / name,
            out / "backend/updater/dtu_ota/payload" / name,
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    verify(args.root.resolve(), args.out.resolve())
    print("[OK] Gemeinsamer Common-Code, Originalzustands-Core und produktiver DTU-Runner wurden inhaltlich verifiziert.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
