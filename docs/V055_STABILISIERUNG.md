# v0.5.5 – Stabilisierung vor den Hardwaretests

Stand: 13. Dezember 2026, Basis `work` ef50a7a.

Ziel: v0.5.5 für reale Hardwaretests stabilisieren. Architektur unverändert,
keine neuen Funktionen, OTA_INFO wird nirgends geschrieben (nur gelesen).

## Änderungen

### 1. Shell-Kompatibilität (beide Supervisoren, Host-Prüfungen)

`hook_process_running()` enthielt ein `case` innerhalb von `$( … )`. Ältere
Shells (bash 3.2, das macOS-`sh` der CI) können das nicht parsen
(`unexpected token ';;'`). Die Argumentprüfung steht jetzt in der eigenen
Funktion `hook_argv_is_hook()` und wird über eine Pipe aufgerufen; im Payload
steht kein `case` mehr in einer Befehlssubstitution. Gleiche Regel auf dem Host
(`foxair_kind` in `run_resolution.py`).

Regel: Ein Prozess zählt nur dann als Hook (bzw. Runner, gdb, lokaler
OTA-httpd), wenn das erste Argument, das kein Interpreter ist (`sh`, `busybox`,
`qemu-*` …), die jeweilige Datei bzw. das Programm ist. Befehlszeilen, die einen
Namen nur erwähnen (`sh -c "…"`, `cat`/`tail` auf die Datei), zählen nicht.

### 2. „Lauf verwerfen“

- Gesperrt, solange die Übertragung begonnen hat (`transfer_started` oder
  `c5a8_sent`), kein Endnachweis vorliegt (C36E 5 oder C544-Ersatz) und das
  Board-Zeitfenster von 15 Minuten (wie `board_completion_timeout` im
  Supervisor) noch nicht abgelaufen ist.
- Beginn des Fensters ist der letzte nachgewiesene Transferfortschritt:
  `last_transfer_uptime` des Supervisors, aber nur im Boot des Laufs und nur,
  solange OTA_INFO noch die vom Lauf erfasste Transferposition zeigt
  (Abweichung höchstens ein Block). Gerechnet wird ausschließlich mit der
  monotonen Uptime des aktuellen Boots, nie mit der DTU-Uhrzeit (1980).
- Ist das nicht zuverlässig möglich (anderer Boot, fehlende Werte, OTA_INFO
  unlesbar oder verändert), beginnt beim ersten Prüfen eine neue konservative
  Frist von 15 Minuten. Sie wird im Laufverzeichnis als
  `discard-wait` (Boot, Uptime, OTA_INFO-Zähler) gemerkt und beginnt neu bei
  einem Neustart oder wenn sich die OTA_INFO-Zähler ändern. Ein Anker „aus der
  Zukunft“ (Uptime nach Neustart) wird verworfen. So gibt es weder eine
  vorzeitige Freigabe noch eine dauerhafte Sperre.
- Aus `cleanup.safety_snapshot` ist die Prozessprüfung übernommen: kein gdb,
  kein Hook, kein Runner und kein lokaler OTA-httpd eines anderen Laufs.
  Legacy-Marker und abgebrochene Übertragungen blockieren dagegen nicht
  pauschal, denn genau diese Fälle soll „Verwerfen“ auflösen.

### 3. Race Conditions (`run_resolution.py`)

- Status-Hash: wird beim Lesen gebildet (Hash vor und nach dem Lesen muss
  gleich sein) und unter dem Kontroll-Lock gegen genau diesen Inhalt geprüft.
- Eindeutige Staging-Dateien je Aktion (`.resolve-status.<tag>.json`,
  `.resolve-record.<tag>.json`, `.resolve.<tag>.sh`); fremde Dateien werden
  weder benutzt noch gelöscht.
- Kontroll-Lock: gleiches Protokoll wie `control_lock_acquire()` der
  Supervisoren (Besitzer „pid:ticks boot“, Abräumen nur mit `control.lock.reap`
  und nur bei nachweislich verschwundenem Besitzer); Freigabe nur, wenn der
  Lock noch dem eigenen Prozess gehört.
- Unmittelbar vor der Freigabe, unter dem Lock: Boot, Status-, Paket- und
  C36E-Historien-Hash, bei „Verwerfen“ zusätzlich die OTA_INFO-Zähler, dann
  Sperre/Runner, Prozessprüfung (beide Aktionen), TracerPid des Dienstes und
  Archivierung veralteter Hook-Marker.

### 4. DTU-Betriebsanzeige

`dtu_operation_restored()` verlangt zusätzlich mindestens einen laufenden
PHNIX-Watchdog und eine bestehende MQTT-Verbindung des Dienstes (gleiche
netstat-Prüfung wie der Supervisor). Im QEMU-Lab gilt wie im Supervisor die
Ausnahme über `/data/phnixIot4G.tls-lab`. Die Anzeige beeinflusst den
Mainboard-Nachweis nicht.

### 5. Versionswiderspruch

Meldet ein nach der Übertragung frisch gestarteter Dienst (neuer Boot oder neuer
Prozess) eine andere Boardversion als das Ziel, ist die Display-Bestätigung
gesperrt (`ram_conflict`). Die Display-Eingabe bleibt nur Rückfall, wenn kein
zuverlässiger RAM-Wert vorliegt (kein RAM-Lesen möglich oder alter Prozess).

## Testergebnisse

### Automatisch

- Alle Testmodule auf Linux (Lab-VM): 436 Tests, alle grün (1 übersprungen).
  Neu: Board-Fenster (Neustart, OTA_INFO-Fortschritt, unlesbares OTA_INFO,
  Anker „aus der Zukunft“, 1980-Uhr ohne Einfluss), OTA_INFO-Änderung unter dem
  Lock, Prozessprüfung erneut unter dem Lock, fremder Runner, eindeutige
  Staging-Dateien, an den bewerteten Inhalt gebundener Status-Hash,
  `.reap`-Protokoll, RAM-/Display-Widerspruch, Betriebsanzeige (Watchdog/MQTT),
  echte Prozesse vs. bloße Namensnennung.
- `sh -n` aller Payload-Skripte mit dash, bash 5, busybox und ARM-busybox: ok.
  bash 3.2 (macOS) ist lokal nicht verfügbar; im Payload steht kein `case` mehr
  in einer Befehlssubstitution. Bestätigung durch die CI steht aus.
- Hook-Erkennung zusätzlich mit ARM-busybox auf nachgebauten Prozesslisten:
  `sh <hook>`, `busybox sh <hook>`, qemu-Wrapper, Direktaufruf, cmdline ohne
  NUL am Ende erkannt; `sh -c "…"`, `cat`/`tail` der Datei, Hookpfad als
  späteres Argument und Supervisor nicht erkannt.

### Simulator (QEMU-Lab, V1.2 und V1.0)

| Fall | V1.2 | V1.0 |
|---|---|---|
| Regulärer Lauf Variante B | success | success |
| Hook nach C36E 3 beendet, C36E 5 kommt später (ohne Statusabruf bewertet) | `c36e5` | `c36e5` |
| Dienstneustart, Board bleibt V3.3: frisch abweichende RAM-Version | `ram_conflict`, Display-Abschluss abgelehnt | – (kein RAM-Lesen im Lab) |
| Dienstneustart mit Board 0045 | `c36e5-version` (neuer Prozess), Abschluss ok | – |
| Zwei parallele „Abschließen“ | eins ok, das andere „Status geändert“ | – |
| Abbruch bei Teilübertragung, „Verwerfen“ | im Fenster gesperrt (836 s Rest), nach Dienstneustart neue Frist (OTA_INFO verändert), nach Ablauf verworfen, Sperre frei | – |
| „Verwerfen“ mit Endnachweis C36E 5 | – | sofort möglich, ok |
| Preflight mit Markern: nur Namensnennung / echter Hook / nur Marker | prepared / Code 72 / archiviert | prepared / Code 72 / archiviert |
| Verwaister v0.5.4-Lauf (Hook nach C36E 3 beendet) | – | späte C36E 5 über die v0.5.4-`classify` erkannt, Abschluss per Display ok, Sperre frei |

Lab-Hinweise: Im Lab gilt die `tls-lab`-Ausnahme, Watchdog und MQTT der
Betriebsanzeige sind daher nur auf echter Hardware prüfbar. Die RAM-Version
ist im Lab für V1.0 nicht lesbar.

### Offene Punkte

- Ein per Host abgeschlossener v0.5.4-Lauf lässt sich nicht über seinen
  gepinnten v0.5.4-Supervisor aufräumen (`cleanup` kennt
  `mainboard-success` dort nicht). Das Laufverzeichnis bleibt mit der Diagnose
  liegen; die Sperre ist frei, neue Updates sind nicht blockiert. Unverändert
  gelassen (keine neue Funktion).
- Nur auf echter Hardware prüfbar: Prozessprüfung mit der originalen
  DTU-Shell, Watchdog/MQTT der Betriebsanzeige, RAM-Version unter V1.0,
  Board-Fenster nach einem echten DTU-Neustart.
