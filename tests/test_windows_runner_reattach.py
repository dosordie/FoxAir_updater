"""Exercise the actual GUI recovery methods with a lightweight Qt-free harness."""
import ast
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

SOURCE = Path("updater/windows/foxair_updater_runner_enduser.py")
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
CLASS = next(n for n in TREE.body if isinstance(n, ast.ClassDef) and n.name == "MainWindow")


def bind_methods(harness):
    cleanup = Mock()
    scope = dict(
        re=re, Path=Path, base=SimpleNamespace(APP_VERSION="test"),
        user_gui=SimpleNamespace(runner=SimpleNamespace(legacy=SimpleNamespace(
            MainWindow=SimpleNamespace(_done=cleanup)))),
    )
    for name in ("_attach_existing_run_after_prepare", "_ensure_attached_run_monitoring"):
        method = next(n for n in CLASS.body if isinstance(n, ast.FunctionDef) and n.name == name)
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(SOURCE), "exec"), scope)
        setattr(harness, name, scope[name].__get__(harness))
    return cleanup


class ReattachTests(unittest.TestCase):
    def setUp(self):
        self.gui = SimpleNamespace(
            _runner_json=json.loads, _runner_autostart_after_prepare=True,
            _runner_prepared_manifest=Path("old.json"), _runner_active=False,
            _runner_timer=Mock(), _set_step=Mock(), _log=Mock(), _buttons=Mock(),
            _run_runner=Mock(), update_manifest=SimpleNamespace(text=lambda: ""),
            _start_automatic_logs=Mock(), _write_automatic_log_only=Mock(),
        )
        self.cleanup = bind_methods(self.gui)

    def test_existing_run_is_read_not_started(self):
        payload = json.dumps(dict(ok=False, error="active DTU OTA run blocks prepare: run-123"))
        self.assertTrue(self.gui._attach_existing_run_after_prepare(1, payload))
        self.assertFalse(self.gui._runner_autostart_after_prepare)
        self.assertIsNone(self.gui._runner_prepared_manifest)
        self.assertTrue(self.gui._runner_active)
        self.assertFalse(self.gui._runner_abort_allowed)
        self.gui._run_runner.assert_called_once_with("runner-status", "status", "--run-id", "run-123")
        self.gui._runner_timer.start.assert_called_once()
        self.cleanup.assert_called_once()

    def test_other_prepare_failure_and_unsafe_id_not_adopted(self):
        for error in ("package_validation_failed", "active DTU OTA run blocks prepare: ../bad"):
            with self.subTest(error=error):
                self.assertFalse(self.gui._attach_existing_run_after_prepare(1, json.dumps(dict(ok=False, error=error))))
        self.gui._run_runner.assert_not_called()

    def test_manual_status_attach_starts_debug_without_manifest(self):
        status = dict(run_id="run-123", state="running", terminal=False)
        self.gui._ensure_attached_run_monitoring(status)
        self.gui._start_automatic_logs.assert_called_once_with(None)

    def test_no_duplicate_debug_consumer_or_terminal_capture(self):
        self.gui._debug_capture = SimpleNamespace(has_consumer=lambda name: name == "update")
        self.gui._ensure_attached_run_monitoring(dict(run_id="run", state="running", terminal=False))
        self.gui._debug_capture = None
        self.gui._ensure_attached_run_monitoring(dict(run_id="run", state="completed", terminal=True))
        self.gui._start_automatic_logs.assert_not_called()

    def test_hooks_are_wired_to_gui(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertIn('if op == "runner-prepare" and self._attach_existing_run_after_prepare(code, output):', text)
        self.assertIn("self._ensure_attached_run_monitoring(status)", text)
