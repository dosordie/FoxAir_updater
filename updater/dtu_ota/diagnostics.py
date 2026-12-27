#!/usr/bin/env python3
"""Create a privacy-conscious diagnostic ZIP for autonomous DTU OTA runs.

Only an explicit whitelist is collected. Firmware and statistics blobs remain
excluded. The original 220-byte PHNIX OTA_INFO file is included because its
board-transfer counters are important for diagnosing cleanup/recovery cases.
By default all runner attempts from the same calendar day as the selected run
are included so repeated update attempts can be diagnosed together.

Live runtime diagnostics are collected only when a diagnostic bundle is
explicitly created. They are passive/read-only and do not add any background
polling to the DTU OTA runner. Existing GDB/GDBServer logs, memory/load state,
process state and a bounded kernel-log tail are useful when the original
phnixIot4G process exits unexpectedly.

After a successful/same-version run the release GUI may already have archived
and removed the DTU runner data. In that case this exporter reuses the newest
local FoxAir_DTU_Logs_*.zip from the host log directory, so repeated manual
diagnostic exports remain possible after the DTU has been cleaned up.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

for candidate in (Path(__file__).resolve().parents[2], Path.cwd()):
    if (candidate / "updater/common/adb_transport.py").is_file():
        sys.path.insert(0, str(candidate))
        break

from updater.common.adb_transport import AdbClient, TransportError
from updater.common.dtu_device_diagnostics import parse_ota_info_version, read_dtu_diagnostics
from updater.dtu_ota.build_profiles import SERVICE_NAME_SH
from updater.dtu_ota.client import REMOTE_BASE, RUN_ID_RE


REMOTE_OTA_INFO = "/data/phnixIot_device_OTA_INFO"
OTA_INFO_ARCHIVE_PATH = "dtu-state/phnixIot_device_OTA_INFO"
OTA_INFO_SUMMARY_PATH = "dtu-state/phnixIot_device_OTA_INFO.json"
RUNTIME_SNAPSHOT_PATH = "dtu-state/runtime_snapshot.txt"
DTU_DIAGNOSTICS_PATH = "dtu-state/dtu_diagnostics.json"
MAX_RUNTIME_LOG_BYTES = 512 * 1024

LIVE_RUNTIME_TEXT_FILES = {
    "dtu-state/runtime/gdb.log": "/tmp/phnix_ota_hook/gdb.log",
    "dtu-state/runtime/gdbserver.log": "/tmp/phnix_ota_hook/gdbserver.log",
    "dtu-state/runtime/gdb-resume.log": "/tmp/phnix_ota_hook/gdb-resume.log",
    "dtu-state/runtime/gdbserver-resume.log": "/tmp/phnix_ota_hook/gdbserver-resume.log",
    # Research only: exist only when /data/foxair_ota_runner/gdb-remote-log.enable
    # was created on the DTU before the run (GDB remote-protocol packet logs).
    "dtu-state/runtime/gdb-remote-main.log": "/tmp/phnix_ota_hook/gdb-remote-main.log",
    "dtu-state/runtime/gdb-remote-resume.log": "/tmp/phnix_ota_hook/gdb-remote-resume.log",
}

TEXT_FILES = (
    "status.json",
    "result.json",
    "runner.log",
    "hook.log",
    "hook-status.json",
    "c36e-events.log",
    "tracer-events.log",
    "debugger-forensics.txt",
    "completion-guard",
    "offline-mode.log",
    "offline-guard.state",
    "offline-late-success.boot",
    "hook-status.json.exit",
    "detach-sigint.sent",
    "hook-status.json.c36e",
    "hook-status.json.gdb-events",
    "launcher.log",
    "package.json",
    "package.sha256",
    "served.md5",
    "version-probe.c544.hex",
    "version-probe.json.gdb.pid",
    "version-probe.json.gdbserver.pid",
    "version-probe.boot",
    "version-probe.attempted",
    "version-probe.json",
    "version-probe.json.gdb",
    "version-probe.json.gdb.log",
    "version-probe.json.gdbserver.log",
    "display-version.confirm",
    "reboot-authorized.boot",
    "communication-recovery/status.json",
    "communication-recovery/runtime.gdb",
    "communication-recovery/gdb.log",
    "communication-recovery/gdb-resume.log",
    "communication-recovery/gdbserver.log",
    "state/SHA256SUMS",
)

_SECRET_PATTERNS = (
    (re.compile(r'(?i)("?(?:device_secret|deviceSecret)"?\s*[:=]\s*"?)[^"\s,}]+'), r"\1<REDACTED>"),
    (re.compile(r'(?i)("?(?:product_key|productKey)"?\s*[:=]\s*"?)[^"\s,}]+'), r"\1<REDACTED>"),
    (re.compile(r'(?i)(\b(?:imei|iccid|ccid|deviceCode)\b\s*[:=]\s*"?)[0-9]{10,22}'), r"\1<REDACTED>"),
)

# Long digit runs may be IMEI/ICCID/device IDs and are redacted everywhere ...
_LONG_ID_RE = re.compile(r'(?<![0-9])[0-9]{15,22}(?![0-9])')
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
# ... except three narrowly defined procfs values that are pure kernel state
# and essential for Issue #71 debugger forensics. Each exemption requires the
# complete line prefix, so free text (host logs, MQTT payloads) never matches:
#   "SigBlk:\t0000000000000000"      16-hex signal/capability mask
#   "[<0000000000000000>] fn+0x..."  kernel stack address (/proc/.../stack)
#   "123 (comm) S 1 2 ..."           numeric fields of /proc/<pid>/stat
# An optional short lowercase tag ("status ", "stack ", "stat: ") as written
# by the supervisor forensics and the runtime snapshot is allowed in front.
_PROC_TAG = r'[ \t]*(?:[a-z]+:?[ \t]+)?'
_PROC_MASK_PREFIX_RE = re.compile(
    _PROC_TAG + r'(?:SigPnd|ShdPnd|SigBlk|SigIgn|SigCgt|CapInh|CapPrm|CapEff|CapBnd|CapAmb):[ \t]*'
)
_PROC_STACK_PREFIX_RE = re.compile(_PROC_TAG + r'\[<')
_PROC_STACK_SUFFIX_RE = re.compile(r'>\] [A-Za-z_][\w.$]*\+0x[0-9a-f]+/0x[0-9a-f]+(?: \[[\w.-]+\])?[ \t]*\r?(?:\n|$)')
_PROC_STAT_PREFIX_RE = re.compile(_PROC_TAG + r'[0-9]+ \([^()\n]{0,16}\) [A-Za-z] [0-9 -]*')


def _procfs_kernel_value(text: str, start: int, end: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    token_start, token_end = start, end
    while token_start > line_start and text[token_start - 1] in _HEX_CHARS:
        token_start -= 1
    while token_end < len(text) and text[token_end] in _HEX_CHARS:
        token_end += 1
    token = text[token_start:token_end]
    prefix = text[line_start:token_start]
    after = text[token_end:token_end + 1]
    if len(token) == 16 and after in ("", "\n", "\r") and _PROC_MASK_PREFIX_RE.fullmatch(prefix):
        return True
    if (len(token) in (8, 16) and _PROC_STACK_PREFIX_RE.fullmatch(prefix)
            and _PROC_STACK_SUFFIX_RE.match(text, token_end)):
        return True
    return (token.isdigit() and after in ("", " ", "\n", "\r")
            and _PROC_STAT_PREFIX_RE.fullmatch(prefix) is not None)


def _redact_long_id(match: re.Match[str]) -> str:
    if _procfs_kernel_value(match.string, match.start(), match.end()):
        return match.group(0)
    return "<REDACTED-ID>"


def redact_text(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return _LONG_ID_RE.sub(_redact_long_id, text)


def safe_decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _bounded_runtime_text(data: bytes) -> str:
    """Keep support logs useful without allowing an unbounded diagnostic ZIP."""
    if len(data) <= MAX_RUNTIME_LOG_BYTES:
        return safe_decode(data)
    omitted = len(data) - MAX_RUNTIME_LOG_BYTES
    tail = safe_decode(data[-MAX_RUNTIME_LOG_BYTES:])
    return f"[FoxAir diagnostics: omitted {omitted} older bytes]\n{tail}"


def ota_info_summary(data: bytes) -> dict[str, object]:
    summary: dict[str, object] = {
        "path": REMOTE_OTA_INFO,
        "length_bytes": len(data),
        "valid_220_bytes": len(data) == 220,
    }
    if len(data) == 220:
        summary["stored_dtu_version"] = parse_ota_info_version(data)
        summary["version_source"] = "OTA_INFO offset 0x1C (persisted, not authenticated)"
        summary["board_offset"] = int.from_bytes(data[212:216], "little")
        summary["board_down_cnt"] = int.from_bytes(data[216:220], "little")
    return summary


def _valid_run_id(value: str) -> str:
    value = value.strip()
    if not RUN_ID_RE.fullmatch(value):
        raise RuntimeError("invalid run_id returned by DTU")
    return value


def resolve_run_id(adb: AdbClient, requested: str | None) -> str:
    if requested:
        if not RUN_ID_RE.fullmatch(requested):
            raise RuntimeError("invalid requested run_id")
        return requested
    active = adb.shell(f"cat {REMOTE_BASE}/active.lock/run_id 2>/dev/null || true", check=False)
    if active:
        return _valid_run_id(active)
    last = adb.shell(f"cat {REMOTE_BASE}/last_run_id 2>/dev/null || true", check=False)
    if not last:
        raise RuntimeError("DTU has neither an active nor a last OTA run")
    return _valid_run_id(last)


def run_day(run_id: str) -> str | None:
    match = re.match(r"^(\d{8})-", run_id)
    return match.group(1) if match else None


def same_day_run_ids(adb: AdbClient, primary_run_id: str) -> list[str]:
    """Return all valid DTU runner IDs from the primary run's YYYYMMDD day."""
    day = run_day(primary_run_id)
    if not day:
        return [primary_run_id]
    raw = adb.shell(f"ls -1 '{REMOTE_BASE}/runs' 2>/dev/null || true", check=False)
    values: list[str] = []
    for line in raw.splitlines():
        value = line.strip()
        if value.startswith(day + "-") and RUN_ID_RE.fullmatch(value):
            values.append(value)
    if primary_run_id not in values:
        values.append(primary_run_id)
    return sorted(set(values))


def read_optional(adb: AdbClient, remote: str) -> tuple[bytes | None, str | None]:
    marker = adb.shell(f"if [ -f '{remote}' ]; then echo PRESENT; else echo ABSENT; fi", check=False)
    if marker.strip() != "PRESENT":
        return None, "missing"
    try:
        return adb.read_file(remote), None
    except TransportError as error:
        return None, str(error)


# Finds the service with shell builtins only: neither this shell nor a child
# process (pidof) may show the service name, see SERVICE_NAME_SH.
_SERVICE_PIDS_SH = SERVICE_NAME_SH + r'''
service_pids() {
  for P in /proc/[0-9]*; do
    N=
    { read -r N < "$P/comm"; } 2>/dev/null
    if [ "$N" = "$S" ]; then echo "${P#/proc/}"; fi
  done
}
SERVICE_PIDS=$(service_pids)
SERVICE_PID=${SERVICE_PIDS%%[!0-9]*}
'''


def system_snapshot(adb: AdbClient) -> str:
    command = _SERVICE_PIDS_SH + r'''
echo "boot_id=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || true)"
echo "dtu_system_time_utc=$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || true)"
echo "uptime=$(cat /proc/uptime 2>/dev/null || true)"
echo "loadavg=$(cat /proc/loadavg 2>/dev/null || true)"
echo "mem_total_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null)"
echo "mem_free_kb=$(awk '/^MemFree:/ {print $2}' /proc/meminfo 2>/dev/null)"
echo "mem_available_kb=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo 2>/dev/null)"
echo "service_pids=$(echo $SERVICE_PIDS)"
if [ -n "$SERVICE_PID" ]; then
  echo "service_state=$(awk '/^State:/ {print $2,$3}' /proc/$SERVICE_PID/status 2>/dev/null)"
  echo "service_tracer_pid=$(awk '/^TracerPid:/ {print $2}' /proc/$SERVICE_PID/status 2>/dev/null)"
  echo "service_vmrss_kb=$(awk '/^VmRSS:/ {print $2}' /proc/$SERVICE_PID/status 2>/dev/null)"
  echo "service_vmsize_kb=$(awk '/^VmSize:/ {print $2}' /proc/$SERVICE_PID/status 2>/dev/null)"
  echo "service_threads=$(awk '/^Threads:/ {print $2}' /proc/$SERVICE_PID/status 2>/dev/null)"
fi
echo "service_sha256=$(sha256sum 2>/dev/null < "/data/$S" | awk '{print $1}')"
echo "data_free_kb=$(df -k /data 2>/dev/null | awk 'NR==2 {print $4}')"
echo "watchdog_pids=$(ps 2>/dev/null | awk '$4 == "{helloworld}" {print $1}' | tr '\n' ' ')"
for marker in run.active transfer-started original-service-owns; do
  if [ -e "/tmp/phnix_ota_hook/$marker" ]; then echo "hook_marker_$marker=present"; else echo "hook_marker_$marker=absent"; fi
done
'''
    return redact_text(adb.shell(command, check=False))


def runtime_snapshot(adb: AdbClient) -> str:
    """Collect one passive support snapshot; no polling, tracing or process signals."""
    command = _SERVICE_PIDS_SH + r'''
echo "=== capture: DTU-SYSTEMZEIT (nicht Hostzeit) ==="
date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || true
echo "service_pid=$SERVICE_PID"
echo "=== /proc/uptime ==="
cat /proc/uptime 2>/dev/null || true
echo "=== /proc/loadavg ==="
cat /proc/loadavg 2>/dev/null || true
echo "=== /proc/meminfo ==="
cat /proc/meminfo 2>/dev/null || true
echo "=== ps ==="
ps 2>/dev/null || true
if [ -n "$SERVICE_PID" ]; then
  echo "=== /proc/$SERVICE_PID/status ==="
  cat /proc/$SERVICE_PID/status 2>/dev/null || true
  echo "=== /proc/$SERVICE_PID/stat ==="
  cat /proc/$SERVICE_PID/stat 2>/dev/null || true
fi
# Every thread of the service, GDB and gdbserver (Issue #71): the main thread
# alone cannot show which LWP a stuck debugger pair is waiting for.
SEEN=" "
dump_threads() {
  role=$1 pid=$2
  case "$pid" in ''|*[!0-9]*) return 0 ;; esac
  case "$SEEN" in *" $pid "*) return 0 ;; esac
  SEEN="$SEEN$pid "
  if [ ! -d "/proc/$pid/task" ]; then echo "=== threads $role pid=$pid: not running ==="; return 0; fi
  echo "=== threads $role pid=$pid ==="
  for task in /proc/$pid/task/*; do
    [ -d "$task" ] || continue
    echo "--- $role pid=$pid tid=${task##*/} ---"
    echo "wchan: $(cat "$task/wchan" 2>/dev/null)"
    echo "syscall: $(cat "$task/syscall" 2>/dev/null)"
    echo "stat: $(cat "$task/stat" 2>/dev/null)"
    cat "$task/status" 2>/dev/null || true
    if [ -r "$task/stack" ]; then sed 's/^/stack /' "$task/stack" 2>/dev/null || true; fi
  done
}
for pid in $SERVICE_PIDS; do dump_threads service "$pid"; done
for pid in $(cat /tmp/phnix_ota_hook/gdb.pid 2>/dev/null) $(pidof gdb gdb-multiarch 2>/dev/null); do dump_threads gdb "$pid"; done
for pid in $(cat /tmp/phnix_ota_hook/gdbserver.pid 2>/dev/null) $(pidof gdbserver 2>/dev/null); do dump_threads gdbserver "$pid"; done
echo "=== dmesg tail (last 400 lines) ==="
dmesg 2>&1 | tail -n 400 2>/dev/null || true
'''
    return redact_text(adb.shell(command, check=False))


def _host_logs_for_day(directory: Path | None, day: str | None) -> list[Path]:
    if directory is None or day is None or not directory.is_dir():
        return []
    return sorted(
        path for path in directory.glob(f"FoxAir_Update_{day}-*.log")
        if path.is_file()
    )


def _latest_saved_dtu_archive(directory: Path | None) -> Path | None:
    if directory is None or not directory.is_dir():
        return None
    candidates = [
        path for path in directory.glob("FoxAir_DTU_Logs_*.zip")
        if path.is_file()
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: (path.stat().st_mtime_ns, path.name))


def _saved_archive_manifest(path: Path) -> dict[str, object]:
    with zipfile.ZipFile(path) as archive:
        try:
            raw = archive.read("diagnostic_manifest.json")
        except KeyError as error:
            raise RuntimeError(f"saved DTU archive has no diagnostic manifest: {path}") from error
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"saved DTU archive has an invalid diagnostic manifest: {path}") from error
    if not isinstance(value, dict):
        raise RuntimeError(f"saved DTU archive manifest is not an object: {path}")
    return value


def _copy_saved_archive_entries(source: Path, target: zipfile.ZipFile) -> list[str]:
    copied: list[str] = []
    with zipfile.ZipFile(source) as saved:
        for info in saved.infolist():
            name = info.filename
            if name == "diagnostic_manifest.json" or name == "host/foxair-updater.log":
                continue
            # Host/day logs are refreshed below from the real Logs directory.
            if name.startswith("host/day/"):
                continue
            data = saved.read(info)
            target.writestr(name, data)
            copied.append(name)
    return copied


def create_bundle_from_saved_archive(
    output: Path,
    saved_archive: Path,
    *,
    host_log: Path | None = None,
    host_log_dir: Path | None = None,
    app_version: str = "unknown",
) -> dict[str, object]:
    """Create a repeatable diagnostic export after the DTU run was cleaned."""
    source_manifest = _saved_archive_manifest(saved_archive)
    run_id = str(source_manifest.get("run_id") or "").strip()
    if run_id and not RUN_ID_RE.fullmatch(run_id):
        raise RuntimeError(f"saved DTU archive contains invalid run_id: {run_id!r}")
    run_ids_raw = source_manifest.get("run_ids") or ([run_id] if run_id else [])
    run_ids = [
        str(value) for value in run_ids_raw
        if isinstance(value, str) and RUN_ID_RE.fullmatch(value)
    ] if isinstance(run_ids_raw, list) else ([run_id] if run_id else [])
    day = str(source_manifest.get("run_day") or "").strip() or (run_day(run_id) if run_id else None)

    output = output.expanduser().resolve()
    saved_archive = saved_archive.expanduser().resolve()
    if output == saved_archive:
        raise RuntimeError("diagnostic output must not overwrite the saved DTU archive")
    output.parent.mkdir(parents=True, exist_ok=True)

    included: list[str] = []
    host_logs: list[str] = []
    with tempfile.NamedTemporaryFile(prefix="foxair-diagnostics-", suffix=".zip", delete=False, dir=output.parent) as tmp:
        temp_path = Path(tmp.name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            included.extend(_copy_saved_archive_entries(saved_archive, archive))

            if host_log and host_log.is_file():
                text = redact_text(host_log.read_text(encoding="utf-8", errors="replace"))
                archive.writestr("host/foxair-updater.log", text)
                included.append("host/foxair-updater.log")

            for path in _host_logs_for_day(host_log_dir, day):
                text = redact_text(path.read_text(encoding="utf-8", errors="replace"))
                archive.writestr(f"host/day/{path.name}", text)
                host_logs.append(path.name)
                included.append(f"host/day/{path.name}")

            ota_info_included = OTA_INFO_ARCHIVE_PATH in included
            manifest = {
                "schema": "foxair-diagnostic-bundle-v2",
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "app_version": app_version,
                "run_id": run_id or None,
                "run_day": day,
                "run_ids": run_ids,
                "host_logs": host_logs,
                "included": included,
                "missing": {},
                "source": "saved-local-dtu-archive",
                "saved_dtu_archive": str(saved_archive),
                "privacy": {
                    "firmware_included": False,
                    "ota_info_binary_included": ota_info_included,
                    "statistics_binary_included": False,
                    "text_redaction_applied": True,
                },
            }
            archive.writestr("diagnostic_manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        os.replace(temp_path, output)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    return {
        "ok": True,
        "output": str(output),
        "run_id": run_id or None,
        "run_ids": run_ids,
        "run_day": day,
        "host_logs": host_logs,
        "included": included,
        "missing": {},
        "source": "saved-local-dtu-archive",
        "saved_dtu_archive": str(saved_archive),
    }


def create_host_only_bundle(
    output: Path,
    *,
    host_log: Path | None = None,
    host_log_dir: Path | None = None,
    app_version: str = "unknown",
    reason: str = "",
) -> dict[str, object]:
    """Save the local GUI log and today's Windows update logs without DTU data.

    Used when neither the DTU nor a saved local DTU archive is available, for
    example when ADB is not connected. Nothing on the DTU is read or changed.
    """
    day = datetime.now().strftime("%Y%m%d")
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    included: list[str] = []
    host_logs: list[str] = []
    with tempfile.NamedTemporaryFile(prefix="foxair-diagnostics-", suffix=".zip", delete=False, dir=output.parent) as tmp:
        temp_path = Path(tmp.name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            if host_log and host_log.is_file():
                text = redact_text(host_log.read_text(encoding="utf-8", errors="replace"))
                archive.writestr("host/foxair-updater.log", text)
                included.append("host/foxair-updater.log")

            for path in _host_logs_for_day(host_log_dir, day):
                text = redact_text(path.read_text(encoding="utf-8", errors="replace"))
                archive.writestr(f"host/day/{path.name}", text)
                host_logs.append(path.name)
                included.append(f"host/day/{path.name}")

            manifest = {
                "schema": "foxair-diagnostic-bundle-v2",
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "app_version": app_version,
                "run_id": None,
                "run_day": day,
                "run_ids": [],
                "host_logs": host_logs,
                "included": included,
                "missing": {"dtu": redact_text(reason) or "unavailable"},
                "source": "host-only",
                "dtu_data_included": False,
                "privacy": {
                    "firmware_included": False,
                    "ota_info_binary_included": False,
                    "statistics_binary_included": False,
                    "text_redaction_applied": True,
                },
            }
            archive.writestr("diagnostic_manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        os.replace(temp_path, output)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    return {
        "ok": True,
        "output": str(output),
        "run_id": None,
        "run_ids": [],
        "run_day": day,
        "host_logs": host_logs,
        "included": included,
        "missing": {"dtu": redact_text(reason) or "unavailable"},
        "source": "host-only",
        "dtu_data_included": False,
    }


def create_bundle(
    adb: AdbClient,
    output: Path,
    *,
    run_id: str | None = None,
    host_log: Path | None = None,
    host_log_dir: Path | None = None,
    app_version: str = "unknown",
) -> dict[str, object]:
    try:
        resolved = resolve_run_id(adb, run_id)
    except (RuntimeError, OSError) as error:
        # An explicit run-id must never silently resolve to another local run.
        if run_id:
            raise
        saved_archive = _latest_saved_dtu_archive(host_log_dir)
        if saved_archive is None:
            # v0.6.0: without a reachable DTU run and without a saved local
            # DTU archive, still save everything that exists on this PC.
            return create_host_only_bundle(
                output,
                host_log=host_log,
                host_log_dir=host_log_dir,
                app_version=app_version,
                reason=str(error),
            )
        return create_bundle_from_saved_archive(
            output,
            saved_archive,
            host_log=host_log,
            host_log_dir=host_log_dir,
            app_version=app_version,
        )

    run_ids = same_day_run_ids(adb, resolved)
    day = run_day(resolved)
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    included: list[str] = []
    missing: dict[str, str] = {}
    host_logs: list[str] = []
    ota_info_included = False
    with tempfile.NamedTemporaryFile(prefix="foxair-diagnostics-", suffix=".zip", delete=False, dir=output.parent) as tmp:
        temp_path = Path(tmp.name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for collected_run_id in run_ids:
                run_dir = f"{REMOTE_BASE}/runs/{collected_run_id}"
                prefix = f"dtu-runs/{collected_run_id}"
                for relative in TEXT_FILES:
                    remote = f"{run_dir}/{relative}"
                    data, error = read_optional(adb, remote)
                    missing_key = f"{collected_run_id}/{relative}"
                    if data is None:
                        missing[missing_key] = error or "unavailable"
                        continue
                    text = redact_text(safe_decode(data))
                    archive.writestr(f"{prefix}/{relative}", text)
                    included.append(missing_key)
                    # Keep the historical single-run path as a convenient alias
                    # for the primary/current run.
                    if collected_run_id == resolved:
                        archive.writestr(f"dtu-run/{relative}", text)

            ota_info, ota_info_error = read_optional(adb, REMOTE_OTA_INFO)
            if ota_info is None:
                missing[REMOTE_OTA_INFO] = ota_info_error or "unavailable"
            else:
                archive.writestr(OTA_INFO_ARCHIVE_PATH, ota_info)
                summary = ota_info_summary(ota_info)
                archive.writestr(
                    OTA_INFO_SUMMARY_PATH,
                    json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                )
                included.extend((OTA_INFO_ARCHIVE_PATH, OTA_INFO_SUMMARY_PATH))
                ota_info_included = True

            for archive_name, remote in LIVE_RUNTIME_TEXT_FILES.items():
                data, error = read_optional(adb, remote)
                if data is None:
                    missing[remote] = error or "unavailable"
                    continue
                text = redact_text(_bounded_runtime_text(data))
                archive.writestr(archive_name, text)
                included.append(archive_name)

            # Time and connection evidence keep host/DTU timestamps separate.
            # Never probe an in-use modem AT port.
            try:
                dtu_report = read_dtu_diagnostics(adb)
                archive.writestr(
                    DTU_DIAGNOSTICS_PATH,
                    json.dumps(dtu_report, indent=2, ensure_ascii=False) + "\n",
                )
                included.append(DTU_DIAGNOSTICS_PATH)
            except (OSError, ValueError, RuntimeError) as error:
                missing[DTU_DIAGNOSTICS_PATH] = type(error).__name__

            snapshot = system_snapshot(adb) + "\n"
            archive.writestr("dtu-run/system_snapshot.txt", snapshot)
            archive.writestr(f"dtu-runs/{resolved}/system_snapshot.txt", snapshot)
            included.append(f"{resolved}/system_snapshot.txt")

            runtime = runtime_snapshot(adb) + "\n"
            archive.writestr(RUNTIME_SNAPSHOT_PATH, runtime)
            included.append(RUNTIME_SNAPSHOT_PATH)

            if host_log and host_log.is_file():
                text = redact_text(host_log.read_text(encoding="utf-8", errors="replace"))
                archive.writestr("host/foxair-updater.log", text)
                included.append("host/foxair-updater.log")

            for path in _host_logs_for_day(host_log_dir, day):
                text = redact_text(path.read_text(encoding="utf-8", errors="replace"))
                archive.writestr(f"host/day/{path.name}", text)
                host_logs.append(path.name)
                included.append(f"host/day/{path.name}")

            manifest = {
                "schema": "foxair-diagnostic-bundle-v2",
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "app_version": app_version,
                "run_id": resolved,
                "run_day": day,
                "run_ids": run_ids,
                "host_logs": host_logs,
                "included": included,
                "missing": missing,
                "source": "live-dtu-run",
                "privacy": {
                    "firmware_included": False,
                    "ota_info_binary_included": ota_info_included,
                    "statistics_binary_included": False,
                    "text_redaction_applied": True,
                },
            }
            archive.writestr("diagnostic_manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        os.replace(temp_path, output)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    return {
        "ok": True,
        "output": str(output),
        "run_id": resolved,
        "run_ids": run_ids,
        "run_day": day,
        "host_logs": host_logs,
        "included": included,
        "missing": missing,
        "source": "live-dtu-run",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="FoxAir DTU OTA diagnostic ZIP exporter")
    parser.add_argument("--adb", default=shutil.which("adb") or "adb")
    parser.add_argument("--serial")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--host-log", type=Path)
    parser.add_argument("--host-log-dir", type=Path)
    parser.add_argument("--app-version", default="unknown")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    adb = AdbClient(args.adb, args.serial)
    try:
        result = create_bundle(
            adb,
            args.output,
            run_id=args.run_id,
            host_log=args.host_log,
            host_log_dir=args.host_log_dir,
            app_version=args.app_version,
        )
    except (RuntimeError, TransportError, OSError, zipfile.BadZipFile) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
