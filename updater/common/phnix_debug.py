"""Read-only PHNIX ttyGS0 debug capture and diagnostic parsing.

This module deliberately has no dependency on the OTA controller.  Its events are
diagnostic facts only; callers must never use them to advance a safety state.
"""

from __future__ import annotations

import codecs
import re
import socket
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Protocol


PHNIX_USB_ID = r"USB\VID_1E0E&PID_9001&MI_04"

TRANSLATIONS = {
    "modbus校验失败": "Modbus-CRC-Prüfung des empfangenen Mainboard-Telegramms fehlgeschlagen.",
    "收到主板回复的pk，pk已存储，": "ProductKey-Antwort vom Mainboard empfangen; ProductKey ist bereits gespeichert, keine weitere Aktion erforderlich.",
    "收到主板回复的pk，检查是否已经存储pk": "ProductKey-Antwort vom Mainboard empfangen; gespeicherten ProductKey prüfen.",
    "================>主板升级指令": "Mainboard-OTA-/Update-Verarbeitung.",
    "DTU 发送给主板的固件包信息:": "DTU überträgt Firmwarepaketdaten an das Mainboard.",
    "升级包传输完成": "Firmwarepaket-Übertragung an das Mainboard abgeschlossen.",
    "推送数据成功<3>": "OTA-Status-/Fortschrittsmeldung erfolgreich übertragen.",
    "主板升级成功<5>": "Mainboard meldet Firmwareupdate erfolgreich.",
    "主板升级结束": "Mainboard-OTA-Ablauf beendet.",
    "FINISH推送完成，无需断电续传": "Kein fortzusetzender Mainboard-OTA-Zustand vorhanden; der Originaldienst meldet den aktuellen Firmwarestand an die Cloud.",
    "推送dtu软硬件代码版本号到芬尼云": "DTU Software-/Hardwareversion an PHNIX-Cloud melden.",
    "IOT_MQTT_CheckStateNormal = 1": "Aliyun/MQTT-Verbindung wird vom Originaldienst als normal erkannt.",
    "publish success, packet-id=": "MQTT Publish erfolgreich.",
    "重新获取sim卡iccid": "SIM-ICCID wird erneut abgefragt.",
    "获取sim卡iccid失败": "SIM-ICCID konnte nicht gelesen werden.",
    "重新获取sim卡imsi": "SIM-IMSI wird erneut abgefragt.",
    "获取sim卡imsi失败": "SIM-IMSI konnte nicht gelesen werden.",
    "上报服务器此轮升级失败": "PHNIX-Originaldienst meldet diese OTA-Runde dem Server als fehlgeschlagen/nicht durchgeführt.",
    "主板收到服务器新固件信息，回复允许升级": "Mainboard hat neue Firmwareinformationen erhalten und erlaubt das Update.",
    "主板允许升级": "Mainboard erlaubt das Firmwareupdate.",
    "board固件MD5校验正确！": "MD5-Prüfung der Mainboard-Firmware erfolgreich.",
    "获取IMEI": "IMEI wird ermittelt.",
    "重新采集WF": "WF-Information wird erneut abgefragt.",
    "等待获取主板productKey": "Warte auf ProductKey vom Mainboard.",
    "重新采集pk": "ProductKey wird erneut abgefragt.",
    "等待获取主板2deviceSecret": "Warte auf DeviceSecret-/Cloudzuordnung des Mainboards.",
}


@dataclass(frozen=True)
class DebugEvent:
    kind: str
    total: int | None = None
    current: int | None = None
    progress: float | None = None
    code: str | None = None
    bytes_read: int | None = None
    block_size: int | None = None
    manufacturer_success: bool = False
    terminal_success: bool = False  # Always false: controller state remains authoritative.


@dataclass
class SerialCompletionSequence:
    """Track the four diagnostic completion events for one local update generation."""

    generation: int
    position: int = 0

    @property
    def complete(self) -> bool:
        return self.position == 4

    def observe(self, event: DebugEvent | None, generation: int) -> bool:
        if event is None or generation != self.generation or self.position >= 4:
            return self.position == 4 and generation == self.generation
        expected = (
            ("transfer-complete", None),
            ("manufacturer-success", None),
            ("cloud-progress", "0053"),
            ("manufacturer-finished", None),
        )[self.position]
        if event.kind != expected[0]:
            return False
        if expected[1] is not None and not (
            event.code == expected[1] and event.progress == 100
        ):
            return False
        self.position += 1
        return self.complete


_TRANSFER = re.compile(r"tal_len:([0-9a-f]+),and:([0-9a-f]+)", re.I)
_BLOCK = re.compile(r"readCount\s*=\s*(\d+)\s+size\s*=\s*(\d+)", re.I)
_CMD_JSON = re.compile(
    r'["\']code["\']\s*:\s*["\'](00(?:43|53))["\'].*?["\']progress["\']\s*:\s*["\']?(\d{1,3})',
    re.I,
)
_CMD_PLAIN = re.compile(r"CMD_OTA.*?code\s*[=: ]+\s*(00(?:43|53)).*?progress\s*[=: ]+\s*(\d{1,3})", re.I)
_DOWNLOAD = re.compile(r"\bdownload\s+(\d{1,3})\s*%", re.I)
_FILE_LENGTH = re.compile(r"下载主板升级文件长度[:：]\s*([0-9A-Fa-fx]+)")
_FILE_OFFSET = re.compile(r"传输主板升级文件偏移[:：]\s*([0-9A-Fa-fx]+)")
_CHINESE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def parse_debug_line(line: str) -> DebugEvent | None:
    """Parse supplementary OTA diagnostics without ever producing terminal success."""
    match = _TRANSFER.search(line)
    if match:
        total, current = (int(value, 16) for value in match.groups())
        if total > 0 and 0 <= current <= total:
            return DebugEvent("transfer-progress", total, current, current * 100.0 / total)
        return None
    match = _DOWNLOAD.search(line)
    if match:
        progress = int(match.group(1))
        if 0 <= progress <= 100:
            return DebugEvent("lte-download-progress", progress=float(progress))
        return None
    match = _BLOCK.search(line)
    if match:
        read, size = map(int, match.groups())
        if 0 <= read <= size and size > 0:
            return DebugEvent("firmware-block", bytes_read=read, block_size=size)
        return None
    match = _CMD_JSON.search(line) or _CMD_PLAIN.search(line)
    if match:
        code, value = match.groups()
        progress = int(value)
        if 0 <= progress <= 100:
            return DebugEvent("cloud-progress", progress=float(progress), code=code)
        return None
    if "主板升级成功<5>" in line:
        return DebugEvent("manufacturer-success", manufacturer_success=True)
    if "升级包传输完成" in line:
        return DebugEvent("transfer-complete")
    if "主板升级结束" in line:
        return DebugEvent("manufacturer-finished")
    if "IOT_MQTT_CheckStateNormal = 1" in line:
        return DebugEvent("mqtt-normal")
    return None


def completion_events_for_line(line: str) -> list[DebugEvent]:
    """Return every ordered terminal-sequence diagnostic in one physical line."""
    found: list[tuple[int, DebugEvent]] = []
    for marker, kind in (
        ("升级包传输完成", "transfer-complete"),
        ("主板升级成功<5>", "manufacturer-success"),
        ("主板升级结束", "manufacturer-finished"),
    ):
        start = 0
        while (position := line.find(marker, start)) >= 0:
            found.append((position, DebugEvent(kind)))
            start = position + len(marker)
    for pattern in (_CMD_JSON, _CMD_PLAIN):
        for match in pattern.finditer(line):
            code, value = match.groups()
            if code == "0053" and int(value) == 100:
                found.append(
                    (match.start(), DebugEvent("cloud-progress", progress=100.0, code=code))
                )
    return [event for _position, event in sorted(found, key=lambda item: item[0])]


def translations_for(line: str) -> list[str]:
    """Return every distinct explanation found in one physical trace line."""
    matches: list[tuple[int, str]] = []
    for source, translation in TRANSLATIONS.items():
        if any(source != other and source in other and other in line for other in TRANSLATIONS):
            continue
        start = line.find(source)
        if start >= 0:
            matches.append((start, translation))
    for pattern, label in (
        (_FILE_LENGTH, "Mainboard-Firmwaredatei geladen / Dateilänge bestätigt: {value}."),
        (_FILE_OFFSET, "Mainboard-Firmwareübertragung startet/steht bei Offset {value}."),
    ):
        for match in pattern.finditer(line):
            matches.append((match.start(), label.format(value=match.group(1))))
    result: list[str] = []
    for _, translation in sorted(matches, key=lambda item: item[0]):
        if translation not in result:
            result.append(translation)
    if "publish success, packet-id=" in line:
        translation = TRANSLATIONS["publish success, packet-id="]
        if translation not in result:
            result.append(translation)
    return result


def translation_for(line: str) -> str | None:
    translations = translations_for(line)
    return translations[0] if translations else None


def explain_debug_line(line: str) -> str:
    translations = translations_for(line)
    event = parse_debug_line(line)
    if event and event.kind == "lte-download-progress":
        translations.append(f"LTE-DTU lädt Firmwaredatei: {event.progress:.0f} %.")
    if event and event.kind == "transfer-progress":
        translations.append(
            f"PHNIX-Debug: {event.current} / {event.total} Byte ({event.progress:.1f} %)."
        )
    if event and event.kind == "firmware-block":
        label = "Letzter Firmwareblock" if event.bytes_read != event.block_size else "Firmwareblock"
        translations.append(f"{label}: {event.bytes_read} Byte.")
    if not translations and _CHINESE.search(line):
        translations.append("[Noch keine deutsche Erläuterung vorhanden]")
    return line + "".join(f"\n        -> {item}" for item in dict.fromkeys(translations))


_KEY_VALUE = re.compile(
    r"(?i)(device[_-]?secret|devicesecret|iccid|ccid|imsi|imei|devicename|deviceid_03|"
    r"devicecode|device_code|productkey|product_key)"
    r"(\s*[=:]\s*|[\"']\s*:\s*[\"'])([^\s,;&\"'{}]+)"
)
_TOPIC = re.compile(r"(?i)(/(?:sys|ext|ota|device)/)([^\s\"']+)")
_PHNIX_TOPIC = re.compile(r"(?<![\w/])/(?!sys/|ext/|ota/|device/)([^/\s\"']+)/([^/\s\"']+)(/user(?:/[^\s\"']*)?)", re.I)
_ERROR_PAYLOAD = re.compile(
    r"(?i)(payload:\s*error:\s*0\s*,\s*18\s*,\s*)([^,\s]+)(\s*,\s*)([^,\s]+)"
)


def redact_debug_text(text: str) -> str:
    """Redact credentials and subscriber/device identifiers before fan-out."""
    def replace(match: re.Match[str]) -> str:
        key, separator, value = match.groups()
        replacement = "<REDACTED>" if "secret" in key.lower() else _partial_mask(value)
        return key + separator + replacement

    redacted = _KEY_VALUE.sub(replace, text)
    redacted = _ERROR_PAYLOAD.sub(
        lambda match: match.group(1) + "<REDACTED>" + match.group(3) + "<REDACTED>",
        redacted,
    )
    redacted = _TOPIC.sub(lambda m: m.group(1) + "<REDACTED>", redacted)
    return _PHNIX_TOPIC.sub(r"/<REDACTED>/<REDACTED>\3", redacted)


def _partial_mask(value: str) -> str:
    if len(value) <= 4:
        return "<REDACTED>"
    return value[:2] + "***" + value[-2:]


def resolve_phnix_debug_port(
    records: Iterable[dict[str, str]] | None = None,
    available_ports: Iterable[str] | None = None,
) -> str | None:
    """Resolve only the exact MI_04 interface; ambiguous matches are rejected."""
    if records is None:
        records = _windows_pnp_records()
    matches = {
        str(record.get("port", "")).upper()
        for record in records
        if PHNIX_USB_ID.lower() in str(record.get("instance_id", "")).lower()
        and re.fullmatch(r"COM\d+", str(record.get("port", "")), re.I)
    }
    if available_ports is not None:
        present = {str(port).upper() for port in available_ports}
        matches &= present
    return next(iter(matches)) if len(matches) == 1 else None


def _windows_pnp_records() -> list[dict[str, str]]:
    """Enumerate only currently present USB devices through Windows SetupAPI."""
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return []
    if not hasattr(ctypes, "WinDLL"):
        return []

    class SP_DEVINFO_DATA(ctypes.Structure):
        _fields_ = (
            ("cbSize", wintypes.DWORD),
            ("ClassGuid", ctypes.c_byte * 16),
            ("DevInst", wintypes.DWORD),
            ("Reserved", ctypes.c_void_p),
        )

    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    setupapi.SetupDiGetClassDevsW.argtypes = (
        ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD
    )
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiEnumDeviceInfo.argtypes = (
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)
    )
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(SP_DEVINFO_DATA),
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    setupapi.SetupDiOpenDevRegKey.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(SP_DEVINFO_DATA),
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    setupapi.SetupDiOpenDevRegKey.restype = ctypes.c_void_p
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = (ctypes.c_void_p,)
    advapi32.RegQueryValueExW.argtypes = (
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
    )
    advapi32.RegCloseKey.argtypes = (ctypes.c_void_p,)
    devices = setupapi.SetupDiGetClassDevsW(None, "USB", None, 0x02 | 0x04)  # PRESENT | ALLCLASSES
    invalid = ctypes.c_void_p(-1).value
    if devices in (None, invalid):
        return []
    records: list[dict[str, str]] = []
    try:
        index = 0
        while True:
            info = SP_DEVINFO_DATA()
            info.cbSize = ctypes.sizeof(info)
            if not setupapi.SetupDiEnumDeviceInfo(devices, index, ctypes.byref(info)):
                break
            index += 1
            needed = wintypes.DWORD()
            setupapi.SetupDiGetDeviceInstanceIdW(
                devices, ctypes.byref(info), None, 0, ctypes.byref(needed)
            )
            if not needed.value:
                continue
            instance = ctypes.create_unicode_buffer(needed.value)
            if not setupapi.SetupDiGetDeviceInstanceIdW(
                devices, ctypes.byref(info), instance, needed.value, None
            ) or PHNIX_USB_ID.lower() not in instance.value.lower():
                continue
            key = setupapi.SetupDiOpenDevRegKey(
                devices, ctypes.byref(info), 0x01, 0, 0x00000001, 0x00000001
            )  # DICS_FLAG_GLOBAL, DIREG_DEV, KEY_QUERY_VALUE
            if key in (None, invalid):
                continue
            try:
                kind = wintypes.DWORD()
                size = wintypes.DWORD(512)
                value = ctypes.create_unicode_buffer(256)
                if advapi32.RegQueryValueExW(
                    key,
                    "PortName",
                    None,
                    ctypes.byref(kind),
                    ctypes.cast(value, ctypes.c_void_p),
                    ctypes.byref(size),
                ) == 0:
                    records.append({"instance_id": instance.value, "port": value.value})
            finally:
                advapi32.RegCloseKey(key)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(devices)
    return records


def remote_debug_endpoint(host: str, adb_port: int) -> tuple[str, int]:
    port = int(adb_port) + 1
    if not host.strip() or not 1 <= port <= 65535:
        raise ValueError("Ungültiger Remote-PHNIX-Debug-Endpunkt")
    return host.strip(), port


class ReadSource(Protocol):
    description: str
    def read(self, size: int) -> bytes: ...
    def close(self) -> None: ...


class TcpDebugSource:
    def __init__(self, host: str, port: int, timeout: float = 1.0):
        self.description = f"Remote: {host}:{port}"
        self._socket = socket.create_connection((host, port), timeout=timeout)
        self._socket.settimeout(0.5)

    def read(self, size: int) -> bytes:
        try:
            data = self._socket.recv(size)
        except socket.timeout:
            return b""
        if data == b"":
            raise ConnectionError("TCP-Verbindung beendet")
        return data

    def close(self) -> None:
        self._socket.close()


class RepeatLimiter:
    """Drop identical trace lines that arrive in a flood.

    Without cloud the LTE service can repeat the same three lines thousands of
    times per second (it retries a status report without any pause). Passing
    them all on froze the GUI for minutes. Lines with an OTA meaning
    (parse_debug_line) are never dropped, and the dropped number is reported.
    """

    def __init__(self, limit: int = 5, window: float = 1.0,
                 clock: Callable[[], float] = time.monotonic):
        self._limit, self._window, self._clock = limit, window, clock
        self._started = clock()
        self._seen: dict[str, int] = {}
        self._dropped = 0

    def flush(self) -> str | None:
        """Start a new window when due; return a note about dropped lines."""
        now = self._clock()
        if now - self._started < self._window:
            return None
        dropped, self._dropped = self._dropped, 0
        self._started = now
        self._seen.clear()
        return f"[FoxAir Updater] {dropped} gleichlautende Zeilen ausgelassen" if dropped else None

    def drop(self, line: str) -> bool:
        """True for a line that was already passed on often in this window."""
        if self._seen.get(line, 0) < self._limit:
            return False
        self._dropped += 1
        return True

    def passed(self, line: str) -> None:
        self._seen[line] = self._seen.get(line, 0) + 1


class PhnixDebugCapture:
    """One physical reader shared by named, independently-lived consumers."""
    def __init__(
        self, source_factory: Callable[[], ReadSource], identity: str = "",
        *, reconnect_interval: float | None = None,
    ):
        self._factory = source_factory
        self.identity = identity
        self._source: ReadSource | None = None
        self._consumers: dict[str, Callable[[str, DebugEvent | None], None]] = {}
        self._status_consumers: dict[str, Callable[[str, str | None], None]] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._restart_requested = False
        self._reconnect_interval = reconnect_interval
        self.status = "Getrennt"
        self.last_error: str | None = None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._source is not None

    def add_consumer(self, name: str, callback: Callable[[str, DebugEvent | None], None]) -> bool:
        with self._lock:
            self._consumers[name] = callback
            if self._source is not None or (self._thread is not None and self._thread.is_alive()):
                if self._stop.is_set():
                    self._stop.clear()
                    self._restart_requested = True
                return True
            self._stop.clear()
            self.status = "Verbinde …"
            self._notify_status()
            self._thread = threading.Thread(target=self._read_loop, daemon=True, name="phnix-debug-reader")
            self._thread.start()
        return True

    def remove_consumer(self, name: str) -> None:
        with self._lock:
            self._consumers.pop(name, None)
            if not self._consumers:
                self._stop.set()

    def has_consumer(self, name: str) -> bool:
        with self._lock:
            return name in self._consumers

    def add_status_consumer(
        self,
        name: str,
        callback: Callable[[str, str | None], None],
        *,
        notify_initial: bool = True,
    ) -> None:
        with self._lock:
            self._status_consumers[name] = callback
            status, error = self.status, self.last_error
        if notify_initial:
            callback(status, error)

    def remove_status_consumer(self, name: str) -> None:
        with self._lock:
            self._status_consumers.pop(name, None)

    def _notify_status(self) -> None:
        with self._lock:
            callbacks = list(self._status_consumers.values())
            status, error = self.status, self.last_error
        for callback in callbacks:
            callback(status, error)

    def _deliver(self, line: str, event: DebugEvent | None) -> None:
        with self._lock:
            callbacks = list(self._consumers.values())
        for callback in callbacks:
            callback(line, event)

    def _read_loop(self) -> None:
        pending = ""
        # Incremental: a chunk may end in the middle of a Chinese character.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        limiter = RepeatLimiter()
        source = None
        try:
            source = self._factory()
            with self._lock:
                if self._stop.is_set() or not self._consumers:
                    return
                self._source = source
                self.status = "Verbunden"
                self.last_error = None
            self._notify_status()
            while True:
                with self._lock:
                    if self._stop.is_set():
                        break
                    # A reconnect that arrived before this stop check successfully
                    # kept the existing physical reader alive.
                    self._restart_requested = False
                chunk = source.read(8192)
                note = limiter.flush()
                if note:
                    self._deliver(note, None)
                if not chunk:
                    time.sleep(0.02)
                    continue
                pending += decoder.decode(chunk)
                if len(pending) > 1_048_576:
                    pending = pending[-1_048_576:]
                lines = pending.splitlines(keepends=True)
                pending = "" if not lines or lines[-1].endswith(("\r", "\n")) else lines.pop()
                for raw in lines:
                    original = raw.rstrip("\r\n")
                    if limiter.drop(original):
                        continue
                    event = parse_debug_line(original)
                    if event is None:
                        limiter.passed(original)
                    self._deliver(redact_debug_text(original), event)
        except Exception as error:
            self.last_error = str(error)
            self.status = "Verbindung beendet" if isinstance(error, ConnectionError) else "Verbindung fehlgeschlagen"
            self._notify_status()
            if self._reconnect_interval is not None:
                with self._lock:
                    reconnect = bool(self._consumers) and not self._stop.is_set()
                if reconnect:
                    time.sleep(self._reconnect_interval)
                    with self._lock:
                        self._restart_requested = bool(self._consumers) and not self._stop.is_set()
        finally:
            if source is not None:
                try:
                    source.close()
                except Exception:
                    pass
            with self._lock:
                if self._source is source:
                    self._source = None
                restart = self._restart_requested and bool(self._consumers)
                self._restart_requested = False
                if restart:
                    self._stop.clear()
                    self.status = "Verbinde …"
                    self._thread = threading.Thread(
                        target=self._read_loop, daemon=True, name="phnix-debug-reader"
                    )
                    self._thread.start()
                elif self.status == "Verbunden":
                    self.status = "Getrennt"
            self._notify_status()
