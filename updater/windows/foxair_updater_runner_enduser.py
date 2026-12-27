from __future__ import annotations

import re
import sys
import time
import traceback
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QLabel

import foxair_updater_gui as base
import foxair_updater_runner_user_gui as user_gui
from updater.common.ota_completion_display import readiness_failure_text


class MainWindow(user_gui.MainWindow):
    """Final end-user presentation for the autonomous DTU runner.

    This layer deliberately does not change runner decisions.  It restores the
    proven Windows presentation features from the previous controller GUI:
    automatic controller/LTE logs beside the firmware, dual progress sources,
    source fallback and a more detailed visible phase history.
    """

    PROGRESS_UI_MIN_INTERVAL = 0.20
    QUIET_RUNNER_OPS = {
        "runner-prepare",
        "runner-start",
        "runner-status",
        "runner-current",
        "runner-locate",
        "runner-abort",
        "runner-ack",
        "runner-cleanup",
        "runner-discard-prepared",
    }

    def __init__(self):
        self._runner_log_run_id: str | None = None
        self._runner_progress_value: float | None = None
        self._runner_progress_offset: int | None = None
        self._runner_progress_length: int | None = None
        self._runner_transfer_visible = False
        # The final end-user layer is the sole owner of transfer progress
        # widgets. Lower runner layers may still update the phase headline.
        self._owns_transfer_progress = True
        self._display_progress_high_watermark = 0.0
        self._last_progress_render_at = 0.0
        self._progress_render_pending = False
        self._runner_result_type = ""
        self._runner_recovery_state = ""
        self._passive_runner_poll = False
        self._runner_started_epoch: int | None = None
        self._runner_terminal_epoch: int | None = None
        self._recovery_deadline_at = 0
        self._recovery_wait_active = False
        self._manual_status_direct_attempt = False
        self._manual_status_reconnect_pending = False
        self._located_status_run_id = None
        super().__init__()
        # The DTU itself refreshes OTA_INFO every two seconds. Poll at the same
        # cadence so the Windows fallback display does not lag several seconds
        # behind the autonomous runner state.
        self._runner_timer.setInterval(2000)
        self._recovery_countdown_timer = QTimer(self)
        self._recovery_countdown_timer.setInterval(1000)
        self._recovery_countdown_timer.timeout.connect(self._update_recovery_countdown)
        self.setWindowTitle(f"FoxAir Updater {base.APP_VERSION}")
        self.dry.setText("Vorprüfung")
        self.update_btn.setText("Firmwareupdate starten")
        self._log(f"[FoxAir Updater] Version {base.APP_VERSION} – autonomer DTU-Runner")

    # ------------------------------------------------------------------
    # Firmware page polish
    # ------------------------------------------------------------------
    def _update(self):
        widget = super()._update()
        layout = widget.layout()
        self.ota_reattach_btn.setText("Status prüfen")
        self.ota_reattach_btn.setToolTip(
            "Liest den gespeicherten Update-Status vom LTE-Modem. Falls die ADB-Verbindung "
            "unterbrochen wurde, wird sie dabei neu aufgebaut."
        )
        # The status action is secondary to the actual update controls. Keep it
        # at the bottom of the firmware page instead of between progress and
        # prepare/start controls.
        layout.removeWidget(self.ota_reattach_btn)
        layout.insertWidget(max(0, layout.count() - 1), self.ota_reattach_btn)

        self.recovery_wait_label = QLabel("")
        self.recovery_wait_label.setWordWrap(True)
        self.recovery_wait_label.setStyleSheet(
            "QLabel{background:#fff8e1;border:1px solid #e0c36a;padding:7px;}"
        )
        self.recovery_wait_label.hide()
        if hasattr(self, "progress_sources"):
            layout.insertWidget(layout.indexOf(self.progress_sources) + 1, self.recovery_wait_label)
        else:
            layout.insertWidget(layout.indexOf(self.progress) + 1, self.recovery_wait_label)
        return widget

    def _runner_status_run(self):
        # Both visible status buttons use the same read-only discovery path.
        self._reattach_ota()

    def _reattach_ota(self):
        """Find the existing run, then use the proven explicit status path."""
        if self._defer_completion_click(self._reattach_ota) or self.busy:
            return
        if not self._require_adb():
            return
        self._manual_status_direct_attempt = True
        self._manual_status_reconnect_pending = False
        self._run_runner("runner-locate", "current-id")

    def _apply_located_run(self, result) -> bool:
        if not isinstance(result, dict) or result.get("ok") is not True:
            return False
        run_id = result.get("run_id")
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,96}", run_id) or run_id in {".", ".."}:
            return False
        self._runner_autostart_after_prepare = False
        self._runner_prepared_manifest = None
        self._located_status_run_id = run_id
        self._log(f"[DTU Runner] Gespeicherter Lauf gefunden: {run_id} – Status wird gelesen.")
        self._run_runner("runner-status", "status", "--run-id", run_id)
        return True

    def _adopt_located_status(self, code, output) -> bool:
        """Apply a manually requested status directly, with visible diagnostics."""
        expected = self._located_status_run_id
        self._located_status_run_id = None
        status = self._runner_json(output)
        user_gui.runner.legacy.MainWindow._done(self, "handled-result", code, output)
        if (code != 0 or not isinstance(status, dict)
                or status.get("schema") != "foxair-dtu-ota-run-v1"
                or status.get("run_id") != expected
                or status.get("state") not in {"running", "prepared", "failed", "completed", "aborted"}
                or type(status.get("terminal")) is not bool):
            self._log("[DTU Runner] Gelesener Status konnte nicht sicher übernommen werden: " + str(output))
            user_gui.QMessageBox.warning(self, "Update-Status nicht verfügbar",
                "Der gespeicherte Update-Status konnte nicht sicher zugeordnet werden. "
                "Ein laufendes Update wird dadurch nicht unterbrochen.")
            return False
        # Same lifecycle setup as the preflight adoption, but based on the
        # validated status itself. No prepare or start is sent.
        self._runner_run_id = expected
        self._runner_active = status["state"] == "running" and not status["terminal"]
        self._runner_terminal = status["terminal"]
        self._runner_abort_allowed = False
        self._runner_acknowledged = False
        if self._runner_active:
            self._flow_title = "Laufendes Firmwareupdate erkannt"
            self._set_step("runner-reattach", "info", "Gespeicherter Update-Status wurde gelesen.")
            self._runner_timer.start()
        self._log(f"[DTU Runner] Status gelesen: {status.get('phase')} / {status.get('state')}")
        try:
            self._render_runner_status(status)
        except Exception:
            self._log("[Fehler] Statusanzeige konnte nicht aktualisiert werden:\\n" + traceback.format_exc())
            user_gui.QMessageBox.warning(self, "Update-Status gelesen",
                "Der Status wurde vom LTE-Modem gelesen, konnte aber nicht vollständig angezeigt werden. "
                "Bitte das Protokoll sichern.")
            self._buttons()
            return False
        self._log("[DTU Runner] Status in Anzeige übernommen.")
        return True

    @staticmethod
    def _runner_current_transport_error(status: dict | None, output: str) -> bool:
        error = ""
        if isinstance(status, dict):
            error = str(status.get("error") or "")
        if not error:
            error = str(output or "")
        lower = error.lower().strip()
        if not lower.startswith("adb "):
            return False
        return any(
            marker in lower
            for marker in (
                "no devices/emulators found",
                "device offline",
                "device not found",
                "cannot connect",
                "failed to connect",
                "connection refused",
            )
        )

    def _poll_runner_status(self):
        if self.busy or not self._runner_active or not self._runner_run_id:
            return
        # Automatic polling must not make the visible manual status button flash
        # disabled/enabled every few seconds. The command still uses the normal
        # runner path; only the presentation of this button stays stable.
        self._passive_runner_poll = True
        self._run_runner("runner-status", "status", "--run-id", self._runner_run_id)

    def _buttons(self):
        super()._buttons()
        if not hasattr(self, "ota_reattach_btn"):
            return

        if self._passive_runner_poll and self._adb_ready():
            self.ota_reattach_btn.setEnabled(True)

        if not hasattr(self, "runner_cleanup_btn"):
            return
        retain_diagnostics = (
            self._runner_recovery_state == "required"
            or self._runner_result_type in {"recovery-required", "reboot-detected"}
        )
        if retain_diagnostics:
            self.runner_cleanup_btn.setText("Diagnosedaten werden beibehalten")
            self.runner_cleanup_btn.setToolTip(
                "Dieses Ergebnis benötigt eine manuelle Prüfung. Die Diagnosedaten werden deshalb "
                "absichtlich nicht automatisch gelöscht. Die Ergebnisbestätigung bestätigt nur, "
                "dass der Hinweis gesehen wurde."
            )
            self.runner_cleanup_btn.setEnabled(False)
        else:
            self.runner_cleanup_btn.setText("Gespeicherte Updatedaten löschen")
            self.runner_cleanup_btn.setToolTip(
                "Löscht erst nach der Ergebnisbestätigung die gespeicherten Daten dieses "
                "Firmwareupdates vom LTE-Modem."
            )

    # ------------------------------------------------------------------
    # Runner elapsed time
    # ------------------------------------------------------------------
    def _reset_flow(self, title: str, *, transfer_expected: bool = False):
        self._runner_started_epoch = None
        self._runner_terminal_epoch = None
        self._recovery_deadline_at = 0
        self._recovery_wait_active = False
        if hasattr(self, "_recovery_countdown_timer"):
            self._recovery_countdown_timer.stop()
        if hasattr(self, "recovery_wait_label"):
            self.recovery_wait_label.hide()
        return super()._reset_flow(title, transfer_expected=transfer_expected)

    def _update_ota_elapsed(self) -> None:
        if self._runner_started_epoch is None:
            super()._update_ota_elapsed()
            return
        if not hasattr(self, "ota_elapsed_label"):
            return
        end_epoch = self._runner_terminal_epoch
        if end_epoch is None:
            end_epoch = int(time.time())
        elapsed = max(0, int(end_epoch - self._runner_started_epoch))
        minutes, seconds = divmod(elapsed, 60)
        self.ota_elapsed_label.setText(f"Verstrichen: {minutes:02d}:{seconds:02d}")

    def _update_recovery_countdown(self) -> None:
        if not self._recovery_wait_active or self._recovery_deadline_at <= 0:
            if hasattr(self, "recovery_wait_label"):
                self.recovery_wait_label.hide()
            return

        remaining = max(0, self._recovery_deadline_at - int(time.time()))
        minutes, seconds = divmod(remaining, 60)
        if remaining > 0:
            text = (
                f"Wiederaufnahme: Sicherheits-Timeout in {minutes:02d}:{seconds:02d}. "
                "Das Mainboard kann sich nach einer Unterbrechung erst nach rund 15 Minuten wieder melden."
            )
        else:
            text = "Wiederaufnahme: Sicherheits-Timeout erreicht – der Abschlussstatus wird geprüft."
        if hasattr(self, "recovery_wait_label"):
            self.recovery_wait_label.setText(text)
            self.recovery_wait_label.show()

    def _sync_recovery_countdown(self, status: dict) -> None:
        phase = str(status.get("phase") or "")
        deadline = status.get("recovery_deadline_at")
        active = phase == "recovery-wait-mainboard" and isinstance(deadline, int) and deadline > 0

        self._recovery_wait_active = active
        self._recovery_deadline_at = deadline if active else 0
        if active:
            self._update_recovery_countdown()
            if not self._recovery_countdown_timer.isActive():
                self._recovery_countdown_timer.start()
        else:
            self._recovery_countdown_timer.stop()
            if hasattr(self, "recovery_wait_label"):
                self.recovery_wait_label.hide()

    def _sync_runner_elapsed(self, status: dict) -> None:
        state = str(status.get("state") or "")
        terminal = status.get("terminal") is True
        started_at = status.get("started_at")
        if not isinstance(started_at, int) or started_at <= 0:
            return
        if state != "running" and not terminal:
            return

        self._runner_started_epoch = started_at
        if terminal:
            updated_at = status.get("updated_at")
            self._runner_terminal_epoch = (
                updated_at if isinstance(updated_at, int) and updated_at >= started_at else int(time.time())
            )
            self._ota_elapsed_timer.stop()
        else:
            self._runner_terminal_epoch = None
            if not self._ota_elapsed_timer.isActive():
                self._ota_elapsed_timer.start()
        self._update_ota_elapsed()

    # ------------------------------------------------------------------
    # Automatic update logs
    # ------------------------------------------------------------------
    def _write_automatic_log_only(self, text: str) -> None:
        """Write a timestamped line only to the automatic controller log."""
        automatic_log = getattr(self, "_automatic_log", None)
        if automatic_log is None:
            return
        try:
            stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
            automatic_log.write(f"[{stamp}] {text}\n")
            automatic_log.flush()
        except OSError as error:
            self._automatic_log = None
            super()._log(
                f"[Warnung] Automatisches Controller-Log konnte nicht weitergeschrieben werden: {error}"
            )

    def _log(self, text):
        """Keep the on-screen protocol unchanged, but timestamp every automatic log line."""
        automatic_log = getattr(self, "_automatic_log", None)
        if automatic_log is None:
            super()._log(text)
            return

        # The inherited implementation also writes to _automatic_log. Temporarily
        # hide that stream so the GUI protocol is still handled normally without
        # duplicating the file entry, then write the timestamped file line here.
        self._automatic_log = None
        try:
            super()._log(text)
        finally:
            self._automatic_log = automatic_log

        try:
            lines = str(text).splitlines() or [""]
            for line in lines:
                stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                automatic_log.write(f"[{stamp}] {line}\n")
            automatic_log.flush()
        except OSError as error:
            self._automatic_log = None
            super()._log(
                f"[Warnung] Automatisches Controller-Log konnte nicht weitergeschrieben werden: {error}"
            )

    def _run_runner(self, op: str, *args: str) -> None:
        # Use exactly the established automatic logging implementation from the
        # previous GUI.  It creates:
        #   <firmware-dir>/Logs/FoxAir_Update_<timestamp>.log
        #   <firmware-dir>/Logs/FoxAir_Update_<timestamp>_LTE.log
        # and falls back to the firmware directory only if Logs cannot be used.
        if op == "runner-prepare":
            manifest = None
            try:
                index = args.index("--manifest")
                candidate = Path(args[index + 1])
                if candidate.is_file():
                    manifest = candidate
            except (ValueError, IndexError, TypeError):
                pass
            if manifest is not None:
                self._start_automatic_logs(manifest)
                self._runner_log_run_id = None
                self._runner_progress_value = None
                self._runner_progress_offset = None
                self._runner_progress_length = None
                self._runner_transfer_visible = False
                self._display_progress_high_watermark = 0.0
                self._last_progress_render_at = 0.0
                self._progress_render_pending = False
                self._runner_started_epoch = None
                self._runner_terminal_epoch = None
                # The version is already shown once in the visible protocol at
                # application start. Put it into the newly opened automatic log
                # directly so the GUI does not show the same header twice.
                self._write_automatic_log_only(
                    f"[FoxAir Updater] Version {base.APP_VERSION} – autonomer DTU-Runner"
                )
                self._log(f"[Update-Log] Firmware-Verzeichnis: {manifest.parent}")

        # Runner commands return machine-readable JSON. Keep the complete stdout
        # for _done() and the automatic file log, but do not stream the pretty-
        # printed JSON line by line through the Qt GUI thread.
        if op in self.QUIET_RUNNER_OPS:
            command = self._runner_command(*args)
            if command:
                self._run(
                    op,
                    command,
                    str(base.backend_dir()),
                    emit_lines=False,
                    log_command=not (
                        op == "runner-status" and self._passive_runner_poll
                    ),
                )
            return

        super()._run_runner(op, *args)

    def _log_runner_id_once(self, run_id: str) -> None:
        if not run_id or run_id == self._runner_log_run_id:
            return
        self._runner_log_run_id = run_id
        # A newly attached run must start its own monotonic display history.
        # Otherwise a previous run's high-water mark could pin the bar too high.
        self._display_progress_high_watermark = 0.0
        self._last_progress_render_at = 0.0
        self._progress_render_pending = False
        self._log(f"[DTU Runner] Lauf-ID: {run_id}")

    # ------------------------------------------------------------------
    # User-facing phases / flow history
    # ------------------------------------------------------------------
    @staticmethod
    def _phase_text(phase: str) -> str:
        friendly = {
            "attaching": "Update-Überwachung wird mit dem LTE-Dienst verbunden",
            "hook-ended-before-authority": (
                "Update-Überwachung vor Beginn beendet – Originalzustand wiederhergestellt"
            ),
            "original-service-active-unmonitored": (
                "Firmwareupdate läuft auf dem LTE-Modem weiter – lokale Überwachung ist beendet"
            ),
            "post-restart-preflight": "LTE-Dienst wird nach dem Neustart erneut geprüft",
            "recovery-service-restart": "Update-Dienst ist ausgefallen und wird automatisch neu gestartet",
            "offline-service-restart": "Offline-Modus wird beendet – LTE-Dienst wird neu gestartet",
            "recovery-hook-attach": "Update-Überwachung wird wieder mit dem LTE-Dienst verbunden",
            "recovery-wait-mainboard": "Warte auf das Mainboard – Wiederaufnahme kann rund 15 Minuten dauern",
            "recovery-resumed": "Firmwareübertragung wurde automatisch fortgesetzt",
            "local-http": "Firmwaredatei wird für das LTE-Modem bereitgestellt",
            "invalid-success-boundary": "Abschluss des Firmwareupdates konnte noch nicht sicher bestätigt werden",
            "invalid-failure-boundary": "Fehlerstatus des Firmwareupdates konnte noch nicht sicher bestätigt werden",
        }
        return friendly.get(phase, user_gui.MainWindow._phase_text(phase))

    @staticmethod
    def _friendly_detail(status: dict) -> str:
        phase = str(status.get("phase") or "")
        reason = str(status.get("reason") or "")
        detail = str(status.get("detail") or "").strip()

        if phase == "recovery-service-restart" and reason == "transfer_stalled":
            return (
                "Seit 20 Minuten wurde kein bestätigter Fortschritt der Firmwareübertragung erkannt. "
                "Der LTE-Kommunikationsdienst wird kontrolliert neu gestartet und anschließend über "
                "den vorhandenen PHNIX-Wiederaufnahmezustand fortgesetzt."
            )

        if reason == "service_not_ready_before_hook":
            return (
                "Der LTE-Dienst wurde nicht rechtzeitig bereit. Häufigste Ursache ist eine fehlende "
                "Mobilfunk- oder Cloud-Verbindung des LTE-Modems. Am Mainboard wurde nichts verändert."
            )

        if reason == "offline_start_timeout":
            return (
                "Das Firmwareupdate konnte nicht rechtzeitig an den LTE-Dienst übergeben werden und wurde "
                "beendet. Es wurden keine Firmwaredaten an das Mainboard übertragen."
            )

        if reason == "offline_mode_dtu_online":
            return readiness_failure_text("code 149")

        phase_text = {
            "dry-run-complete": (
                "Die Vorprüfung ist abgeschlossen. Das Firmwareupdate ist vorbereitet, aber noch nicht gestartet."
            ),
            "local-preparation": "Das LTE-Modem bereitet das Firmwareupdate vor.",
            "service-restart": "Der LTE-Kommunikationsdienst wird für die Update-Überwachung neu gestartet.",
            "service-restart-wait": (
                "Der LTE-Kommunikationsdienst wird kontrolliert neu gestartet. "
                "Es wird auf genau eine neue, stabile Dienstinstanz gewartet."
            ),
            "service-restart-verified": (
                "Der LTE-Kommunikationsdienst wurde erfolgreich neu gestartet und eindeutig geprüft."
            ),
            "service-ready-wait": (
                "Der LTE-Kommunikationsdienst läuft. Vor dem Firmwareupdate wird noch gewartet, "
                "bis seine interne Kommunikation vollständig bereit und inaktiv ist."
            ),
            "service-ready": (
                "Der LTE-Kommunikationsdienst ist vollständig bereit. Das Firmwareupdate kann fortgesetzt werden."
            ),
            "offline-service-restart": (
                "Zum Beenden des Offline-Modus wird der LTE-Kommunikationsdienst noch einmal neu gestartet."
            ),
            "post-restart-preflight": (
                "Nach dem Neustart des LTE-Dienstes werden die Update-Voraussetzungen erneut geprüft."
            ),
            "failure-report": (
                "Das Mainboard hat einen Fehler gemeldet. Der sichere Abschlusszustand wird noch geprüft."
            ),
            "precondition-rejected": (
                "Die Voraussetzungen für den Start des Firmwareupdates wurden nicht erfüllt."
            ),
            "parser-rejected": (
                "Die Update-Anfrage konnte nicht sicher an den LTE-Dienst übergeben werden."
            ),
            "c36e-rejected": (
                "Das Mainboard hat die Update-Anfrage abgelehnt."
            ),
            "debugger-ended-before-terminal": (
                "Die lokale Update-Überwachung wurde beendet, bevor ein sicherer Endzustand erreicht war."
            ),
            "debugger-unexpected-stop": (
                "Die lokale Update-Überwachung wurde unerwartet unterbrochen."
            ),
            "runner-lost": (
                "Der autonome Update-Runner auf dem LTE-Modem ist nicht mehr aktiv. "
                "Der gespeicherte Updatezustand bleibt für die Diagnose erhalten."
            ),
            "recovery-required": (
                "Die automatische Wiederaufnahme konnte nicht sicher abgeschlossen werden. "
                "Eine manuelle Prüfung ist erforderlich."
            ),
            "same-version-restore": (
                "Nach der Prüfung auf gleiche Firmware wird der ursprüngliche Zustand wiederhergestellt."
            ),
            "backup": (
                "Die für einen sicheren Update-Start benötigten LTE-Statusdaten konnten nicht gesichert werden."
            ),
            "recovery-service-restart": (
                "Der Update-Dienst wurde während der laufenden Übertragung beendet und wird automatisch neu gestartet."
            ),
            "recovery-hook-attach": (
                "Der Update-Dienst läuft wieder. Die lokale Update-Überwachung wird erneut verbunden."
            ),
            "recovery-wait-mainboard": (
                "Der Update-Dienst läuft wieder. Nach einer unterbrochenen Übertragung kann das Mainboard "
                "erst nach rund 15 Minuten die Wiederaufnahme anfordern. Das ist normal; der Runner wartet "
                "vorsichtshalber bis zu 20 Minuten auf die Fortsetzung."
            ),
            "recovery-resumed": (
                "Das Mainboard hat die bestehende Firmwareübertragung fortgesetzt."
            ),
            "same-version": "Die gleiche Firmware ist bereits installiert. Es wurden keine Firmwaredaten übertragen.",
            "original-service-active-unmonitored": (
                "Das Firmwareupdate läuft auf dem LTE-Modem weiter. Windows kann den aktuellen Stand "
                "momentan nicht vollständig überwachen."
            ),
            "hook-ended-before-authority": (
                "Das Firmwareupdate wurde vor Beginn der Übertragung beendet und der Originalzustand wiederhergestellt."
            ),
            "reboot-detected": (
                "Das LTE-Modem wurde während des Firmwareupdates neu gestartet. Eine manuelle Prüfung ist erforderlich."
            ),
        }.get(phase)
        if phase_text:
            return phase_text

        reason_text = {
            "package_validation_failed": "Die Vorprüfung der Update-Datei oder des LTE-Modems ist fehlgeschlagen.",
            "hook_monitor_lost": "Die lokale Update-Überwachung wurde unterbrochen. Bitte den gespeicherten Status prüfen.",
            "active_run_exists": "Auf dem LTE-Modem ist bereits ein Firmwareupdate aktiv.",
        }.get(reason)
        if reason_text:
            return reason_text

        technical_markers = (
            "gdb", "c350", "c357", "c5a8", "c36e", "hook", "runner", "ota_info",
            "abort_allowed", "original_service", "point-of-no-return", "/data/", "step 12",
        )
        if detail and not any(marker in detail.lower() for marker in technical_markers):
            return detail
        if detail:
            return "Technische Details stehen im Protokoll."
        return ""

    def _update_flow_from_runner(self, status: dict) -> None:
        phase = str(status.get("phase") or "")
        terminal = status.get("terminal") is True
        result_type = str(status.get("result_type") or "")
        transfer_started = status.get("transfer_started") is True
        authoritative = status.get("original_service_authoritative") is True
        recovery = str(status.get("recovery") or "")
        recovery_attempts = int(status.get("recovery_attempts") or 0)

        # Transient warning rows describe the currently active preparation
        # step.  If a later step is already visible, turn the earlier row green
        # even when the short intermediate "completed" phase was missed by the
        # GUI polling interval.
        if phase not in {"hook-starting", "attaching"}:
            current = self._flow_steps.get("runner-monitor")
            if current and current[0] == "warn":
                self._set_step(
                    "runner-monitor", "ok",
                    "Update-Überwachung auf dem LTE-Modem wurde gestartet.",
                )

        yield_completed = (
            phase not in {
                "",
                "hook-started",
                "hook-starting",
                "attaching",
                "waiting-for-yield-loop",
            }
            or status.get("c350_sent") is True
            or status.get("c357_sent") is True
            or status.get("c5a8_sent") is True
            or transfer_started
        )
        if yield_completed:
            current = self._flow_steps.get("runner-yield")
            if current and current[0] == "warn":
                self._set_step(
                    "runner-yield", "ok",
                    "Sicherer Start des Firmwareupdates wurde erreicht.",
                )
            current = self._flow_steps.get("runner-parser")
            if current and current[0] == "warn" and status.get("c350_sent") is True:
                self._set_step(
                    "runner-parser", "ok",
                    "Firmwareupdate wurde an das Mainboard übergeben.",
                )

        if recovery_attempts > 0:
            if recovery == "completed":
                self._set_step(
                    "runner-recovery-resume", "ok",
                    "Firmwareübertragung wurde nach einem Dienstausfall automatisch fortgesetzt.",
                )
            elif recovery == "attempting":
                self._set_step(
                    "runner-recovery-resume", "warn",
                    "Automatische Wiederaufnahme der laufenden Firmwareübertragung ist aktiv.",
                )

        # Replace the technical protocol labels created by the lower runner
        # layer with end-user wording. Reusing the same flow keys updates the
        # existing rows instead of adding duplicate C350/C357/C5A8 entries.
        if status.get("c350_sent") is True:
            self._set_step(
                "runner-c350", "ok",
                "Update-Anfrage wurde an das Mainboard gesendet.",
            )
        if status.get("c357_sent") is True:
            self._set_step(
                "runner-c357", "ok",
                "Firmwareübertragung wurde vorbereitet.",
            )
        if status.get("c5a8_sent") is True or transfer_started:
            self._set_step(
                "runner-c5a8", "warn",
                "Firmwareübertragung hat begonnen – ein sicherer Abbruch ist jetzt nicht mehr möglich.",
            )
        if authoritative:
            self._set_step(
                "runner-authority", "info",
                "Das LTE-Modem führt das Firmwareupdate jetzt selbstständig weiter.",
            )

        phase_steps = {
            "dry-run-complete": (
                "runner-preflight-user", "ok",
                "Update-Datei, Speicherplatz und LTE-Modem wurden erfolgreich geprüft.",
            ),
            "local-preparation": (
                "runner-local-preparation", "ok",
                "Firmwareupdate wurde auf dem LTE-Modem vorbereitet.",
            ),
            "service-restart": (
                "runner-service-restart", "warn",
                "LTE-Kommunikationsdienst wird für die Update-Überwachung neu gestartet.",
            ),
            "recovery-service-restart": (
                "runner-recovery-resume", "warn",
                "Update-Dienst ist ausgefallen und wird automatisch neu gestartet.",
            ),
            "recovery-hook-attach": (
                "runner-recovery-resume", "warn",
                "Update-Dienst läuft wieder; Update-Überwachung wird neu verbunden.",
            ),
            "recovery-wait-mainboard": (
                "runner-recovery-resume", "warn",
                "Warte auf die erneute Antwort des Mainboards und die Fortsetzung der Übertragung.",
            ),
            "recovery-resumed": (
                "runner-recovery-resume", "ok",
                "Firmwareübertragung wurde nach dem Dienstausfall automatisch fortgesetzt.",
            ),
            "staging": (
                "runner-staging", "ok",
                "Firmwaredatei wird für das Update geprüft.",
            ),
            "hook-started": (
                "runner-monitor", "ok",
                "Update-Überwachung auf dem LTE-Modem wurde gestartet.",
            ),
            "hook-starting": (
                "runner-monitor", "warn",
                "Update-Überwachung auf dem LTE-Modem wird gestartet.",
            ),
            "attaching": (
                "runner-monitor", "warn",
                "Update-Überwachung verbindet sich mit dem LTE-Dienst.",
            ),
            "waiting-for-yield-loop": (
                "runner-yield", "warn",
                "Sicherer Start des Firmwareupdates wird abgewartet.",
            ),
            "parser-injection": (
                "runner-parser", "warn",
                "Firmwareupdate wird an das Mainboard übergeben.",
            ),
            "accepted": (
                "runner-accepted-user", "ok",
                "Mainboard hat das Firmwareupdate angenommen.",
            ),
            "success-report": (
                "runner-success-report", "ok",
                "Firmware vollständig übertragen – das Mainboard prüft und übernimmt das Update.",
            ),
            "same-version": (
                "runner-same-user", "ok",
                "Gleiche Firmware erkannt; es wurden keine Firmwaredaten übertragen.",
            ),
            "hook-ended-before-authority": (
                "runner-recovery-user", "warn",
                "Update wurde vor Beginn der Übertragung beendet; Originalzustand wurde wiederhergestellt.",
            ),
        }
        item = phase_steps.get(phase)
        if item:
            self._set_step(*item)

        if terminal:
            if result_type == "success":
                self._set_step(
                    "runner-terminal-user", "ok",
                    "Firmwareupdate wurde erfolgreich abgeschlossen.",
                )
            elif result_type == "same-version":
                self._set_step(
                    "runner-terminal-user", "ok",
                    "Gleiche Firmware sicher erkannt; kein Firmwareupdate erforderlich.",
                )
            elif result_type == "recovery-completed":
                if phase == "communication-restored":
                    self._set_step("runner-recovery-user", "ok", "LTE-Kommunikation nach dem Mainboard-Update wiederhergestellt.")
                    self._set_step("runner-terminal-user", "ok", "Mainboard-Erfolg und LTE-Abschluss getrennt bestätigt; Versionsnachweis siehe Status.")
                    return
                # A confirmed restore is a successful terminal safety outcome.
                # Upgrade the earlier transient recovery warning to green as
                # well as the terminal row.
                self._set_step(
                    "runner-recovery-user", "ok",
                    "Update wurde vor Beginn der Übertragung beendet; Originalzustand wurde wiederhergestellt.",
                )
                self._set_step(
                    "runner-terminal-user", "ok",
                    "Originalzustand wurde erfolgreich wiederhergestellt.",
                )
            elif result_type == "aborted-before-transfer":
                self._set_step(
                    "runner-terminal-user", "ok",
                    "Firmwareupdate wurde sicher vor Beginn der Übertragung abgebrochen.",
                )
            elif result_type in {"recovery-required", "reboot-detected"}:
                self._set_step(
                    "runner-terminal-user", "error",
                    "Manuelle Prüfung erforderlich; Diagnosedaten bleiben auf dem LTE-Modem erhalten.",
                )

    def _finalize_success_flow(self) -> None:
        """Turn transient warning/info steps into completed green success steps."""
        replacements = {
            "runner-monitor": "Update-Überwachung auf dem LTE-Modem wurde gestartet.",
            "runner-yield": "Sicherer Start des Firmwareupdates wurde erreicht.",
            "runner-parser": "Firmwareupdate wurde an das Mainboard übergeben.",
            "runner-service-restart": "LTE-Kommunikationsdienst wurde kontrolliert neu gestartet.",
            "runner-recovery-resume": "Automatische Wiederaufnahme der Firmwareübertragung war erfolgreich.",
            "runner-c350": "Update-Anfrage wurde an das Mainboard gesendet.",
            "runner-c357": "Firmwareübertragung wurde vorbereitet.",
            "runner-c5a8": "Firmware wurde vollständig an das Mainboard übertragen.",
            "runner-authority": "Das LTE-Modem hat den weiteren Updateablauf übernommen.",
            "runner-success-report": "Mainboard hat das Update erfolgreich übernommen.",
            "runner-terminal": "Firmwareupdate erfolgreich abgeschlossen.",
            "runner-terminal-user": "Firmwareupdate wurde erfolgreich abgeschlossen.",
        }
        for key, (level, text) in list(self._flow_steps.items()):
            if level in {"warn", "info"}:
                self._flow_steps[key] = ("ok", replacements.get(key, text))
        for key, text in replacements.items():
            if key in self._flow_steps:
                self._flow_steps[key] = ("ok", text)
        self._render_flow()

    # ------------------------------------------------------------------
    # Dual transfer progress: serial PHNIX log + autonomous runner
    # ------------------------------------------------------------------
    def _render_transfer_progress(self, *, force: bool = False) -> None:
        """Render one monotonic, throttled transfer view from both data sources.

        The PHNIX debug stream is the live source, while the autonomous runner
        supplies the persisted/confirmed offset. Both remain visible, but only
        this final layer may change the transfer bar or detail lines.
        """
        if self._runner_terminal:
            if hasattr(self, "progress_sources"):
                self.progress_sources.clear()
            return

        event = self._phnix_transfer_event
        runner_percent = self._runner_progress_value
        runner_offset = self._runner_progress_offset
        runner_length = self._runner_progress_length

        lines: list[str] = []
        candidates: list[float] = []

        if event is not None:
            serial_percent = max(0.0, min(100.0, float(event.progress)))
            candidates.append(serial_percent)
            lines.append(
                (
                    f"PHNIX: {serial_percent:.1f} % · "
                    f"{event.current:,} / {event.total:,} Byte"
                ).replace(",", ".")
            )

        runner_progress_valid = (
            runner_percent is not None
            and self._runner_transfer_visible
            and isinstance(runner_offset, int)
            and isinstance(runner_length, int)
            and runner_length > 0
        )
        if runner_progress_valid:
            updater_percent = max(0.0, min(100.0, float(runner_percent)))
            candidates.append(updater_percent)
            lines.append(
                (
                    f"Updater: {updater_percent:.1f} % · "
                    f"{runner_offset:,} / {runner_length:,} Byte"
                ).replace(",", ".")
            )
        elif self._runner_transfer_visible:
            lines.append("Updater: –")

        display_percent: float | None = None
        if candidates:
            # Different sources can arrive a few seconds apart. Never let a
            # stale poll move the visible progress backwards within one run.
            self._display_progress_high_watermark = max(
                self._display_progress_high_watermark,
                *candidates,
            )
            display_percent = self._display_progress_high_watermark

        now = time.monotonic()
        if (
            not force
            and display_percent is not None
            and display_percent < 100.0
            and now - self._last_progress_render_at < self.PROGRESS_UI_MIN_INTERVAL
        ):
            if not self._progress_render_pending:
                self._progress_render_pending = True
                delay_ms = max(
                    1,
                    int(
                        (
                            self.PROGRESS_UI_MIN_INTERVAL
                            - (now - self._last_progress_render_at)
                        )
                        * 1000
                    ),
                )
                QTimer.singleShot(delay_ms, self._flush_transfer_progress)
            return

        self._progress_render_pending = False
        self._last_progress_render_at = now

        if display_percent is not None:
            self.progress.setValue(max(0, min(100, round(display_percent))))
            self.progress.setFormat("")
            if hasattr(self, "progress_percent_label"):
                self.progress_percent_label.setText(f"{display_percent:.1f} %")
        else:
            self.progress.setValue(0)
            self.progress.setFormat("")
            if hasattr(self, "progress_percent_label"):
                self.progress_percent_label.setText("–")

        if hasattr(self, "progress_sources"):
            self.progress_sources.setText("\n".join(lines))

    def _flush_transfer_progress(self) -> None:
        self._progress_render_pending = False
        if self._runner_transfer_visible and not self._runner_terminal:
            self._render_transfer_progress(force=True)

    # ------------------------------------------------------------------
    # Terminal presentation
    # ------------------------------------------------------------------
    def _show_terminal_result(self, result_type: str, phase: str, detail: str) -> None:
        result = result_type or phase
        if result != "success":
            super()._show_terminal_result(result_type, phase, detail)
            return

        # Do not open a modal dialog while the inherited status renderer is still
        # running. Otherwise the user sees the temporary technical base-layer
        # state behind the popup until OK is clicked. Prepare the final view now
        # and show the success dialog on the next event-loop turn.
        self._flow_title = "Firmwareupdate erfolgreich"
        self.progress.setValue(100)
        self.progress.setFormat("")
        self._render_flow()
        QTimer.singleShot(0, self._show_success_dialog)

    def _show_success_dialog(self) -> None:
        box = user_gui.QMessageBox(self)
        box.setWindowTitle("Firmwareupdate erfolgreich")
        box.setIcon(user_gui.QMessageBox.NoIcon)
        box.setText(
            '<span style="font-size:24px;color:#16803a;"><b>✓</b></span> '
            '<span style="font-size:16px;color:#16803a;"><b>Firmwareupdate erfolgreich</b></span>'
        )
        box.setInformativeText(
            "Das Mainboard-Firmwareupdate wurde erfolgreich abgeschlossen.\n\n"
            "Der Abschluss wurde durch das LTE-Modem bestätigt."
        )
        box.setStandardButtons(user_gui.QMessageBox.Ok)
        box.setDefaultButton(user_gui.QMessageBox.Ok)
        box.setStyleSheet(
            "QMessageBox{background-color:#f4fbf6;}"
            "QLabel{min-width:430px;}"
            "QPushButton{min-width:90px;padding:6px 18px;background:#16803a;"
            "color:white;border:1px solid #126b31;border-radius:4px;font-weight:bold;}"
            "QPushButton:hover{background:#126b31;}"
        )
        box.exec()

    def _attach_existing_run_after_prepare(self, code, output) -> bool:
        """A blocked prepare is an invitation to monitor, not to prepare again."""
        if code == 0:
            return False
        failure = self._runner_json(output)
        if not isinstance(failure, dict) or failure.get("ok") is not False:
            return False
        match = re.fullmatch(
            r"active DTU OTA run blocks prepare: ([A-Za-z0-9._-]{1,96})",
            str(failure.get("error") or ""),
        )
        if not match:
            return False
        run_id = match.group(1)
        # Clear any queued new start, including when the user clicked Update
        # rather than Vorprüfung. Read the exact existing run only.
        self._runner_autostart_after_prepare = False
        self._runner_prepared_manifest = None
        self._runner_run_id = run_id
        self._runner_active = True
        self._runner_terminal = False
        self._runner_abort_allowed = False
        self._runner_acknowledged = False
        user_gui.runner.legacy.MainWindow._done(self, "handled-result", code, output)
        self._flow_title = "Laufendes Firmwareupdate erkannt"
        self._set_step("runner-reattach", "info", "Ein Firmwareupdate läuft bereits auf dem LTE-Modem. Die Überwachung wird automatisch verbunden.")
        self._log("[DTU Runner] Vorhandener Update-Lauf erkannt; Status wird automatisch gelesen.")
        self._runner_timer.start()
        self._buttons()
        self._run_runner("runner-status", "status", "--run-id", run_id)
        return True

    def _ensure_attached_run_monitoring(self, status: dict) -> None:
        """Restore the independent PHNIX source for a run attached from status."""
        if (not status.get("run_id") or status.get("state") != "running"
                or status.get("terminal") is not False):
            return
        capture = getattr(self, "_debug_capture", None)
        if capture is not None and capture.has_consumer("update"):
            return
        manifest_text = self.update_manifest.text().strip()
        manifest = Path(manifest_text) if manifest_text else None
        if manifest is not None and not manifest.is_file():
            manifest = None
        self._start_automatic_logs(manifest)
        self._write_automatic_log_only(
            f"[FoxAir Updater] Version {base.APP_VERSION} – autonomer DTU-Runner"
        )
        self._log("[DTU Runner] PHNIX-Debugstream für laufendes Firmwareupdate verbunden.")

    def _render_runner_status(self, status: dict) -> None:
        # Store the terminal classification before the inherited renderer calls
        # _buttons(), so recovery-required runs never briefly enable Cleanup.
        self._runner_result_type = str(status.get("result_type") or "")
        self._runner_recovery_state = str(status.get("recovery") or "?")

        # Let the established runner layer update all lifecycle/safety state and
        # buttons first. The success popup is deferred by our override above, so
        # the final end-user rendering below completes before a dialog is shown.
        super()._render_runner_status(status)

        run_id = str(status.get("run_id") or "")
        state = str(status.get("state") or "?")
        phase = str(status.get("phase") or "?")
        result_type = self._runner_result_type
        terminal = status.get("terminal") is True
        transfer_started = status.get("transfer_started") is True
        authoritative = status.get("original_service_authoritative") is True
        recovery = self._runner_recovery_state
        detail = self._friendly_detail(status)
        progress = status.get("progress")
        offset = status.get("offset")
        length = status.get("length")

        # The authoritative status must not depend on a working debug stream
        # or on whether a firmware file was selected in this GUI session.
        try:
            self._ensure_attached_run_monitoring(status)
        except Exception:
            self._log("[Warnung] PHNIX-Debugstream/Update-Log nicht verfügbar:\\n" + traceback.format_exc())
        self._sync_runner_elapsed(status)
        self._sync_recovery_countdown(status)
        self._log_runner_id_once(run_id)
        self._update_flow_from_runner(status)
        if terminal and result_type == "success":
            self._finalize_success_flow()

        if isinstance(offset, int):
            self._runner_progress_offset = offset
        if isinstance(length, int):
            self._runner_progress_length = length

        if (
            isinstance(self._runner_progress_offset, int)
            and isinstance(self._runner_progress_length, int)
            and self._runner_progress_length > 0
        ):
            precise = self._runner_progress_offset * 100.0 / self._runner_progress_length
            self._runner_progress_value = max(0.0, min(100.0, precise))
        elif isinstance(progress, (int, float)):
            self._runner_progress_value = max(0.0, min(100.0, float(progress)))

        self._runner_transfer_visible = bool(
            transfer_started
            or phase == "c5a8"
            or (isinstance(length, int) and length > 0)
        )

        transfer_complete_waiting = bool(
            not terminal
            and isinstance(offset, int)
            and isinstance(length, int)
            and length > 0
            and offset >= length
        )

        if self._runner_transfer_visible:
            self._render_transfer_progress()
            if transfer_complete_waiting:
                self.progress_text.setText("Firmware vollständig übertragen – bitte warten")
                if hasattr(self, "progress_sources"):
                    current = self.progress_sources.text().strip()
                    note = "Mainboard verarbeitet und prüft das Update – bitte warten …"
                    self.progress_sources.setText((current + "\n" if current else "") + note)
        else:
            # Before C5A8 there is no meaningful percentage. Same-version and
            # recovery runs therefore no longer show a misleading "0 % DTU Runner".
            self.progress.setValue(0)
            self.progress.setFormat("")
            if hasattr(self, "progress_percent_label"):
                self.progress_percent_label.setText("–")
            if hasattr(self, "progress_sources"):
                self.progress_sources.setText(self._phase_text(phase))

        if terminal and result_type == "success":
            self.progress_text.setText("Firmwareupdate erfolgreich abgeschlossen")

        # The line below the progress bar is reserved for live transfer details
        # (source percentage / byte counters). Once the run is terminal, the
        # result is already shown prominently above the bar and in the flow box;
        # do not repeat the same terminal message in the small progress-detail
        # line.
        if terminal and hasattr(self, "progress_sources"):
            self.progress_sources.clear()

        # Re-render the status box without technical run/protocol details. The
        # complete runner JSON is still written to the technical log.
        if terminal:
            headline = f"<b>Abgeschlossen:</b> {escape(self._result_text(result_type, phase))}"
        elif state == "prepared":
            headline = "<b>Bereit:</b> Vorprüfung abgeschlossen; Firmwareupdate wurde noch nicht gestartet."
        elif state == "running":
            headline = "<b>Firmwareupdate läuft auf dem LTE-Modem.</b>"
        else:
            headline = f"<b>Zustand:</b> {escape(state)}"

        abort_text = "möglich" if self._runner_abort_allowed else "nicht möglich"
        transfer_text = "gestartet" if transfer_started else "noch nicht gestartet"
        notices: list[str] = []
        if authoritative and not (terminal and result_type == "success"):
            notices.append(
                "<b>Hinweis:</b> Das LTE-Modem führt das Update jetzt selbstständig weiter; "
                "ein sicherer Abbruch ist ab dieser Grenze nicht mehr möglich."
            )
        if recovery == "required" or result_type in {"recovery-required", "reboot-detected"}:
            notices.append(
                "<b>Diagnose:</b> Dieses Ergebnis benötigt eine manuelle Prüfung. Die "
                "Diagnosedaten werden deshalb absichtlich beibehalten."
            )
        extra = "".join(f"<br>{item}" for item in notices)

        if terminal and result_type == "success":
            self.runner_status_text.setText(
                "<b>Firmwareupdate erfolgreich abgeschlossen.</b>"
                "<br>Firmware und Mainboard-Abschluss wurden bestätigt."
                "<br>Wiederherstellung ist nicht erforderlich."
            )
        else:
            self.runner_status_text.setText(
                headline
                + f"<br><b>Aktueller Schritt:</b> {escape(self._phase_text(phase))}"
                + f"<br><b>Firmwareübertragung:</b> {transfer_text}"
                + f"<br><b>Sicherer Abbruch:</b> {abort_text}"
                + f"<br><b>Wiederherstellung:</b> {escape(self._recovery_text(recovery))}"
                + extra
                + (f"<br><br>{escape(detail)}" if detail else "")
            )

        # Re-apply the end-user cleanup policy after the status box update.
        self._buttons()

        if terminal:
            # Final runner JSON has already passed through _line() and therefore
            # reached the automatic controller log. It is now safe to close both
            # established automatic log streams.
            QTimer.singleShot(0, self._finish_automatic_logs)

    def _done(self, op, code, output):
        passive_poll = op == "runner-status" and self._passive_runner_poll

        if op in self.QUIET_RUNNER_OPS and output:
            for line in str(output).splitlines():
                self._write_automatic_log_only(line)

        if op == "runner-status" and self._located_status_run_id is not None:
            self._adopt_located_status(code, output)
            return

        if op == "runner-prepare" and self._attach_existing_run_after_prepare(code, output):
            return

        # The manual firmware-page status button must not tear down a healthy
        # Remote-ADB connection just to read runner state. Try the read-only
        # current command first. Only a genuine ADB transport error enters the
        # established reconnect -> devices check path, then retries once.
        if op in {"runner-current", "runner-locate"} and self._manual_status_direct_attempt:
            self._manual_status_direct_attempt = False
            status = self._runner_json(output)
            if code != 0 and self._runner_current_transport_error(status, output):
                user_gui.runner.legacy.MainWindow._done(
                    self, "handled-result", code, output
                )
                adb = self._require_adb()
                if adb:
                    self._manual_status_reconnect_pending = True
                    self._log(
                        "[ADB] Statusabfrage nicht erreichbar – Verbindung wird einmal neu aufgebaut."
                    )
                    self._run("reconnect", [str(adb), "reconnect"])
                return

        if op == "runner-locate":
            result = self._runner_json(output)
            if code != 0 and isinstance(result, dict) and result.get("error") == "DTU has no last_run_id":
                # Preserve the existing normal no-history handling.
                super()._done("runner-current", code, output)
                return
            user_gui.runner.legacy.MainWindow._done(self, "handled-result", code, output)
            if code == 0 and self._apply_located_run(result):
                return
            self._log("[DTU Runner] Status konnte nicht eindeutig zugeordnet werden: " + str(output))
            user_gui.QMessageBox.warning(
                self, "Update-Status nicht verfügbar",
                "Der gespeicherte Update-Status konnte nicht eindeutig gelesen werden. "
                "Ein möglicherweise laufendes Update wird dadurch nicht unterbrochen. "
                "Bitte die ADB-Verbindung prüfen und den Status erneut lesen.",
            )
            return

        reconnect_pending = self._manual_status_reconnect_pending
        super()._done(op, code, output)

        if reconnect_pending and op == "reconnect":
            if code != 0:
                self._manual_status_reconnect_pending = False
                user_gui.QMessageBox.warning(
                    self,
                    "ADB-Verbindung",
                    "Die ADB-Verbindung konnte für die Statusabfrage nicht neu aufgebaut werden. "
                    "Ein laufendes Firmwareupdate auf dem LTE-Modem wird dadurch nicht verändert.",
                )
                return

        if reconnect_pending and op == "adb":
            device = next(
                (
                    line
                    for line in output.splitlines()
                    if "\tdevice" in line or " device " in line
                ),
                "",
            )
            if device:
                self._manual_status_reconnect_pending = False
                self._log(
                    "[ADB] Verbindung wieder verfügbar – Update-Status wird erneut gelesen."
                )
                self._run_runner("runner-locate", "current-id")
                return

            # The inherited ADB handler may already have started one additional
            # reconnect when it observed an explicit "offline" state. Keep the
            # retry pending until that established reconnect finishes.
            if self.busy:
                return

            self._manual_status_reconnect_pending = False
            user_gui.QMessageBox.warning(
                self,
                "ADB-Verbindung",
                "Nach dem Reconnect ist noch kein ADB-Gerät im Status 'device' erreichbar. "
                "Der Update-Status wurde deshalb nicht erneut gelesen. "
                "Ein laufendes Firmwareupdate auf dem LTE-Modem wird dadurch nicht verändert.",
            )
            return

        if passive_poll:
            self._passive_runner_poll = False
            self._buttons()
            pending = getattr(self, "_pending_completion_click", None)
            self._pending_completion_click = None
            if pending is not None:
                QTimer.singleShot(0, pending)
        if op == "runner-prepare" and code != 0 and not self._runner_run_id:
            self._finish_automatic_logs()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("FoxAir Updater")
    app.setOrganizationName("FoxAir")
    icon = base.root_dir() / "app_icon.ico"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
