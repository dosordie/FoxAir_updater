"""User-facing completion evidence for one autonomous OTA run."""


MAINBOARD_TEXT = {
    "transfer-complete": "Übertragung vollständig, noch kein Erfolgsnachweis",
    "c36e3": "Update wird vom Mainboard verarbeitet",
    "c36e5": "Erfolg gemeldet (C36E 5), Zielversion noch offen",
    "c36e5-version": "Erfolg bestätigt",
    "c544": "Erfolg über die gemeldete Zielversion bestätigt",
}


OFFLINE_RESTORE_NOTE = (
    "Der LTE-Dienst ist noch im Offline-Modus, weil sein Neustart nicht bestätigt wurde. "
    "Bitte das LTE-Modem einmal neu starten."
)


def offline_restore_required(status):
    """Ended offline run whose final service restart was not confirmed."""
    return status.get("terminal") is True and status.get("offline_restore") == "required"


def three_states(status):
    """v0.5.5: mainboard, DTU operation and readiness are shown separately."""
    evidence = status.get("mainboard_evidence")
    if not isinstance(evidence, str) or evidence in ("", "none"):
        return None
    terminal = status.get("terminal") is True
    if status.get("result_type") == "discarded":
        mainboard = "Lauf ohne Erfolgsmeldung verworfen"
    else:
        mainboard = MAINBOARD_TEXT.get(evidence, evidence)
    if status.get("dtu_operation_restored") is True:
        dtu = "wiederhergestellt"
    elif status.get("dtu_restart_allowed") is True:
        dtu = "Neustart des LTE-Modems nötig und jetzt sicher"
    else:
        dtu = "noch nicht wiederhergestellt"
    ready = ("wird vor dem nächsten Update geprüft" if terminal
             else "gesperrt, solange dieser Lauf offen ist")
    return {"mainboard": mainboard, "dtu_operation": dtu, "readiness": ready}


def completion_display(status):
    states = three_states(status)
    if status.get("result_type") == "mainboard-success" and status.get("terminal") is True:
        return {
            "headline": "Mainboard-Update erfolgreich.",
            "note": "" if status.get("dtu_operation_restored") is True else
                    "Der LTE-Betrieb ist noch nicht wiederhergestellt. Bitte das LTE-Modem neu starten.",
            "mainboard": "Erfolg bestätigt",
            "version": "bestätigt",
            "cleanup": "bestätigt" if status.get("dtu_operation_restored") is True else "noch nicht bestätigt",
            "version_note": "",
            "states": states,
        }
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
        note = OFFLINE_RESTORE_NOTE if offline_restore_required(status) else ""
    elif status.get("terminal") is True and status.get("phase") == "communication-restored" and cleanup:
        headline = "Mainboard meldet Firmwareupdate erfolgreich."
        note = (OFFLINE_RESTORE_NOTE if offline_restore_required(status) else
                "LTE-Kommunikation wiederhergestellt; laufende Zielversion separat prüfen.")
    elif status.get("recovery") == "required" and status.get("phase") == "reboot-detected" and states:
        headline = "Mainboard meldet Firmwareupdate erfolgreich."
        note = ("Das LTE-Modem wurde neu gestartet. Bitte in den Experteneinstellungen "
                "„Lauf nachträglich abschließen“ wählen.")
    elif status.get("recovery") == "required" and status.get("dtu_restart_allowed") is True:
        headline = "Mainboard meldet Firmwareupdate erfolgreich."
        note = (
            "Ein Neustart des LTE-Modems ist jetzt sicher. Danach liest der Updater die Zielversion "
            "automatisch aus; anschließend „Lauf abschließen“ in den Experteneinstellungen."
        )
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
            "" if version or status.get("mainboard_evidence") in ("c36e5-version", "c544") else
            "Bitte die aktuell angezeigte Firmwareversion am Wärmepumpendisplay prüfen. "
            "Eine fehlende Versionsbestätigung bedeutet nicht automatisch, dass das Update fehlgeschlagen ist."
        ),
        "states": states,
    }


# Runs whose supervisor offers the manual completion actions. "manual" is a
# supported physical DTU (V1.0/V1.2); "qemu-experimental" is the isolated lab.
# Older runs report "unvalidated" and keep these actions disabled.
MANUAL_RECOVERY_SCOPES = frozenset({"manual", "qemu-experimental"})


def manual_recovery_scope(status):
    return status.get("completion_recovery_scope") in MANUAL_RECOVERY_SCOPES


def active_reboot_allowed(status):
    """UI precondition only. The selected DTU rechecks live evidence atomically.

    v0.5.5 runs report ``dtu_restart_allowed`` from a run-bound C36E 5 (or
    the C544 substitute): no 45-minute wait. Older runs keep their own gate.
    """
    if "dtu_restart_allowed" in status:
        return bool(
            manual_recovery_scope(status)
            and status.get("run_id") and status.get("terminal") is False
            and status.get("recovery") == "required"
            and status.get("phase") in ("recovery-required", "runner-lost")
            and status.get("dtu_restart_allowed") is True
            and status.get("c36e_conflict") is False
            and status.get("boot_id") and status.get("boot_id") == status.get("observed_boot_id")
        )
    return _legacy_active_reboot_allowed(status)


def _legacy_active_reboot_allowed(status):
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
    # v0.5.5 fallback: display input after a run-bound C36E 5, in any boot,
    # when the version could not be read from the DTU service RAM.
    if (status.get("mainboard_evidence") == "c36e5" and status.get("terminal") is False
            and status.get("c36e_conflict") is False and status.get("run_id")):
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


def offline_hint_text(connection):
    """Explain a DTU without cloud connection (dtu_ota.connectivity), or ''."""
    cause = {
        "no-network": "Es ist in keinem Mobilfunknetz eingebucht.",
        "no-cloud": "Es ist im Mobilfunknetz eingebucht, bekommt aber keine Verbindung zur Cloud "
                    "(zum Beispiel bei abgelaufener SIM-Karte).",
    }.get(connection)
    if cause is None:
        return ""
    return (
        "Das LTE-Modem ist offline. " + cause + " Das normale Firmwareupdate kann so nicht starten.\n\n"
        "• Wurde das LTE-Modem gerade erst eingeschaltet, bitte etwa 5 Minuten warten und die "
        "Vorprüfung wiederholen.\n"
        "• Sonst Antenne, Empfang und SIM-Karte prüfen.\n"
        "• Bleibt das LTE-Modem offline, ist das Update nur im Offline-Modus möglich (experimentell): "
        "unten rechts „Expertenansicht“ einschalten, dann „Erweitert“ → „Offline-Modus“."
    )


# v0.5.5 DTU readiness preflight (supervisor load_package codes 140-147, offline mode 148-149).
READINESS_FAILURES = {
    72: "Auf dem LTE-Modem läuft noch ein früheres Update (Debugger oder Hook aktiv). "
        "Bitte das LTE-Modem neu starten und das Update danach erneut starten.",
    140: "Auf dem LTE-Modem läuft noch ein Debugger eines früheren Updates. Bitte das LTE-Modem neu starten.",
    141: "Die Watchdogs des LTE-Modems sind noch angehalten. Bitte das LTE-Modem neu starten.",
    142: "Die Cloud-Verbindung des LTE-Modems ist noch gesperrt. Bitte das LTE-Modem neu starten.",
    143: "Ein Dateiserver eines früheren Updates läuft noch. Bitte das LTE-Modem neu starten.",
    144: "Der LTE-Dienst ist noch nicht bereit (Startphase, Cloud-Verbindung oder offener OTA-Zustand). "
         "Bitte einige Minuten warten oder das LTE-Modem neu starten.",
    145: "Die OTA-Verwaltungsdatei des LTE-Modems ist ungültig. Das Update wurde aus Sicherheitsgründen "
         "nicht gestartet; bitte ein Diagnosepaket senden.",
    146: "Auf dem LTE-Modem liegt ein unterbrochener Übertragungsstand, den der Dienst selbst fortsetzen "
         "könnte. Das Update wurde nicht gestartet; bitte ein Diagnosepaket senden.",
    147: "Der LTE-Dienst konnte nicht eindeutig identifiziert werden. Bitte erneut versuchen.",
    148: "Offline-Modus: Das LTE-Modem hat die Wärmepumpe noch nicht erkannt. Bitte prüfen, ob die "
         "Wärmepumpe eingeschaltet und das LTE-Modem richtig angeschlossen ist, und nach einigen "
         "Minuten erneut versuchen.",
    149: "Das LTE-Modem ist oder war seit seinem Start mit der Cloud verbunden. Der Offline-Modus ist nur "
         "für LTE-Modems ohne Verbindung gedacht. Bitte das normale Firmwareupdate verwenden. Ist die "
         "Verbindung erst kürzlich ausgefallen, das LTE-Modem neu starten und es danach erneut versuchen.",
}


def readiness_failure_text(detail):
    """Map 'validation failed with code N' to a user text, or ''."""
    import re
    match = re.search(r"\bcode (\d{2,3})\b", detail or "")
    return READINESS_FAILURES.get(int(match.group(1)), "") if match else ""
