"""Execute the actual shim dispatcher with harmless native syscall recorders."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
import signal

SOURCE = Path(os.environ.get('FOXAIR_QEMU_SHIM_SOURCE', str(
    Path(__file__).resolve().parents[1] / 'tools/testvm/work_lab/qemu_system_shim.c'
)))


@unittest.skipUnless(os.name != 'nt' and shutil.which('cc'), 'native C compiler required')
class ShimCommandTests(unittest.TestCase):
    def test_signal_compat_is_explicit_and_does_not_hide_term_crashes(self):
        source = SOURCE.read_text().split('static int command_is(', 1)[0]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'signal.c'
            binary = Path(temp)/'signal'
            # Disposable test processes only, no modem or QEMU under test.
            path.write_text(source + '\nextern int raise(int); int main(int n, char **v) { (void)v; raise(n > 1 ? 15 : 8); return 0; }\n')
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', str(path), '-o', str(binary)], check=True, capture_output=True)
            import resource
            def no_core():
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            env = {**os.environ, 'FOXAIR_QEMU_SIGFPE_COMPAT': '0'}
            self.assertEqual(subprocess.run([str(binary)], env=env, preexec_fn=no_core).returncode, -signal.SIGFPE)
            env['FOXAIR_QEMU_SIGFPE_COMPAT'] = '1'
            self.assertEqual(subprocess.run([str(binary)], env=env, preexec_fn=no_core).returncode, 0)
            self.assertEqual(subprocess.run([str(binary), 'term'], env=env, preexec_fn=no_core).returncode, -signal.SIGTERM)

    def test_only_exact_original_mutations_touch_the_ota_files(self):
        source = SOURCE.read_text()
        # ARM svc wrappers are architecture-specific; execute the unchanged
        # dispatcher/classifier with recorders instead of filesystem syscalls.
        prefix = source.split('static long arm_syscall1(', 1)[0]
        dispatcher = 'int system(const char *command)' + source.split('int system(const char *command)', 1)[1]
        recorders = '''
static int removed = 0, truncated = 0;
static long arm_syscall1(long number, const char *name) { (void)number; (void)name; ++removed; return 0; }
static void truncate_ota_info(void) { ++truncated; }
'''
        main = '''
int main(void) {
    const char *readonly[] = {
        "du -h /data/phnixIot_device_OTA_INFO",
        "cat /data/phnixIot_device_OTA_INFO",
        "md5sum /cache/phnixIot_device_OTA",
        "echo /data/phnixIot_device_OTA_INFO",
        "rm -f /cache/phnixIot_device_OTA.backup",
        "true > /data/phnixIot_device_OTA_INFO.backup",
        "echo 1 > /sys/class/gpio/value"
    };
    unsigned int i;
    if (system(0) != 1) return 1;
    for (i=0; i<sizeof(readonly)/sizeof(readonly[0]); ++i)
        if (system(readonly[i]) != 0 || removed || truncated) return 2;
    system("rm -f /cache/phnixIot_device_OTA \\n");
    if (removed != 1 || truncated) return 3;
    system("\\ttrue > /data/phnixIot_device_OTA_INFO \\n");
    if (removed != 1 || truncated != 1) return 4;
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'test.c'
            binary = Path(temp)/'test'
            path.write_text(prefix + recorders + dispatcher + main)
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', str(path), '-o', str(binary)], check=True, capture_output=True)
            subprocess.run([str(binary)], check=True, timeout=3)
