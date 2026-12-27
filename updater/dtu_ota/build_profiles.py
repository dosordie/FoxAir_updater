"""Exact, read-only identification of known PHNIX LTE-DTU service builds.

The manufacturer-visible V1.0/V1.2 string is NOT an integrity identifier.
Only a full SHA256 of /data/phnixIot4G selects a build. V1.0 and V1.2
have separately pinned, version-specific runtime hooks and supervisors.

This module never attaches GDB, writes device files, or performs OTA.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


SERVICE_PATH = "/data/phnixIot4G"

# The vendor watchdog /data/helloworld counts every "ps aux" line containing
# the service name and runs "killall -9" on the service when it sees more than
# two. An adb shell command that spells the name out is counted as well: once
# for its shell, once per forked subshell and once per child with the name in
# its arguments. Longer read-only commands therefore build the name at runtime
# and never pass it to a child process. Works for V1.0 and V1.2 alike.
SERVICE_NAME_SH = 'S=phnixIot; S="${S}4G"'
SERVICE_SHA256_COMMAND = (
    SERVICE_NAME_SH + "; sha256sum 2>/dev/null < \"/data/$S\" | awk '{print $1}'"
)
_SHA256_RE = re.compile(r"^[a-fA-F0-9]{64}$")


@dataclass(frozen=True)
class DtuBuildProfile:
    key: str
    software_version: str
    service_sha256: str
    elf_build_id: str
    service_size: int
    ota_enabled: bool
    hook_filename: str | None
    # These addresses are for the build-specific runtime readiness probes.
    dtu_run_step: int
    dtu_sta: int
    board_ota_step: int
    uart_send_flag: int
    has_statistics_file: bool
    # v0.5.5: C544 handler fields (otaDeviceInfo+0x235/+0x23E), written only
    # by board_softcode_ver_handle, zero at process start (RE 76731be 13.2).
    board_software_code: int = 0
    board_software_version: int = 0


V12 = DtuBuildProfile(
    key="lte-v1.2-af4dcae1",
    software_version="V1.2",
    service_sha256="7c573431f0a67620d473419644a83a4f4dc04b8a91bde5923c74a63ba1eaedb7",
    elf_build_id="af4dcae12639bedce833ee5efa5da009777b6319",
    service_size=747440,
    ota_enabled=True,
    hook_filename="phnix_ota_runtime_hook",
    dtu_run_step=0x98903,
    dtu_sta=0x98904,
    board_ota_step=0x98A94,
    uart_send_flag=0x930DC,
    has_statistics_file=True,
    board_software_code=0x935E1,
    board_software_version=0x935EA,
)

V10 = DtuBuildProfile(
    key="lte-v1.0-d25ea21f",
    software_version="V1.0",
    service_sha256="57b415b0143f598e81bccb9d5d5c4ee848df817b79dc1493c3cfdb6d8c96409c",
    elf_build_id="d25ea21f8c4edc95c820c570da4a3399d8bd1cbc",
    service_size=745772,
    ota_enabled=True,
    hook_filename="phnix_ota_runtime_hook_v10",
    dtu_run_step=0x129189,
    dtu_sta=0x12918A,
    board_ota_step=0x1292FC,
    uart_send_flag=0xA0728,
    has_statistics_file=False,
    board_software_code=0xA0C7D,
    board_software_version=0xA0C86,
)

KNOWN_BUILDS = (V12, V10)


class DtuBuildIdentificationError(ValueError):
    """The DTU binary cannot be identified as an exact known build."""


def lookup_build(sha256: str) -> DtuBuildProfile:
    digest = sha256.strip().lower()
    if not _SHA256_RE.fullmatch(digest):
        raise DtuBuildIdentificationError(
            "DTU-Service-SHA256 konnte nicht sicher ausgelesen werden; kein OTA gestartet."
        )
    for profile in KNOWN_BUILDS:
        if profile.service_sha256 == digest:
            return profile
    raise DtuBuildIdentificationError(
        "Unbekannter phnixIot4G-Build (SHA256 "
        + digest + "); kein OTA gestartet. Bitte Diagnose sichern."
    )


def identify_adb(adb) -> DtuBuildProfile:
    """Only read the already-installed service hash over ADB.

    The caller must pin the result in its package; the DTU-side supervisor
    independently verifies the on-device hash again before an OTA run.
    """
    raw = adb.shell(SERVICE_SHA256_COMMAND)
    return lookup_build(raw.strip())


def describe_build(profile: DtuBuildProfile) -> dict:
    return {
        "build": profile.key,
        "dtu_software_version": profile.software_version,
        "sha256": profile.service_sha256,
        "elf_build_id": profile.elf_build_id,
        "service_size": profile.service_size,
        "ota_enabled": profile.ota_enabled,
        "ota_status": "supported" if profile.ota_enabled else "blocked",
        "reason": "",
    }
