"""v0.6.0 end-user view on top of the final release runtime.

This layer only rearranges, shows and hides existing widgets. It does not
change any enable condition, success criterion or runner action:

* normal view with four pages; the "Expertenansicht" checkbox in the status
  bar shows the expert pages and controls again;
* connection page in three steps with the links box on top;
* "Update hängt?" group on the status page for the hung-run actions
  (the same button objects as before, with their own enable logic);
* "Firmwareupdate sicher abbrechen" directly below the start button;
* status bar with ADB state (checked every 10 s), DTU version and update run;
* one passive update-status read whenever ADB becomes connected;
* manual cleanup of a finished run only after its logs were saved locally.
"""
from __future__ import annotations

import subprocess
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

import foxair_updater_gui as base
import foxair_updater_release_runtime as runtime
from updater.common.ota_completion_display import (
    offline_hint_text,
    active_reboot_allowed,
    completion_actions_allowed,
    display_confirmation_allowed,
    manual_recovery_scope,
)


ADB_POLL_INTERVAL_MS = 10_000
ADB_POLL_TIMEOUT_SECONDS = 8
EXPERT_SETTING = "expert_view"
GEOMETRY_SETTING = "window_geometry"
# Space around a page: banner, tab bar, protocol, status bar and margins.
WINDOW_CHROME_HEIGHT = 330
# Readiness preflight codes whose user text asks for an LTE modem restart.
REBOOT_HINT_CODES = frozenset({72, 140, 141, 142, 143})
EXPERT_TABS = frozenset({"Modem Info / LTE Diagnose", "Update-Datei / Manifest", "Erweitert"})
TRAFFIC_TAB = "Modem Diagnose / Traffic"

BANNER_TEXT = (
    "⚠ <b>Firmwareupdate auf eigenes Risiko.</b> "
    "Wärmepumpe und LTE-Modem während des Updates nicht stromlos machen."
)
BANNER_STYLE = (
    "QLabel{background:#fffaeb;border:1px solid #fedf89;padding:8px;color:#93370d}"
)
START_BUTTON_STYLE = (
    "QPushButton{background:#1570ef;color:white;border:none;border-radius:4px;"
    "font-weight:600;padding:9px}"
    "QPushButton:disabled{background:#b2ccff;color:white}"
)
LINK_STYLE = (
    "QPushButton{color:#1565c0;text-align:left;padding:2px 4px;border:none}"
    "QPushButton:hover{text-decoration:underline}"
)
STATE_BOX_STYLES = {
    "device": "QLabel{background:#edf7ed;border:1px solid #a5d6a7;border-radius:4px;padding:10px}",
    "offline": "QLabel{background:#fff8e1;border:1px solid #ffd54f;border-radius:4px;padding:10px}",
    "none": "QLabel{background:#fdecea;border:1px solid #ef9a9a;border-radius:4px;padding:10px}",
    "error": "QLabel{background:#fdecea;border:1px solid #ef9a9a;border-radius:4px;padding:10px}",
    "unknown": "QLabel{background:#f5f5f5;border:1px solid #d0d0d0;border-radius:4px;padding:10px}",
}

HANG_TEXT_RECOVERY = (
    "<b>Das Mainboard hat das Update erfolgreich gemeldet. Das LTE-Modem konnte den "
    "Abschluss aber noch nicht bestätigen.</b> Bitte die Wärmepumpe nicht ausschalten.<br>"
    "1. Falls angeboten: Firmwareversion am Display der Wärmepumpe ablesen und über "
    "„Zielversion am Display bestätigen“ eingeben.<br>"
    "2. In der WarmLink-App prüfen, ob die Wärmepumpe online ist.<br>"
    "&nbsp;&nbsp;&nbsp;• <b>Online:</b> dort die angezeigte Firmwareversion prüfen. Steht dort "
    "bereits die neue Version, war das Mainboard-Update sehr wahrscheinlich erfolgreich. "
    "Danach „Update-Status lesen“. Bleibt dieser Hinweis, Diagnosepaket speichern und melden.<br>"
    "&nbsp;&nbsp;&nbsp;• <b>Offline:</b> „Kommunikation kontrolliert wiederherstellen“ klicken.<br>"
    "3. Bleibt sie danach offline: „LTE-Modem neu starten“. Danach liest der Updater die "
    "Version erneut aus."
)
HANG_TEXT_LEFTOVER = (
    "<b>Ein früherer Update-Lauf wurde nicht abgeschlossen.</b> "
    "„Lauf nachträglich abschließen“ prüft zuerst, ob das Mainboard den Erfolg nachweislich "
    "gemeldet hat, und schließt den Lauf nur dann ab. Ist kein Nachweis möglich, bitte ein "
    "Diagnosepaket speichern und melden."
)
HANG_TEXT_READINESS = (
    "<b>Auf dem LTE-Modem sind noch Reste eines früheren Updates aktiv.</b> "
    "Bitte „LTE-Modem neu starten“ und das Update danach erneut starten."
)
HANG_TEXT_EXPERT = (
    "Aktionen für einen hängenden Update-Lauf. Jede Aktion wird erst freigegeben, wenn der "
    "gelesene Update-Status sie erlaubt."
)


OFFLINE_TOOLTIP = (
    "Für LTE-Modems, die keine Mobilfunk- oder Cloud-Verbindung haben. Verwendet ein eigenes "
    "Update-Skript; das normale Update bleibt unverändert. Die SIM-Karte muss lesbar sein. "
    "Die Einstellung gilt nur bis zum Beenden des Programms."
)
OFFLINE_NOTE = (
    "<b>Offline-Modus ist eingeschaltet.</b> Das nächste Update läuft ohne Mobilfunk und Cloud "
    "(experimentell). Ausschalten: Expertenansicht → „Erweitert“."
)
OFFLINE_CONFIRMATION = (
    "Der Offline-Modus ist experimentell und nur für LTE-Modems mit DTU-Version V1.2 gedacht, "
    "die keine Mobilfunk- oder Cloud-Verbindung haben.\n\n"
    "• Die SIM-Karte muss eingelegt und lesbar sein, auch wenn sie abgelaufen ist.\n"
    "• Das LTE-Modem muss die Wärmepumpe bereits erkannt haben.\n"
    "• Hat das LTE-Modem eine Cloud-Verbindung, bitte das normale Update verwenden.\n\n"
    "Offline-Modus einschalten?"
)


class AdbPollSignals(QObject):
    result = Signal(int, str, str)


GERMAN_BUTTON_TEXTS = {
    QMessageBox.StandardButton.Yes: "Ja",
    QMessageBox.StandardButton.No: "Nein",
    QMessageBox.StandardButton.Ok: "OK",
    QMessageBox.StandardButton.Cancel: "Abbrechen",
    QMessageBox.StandardButton.Close: "Schließen",
    QMessageBox.StandardButton.Save: "Speichern",
    QMessageBox.StandardButton.Discard: "Verwerfen",
    QMessageBox.StandardButton.Retry: "Wiederholen",
    QMessageBox.StandardButton.Ignore: "Ignorieren",
    QMessageBox.StandardButton.Abort: "Abbrechen",
}


class GermanMessageBoxButtons(QObject):
    """Shows Ja/Nein instead of Yes/No in every message box of the app.

    Qt only translates its standard buttons when a qtbase translation file is
    loaded; the portable build does not ship one. The filter sets the texts
    when a box is shown, so it covers every existing QMessageBox call.
    """

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Show and isinstance(obj, QMessageBox):
            for button in obj.buttons():
                text = GERMAN_BUTTON_TEXTS.get(obj.standardButton(button))
                if text:
                    button.setText(text)
        return False


def install_german_message_boxes(app: QApplication) -> GermanMessageBoxButtons:
    button_filter = GermanMessageBoxButtons(app)
    app.installEventFilter(button_filter)
    return button_filter


class MainWindow(runtime.MainWindow):
    def __init__(self):
        app = QApplication.instance()
        if app is not None and getattr(app, "_foxair_german_buttons", None) is None:
            app._foxair_german_buttons = install_german_message_boxes(app)
        self._enduser_ready = False
        self._expert_view = False
        self._adb_poll_running = False
        self._adb_poll_generation = 0
        self._adb_poll_state = "unknown"
        self._adb_poll_detail = ""
        self._auto_status_pending = False
        self._offline_hint = ""
        self._offline_start_declined = False
        self._readiness_reboot_hint = False
        self._stale_lock_blocked = False
        self._diagnostic_saved_run_ids: set[str] = set()
        self._connection_steps_open = False
        self._dtu_version_text = "–"
        self._adb_poll_signals = AdbPollSignals()
        self._adb_poll_signals.result.connect(self._adb_poll_result)
        super().__init__()
        self._build_enduser_view()
        self._enduser_ready = True
        self._apply_view()
        self._fit_to_screen()

        self._adb_poll_timer = QTimer(self)
        self._adb_poll_timer.setInterval(ADB_POLL_INTERVAL_MS)
        self._adb_poll_timer.timeout.connect(self._start_adb_poll)
        self._adb_poll_timer.start()
        QTimer.singleShot(1500, self._start_adb_poll)

    # ------------------------------------------------------------------ build
    def _build_enduser_view(self) -> None:
        self._restyle_banner_and_start()
        self._build_connection_page()
        self._move_abort_below_start()
        self._build_hang_group()
        self._tidy_status_page()
        self._build_offline_option()
        self._build_status_bar()
        self._wrap_pages_in_scroll_areas()
        central = self.centralWidget().layout() if self.centralWidget() else None
        if central is not None:
            # With scrollable pages the tabs get the space, not the protocol.
            central.setStretchFactor(self.tabs, 4)
            central.setStretchFactor(self.log, 1)
            self.log.setMinimumHeight(90)

    def _restyle_banner_and_start(self) -> None:
        for label in self.findChildren(QLabel):
            if label.text().startswith("<b>Firmwareupdate – Nutzung auf eigenes Risiko"):
                label.setText(BANNER_TEXT)
                label.setStyleSheet(BANNER_STYLE)
                break
        self.update_btn.setStyleSheet(START_BUTTON_STYLE)
        # Same blue for the main action of the backup page.
        self.backup_button.setStyleSheet(START_BUTTON_STYLE)

    @staticmethod
    def _link_button(text: str, url: str) -> QPushButton:
        button = QPushButton(text + " ↗")
        button.setFlat(True)
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(LINK_STYLE)
        button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
        return button

    @staticmethod
    def _hint(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color:#555")
        return label

    def _build_connection_page(self) -> None:
        old_index = next(
            (i for i in range(self.tabs.count()) if self.tabs.tabText(i) == "Verbindung"), -1
        )
        if old_index < 0:
            return
        old = self.tabs.widget(old_index)
        buttons = {button.text(): button for button in old.findChildren(QPushButton)}

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        # Links / Infos box stays on top with all four links (Dominik).
        links = next((g for g in old.findChildren(QGroupBox) if g.title() == "Links / Infos"), None)
        if links is not None:
            intro = QLabel(
                "Drei Schritte: Modem anschließen, adb.exe festlegen, Verbindung prüfen. "
                "Danach geht es unter <b>Backup</b> bzw. <b>Firmwareupdate</b> weiter."
            )
            intro.setWordWrap(True)
            links.layout().insertWidget(0, intro, 1)
            links.layout().insertSpacing(1, 12)
            layout.addWidget(links)

        self.connection_steps = QWidget()
        steps = QVBoxLayout(self.connection_steps)
        steps.setContentsMargins(0, 0, 0, 0)

        step1 = QGroupBox("Schritt 1 – LTE-Modem anschließen")
        box = QVBoxLayout(step1)
        box.addWidget(self.adb_local)
        row = QHBoxLayout()
        row.addSpacing(24)
        row.addWidget(self._hint(
            "Das USB-Kabel des LTE-Modems steckt direkt an diesem Windows-PC. "
            "Einmalig den SIMCom-USB-Treiber installieren."
        ), 1)
        row.addWidget(self._link_button("SIMCom USB-Treiber", base.MODEM_DRIVER_URL))
        row.addStretch()
        box.addLayout(row)
        box.addWidget(self.adb_remote)
        row = QHBoxLayout()
        row.addSpacing(24)
        row.addWidget(self._hint(
            "Das USB-Modem hängt z. B. am Raspberry Pi; Windows verwendet dessen ADB-Server. "
            "Nur der ADB-Server und das USB-Modem laufen auf dem Raspberry Pi."
        ), 1)
        box.addLayout(row)
        row = QHBoxLayout()
        row.addSpacing(24)
        remote = QVBoxLayout()
        remote.addWidget(self.remote_form_widget)
        remote.addWidget(self.remote_help_frame)
        row.addLayout(remote, 1)
        box.addLayout(row)
        steps.addWidget(step1)

        step2 = QGroupBox("Schritt 2 – ADB-Programm (adb.exe)")
        box = QVBoxLayout(step2)
        row = QHBoxLayout()
        row.addWidget(self.adb, 1)
        choose = buttons.get("adb.exe auswählen…")
        if choose is not None:
            row.addWidget(choose)
        box.addLayout(row)
        self.adb_auto_found_label = QLabel(
            '<span style="color:#2e7d32;">✓ adb.exe wurde automatisch gefunden.</span>'
        )
        box.addWidget(self.adb_auto_found_label)
        row = QHBoxLayout()
        row.addWidget(self._hint(
            "ADB wird nicht mitgeliefert. Auch im Remote-Modus wird lokal eine adb.exe "
            "als Client benötigt."
        ), 1)
        row.addWidget(self._link_button("Android Platform Tools", base.ADB_URL))
        row.addStretch()
        box.addLayout(row)
        steps.addWidget(step2)
        layout.addWidget(self.connection_steps)

        # Collapsed form of steps 1 and 2 once ADB is connected.
        self.connection_summary = QFrame()
        self.connection_summary.setFrameShape(QFrame.StyledPanel)
        summary = QHBoxLayout(self.connection_summary)
        self.connection_summary_label = QLabel()
        summary.addWidget(self.connection_summary_label, 1)
        self.connection_toggle_btn = QPushButton("Ändern…")
        self.connection_toggle_btn.clicked.connect(self._toggle_connection_steps)
        summary.addWidget(self.connection_toggle_btn)
        self.connection_summary.setVisible(False)
        layout.addWidget(self.connection_summary)

        step3 = QGroupBox("Schritt 3 – Verbindung prüfen")
        box = QVBoxLayout(step3)
        self.adb_state.setStyleSheet(STATE_BOX_STYLES["unknown"])
        box.addWidget(self.adb_state)
        row = QHBoxLayout()
        row.addWidget(self.adb_check)
        row.addWidget(self.adb_reconnect)
        row.addStretch()
        box.addLayout(row)
        layout.addWidget(step3)
        layout.addStretch()

        # Keep everything else the older layers placed on this page (for
        # example the program update box) instead of silently dropping it.
        dropped_prefixes = (
            "<b>Lokal:</b>", "ADB wird nicht mitgeliefert", "<hr>",
            "<b>ADB-Verbindungsmodus</b>", "adb.exe Pfad:",
        )
        old_layout = old.layout()
        for index in range(old_layout.count() if old_layout else 0):
            widget = old_layout.itemAt(index).widget()
            if widget is None or widget.parent() is not old:
                continue
            if isinstance(widget, QLabel) and widget.text().startswith(dropped_prefixes):
                continue
            layout.addWidget(widget)

        visible = self.tabs.isTabVisible(old_index)
        self.tabs.removeTab(old_index)
        self.tabs.insertTab(old_index, page, "Verbindung")
        self.tabs.setTabVisible(old_index, visible)
        self.tabs.setCurrentIndex(old_index)
        old.deleteLater()

        self.adb.textChanged.connect(self._update_connection_summary)
        self.adb_local.toggled.connect(self._update_connection_summary)
        self.remote_host.textChanged.connect(self._update_connection_summary)

    def _move_abort_below_start(self) -> None:
        layout = self.update_btn.parentWidget().layout() if self.update_btn.parentWidget() else None
        if layout is None:
            return
        index = layout.indexOf(self.update_btn)
        if index < 0:
            return
        layout.insertWidget(index + 1, self.runner_abort_btn)
        # The automatic status poll briefly marks the window busy. The abort
        # button must neither flash grey nor swallow a click then: a click
        # during a poll is carried out as soon as that poll has finished.
        self.runner_abort_btn.clicked.disconnect()
        self.runner_abort_btn.clicked.connect(self._enduser_abort_clicked)
        # The status page explanation moves with the button into its tooltip.
        for label in (getattr(self, "abort_summary_label", None),):
            if label is not None:
                label.setVisible(False)
        for label in self.findChildren(QLabel):
            if label.text().startswith("Ein Firmwareupdate kann nur sicher abgebrochen werden"):
                label.setVisible(False)

    def _build_hang_group(self) -> None:
        status_index = next(
            (i for i in range(self.tabs.count()) if self.tabs.tabText(i).startswith("Status")), -1
        )
        if status_index < 0:
            return
        page = self.tabs.widget(status_index)
        layout = page.layout()
        self.hang_box = QGroupBox("Update hängt?")
        box = QVBoxLayout(self.hang_box)
        self.hang_text = QLabel()
        self.hang_text.setWordWrap(True)
        box.addWidget(self.hang_text)
        row = QHBoxLayout()
        self._hang_buttons = [
            self.board_version_confirm_btn,
            self.run_complete_btn,
            self.communication_recover_btn,
            self.modem_reboot_btn,
        ]
        for button in self._hang_buttons:
            row.addWidget(button)
        row.addStretch()
        box.addLayout(row)
        current = next(
            (g for g in page.findChildren(QGroupBox) if g.title() == "Aktueller Update-Status"), None
        )
        insert_at = layout.indexOf(current) + 1 if current is not None else 1
        layout.insertWidget(insert_at, self.hang_box)

        # "Lauf verwerfen" stays in the expert page; point to the moved button.
        for label in self.findChildren(QLabel):
            if label.text().startswith("<b>Hängender Update-Lauf</b>"):
                label.setText(
                    "<b>Hängender Update-Lauf</b><br>"
                    "„Lauf verwerfen“ beendet den Lauf bewusst ohne Erfolgsmeldung und sichert "
                    "vorher ein Diagnosepaket; PHNIX-Dateien werden nicht verändert. "
                    "„Lauf nachträglich abschließen“ (nur mit nachgewiesenem Mainboard-Erfolg), "
                    "„Zielversion am Display bestätigen“, „Kommunikation kontrolliert "
                    "wiederherstellen“ und „LTE-Modem neu starten“ stehen unter "
                    "„Status / Wiederherstellung“ → „Update hängt?“."
                )

    def _build_offline_option(self) -> None:
        """Expert option for a DTU without mobile service. Off after every start."""
        self.offline_mode = QCheckBox("Offline-Modus: Update ohne Mobilfunk/Cloud (experimentell, nur DTU V1.2)")
        self.offline_mode.setToolTip(OFFLINE_TOOLTIP)
        self.offline_mode.toggled.connect(self._offline_mode_toggled)
        restart_option = self.restart_before_update
        advanced = restart_option.parentWidget().layout()
        advanced.insertWidget(advanced.indexOf(restart_option) + 1, self.offline_mode)
        # Visible on the update page also in the normal view, so an active
        # offline mode can never be overlooked.
        self.offline_note = QLabel(OFFLINE_NOTE)
        self.offline_note.setWordWrap(True)
        self.offline_note.setStyleSheet(STATE_BOX_STYLES["offline"])
        self.offline_note.setVisible(False)
        update_layout = self.update_btn.parentWidget().layout()
        update_layout.insertWidget(update_layout.indexOf(self.update_btn), self.offline_note)

    def _offline_mode_toggled(self, enabled: bool) -> None:
        if enabled and QMessageBox.warning(
            self, "Offline-Modus einschalten", OFFLINE_CONFIRMATION,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            self.offline_mode.setChecked(False)
            return
        # A run prepared before the change contains the other script.
        self._runner_prepared_manifest = None
        self._offline_hint = ""
        self.offline_note.setVisible(enabled)

    def _tidy_status_page(self) -> None:
        self._full_cleanup_box = None
        for group in self.findChildren(QGroupBox):
            title = group.title()
            if title == "Abschluss & Aufräumen":
                # A single "&" is a Qt mnemonic and rendered as "_".
                group.setTitle("Abschluss && Aufräumen")
            elif title.startswith("Erweitert – vollständige DTU-Bereinigung"):
                self._full_cleanup_box = group
            elif title == "Sicherer Abbruch / Wiederherstellung":
                group.setTitle("LTE-Modem – Originalzustand")
        for label in self.findChildren(QLabel):
            text = label.text()
            if text == "<b>LTE-Modem – Originalzustand</b>":
                label.setVisible(False)  # now the group title
            elif text.startswith("Status lesen, einen noch sicheren Abbruch anfordern"):
                label.setText(
                    "Update-Status lesen, einen hängenden Update-Lauf abschließen oder einen "
                    "abgeschlossenen Update-Lauf aufräumen. Die reine Statusprüfung verändert nichts. "
                    "Den sicheren Abbruch gibt es direkt unter „Firmwareupdate starten“, solange "
                    "noch keine Firmwaredaten übertragen werden."
                )
        self._fallback_note = next(
            (l for l in self.findChildren(QLabel) if l.text().startswith("<b>Manueller Fallback:</b>")),
            None,
        )
        self._log_save_btn = next(
            (b for b in self.findChildren(QPushButton) if b.text() == "Protokoll speichern…"), None
        )

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        self.status_adb_label = QLabel()
        self.status_dtu_label = QLabel()
        self.status_run_label = QLabel()
        self.status_version_label = QLabel(f"v{base.APP_VERSION}")
        for label in (self.status_adb_label, self.status_dtu_label,
                      self.status_run_label, self.status_version_label):
            label.setStyleSheet("padding:0 10px")
            bar.addWidget(label)
        self.expert_checkbox = QCheckBox("Expertenansicht")
        self.expert_checkbox.setToolTip(
            "Zeigt zusätzlich Modem-Info/LTE-Diagnose, Manifest, Erweitert und weitere "
            "Expertenfunktionen. Einstellungen bleiben beim Ausblenden unverändert."
        )
        self._expert_view = str(self.settings.value(EXPERT_SETTING, "false")).lower() in {"1", "true", "yes"}
        self.expert_checkbox.setChecked(self._expert_view)
        self.expert_checkbox.toggled.connect(self._set_expert_view)
        bar.addPermanentWidget(self.expert_checkbox)

    def _wrap_pages_in_scroll_areas(self) -> None:
        """Keep every button reachable on small or scaled laptop screens."""
        current = self.tabs.currentIndex()
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, QScrollArea):
                continue
            text = self.tabs.tabText(index)
            visible = self.tabs.isTabVisible(index)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            self.tabs.removeTab(index)
            scroll.setWidget(page)
            self.tabs.insertTab(index, scroll, text)
            self.tabs.setTabVisible(index, visible)
        self.tabs.setCurrentIndex(current)

    # ---------------------------------------------------------- window size
    def _fit_to_screen(self) -> None:
        """Open large enough for the start page, but never larger than the screen.

        A size the user chose earlier is restored if it still fits the
        available screen area (task bar excluded).
        """
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        max_width = int(available.width() * 0.95)
        max_height = int(available.height() * 0.95)

        saved = self.settings.value(GEOMETRY_SETTING)
        if saved is not None and self.restoreGeometry(saved):
            frame = self.frameGeometry()
            if (frame.width() <= available.width() and frame.height() <= available.height()
                    and available.intersects(frame)):
                return

        page = self.tabs.widget(0)
        content = page.widget() if isinstance(page, QScrollArea) else page
        hint = content.sizeHint() if content is not None else self.sizeHint()
        width = min(max(1100, hint.width() + 60), max_width)
        height = min(max(780, hint.height() + WINDOW_CHROME_HEIGHT), max_height)
        self.resize(width, height)
        self.move(
            available.x() + (available.width() - width) // 2,
            available.y() + max(0, (available.height() - height) // 2),
        )

    def closeEvent(self, event):
        self.settings.setValue(GEOMETRY_SETTING, self.saveGeometry())
        self.settings.sync()
        super().closeEvent(event)

    # ------------------------------------------------------------- expert view
    def _set_expert_view(self, enabled: bool) -> None:
        self._expert_view = bool(enabled)
        self.settings.setValue(EXPERT_SETTING, self._expert_view)
        self.settings.sync()
        self._apply_view()

    def _apply_view(self) -> None:
        if not self._enduser_ready:
            return
        expert = self._expert_view
        traffic_wanted = bool(
            getattr(self, "show_modem_diagnostics", None) and self.show_modem_diagnostics.isChecked()
        )
        for index in range(self.tabs.count()):
            text = self.tabs.tabText(index)
            if text in EXPERT_TABS:
                self.tabs.setTabVisible(index, expert)
            elif text == TRAFFIC_TAB:
                self.tabs.setTabVisible(index, expert and traffic_wanted)
        if not self.tabs.isTabVisible(self.tabs.currentIndex()):
            self.tabs.setCurrentIndex(0)
        for widget in (getattr(self, "runner_log_btn", None), self._full_cleanup_box, self._log_save_btn):
            if widget is not None:
                widget.setVisible(expert)
        self._buttons()

    def _toggle_modem_diagnostics(self, visible: bool) -> None:
        super()._toggle_modem_diagnostics(visible)
        self._apply_view()

    # --------------------------------------------------------- connection UI
    def _adb_auto_found(self) -> bool:
        current = self.adb.text().strip().strip('"')
        found = self._find_adb()
        return bool(current and found and Path(current) == found)

    def _connection_summary_text(self) -> str:
        if self.adb_remote.isChecked():
            where = f"Remote {self.remote_host.text().strip()}:{self.remote_port.value()}"
        else:
            where = "Lokal per USB"
        adb = self.adb.text().strip() or "–"
        suffix = " (automatisch gefunden)" if self._adb_auto_found() else ""
        return (
            '<span style="color:#2e7d32;">✓</span> <b>Schritt 1–2 erledigt:</b> '
            f"{where} · adb.exe: {adb}{suffix}"
        )

    def _update_connection_summary(self, *args) -> None:
        if not self._enduser_ready:
            return
        self.adb_auto_found_label.setVisible(self._adb_auto_found())
        connected = self._adb_poll_state == "device"
        self.connection_summary.setVisible(connected)
        self.connection_steps.setVisible(not connected or self._connection_steps_open)
        self.connection_toggle_btn.setText("Einklappen" if self._connection_steps_open else "Ändern…")
        self.connection_summary_label.setText(self._connection_summary_text())

    def _toggle_connection_steps(self) -> None:
        self._connection_steps_open = not self._connection_steps_open
        self._update_connection_summary()

    # ------------------------------------------------------------- ADB polling
    def _start_adb_poll(self) -> None:
        if self._adb_poll_running:
            return
        adb = self._adb_path()
        if adb is None or not self._adb_ready():
            self._set_adb_poll_state("unknown", "")
            return
        env = self._process_env()
        self._adb_poll_running = True
        self._adb_poll_generation += 1
        generation = self._adb_poll_generation

        def work():
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                completed = subprocess.run(
                    [str(adb), "devices"], capture_output=True, text=True,
                    encoding="utf-8", errors="replace", env=env,
                    timeout=ADB_POLL_TIMEOUT_SECONDS, creationflags=flags,
                )
                lines = completed.stdout.splitlines()
                device = next((l for l in lines if l.endswith("\tdevice")), "")
                offline = next((l for l in lines if l.endswith("\toffline")), "")
                if device:
                    state, detail = "device", device.split("\t")[0]
                elif offline:
                    state, detail = "offline", offline.split("\t")[0]
                else:
                    state, detail = "none", ""
            except (OSError, subprocess.SubprocessError) as error:
                state, detail = "error", str(error)
            self._adb_poll_signals.result.emit(generation, state, detail)

        threading.Thread(target=work, daemon=True, name="adb-state-poll").start()

    def _adb_poll_result(self, generation: int, state: str, detail: str) -> None:
        self._adb_poll_running = False
        if generation != self._adb_poll_generation:
            return
        previous = self._adb_poll_state
        self._set_adb_poll_state(state, detail)
        if state == "device" and previous != "device":
            self._log(f"[ADB] LTE-Modem verbunden ({detail}).")
            self._auto_status_pending = True
        elif state != "device" and previous == "device":
            self._log("[ADB] Verbindung zum LTE-Modem nicht mehr erkannt.")
            self._auto_status_pending = False
        if state == "device" and self._auto_status_pending:
            self._start_auto_status_read()

    def _set_adb_poll_state(self, state: str, detail: str) -> None:
        self._adb_poll_state = state
        self._adb_poll_detail = detail
        if self._enduser_ready:
            self._refresh_enduser_widgets()

    def _adb_state_box_text(self) -> str:
        where = (
            f"Remote {self.remote_host.text().strip()}:{self.remote_port.value()}"
            if self.adb_remote.isChecked() else "lokal per USB"
        )
        state = self._adb_poll_state
        if state == "device":
            return f'<span style="color:#2e7d32;">●</span> <b>LTE-Modem verbunden</b> – Gerät {self._adb_poll_detail}, {where}'
        if state == "offline":
            return f'<span style="color:#b26a00;">●</span> <b>LTE-Modem offline</b> ({where}) – „ADB neu verbinden“ versuchen.'
        if state == "none":
            return f'<span style="color:#b42318;">●</span> <b>Kein LTE-Modem erkannt</b> ({where}) – Kabel, Treiber bzw. Raspberry Pi prüfen.'
        if state == "error":
            return f'<span style="color:#b42318;">●</span> <b>ADB konnte nicht ausgeführt werden.</b> adb.exe prüfen.'
        return "● ADB noch nicht geprüft."

    # --------------------------------------------- automatic status on connect
    def _start_auto_status_read(self) -> None:
        if self.busy or self._runner_active or self._adb_path() is None:
            return  # retried on the next poll while still pending
        self._auto_status_pending = False
        self._run_runner("enduser-auto-locate", "current-id")

    def _done(self, op, code, output):
        if op == "enduser-auto-locate":
            base.MainWindow._done(self, "quiet-poll-result", code, output)
            result = self._runner_json(output)
            if code == 0 and isinstance(result, dict) and self._apply_located_run(result):
                return
            if isinstance(result, dict) and result.get("error") == "DTU has no last_run_id":
                self._log("[Status] Kein gespeicherter Update-Lauf auf dem LTE-Modem.")
            else:
                self._log("[Status] Update-Status konnte beim Verbinden nicht gelesen werden; "
                          "bei Bedarf „Update-Status lesen“ verwenden.")
            self._refresh_enduser_widgets()
            return
        if op == "runner-prepare":
            status = self._runner_json(output)
            identity = status.get("dtu_identity") if isinstance(status, dict) else None
            if isinstance(identity, dict):
                version = identity.get("dtu_software_version") or identity.get("service_version")
                if version:
                    self._dtu_version_text = str(version)
            if code == 0:
                self._readiness_reboot_hint = False
            self._offline_hint = offline_hint_text(
                status.get("dtu_connection") if isinstance(status, dict) else None)
            if self._offline_hint:
                self._log("[DTU-Vorprüfung] LTE-Modem ist offline: " + str(status["dtu_connection"]))
        super()._done(op, code, output)
        self._refresh_enduser_widgets()

    # ------------------------------------------------------- offline DTU hint
    def _show_dry_run_result(self) -> None:
        if self._offline_start_declined:
            self._offline_start_declined = False  # already explained before
            return
        if self._offline_hint:
            self._flow_title = "LTE-Modem ist offline"
            self._set_step("runner-offline-hint", "warn", self._offline_hint)
            QMessageBox.warning(
                self, "LTE-Modem ist offline",
                self._offline_hint + "\n\nAm Mainboard wurde nichts verändert.")
            return
        super()._show_dry_run_result()

    def _start_prepared_runner(self) -> None:
        if self._offline_hint and self._runner_run_id:
            box = QMessageBox(
                QMessageBox.Warning, "LTE-Modem ist offline",
                self._offline_hint + "\n\nEs wurde noch nichts gestartet.",
                QMessageBox.Cancel, self)
            box.button(QMessageBox.Cancel).setText("Abbrechen")
            proceed = box.addButton("Trotzdem normal versuchen", QMessageBox.AcceptRole)
            box.setDefaultButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is not proceed:
                self._offline_start_declined = True
                self._run_runner("runner-discard-prepared", "discard-prepared",
                                 "--run-id", self._runner_run_id)
                return
            self._offline_hint = ""
        super()._start_prepared_runner()

    # --------------------------------------------------------- hung-run hints
    def _friendly_failed_preflight(self, status: dict) -> str:
        import re
        match = re.search(r"\bcode (\d{2,3})\b", str(status.get("detail") or ""))
        self._readiness_reboot_hint = bool(match and int(match.group(1)) in REBOOT_HINT_CODES)
        if match and int(match.group(1)) == 144 and self._offline_hint:
            return self._offline_hint + "\n\nEs wurden keine Firmwaredaten an das Mainboard übertragen."
        return runtime.MainWindow._friendly_failed_preflight(status)

    def _dry(self):
        self._readiness_reboot_hint = False
        self._stale_lock_blocked = False
        super()._dry()

    def _update_run(self):
        self._readiness_reboot_hint = False
        self._stale_lock_blocked = False
        super()._update_run()

    def _render_runner_status(self, status: dict) -> None:
        super()._render_runner_status(status)
        if status.get("terminal") is True:
            self._stale_lock_blocked = False
        self._refresh_enduser_widgets()

    @staticmethod
    def _leftover_run(status: dict) -> bool:
        if not status.get("run_id") or status.get("terminal") is not False:
            return False
        observed, boot = status.get("observed_boot_id"), status.get("boot_id")
        return (
            status.get("phase") in ("reboot-detected", "runner-lost")
            or bool(observed and boot and observed != boot)
        )

    def _hang_visibility(self) -> dict:
        status = getattr(self, "_completion_action_status", {}) or {}
        readiness = self._readiness_reboot_hint and not self._runner_active
        leftover = self._stale_lock_blocked or self._leftover_run(status)
        recovery = bool(
            display_confirmation_allowed(status)
            or (completion_actions_allowed(status) and manual_recovery_scope(status))
            or active_reboot_allowed(status)
        )
        return {
            self.board_version_confirm_btn: display_confirmation_allowed(status),
            self.run_complete_btn: leftover,
            self.communication_recover_btn: completion_actions_allowed(status) and manual_recovery_scope(status),
            self.modem_reboot_btn: active_reboot_allowed(status) or readiness,
            "recovery": recovery,
            "leftover": leftover,
            "readiness": readiness,
        }

    # ------------------------------------------------------------ local logs
    def _run_logs_saved_locally(self, run_id: str | None) -> bool:
        if not run_id:
            return False
        if run_id in self._diagnostic_saved_run_ids:
            return True
        name = f"FoxAir_DTU_Logs_{run_id}.zip"
        directories = {base.data_dir()}
        try:
            directories.add(self._diagnostic_log_directory())
        except OSError:
            pass
        archive = getattr(self, "_auto_finalize_archive", None)
        if isinstance(archive, Path) and archive.name == name and archive.is_file():
            return True
        return any((directory / name).is_file() for directory in directories)

    # ------------------------------------------------------------- refreshing
    def _buttons(self):
        super()._buttons()
        if getattr(self, "_enduser_ready", False):
            self._refresh_enduser_widgets()

    def _passive_poll_running(self) -> bool:
        return bool(self.busy and getattr(self, "_passive_runner_poll", False))

    def _enduser_abort_clicked(self) -> None:
        if self._passive_poll_running():
            self._abort_queued = True
            self._pending_completion_click = self._run_queued_abort
            self._buttons()
            return
        self._runner_abort()

    def _run_queued_abort(self) -> None:
        if not getattr(self, "_abort_queued", False):
            return
        self._abort_queued = False
        if getattr(self, "_pending_completion_click", None) == self._run_queued_abort:
            self._pending_completion_click = None
        self._buttons()
        self._runner_abort()

    def _refresh_enduser_widgets(self) -> None:
        if not getattr(self, "_enduser_ready", False):
            return
        expert = self._expert_view

        # Safe abort: only while it is actually possible (before transfer).
        abort_possible = bool(self._runner_active and getattr(self, "_runner_abort_allowed", False))
        self.runner_abort_btn.setVisible(abort_possible)
        abort_queued = bool(getattr(self, "_abort_queued", False))
        self.runner_abort_btn.setText(
            "Sicherer Abbruch wird vorbereitet …" if abort_queued else "Firmwareupdate sicher abbrechen")
        if abort_queued:
            self.runner_abort_btn.setEnabled(False)
            if not self.busy:
                QTimer.singleShot(0, self._run_queued_abort)
        elif abort_possible and self._passive_poll_running() and self._adb_ready():
            self.runner_abort_btn.setEnabled(True)

        # Backup only reads files, but it must not compete with a running
        # update for the ADB connection and the LTE-Modem.
        if self._runner_active:
            self.backup_button.setEnabled(False)
            self.backup_button.setToolTip(
                "Während ein Firmwareupdate läuft, ist kein Backup möglich.")
        else:
            self.backup_button.setToolTip("")

        # "Update hängt?"
        hang = self._hang_visibility()
        any_action = False
        for button in self._hang_buttons:
            show = expert or bool(hang[button])
            button.setVisible(show)
            any_action = any_action or bool(hang[button])
        self.hang_box.setVisible(expert or any_action)
        if hang["recovery"]:
            self.hang_text.setText(HANG_TEXT_RECOVERY)
        elif hang["leftover"]:
            self.hang_text.setText(HANG_TEXT_LEFTOVER)
        elif hang["readiness"]:
            self.hang_text.setText(HANG_TEXT_READINESS)
        else:
            self.hang_text.setText(HANG_TEXT_EXPERT)

        # Manual cleanup: only after the run's logs exist on this PC.
        run_id = getattr(self, "_runner_run_id", None)
        logs_saved = self._run_logs_saved_locally(run_id)
        if self.runner_cleanup_btn.isEnabled() and not logs_saved:
            self.runner_cleanup_btn.setEnabled(False)
        self.runner_cleanup_btn.setToolTip(
            "Löscht nach der Bestätigung die gespeicherten Daten dieses Firmwareupdates vom LTE-Modem."
            if logs_saved else
            "Erst möglich, wenn die Protokolle dieses Laufs lokal gespeichert sind "
            "(automatisch oder über „Diagnosepaket speichern…“)."
        )
        finish_needed = bool(
            getattr(self, "_runner_terminal", False) and not getattr(self, "_auto_finalize_run_id", None)
        ) or bool(getattr(self, "_auto_cleanup_retry_visible", False))
        for widget in (self.runner_ack_btn, self.runner_cleanup_btn, self._fallback_note):
            if widget is not None:
                widget.setVisible(expert or finish_needed)

        # Connection page and status bar.
        self.adb_state.setStyleSheet(STATE_BOX_STYLES.get(self._adb_poll_state, STATE_BOX_STYLES["unknown"]))
        if self._adb_poll_state != "unknown" or not self.adb_state.text().strip():
            self.adb_state.setText(self._adb_state_box_text())
        self._update_connection_summary()
        mode = "remote" if self.adb_remote.isChecked() else "lokal"
        adb_text = {
            "device": "verbunden", "offline": "offline", "none": "kein Gerät",
            "error": "Fehler", "unknown": "nicht geprüft",
        }.get(self._adb_poll_state, "nicht geprüft")
        self.status_adb_label.setText(f"ADB: {mode} – {adb_text}")
        self.status_dtu_label.setText(f"DTU: {self._dtu_version_text}")
        if self._runner_active:
            run_text = "läuft"
        elif hang["recovery"] or hang["leftover"]:
            run_text = "hängt – siehe Status / Wiederherstellung"
        elif hang["readiness"]:
            run_text = "Vorprüfung gesperrt – siehe Status / Wiederherstellung"
        elif getattr(self, "_runner_terminal", False):
            run_text = "abgeschlossen"
        else:
            run_text = "keiner"
        self.status_run_label.setText(f"Update: {run_text}")


def main() -> int:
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
