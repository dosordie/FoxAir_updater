"""v0.6.0 end-user view: normal/expert view, hung-run group, cleanup gate.

The source checks always run. The offscreen Qt checks run only where PySide6
and its system libraries are available (they are skipped in the plain CI).
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "updater/windows/foxair_updater_enduser_view.py"
RUNTIME = ROOT / "updater/windows/foxair_updater_release_runtime.py"
BUILD = ROOT / "updater/windows/build_windows_portable.bat"


class EnduserViewSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = VIEW.read_text(encoding="utf-8")
        cls.runtime = RUNTIME.read_text(encoding="utf-8")
        cls.build = BUILD.read_text(encoding="utf-8")

    def test_release_entry_starts_the_enduser_view(self):
        self.assertIn("from foxair_updater_enduser_view import MainWindow as EnduserMainWindow", self.runtime)
        self.assertIn("class MainWindow(runtime.MainWindow):", self.view)
        self.assertIn("--hidden-import foxair_updater_enduser_view", self.build)

    def test_expert_view_is_a_persisted_checkbox_and_never_resets_settings(self):
        self.assertIn('EXPERT_SETTING = "expert_view"', self.view)
        self.assertIn('QCheckBox("Expertenansicht")', self.view)
        for setting in ("restart_before_update", "isolate_mqtt", "clean_dtu_after_restore"):
            self.assertNotIn(f"{setting}.setChecked", self.view)

    def test_adb_is_polled_every_ten_seconds_with_a_timeout(self):
        self.assertIn("ADB_POLL_INTERVAL_MS = 10_000", self.view)
        self.assertIn("timeout=ADB_POLL_TIMEOUT_SECONDS", self.view)

    def test_view_layer_uses_the_existing_gates_unchanged(self):
        for gate in ("display_confirmation_allowed(status)", "completion_actions_allowed(status)",
                     "active_reboot_allowed(status)", "manual_recovery_scope(status)"):
            self.assertIn(gate, self.view)
        # The view may only hide or disable, never enable a runner action.
        # Single exception: the safe-abort button stays clickable while the
        # automatic status poll runs, under the same abort gate; the click is
        # deferred until the poll has finished and _runner_abort re-checks it.
        enables = [line.strip() for line in self.view.splitlines() if ".setEnabled(True)" in line]
        self.assertEqual(enables, ["self.runner_abort_btn.setEnabled(True)"])
        self.assertIn("elif abort_possible and self._passive_poll_running() and self._adb_ready():",
                      self.view)

    def test_discard_stays_expert_only(self):
        self.assertNotIn("run_discard_btn", self.view)


try:  # pragma: no cover - depends on the local Qt installation
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except Exception:  # ImportError or missing system libraries
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 with offscreen platform not available")
class EnduserViewQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._settings_dir = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, cls._settings_dir.name)
        for path in (ROOT / "updater/windows", ROOT):
            if str(path) not in sys.path:
                sys.path.insert(0, str(path))
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setApplicationName("FoxAir Updater Test")
        cls.app.setOrganizationName("FoxAir Test")
        import foxair_updater_enduser_view as view
        cls.view = view

    @classmethod
    def tearDownClass(cls):
        cls._settings_dir.cleanup()

    def setUp(self):
        self.window = self.view.MainWindow()
        self.window._adb_poll_timer.stop()
        self.window._start_auto_status_read = lambda: None

    def tearDown(self):
        self.window._adb_poll_timer.stop()
        self.window.close()
        self.window.deleteLater()

    def visible_tabs(self):
        tabs = self.window.tabs
        return [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]

    def test_normal_view_has_four_pages_and_expert_view_shows_all(self):
        self.window.expert_checkbox.setChecked(False)
        self.assertEqual(
            self.visible_tabs(),
            ["Verbindung", "Backup", "Firmwareupdate", "Status / Wiederherstellung"],
        )
        self.window.expert_checkbox.setChecked(True)
        visible = self.visible_tabs()
        for tab in ("Modem Info / LTE Diagnose", "Update-Datei / Manifest", "Erweitert"):
            self.assertIn(tab, visible)
        self.window.expert_checkbox.setChecked(False)

    def test_hang_group_only_appears_when_an_action_is_possible(self):
        w = self.window
        w.expert_checkbox.setChecked(False)
        w._completion_action_status = {}
        w._refresh_enduser_widgets()
        self.assertTrue(w.hang_box.isHidden())

        w._completion_action_status = {
            "run_id": "20261223-1", "terminal": False, "recovery": "required",
            "phase": "recovery-required", "board_success_reported": True,
            "c36e_last_status": 5, "c36e_conflict": False, "board_ota_step": 12,
            "c5a8_sent": True, "length": 292986, "offset": 292986,
            "boot_id": "b1", "observed_boot_id": "b1",
            "completion_recovery_scope": "manual", "dtu_restart_allowed": True,
        }
        w._refresh_enduser_widgets()
        self.assertFalse(w.hang_box.isHidden())
        self.assertFalse(w.communication_recover_btn.isHidden())
        self.assertFalse(w.modem_reboot_btn.isHidden())
        self.assertTrue(w.run_complete_btn.isHidden())
        self.assertIn("WarmLink", w.hang_text.text())

        w._completion_action_status = {"run_id": "x", "terminal": False, "phase": "reboot-detected"}
        w._refresh_enduser_widgets()
        self.assertFalse(w.run_complete_btn.isHidden())
        self.assertTrue(w.modem_reboot_btn.isHidden())

        w._completion_action_status = {}
        w._readiness_reboot_hint = True
        w._refresh_enduser_widgets()
        self.assertFalse(w.modem_reboot_btn.isHidden())
        self.assertTrue(w.run_complete_btn.isHidden())
        w._readiness_reboot_hint = False

    def test_readiness_codes_set_the_restart_hint(self):
        w = self.window
        w._friendly_failed_preflight({"detail": "validation failed with code 141"})
        self.assertTrue(w._readiness_reboot_hint)
        w._friendly_failed_preflight({"detail": "validation failed with code 145"})
        self.assertFalse(w._readiness_reboot_hint)

    def test_cleanup_needs_locally_saved_logs(self):
        w = self.window
        w._runner_run_id = "20261223-nolocal-logs"
        w._runner_terminal = True
        w._runner_acknowledged = True
        w._auto_finalize_run_id = None
        w._buttons()
        self.assertFalse(w.runner_cleanup_btn.isHidden())
        self.assertFalse(w.runner_cleanup_btn.isEnabled())
        w._diagnostic_saved_run_ids.add("20261223-nolocal-logs")
        w._buttons()
        self.assertTrue(w._run_logs_saved_locally("20261223-nolocal-logs"))
        w._runner_terminal = False
        w._runner_run_id = None

    def test_safe_abort_sits_below_start_and_only_shows_before_transfer(self):
        w = self.window
        layout = w.update_btn.parentWidget().layout()
        self.assertEqual(layout.indexOf(w.runner_abort_btn), layout.indexOf(w.update_btn) + 1)
        w._runner_active = False
        w._refresh_enduser_widgets()
        self.assertTrue(w.runner_abort_btn.isHidden())
        w._runner_active = True
        w._runner_abort_allowed = True
        w._refresh_enduser_widgets()
        self.assertFalse(w.runner_abort_btn.isHidden())
        w._runner_active = False
        w._runner_abort_allowed = False

    def test_connection_steps_collapse_once_adb_is_connected(self):
        w = self.window
        w._adb_poll_generation = 7
        w._adb_poll_running = True
        w._adb_poll_result(7, "device", "serial1")
        self.assertFalse(w.connection_summary.isHidden())
        self.assertTrue(w.connection_steps.isHidden())
        self.assertIn("verbunden", w.status_adb_label.text())
        w._adb_poll_generation = 8
        w._adb_poll_result(8, "none", "")
        self.assertTrue(w.connection_summary.isHidden())
        self.assertFalse(w.connection_steps.isHidden())

    def test_message_boxes_show_german_yes_no(self):
        box = self.view.QMessageBox(self.view.QMessageBox.Icon.Question, "Titel", "Text",
                                    self.view.QMessageBox.StandardButton.Yes
                                    | self.view.QMessageBox.StandardButton.No)
        box.show()
        self.app.processEvents()
        texts = sorted(button.text() for button in box.buttons())
        box.close()
        self.assertEqual(texts, ["Ja", "Nein"])

    def test_abort_stays_clickable_during_status_poll_and_runs_afterwards(self):
        w = self.window
        calls = []
        w._runner_abort = lambda: calls.append("abort")
        w._adb_ready = lambda: True
        w._runner_active = True
        w._runner_abort_allowed = True
        w._passive_runner_poll = True
        w.busy = True
        w._buttons()
        self.assertTrue(w.runner_abort_btn.isEnabled())
        w.runner_abort_btn.click()
        self.assertEqual(calls, [])
        self.assertIn("vorbereitet", w.runner_abort_btn.text())
        w.busy = False
        w._passive_runner_poll = False
        w._buttons()
        self.app.processEvents()
        self.assertEqual(calls, ["abort"])
        self.assertEqual(w.runner_abort_btn.text(), "Firmwareupdate sicher abbrechen")
        w._runner_active = False
        w._runner_abort_allowed = False

    def test_backup_is_locked_while_an_update_runs(self):
        w = self.window
        w._adb_ready = lambda: True
        w._runner_active = True
        w._buttons()
        self.assertFalse(w.backup_button.isEnabled())
        w._runner_active = False
        w._buttons()
        self.assertTrue(w.backup_button.isEnabled())

    def test_offline_dtu_is_explained_before_the_update_starts(self):
        w, box = self.window, self.view.QMessageBox
        prepared = json.dumps({"run_id": "r1", "phase": "dry-run-complete", "dtu_connection": "no-network"})
        discarded = json.dumps({"discarded": True})
        with mock.patch.object(w, "_run_runner") as run, \
                mock.patch.object(box, "information") as ok, mock.patch.object(box, "warning") as warn:
            # Preflight only: the result is the hint, not "Vorprüfung erfolgreich".
            w._runner_autostart_after_prepare = False
            w._done("runner-prepare", 0, prepared)
            w._done("runner-discard-prepared", 0, discarded)
            ok.assert_not_called()
            self.assertIn("Offline-Modus", warn.call_args[0][2])
            # Start: "Abbrechen" removes the prepared run and explains only once.
            warn.reset_mock(); run.reset_mock()
            w._done("runner-prepare", 0, prepared)
            with mock.patch.object(box, "exec"), mock.patch.object(box, "clickedButton", return_value=None):
                w._start_prepared_runner()
            self.assertEqual(run.call_args[0][0], "runner-discard-prepared")
            w._done("runner-discard-prepared", 0, discarded)
            ok.assert_not_called(); warn.assert_not_called()
            # A connected DTU keeps the established messages and start.
            w._done("runner-prepare", 0, prepared.replace("no-network", "connected"))
            w._start_prepared_runner()
            self.assertEqual(run.call_args[0][0], "runner-start")
            w._done("runner-discard-prepared", 0, discarded)
            ok.assert_called_once()

    def test_rejected_preflight_is_explained_in_a_dialog_and_in_the_flow(self):
        # Exact error text of DtuOtaClient.prepare for a rejected preflight.
        w, box = self.window, self.view.QMessageBox

        def rejected(code, connection):
            return json.dumps({
                "ok": False, "dtu_connection": connection,
                "error": "DTU preflight rejected (package_validation_failed): DTU package validation "
                         f"failed with code {code} before any service or OTA action."})

        with mock.patch.object(w, "_run_runner"), mock.patch.object(box, "critical") as generic:
            for code, connection, expected in (
                    (144, "no-network", "Offline-Modus"),
                    (144, "no-cloud", "abgelaufener SIM-Karte"),
                    (144, "connected", "noch nicht bereit"),
                    (141, "connected", "Watchdogs")):
                with self.subTest(code=code, connection=connection), \
                        mock.patch.object(box, "warning") as warn:
                    w._done("runner-prepare", 1, rejected(code, connection))
                    warn.assert_called_once()
                    self.assertIn(expected, warn.call_args[0][2])
                    self.assertIn(expected, w.runner_status_text.text())
                    self.assertIn(expected, w.flow_status.text())
                    self.assertEqual(w._readiness_reboot_hint, code == 141)
            generic.assert_not_called()

    def test_offline_mode_needs_confirmation_and_is_never_persisted(self):
        w = self.window
        box = self.view.QMessageBox
        self.assertFalse(w.offline_mode.isChecked())
        with mock.patch.object(box, "warning", return_value=box.No):
            w.offline_mode.setChecked(True)
        self.assertFalse(w.offline_mode.isChecked())
        self.assertTrue(w.offline_note.isHidden())
        with mock.patch.object(box, "warning", return_value=box.Yes) as asked:
            w.offline_mode.setChecked(True)
        asked.assert_called_once()
        self.assertFalse(w.offline_note.isHidden())
        # The hint stays on the update page when the expert view is switched off.
        w.expert_checkbox.setChecked(False)
        self.assertFalse(w.offline_note.isHidden())
        restarted = self.view.MainWindow()
        restarted._adb_poll_timer.stop()
        self.assertFalse(restarted.offline_mode.isChecked())
        restarted.close()
        w.offline_mode.setChecked(False)
        self.assertTrue(w.offline_note.isHidden())


if __name__ == "__main__":
    unittest.main()
