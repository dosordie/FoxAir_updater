"""Reusable host client for the persistent DTU OTA runner contract."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

from updater.common.dtu_reboot import RESERVATION_PROBE
from updater.common.adb_transport import AdbClient, TransportError
from updater.common.firmware_manifest import FirmwareManifest

from .package import (
    DtuOtaPackage, OFFLINE_V12_ONLY, RUN_ID_RE, ota_command_bytes, payload_pair_bytes,
)
from .connectivity import dtu_connection
from .build_profiles import identify_adb, describe_build, V12, DtuBuildIdentificationError


REMOTE_BASE = "/data/foxair_ota_runner"
STATUS_SCHEMA = "foxair-dtu-ota-run-v1"
LEGACY_OPTIONAL_STATUS_DEFAULTS = {
    "service_restart_requested": False,
    "service_restart_verified": False,
    "mqtt_isolation_requested": False,
    "mqtt_isolated": False,
    "boot_id": "",
}


class RunnerClientError(RuntimeError):
    pass


def _run_id(value: str) -> str:
    if not RUN_ID_RE.fullmatch(value):
        raise RunnerClientError("invalid run_id")
    return value


class DtuOtaClient:
    def __init__(self, adb: AdbClient, *, source_root: Path | None = None):
        self.adb = adb
        self.source_root = source_root or Path(__file__).resolve().parents[2]
        payload = self.source_root / "updater/dtu_ota/payload"
        self.supervisor = payload / "dtu_ota_supervisor.sh"
        self.hook = payload / "phnix_ota_runtime_hook"

    def identify_build(self) -> dict[str, Any]:
        """Read-only exact identification, including experimental/blocked builds."""
        return describe_build(identify_adb(self.adb))

    def _run_dir(self, run_id: str) -> str:
        return f"{REMOTE_BASE}/runs/{_run_id(run_id)}"

    def _active_lock_run_id(self) -> str | None:
        value = self.adb.shell(f"cat {REMOTE_BASE}/active.lock/run_id 2>/dev/null || true")
        if not value:
            return None
        return _run_id(value.strip())

    def current_run_id(self) -> str:
        active = self.active_run_id()
        if active is not None:
            return active
        value = self.adb.shell(f"cat {REMOTE_BASE}/last_run_id 2>/dev/null || true")
        if not value:
            raise RunnerClientError("DTU has no last_run_id")
        return _run_id(value.strip())

    def active_run_id(self) -> str | None:
        run_id = self._active_lock_run_id()
        if run_id is None:
            return None
        raw = self.adb.shell(
            f"cat '{self._run_dir(run_id)}/status.json' 2>/dev/null || true"
        )
        try:
            status = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            raise RunnerClientError(f"active lock for {run_id} has no valid status")
        if (
            status.get("schema") != STATUS_SCHEMA
            or status.get("run_id") != run_id
            or status.get("terminal") is True
        ):
            raise RunnerClientError(f"active lock for {run_id} is inconsistent with its status")
        return run_id

    def prepare(
        self,
        *,
        manifest_path: Path,
        firmware_path: Path | None = None,
        run_id: str | None = None,
        mode: str = "full",
        restart_service_before_update: bool = False,
        isolate_mqtt: bool = False,
        offline_mode: bool = False,
    ) -> dict[str, Any]:
        active = self.active_run_id()
        if active is not None:
            raise RunnerClientError(f"active DTU OTA run blocks prepare: {active}")
        # Read-only early check. The supervisor independently checks again
        # at preflight and start to cover races.
        reservation = self.adb.shell(RESERVATION_PROBE)
        if reservation.strip() not in {"FREE", "STALE"}:
            raise RunnerClientError("DTU reboot reservation blocks prepare")
        # Identify before creating a run directory or uploading any payload.
        # The old proven V1.2 package and runtime hook remain unchanged.
        try:
            profile = identify_adb(self.adb)
        except DtuBuildIdentificationError as error:
            raise RunnerClientError(str(error)) from error
        if not profile.ota_enabled:
            raise RunnerClientError(describe_build(profile)["reason"])
        if offline_mode and profile != V12:
            raise RunnerClientError(OFFLINE_V12_ONLY)
        payload_sources = self.source_root / "updater/dtu_ota/payload"
        hook = self.hook if profile == V12 else payload_sources / profile.hook_filename
        supervisor = (
            self.supervisor if profile == V12
            else payload_sources / "dtu_ota_supervisor_v10.sh"
        )
        run_id = _run_id(run_id or time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10000:04d}")
        manifest = FirmwareManifest.load(manifest_path)
        firmware = manifest.resolve_firmware(manifest_path, firmware_path)
        package = DtuOtaPackage.build(
            run_id=run_id, manifest=manifest, firmware=firmware, hook=hook,
            supervisor=supervisor, mode=mode,
            restart_service_before_update=restart_service_before_update,
            isolate_mqtt=isolate_mqtt,
            offline_mode=offline_mode,
            expected_service_sha256=profile.service_sha256,
            expected_service_build_id=profile.elf_build_id,
        )
        hook_bytes, supervisor_bytes = payload_pair_bytes(hook, supervisor, offline_mode=offline_mode)
        # Hint for the user only; read before the run touches the service.
        connection = "" if offline_mode else dtu_connection(self.adb, profile)
        run_dir = self._run_dir(run_id)
        payload = f"{run_dir}/payload"
        self.adb.shell(f"mkdir -p '{payload}' '{run_dir}/state'")
        with tempfile.TemporaryDirectory() as temp:
            supervisor_path = Path(temp) / "dtu_ota_supervisor.sh"
            supervisor_path.write_bytes(supervisor_bytes)
            hook_path = Path(temp) / "runtime_hook"
            hook_path.write_bytes(hook_bytes)
            package_path = Path(temp) / "package.json"
            package_path.write_bytes(package.canonical_bytes())
            command_path = Path(temp) / "ota-command.json"
            command_path.write_bytes(ota_command_bytes(manifest))
            self.adb.push(supervisor_path, f"{payload}/dtu_ota_supervisor.sh")
            self.adb.push(hook_path, f"{payload}/runtime_hook")
            self.adb.push(firmware, f"{payload}/firmware.bin")
            self.adb.push(package_path, f"{run_dir}/package.json")
            self.adb.push(command_path, f"{payload}/ota-command.json")
        self.adb.shell(
            f"printf '%s\\n' '{package.sha256}' > '{run_dir}/package.sha256'; "
            f"chmod 700 '{payload}/dtu_ota_supervisor.sh' '{payload}/runtime_hook'"
        )
        try:
            self.adb.shell(
                f"SH=/system/bin/sh; test -x \"$SH\" || SH=/bin/sh; "
                f"\"$SH\" '{payload}/dtu_ota_supervisor.sh' preflight '{run_id}'"
            )
        except TransportError as error:
            # Early supervisor refusals intentionally do not create a status.
            # Do not let a missing status mask the original reservation error.
            if "DTU reboot reservation blocks prepare" in str(error):
                raise RunnerClientError("DTU reboot reservation blocks prepare") from error
            if "stale or ambiguous active lock blocks prepare" in str(error):
                raise RunnerClientError("stale or ambiguous active lock blocks prepare") from error
            try:
                rejected = self.status(run_id, reconcile=False)
            except (RunnerClientError, TransportError, OSError, ValueError):
                raise error
            reason = rejected.get("reason") or rejected.get("phase") or "preflight_failed"
            detail = rejected.get("detail") or str(error)
            failure = RunnerClientError(f"DTU preflight rejected ({reason}): {detail}")
            failure.dtu_connection = connection
            raise failure from error
        result = self.status(run_id, reconcile=False)
        # Human-readable identity accompanies the successful preflight result.
        # The on-device supervisor still validates the independently pinned SHA256.
        result["dtu_identity"] = describe_build(profile)
        if connection:
            result["dtu_connection"] = connection
        return result

    def start(self, run_id: str) -> dict[str, Any]:
        run_dir = self._run_dir(run_id)
        command = (
            f"SH=/system/bin/sh; test -x \"$SH\" || SH=/bin/sh; "
            f"setsid \"$SH\" '{run_dir}/payload/dtu_ota_supervisor.sh' run '{run_id}' "
            f"</dev/null >>'{run_dir}/launcher.log' 2>&1 & sleep 1"
        )
        self.adb.shell(command)
        # setsid is asynchronous: shell success only confirms dispatch, not
        # ownership or execution of the supervisor. Never launch it a second time.
        deadline = time.monotonic() + 15.0
        while True:
            result = self.status(run_id, reconcile=False)
            if result.get("terminal") is True or result.get("state") == "running":
                return result
            if time.monotonic() >= deadline:
                break
            time.sleep(0.5)
        try:
            launcher = self.adb.shell(
                f"tail -c 2048 '{run_dir}/launcher.log' 2>/dev/null || true"
            ).strip()
        except (TransportError, OSError):
            launcher = ""
        detail = f" Launcher: {launcher}" if launcher else ""
        raise RunnerClientError(
            "Start des Firmwareupdates nicht bestätigt. Bitte zuerst den Update-Status prüfen; "
            "keinen erneuten Start erzwingen. Lauf-ID: " + run_id + "." + detail
        )

    def status(self, run_id: str | None = None, *, reconcile: bool = True) -> dict[str, Any]:
        run_id = _run_id(run_id or self.current_run_id())
        run_dir = self._run_dir(run_id)
        if reconcile:
            self.adb.shell(
                f"SH=/system/bin/sh; test -x \"$SH\" || SH=/bin/sh; "
                f"\"$SH\" '{run_dir}/payload/dtu_ota_supervisor.sh' classify '{run_id}'",
                check=False,
            )
        raw = self.adb.shell(f"cat '{run_dir}/status.json'")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as error:
            raise RunnerClientError(f"invalid DTU status JSON: {error}") from error
        required = {"schema", "run_id", "state", "phase", "terminal", "updated_at",
                    "transfer_started", "original_service_authoritative", "abort_allowed", "recovery"}
        missing = sorted(required - value.keys())
        if missing or value.get("schema") != STATUS_SCHEMA or value.get("run_id") != run_id:
            raise RunnerClientError(f"invalid status contract (missing={missing})")

        missing_new = sorted(set(LEGACY_OPTIONAL_STATUS_DEFAULTS) - value.keys())
        if missing_new:
            active_lock = self._active_lock_run_id()
            safely_inactive = active_lock != run_id and (
                value.get("terminal") is True or value.get("state") != "running"
            )
            if not safely_inactive:
                raise RunnerClientError(f"invalid status contract (missing={missing_new})")
            for field, default in LEGACY_OPTIONAL_STATUS_DEFAULTS.items():
                value.setdefault(field, default)
            value["legacy_status"] = True
        if value.get("recovery") == "required" and value.get("terminal") is False:
            try:
                value["observed_uptime"] = int(self.adb.shell("cut -d. -f1 /proc/uptime"))
                value["observed_boot_id"] = self.adb.shell("cat /proc/sys/kernel/random/boot_id")
                if value["observed_boot_id"] != value.get("boot_id"):
                    value["target_version_confirmed"] = False
                    value["target_version_source"] = ""
            except (ValueError, OSError, TransportError):
                pass
        return value

    def completion_action(self, action: str, run_id: str, wire_version: str | None = None):
        if action not in {"confirm-display", "recover-communication", "reboot-check", "reboot-complete"}:
            raise RunnerClientError("unknown completion action")
        run_id = _run_id(run_id)
        extra = ""
        if action == "confirm-display":
            if not wire_version or len(wire_version) != 4 or not wire_version.isascii() or not wire_version.isdigit():
                raise RunnerClientError("wire version must contain exactly four ASCII digits")
            extra = f" '{wire_version}'"
        self.adb.shell(
            f'SH=/system/bin/sh; test -x "$SH" || SH=/bin/sh; '
            f'"$SH" \'{self._run_dir(run_id)}/payload/dtu_ota_supervisor.sh\' '
            f"{action} '{run_id}'{extra}"
        )
        return self.status(run_id, reconcile=False)

    def log(self, run_id: str | None = None) -> str:
        run_id = _run_id(run_id or self.current_run_id())
        return self.adb.shell(f"cat '{self._run_dir(run_id)}/runner.log' 2>/dev/null || true")

    def abort_request(self, run_id: str | None = None) -> dict[str, Any]:
        run_id = _run_id(run_id or self.current_run_id())
        self.adb.shell(f"touch '{self._run_dir(run_id)}/abort.request'")
        return self.status(run_id, reconcile=False)

    def discard_prepared(self, run_id: str) -> dict[str, Any]:
        run_id = _run_id(run_id)
        status = self.status(run_id, reconcile=False)
        if (
            status.get("state") != "prepared"
            or status.get("phase") != "dry-run-complete"
            or status.get("terminal") is True
            or status.get("transfer_started") is True
            or status.get("original_service_authoritative") is True
        ):
            raise RunnerClientError(
                "prepared run is not an unstarted dry-run; refusing discard"
            )
        active = self.active_run_id()
        if active is not None:
            raise RunnerClientError(
                f"active DTU OTA run blocks prepared-run discard: {active}"
            )

        run_dir = self._run_dir(run_id)
        self.adb.shell(
            f"rm -rf '{run_dir}'; "
            f"if [ \"$(cat '{REMOTE_BASE}/last_run_id' 2>/dev/null || true)\" = '{run_id}' ]; "
            f"then rm -f '{REMOTE_BASE}/last_run_id'; fi"
        )
        if self.adb.shell(f"test -e '{run_dir}' && echo 1 || true") == "1":
            raise RunnerClientError("prepared run directory still exists after discard")
        last = self.adb.shell(
            f"cat '{REMOTE_BASE}/last_run_id' 2>/dev/null || true"
        ).strip()
        if last == run_id:
            raise RunnerClientError("prepared run is still referenced as last_run_id")
        return {"ok": True, "discarded": True, "run_id": run_id}

    def _lifecycle(self, action: str, run_id: str | None = None) -> dict[str, Any] | None:
        run_id = _run_id(run_id or self.current_run_id())
        run_dir = self._run_dir(run_id)
        self.adb.shell(
            f"SH=/system/bin/sh; test -x \"$SH\" || SH=/bin/sh; "
            f"\"$SH\" '{run_dir}/payload/dtu_ota_supervisor.sh' {action} '{run_id}'"
        )
        if action == "cleanup":
            return None
        return self.status(run_id, reconcile=False)

    def acknowledge(self, run_id: str | None = None) -> dict[str, Any]:
        value = self._lifecycle("ack", run_id)
        assert value is not None
        return value

    def cleanup(self, run_id: str | None = None) -> None:
        run_id = _run_id(run_id or self.current_run_id())
        status = self.status(run_id, reconcile=False)
        if status.get("resolved_by") in ("host-discard", "host-complete"):
            # The run's pinned supervisor may predate the host results
            # (v0.5.4 knows neither); the host resolved it, so the host
            # cleans it up (run_resolution).
            from updater.dtu_ota import run_resolution
            from updater.dtu_ota.run_resolution import RunResolutionError
            try:
                run_resolution.cleanup_host_resolved(self.adb, run_id)
            except RunResolutionError as error:
                raise RunnerClientError(str(error)) from error
            return
        self._lifecycle("cleanup", run_id)
