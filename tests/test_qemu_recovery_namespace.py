"""Recovery controls must see the same QEMU MQTT/GDB sockets as the runner."""
import unittest
from tools.testvm.fake_adb.qemu_permissive_backend import _autonomous_namespace_command


class RecoveryNamespaceTests(unittest.TestCase):
    def test_run_and_recovery_controls_use_the_dtu_namespace(self):
        for action in ('run', 'recover-communication', 'reboot-check', 'reboot-complete'):
            with self.subTest(action=action):
                self.assertTrue(_autonomous_namespace_command(
                    f'SH=/bin/sh; "$SH" \'/data/foxair_ota_runner/runs/test/payload/dtu_ota_supervisor.sh\' {action} test'
                ))

    def test_readonly_and_unrelated_commands_stay_on_host(self):
        for command in ('netstat -ntp', 'echo run',
                        '/data/run/dtu_ota_supervisor.sh classify test',
                        '/data/run/dtu_ota_supervisor.sh preflight test',
                        '/data/run/dtu_ota_supervisor.sh run-unknown test',
                        '/data/dtu_ota_supervisor.sh.old run test'):
            with self.subTest(command=command):
                self.assertFalse(_autonomous_namespace_command(command))
