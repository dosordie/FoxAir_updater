#!/usr/bin/env python3
"""Observe an Issue 71 run via real loopback TCP-ADB on the isolated TestVM.

Optional fault injection affects only the existing QEMU scenario. Archives a
bounded evidence set before any subsequent simulator reset can remove it.
Does not enable production recovery or initiate an OTA by itself.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from updater.common.adb_transport import AdbClient, TransportError
from updater.dtu_ota.client import DtuOtaClient, _run_id
from updater.dtu_ota.original_state import _crc16_x25


def archive(run_id, destination):
    source = Path("/opt/phnix-lab/rootfs/data/foxair_ota_runner/runs") / _run_id(run_id)
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("status.json", "result.json", "runner.log", "hook.log", "hook-status.json",
                 "hook-status.json.c36e", "hook-status.json.gdb-events", "package.json",
                 "c36e-events.log", "tracer-events.log", "launcher.log", "version-probe.boot",
                 "version-probe.json.c544", "version-probe.json.gdb.log", "version-probe.c544.hex"):
        candidate = source / name
        if candidate.is_file():
            shutil.copy2(candidate, destination / name)
    runtime = Path("/var/lib/foxair-fake-adb/device-tmp/phnix_ota_hook")
    for name in ("runtime.gdb", "gdb.log", "gdb-resume.log", "gdbserver.log"):
        if (runtime / name).is_file():
            (destination / name).write_bytes((runtime / name).read_bytes()[-524288:])
    metadata = Path("/var/lib/foxair-fake-adb/qemu-adb/scenario-lab.json")
    if metadata.is_file():
        record = json.loads(metadata.read_text())
        (destination / "scenario.json").write_text(json.dumps(record, indent=2))
        transcript = Path(record["run_dir"]) / "ttyHSL2-transcript.txt"
        if transcript.is_file():
            shutil.copy2(transcript, destination / "rs485.txt")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observe", required=True)
    parser.add_argument("--timeout", type=int, default=1500)
    parser.add_argument("--crash-at", type=int, action="append", default=[],
                        help="crash the service once at each progress percent (repeatable)")
    parser.add_argument("--offline-at", type=int)
    args = parser.parse_args()
    run_id = _run_id(args.observe)
    if not Path("/opt/phnix-lab/rootfs/data/phnixIot4G.tls-lab").is_file():
        parser.error("isolated TestVM required")
    env = {**os.environ, "ADB_SERVER_SOCKET": "tcp:127.0.0.1:5038"}
    client = DtuOtaClient(AdbClient("adb", "foxair-vm", env=env))
    results = ROOT / "results" / run_id
    results.mkdir(parents=True, exist_ok=True)
    deadline, online_at, previous = time.monotonic() + args.timeout, None, None
    pending_crashes = sorted(set(args.crash_at))
    disconnected = False
    with (results / "campaign.jsonl").open("a", buffering=1) as log:
        def emit(event, **values):
            line = json.dumps(dict(event=event, run_id=run_id, monotonic=time.monotonic(), **values))
            print(line, flush=True)
            log.write(line + "\n")

        def control(*parts):
            output = subprocess.run(["foxair-fake-adbctl", *parts], capture_output=True, text=True, timeout=30)
            emit("control", command=list(parts), returncode=output.returncode, output=(output.stdout + output.stderr)[-2000:])
            output.check_returncode()

        try:
            while time.monotonic() < deadline:
                if online_at is not None and time.monotonic() >= online_at:
                    control("online")
                    online_at = None
                try:
                    status = client.status(run_id, reconcile=False)
                except TransportError as error:
                    key = ("transport-offline",)
                    if previous != key:
                        emit("transport-offline", message=str(error))
                        previous = key
                    time.sleep(2)
                    continue
                key = (status.get("phase"), int(status.get("progress", 0)) // 10,
                       status.get("recovery_attempts"), status.get("target_version_confirmed"))
                if key != previous:
                    emit("status", **{k: status.get(k) for k in (
                        "phase", "progress", "offset", "length", "reason", "recovery_attempts",
                        "board_success_reported", "board_success_confirmed", "cleanup_confirmed",
                        "target_version_confirmed", "c36e_status", "c36e_conflict")})
                    previous = key
                if status.get("terminal") or status.get("recovery") == "required":
                    archive(run_id, results)
                    emit("outcome", status=status, evidence=str(results))
                    return 0 if status.get("terminal") and status.get("result_type") in {"success", "same-version"} else 1
                percent = int(status.get("progress", 0))
                if pending_crashes and percent >= pending_crashes[0] and status.get("phase") not in {"recovery-service-restart", "recovery-hook-attach"}:
                    # Preserve the actual durable record BEFORE killing QEMU.
                    # A later zero record must not be mistaken for a missing
                    # pre-crash checkpoint or reconstructed from held status.
                    raw = client.adb.read_file('/data/phnixIot_device_OTA_INFO')
                    (results / f'ota-info-before-crash-{pending_crashes[0]}.bin').write_bytes(raw)
                    emit('durable-before-crash', length_bytes=len(raw),
                         crc_ok=len(raw) == 220 and int.from_bytes(raw[:4], 'little') == _crc16_x25(raw[4:]),
                         offset=int.from_bytes(raw[212:216], 'little') if len(raw) == 220 else None,
                         length=int.from_bytes(raw[216:220], 'little') if len(raw) == 220 else None)
                    control("service-crash")
                    pending_crashes.pop(0)
                if args.offline_at is not None and percent >= args.offline_at and not disconnected:
                    control("offline")
                    online_at = time.monotonic() + 8
                    disconnected = True
                time.sleep(2)
            archive(run_id, results)
            emit("campaign-timeout", message="No automatic abort or restoration was performed")
            return 2
        finally:
            if online_at is not None:
                control("online")


if __name__ == "__main__":
    raise SystemExit(main())
