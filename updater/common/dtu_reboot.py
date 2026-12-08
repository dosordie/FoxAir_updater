"""Explicit reboot of one selected DTU, with target-side OTA completion guards."""
import re
import subprocess
import time

from updater.common.adb_transport import AdbClient
from updater.dtu_ota.build_profiles import lookup_build


BOOT_ID = "cat /proc/sys/kernel/random/boot_id"
REBOOT_IDLE = """
lock=/tmp/foxair-dtu-reboot.lock
mkdir "$lock" || exit 71
trap 'rmdir "$lock"' EXIT
test ! -e /data/foxair_ota_runner/active.lock || exit 72
test -r /proc/sys/kernel/random/boot_id || exit 73
for flag in run.active injection-started transfer-started original-service-owns; do
    test ! -e "/tmp/phnix_ota_hook/$flag" || exit 72
done
command -v reboot >/dev/null || exit 74
echo FOXAIR_REBOOT_REQUESTED
reboot || exit 75
# Keep the reservation until the reboot takes effect.
sleep 30
exit 76
"""


def completion_reboot_script(run_id):
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,96}", run_id):
        raise ValueError("invalid OTA run ID")
    # This executes AFTER acquiring the same reservation used by the idle path.
    # The supervisor verifies its own package, boot, live process and events.
    check = (
        'SH=/system/bin/sh; test -x "$SH" || SH=/bin/sh\n'
        f'"$SH" /data/foxair_ota_runner/runs/{run_id}/payload/dtu_ota_supervisor.sh '
        f'reboot-check {run_id} || exit 72'
    )
    start = REBOOT_IDLE.index('test ! -e /data/foxair_ota_runner/active.lock')
    end = REBOOT_IDLE.index('command -v reboot')
    return REBOOT_IDLE[:start] + check + "\n" + REBOOT_IDLE[end:]


def reboot_idle_dtu(executable, env, serial=None, *, run_id=None):
    transport = AdbClient(executable, env=env)

    def call(client, *args, timeout=8):
        return subprocess.run(
            [*client.base, *args], env=client.env, capture_output=True,
            text=True, timeout=timeout, creationflags=client._creationflags(),
        )

    devices = call(transport, "devices")
    online = []
    for line in devices.stdout.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 2 and fields[1] == "device":
            online.append(fields[0])
    if devices.returncode or (serial not in online if serial else len(online) != 1):
        raise RuntimeError("Die ausgewählte DTU muss eindeutig per ADB erreichbar sein.")
    client = AdbClient(executable, serial=serial or online[0], env=env)
    firmware = call(client, "shell", "sha256sum /data/phnixIot4G | awk '{print $1}'")
    expected_profile = lookup_build(firmware.stdout.strip() if firmware.returncode == 0 else "")
    before = call(client, "shell", BOOT_ID).stdout.strip()
    if not valid_boot_id(before):
        raise RuntimeError("Boot-ID des LTE-Modems konnte nicht gelesen werden.")

    try:
        script = completion_reboot_script(run_id) if run_id else REBOOT_IDLE
        request = call(client, "shell", script, timeout=30 if run_id else 8)
    except subprocess.TimeoutExpired as error:
        output = error.stdout or b""
        requested = b"FOXAIR_REBOOT_REQUESTED" in output if isinstance(output, bytes) else "FOXAIR_REBOOT_REQUESTED" in output
    else:
        requested = "FOXAIR_REBOOT_REQUESTED" in request.stdout.splitlines()
        if request.returncode in (71, 72, 73, 74, 75, 76):
            raise RuntimeError("Neustart gesperrt oder fehlgeschlagen. Bitte Updatezustand und ADB prüfen.")
    if not requested:
        raise RuntimeError("Neustartanforderung konnte nicht bestätigt werden.")

    deadline = time.monotonic() + 120
    observed_boot = None
    while time.monotonic() < deadline:
        time.sleep(2)
        try:
            boot = call(client, "shell", BOOT_ID).stdout.strip()
            if valid_boot_id(boot) and boot != before:
                if observed_boot is not None and boot != observed_boot:
                    raise RuntimeError("Ein weiterer unerwarteter DTU-Neustart wurde erkannt; Abschluss bleibt ungeklärt.")
                observed_boot = boot
                status = call(client, "shell", """
pids=$(pidof phnixIot4G) || exit 1
set -- $pids
test "$#" = 1 || exit 1
test "$(readlink /proc/$1/exe)" = /data/phnixIot4G || exit 1
awk '/^State:/ {s=$2} /^TracerPid:/ {t=$2} END {exit !(s ~ /^[RSDI]$/ && t == 0)}' /proc/$1/status
""")
                if status.returncode == 0:
                    firmware = call(client, "shell", "sha256sum /data/phnixIot4G | awk '{print $1}'")
                    if firmware.returncode != 0 or firmware.stdout.strip().lower() != expected_profile.service_sha256:
                        raise RuntimeError("PHNIX-Programmdatei nach dem Neustart stimmt nicht mit dem geprüften Build überein.")
                    if firmware.returncode == 0 and firmware.stdout.strip().lower() == expected_profile.service_sha256:
                        if run_id:
                            finish = call(client, "shell",
                                'SH=/system/bin/sh; test -x "$SH" || SH=/bin/sh; '
                                f'"$SH" /data/foxair_ota_runner/runs/{run_id}/payload/dtu_ota_supervisor.sh '
                                f'reboot-complete {run_id}', timeout=65)
                            if finish.returncode != 0:
                                raise RuntimeError(
                                    "Neue Boot-ID und PHNIX-Dienst bestätigt. Frische Mainboard-Version "
                                    "oder Kommunikation noch nicht bestätigt; ursprünglicher Lauf und Daten bleiben erhalten. "
                                    "Kein neues Update starten; Diagnose und Display prüfen."
                                )
                            return "LTE-Modem neu gestartet; Mainboard-Version und Kommunikation bestätigt. Ursprünglicher Updatevorgang abgeschlossen."
                        return "LTE-Modem neu gestartet. ADB und PHNIX-Dienst sind wieder erreichbar."
        except subprocess.TimeoutExpired:
            continue
    raise RuntimeError("Neue Boot-ID und laufender PHNIX-Dienst konnten nicht bestätigt werden.")


def valid_boot_id(value):
    return re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value) is not None
