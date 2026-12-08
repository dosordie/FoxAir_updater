"""Exercise the actual GUI recovery methods with a lightweight Qt-free harness."""
import ast
import json
from pathlib import Path
import re
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

SOURCE = Path("updater/windows/foxair_updater_runner_enduser.py")
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
CLASS = next(n for n in TREE.body if isinstance(n, ast.ClassDef) and n.name == "MainWindow")


def bind_methods(harness):
    cleanup = Mock()
    scope = dict(
        re=re, Path=Path, traceback=traceback, base=SimpleNamespace(APP_VERSION="test"),
        user_gui=SimpleNamespace(QMessageBox=SimpleNamespace(warning=Mock()), runner=SimpleNamespace(legacy=SimpleNamespace(
            MainWindow=SimpleNamespace(_done=cleanup)))),
    )
    for name in ("_attach_existing_run_after_prepare", "_ensure_attached_run_monitoring", "_apply_located_run", "_adopt_located_status"):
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
            _located_status_run_id=None, _render_runner_status=Mock(),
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


    def test_direct_status_discovery_uses_same_explicit_status_as_preflight(self):
        self.assertTrue(self.gui._apply_located_run({"ok": True, "run_id": "run-123"}))
        self.gui._run_runner.assert_called_once_with("runner-status", "status", "--run-id", "run-123")
        self.assertFalse(self.gui._runner_autostart_after_prepare)
        self.assertIsNone(self.gui._runner_prepared_manifest)

    def test_invalid_discovery_never_starts_or_reads_another_run(self):
        for result in (None, {}, {"ok": True, "run_id": "../bad"}, {"ok": True, "run_id": ".."},
                       {"ok": False, "run_id": "run-123"}):
            self.assertFalse(self.gui._apply_located_run(result))
        self.gui._run_runner.assert_not_called()

    def test_cli_has_read_only_discovery_command(self):
        from updater.dtu_ota.cli import build_parser, main
        from unittest.mock import patch
        from contextlib import redirect_stdout
        from io import StringIO
        self.assertEqual(build_parser().parse_args(["current-id"]).command, "current-id")
        with patch("sys.argv", ["cli", "current-id"]), patch("updater.dtu_ota.cli.DtuOtaClient") as client:
            client.return_value.current_run_id.return_value = "run-123"
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(), 0)
            self.assertEqual(json.loads(output.getvalue()), {"ok": True, "run_id": "run-123"})
            client.return_value.status.assert_not_called()
            client.return_value.prepare.assert_not_called()
            client.return_value.start.assert_not_called()


    def test_direct_status_reply_adopts_lifecycle_and_calls_renderer(self):
        self.gui._apply_located_run({"ok": True, "run_id": "run-123"})
        status = dict(schema="foxair-dtu-ota-run-v1", run_id="run-123",
                      state="running", terminal=False, phase="recovery-required")
        self.assertTrue(self.gui._adopt_located_status(0, json.dumps(status)))
        self.assertTrue(self.gui._runner_active)
        self.assertEqual(self.gui._runner_run_id, "run-123")
        self.gui._runner_timer.start.assert_called_once()
        self.gui._render_runner_status.assert_called_once_with(status)
        self.assertIsNone(self.gui._located_status_run_id)

    def test_mismatched_response_does_not_attach(self):
        self.gui._located_status_run_id = "run-123"
        self.assertFalse(self.gui._adopt_located_status(0, json.dumps(dict(
            schema="foxair-dtu-ota-run-v1", run_id="other",
            state="running", terminal=False))))
        self.gui._render_runner_status.assert_not_called()

    def test_renderer_failure_is_logged_instead_of_silent_exit(self):
        self.gui._located_status_run_id = "run-123"
        self.gui._render_runner_status.side_effect = RuntimeError("test renderer")
        status = dict(schema="foxair-dtu-ota-run-v1", run_id="run-123",
                      state="running", terminal=False, phase="recovery-required")
        self.assertFalse(self.gui._adopt_located_status(0, json.dumps(status)))
        self.assertTrue(self.gui._runner_active)
        self.assertTrue(any("test renderer" in str(call) for call in self.gui._log.call_args_list))
