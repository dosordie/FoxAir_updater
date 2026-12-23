#!/usr/bin/env python3
"""Fail-closed original-state check/restore without the legacy host OTA controller.

This module is intentionally narrow. It never starts a Mainboard OTA. It can
read the normal PHNIX runtime state and, when no autonomous runner or accepted
firmware transfer owns the modem, invoke the already-proven runtime hook
restore-original action to release a pre-transfer guarded state.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

for candidate in (Path(__file__).resolve().parents[2], Path.cwd()):
    if (candidate / "updater/common/adb_transport.py").is_file():
        sys.path.insert(0, str(candidate))
        break

from updater.common.adb_transport import AdbClient, TransportError
from updater.dtu_ota.build_profiles import KNOWN_BUILDS, DtuBuildProfile
from updater.dtu_ota.package import EXPECTED_SERVICE_SHA256  # noqa: F401 - kept for callers

REMOTE_SERVICE = "/data/phnixIot4G"
REMOTE_HELPER = "/data/phnix_ota_runtime_hook"
REMOTE_HELPER_STAGE = "/data/.phnix_ota_runtime_hook.new"
REMOTE_STAGE_DIR = "/data/phnix_local_ota"
REMOTE_STATUS = "/tmp/phnix_ota_status.json"
REMOTE_HTTP_PID = "/tmp/phnix_ota_httpd.pid"
REMOTE_HOOK_STATE = "/tmp/phnix_ota_hook"
REMOTE_TRANSFER_STARTED = f"{REMOTE_HOOK_STATE}/transfer-started"
REMOTE_INJECTION_STARTED = f"{REMOTE_HOOK_STATE}/injection-started"
REMOTE_ORIGINAL_SERVICE_OWNS = f"{REMOTE_HOOK_STATE}/original-service-owns"
REMOTE_RUN_ACTIVE = f"{REMOTE_HOOK_STATE}/run.active"
REMOTE_HANDSHAKE_TRACE = "/tmp/phnix_handshake_trace.json"
REMOTE_RUNNER_LOCK = "/data/foxair_ota_runner/active.lock/run_id"
RESTORE_CONFIRM_TOKEN = "FOXAIR-RESTORE-ORIGINAL"
DEFAULT_RESTORE_TIMEOUT = 120.0
POLL_SECONDS = 2.0


class OriginalStateError(RuntimeError):
    pass


def _exists(adb: AdbClient, path: str) -> bool:
    return adb.shell(f"test -e '{path}' && echo 1 || true") == "1"


def _read(adb: AdbClient, path: str) -> str:
    return adb.shell(f"cat '{path}' 2>/dev/null || true").strip()


LAB_SERVICE_MARKER = "/data/phnixIot4G.tls-lab"
# Same lab detection as the runtime hook and the supervisor: only with the lab
# marker file AND a process whose executable is qemu-arm running the lab copy
# of the service. A physical DTU has neither, and pidof finds its service first.
LAB_SERVICE_PIDS_COMMAND = (
    f"if test -f '{LAB_SERVICE_MARKER}'; then "
    "for p in /proc/[0-9]*; do "
    "case \"$(readlink \"$p/exe\" 2>/dev/null)\" in */qemu-arm|*/qemu-arm-static) ;; *) continue ;; esac; "
    "cmd=$(tr '\\000' ' ' < \"$p/cmdline\" 2>/dev/null); "
    "case \"$cmd\" in *qemu-arm*phnixIot4G.tls-lab*) echo \"${p#/proc/}\" ;; esac; "
    "done; fi"
)


def _native_service_pids(adb: AdbClient) -> list[str]:
    raw = adb.shell("pidof phnixIot4G 2>/dev/null || true")
    return [item for item in raw.split() if item.isdigit()]


def _service_pids_with_mode(adb: AdbClient) -> tuple[list[str], bool]:
    """Service PIDs and whether they belong to the QEMU lab service.

    The lab lookup runs only when pidof finds no native service, so a
    physical DTU is checked exactly as before.
    """
    pids = _native_service_pids(adb)
    if pids:
        return pids, False
    raw = adb.shell(LAB_SERVICE_PIDS_COMMAND, check=False)
    lab = [item for item in raw.split() if item.isdigit()]
    return (lab, True) if lab else ([], False)


def _service_pids(adb: AdbClient) -> list[str]:
    return _service_pids_with_mode(adb)[0]


def _watchdog_pids(adb: AdbClient) -> list[str]:
    raw = adb.shell("ps | awk '$4 == \"{helloworld}\" {print $1}'")
    return [item for item in raw.split() if item.isdigit()]


def _mqtt_established(adb: AdbClient) -> tuple[bool, str]:
    lines = adb.shell(
        "netstat -nt 2>/dev/null | awk '$4 ~ /:1883$/ || $5 ~ /:1883$/ {print}'"
    )
    return any("ESTABLISHED" in line for line in lines.splitlines()), lines


def _crc16_x25(data: bytes) -> int:
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return (~crc) & 0xFFFF


def _ota_info_snapshot(adb: AdbClient) -> dict[str, Any]:
    raw = adb.read_file("/data/phnixIot_device_OTA_INFO")
    if len(raw) != 220:
        return {
            "valid": False,
            "length_bytes": len(raw),
            "crc_ok": False,
            "offset": None,
            "length": None,
        }
    stored = int.from_bytes(raw[0:4], "little")
    calculated = _crc16_x25(raw[4:220])
    return {
        "valid": True,
        "length_bytes": 220,
        "crc_ok": stored == calculated,
        "stored_crc": stored,
        "calculated_crc": calculated,
        "offset": int.from_bytes(raw[212:216], "little"),
        "length": int.from_bytes(raw[216:220], "little"),
    }


def original_state_snapshot(adb: AdbClient) -> dict[str, Any]:
    pids, lab_service = _service_pids_with_mode(adb)
    service_pid = pids[0] if len(pids) == 1 else ""
    service_path = (
        adb.shell(f"readlink /proc/{service_pid}/exe 2>/dev/null || true")
        if service_pid
        else ""
    )
    if lab_service and service_pid:
        # Under QEMU the executable is qemu-arm; the service is its argument.
        lab_cmdline = adb.shell(
            f"tr '\\000' ' ' < /proc/{service_pid}/cmdline 2>/dev/null || true"
        )
        service_path = (
            LAB_SERVICE_MARKER if f"{LAB_SERVICE_MARKER} " in lab_cmdline + " " else ""
        )
    service_sha256 = adb.shell(
        f"sha256sum '{REMOTE_SERVICE}' 2>/dev/null | awk '{{print $1}}'"
    ).upper()
    service_state = (
        adb.shell(
            f"awk '/^State:|^TracerPid:/ {{print}}' /proc/{service_pid}/status 2>/dev/null || true"
        )
        if service_pid
        else ""
    )
    tracer = ""
    for line in service_state.splitlines():
        if line.startswith("TracerPid:"):
            tracer = line.split(":", 1)[1].strip()
            break

    watchdogs = _watchdog_pids(adb)
    cloud_connected, mqtt_lines = _mqtt_established(adb)
    active_runner = _read(adb, REMOTE_RUNNER_LOCK)
    markers = {
        "run_active": _exists(adb, REMOTE_RUN_ACTIVE),
        "injection_started": _exists(adb, REMOTE_INJECTION_STARTED),
        "transfer_started": _exists(adb, REMOTE_TRANSFER_STARTED),
        "original_service_owns": _exists(adb, REMOTE_ORIGINAL_SERVICE_OWNS),
    }
    helper_present = _exists(adb, REMOTE_HELPER)
    debugger_pids = adb.shell("pidof gdbserver gdb 2>/dev/null || true").strip()
    cloud_guards = adb.shell(
        "iptables -S OUTPUT 2>/dev/null | grep -- '--dport 1883' || true; "
        "iptables -S INPUT 2>/dev/null | grep -- '--sport 1883' || true"
    ).strip()
    http_pid = _exists(adb, REMOTE_HTTP_PID)
    http_listener = adb.shell(
        "netstat -lnt 2>/dev/null | awk '$4 ~ /:8081$/ {print}'"
    ).strip()
    staging = adb.shell(
        f"ls -A '{REMOTE_STAGE_DIR}' 2>/dev/null || true"
    ).strip()
    ota_info = _ota_info_snapshot(adb)

    checks = {
        "single_service": len(pids) == 1,
        "service_path": service_path == (LAB_SERVICE_MARKER if lab_service else REMOTE_SERVICE),
        "service_original": _known_build(service_sha256) is not None,
        "service_untraced": tracer == "0",
        "service_not_stopped": "T (stopped)" not in service_state,
        "no_debugger": not bool(debugger_pids),
        "watchdogs_running": len(watchdogs) >= 2,
        "cloud_connected": cloud_connected,
        "no_cloud_guard": not bool(cloud_guards),
        "http_stopped": not http_pid and not bool(http_listener),
        "staging_clean": not bool(staging),
        "runtime_helper_absent": not helper_present,
        "no_active_runner": not bool(active_runner),
        "legacy_runtime_clear": not any(markers.values()),
        "ota_info_valid": ota_info.get("crc_ok") is True,
    }
    original_ok = all(checks.values())
    return {
        "ok": original_ok,
        "original_ok": original_ok,
        "checks": checks,
        "service_pid": service_pid or None,
        "service_pids": pids,
        "lab_emulated_service": lab_service,
        "service_path": service_path or None,
        "service_sha256": service_sha256 or None,
        "service_build": (_known_build(service_sha256).software_version
                          if _known_build(service_sha256) else None),
        "service_state": service_state,
        "watchdog_pids": watchdogs,
        "mqtt_connection": mqtt_lines,
        "cloud_guards": cloud_guards,
        "debugger_pids": debugger_pids,
        "http_active": http_pid or bool(http_listener),
        "http_listener": http_listener,
        "staging_entries": staging,
        "active_runner": active_runner or None,
        "legacy_markers": markers,
        "runtime_helper_present": helper_present,
        "ota_info": ota_info,
    }


def _known_build(sha256: str) -> DtuBuildProfile | None:
    """Exact SHA256 match against the pinned V1.0/V1.2 service builds only."""
    digest = (sha256 or "").strip().lower()
    return next((p for p in KNOWN_BUILDS if p.service_sha256 == digest and p.hook_filename), None)


def _local_hook_path(hook_filename: str = "phnix_ota_runtime_hook") -> Path:
    if hook_filename not in {p.hook_filename for p in KNOWN_BUILDS if p.hook_filename}:
        raise OriginalStateError(f"Unbekannter Runtime-Hook: {hook_filename}")
    path = Path(__file__).resolve().parent / "payload" / hook_filename
    if not path.is_file():
        raise OriginalStateError(f"Runtime-Hook fehlt: {path}")
    raw = path.read_bytes()
    if not raw.startswith(b"#!/bin/sh\n") or b"\r" in raw:
        raise OriginalStateError(
            "Runtime-Hook ist nicht im erwarteten LF-/#!/bin/sh-Format"
        )
    return path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _remote_sha256(adb: AdbClient, path: str) -> str:
    return adb.shell(
        f"sha256sum '{path}' 2>/dev/null | awk '{{print $1}}'"
    ).lower()


def _install_verified_hook(adb: AdbClient, local_hook: Path) -> None:
    expected = _sha256_file(local_hook)
    if _exists(adb, REMOTE_HELPER):
        remote = _remote_sha256(adb, REMOTE_HELPER)
        if remote == expected:
            adb.shell(f"chmod 700 '{REMOTE_HELPER}'")
            return
        active_legacy = any(
            _exists(adb, marker)
            for marker in (REMOTE_RUN_ACTIVE, REMOTE_INJECTION_STARTED)
        )
        if active_legacy:
            raise OriginalStateError(
                "Aktiver Legacy-Recovery-Zustand verwendet einen unbekannten Runtime-Hook; "
                "automatischer Austausch wird verweigert."
            )

    adb.push(local_hook, REMOTE_HELPER_STAGE)
    remote_stage = _remote_sha256(adb, REMOTE_HELPER_STAGE)
    if remote_stage != expected:
        adb.shell(f"rm -f '{REMOTE_HELPER_STAGE}'", check=False)
        raise OriginalStateError("SHA-256 des übertragenen Runtime-Hooks stimmt nicht")
    adb.shell(
        f"chmod 700 '{REMOTE_HELPER_STAGE}' && "
        f"mv '{REMOTE_HELPER_STAGE}' '{REMOTE_HELPER}' && sync"
    )
    if _remote_sha256(adb, REMOTE_HELPER) != expected:
        raise OriginalStateError("Installierter Runtime-Hook konnte nicht verifiziert werden")


def _stop_legacy_http(adb: AdbClient) -> None:
    adb.shell(
        f"test -f '{REMOTE_HTTP_PID}' && kill $(cat '{REMOTE_HTTP_PID}') 2>/dev/null || true; "
        "for p in $(ps | awk '$4 == \"busybox\" && $5 == \"httpd\" {print $1}'); do "
        "cmd=$(tr '\\000' ' ' < /proc/$p/cmdline 2>/dev/null || true); "
        "case \"$cmd\" in *\"httpd -p 127.0.0.1:8081\"*\"-h /data/phnix_local_ota\"*) "
        "kill $p 2>/dev/null || true ;; esac; done; "
        f"rm -f '{REMOTE_HTTP_PID}'",
        check=False,
    )


def _remove_legacy_artifacts(adb: AdbClient) -> None:
    _stop_legacy_http(adb)
    adb.shell(
        f"rm -rf '{REMOTE_STAGE_DIR}' '{REMOTE_HOOK_STATE}'; "
        f"rm -f '{REMOTE_STATUS}' '{REMOTE_HANDSHAKE_TRACE}' "
        f"'{REMOTE_HTTP_PID}' '{REMOTE_HELPER}' '{REMOTE_HELPER_STAGE}'; sync"
    )


def _restore_preconditions(adb: AdbClient) -> dict[str, Any]:
    active_runner = _read(adb, REMOTE_RUNNER_LOCK)
    markers = {
        "run_active": _exists(adb, REMOTE_RUN_ACTIVE),
        "injection_started": _exists(adb, REMOTE_INJECTION_STARTED),
        "transfer_started": _exists(adb, REMOTE_TRANSFER_STARTED),
        "original_service_owns": _exists(adb, REMOTE_ORIGINAL_SERVICE_OWNS),
    }
    blockers: list[str] = []
    notes: list[str] = []
    if active_runner:
        if _orphaned_from_earlier_boot(adb, active_runner):
            # v0.5.5: a lock left by a run of an EARLIER DTU boot does not
            # block restoring the original runtime; after that reboot the
            # original service runs unmodified anyway. It proves nothing about
            # the mainboard and stays in place for "Lauf abschließen/verwerfen".
            notes.append(
                f"Verwaister DTU-Lauf {active_runner} aus einem früheren DTU-Start; "
                "Sperre bleibt bestehen, blockiert die Wiederherstellung aber nicht."
            )
        else:
            blockers.append(
                f"Autonomer DTU-Lauf {active_runner} ist noch als aktiv markiert; "
                "dessen Runner-/Abort-Pfad bleibt zuständig."
            )
    if markers["transfer_started"] or markers["original_service_owns"]:
        blockers.append(
            "Die Firmwareübertragung wurde bereits vom Originaldienst übernommen; "
            "ein generisches Restore ist ab dieser Grenze gesperrt."
        )
    return {
        "safe": not blockers,
        "blockers": blockers,
        "notes": notes,
        "active_runner": active_runner or None,
        "legacy_markers": markers,
    }


def _orphaned_from_earlier_boot(adb: AdbClient, run_id: str) -> bool:
    """True only for a non-terminal run whose recorded boot is not this boot."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", run_id):
        return False
    raw = _read(adb, f"/data/foxair_ota_runner/runs/{run_id}/status.json")
    try:
        status = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(status, dict) or status.get("run_id") != run_id or status.get("terminal") is True:
        return False
    saved = str(status.get("boot_id") or "").strip()
    current = adb.shell("cat /proc/sys/kernel/random/boot_id 2>/dev/null || true").strip()
    return bool(saved and current and saved != current)


def restore_original_state(
    adb: AdbClient,
    *,
    timeout: float = DEFAULT_RESTORE_TIMEOUT,
) -> dict[str, Any]:
    before = _restore_preconditions(adb)
    if not before["safe"]:
        raise OriginalStateError(" ".join(before["blockers"]))

    # The hook must match the exact service build: V1.0 and V1.2 have
    # separate, version-specific hooks (V1.2 also restores the statistics
    # file, which V1.0 does not have). An unknown build is refused.
    build = _known_build(
        adb.shell(f"sha256sum '{REMOTE_SERVICE}' 2>/dev/null | awk '{{print $1}}'")
    )
    if build is None:
        raise OriginalStateError(
            "Der LTE-Dienst ist keine bekannte Originalversion (V1.0/V1.2); "
            "Wiederherstellung wird nicht ausgeführt."
        )
    local_hook = _local_hook_path(build.hook_filename)
    _install_verified_hook(adb, local_hook)

    adb.shell(
        f"'{REMOTE_HELPER}' restore-original --status '{REMOTE_STATUS}'"
    )
    _remove_legacy_artifacts(adb)

    deadline = time.monotonic() + max(0.0, timeout)
    latest = original_state_snapshot(adb)
    while not latest["original_ok"] and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        latest = original_state_snapshot(adb)

    if not latest["original_ok"]:
        raise OriginalStateError(
            "Originalbetrieb wurde freigegeben, aber nicht vollständig bestätigt: "
            + json.dumps(latest["checks"], ensure_ascii=False, sort_keys=True)
        )

    return {
        "ok": True,
        "restored": True,
        "service_build": build.software_version,
        "before": before,
        "after": latest,
        "original_ok": True,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="FoxAir original PHNIX runtime check/restore"
    )
    parser.add_argument("--adb", default=shutil.which("adb") or "adb")
    parser.add_argument("--serial")
    parser.add_argument("--timeout", type=float, default=DEFAULT_RESTORE_TIMEOUT)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm", default="")
    parser.add_argument("action", choices=("check", "restore"))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    adb = AdbClient(args.adb, args.serial, env=os.environ.copy())
    try:
        if args.action == "check":
            result = original_state_snapshot(adb)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["original_ok"] else 2
        if not args.execute or args.confirm != RESTORE_CONFIRM_TOKEN:
            raise OriginalStateError(
                f"restore benötigt --execute --confirm {RESTORE_CONFIRM_TOKEN}"
            )
        result = restore_original_state(adb, timeout=args.timeout)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OriginalStateError, TransportError, OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
