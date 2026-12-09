"""User-facing completion evidence for one autonomous OTA run."""


def completion_display(status):
    reported = status.get("board_success_reported") is True
    boundary = status.get("board_success_confirmed") is True
    version = status.get("target_version_confirmed") is True
    cleanup = status.get("cleanup_confirmed") is True
    conflict = status.get("c36e_conflict") is True
    complete = status.get("terminal") is True and status.get("result_type") == "success"
    if not (reported or boundary or complete):
        return None

    if conflict:
        headline = "Mainboard-Erfolg gemeldet; spätere Statusmeldung widerspricht."
        note = "Erfolgshistorie erhalten. Abschluss und Neustart bleiben gesperrt; Diagnose prüfen."
    elif complete and cleanup:
        headline = "Firmwareupdate erfolgreich abgeschlossen."
        note = ""
    elif status.get("terminal") is True and status.get("phase") == "communication-restored" and cleanup:
        headline = "Mainboard meldet Firmwareupdate erfolgreich."
        note = "LTE-Kommunikation wiederhergestellt; laufende Zielversion separat prüfen."
    elif status.get("recovery") == "required":
        headline = "Mainboard meldet Firmwareupdate erfolgreich."
        note = (
            "Das LTE-Modem konnte den Abschluss nicht vollständig bestätigen. "
            "Eine Prüfung bzw. Wiederherstellung ist erforderlich. Bitte keinen Neustart erzwingen."
        )
    else:
        headline = "Mainboard meldet Firmwareupdate erfolgreich."
        note = "Der Abschluss auf dem LTE-Modem wird noch geprüft."
    return {
        "headline": headline,
        "note": note,
        "mainboard": "Erfolg gemeldet",
        "version": "bestätigt" if version else "noch nicht bestätigt",
        "cleanup": "bestätigt" if cleanup else "noch nicht bestätigt",
        "version_note": (
            "" if version else
            "Bitte die aktuell angezeigte Firmwareversion am Wärmepumpendisplay prüfen. "
            "Eine fehlende Versionsbestätigung bedeutet nicht automatisch, dass das Update fehlgeschlagen ist."
        ),
    }


# Runs whose supervisor offers the manual completion actions. "manual" is a
# supported physical DTU (V1.0/V1.2); "qemu-experimental" is the isolated lab.
# Older runs report "unvalidated" and keep these actions disabled.
MANUAL_RECOVERY_SCOPES = frozenset({"manual", "qemu-experimental"})


def manual_recovery_scope(status):
    return status.get("completion_recovery_scope") in MANUAL_RECOVERY_SCOPES


def active_reboot_allowed(status):
    """UI precondition only. The selected DTU rechecks live evidence atomically."""
    def integer(key):
        value = status.get(key)
        return value if type(value) is int and value >= 0 else None

    started, now = integer("started_uptime"), integer("observed_uptime")
    last = integer("last_gdb_uptime")
    length, offset = integer("length"), integer("offset")
    return bool(
        manual_recovery_scope(status)
        and status.get("run_id") and status.get("terminal") is False
        and status.get("recovery") == "required"
        and status.get("phase") == "recovery-required"
        and status.get("board_success_reported") is True
        and status.get("c36e_last_status") == 5
        and status.get("c36e_conflict") is False
        and status.get("board_ota_step") == 12
        and status.get("target_version_confirmed") is True
        and status.get("boot_id") and status.get("boot_id") == status.get("observed_boot_id")
        and length and offset is not None
        and status.get("c5a8_sent") is True
        and offset > 0 and length - offset < 168 and offset < length + 168
        and started is not None and started > 0 and now is not None
        and now - started >= 2700 and last is not None and now - last >= 60
    )


def completion_actions_allowed(status):
    """Conservative GUI gate; DTU still verifies current process and evidence."""
    length, offset = status.get("length"), status.get("offset")
    return bool(
        status.get("run_id") and status.get("terminal") is False
        and status.get("recovery") == "required"
        and status.get("phase") == "recovery-required"
        and status.get("board_success_reported") is True
        and status.get("c36e_last_status") == 5
        and status.get("c36e_conflict") is False
        and status.get("board_ota_step") == 12
        and status.get("c5a8_sent") is True
        and type(length) is int and type(offset) is int
        and length > 0 and offset > 0
        and length - offset < 168 and offset < length + 168
        and status.get("boot_id")
        and status.get("boot_id") == status.get("observed_boot_id")
    )



def display_confirmation_allowed(status):
    """Allow evidence collection separately; never use this for restart."""
    if completion_actions_allowed(status):
        return True
    if (status.get("display_evidence_only_supported") is not True
            or status.get("completion_recovery_scope") != "qemu-experimental"
            or status.get("board_ota_step") != 6
            or status.get("transfer_started") is not True
            or status.get("original_service_authoritative") is not True):
        return False
    # Reuse the non-step UI predicates without relaxing the recovery gate.
    if not completion_actions_allowed({**status, "board_ota_step": 12}):
        return False
    now = status.get("observed_uptime")
    if type(now) is not int:
        return False
    for key in ("last_transfer_uptime", "last_ota_uptime", "last_gdb_uptime"):
        value = status.get(key)
        if type(value) is not int or value <= 0 or now - value < 60:
            return False
    return True
