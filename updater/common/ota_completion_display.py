"""User-facing completion evidence for one autonomous OTA run."""


def completion_display(status):
    reported = status.get("board_success_reported") is True
    boundary = status.get("board_success_confirmed") is True
    version = status.get("target_version_confirmed") is True
    cleanup = status.get("cleanup_confirmed") is True
    complete = status.get("terminal") is True and status.get("result_type") == "success"
    if not (reported or boundary or complete):
        return None

    if complete and cleanup:
        headline = "Firmwareupdate erfolgreich abgeschlossen."
        note = ""
    elif status.get("recovery") == "required":
        headline = "Mainboard meldet Firmwareupdate erfolgreich."
        note = (
            "Der Abschluss auf dem LTE-Modem konnte noch nicht bestätigt werden. "
            "Wiederherstellung der Kommunikation erforderlich."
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
            "Die laufende Zielversion muss über eine Versionsabfrage oder am Display bestätigt werden."
        ),
    }
