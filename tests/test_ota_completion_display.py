import unittest

from updater.common.ota_completion_display import completion_display


class CompletionDisplayTests(unittest.TestCase):
    def test_full_transfer_alone_is_not_board_success(self):
        self.assertIsNone(completion_display({
            "progress": 100, "offset": 292986, "length": 292986,
            "c36e_status": 3, "board_ota_step": 12,
        }))

    def test_board_report_survives_cleanup_timeout(self):
        message = completion_display({
            "board_success_reported": True,
            "board_success_report_step": 12,
            "recovery": "required", "reason": "debugger_tracing_stalled",
            "terminal": False,
        })
        self.assertIn("erfolgreich", message["headline"])
        self.assertIn("Wiederherstellung", message["note"])
        self.assertEqual(message["version"], "noch nicht bestätigt")
        self.assertEqual(message["cleanup"], "noch nicht bestätigt")

    def test_report_and_version_do_not_imply_cleanup(self):
        message = completion_display({
            "board_success_reported": True, "target_version_confirmed": True,
        })
        self.assertEqual(message["version"], "bestätigt")
        self.assertEqual(message["cleanup"], "noch nicht bestätigt")
        self.assertIn("noch geprüft", message["note"])

    def test_confirmed_cleanup_does_not_infer_running_version(self):
        message = completion_display({
            "board_success_reported": True, "board_success_confirmed": True,
            "cleanup_confirmed": True, "terminal": True, "result_type": "success",
        })
        self.assertEqual(message["headline"], "Firmwareupdate erfolgreich abgeschlossen.")
        self.assertEqual(message["cleanup"], "bestätigt")
        self.assertEqual(message["version"], "noch nicht bestätigt")

    def test_guard_message_does_not_encourage_forced_restart(self):
        message = completion_display({"board_success_reported": True, "recovery": "required", "board_ota_step": 6})
        self.assertIn("keinen Neustart erzwingen", message["note"])
        self.assertIn("nicht automatisch", message["version_note"])
