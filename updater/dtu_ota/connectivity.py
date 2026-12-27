"""Read-only check: did the LTE service ever reach its cloud since it started?

A regular OTA is handed over in the service's MQTT loop. That loop is entered
only after the first successful MQTT connection, so a DTU without mobile
service can never start a regular update. This module only explains that to the
user; it never decides whether an update may run.
"""
from __future__ import annotations

from updater.common.phnix_modem_info import (
    MQTT_INIT_SIGNAL_ADDRESS,
    SERVING_SYSTEM_ADDRESS,
    read_process_memory,
)

from .build_profiles import V12, DtuBuildProfile

CONNECTED = "connected"
NO_NETWORK = "no-network"  # not registered in a mobile network
NO_CLOUD = "no-cloud"  # registered, but no cloud connection (e.g. expired SIM)
UNKNOWN = "unknown"


def dtu_connection(adb, profile: DtuBuildProfile) -> str:
    """Return the cloud state of a running V1.2 service; never raises."""
    if profile != V12:
        return UNKNOWN  # the RAM addresses are verified for V1.2 only
    try:
        pids = adb.shell("pidof phnixIot4G", check=False).split()
        if len(pids) != 1 or not pids[0].isdigit():
            return UNKNOWN
        pid = int(pids[0])
        if any(read_process_memory(adb, pid, MQTT_INIT_SIGNAL_ADDRESS, 4)):
            return CONNECTED
        registration = read_process_memory(adb, pid, SERVING_SYSTEM_ADDRESS, 4)
    except Exception:  # a failed hint must never influence the update
        return UNKNOWN
    return NO_CLOUD if int.from_bytes(registration, "little") == 1 else NO_NETWORK
