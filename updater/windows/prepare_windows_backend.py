from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from prepare_runtime_hook import prepare as prepare_runtime_hook
from verify_windows_backend import verify


def copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def prepare_backend(root: Path, out: Path) -> None:
    backend = out / "backend"
    if backend.exists():
        shutil.rmtree(backend)

    copy_file(root / "updater/__init__.py", backend / "updater/__init__.py")

    for source in sorted((root / "updater/common").glob("*.py")):
        copy_file(source, backend / "updater/common" / source.name)

    copy_file(
        root / "tools/phnix_ota/create_firmware_manifest.py",
        backend / "tools/phnix_ota/create_firmware_manifest.py",
    )
    copy_file(
        root / "tools/phnix_traffic/foxair_traffic_trace",
        backend / "tools/phnix_traffic/foxair_traffic_trace",
    )

    for source in sorted((root / "updater/dtu_ota").glob("*.py")):
        copy_file(source, backend / "updater/dtu_ota" / source.name)
    payload = root / "updater/dtu_ota/payload"
    packaged_payload = backend / "updater/dtu_ota/payload"
    for name in (
        "dtu_ota_supervisor.sh", "dtu_ota_supervisor_v10.sh",
        "dtu_offline_supervisor_part.sh", "dtu_offline_hook_part.sh",
    ):
        copy_file(payload / name, packaged_payload / name)
    for name in ("phnix_ota_runtime_hook", "phnix_ota_runtime_hook_v10"):
        prepare_runtime_hook(payload / name, packaged_payload / name)

    verify(root, out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    prepare_backend(root, out)
    print("[OK] Windows-Backend vorbereitet und inhaltlich verifiziert.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
