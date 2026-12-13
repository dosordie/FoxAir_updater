"""Host-side resolution of a stopped DTU OTA run (v0.5.5).

Two logically separate actions, both for v0.5.4 and v0.5.5 runs:

* ``complete_run`` ("Lauf nachträglich abschließen"): the mainboard success is
  proven (run-bound C36E 5 plus target version, or the qualified C544
  substitute). Writes the terminal result ``mainboard-success`` and releases
  the old OTA lock. DTU operation is reported separately.
* ``discard_run`` ("Lauf verwerfen"): no sufficient success evidence is
  required or claimed. Writes ``discarded`` without any success message and
  releases the lock.

Both run on the host in Python because a v0.5.4 run only knows its own,
hash-pinned supervisor actions. Neither action ever touches OTA_INFO or any
other original PHNIX file, signals a process or restarts anything. An
orphaned lock from an earlier boot, a missing debugger or ``offset ==
length`` prove nothing about the mainboard on their own.

Evidence rules: RE FoxAir_private d30daa3 (section 13) and 76731be (C544
section 13, completion section 14).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from updater.common.adb_transport import TransportError
from updater.common.phnix_modem_info import ModemInfoReadError, read_process_memory
from updater.dtu_ota.build_profiles import DtuBuildIdentificationError, DtuBuildProfile, identify_adb

REMOTE_BASE = "/data/foxair_ota_runner"
STATUS_SCHEMA = "foxair-dtu-ota-run-v1"
LEGACY_HOOK_STATE = "/tmp/phnix_ota_hook"
OTA_INFO_PATH = "/data/phnixIot_device_OTA_INFO"  # read only (od), never written
# Board window after the last proven transfer progress; the same 15 minutes
# the supervisor allows for board completion (board_completion_timeout).
DISCARD_WAIT_SECONDS = 900
DISCARD_WAIT_FILE = "discard-wait"
BLOCK_SIZE = 168
USER_HZ = 100

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_CODE_RE = re.compile(rb"^[0-9A-Z]{8}\x00$")
_VERSION_RE = re.compile(rb"^V[0-9]\.[0-9]\x00$")
_GDB_RE = re.compile(r"(?:^|[\s/])gdb(?:server)?(?:$|[\s/])|gdb-multiarch", re.IGNORECASE)

CONFIRMED = frozenset({"c36e5-version", "c544"})
# The board finished installing: no further board window is needed.
FINAL_EVIDENCE = frozenset({"c36e5", "c36e5-version", "c544"})


class RunResolutionError(RuntimeError):
    pass


@dataclass
class Assessment:
    run_id: str
    status: dict[str, Any]
    package: dict[str, Any]
    current_boot: str
    same_boot: bool
    runner_alive: bool
    lock_owner: str | None
    debugger_processes: list[str]
    hook_markers: list[str]
    evidence: str = "none"
    version_source: str = ""
    dtu_restart_allowed: bool = False
    dtu_operation_restored: bool = False
    board_identity: str | None = None
    stale_hook_markers: bool = False
    blockers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Digests of exactly what was evaluated; re-checked under the control lock.
    status_sha: str = ""
    package_sha: str = ""
    c36e_sha: str = ""
    ota_info_token: str = ""
    # Other updater/debugger processes (any run) that forbid a release.
    foreign_processes: list[str] = field(default_factory=list)
    # Seconds until "Lauf verwerfen" may release the lock (0: allowed).
    discard_wait_remaining: int = 0
    ram_conflict: bool = False

    @property
    def mainboard_confirmed(self) -> bool:
        return self.evidence in CONFIRMED

    @property
    def processes_clear(self) -> bool:
        return (not self.debugger_processes and not self.foreign_processes
                and (not self.hook_markers or self.stale_hook_markers))

    @property
    def can_complete(self) -> bool:
        return self.mainboard_confirmed and not self.blockers and self.processes_clear

    @property
    def can_discard(self) -> bool:
        return not self.blockers and self.processes_clear and self.discard_wait_remaining == 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "evidence": self.evidence,
            "version_source": self.version_source,
            "mainboard_confirmed": self.mainboard_confirmed,
            "dtu_restart_allowed": self.dtu_restart_allowed,
            "dtu_operation_restored": self.dtu_operation_restored,
            "board_identity": self.board_identity,
            "same_boot": self.same_boot,
            "runner_alive": self.runner_alive,
            "lock_owner": self.lock_owner,
            "debugger_processes": list(self.debugger_processes),
            "hook_markers": list(self.hook_markers),
            "stale_hook_markers": self.stale_hook_markers,
            "blockers": list(self.blockers),
            "notes": list(self.notes),
            "foreign_processes": list(self.foreign_processes),
            "discard_wait_remaining": self.discard_wait_remaining,
            "ram_conflict": self.ram_conflict,
            "can_complete": self.can_complete,
            "can_discard": self.can_discard,
        }


def _run_id(value: str | None) -> str:
    if not value or not _RUN_ID_RE.fullmatch(value):
        raise RunResolutionError("ungültige Lauf-ID")
    return value


def _cat(adb, path: str) -> str:
    return adb.shell(f"cat '{path}' 2>/dev/null || true")


def _json(adb, path: str) -> dict[str, Any]:
    raw = _cat(adb, path).strip()
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RunResolutionError(f"{path} ist kein gültiges JSON") from error
    if not isinstance(value, dict):
        raise RunResolutionError(f"{path} hat kein gültiges Format")
    return value


def _boot(adb) -> str:
    return adb.shell("cat /proc/sys/kernel/random/boot_id 2>/dev/null || true").strip()


def _remote_sha256(adb, path: str) -> str:
    return adb.shell(f"sha256sum '{path}' 2>/dev/null | awk '{{print toupper($1)}}'").strip()


def _read_bound(adb, path: str) -> tuple[dict[str, Any], str]:
    """Read a JSON file together with the digest of exactly that content.

    The digest is taken before and after the read; only an unchanged file is
    accepted, so a later "unchanged" check under the control lock really
    refers to the evaluated content.
    """
    for _ in range(3):
        before = _remote_sha256(adb, path)
        value = _json(adb, path)
        if before and before == _remote_sha256(adb, path):
            return value, before
    raise RunResolutionError("Der Laufstatus ändert sich gerade. Bitte erneut prüfen.")


def _uptime(adb) -> int | None:
    raw = adb.shell("awk '{split($1,t,\".\"); print t[1]; exit}' /proc/uptime 2>/dev/null || true").strip()
    return int(raw) if raw.isdigit() else None


def _ota_info_token(adb) -> str:
    """Board transfer counters "offset:length" from OTA_INFO, read only."""
    raw = adb.shell(f"od -An -v -tu4 -j212 -N8 '{OTA_INFO_PATH}' 2>/dev/null || true").split()
    return f"{raw[0]}:{raw[1]}" if len(raw) == 2 and all(v.isdigit() for v in raw) else "unknown"


def _discard_wait(adb, result: Assessment, run_dir: str) -> int:
    """Seconds until the board window after the last proven transfer ended.

    Only monotonic uptime of the CURRENT boot is used, never the DTU wall
    clock (which may read 1980). The supervisor's last transfer uptime is
    used only in the run's own boot and only while OTA_INFO still shows the
    transfer position the run recorded: the original service may continue a
    transfer on its own (also after a DTU restart). Otherwise a new
    conservative window starts at the first check and is kept in the run
    directory (boot, uptime, OTA_INFO counters); it restarts on a reboot or
    on any change of the counters, so it never ends early and never blocks
    forever.
    """
    now = _uptime(adb)
    result.ota_info_token = _ota_info_token(adb)
    if now is None or not result.current_boot:
        return DISCARD_WAIT_SECONDS
    status = result.status
    last, offset, length = (status.get("last_transfer_uptime"), status.get("offset"), status.get("length"))
    token = result.ota_info_token
    if (result.same_boot and type(last) is int and 0 < last <= now and token != "unknown"
            and type(offset) is int and type(length) is int):
        ota_offset, ota_length = (int(v) for v in token.split(":"))
        if ota_length == length and abs(ota_offset - offset) <= BLOCK_SIZE:
            return max(0, DISCARD_WAIT_SECONDS - (now - last))
    recorded = _cat(adb, f"{run_dir}/{DISCARD_WAIT_FILE}").split()
    if (len(recorded) == 3 and recorded[0] == result.current_boot and recorded[1].isdigit()
            and int(recorded[1]) <= now and recorded[2] == token):
        return max(0, DISCARD_WAIT_SECONDS - (now - int(recorded[1])))
    adb.shell(f"echo '{result.current_boot} {now} {token}' > '{run_dir}/{DISCARD_WAIT_FILE}'", check=False)
    return DISCARD_WAIT_SECONDS


def _runner_alive(adb, pid: Any, run_id: str) -> bool:
    if type(pid) is not int or pid <= 1:
        return False
    cmd = adb.shell(f"tr '\\000' ' ' < /proc/{pid}/cmdline 2>/dev/null || true")
    return "dtu_ota_supervisor.sh" in cmd and f" run {run_id}" in cmd


def _debugger_processes(adb) -> list[str]:
    raw = adb.shell("ps 2>/dev/null || true")
    return [line.strip() for line in raw.splitlines() if line.strip() and _GDB_RE.search(line)]


def _hook_markers(adb) -> list[str]:
    present = []
    for marker in ("run.active", "transfer-started", "original-service-owns", "injection-started"):
        if adb.shell(f"test -e '{LEGACY_HOOK_STATE}/{marker}' && echo 1 || true").strip() == "1":
            present.append(marker)
    return present


# Process classification, same rule as hook_argv_is_hook() in the v0.5.5
# supervisors: the first argument that is not an interpreter (sh, busybox,
# qemu-*) names what runs. "sh <run>/payload/runtime_hook ..." is a hook,
# "sh <run>/payload/dtu_ota_supervisor.sh run <id>" a runner, "gdb ..." a
# debugger, "busybox httpd ..." a local OTA server. Command lines that only
# mention a name elsewhere ("sh -c" strings, cat/tail) count as nothing. The
# case stays in a function, never inside $( ): older shells (bash 3.2) cannot
# parse it there. One line: single-line adb shell commands only. The
# supervisor name stays a glob so this probe never reads as a supervisor
# "run" command line itself.
_KIND_FN = (
    'foxair_kind() { k=; while IFS= read -r a || test -n "$a"; do '
    'case "$k" in sup) test "$a" = run || return 0; k=run; continue;; run) echo "runner:$a"; return 0;; esac; '
    'case "${a##*/}" in qemu-*|busybox|toybox|sh|ash|bash|dash|mksh) continue;; '
    'runtime_hook|phnix_ota_runtime_hook|phnix_ota_runtime_hook_v10|.phnix_ota_runtime_hook.new) echo hook;; '
    'gdb|gdbserver|gdb-multiarch*) echo gdb;; httpd) echo httpd;; '
    'dtu_ota_supervisor*.sh) k=sup; continue;; esac; return 0; done; '
    'test "$k" = run && echo runner:; return 0; }'
)


def _process_scan(run_dir: str) -> str:
    """Shell (one line) printing "FOXAIR_PROC <pid> <kind>" for every
    updater-relevant process: hook, runner:<run>, gdb, httpd-own, httpd-foreign."""
    return (
        _KIND_FN + "; for p in /proc/[0-9]*; do test \"${p##*/}\" = \"$$\" && continue; "
        "c=$(tr '\\000' ' ' 2>/dev/null < $p/cmdline); "
        "case \"$c\" in *runtime_hook*|*dtu_ota_supervisor*|*gdb*|*httpd*) ;; *) continue;; esac; "
        "k=$(tr '\\000' '\\n' 2>/dev/null < $p/cmdline | head -n 5 | foxair_kind); "
        f"case \"$k\" in httpd) case \"$c\" in *'httpd -p 127.0.0.1:8081'*'-h {run_dir}/payload'*) k=httpd-own;; "
        "*'httpd -p 127.0.0.1:8081'*) k=httpd-foreign;; *) k=;; esac;; esac; "
        "test -n \"$k\" && echo \"FOXAIR_PROC ${p##*/} $k\"; done; true"
    )


def _scan_processes(adb, run_dir: str) -> list[tuple[str, str]]:
    raw = adb.shell(_process_scan(run_dir))
    found = []
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "FOXAIR_PROC" and parts[1].isdigit():
            found.append((parts[1], parts[2]))
    return found


def _hook_processes(adb, run_dir: str = REMOTE_BASE) -> list[str]:
    return [pid for pid, kind in _scan_processes(adb, run_dir) if kind == "hook"]


def _foreign_processes(found: list[tuple[str, str]], run_id: str) -> list[str]:
    """Processes of other runs that forbid releasing this run's lock."""
    return [f"{pid} {kind}" for pid, kind in found
            if kind == "httpd-foreign" or (kind.startswith("runner:") and kind != f"runner:{run_id}")]


def _service_traced(adb) -> bool:
    """True unless every original service process is untraced (fail-closed)."""
    pids = [p for p in adb.shell("pidof phnixIot4G 2>/dev/null || true").split() if p.isdigit()]
    if not pids:
        return True
    for pid in pids:
        tracer = adb.shell(f"awk '/^TracerPid:/ {{print $2}}' /proc/{pid}/status 2>/dev/null || true").strip()
        if tracer != "0":
            return True
    return False


def _service_pid(adb) -> int | None:
    pids = [p for p in adb.shell("pidof phnixIot4G 2>/dev/null || true").split() if p.isdigit()]
    return int(pids[0]) if len(pids) == 1 else None


def _start_uptime(adb, pid: int) -> int | None:
    raw = adb.shell(f"awk '{{print $22}}' /proc/{pid}/stat 2>/dev/null || true").strip()
    return int(raw) // USER_HZ if raw.isdigit() else None


def _process_identity(adb, pid: int) -> str:
    raw = adb.shell(f"awk '{{print $22}}' /proc/{pid}/stat 2>/dev/null || true").strip()
    return f"{pid}:{raw if raw.isdigit() else ''}"


def wire_to_display(wire: str) -> str | None:
    if not re.fullmatch(r"00[0-9][0-9]", wire or ""):
        return None
    return f"V{wire[2]}.{wire[3]}"


def read_board_identity(adb, pid: int, profile: DtuBuildProfile) -> tuple[str, str] | None:
    """Passive read of the C544 fields; None for empty or malformed values."""
    if not profile.board_software_code or not profile.board_software_version:
        return None
    code = read_process_memory(adb, pid, profile.board_software_code, 9)
    version = read_process_memory(adb, pid, profile.board_software_version, 5)
    if not _CODE_RE.fullmatch(code) or not _VERSION_RE.fullmatch(version):
        return None
    return code[:8].decode("ascii"), version[:4].decode("ascii")


def _identity_hex(code: str, display: str) -> str:
    return (code.encode() + b"\0").hex() + ":" + (display.encode() + b"\0").hex()


def _c36e_rows(raw: str) -> list[int]:
    rows = []
    for line in raw.splitlines():
        parts = line.split()
        if not parts or not parts[0].isdigit():
            raise RunResolutionError("C36E-Historie ist nicht lesbar")
        rows.append(int(parts[0]))
    return rows


def _history_ok(rows: list[int]) -> bool:
    accepted = 1 in rows
    staged = ok5 = bad = False
    for status in rows:
        if status == 3:
            staged = True
        if staged and status in (4, 6):
            bad = True
        if ok5 and status != 5:
            bad = True
        if status == 5:
            ok5 = True
    return accepted and not bad


def _transfer_complete(status: dict[str, Any], package: dict[str, Any]) -> bool:
    size, offset, length = package.get("firmware_size"), status.get("offset"), status.get("length")
    if not all(type(v) is int for v in (size, offset, length)):
        return False
    return bool(status.get("c5a8_sent") is True and length == size and length > 0 and offset > 0
                and offset < length + BLOCK_SIZE and length - offset < BLOCK_SIZE)


def _reconcile(adb, run_dir: str, run_id: str) -> None:
    """Let the run's own pinned supervisor record late board evidence first.

    The runner may exit before a delayed C36E 5 arrives; its ``classify``
    action (v0.5.4 and v0.5.5) counts such events into status.json under the
    control lock. Without this, the event count in the status would not match
    the C36E history and the evidence would stay at transfer-complete.
    ``classify`` never signals, restarts or resumes anything and never
    touches OTA_INFO; it is the same step ``DtuOtaClient.status`` runs. Best
    effort: a failure leaves the status as it was, and assess stays fail-closed.
    """
    try:
        adb.shell(
            f"SH=/system/bin/sh; test -x \"$SH\" || SH=/bin/sh; "
            f"test -r '{run_dir}/payload/dtu_ota_supervisor.sh' && "
            f"\"$SH\" '{run_dir}/payload/dtu_ota_supervisor.sh' classify '{run_id}' >/dev/null 2>&1; true",
            check=False)
    except TransportError:
        pass


def assess(adb, run_id: str | None = None, *, display_wire: str | None = None) -> Assessment:
    """Read-only evaluation of the run that holds (or held) the OTA lock."""
    lock_owner = _cat(adb, f"{REMOTE_BASE}/active.lock/run_id").strip() or None
    run_id = _run_id(run_id or lock_owner)
    run_dir = f"{REMOTE_BASE}/runs/{run_id}"
    _reconcile(adb, run_dir, run_id)
    status, status_sha = _read_bound(adb, f"{run_dir}/status.json")
    if status.get("schema") != STATUS_SCHEMA or status.get("run_id") != run_id:
        raise RunResolutionError("Status passt nicht zum Lauf")
    package, package_sha = _read_bound(adb, f"{run_dir}/package.json")
    current_boot = _boot(adb)
    same_boot = bool(current_boot) and status.get("boot_id") == current_boot
    lock_pid_raw = _cat(adb, f"{REMOTE_BASE}/active.lock/pid").strip()
    lock_pid = int(lock_pid_raw) if lock_pid_raw.isdigit() else None
    runner_alive = same_boot and (
        _runner_alive(adb, status.get("runner_pid"), run_id) or _runner_alive(adb, lock_pid, run_id))
    result = Assessment(run_id, status, package, current_boot, same_boot, runner_alive, lock_owner,
                        _debugger_processes(adb), _hook_markers(adb) if same_boot else [],
                        status_sha=status_sha, package_sha=package_sha)
    found = _scan_processes(adb, run_dir)
    result.debugger_processes += [f"{pid} gdb" for pid, kind in found if kind == "gdb"
                                  and not any(line.split()[:1] == [pid] for line in result.debugger_processes)]
    result.foreign_processes = _foreign_processes(found, run_id)
    if result.foreign_processes:
        result.notes.append("Ein anderer Update-Lauf ist auf der DTU aktiv; erst nach seinem Ende kann "
                            "dieser Lauf abgeschlossen oder verworfen werden.")

    if status.get("terminal") is True:
        result.blockers.append("Der Lauf ist bereits abgeschlossen.")
    if runner_alive:
        result.blockers.append("Der Updater-Prozess dieses Laufs läuft noch.")
    if lock_owner and lock_owner != run_id:
        result.blockers.append(f"Die Sperre gehört zu einem anderen Lauf ({lock_owner}).")
    if status.get("state") == "prepared":
        result.blockers.append("Der Lauf wurde nie gestartet; bitte als vorbereiteten Lauf verwerfen.")
    expected = _cat(adb, f"{run_dir}/package.sha256").strip().upper()
    if not expected or package_sha != expected:
        result.blockers.append("Das Paket des Laufs ist nicht mehr unverändert.")
    if package.get("run_id") != run_id:
        result.blockers.append("Paket und Lauf passen nicht zusammen.")
    if result.hook_markers and not result.debugger_processes:
        result.stale_hook_markers = (not any(kind == "hook" for _, kind in found)
                                     and not _service_traced(adb))
        if result.stale_hook_markers:
            result.notes.append(
                "Veraltete Marker eines abgebrochenen Hook-Laufs gefunden; kein Debugger aktiv. "
                "Sie werden beim Verwerfen archiviert.")
    if result.debugger_processes or (result.hook_markers and not result.stale_hook_markers):
        result.notes.append("Debugger oder Hook sind noch aktiv. Bitte zuerst das LTE-Modem neu starten.")
    if not same_boot:
        result.notes.append("Die Sperre stammt aus einem früheren DTU-Start. Das allein beweist nichts über das Mainboard.")

    _grade_evidence(adb, result, run_dir, display_wire)
    if (status.get("transfer_started") is True or status.get("c5a8_sent") is True) \
            and result.evidence not in FINAL_EVIDENCE:
        result.discard_wait_remaining = _discard_wait(adb, result, run_dir)
        if result.discard_wait_remaining:
            minutes = (result.discard_wait_remaining + 59) // 60
            result.notes.append(
                "Das Mainboard könnte die Firmware noch installieren. „Lauf verwerfen“ ist erst "
                f"in etwa {minutes} Minuten möglich (15 Minuten nach dem letzten nachgewiesenen "
                "Transferfortschritt).")
    return result


def _grade_evidence(adb, result: Assessment, run_dir: str, display_wire: str | None) -> None:
    """Graded mainboard evidence (same rules as the v0.5.5 supervisor)."""
    status, package = result.status, result.package
    result.c36e_sha = _remote_sha256(adb, f"{run_dir}/hook-status.json.c36e")
    if not _transfer_complete(status, package):
        return
    result.evidence = "transfer-complete"
    rows_raw = _cat(adb, f"{run_dir}/hook-status.json.c36e")
    try:
        rows = _c36e_rows(rows_raw)
    except RunResolutionError:
        return
    if status.get("c36e_conflict") is True or len(rows) != status.get("c36e_event_count") or not _history_ok(rows):
        return
    if 3 in rows:
        result.evidence = "c36e3"
    has_c36e5 = 5 in rows
    if has_c36e5:
        result.evidence, result.dtu_restart_allowed = "c36e5", True

    source = _ram_source(adb, result, run_dir)
    if has_c36e5:
        if source:
            result.evidence, result.version_source = "c36e5-version", source
        elif (display_wire is not None and display_wire == package.get("wire_version")
              and not result.ram_conflict):
            result.evidence, result.version_source = "c36e5-version", "display"
    elif source:
        result.evidence, result.version_source, result.dtu_restart_allowed = "c544", source, True


_NO_RAM_NOTE = "Die Boardversion konnte nicht aus dem RAM gelesen werden: kein RAM-Nachweis."


def _ram_source(adb, result: Assessment, run_dir: str) -> str:
    """Freshness of the target identity held by the CURRENT original process."""
    code, wire = result.package.get("software_code"), result.package.get("wire_version")
    display = wire_to_display(wire) if isinstance(wire, str) else None
    if not isinstance(code, str) or not display:
        return ""
    try:
        profile = identify_adb(adb)
    except DtuBuildIdentificationError:
        result.notes.append("Unbekannter DTU-Dienst: keine Versionsabfrage aus dem RAM.")
        return ""
    except (ModemInfoReadError, TransportError, OSError, ValueError):
        result.notes.append(_NO_RAM_NOTE)
        return ""
    if profile.service_sha256.upper() != str(result.package.get("expected_service_sha256", "")).upper():
        return ""
    pid = _service_pid(adb)
    if pid is None:
        return ""
    try:
        identity = read_board_identity(adb, pid, profile)
    except (ModemInfoReadError, TransportError, OSError, ValueError):
        # A failed RAM read is simply "no RAM evidence", never a blocker.
        result.notes.append(_NO_RAM_NOTE)
        return ""
    if identity is None:
        result.notes.append("Der DTU-Dienst hat die Boardversion noch nicht gemeldet (C544 kann etwa eine Minute dauern).")
        return ""
    result.board_identity = f"{identity[0]} {identity[1]}"
    started, end = _start_uptime(adb, pid), result.status.get("last_transfer_uptime")
    fresh = (not result.same_boot
             or (started is not None and type(end) is int and end > 0 and started > end))
    if identity != (code, display):
        if fresh:
            # A process started after the transfer reports another version:
            # that contradicts success and must not be overruled by a manual
            # display confirmation.
            result.ram_conflict = True
            result.notes.append(
                f"Der DTU-Dienst meldet nach dem Update frisch {identity[0]} {identity[1]} statt "
                f"{code} {display}. Eine Display-Bestätigung ist deshalb nicht zulässig.")
        return ""
    if not result.same_boot:
        return "ram-new-boot"
    if fresh:
        return "ram-new-process"
    baseline = _cat(adb, f"{run_dir}/board-identity.start").split()
    if (len(baseline) == 2 and baseline[0] == _process_identity(adb, pid)
            and baseline[1] != _identity_hex(code, display)):
        return "ram-changed"
    return ""


def dtu_operation_restored(adb) -> bool:
    """DTU operation display only (never part of the mainboard evidence):
    original service untraced and running, no debugger, no MQTT block, at
    least one running watchdog and an established service MQTT connection."""
    pid = _service_pid(adb)
    if pid is None:
        return False
    state = adb.shell(
        f"awk '/^State:/ {{s=$2}} /^TracerPid:/ {{t=$2}} END {{print s, t}}' /proc/{pid}/status 2>/dev/null || true"
    ).split()
    if len(state) != 2 or state[0] not in {"R", "S", "D", "I"} or state[1] != "0":
        return False
    if _debugger_processes(adb):
        return False
    rules = adb.shell("iptables -S OUTPUT 2>/dev/null || true")
    if "rmnet_data0" in rules and "1883" in rules and "DROP" in rules:
        return False
    # The lab marker file exempts watchdog and MQTT exactly like the supervisor
    # (no watchdogs, no cloud in the QEMU lab). It never exists on a real DTU.
    lab = adb.shell("test -f /data/phnixIot4G.tls-lab && echo 1 || true").strip() == "1"
    watchdogs = adb.shell("ps 2>/dev/null | awk '$4 == \"{helloworld}\" {print $1}' || true").split()
    if not watchdogs and not lab:
        return False  # at least one PHNIX watchdog must run again
    for wd in watchdogs:
        wd_state = adb.shell(f"awk '/^State:/ {{print $2}}' /proc/{wd}/status 2>/dev/null || true").strip()
        if wd_state not in {"R", "S", "D", "I"}:
            return False
    if lab:
        return True
    # The service's own MQTT connection is established (same check as
    # service_mqtt_connected() in the supervisor).
    mqtt = adb.shell(
        "LC_ALL=C netstat -ntp 2>/dev/null | awk -v owner='" + str(pid) + "/' "
        "'($4 ~ /:1883$/ || $5 ~ /:1883$/) && $6==\"ESTABLISHED\" && index($7,owner)==1 {f=1} "
        "END {print f ? \"MQTT_OK\" : \"MQTT_NO\"}' || true")
    return "MQTT_OK" in mqtt


_RESOLVE_SCRIPT = r"""
set -u
RUN_DIR='{run_dir}'; LOCK='{base}/active.lock'; CL="$RUN_DIR/control.lock"; RUN='{run_id}'
ST="$RUN_DIR/.resolve-status.{tag}.json"; RC="$RUN_DIR/.resolve-record.{tag}.json"
ident() {{ t=$(awk '{{print $22}}' /proc/$1/stat 2>/dev/null); case "$t" in ''|*[!0-9]*) t=;; esac; printf '%s:%s' "$1" "$t"; }}
boot=$(tr -d '\r\n ' < /proc/sys/kernel/random/boot_id 2>/dev/null)
me="$(ident $$) $boot"
# Control lock: the same protocol as control_lock_acquire() in the
# supervisors (owner "pid:ticks boot"; a lock is reaped only when its owner is
# provably gone, and only while holding "$CL.reap").
if ! mkdir "$CL" 2>/dev/null; then
    mkdir "$CL.reap" 2>/dev/null || {{ rm -f "$ST" "$RC"; echo FOXAIR_RESOLVE_BUSY; exit 3; }}
    cl_id= cl_boot= cl_extra=
    read -r cl_id cl_boot cl_extra < "$CL/owner" 2>/dev/null || cl_id=
    if test -n "$cl_id" && test -n "$cl_boot" && test -z "$cl_extra"; then
        case "${{cl_id%%:*}}" in
            ''|*[!0-9]*) ;;
            *) if test "$cl_boot" != "$boot" || test "$(ident "${{cl_id%%:*}}")" != "$cl_id"; then
                   rm -f "$CL/owner"; rmdir "$CL" 2>/dev/null
               fi ;;
        esac
    fi
    rmdir "$CL.reap" 2>/dev/null
    mkdir "$CL" 2>/dev/null || {{ rm -f "$ST" "$RC"; echo FOXAIR_RESOLVE_BUSY; exit 3; }}
fi
printf '%s\n' "$me" > "$CL/owner" || {{ rmdir "$CL" 2>/dev/null; rm -f "$ST" "$RC"; echo FOXAIR_RESOLVE_BUSY; exit 3; }}
release() {{
    if test "$(cat "$CL/owner" 2>/dev/null)" = "$me"; then rm -f "$CL/owner"; rmdir "$CL" 2>/dev/null; fi
    rm -f "$ST" "$RC"
}}
trap release EXIT
# Re-validate exactly what was assessed, now under the control lock.
sha() {{ sha256sum "$1" 2>/dev/null | awk '{{print toupper($1)}}'; }}
test "$boot" = '{boot}' || {{ echo FOXAIR_RESOLVE_CHANGED; exit 4; }}
test "$(sha "$RUN_DIR/status.json")" = '{status_sha}' || {{ echo FOXAIR_RESOLVE_CHANGED; exit 4; }}
test "$(sha "$RUN_DIR/package.json")" = '{package_sha}' || {{ echo FOXAIR_RESOLVE_CHANGED; exit 4; }}
test "$(sha "$RUN_DIR/hook-status.json.c36e")" = '{c36e_sha}' || {{ echo FOXAIR_RESOLVE_CHANGED; exit 4; }}
{ota_check}
alive() {{ case "$1" in ''|*[!0-9]*) return 1;; esac; tr '\000' ' ' < /proc/$1/cmdline 2>/dev/null | grep -q "dtu_ota_supervisor.sh.* run $RUN"; }}
if test -d "$LOCK"; then
    test "$(cat "$LOCK/run_id" 2>/dev/null)" = "$RUN" || {{ echo FOXAIR_RESOLVE_FOREIGN_LOCK; exit 5; }}
    alive "$(cat "$LOCK/pid" 2>/dev/null)" && {{ echo FOXAIR_RESOLVE_RUNNER_ALIVE; exit 6; }}
fi
alive '{runner_pid}' && {{ echo FOXAIR_RESOLVE_RUNNER_ALIVE; exit 6; }}
{release_checks}
test -s "$ST" && test -s "$RC" || {{ echo FOXAIR_RESOLVE_STAGING; exit 8; }}
mv "$RC" "$RUN_DIR/resolution.json" || exit 9
mv "$ST" "$RUN_DIR/status.json" || exit 9
cp "$RUN_DIR/status.json" "$RUN_DIR/result.json.tmp.$$" && mv "$RUN_DIR/result.json.tmp.$$" "$RUN_DIR/result.json" || exit 9
for p in /proc/[0-9]*; do
    test "${{p##*/}}" = "$$" && continue
    case "$(tr '\000' ' ' < $p/cmdline 2>/dev/null)" in *"busybox httpd -p 127.0.0.1:8081"*"-h $RUN_DIR/payload"*) kill -TERM "${{p##*/}}" 2>/dev/null;; esac
done
if test -d "$LOCK" && test "$(cat "$LOCK/run_id" 2>/dev/null)" = "$RUN"; then
    rm -f "$LOCK/run_id" "$LOCK/pid" "$LOCK/started_at"; rmdir "$LOCK" 2>/dev/null
fi
test ! -d "$LOCK" || test "$(cat "$LOCK/run_id" 2>/dev/null)" != "$RUN" || {{ echo FOXAIR_RESOLVE_LOCK_KEPT; exit 10; }}
echo FOXAIR_RESOLVE_OK
"""


def _ota_check_script(token: str) -> str:
    """Discard only: OTA_INFO transfer counters unchanged since the assessment."""
    if not token:
        return ":"
    return (f"ot=$(od -An -v -tu4 -j212 -N8 '{OTA_INFO_PATH}' 2>/dev/null | awk 'NF==2 {{print $1 \":\" $2}}'); "
            f"test -n \"$ot\" || ot=unknown; test \"$ot\" = '{token}' || {{ echo FOXAIR_RESOLVE_CHANGED; exit 4; }}")


def _process_guard_script(run_dir: str) -> str:
    """Immediately before the release, under the control lock: no debugger,
    no hook, no runner or local OTA server of any other run."""
    return ("foxair_scan() { " + _process_scan(run_dir) + "; }\n"
            "for k in $(foxair_scan | awk '{print $3}'); do\n"
            "    case \"$k\" in\n"
            "        gdb|hook) echo FOXAIR_RESOLVE_DEBUGGER; exit 7;;\n"
            "        \"runner:$RUN\") echo FOXAIR_RESOLVE_RUNNER_ALIVE; exit 6;;\n"
            "        runner:*|httpd-foreign) echo FOXAIR_RESOLVE_FOREIGN_RUN; exit 11;;\n"
            "    esac\n"
            "done")


def _marker_archive_script() -> str:
    """Service untraced, then archive remaining (now provably stale) markers."""
    return r"""for s in $(pidof phnixIot4G 2>/dev/null); do
    test "$(awk '/^TracerPid:/ {print $2}' /proc/$s/status 2>/dev/null)" = 0 || { echo FOXAIR_RESOLVE_DEBUGGER; exit 7; }
done
# No debugger, no hook script, service untraced: remaining markers are stale.
# Archive them by an atomic rename inside /tmp (kept for diagnostics).
HS='""" + LEGACY_HOOK_STATE + r"""'
for m in run.active transfer-started original-service-owns injection-started; do
    if test -e "$HS/$m"; then
        mv "$HS" "$HS.stale-$(date +%s 2>/dev/null || echo 0)-$$" || { echo FOXAIR_RESOLVE_DEBUGGER; exit 7; }
        break
    fi
done"""


def _release_checks_script(run_dir: str) -> str:
    return _process_guard_script(run_dir) + "\n" + _marker_archive_script()


_FAILURES = {
    "FOXAIR_RESOLVE_BUSY": "Eine andere Abschluss- oder Wiederherstellungsaktion läuft gerade.",
    "FOXAIR_RESOLVE_CHANGED": "Der Laufstatus hat sich inzwischen geändert. Bitte erneut prüfen.",
    "FOXAIR_RESOLVE_FOREIGN_LOCK": "Die Sperre gehört inzwischen zu einem anderen Lauf.",
    "FOXAIR_RESOLVE_RUNNER_ALIVE": "Der Updater-Prozess dieses Laufs läuft noch.",
    "FOXAIR_RESOLVE_DEBUGGER": "Der Debugger hängt noch am Dienst. Bitte zuerst die DTU neu starten.",
    "FOXAIR_RESOLVE_FOREIGN_RUN": "Ein anderer Update-Lauf ist auf der DTU aktiv.",
    "FOXAIR_RESOLVE_STAGING": "Die neuen Statusdateien konnten nicht übertragen werden.",
    "FOXAIR_RESOLVE_LOCK_KEPT": "Die Sperre konnte nicht freigegeben werden.",
}


def _device_time(adb) -> int:
    raw = adb.shell("date +%s 2>/dev/null || true").strip()
    return int(raw) if raw.isdigit() else 0


def _require_diagnostics(path: str | os.PathLike[str] | None) -> str:
    if not path or not Path(path).is_file() or Path(path).stat().st_size == 0:
        raise RunResolutionError("Vorher muss ein Diagnosepaket gesichert werden.")
    return str(path)


def _apply(adb, item: Assessment, new_status: dict[str, Any], record: dict[str, Any], *,
           check_ota_info: bool) -> None:
    run_dir = f"{REMOTE_BASE}/runs/{item.run_id}"
    if not re.fullmatch(r"[0-9A-F]{64}", item.status_sha):
        raise RunResolutionError("Der Laufstatus konnte nicht gelesen werden.")
    # Unique staging names: a parallel action can never take over these files.
    tag = secrets.token_hex(6)
    with tempfile.TemporaryDirectory() as temp:
        local_status = Path(temp) / "status.json"
        local_record = Path(temp) / "record.json"
        local_status.write_text(json.dumps(new_status, separators=(",", ":"), ensure_ascii=True) + "\n")
        local_record.write_text(json.dumps(record, separators=(",", ":"), ensure_ascii=True) + "\n")
        adb.push(local_status, f"{run_dir}/.resolve-status.{tag}.json")
        adb.push(local_record, f"{run_dir}/.resolve-record.{tag}.json")
        script = _RESOLVE_SCRIPT.format(
            run_dir=run_dir, base=REMOTE_BASE, run_id=item.run_id, tag=tag, boot=item.current_boot,
            status_sha=item.status_sha, package_sha=item.package_sha, c36e_sha=item.c36e_sha,
            runner_pid=item.status.get("runner_pid") if type(item.status.get("runner_pid")) is int else "",
            ota_check=_ota_check_script(item.ota_info_token) if check_ota_info else ":",
            release_checks=_release_checks_script(run_dir),
        )
        # Multi-line logic travels as a file: single-line adb shell commands
        # only, as everywhere else in the updater.
        local_script = Path(temp) / "resolve.sh"
        local_script.write_text(script, newline="\n")
        adb.push(local_script, f"{run_dir}/.resolve.{tag}.sh")
    output = adb.shell(
        f"SH=/system/bin/sh; test -x \"$SH\" || SH=/bin/sh; \"$SH\" '{run_dir}/.resolve.{tag}.sh'; "
        f"rm -f '{run_dir}/.resolve.{tag}.sh'",
        check=False)
    if "FOXAIR_RESOLVE_OK" not in output:
        adb.shell(f"rm -f '{run_dir}/.resolve-status.{tag}.json' '{run_dir}/.resolve-record.{tag}.json'", check=False)
        for token, text in _FAILURES.items():
            if token in output:
                raise RunResolutionError(text)
        raise RunResolutionError("Die DTU hat die Aktion nicht bestätigt. Nichts wurde freigegeben.")


def _require_processes_clear(item: Assessment) -> None:
    if item.foreign_processes:
        raise RunResolutionError("Ein anderer Update-Lauf ist auf der DTU aktiv. Bitte dessen Ende abwarten.")
    if not item.processes_clear:
        raise RunResolutionError(
            "Der Debugger oder Hook hängt noch am Dienst. Bitte zuerst die DTU neu starten.")


def complete_run(adb, run_id: str | None = None, *, diagnostics: str | os.PathLike[str] | None,
                 display_wire: str | None = None) -> dict[str, Any]:
    """Lauf nachträglich abschließen: only with proven mainboard success."""
    diagnostics_path = _require_diagnostics(diagnostics)
    item = assess(adb, run_id, display_wire=display_wire)
    if item.blockers:
        raise RunResolutionError(" ".join(item.blockers))
    if not item.mainboard_confirmed:
        raise RunResolutionError(
            "Kein ausreichender Nachweis für den Mainboard-Erfolg "
            f"(Stand: {item.evidence}). Ohne Nachweis bitte „Lauf verwerfen“ verwenden.")
    _require_processes_clear(item)
    item.dtu_operation_restored = dtu_operation_restored(adb)
    now = _device_time(adb)
    status = dict(item.status)
    status.update({
        "state": "completed", "phase": "mainboard-success", "terminal": True,
        "result_type": "mainboard-success", "reason": "", "recovery": "completed",
        "detail": ("Mainboard-Erfolg nachträglich bestätigt (" + item.evidence + ", Versionsquelle "
                   + item.version_source + "). DTU-Betrieb wiederhergestellt: "
                   + ("ja" if item.dtu_operation_restored else "nein") + "."),
        "board_success_confirmed": True, "target_version_confirmed": True,
        "target_version_source": item.version_source, "progress": 100,
        "mainboard_evidence": item.evidence, "mainboard_version_source": item.version_source,
        "dtu_restart_allowed": True, "dtu_operation_restored": item.dtu_operation_restored,
        "updated_at": now or status.get("updated_at", 0), "resolved_by": "host-complete",
    })
    record = {"action": "complete", "run_id": item.run_id, "evidence": item.evidence,
              "version_source": item.version_source, "board_identity": item.board_identity,
              "display_wire": display_wire, "boot_id": item.current_boot, "device_time": now,
              "diagnostics": Path(diagnostics_path).name, "updater": "v0.5.5"}
    _apply(adb, item, status, record, check_ota_info=False)
    return {"ok": True, "result_type": "mainboard-success", **item.as_dict(),
            "dtu_operation_restored": item.dtu_operation_restored}


def discard_run(adb, run_id: str | None = None, *, diagnostics: str | os.PathLike[str] | None) -> dict[str, Any]:
    """Lauf verwerfen: no success claim, diagnostics first, lock released."""
    diagnostics_path = _require_diagnostics(diagnostics)
    item = assess(adb, run_id)
    if item.blockers:
        raise RunResolutionError(" ".join(item.blockers))
    _require_processes_clear(item)
    if item.discard_wait_remaining:
        minutes = (item.discard_wait_remaining + 59) // 60
        raise RunResolutionError(
            "Das Mainboard könnte die Firmware noch installieren. Bitte noch etwa "
            f"{minutes} Minuten warten, dann den Lauf verwerfen.")
    now = _device_time(adb)
    status = dict(item.status)
    status.update({
        "state": "failed", "phase": "discarded", "terminal": True, "result_type": "discarded",
        "reason": "run_discarded",
        "detail": "Lauf bewusst ohne Erfolgsmeldung verworfen; Diagnose gesichert. Mainboard-Stand: " + item.evidence + ".",
        "mainboard_evidence": item.evidence, "mainboard_version_source": item.version_source,
        "updated_at": now or status.get("updated_at", 0), "resolved_by": "host-discard",
    })
    record = {"action": "discard", "run_id": item.run_id, "evidence": item.evidence,
              "boot_id": item.current_boot, "device_time": now,
              "diagnostics": Path(diagnostics_path).name, "updater": "v0.5.5"}
    _apply(adb, item, status, record, check_ota_info=True)
    return {"ok": True, "result_type": "discarded", **item.as_dict()}


_HOST_RESOLUTIONS = {
    "host-discard": ("discarded", "discard"),
    "host-complete": ("mainboard-success", "complete"),
}


def cleanup_host_resolved(adb, run_id: str) -> dict[str, Any]:
    """Remove a run that the host resolved (diagnostics saved before resolving).

    Supervisors pinned in older runs do not know the host results
    (v0.5.4 refuses ``mainboard-success`` and ``discarded``), so the host
    removes exactly the runs that ``complete_run``/``discard_run`` resolved,
    after the usual acknowledgement, and nothing else. Only the run
    directory and a matching ``last_run_id`` are removed.
    """
    run_id = _run_id(run_id)
    run_dir = f"{REMOTE_BASE}/runs/{run_id}"
    status = _json(adb, f"{run_dir}/status.json")
    record = _json(adb, f"{run_dir}/resolution.json")
    expected = _HOST_RESOLUTIONS.get(str(status.get("resolved_by") or ""))
    if (expected is None or status.get("run_id") != run_id or status.get("terminal") is not True
            or status.get("result_type") != expected[0]
            or record.get("action") != expected[1] or record.get("run_id") != run_id):
        raise RunResolutionError("Nur vom Updater abgeschlossene oder verworfene Läufe können hier aufgeräumt werden.")
    if "FOXAIR_ACK" not in adb.shell(f"test -f '{run_dir}/acknowledged' && echo FOXAIR_ACK", check=False):
        raise RunResolutionError("Der Lauf wurde noch nicht bestätigt.")
    if _runner_alive(adb, status.get("runner_pid"), run_id):
        raise RunResolutionError("Der Updater-Prozess dieses Laufs läuft noch.")
    if _cat(adb, f"{REMOTE_BASE}/active.lock/run_id").strip() == run_id:
        raise RunResolutionError("Der Lauf hält noch die Update-Sperre.")
    output = adb.shell(
        f"if test -d '{REMOTE_BASE}/active.lock' && test \"$(cat '{REMOTE_BASE}/active.lock/run_id' 2>/dev/null)\" = '{run_id}'; "
        f"then echo FOXAIR_CLEANUP_LOCKED; else rm -rf '{run_dir}'; "
        f"if test \"$(cat '{REMOTE_BASE}/last_run_id' 2>/dev/null)\" = '{run_id}'; then rm -f '{REMOTE_BASE}/last_run_id'; fi; "
        f"test -e '{run_dir}' && echo FOXAIR_CLEANUP_LEFT || echo FOXAIR_CLEANUP_OK; fi",
        check=False)
    if "FOXAIR_CLEANUP_OK" not in output:
        raise RunResolutionError("Das Laufverzeichnis konnte nicht entfernt werden.")
    return {"ok": True, "run_id": run_id, "cleaned": True}


# Earlier name, kept for callers of the discard-only version.
cleanup_discarded = cleanup_host_resolved
