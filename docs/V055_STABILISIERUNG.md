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

- Das Aufräumen eines per Host abgeschlossenen v0.5.4-Laufs ist inzwischen
  gelöst, siehe „Nachtrag: Aufräumen …“ unten.
- Nur auf echter Hardware prüfbar: Prozessprüfung mit der originalen
  DTU-Shell, Watchdog/MQTT der Betriebsanzeige, RAM-Version unter V1.0,
  Board-Fenster nach einem echten DTU-Neustart.

## Nachtrag: Aufräumen vom Host aufgelöster Läufe

Ein Supervisor, der in einem älteren Lauf festgeschrieben ist (v0.5.4), kennt
die Ergebnisse `mainboard-success` und `discarded` nicht und verweigert das
Aufräumen. Der bestehende Host-Weg für verworfene Läufe
(`cleanup_discarded`) ist deshalb zu `cleanup_host_resolved` erweitert, der
alte Name bleibt erhalten. `client.cleanup` nimmt ihn automatisch für alle
Läufe mit `resolved_by` = `host-complete` oder `host-discard`. Eine neue
Bedienung gibt es nicht, der normale Ablauf „Bestätigen und aufräumen“ bleibt.

Aufgeräumt wird nur, wenn alles passt:

- Status abgeschlossen; Ergebnis, `resolved_by` und `resolution.json` (Aktion,
  Lauf) passen zueinander.
- Der Lauf ist bestätigt (`acknowledged`, wie beim Supervisor).
- Kein Runner des Laufs läuft, und der Lauf hält die Update-Sperre nicht.

Entfernt werden nur das Laufverzeichnis und ein auf diesen Lauf zeigendes
`last_run_id`. OTA_INFO bleibt unberührt.

Tests: Unit-Tests für abgeschlossene und verworfene Läufe (ohne Bestätigung
abgelehnt, falsche `resolution.json` abgelehnt, nicht vom Host aufgelöster
Lauf abgelehnt, Routing im Client). Lab V1.2: v0.5.4-Lauf mit Hook-Abbruch
nach C36E 3, späte C36E 5, Abschluss mit RAM-Version (neuer Prozess).
Aufräumen vor der Bestätigung wurde abgelehnt, danach wurde der Lauf entfernt.
`last_run_id` wurde entfernt, der OTA_INFO-Hash blieb unverändert.

## Nachtrag: Absicherung der RAM-Adressen der Bereitschaftsprüfung

Seit v0.5.4 prüft der Supervisor vor dem Hook-Start vier Werte
(Laufschritt 11, DTU-Status 4, Board-Schritt 12, UART-Sendeflag 0). Diese
Werte wurden im Feldlauf vom 12.12. auf echter V1.2-Hardware passiert. Neu in
v0.5.5 sind der frühe Preflight (Code 144) und fünf Leerlauf-Flags.

### Statisch (beide Binaries, ELF mit Symbolen, nicht PIE)

| Prüfwert | V1.2 | V1.0 | Zugriffe (gleiche Funktionen in V1.0 und V1.2) |
|---|---|---|---|
| Laufschritt | `app+7` | `app+9` | `get/set_dtu_run_step` |
| DTU-Status | `app+8` | `app+10` | `get/set_dtu_sta` |
| Board-Schritt | `ota_info+0x18` | `ota_info+0x18` | `get/set_board_ota_step` |
| UART-Sendeflag | `isSendFlag` | `isSendFlag` | – |
| Leerlauf | `ota_info+0x00` | `ota_info+0x00` | DTU-/Board-OTA-Handler (`down_dtu_ota_url_handle`, `board_is_allow_upg_handle`, `dtu_upgrade_pro` …) |
| Leerlauf | `ota_info+0x0A` | `ota_info+0x0A` | `dev_otavercode_compare`, `down_board_ota_url_handle` |
| Leerlauf | `ota_info+0x16` | `ota_info+0x16` | `board_is_allow_upg_handle`, `board_updata_bin_handle`, `dtu_upgrade_pro` … |
| Leerlauf | `app+0`, `app+1` | `app+2`, `app+3` | `board_is_allow_upg_handle`, `dtu_upgrade_pro`, `board_softcode_ver_handle` … |

Die `app`-Struktur ist in V1.0 kleiner (84 statt 112 Byte), und die ersten
Felder sind um 2 Byte verschoben. Alle Adressen treffen in beiden Versionen
Felder, die von denselben benannten Funktionen gelesen und geschrieben werden
(Auswertung der `movw/movt`-Zugriffe in der Disassemblierung). Die
Identitätsfelder für C544 liegen in beiden bei `otaDeviceInfo+0x235/+0x23E`.

### Dynamisch (originaler Cloud-OTA im Lab, ohne GDB-Stopp, ohne künstliche Werte)

`foxair-fake-adbctl native-ota V1.2` und `V1.0`, kompletter V3.4-Transfer
(289806 Byte, C36E 3/5 bestätigt). Die neun Werte wurden während des Laufs
alle 0,3 s nur lesend mitgeschrieben. Beide Versionen verhielten sich gleich:

1. Start: Laufschritt 0→4→5→7→11, DTU-Status 2→3→4, Board-Schritt 0→12.
   Danach stand das Leerlauf-Tupel aus eigener Initialisierung des Dienstes
   (11/4/12/0, alle Flags 0).
2. OTA-Angebot: `ota_info+0x16` 0→2, dann 1; Board-Schritt 12→6; das
   UART-Sendeflag wechselt während der Übertragung ständig.
3. Ende: Board-Schritt zurück auf 12; `ota_info+0x16` erst etwa 15–18 s später
   wieder 0. Erst ab dann meldet die Prüfung „bereit“.

`ota_info+0x00/+0x0A` und `app+0/+1` (V1.0 `+2/+3`) blieben in diesem
Board-OTA durchgehend 0. Sie gehören laut statischer Analyse zum DTU-eigenen
OTA bzw. zur Zulassungsantwort des Boards und waren hier nicht aktiv. Für
sie gilt nur der statische Nachweis.

Ergebnis: Die Adressen stimmen in beiden Versionen, und die Werte haben im
Ruhezustand die erwarteten Leerlaufwerte. Während eines Board-OTA meldet die
Prüfung zuverlässig „nicht bereit“. Auf echter Hardware bleibt nur zu
bestätigen, dass der Ruhezustand dort genauso aussieht. Liefe das schief,
würde nichts starten (Code 144).
