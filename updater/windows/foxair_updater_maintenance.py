from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QInputDialog,
    QMessageBox,
    QPushButton,
)

import foxair_updater_operator_display as operator
import foxair_updater_traffic as traffic
from updater.common.adb_transport import AdbClient
from updater.common.dtu_reboot import reboot_idle_dtu
from updater.common.ota_completion_display import active_reboot_allowed, completion_actions_allowed, display_confirmation_allowed, manual_recovery_scope
from updater.dtu_ota.client import DtuOtaClient
from updater.dtu_ota import run_resolution
from updater.dtu_ota.diagnostics import create_bundle
from updater.common.phnix_modem_info import PhnixModemInfo
from updater.common.phnix_service_restart import restart_phnix_iot_service


CONFIRM_TOKEN = "PHNIX-STATISTICS-WRITE"


class RestartSignals(QObject):
    done = Signal(bool, str)


class ResolutionSignals(QObject):
    assessed = Signal(str, bool, str)
    done = Signal(str, bool, str)


EVIDENCE_TEXT = {
    "none": "kein Nachweis (Übertragung nicht vollständig)",
    "transfer-complete": "Übertragung 100 %, aber noch kein Erfolg des Mainboards",
    "c36e3": "Mainboard hat das Update angenommen und verarbeitet es (C36E 3)",
    "c36e5": "Mainboard meldet Erfolg (C36E 5); Zielversion noch nicht bestätigt",
    "c36e5-version": "Mainboard-Erfolg vollständig bestätigt (C36E 5 und Zielversion)",
    "c544": "Mainboard-Erfolg über die gemeldete Zielversion bestätigt (C544)",
}


class MainWindow(traffic.MainWindow):
    """Thin frontend for the shared statistics maintenance core."""

    def __init__(self):
        self._restart_signals = RestartSignals()
        self._restart_signals.done.connect(self._restart_finished)
        self._modem_reboot_signals = RestartSignals()
        self._modem_reboot_signals.done.connect(self._modem_reboot_finished)
        self._completion_action_status = {}
        self._pending_completion_click = None
        self._completion_signals = RestartSignals()
        self._completion_signals.done.connect(self._completion_finished)
        self._resolution_signals = ResolutionSignals()
        self._resolution_signals.assessed.connect(self._resolution_assessed)
        self._resolution_signals.done.connect(self._resolution_finished)
        super().__init__()
        self._update_window_title()

    def _update_window_title(self) -> None:
        if self.adb_remote.isChecked():
            host = self.remote_host.text().strip()
            connection = f"Remote ADB {host}" if host else "Remote ADB"
        else:
            connection = "USB"
        version = operator.lte.desktop.app.APP_VERSION
        self.setWindowTitle(f"FoxAir Updater {version} – {connection}")

    def _remote_changed(self, *args):
        super()._remote_changed(*args)
        if hasattr(self, "adb_remote") and hasattr(self, "remote_host"):
            self._update_window_title()

    def _update(self):
        widget = super()._update()
        phase_font = self.progress_text.font()
        phase_font.setPointSize(max(13, phase_font.pointSize() + 1))
        phase_font.setBold(True)
        self.progress_text.setFont(phase_font)
        return widget

    @staticmethod
    def _byte_progress_text(offset: int | None, length: int | None) -> str:
        if isinstance(offset, int) and isinstance(length, int) and length > 0:
            return (
                f"100 % – {offset:,} / {length:,} Byte – Übertragung abgeschlossen"
            ).replace(",", ".")
        return "100 % – Übertragung abgeschlossen"

    def _render_post_transfer_phase(self, phase: str) -> None:
        phases = {
            "transfer-complete": (
                "transfer-complete",
                "ok",
                "Firmwareübertragung vollständig abgeschlossen.",
                "Übertragung abgeschlossen – Firmware wird im Staging-Bereich geprüft.",
                "100 % – Übertragung abgeschlossen",
            ),
            "staging-verified": (
                "staging-verified",
                "ok",
                "Staging-Firmware wurde vollständig geprüft.",
                "Staging-Prüfung erfolgreich – Mainboard bereitet die Übernahme vor.",
                "100 % – Staging geprüft",
            ),
            "promotion": (
                "promotion",
                "warn",
                "Mainboard übernimmt die geprüfte Firmware in den Zielbereich.",
                "Firmware wird auf dem Mainboard übernommen.",
                "100 % – Firmware wird übernommen",
            ),
            "promotion-committed": (
                "promotion-committed",
                "ok",
                "Firmware wurde geprüft, übernommen und als Zielversion bestätigt.",
                "Firmware übernommen – Mainboard-Abschluss läuft.",
                "100 % – Firmware übernommen",
            ),
            "restoring-original": (
                "restoring-original",
                "warn",
                "LTE-Originalbetrieb wird nach dem Mainboard-Update wiederhergestellt.",
                "LTE-Originalbetrieb wird wiederhergestellt.",
                "100 % – Originalbetrieb wird wiederhergestellt",
            ),
            "success": (
                "phase-success",
                "ok",
                "Mainboard-Firmwareupdate wurde erfolgreich abgeschlossen.",
                "Firmwareupdate erfolgreich – Abschlusskontrolle läuft.",
                "100 % – Mainboard-Update erfolgreich",
            ),
        }
        item = phases.get(phase)
        if not item:
            return
        key, level, step_text, large_text, progress_text = item
        self._set_step(key, level, step_text)
        self.progress_text.setText(large_text)
        self.progress.setValue(100)
        self.progress.setFormat(progress_text)

    def _handle_record(self, record: dict):
        super()._handle_record(record)

        event = record.get("event")
        if event == "transfer-complete":
            offset = record.get("offset")
            length = record.get("length")
            self._set_step(
                "transfer-complete",
                "ok",
                (
                    f"Firmwareübertragung vollständig: {offset:,} / {length:,} Byte."
                ).replace(",", ".")
                if isinstance(offset, int) and isinstance(length, int) and length > 0
                else "Firmwareübertragung vollständig abgeschlossen.",
            )
            self.progress_text.setText(
                "Firmware übertragen – Staging-Prüfung läuft."
            )
            self.progress.setValue(100)
            self.progress.setFormat(self._byte_progress_text(offset, length))
        elif event == "services-restored" and record.get("ok") is True:
            self.progress_text.setText(
                "Firmwareupdate erfolgreich abgeschlossen."
            )
            self.progress.setValue(100)
            self.progress.setFormat("100 % – Firmwareupdate erfolgreich abgeschlossen")

        phase = self._record_phase(record)
        if phase:
            self._render_post_transfer_phase(phase)

    def _advanced(self):
        widget = super()._advanced()
        layout = widget.layout()
        insert_at = max(0, layout.count() - 1)

        heading = QLabel(
            "<hr><b>Wartung – Mainboard OTA-Vorgänge</b>"
        )
        layout.insertWidget(insert_at, heading)
        insert_at += 1

        note = QLabel(
            "Diese Funktion verwendet einen <b>eigenständigen gemeinsamen "
            "Windows/Linux-Core</b>. Der bestehende OTA-Controller wird nicht "
            "verändert oder aufgerufen. Der Core prüft den Originalzustand, "
            "hält die Watchdogs kurz an, beendet <code>phnixIot4G</code> sauber, "
            "sichert die vollständige 128-Byte-Statistikdatei, ändert ausschließlich "
            "den uint32-Wert bei Offset <code>0x24</code>, startet den Originaldienst "
            "wieder und verifiziert Datei und RAM. Es werden keine RS485-/Modbus-"
            "Telegramme gesendet."
        )
        note.setWordWrap(True)
        layout.insertWidget(insert_at, note)
        insert_at += 1

        self.statistics_current = QLabel(
            "Aktueller Wert: noch nicht mit dem Maintenance-Core geprüft."
        )
        self.statistics_current.setWordWrap(True)
        layout.insertWidget(insert_at, self.statistics_current)
        insert_at += 1

        row = QHBoxLayout()
        self.statistics_target = QLineEdit("0")
        self.statistics_target.setPlaceholderText("0 … 4294967295")
        self.statistics_target.textChanged.connect(self._buttons)
        row.addWidget(QLabel("Neuer Wert:"))
        row.addWidget(self.statistics_target, 1)
        self.statistics_show_btn = QPushButton("Aktuellen Wert prüfen")
        self.statistics_show_btn.clicked.connect(self._statistics_show)
        row.addWidget(self.statistics_show_btn)
        layout.insertLayout(insert_at, row)
        insert_at += 1

        self.allow_statistics_write = QCheckBox(
            "Ändern des persistenten Statistikzustands erlauben"
        )
        self.allow_statistics_write.toggled.connect(self._buttons)
        layout.insertWidget(insert_at, self.allow_statistics_write)
        insert_at += 1

        self.statistics_set_btn = QPushButton("Mainboard OTA-Vorgänge setzen")
        self.statistics_set_btn.clicked.connect(self._statistics_set)
        layout.insertWidget(insert_at, self.statistics_set_btn)
        insert_at += 1

        layout.insertWidget(insert_at, QLabel("<hr><b>PHNIX-LTE-Kommunikationsdienst</b>"))
        insert_at += 1
        restart_note = QLabel(
            "Startet ausschließlich den PHNIX-LTE-Kommunikationsdienst neu. "
            "Das LTE-Modem/Linux-System wird nicht neu gestartet."
        )
        restart_note.setWordWrap(True)
        layout.insertWidget(insert_at, restart_note)
        insert_at += 1
        self.phnix_restart_btn = QPushButton("phnixIot4G neu starten")
        self.phnix_restart_btn.clicked.connect(self._restart_phnix_iot)
        row = QHBoxLayout()
        row.addWidget(self.phnix_restart_btn)
        self.modem_reboot_btn = QPushButton("LTE-Modem neu starten")
        self.modem_reboot_btn.setToolTip("Waehrend eines Updates erst, wenn das Mainboard den Erfolg (C36E 5) gemeldet hat. Nur manuell; kein automatischer Neustart. Danach liest der Updater die Zielversion selbst aus.")
        self.modem_reboot_btn.clicked.connect(self._reboot_modem)
        row.addWidget(self.modem_reboot_btn)
        layout.insertLayout(insert_at, row)
        recovery_row = QHBoxLayout()
        self.board_version_confirm_btn = QPushButton("Zielversion am Display bestätigen")
        self.board_version_confirm_btn.clicked.connect(self._confirm_board_version)
        recovery_row.addWidget(self.board_version_confirm_btn)
        self.communication_recover_btn = QPushButton("Kommunikation kontrolliert wiederherstellen")
        self.communication_recover_btn.clicked.connect(lambda: self._completion_action("recover-communication"))
        recovery_row.addWidget(self.communication_recover_btn)
        layout.insertLayout(insert_at + 1, recovery_row)
        # v0.5.5: two separate actions for a stopped update run (also v0.5.4).
        resolution_note = QLabel(
            "<b>Hängender Update-Lauf</b><br>"
            "„Lauf abschließen“ nur mit nachgewiesenem Mainboard-Erfolg. "
            "„Lauf verwerfen“ beendet den Lauf bewusst ohne Erfolgsmeldung. "
            "Beide sichern vorher ein Diagnosepaket und verändern keine PHNIX-Dateien."
        )
        resolution_note.setWordWrap(True)
        layout.insertWidget(insert_at + 2, resolution_note)
        resolution_row = QHBoxLayout()
        self.run_complete_btn = QPushButton("Lauf nachträglich abschließen")
        self.run_complete_btn.clicked.connect(lambda: self._resolve_run("complete"))
        resolution_row.addWidget(self.run_complete_btn)
        self.run_discard_btn = QPushButton("Lauf verwerfen")
        self.run_discard_btn.clicked.connect(lambda: self._resolve_run("discard"))
        resolution_row.addWidget(self.run_discard_btn)
        layout.insertLayout(insert_at + 3, resolution_row)
        return widget

    def _resolve_run(self, action):
        if self.busy:
            return
        adb_path = self._require_adb()
        if not adb_path:
            return
        env = self._process_env()
        self.busy = True
        self._buttons()

        def work():
            try:
                item = run_resolution.assess(AdbClient(adb_path, env=env))
                self._resolution_signals.assessed.emit(action, True, json.dumps(item.as_dict()))
            except Exception as error:
                self._resolution_signals.assessed.emit(action, False, str(error))
        threading.Thread(target=work, daemon=True, name="run-resolution-assess").start()

    def _resolution_assessed(self, action, success, message):
        self.busy = False
        self._buttons()
        title = "Lauf abschließen" if action == "complete" else "Lauf verwerfen"
        if not success:
            QMessageBox.warning(self, title, "Es wurde kein prüfbarer Update-Lauf gefunden.\n\n" + message)
            return
        item = json.loads(message)
        evidence = EVIDENCE_TEXT.get(item.get("evidence"), item.get("evidence") or "unbekannt")
        facts = [f"Lauf: {item.get('run_id')}", f"Mainboard: {evidence}"]
        if item.get("board_identity"):
            facts.append(f"Vom DTU-Dienst gelesene Boardversion: {item['board_identity']}")
        facts += item.get("notes") or []
        if item.get("blockers"):
            QMessageBox.warning(self, title, "\n".join(facts + [""] + item["blockers"]))
            return
        display_wire = None
        if action == "complete":
            if item.get("mainboard_confirmed") and not item.get("can_complete"):
                QMessageBox.warning(self, title, "\n".join(facts) + "\n\n„Lauf abschließen“ ist gerade nicht möglich.")
                return
            if not item.get("mainboard_confirmed"):
                if item.get("evidence") != "c36e5" or item.get("ram_conflict"):
                    QMessageBox.warning(
                        self, title, "\n".join(facts) + "\n\nDer Mainboard-Erfolg ist nicht nachgewiesen. "
                        "Ohne Nachweis kann der Lauf nur verworfen werden.")
                    return
                version, accepted = QInputDialog.getText(
                    self, title,
                    "\n".join(facts) + "\n\nDie Version konnte nicht automatisch gelesen werden. "
                    "Bitte die am Wärmepumpendisplay angezeigte Version als vier Ziffern eingeben (V3.5 = 0035):")
                if not accepted:
                    return
                display_wire = version.strip()
            question = "\n".join(facts) + "\n\nDiagnosepaket sichern, Mainboard-Erfolg eintragen und die alte Sperre freigeben?"
        else:
            if not item.get("can_discard"):
                QMessageBox.warning(self, title, "\n".join(facts) + "\n\n„Lauf verwerfen“ ist gerade nicht möglich.")
                return
            if item.get("mainboard_confirmed"):
                facts.append("Hinweis: Der Mainboard-Erfolg ist nachgewiesen. Empfohlen ist „Lauf abschließen“.")
            question = "\n".join(facts) + "\n\nDiagnosepaket sichern und den Lauf ohne Erfolgsmeldung verwerfen?"
        if QMessageBox.question(self, title, question, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        adb_path = self._require_adb()
        if not adb_path:
            return
        env = self._process_env()
        run_id = item.get("run_id")
        base = operator.lte.desktop.app.base
        archive = Path(base.data_dir()) / f"FoxAir_DTU_Logs_{run_id}_vor-{action}.zip"
        self.busy = True
        self._buttons()

        def work():
            try:
                adb = AdbClient(adb_path, env=env)
                create_bundle(adb, archive, run_id=run_id,
                              app_version=operator.lte.desktop.app.APP_VERSION)
                if action == "complete":
                    value = run_resolution.complete_run(adb, run_id, diagnostics=archive, display_wire=display_wire)
                else:
                    value = run_resolution.discard_run(adb, run_id, diagnostics=archive)
                value["diagnostics_archive"] = str(archive)
                self._resolution_signals.done.emit(action, True, json.dumps(value))
            except Exception as error:
                self._resolution_signals.done.emit(action, False, str(error))
        threading.Thread(target=work, daemon=True, name="run-resolution").start()

    def _resolution_finished(self, action, success, message):
        self.busy = False
        title = "Lauf abschließen" if action == "complete" else "Lauf verwerfen"
        if not success:
            self._log(f"[Update-Lauf] {title} nicht ausgeführt: {message}")
            QMessageBox.warning(self, title, "Nichts wurde freigegeben.\n\n" + message)
            self._buttons()
            return
        value = json.loads(message)
        self._log(f"[Update-Lauf] {title}: {value.get('result_type')} ({value.get('evidence')}); "
                  f"Diagnose: {value.get('diagnostics_archive')}")
        if action == "complete":
            dtu = ("DTU-Betrieb: wiederhergestellt." if value.get("dtu_operation_restored")
                   else "DTU-Betrieb: noch nicht wiederhergestellt. Bitte das LTE-Modem neu starten.")
            text = "Mainboard-Update erfolgreich, alte Sperre freigegeben.\n" + dtu
        else:
            text = "Lauf ohne Erfolgsmeldung verworfen, Sperre freigegeben."
        QMessageBox.information(self, title, text + "\n\nDiagnosepaket: " + str(value.get("diagnostics_archive")))
        self._completion_action_status = {}
        self._buttons()

    def _defer_completion_click(self, callback):
        # A passive two-second read is not a competing maintenance operation.
        # Execute at most one queued click after that read has finished.
        if self.busy and getattr(self, "_passive_runner_poll", False):
            if self._pending_completion_click is None:
                self._pending_completion_click = callback
            return True
        return False

    def _confirm_board_version(self):
        if not display_confirmation_allowed(self._completion_action_status):
            return
        if self._defer_completion_click(self._confirm_board_version) or self.busy:
            return
        version, accepted = QInputDialog.getText(
            self, "Laufende Mainboard-Version", "Aktuell am Mainboard-Display abgelesene Version als vier Ziffern (V3.4 = 0034):"
        )
        if accepted:
            self._completion_action("confirm-display", version.strip())

    def _completion_action(self, action, version=None):
        status = self._completion_action_status
        if action == "confirm-display":
            if not display_confirmation_allowed(status):
                return
        elif not completion_actions_allowed(status):
            return
        if action == "recover-communication" and not manual_recovery_scope(status):
            return
        if self._defer_completion_click(lambda: self._completion_action(action, version)) or self.busy:
            return
        run_id = self._completion_action_status.get("run_id")
        adb_path = self._require_adb()
        if not run_id or not adb_path:
            return
        env = self._process_env()
        self.busy = True
        self._buttons()

        # After an authorized LTE restart the pre-restart version evidence is
        # void. A fresh display confirmation on the NEW boot is followed by the
        # supervisor's own post-restart verification; it may stay guarded.
        after_restart = (action == "confirm-display"
                         and status.get("reason") == "reboot_verification_pending")

        def work():
            try:
                client = DtuOtaClient(AdbClient(adb_path, env=env))
                value = client.completion_action(action, run_id, version)
                if after_restart:
                    try:
                        value = client.completion_action("reboot-complete", run_id)
                    except Exception:
                        # Still guarded on the DTU; show the retained status.
                        value = client.status(run_id, reconcile=False)
                self._completion_signals.done.emit(True, json.dumps(value))
            except Exception as error:
                self._completion_signals.done.emit(False, str(error))
        threading.Thread(target=work, daemon=True, name="ota-completion").start()

    def _completion_finished(self, success, message):
        self.busy = False
        if success:
            self._render_runner_status(json.loads(message))
        else:
            self._log("[Update-Abschluss] " + message)
            QMessageBox.warning(
                self, "Update-Abschluss bleibt gesichert",
                "Die angeforderte Aktion konnte nicht sicher bestätigt werden. "
                "Der Updatezustand muss weiter geprüft werden. "
                "Bitte keinen Neustart erzwingen. Technische Details stehen im Protokoll.",
            )
        self._buttons()

    def _reboot_run_active(self):
        status = self._completion_action_status
        return getattr(self, "_runner_active", False) or (
            bool(status.get("run_id")) and status.get("terminal") is False
            and status.get("state") != "prepared"
        )
    def _reboot_modem(self):
        status = self._completion_action_status
        active = self._reboot_run_active()
        if self.busy or (active and not active_reboot_allowed(status)):
            return
        run_id = status.get("run_id") if active else None
        adb_path = self._require_adb()
        if not adb_path:
            return
        if QMessageBox.question(
            self, "LTE-Modem neu starten",
            "Nur das LTE-Modem wird neu gestartet. Die Wärmepumpe läuft weiter. "
            "WarmLink und ADB sind vorübergehend offline. Jetzt neu starten?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        env = self._process_env()
        self.busy = True
        self._buttons()

        def work():
            try:
                message = reboot_idle_dtu(adb_path, env, run_id=run_id)
            except Exception as error:
                self._modem_reboot_signals.done.emit(False, str(error))
            else:
                self._modem_reboot_signals.done.emit(True, message)

        threading.Thread(target=work, daemon=True, name="lte-modem-reboot").start()

    def _modem_reboot_finished(self, success, message):
        self.busy = False
        self._buttons()
        show = QMessageBox.information if success else QMessageBox.warning
        show(self, "LTE-Modem neu starten", message)

    def _restart_phnix_iot(self):
        if self.busy or self._reboot_run_active():
            return
        if (
            QMessageBox.question(
                self,
                "phnixIot4G neu starten",
                "Der PHNIX-LTE-Kommunikationsdienst wird kurz beendet und vom "
                "Geräte-Watchdog neu gestartet.\nCloud-/LTE-Kommunikation ist "
                "währenddessen kurz unterbrochen.\n\nJetzt neu starten?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        adb_path = self._require_adb()
        if not adb_path:
            return
        self.busy = True
        self._buttons()
        client = AdbClient(adb_path, env=self._process_env())

        def work():
            try:
                message = restart_phnix_iot_service(client)
            except Exception as error:
                self._restart_signals.done.emit(False, str(error))
            else:
                self._restart_signals.done.emit(True, message)

        threading.Thread(target=work, daemon=True, name="phnix-service-restart").start()

    def _restart_finished(self, success: bool, message: str):
        self.busy = False
        self._buttons()
        if success:
            QMessageBox.information(self, "phnixIot4G neu starten", message)
        else:
            QMessageBox.warning(self, "phnixIot4G neu starten", message)

    @staticmethod
    def _statistics_core_path() -> Path:
        return (
            operator.lte.desktop.app.base.backend_dir()
            / "updater"
            / "common"
            / "phnix_statistics_maintenance.py"
        )

    def _statistics_backup_dir(self) -> Path:
        text = self.backup_path.text().strip()
        base = Path(text) if text else Path.home() / "FoxAir_LTE_Backup"
        return base / "statistics-maintenance"

    def _statistics_value(self) -> int | None:
        text = self.statistics_target.text().strip()
        try:
            value = int(text, 10)
        except ValueError:
            return None
        return value if 0 <= value <= 0xFFFFFFFF else None

    def _statistics_command(self, adb: Path, *args: str) -> list[str]:
        return [
            str(operator.lte.desktop.app.base.backend_python()),
            str(self._statistics_core_path()),
            "--adb",
            str(adb),
            "--output",
            "json",
            *args,
        ]

    def _statistics_show(self):
        adb = self._require_adb()
        if not adb:
            return
        core = self._statistics_core_path()
        if not core.is_file():
            QMessageBox.critical(
                self,
                "Maintenance-Core fehlt",
                f"Der gemeinsame Maintenance-Core wurde nicht gefunden:\n{core}",
            )
            return
        self._run(
            "statistics-show",
            self._statistics_command(adb, "show"),
            str(operator.lte.desktop.app.base.backend_dir()),
        )

    def _statistics_set(self):
        if self.busy or not self.allow_statistics_write.isChecked():
            return
        value = self._statistics_value()
        if value is None:
            QMessageBox.warning(
                self,
                "Ungültiger Wert",
                "Bitte einen ganzzahligen uint32-Wert zwischen 0 und 4294967295 eingeben.",
            )
            return
        adb = self._require_adb()
        if not adb:
            return
        core = self._statistics_core_path()
        if not core.is_file():
            QMessageBox.critical(
                self,
                "Maintenance-Core fehlt",
                f"Der gemeinsame Maintenance-Core wurde nicht gefunden:\n{core}",
            )
            return

        current = self.statistics_current.text().replace("Aktueller Wert:", "").strip()
        if (
            QMessageBox.warning(
                self,
                "Mainboard OTA-Vorgänge ändern?",
                "Der bestehende OTA-Controller bleibt unberührt. Der separate "
                "Maintenance-Core wird den Originaldienst für wenige Sekunden "
                "kontrolliert stoppen und anschließend wieder starten.\n\n"
                f"Aktuell angezeigt: {current}\n"
                f"Neuer Wert: {value}\n\n"
                "Vor dem Schreiben wird die komplette 128-Byte-Statistikdatei "
                "lokal gesichert. Nur Offset 0x24..0x27 darf sich ändern. "
                "Datei und RAM werden nach dem Neustart erneut verifiziert.\n\n"
                "Fortfahren?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return

        command = self._statistics_command(
            adb,
            "set-mainboard-ota-count",
            str(value),
            "--execute",
            "--confirm",
            CONFIRM_TOKEN,
            "--backup-dir",
            str(self._statistics_backup_dir()),
        )
        self._run(
            "statistics-set",
            command,
            str(operator.lte.desktop.app.base.backend_dir()),
        )

    @staticmethod
    def _last_event(output: str, wanted: str) -> dict | None:
        for line in reversed(output.splitlines()):
            try:
                record = json.loads(line)
            except Exception:
                continue
            if isinstance(record, dict) and record.get("event") == wanted:
                return record
        return None

    def _done(self, op, code, output):
        if op not in {"statistics-show", "statistics-set"}:
            super()._done(op, code, output)
            return

        # Reuse the normal process cleanup/button/log behavior, but do not let
        # the generic updater path interpret this independent maintenance run.
        super()._done("handled-result", code, output)

        if op == "statistics-show":
            result = self._last_event(output, "inspect")
            if result and isinstance(result.get("current_value"), int):
                value = int(result["current_value"])
                self.statistics_current.setText(f"Aktueller Wert: {value}")
                if result.get("ok") is True and code == 0:
                    self.statistics_current.setStyleSheet(
                        f"QLabel{{color:{operator.lte.desktop.app.GREEN};}}"
                    )
                else:
                    self.statistics_current.setStyleSheet(
                        f"QLabel{{color:{operator.lte.desktop.app.YELLOW};}}"
                    )
                return
            self.statistics_current.setStyleSheet(
                f"QLabel{{color:{operator.lte.desktop.app.RED};}}"
            )
            self.statistics_current.setText(
                "Aktueller Wert konnte nicht sicher geprüft werden – Details im Protokoll."
            )
            return

        complete = self._last_event(output, "complete")
        if code == 0 and complete:
            value = complete.get("value")
            backup = complete.get("backup")
            self.statistics_current.setStyleSheet(
                f"QLabel{{color:{operator.lte.desktop.app.GREEN};font-weight:bold;}}"
            )
            self.statistics_current.setText(f"Aktueller Wert: {value}")
            self.allow_statistics_write.setChecked(False)
            QMessageBox.information(
                self,
                "Mainboard OTA-Vorgänge geändert",
                "Der separate Maintenance-Core hat den Wert erfolgreich geändert.\n\n"
                f"Neuer Wert: {value}\n"
                "Persistente Datei: verifiziert\n"
                "RAM nach Neustart: verifiziert\n"
                f"Backup: {backup or 'siehe Protokoll'}",
            )
            if not self._modem_info_running:
                self._refresh_modem_info()
            return

        error = self._last_event(output, "error")
        message = (
            str(error.get("message"))
            if isinstance(error, dict) and error.get("message")
            else "Der Maintenance-Core hat den Vorgang nicht erfolgreich abgeschlossen."
        )
        QMessageBox.critical(
            self,
            "Wartung fehlgeschlagen",
            message + "\n\nDetails stehen im Protokoll.",
        )

    def _modem_info_result(self, value: object):
        super()._modem_info_result(value)
        if isinstance(value, PhnixModemInfo):
            count = value.statistics.mainboard_ota_count
            if count is not None and hasattr(self, "statistics_current"):
                self.statistics_current.setText(
                    f"Aktueller Wert: {count} (read-only Modem Info)"
                )
                self.statistics_current.setStyleSheet("")

    def _buttons(self):
        super()._buttons()
        if hasattr(self, "statistics_show_btn"):
            self.allow_statistics_write.setEnabled(not self.busy)
            self.statistics_target.setEnabled(not self.busy)
            self.statistics_show_btn.setEnabled(
                not self.busy and self._adb_ready()
            )
        if hasattr(self, "statistics_set_btn"):
            self.statistics_set_btn.setEnabled(
                not self.busy
                and self._adb_ready()
                and self.allow_statistics_write.isChecked()
                and self._statistics_value() is not None
            )
        if hasattr(self, "phnix_restart_btn"):
            self.phnix_restart_btn.setEnabled(not self.busy and self._adb_ready() and not self._reboot_run_active())
        if hasattr(self, "modem_reboot_btn"):
            self.modem_reboot_btn.setEnabled(
                not self.busy and self._adb_ready() and (
                    not self._reboot_run_active()
                    or active_reboot_allowed(self._completion_action_status)
                )
            )
        if hasattr(self, "board_version_confirm_btn"):
            status = self._completion_action_status
            # Keep eligible recovery controls stable during passive status reads.
            # Clicks during the read are deferred and rechecked before execution.
            allowed = ((not self.busy or getattr(self, "_passive_runner_poll", False))
                       and self._adb_ready() and completion_actions_allowed(status))
            self.board_version_confirm_btn.setEnabled(
                (not self.busy or getattr(self, "_passive_runner_poll", False))
                and self._adb_ready() and display_confirmation_allowed(status)
            )
            self.communication_recover_btn.setEnabled(allowed and manual_recovery_scope(status))
        if hasattr(self, "run_complete_btn"):
            # The DTU-side assessment decides; the buttons only need a connection.
            for button in (self.run_complete_btn, self.run_discard_btn):
                button.setEnabled(not self.busy and self._adb_ready())


def main():
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("FoxAir Updater")
    qt_app.setOrganizationName("FoxAir")
    icon = operator.lte.desktop.app.base.root_dir() / "app_icon.ico"
    if icon.is_file():
        qt_app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow()
    window.show()
    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
