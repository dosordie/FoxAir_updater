"""Offline mode: build separate V1.2 payloads for a DTU without mobile service.

The regular hook and supervisor are never modified. This module takes their
packaged bytes, inserts the offline parts from ``payload/dtu_offline_*_part.sh``
and applies a few exact replacements. Every replacement must match exactly once
(or the stated number of times), otherwise no package is built. A regular
package therefore stays byte-identical, and a later change of the regular
payload cannot silently produce a half-patched offline payload.
"""

from __future__ import annotations

from pathlib import Path

PAYLOAD_DIR = Path(__file__).resolve().parent / "payload"
HOOK_PART = "dtu_offline_hook_part.sh"
SUPERVISOR_PART = "dtu_offline_supervisor_part.sh"


class OfflinePayloadError(ValueError):
    """The regular payload does not match what the offline mode was built for."""


# (description, old, new, expected count)
_HOOK_PATCHES = (
    (
        "offline functions",
        "make_gdb_script() {\n    RESUME_MODE=${RESUME_MODE:-0}\n",
        "%PART%\nmake_gdb_script() {\n    RESUME_MODE=${RESUME_MODE:-0}\n",
        1,
    ),
    (
        "start sequence",
        "    cat > \"$GDB_SCRIPT\" <<EOF\n"
        "set architecture arm\nset pagination off\nset confirm off\n"
        "set print thread-events off\nset auto-load safe-path /\n"
        "set libthread-db-search-path /lib\n"
        "handle SIGILL nostop noprint pass\n"
        "handle SIGFPE nostop noprint $SIGFPE_POLICY\n",
        "    START_TO_FIRST_C36E=$(offline_start_to_first_c36e)\n"
        "    cat > \"$GDB_SCRIPT\" <<EOF\n"
        "set architecture arm\nset pagination off\nset confirm off\n"
        "set print thread-events off\nset auto-load safe-path /\n"
        "set libthread-db-search-path /lib\n"
        "handle SIGILL nostop noprint pass\n"
        "handle SIGFPE nostop noprint $SIGFPE_POLICY\n",
        1,
    ),
    # The offline start uses more breakpoints, so fixed numbers do not fit.
    (
        "breakpoint numbers",
        "break *0x1cea0\nbreak *0x1c7cc\nbreak *0x1d2f8\nbreak *0x18d04\n",
        "break *0x1cea0\nset \\$bp_c357 = \\$bpnum\n"
        "break *0x1c7cc\nset \\$bp_c5a8 = \\$bpnum\n"
        "break *0x1d2f8\nbreak *0x18d04\n",
        1,
    ),
    (
        "C357 breakpoint",
        "    set \\$ota_event_handled = 1\n    disable 4\n",
        "    set \\$ota_event_handled = 1\n    disable \\$bp_c357\n",
        1,
    ),
    (
        "C5A8 breakpoint",
        "    set \\$ota_event_handled = 1\n    disable 5\n",
        "    set \\$ota_event_handled = 1\n    disable \\$bp_c5a8\n",
        1,
    ),
    (
        "reboot counter at debugger stops",
        "  shell echo event >> $STATUS.gdb-events\n",
        "  shell echo event >> $STATUS.gdb-events\n"
        "  set {unsigned int}0x9892c = 0\n",
        1,
    ),
)

_SUPERVISOR_PATCHES = (
    (
        "offline functions",
        "case \"$ACTION\" in\n    preflight) preflight_action ;;\n",
        "%PART%\ncase \"$ACTION\" in\n    offline-guard) offline_guard_action ;;\n"
        "    offline-finish) offline_finish_action ;;\n"
        "    preflight) preflight_action ;;\n",
        1,
    ),
    (
        "package mode",
        "    ISOLATE_MQTT=$(json_bool isolate_mqtt); "
        "case \"$ISOLATE_MQTT\" in true|false) ;; *) return 44 ;; esac\n",
        "    ISOLATE_MQTT=$(json_bool isolate_mqtt); "
        "case \"$ISOLATE_MQTT\" in true|false) ;; *) return 44 ;; esac\n"
        "    test \"$(json_bool offline_mode)\" = true || return 78\n",
        1,
    ),
    (
        "readiness code",
        "        service_idle_flags_ok \"$SERVICE_PID\" || return 144\n",
        "        offline_product_key_ok \"$SERVICE_PID\" || return 148\n"
        "        service_idle_flags_ok \"$SERVICE_PID\" || return 144\n",
        1,
    ),
    (
        "guard supervision",
        "refresh_progress() {\n",
        "refresh_progress() {\n    offline_guard_ensure\n",
        1,
    ),
    # Without mobile service there is no MQTT connection to verify.
    (
        "communication check",
        "    require_mqtt=${1:-true}\n",
        "    require_mqtt=${1:-false}\n",
        1,
    ),
    (
        "readiness text",
        "Local phnixIot4G state (run step 11, DTU state 4, board step 12 and idle UART send flag)",
        "Offline mode: local phnixIot4G state (run step 5, 7 or 11, ProductKey read, "
        "board step 12 and idle UART send flag)",
        1,
    ),
    (
        "refuse an online DTU",
        "    case \"$SERVICE_START_IDENTITY\" in *:) return 147 ;; esac\n",
        "    case \"$SERVICE_START_IDENTITY\" in *:) return 147 ;; esac\n"
        "    offline_never_connected \"$SERVICE_PID\" || return 149\n",
        1,
    ),
    (
        "start timeout",
        "        if test -f \"$ABORT\"; then\n            if test \"$ABORT_ALLOWED\" = true; then\n",
        "        offline_start_deadline\n"
        "        if test -f \"$ABORT\"; then\n            if test \"$ABORT_ALLOWED\" = true; then\n",
        1,
    ),
    # Every result that ends the run also ends the offline mode.
    (
        "end of run",
        "terminal_result() {\n",
        "terminal_result() {\n    offline_before_terminal \"$1\"\n",
        1,
    ),
    (
        "late success",
        "            if test -f \"$RUN_DIR/completion-guard\" && late_hook_completion_verified; then\n"
        "                finalize_late_hook_success\n",
        "            if offline_late_verified; then\n                offline_late_start\n",
        1,
    ),
    (
        "status field",
        "\"dtu_operation_restored\":%s}\\n' \\\n",
        "\"dtu_operation_restored\":%s,\"offline_restore\":\"%s\"}\\n' \\\n",
        1,
    ),
    (
        "status value",
        "\"$DTU_RESTART_ALLOWED\" \"$DTU_OPERATION_RESTORED\" > \"$tmp\"",
        "\"$DTU_RESTART_ALLOWED\" \"$DTU_OPERATION_RESTORED\" \"$OFFLINE_RESTORE\" > \"$tmp\"",
        1,
    ),
)


def _apply(payload: bytes, part_name: str, patches) -> bytes:
    text = payload.decode("utf-8")
    part = (PAYLOAD_DIR / part_name).read_text(encoding="utf-8").replace("\r\n", "\n")
    for description, old, new, expected in patches:
        count = text.count(old)
        if count != expected:
            raise OfflinePayloadError(
                f"offline payload: '{description}' expected {expected} match(es), found {count}"
            )
        text = text.replace(old, new.replace("%PART%", part))
    return text.encode("utf-8")


def offline_hook_bytes(payload: bytes) -> bytes:
    """Return the offline variant of the packaged V1.2 runtime hook."""
    return _apply(payload, HOOK_PART, _HOOK_PATCHES)


def offline_supervisor_bytes(payload: bytes) -> bytes:
    """Return the offline variant of the packaged V1.2 supervisor."""
    return _apply(payload, SUPERVISOR_PART, _SUPERVISOR_PATCHES)
