# Issue 71 — Entwicklungsstand

Branch `work/issue-71-ota-watchdog`, Stand 09.12.2026 (`0.5.4-dev.14`). Aufbauend auf `e4ca33e`.
Historischer Entwicklungsbericht; die Abschnitte unten dokumentieren den jeweiligen Stand. Die Freigabe für v0.5.4 ist im letzten Abschnitt festgehalten.

## Freigabestand vor dev.14 (historisch)

Die C36E-Korrektur und die getrennte Mainboard-Erfolgsanzeige sind umgesetzt und
lokal getestet. Frische C544-Beobachtung, kooperativer GDB-Detach und ein aktiver
45-Minuten-Neustart sind als **Lab-Kandidaten** implementiert. Diese neuen
Debugger-/Recovery-Eingriffe sind auf physischer Hardware weiterhin gesperrt.
`completion_recovery_scope` ist dort `unvalidated`. Die Sperre gilt direkt in
beiden DTU-Supervisoren und im Versionsprobe-Helfer, zusätzlich zur GUI.

Die VM ist inzwischen wieder erreichbar. Die dynamische Abnahme läuft mit
isoliertem TCP-ADB (Seriennummer `foxair-vm`). Ein vollständiger V1.2-Lauf
`issue71-v12-success-02` endete mit `success`, C36E 5, Step 12 und bestätigtem
Cleanup. Die zuvor gestartete Gleichversion wurde erwartungsgemäß ohne
Firmwareblöcke abgelehnt. Die automatische Versionsbestätigung blieb beim ersten
V1.2-Lauf korrekt aus: der optionale Lab-Probe-Helfer startete wegen einer
mehrdeutigen Prozessauswahl nicht. Auch V1.0-Run `issue71-v10-success-01` ist inzwischen erfolgreich abgeschlossen:
287598/287598 Byte, C36E 1/2/3/5, Step 12, Detach und Cleanup bestätigt; laufende
Zielversion blieb separat unbestätigt. Das Protokoll liegt auf der VM unter
`/home/lte/issue71-22ea0fc/results/issue71-v10-success-01`. Die während des
Teiltransfers versuchten Idle- und aktiven Neustartpfade wurden beide verweigert.

Die Lab-Korrekturen wählen nur das echte QEMU-Executable (nicht `timeout` oder
`chroot`), unterstützen gepinnte `adb -s`-Abfragen und melden die neue Boardversion
erst nach quittiertem Status 5. Ein echter PTY-Protokolltest mit zwei vollständig
geprüften Blöcken bestätigt, dass davor weiterhin die alte Version zurückkommt.

Ein unabhängiger Wegwerf-ARM-Prozess zeigte: Remote-Ctrl-C/SIGINT an GDB allein
unterbricht den QEMU-User-Stub hier nicht zuverlässig. Ein labseitiger SIGTRAP-
Debuggerstop mit anschließendem Detach funktioniert; der Zielprozess läuft weiter.
Der QEMU-GDB-Wrapper bildet diesen Transportunterschied ausschließlich im Lab ab
und prüft zuvor QEMU-Executable, Prozess-Startzeit und den tatsächlich vom eigenen
GDB gehaltenen Loopback-Socket. Das ist keine Freigabe desselben Eingriffs für
physische Hardware. Die reale Runner-/Hook-Recovery bleibt weiterhin gesperrt.

Der reproduzierbare Probe liegt unter `devtools/issue71_gdb_interrupt_probe.py`.
`devtools/issue71_lab_campaign.py --observe RUN_ID` beobachtet über echtes
Loopback-TCP-ADB und sichert begrenzte Run-/RS485-/GDB-Nachweise unter `results/`,
bevor ein DTU-Versionswechsel die alten Simulatorläufe entfernen kann.

## Statusquellen und Mainboard-Erfolg

Die runlokale C36E-Ereignisdatei hat bei jedem Poll Vorrang vor dem älteren
`c36e_status` des Hook-Snapshots. Wiederholtes Polling ohne neue Ereignisse setzt
Status 5 deshalb nicht mehr auf Status 1 zurück. Der beim Ereignis beobachtete
Board-Step ist nicht automatisch der spätere aktuelle Step; nach einer
Erfolgsmeldung wird dieser separat aus dem laufenden Dienst gelesen.

`board_success_reported` erhält die Erfolgshistorie. Eine spätere abweichende
C36E-Meldung, etwa 6 nach 5, setzt dauerhaft `c36e_conflict`. Auch ein anschließendes
5 hebt den Widerspruch nicht auf. Die GUI zeigt ihn ausdrücklich an. Der strenge
Erfolgsabschluss und die aktive Recovery bleiben dann gesperrt. Eine verkürzte
Ereignisdatei wird ebenfalls als widersprüchlicher Nachweis behandelt.

Nach einem bereits protokollierten Abschluss-Timeout kann die vorhandene
Status-Klassifizierung verspätete Board-Ereignisse weiter aufnehmen. Das ist
rein lesende Beobachtung mit Statuspersistenz: kein Detach, kein Dienststart,
kein erneuter Flashstart und keine Lockfreigabe. Ein späterer Board-Erfolg ist
sichtbar, ersetzt aber keinen fehlenden Nachweis für den LTE-Abschluss.

Board-Meldung, bisherige strenge Erfolgsgrenze, laufende Zielversion und Cleanup
bleiben eigene Felder: `board_success_reported`, `board_success_confirmed`,
`target_version_confirmed`, `cleanup_confirmed`.

## Laufende Firmwareversion

Der Lab-Kandidat beobachtet nach dem Board-Abschluss eine **neue** Ausführung
des vorhandenen C544-Handlers. Er übernimmt dessen bereits dekodierten
26-Byte-Identifikationsblock. Die Auswertung prüft SSID, Softwarecode und interne
Version gegen das unveränderliche Paket. Der Nachweis liegt im Verzeichnis des
konkreten Runs und ist an die Boot-ID gebunden. Ein RAM-/Dateicache, 100 Prozent
Transfer oder C36E 5 allein bestätigen die Version nicht.

Die Beobachtung wartet höchstens 45 Sekunden; auf einen eigenen GDB-Interrupt
folgt eine zusätzliche kurze Exit-Prüfung. Bei unsicherem Detach bleiben Daten
und Lock erhalten. Ein gestarteter Probe-Debugger wird mit eigener PID und Logs
festgehalten. Dieser Pfad muss insbesondere auf beiden Symboltabellen und bei
fehlendem C544-Empfang noch im QEMU-Lab geprüft werden.

Ohne automatischen Nachweis bleibt der Hinweis auf die Displaykontrolle stehen.
Unter Erweitert kann der Benutzer die **aktuell abgelesene** Zielversion explizit
bestätigen. Der DTU-seitige Befehl akzeptiert ausschließlich die Paket-Zielversion
für den passenden, bereits abgeschlossenen Board-Lauf und dieselbe Boot-ID.
Quelle `display` ist von Quelle `C544` unterscheidbar. Nach einem Neustart zählt
der vorherige Versionsnachweis nicht mehr.

## Kontrollierte Kommunikations-Recovery

Der Lab-Kandidat erfordert eine runbezogene C36E-5-Historie ohne Widerspruch,
aktuellen Board-Step 12 und passende Transferdaten. OTA_INFO kann den Startoffset
des letzten Blocks behalten: höchstens der letzte 168-Byte-Block darf dadurch
rechnerisch fehlen; eine teilweise Übertragung erfüllt die Bedingungen nicht.
C36E 5 und Step 12 sind dabei zusätzliche zwingende Nachweise, kein Prozentwert.

Der Supervisor prüft eigenen Debugger, Skriptzuordnung und Tracer, sichert die
Diagnose, schreibt eine Detach-Anforderung und signalisiert ausschließlich diesen
Debugger mit SIGINT. Das GDB-Skript darf nach erkanntem Board-Erfolg detachieren.
Es gibt keinen neuen SIGKILL-/Dienstabbruch- oder automatischen Reboot-Fallback.
Nach bestätigtem Detach werden Watchdogs und eine optionale Cloud-Sperre
zurückgesetzt. Eine fehlende Bestätigung führt weiterhin zu Recovery mit Lock,
Firmware-Staging und Diagnose. Diese Behandlung ersetzt nicht die bisherige
strenge Erfolgsgrenze; Ergebnis `recovery-completed` / Phase
`communication-restored` wird getrennt angezeigt.

Für diesen Recovery-Abschluss wird eine zum PHNIX-Prozess gehörende etablierte
TCP-Verbindung auf MQTT-Port 1883 verlangt. Das ist ein Transportnachweis, keine
zusätzliche Cloud-Authentifizierungsprüfung. Bei einem regulären erfolgreichen
Update wurde die neue optionale Versionsbeobachtung nicht zur Pflicht gemacht;
die bestehenden Erfolgsbedingungen bleiben maßgeblich.

## Manueller LTE-Neustart

Der bestehende Button bleibt unter Erweitert neben dem PHNIX-Dienstneustart.
Ein inaktives Modem kann weiterhin über den bereits vorhandenen Idle-Pfad neu
starten. Aktive und unklare Läufe bleiben grundsätzlich gesperrt.

Der neue aktive Pfad ist vorerst ausschließlich für ein tatsächlich laufendes
QEMU-Lab vorgesehen: Lab-Marker **und** passende QEMU-Prozesskommandozeile sind
nötig. Die GUI benötigt zusätzlich mindestens 2700 Sekunden Gesamtupdatedauer
auf Basis der im selben Boot beobachteten Uptime, bestätigte Zielversion,
Board-Erfolg und Step 12 ohne C36E-Widerspruch sowie ausstehenden LTE-Abschluss.

Unmittelbar vor dem Reboot reserviert der Host auf der ausgewählten DTU den
Neustart gegen neue Runnerstarts. Der DTU-Supervisor prüft Paket-/Helfer-/Runner-
und Servicehash, Run-Lock, aktuelle Boot-ID, frischen Step 12, festgefahrenen
eigenen Tracer und unveränderte Ereigniszähler erneut. Zeit allein gibt nichts
frei. Promotion, Teilübertragung, neuer Status oder fremder Tracer sperren.

Nach dem Neustart werden die gepinnte ADB-Seriennummer, neue Boot-ID und genau ein
ungetracter Dienst mit unverändertem Build geprüft. Danach ruft der Host nur
`reboot-complete` für den **ursprünglichen** Run auf. Frische Zielversion,
Watchdogs und MQTT müssen den Abschluss bestätigen. Bei fehlendem Nachweis bleibt
der Run erhalten. Kein `prepare`, kein `start`, kein zweiter Flashvorgang.

## Bedienung der zusätzlichen Abschlussbefehle

Zusätzlich zu den vorhandenen CLI-Befehlen:

```sh
python3 updater/dtu_ota/cli.py --adb adb confirm-display --run-id RUN_ID --wire-version 0034
python3 updater/dtu_ota/cli.py --adb adb recover-communication --run-id RUN_ID
python3 updater/dtu_ota/cli.py --adb adb reboot-complete --run-id RUN_ID
```

Displaybestätigung erteilt keine pauschale Recovery-Freigabe. Die letzten beiden
Eingriffe bleiben außerhalb des QEMU-Labs gesperrt. `reboot-complete` startet das
Modem nicht neu, sondern prüft einen bereits autorisierten Neustart nach.
Ein aktiver Reboot wird über den bestehenden GUI-Button angefordert; es gibt
keinen ungeschützten neuen Reboot-CLI-Schalter.

## Prüfungen und noch offene Lab-Abnahme

Lokal wurden 325 Python-Tests unter WSL ausgeführt: 324 bestanden, einer
übersprungen (optionaler Original-V1.0-ELF-Test ohne konfigurierte lokale
Binärdatei). POSIX-Shellprüfung beider Payloads und Python-Kompilierung bestanden. Die ergänzten Shell-Fixtures führen beide getrennten
Supervisorimplementierungen aus. Geprüft sind wiederholtes Polling, Konflikte,
Statuspersistenz, verspätete Board-Ereignisse, frische/falsche/veraltete
Versionsnachweise und verweigerte Recovery bei Teilübertragung/Promotion.

Die 60-Sekunden-Grenze wird bei 59/60 Sekunden geprüft, die 900-Sekunden-Grenze
vor und bei Ablauf, die 2700-Sekunden-Grenze in der GUI-Logik **und im tatsächlichen
DTU-Shell-Guard** bei 2699/2700 Sekunden. Der Shell-Guard verwendet dabei isolierte
Prozess-/Ereignis-Fixtures; es findet kein echter Reboot statt. Gepinnte ADB-
Auswahl, Reconnect mit neuer Boot-ID und Abschluss desselben Runs sind mit
Transport-Fixtures geprüft. Die echte Windows-Oberfläche wurde mit Offscreen-Qt
initialisiert und ihre Buttonfreigaben geprüft.

Folgende dynamischen Szenarien bleiben für **V1.0 und V1.2** offen:

| Szenario | Noch erforderlicher Nachweis im QEMU-Lab |
| --- | --- |
| Regulärer Erfolg / Same-Version | Originaldienst bis zum verifizierten Abschluss, keine falsch-negativen Cleanup-Ergebnisse |
| Teiltransfer und Resume / Dienstabsturz | Originale Recovery-Sequenz und korrekter persistierter Fortschritt |
| USB-/ADB-Verlust | Weiterlauf ohne Host und korrekter Wiederanschluss |
| GDB-Stop nach C36E 5 / Step 12 | SIGINT, tatsächlicher Detach und verifizierte Kommunikation |
| Detach-Fehler | Lock, HTTP-Staging und Diagnose bleiben erhalten; kein Prozessabbruch |
| 100-%-Abschluss-Timeout / verspätete Meldungen | Board-Erfolg sichtbar, kein voreiliger Gesamterfolg |
| C36E 6 nach 5 | Historie bleibt, Konflikt sperrt Abschluss und Neustart |
| Idle-Reboot / gesperrter aktiver Reboot | Ursprünglicher Schutz bleibt wirksam |
| Berechtigt freigegebener aktiver Reboot | Neues Boot, frische C544-Version, Watchdogs, MQTT, Abschluss des alten Runs |
| Windows-GUI am Lab | Zeitablauf, Sperren, Meldungen und tatsächlicher Reconnect |

Für die Abnahme sind insbesondere die C544-Handlersymbole/Argumente, die
SIGINT-Semantik des verwendeten Batch-GDB und die MQTT-PID-Zuordnung unter QEMU
noch offen. Der QEMU-GDB-Stub hat nicht dieselbe Linux-TracerPid-Darstellung wie
ein physischer gdbserver. Die bisherige strenge Tracerprüfung wurde deshalb
nicht bloß für einen erfolgreichen Simulator-Test gelockert. Die Lab-Anbindung
muss den jeweiligen Fehlerfall tatsächlich nachweisen können.

Die bisherigen UART-/Yield-Adressen und Parser-Injection wurden nicht geändert.
Keiner der neuen unvalidierten Recovery-Pfade ist für echte Hardware freigegeben.
Der optionale Original-V1.0-ELF-Test wurde zusätzlich auf der VM mit der dortigen
Originaldatei ausgeführt und bestanden (18 gepinnte Einsprungstellen).

## Lab-Folgebefund: C36E 5 bei Step 6 (08.12.2026)

Run `20261208-112714-3500`: V1.0, Ziel V3.5, 292824/292986 persistierte Bytes,
C36E 1/2/3/5, letzte Boardmeldung bei Step 6, Originaldienst verarbeitet die neue
Version und MQTT bleibt aktiv. Der Abschlusswatchdog greift nach 901 Sekunden,
Lock/HTTP bleiben erhalten. Laut V1.2-RE setzt der C36E-5-Handler Offset/Länge
zurück, wechselt aber nur aus Step 12 in Step 5/Erfolgsreport. Daher ist das
Ausbleiben des terminalen Breakpoints nicht automatisch ein GDB-Bug; die letzte
C371-Antwort und der Step-6/12-Übergang im Simulator sowie die V1.0-Instruktionen
müssen getrennt überprüft werden. Kein Step-6-Erfolg und kein Step-6-Reboot.

Der neue Lab-Kandidat trennt das Sammeln einer ausdrücklich am Display
abgelesenen Zielversion von der Recovery-Freigabe. Bei Step 6 sind zusätzlich
Guarded-Timeout, passende Boot-ID, keine neue OTA-/GDB-Aktivität seit 60 s,
unveränderte GDB-/C36E-Evidenz, Transfer-Endbereich und genaue Run-/Paket-/Dienst-
Identität erforderlich. Nur der neue Runner publiziert die Capability
`display_evidence_only_supported`; ältere installierte Runner werden nicht
umgeschrieben. Die Bestätigung verändert weder Step, Lock, Staging, Dienst,
Debugger noch terminales Ergebnis. Die bisherigen Step-12-Recovery-Gates
bleiben zwingend, auch bei bestätigter Version. Eine alternative aktive
Recovery ist nicht freigegeben; unabhängiger Board-Abschlussnachweis und
dynamische Abnahme beider Varianten sind weiterhin offen (Issue #71).

## Lab-Folgeschritt – C544 und Simulator-Abschluss

Die bisherige C544-Probe hatte im QEMU-Skript eine unaufgelöste Symbolreferenz,
weil dort bewusst kein ELF geladen war. Beide Hooks lösen den Handler nun
zuerst offline aus dem bereits SHA256-geprüften Original-ELF auf; V1.2 prüft
zusätzlich die dokumentierte Adresse 0x1C1BC. Kein Remote-Attach bei fehlender
oder mehrdeutiger Adresse; die Remote-Sitzung verwendet nur die numerische
Adresse. Die QEMU-Reattach-/SIGINT-Semantik bleibt separat abzunehmen.

Für einen gezielten **Lab-Test** kann der Marker
`/data/foxair-lab-c544-observe` gesetzt werden. Nur zusammen mit der vorhandenen
TLS-Lab-Datei und passender QEMU-Prozesskommandozeile wird nach C36E5 eine
zusätzliche C544-Beobachtung im laufenden Hook aktiviert. Der rohe 26-Byte-
Payload wird runlokal als `hook-status.json.lab-c544` gesichert, ohne Register,
Step, Cleanup- oder Neustartfreigaben zu verändern. Der Marker ist standardmäßig
nicht gesetzt; kein neuer Breakpoint bei gewöhnlichen Updates. Dies ist nur
Diagnoseevidenz, **keine automatische Versionsbestätigung oder Recovery-
Autorisierung**. Liegt C544 erst nach normalem Detach, bleibt sie aus; weder
Detach verzögern noch daraus einen Fehlschlag ableiten. Dynamische Abnahme
für beide Builds offen; Marker anschließend entfernen.

Der Board-Simulator wertet C37B für Status 3/5 nur noch bei exakt passendem,
CRC-korrektem Frame (SSID und Status) aus. Falsche Quittierungen dürfen die
simulierte Promotion nicht fortsetzen. Die letzte C371-Quittierung mit ackB=2
ist nur ein Board-seitiger Sendenachweis; der tatsächliche persistierte
DTU-Offset bleibt separat zu messen. Das ist besonders wichtig beim beobachteten
Step-6-Fall (letzter persistierter Offset 292824 bei Länge 292986). Noch nicht
bewiesen ist, ob der letzte C371 beim DTU-Worker verloren ging oder ein anderer
Ablauf den Step-6→12-Übergang verhindert hat.

**Konkreter UART-Verdacht aus dem Fehlversuch:** Im LTE-Log des Diagnosepakets
`FoxAir_Diagnose_20261208-115213.zip`, Datei
`host/day/FoxAir_Update_20261208-114326_LTE.log`, meldet der Originaldienst
um 11:43:27.130, 11:43:30.106 und 11:43:48.361 jeweils
`LEN_D_0 = 13 ,len = 32` und `modbus校验失败` (Modbus-Prüfung fehlgeschlagen).
32 Bytes entsprechen genau einem 17-Byte-C371 und einem 15-Byte-C36E des
Simulators. Der erfolgreiche V1.0-Lauf hat einen bestätigten Step 12;
der Fehlversuch behält den letzten Blockstart als persistenten Offset und
empfängt C36E3/5 bei Step 6. Das stützt die Hypothese gemeinsam gelesener
Frames bzw. eines verlorenen letzten ACKs; die tatsächliche Bytefolge im
betroffenen read() und das V1.0-ACK-Handling müssen noch bestätigt werden.
Beim nächsten Lab-Test vollständigen `ttyHSL2-transcript.txt`, UART-read-Trace,
letzten C371 und den Step-/Offset-Übergang erfassen. Nicht durch erzwungenen
Stepwechsel, künstliche RAM-Werte oder gelockerte Recovery-Gates kaschieren.

## Zusammenführung und erneute lokale Prüfung (08.12.2026)

`work/issue-71-ci-review-fixes` bis `ff37f20` (dev.9) wurde als direkter
Nachfolger vollständig übernommen. Damit bleiben portable CI, Konfliktprüfung
frischer C544-Evidenz, GUI-Wiederanbindung, neue Statusübernahme, die getrennte
Step-6-Displayevidenz, Offline-Symbolauflösung und der vor der Paketübertragung
geprüfte Neustartvorbehalt erhalten. `main` und Release-Tags bleiben unverändert.
Der Arbeitsbranch kann separat ein Windows-Artefakt `0.5.4-dev.10` bauen.

Ein zusätzlicher ausführender Shell-Regressionstest fand in beiden Supervisoren
einen Dateinamenfehler in `confirm_display_action`: Die temporäre Datei wurde mit
`tmp.$$` geschrieben, aber mit `tmp.$` gesucht. Die Umbenennung verwendet jetzt
in beiden Varianten denselben PID-bezogenen Namen. Die Prüfung umfasst die
wirklich publizierte Datei und ihren Versions-/Bootinhalt; kein Sicherheitsgate
wurde dafür entfernt. Die getrennten Step-12-Recovery-Gates bleiben unverändert.

Der Benutzer nutzt die VM aktuell für einen eigenen Test. Seit dieser Meldung
finden keine weiteren VM-Zugriffe, Installationen oder Neustarts statt. Die
Zusammenführung und Regressionen werden unabhängig davon lokal geprüft. Vor der
nächsten Lab-Änderung ist die tatsächlich installierte Simulatorfassung erneut
mit `VM_OTA_Simulator` einschließlich Reset-Fix `5a54555` abzugleichen. Die ältere
Werkzeugkopie im Runnerbranch darf keine zwischenzeitlichen Simulatoränderungen
überschreiben.

## Wiederaufnahme im freigegebenen Lab (08.12.2026)

Nach Benutzerfreigabe wurde der vorherige Lauf einschließlich unveröffentlichter
Display-Tempdateien gesichert. Die Simulatorentwicklung bleibt separat auf
`work/issue-71-simulator-timing`; produktive UART-/Yield-Bedingungen bleiben
unverändert. Der unveränderte Runner `81dc88a` wird dort zunächst mit V1.0/V3.5
bis zum echten Abschluss geprüft. Eine kurze ADB-Unterbrechung wurde bereits
erfolgreich überstanden; beide Neustartwege wurden während C5A8 verweigert.

Die C544-Adresse wurde an beiden Original-ELFs offline erneut bestätigt:
V1.0 `0x1BBAC`, V1.2 `0x1C1BC`. Die optionale Beobachtung im bestehenden
Lab-GDB schreibt jetzt zusätzlich Boot-ID, Paket-SHA256 und Beobachtungs-Uptime.
Beide getrennten Supervisoren akzeptieren diesen Nachweis nur bei aktuellem
Boot, gleichem Paket, passendem SSID, exakt 26 Byte und einer Beobachtung
innerhalb des aktuellen Laufs. Unterschiedliche frische C544-Aussagen bleiben
ein Widerspruch; ein passender zweiter Read verdeckt ihn nicht. Ein solcher
Nachweis vermeidet einen zweiten GDB-Attach. Fehlt er, bleibt der bisherige
optionale Probe-/Displaypfad bestehen. Kein Warten auf C544 verlängert den
normalen Detach. Marker, TLS-Lab-Datei und tatsächlicher QEMU-Prozess sind
weiterhin nötig; keine neue Freigabe auf physischer Hardware.

Ausführende Shellregressionen prüfen beide Versionen einschließlich fremdem
Paket, altem Boot, Zeit vor Laufstart/in der Zukunft, unvollständigem Kontext,
falschem Ziel und widersprüchlichen Quellen. Dynamische Abnahme dieses neuen
Inline-Kontexts noch offen; Entwicklungsartefakt dafür: `0.5.4-dev.11`.

## Nachträglicher Abschluss nach Abschluss-Watchdog (Branch `claude/fervent-mayer-8d1vz9`, `0.5.4-dev.12`)

Die beiden Abschluss-Watchdogs (`debugger_tracing_stalled` nach 60 s Tracing-Stop,
`board_completion_timeout` nach 900 s) beenden den Supervisor, während der Hook
noch leben kann. Bisher beobachtete danach niemand mehr den Hook: Lief ein nur
vorübergehend hängender GDB später regulär zu Ende, blieb der Lauf dauerhaft
`recovery-required` mit gehaltener Sperre und HTTP-Staging.

Beide Supervisoren (V1.0 und V1.2 bewusst getrennt, inhaltlich gleich gepatcht)
merken sich ausschließlich diese zwei Gründe in `completion-guard`. `classify`
(bei jeder GUI-Statusabfrage) schließt nur dann nachträglich mit `success` ab,
wenn **alle** folgenden Bedingungen gleichzeitig erfüllt sind
(`late_hook_completion_verified`):

- Boot-ID im Status vorhanden und identisch mit der aktuellen Boot-ID;
  fehlende oder geänderte Boot-ID → kein Abschluss (Boot-Wechsel bleibt
  `reboot-detected`);
- Transfer gestartet, Guard-Grund einer der beiden obigen;
- **Hook-Exitnachweis** `hook-status.json.exit` = `0 <hook_pid>`: der Hook
  schreibt ihn per EXIT-Trap erst *nach* erfolgreichem `cleanup` (scheitert
  `cleanup`, bricht `set -e` den Trap ab → kein Nachweis). PID muss der
  persistierten `hook_pid` entsprechen, kein Zusatztext;
- Hook-PID lebt nicht mehr mit Hook-Kommandozeile (hängender Hook → kein
  Abschluss); Hook-Status `success`/`terminal`/Step 12;
- `HOOK_PID`, `service_pid` und neu `service_identity` (`pid:start-ticks`
  aus `/proc/PID/stat`) werden aus `status.json` geladen; `SERVICE_PID` wird
  vor dem Evidenz-Update **nicht** mehr durch den Live-Dienst überschrieben.
  Live-Dienst muss eindeutig, PID-gleich und identitätsgleich sein
  (PID-Wiederverwendung/Neustart → kein Abschluss); Live-Step wird nur bei
  passender Identität gelesen;
- Paket-, Hook-, Runner- und Dienst-Hashes, Run-Lock und C36E-Ereigniszahl
  passend (`completion_control_identity`), letzter C36E 5 ohne Widerspruch
  (auch ein *später* widersprüchlicher C36E verhindert den Abschluss),
  Live-Step 12;
- `run.active`, `gdb.pid`, `gdbserver.pid` entfernt, Watchdogs laufen
  (außerhalb des Labs), Dienst ungetract, `communication_cleanup_verified false`.

**Serialisierung:** Ein run-lokaler Kontroll-Lock (`control.lock`, atomares
`mkdir`, Eigentümer `pid:start-ticks boot`) umschließt den Abschluss in
`classify` sowie `confirm-display`, `recover-communication`, `reboot-check`
und `reboot-complete`. Parallele Statusabfragen warten nicht, sondern lesen
nur; Recovery-Aktionen liefern bei belegtem Lock Exitcode 110. Verwaiste
Locks werden nur bei nachweislich totem Eigentümer bzw. anderem Boot unter
einem Reap-Lock entfernt. Schlägt das Schreiben des Terminalstatus fehl
(`mv`), wird weder Ergebnis noch Sperrfreigabe erzeugt (Exitcode 111).

Es wird nichts signalisiert, detacht, neu gestartet oder erneut geflasht.
Nachträglicher Abschluss bedeutet nur „Mainboard-Erfolg + regulärer
Hook-Cleanup bestätigt“ – **nicht** „Zielversion bestätigt“ und **nicht**
„LTE-Kommunikation bereinigt“.

Geprüft: `tests/test_issue71_late_finalize.py` führt den echten Supervisor
als Prozess gegen einen Stand-in-Dienst (eigener Prozess mit Step-Byte im RAM,
gelesen über `/proc/PID/mem`) aus – echtes Status-Lesen/Schreiben, echte
Identitäts- und Lock-Mechanik, 17 Fälle: später Erfolg, später C36E mit
Zwischenstatus, PHNIX-PID-Wechsel, PID-Wiederverwendung, fehlender/falscher
Exitnachweis, widersprüchlicher C36E, Boot-Wechsel/fehlende Boot-ID,
8 parallele `classify` (genau ein Abschluss), parallele Recovery-Aktion bei
lebendem Lock-Eigentümer, Persistenzfehler, aktiver/hängender Hook.
Mutationsproben (Exitprüfung, Start-Ticks, Lock, Boot-Prüfung entfernt)
schlagen jeweils fehl.

## Debugger-Forensik und einmaliger kooperativer SIGINT

Vor jedem Abschluss-Watchdog schreibt der Supervisor **read-only**
`debugger-forensics.txt`: Identität, `wchan`, `State`/`TracerPid`/
`SigIgn`/`SigCgt`/`SigBlk`/`SigPnd`/`ShdPnd`, `syscall`, Kinder von Dienst,
GDB und gdbserver, Socket-Queues auf Port 3039 und das Ende von `gdb.log`.
Damit lässt sich im Feld unterscheiden, ob GDB, gdbserver oder der Dienst
hängt. Die Datei ist im Diagnose-ZIP enthalten (ebenso `completion-guard`,
`hook-status.json.exit`, `detach-sigint.sent`).

`request_cooperative_detach` sendet pro Debugger-Identität **höchstens einen**
SIGINT (`detach-sigint.sent`). Lab-Befunde (x86, GDB 15 / gdbserver, nicht
DTU-identisch):

1. Hintergrundjobs einer nicht-interaktiven Shell erben SIGINT/SIGQUIT als
   ignoriert (`SigIgn 0x6`); GDB 15 installiert seinen Handler selbst neu.
   Auf der DTU muss `SigCgt` des GDB-Prozesses geprüft werden (steht jetzt in
   der Forensik).
2. Gesunder gdbserver: ein SIGINT + Detach-Anforderung → sauberer Detach.
3. Hängender gdbserver (Feldsymptom: Dienst `t`, `TracerPid` = gdbserver):
   erster SIGINT ohne Wirkung; ein **zweiter** SIGINT lässt GDB mit
   „Disconnected from target“ beenden, **ohne** Detach – der Dienst bleibt
   gestoppt und getract. Deshalb keine Wiederholung.
4. TERM an gdbserver tötet den getracten Dienst. Hinweis: `cleanup_original_state`
   der Hooks sendet TERM an gdbserver; im Normalfall erst nach dem Detach,
   im Hängerfall wäre das zerstörerisch – Hooks sind unverändert (Hash-gepinnt),
   der Supervisor löst diesen Pfad nicht aus.
5. Neuer GDB-Reconnect + Detach nach abgebrochener Sitzung → Dienst endet mit
   SIGTRAP (Exit 133); Rescue gegen hängenden gdbserver läuft in Timeout.

Folgerung: Ein „blinder“ zweiter Attach, SIGCONT- oder Kill-Kaskaden sind
nicht sicher. Die kontrollierte Recovery bleibt: eigenen Debugger einmal
kooperativ unterbrechen, Zustand verifizieren; gelingt das nicht, ist der
explizite LTE-Neustart unter den bestehenden strengen Bedingungen der Weg
(kein automatischer Modem-Neustart).

## Verwaiste Neustart-Reservierung (ADB-Abbruch)

`/tmp/foxair-dtu-reboot.lock` wurde nur per EXIT-Trap freigegeben. Bei
ADB-Abbruch erhält die Shell SIGHUP, der EXIT-Trap läuft in mksh/BusyBox
nicht → die Reservierung blieb bis zum nächsten DTU-Boot und blockierte jedes
Update mit „DTU reboot reservation blocks prepare“ (Exitcode 24).

Jetzt: Eigentümer `pid:start-ticks boot-id`, Freigabe auch bei HUP/INT/TERM,
SIGHUP wird erst unmittelbar vor `reboot` ignoriert. Host-`prepare` und beide
Supervisoren werten gleich aus: frei oder nachweislich verwaist (anderer Boot,
toter oder wiederverwendeter PID) → kein Block; lebender oder nicht lesbarer
Eigentümer (auch Altformat ohne `owner`) → weiterhin Block. Verwaiste
Reservierungen entfernt nur das Neustartskript selbst unter Reap-Lock.
Tests: `tests/test_reboot_reservation.py` (echte Skripte, echte Prozesse).

## C544-Versionsbestätigung ohne zweiten GDB-Attach (Recherche, nicht umgesetzt)

Ziel: Zielversion bestätigen, ohne Detach zu verzögern und ohne zweiten Attach.
Nicht zulässig als Bestätigung: erwartete Zielversion, alte Caches, MQTT.

- `updater/common/phnix_modem_info.py` kennt für V1.2 die von C544 befüllten
  `otaDeviceInfo`-Felder (`BOARD_SOFTWARE_VERSION_ADDRESS = 0x935EA`,
  Hardware `0x935F8`). Ein **passives** Lesen über `/proc/PID/mem` braucht
  keinen ptrace-Attach (nur gleiche UID/root und kein Tracer-Konflikt) und
  würde den Detach nicht verzögern.
- Beweiskraft nur, wenn (a) ELF-Querverweise zeigen, dass ausschließlich der
  C544-Handler (`board_softcode_ver_handle`) diese Adresse schreibt, und (b) im
  selben Boot und bei gleicher Dienstidentität ein Übergang vom Startwert nach
  C36E 5 beobachtet wird. Ein bloß „richtiger“ Wert kann aus einer früheren
  C544-Antwort stammen.
- Die beobachtete MQTT-Veröffentlichung von V3.5 ca. 3 s nach C36E 5 deutet an,
  dass der Dienst die Version selbst nachfragt; ob dafür dieselbe Speicherstelle
  geschrieben wird, ist unbestätigt.
- V1.0: Adresse unbekannt → nicht unterstützt, kein Raten.

Daher bewusst **nicht implementiert**; vorher statische Verifikation (siehe
offene Punkte). Status bleibt getrennt: Mainboard-Erfolgsmeldung ≠ bestätigte
Zielversion ≠ bestätigte LTE-Bereinigung.

## Statische Prüfung – Ergebnis

- Race Conditions/Stale Status: behoben durch Kontroll-Lock, Laden der
  persistierten PIDs, Identitätsvergleich, Boot-ID-Pflicht.
- PID-Wiederverwendung: `pid:start-ticks` für Dienst, Lock- und
  Reservierungseigentümer.
- V1.0/V1.2-Drift: Supervisoren und Hooks gleich gepatcht; Tests laufen
  jeweils gegen beide Dateien.
- ADB-Verlust: verwaiste Neustart-Reservierung behoben (s. o.).
- Mehrfacher GUI-Reattach: nur `busy`-geschützte, lesende `locate`/`status`;
  der einzige schreibende Pfad darin (später Abschluss) ist per Lock serialisiert.
- Recovery-Button: bleibt an `completion_recovery_scope == "qemu-experimental"`
  gebunden; keine Freigabe durch die neuen Pfade.
- Temp-Dateien: Status/Exit-Nachweis atomar über `.tmp` + `mv`; Lock-Reste
  werden nur bei nachweislich totem Eigentümer entfernt.
- POSIX/BusyBox: nur `mkdir`, `read`, `awk`, `sed`, `tr`, `kill -0`; keine
  Bash-Erweiterungen (`sh -n` beider Supervisoren grün). mksh-Verhalten von
  `trap ... EXIT` mit `$?` und SIGHUP muss auf der echten DTU bestätigt werden.
- Simulator vs. Produktion: keine Simulatoränderung in diesem Branch.

## Offene Punkte / dynamische Tests für Codex (Lab, Run `issue71-v12-resume-v35-03` nicht unterbrechen)

1. Später Abschluss V1.0 und V1.2: GDB nach C36E 5 per SIGSTOP > 60 s
   anhalten (→ `debugger_tracing_stalled`), danach SIGCONT; erwartet:
   nächste Statusabfrage liefert `completed/success`, Log
   „late terminal result=success after completion guard“.
2. Dasselbe mit > 900 s (`board_completion_timeout`).
3. Hängender gdbserver: `debugger-forensics.txt` prüfen, insbesondere
   `SigCgt`/`SigIgn` des DTU-GDB; genau ein Eintrag in `detach-sigint.sent`.
4. Reservierung: ADB während `reboot-check`/Neustartskript trennen →
   Reservierung muss verschwinden oder als `STALE` gelten; nächstes `prepare`
   darf nicht mit Exitcode 24 scheitern.
5. mksh auf der DTU: `trap 'hook_exit_trap $?' EXIT` liefert den echten
   Exitcode; HUP-Trap greift bei ADB-Abbruch.
6. C544: ELF-Querverweise auf `0x935EA` (V1.2) – nur der C544-Handler darf
   schreiben; V1.0-Adresse ermitteln. Erst danach passive Beobachtung erwägen.

## Abschluss-Regression nach Resume (`0.5.4-dev.13`, 09.12.2026)

**Befund.** Der Lab-Lauf `issue71-v12-resume-dev12-01-failed` (`0.5.4-dev.12`) übertrug
100 %, das Board meldete C36E 5 / Step 12, der Hook beendete sich sauber – der
Supervisor endete trotzdem in `recovery-required` / `detach_unconfirmed` mit
gehaltenem Lock. Reguläre Läufe ohne Dienstabsturz waren nicht betroffen.

**Ursache.** Zusammenspiel zweier Änderungen:

- `786bff9` (seit `windows-v0.4.3`): `package.py::_patch_supervisor_terminal_race`
  setzt im Zweig „Hook verloren“ `HOOK_EXIT_RC=$hook_rc`. Beim Dienstabsturz ist
  das der Status des *ersten* Hooks (in den Läufen 1).
- `4bfdcca` (nur dieser Branch, in keinem Tag): die Erfolgsgrenze wartet nur noch
  `if test -z "$HOOK_EXIT_RC"` auf den Hook.

Nach dem Resume startet `start_resume_hook` einen neuen Hook, `HOOK_EXIT_RC`
behielt aber den alten Wert 1. Der Resume-Hook wurde nie per `wait` abgeholt, und
die Erfolgsgrenze las den fremden Status → `detach_unconfirmed`. Nachweis per
xtrace und strace auf der VM: Resume-Hook `exit_group(0)`, `wait4`-Status 0. Das
betrifft **reale DTUs bei jedem Resume** gleichermaßen (reine Shell-Logik, kein
Simulatorartefakt). `v0.5.3` enthält `4bfdcca` nicht und ist nicht betroffen.

**Korrektur (beide Supervisoren, V1.0/V1.2 weiter getrennt).**

- `start_resume_hook()` setzt nach `HOOK_PID=$!` `HOOK_EXIT_RC=` zurück: ein
  Exitstatus gehört genau zu einem Hookprozess. Keine Zeitgrenze, kein Retry,
  keine gelockerte Prüfung – die Erfolgsgrenze wartet jetzt wieder auf den
  tatsächlich laufenden Hook.
- Neue Diagnosezeile `completion-checks …` direkt vor der Entscheidung mit allen
  Eingaben der Erfolgsgrenze: `hook_pid`, `wait_rc`, `exit_proof`, Dienst-PID und
  Identität, `state_tracer`, `detached`, Marker (`run.active`, `gdb.pid`,
  `gdbserver.pid`), `mqtt_guard`, `recovery_attempts`. Rein lesend, eine Zeile
  pro Lauf (Ressourcen der DTU berücksichtigt: nur `head`, `tr`, `test`).
- Lab-Sperre in `load_package`: enthält die Firmware die Markierung
  `FOXAIR-LAB-ONLY-TEST-IMAGE`, bricht der Supervisor ohne
  `/data/phnixIot4G.tls-lab` mit Code 77 ab, vor jeder Dienst-, Hook- oder
  OTA-Aktion.

**Mini-Testfirmware (nur Lab).** `devtools/issue71_lab_mini_firmware.py` erzeugt
deterministisch `FW4.56-LAB-MINI.bin` (24576 Byte, 147 Blöcke, ca. 2 Minuten
Transfer, Resume bei 10 % möglich). Echtes Format (Cortex-M-Vektortabelle,
Identität `82400644` + `0045`, Protokollversion V4.5, Label „V4.56“), besteht
`create_firmware_manifest.py --full`. Enthält keinen lauffähigen Code (Handler
`b .`). Nicht im Windows-Build (devtools werden nicht gebündelt), nicht in der GUI.

**Tests.**

- `tests/test_issue71_resume_exit_status.py`: führt die echten Fragmente des
  *paketierten* Payloads (Hook-verloren-Zweig, `start_resume_hook`, Erfolgsgrenze)
  in `sh` aus: Resume-Hook exit 0 → rc 0; exit 3 → rc 3; Mutation ohne Reset → rc 1
  (alter Fehler reproduziert). Unter Windows übersprungen.
- `tests/test_issue71_lab_mini_firmware.py`: Manifestprüfung, Determinismus,
  Größe, Lab-Sperre vor `|| return 59` in beiden Supervisoren.
- Gesamte Suite auf der Linux-VM: 382 Tests OK (1 übersprungen); `sh -n` aller
  Payloads grün.

**Dynamische Regression (VM, Mini-FW, Nachweise unter
`/home/lte/issue71-dev13-evidence/<run>`).**

| DTU | Fall | Ergebnis |
|-----|------|----------|
| V1.2 | regulär | `success`, `wait_rc=0`, Board-Erfolg + Cleanup bestätigt, Lock frei |
| V1.2 | Dienstabsturz bei 10 % + Resume | `success`, `recovery=completed`, `recovery_attempts=1`, `wait_rc=0`, Lock frei |
| V1.2 | Gleichversion | `same-version`, keine Blöcke, Lock frei |
| V1.2 | Negativ: Hook nach C36E 5 per SIGKILL | `recovery-required`/`detach_unconfirmed`, `wait_rc=137`, Marker `run.active,gdb.pid`, Lock gehalten |
| V1.0 | regulär | `success`, `wait_rc=0`, Board-Erfolg + Cleanup bestätigt, Lock frei |
| V1.0 | Dienstabsturz bei 10 % + Resume | **kein Resume**: Dienst antwortet auf C544 mit C37B Status 7 statt C350; nach 20 min `recovery-required`/`hook_monitor_lost`, Lock gehalten (fail-closed korrekt, kein falscher Erfolg) |
| V1.0 | Gleichversion | `same-version`, keine Blöcke, Lock frei |
| V1.0 | Negativ: Hook nach C36E 5 per SIGKILL | `recovery-required`/`detach_unconfirmed`, `wait_rc=137`, Marker `run.active,gdb.pid`, Lock gehalten |

Der V1.0-Lab-Wechsel wird jetzt vor jeder Matrix per Service-SHA256 geprüft
(`57b415b0…` bzw. `7c573431…`); ein erster Versuch lief unbemerkt auf V1.2, weil
der gehaltene Lock des Negativtests den Wechsel blockierte, und wurde verworfen.

**Neuer Befund V1.0-Resume (nicht durch dev.13 verursacht).** Ein
Crash-/Resume-Lauf für V1.0 war im Lab bisher nie validiert (siehe privates
V1.0-Kompatibilitätsaudit, Stufe T2/T3). Der Abbruch passiert vor der
Erfolgsgrenze, die dev.13-Korrektur ist dort nicht beteiligt. Ob eine echte
V1.0-DTU genauso reagiert oder ob das Lab den V1.0-Resume-Zustand nicht korrekt
abbildet, ist offen; die Klärung berührt den C544-Pfad und ist wie vereinbart
zurückgestellt. Bis dahin gilt: V1.0-Resume im Lab nicht freigegeben, Ergebnis
bleibt fail-closed.

Der fehlgeschlagene dev.12-Lauf ist vollständig unter
`/home/lte/issue71-dev13-evidence/issue71-v12-resume-dev12-01-failed` archiviert
(inkl. Lab-Logs und strace).

**Abnahme mit echter Firmware (292986 Byte, `FW3.5.json`).**

- V1.2, Dienstabsturz bei 10 % + Resume (`issue71-v12-resume-realfw-dev13`):
  `success`, `recovery=completed`, `recovery_attempts=1`, `wait_rc=0`,
  `exit_proof=[0 <hook_pid>]`, keine Marker, C36E 5 / Step 12, Cleanup bestätigt,
  Lock frei.
- V1.0, gleicher Fall (`issue71-v10-resume-realfw-dev13`): identisch zur Mini-FW
  – C544 → C37B Status 7, kein Resume, nach 20 min `recovery-required` /
  `hook_monitor_lost`, Lock gehalten. Der V1.0-Befund hängt damit nicht an der
  Mini-FW.

**Offene Punkte.** Punkt 5 oben (mksh-Trap) ist für den Abschlusspfad entschärft,
weil der Exitstatus jetzt per `wait` auf den laufenden Hook ermittelt wird; die
Bestätigung auf echter Hardware bleibt offen. C544-Forschung und weitere
Recovery-Erweiterungen sind zurückgestellt. Simulator unverändert.

## Testrunde 2 auf `0.5.4-dev.13` (09.12.2026, V1.2, Mini-FW)

Keine Änderung an der DTU-Payload. `devtools/issue71_lab_campaign.py` akzeptiert
`--crash-at` jetzt mehrfach (je ein Dienstabsturz pro Schwelle, nie während
Neustart/Hook-Anbindung). Der Absturz nach C36E 5 wird labseitig injiziert.

| Fall | Ergebnis |
|------|----------|
| Absturz bei 50 % | `success`, `recovery_attempts=1`, `wait_rc=0`, Lock frei |
| Zwei Abstürze (10 % und 60 %) | `success`, `recovery_attempts=2`, `wait_rc=0`, Lock frei |
| Absturz bei 99 % (Offset 24528/24576, nach ACK des letzten Blocks, vor Status 3/5) | kein Resume, nach 20 min `recovery-required`/`hook_monitor_lost`, Lock gehalten |
| Absturz nach C36E 5 / Step 12, Hook noch aktiv | `recovery-required`/`service_identity_changed`, Board-Erfolg bestätigt, Lock gehalten |

- **Weitere veraltete Status?** Statisch geprüft: `start_resume_hook` verwirft
  `$HOOK_STATUS` und `.exit` und setzt `HOOK_EXIT_RC` zurück; Stall-Zähler werden
  nach jedem Resume zurückgesetzt; die C36E-Historie wird absichtlich fortgeführt
  (Konflikterkennung). Der Doppelabsturz bestätigt das dynamisch. Kein weiterer
  Fall gefunden.
- **99 %:** Der neu gestartete Dienst beginnt nach C544 (Version 0033) mit
  C350/C357 neu, danach antwortet der Board-Simulator nicht mehr (Dienstlog:
  „485 connected error“). Wahrscheinlich bildet der Simulator den Zustand
  „alle Blöcke übertragen, Status 3/5 offen“ nach einem Neustart nicht ab; reale
  Board-Reaktion unbekannt. Supervisor fail-closed, kein falscher Erfolg.
  Simulator nicht geändert.
- **Nach C36E 5:** Das Board ist fertig, der Supervisor kann den Abschluss mit
  geänderter Dienstidentität aber nicht beweisen und hält den Lock. Bewusst
  konservativ, nicht verändert.
- **Hook-Sites nach DTU-Version (Codeprüfung):** Auswahl ausschließlich über den
  vollen SHA256 von `/data/phnixIot4G` (`build_profiles.lookup_build`); unbekannt
  → Abbruch vor Upload. V1.0 und V1.2 haben getrennte Hooks und Supervisoren ohne
  gemeinsame Adressen; Supervisor (`EXPECTED_SERVICE_FIXED`/Build-ID, auch nach
  Neustart/Resume) und Hook (`verify` in `run` und `resume`) prüfen den Build auf
  der DTU erneut. V1.2-RAM-Diagnosen (`phnix_modem_info`, Statistik-Werkzeuge,
  Bedienanzeige) sind auf den V1.2-Hash beschränkt. Die verschobenen
  `app`-Offsets 0x20–0x48 können daher nicht versionsübergreifend greifen.

## `0.5.4-dev.14`: manuelle Recovery auf unterstützter Hardware (09.12.2026)

Für die Hardware-Abnahme sind die **manuellen** Abschlussaktionen auf echten,
per SHA256 erkannten DTUs V1.0 und V1.2 freigegeben. Der Abschnitt
„Freigabestand“ oben gilt insoweit nicht mehr.

- **Supervisoren (beide; 3 Zeilen entfernt, 3 geändert/ergänzt, Rest Kommentare):** `request_cooperative_detach`,
  `reboot-check` und `reboot-complete` verlangen nicht mehr
  `completion_recovery_enabled`. Alle übrigen Prüfungen bleiben unverändert
  (Paket-/Hook-/Dienst-Identität, Lock, Board-Erfolg C36E 5 + Step 12, keine
  C36E-Konflikte, 45 Minuten, 60 s ohne GDB-Ereignis, hängender gdbserver als
  Tracer, bestätigte Zielversion, Boot-ID, Diagnose sichern).
- **Automatik bleibt QEMU-only:** Der Detach-Versuch nach 60 s Tracing-Stopp in
  `observe_completion` ist jetzt explizit an `completion_recovery_enabled`
  gebunden. Die C544-GDB-Versionsabfrage (`probe_target_version`, Inline-C544)
  und die Step-6-Displayevidenz bleiben unverändert Lab-only.
- **Scope:** neue Läufe melden `completion_recovery_scope=manual` (Hardware) bzw.
  `qemu-experimental` (Lab). Ältere Läufe mit `unvalidated` behalten gesperrte
  Aktionen.
- **Kein Versionsnachweis über Bootwechsel:** `reboot-complete` übernahm bisher
  off-lab den aus `status.json` geladenen Wert `target_version_confirmed` von vor
  dem Neustart (die C544-Probe kehrte sofort zurück, ohne `version_evidence`).
  Jetzt `probe_target_version || version_evidence`: nur eine C544-Beobachtung
  oder Displaybestätigung **dieses** Boots zählt.
- **Erneute Displaybestätigung nach Neustart:** Steht der Lauf auf
  `reboot_verification_pending`, bestätigt die GUI die am Display abgelesene
  Version auf dem neuen Boot und ruft danach `reboot-complete` erneut auf; die DTU
  prüft wie zuvor. Bleibt etwas offen, bleibt der Lauf gesichert.
- **GUI:** Recovery- und Neustart-Button gelten für Scope `manual` und
  `qemu-experimental`; Tooltip und Release Notes angepasst.
- **Tests:** neuer Shelltest (Bootwechsel: alte Bestätigung, falsche Version,
  richtige Version auf neuem Boot), Tracing-Stopp ohne automatischen Interrupt auf
  Hardware, 45-Minuten-Gate ohne Lab-Gate, GUI-Gate für Scope `manual`. Suite auf
  Linux: 383 Tests OK.

Nicht im Lab prüfbar: Der Hardware-Scope `manual` und der reale SIGINT an den
DTU-GDB (im Lab übernimmt das der QEMU-Wrapper). Das ist Teil der
Hardware-Abnahme.

## Release-Freigabe v0.5.4 (09.12.2026)

- Der Projektbetreiber meldet erfolgreiche abschließende Tests der Windows-Version auf echter Hardware und beauftragt das Stable-Release. Eine Aufschlüsselung einzelner Hardware-Recovery-Szenarien oder Rohlogs liegt hier nicht vor.
- Getesteter Entwicklungsstand: `a168b3e4d079be31711b7c2b6342af95f2bd1360` (`0.5.4-dev.14`), CI [48262935730](https://github.com/dosordie/FoxAir_updater/actions/runs/48262935730) (8/8 Jobs), Windows-Build [48262935732](https://github.com/dosordie/FoxAir_updater/actions/runs/48262935732) erfolgreich.
- Release enthält die manuelle Recovery für beide unterstützten DTU-Builds; alle bisherigen Sicherheitsbedingungen bleiben bestehen. Automatischer Detach bei festgefahrenem Abschluss, Step-6-Evidenz und experimentelle C544-Probe bleiben Lab-only.
- V1.0-Crash-Resume und Absturz unmittelbar am Übertragungsende bleiben offene Forschungsfälle. Kein erfolgreicher Resume oder Recovery in diesen Sonderfällen wird behauptet.
- Abschlusscommit ändert nur Dokumentation und Windows-Versionskennzeichnung. Keine Änderung der in dev.14 getesteten OTA- oder Recovery-Logik.

## Feldbefund 12.12.2026 und Diagnose-Ausbau (nach v0.5.4)

**Befund (v0.5.4, V1.2-DTU, Mainboard V2.1 → V3.5, Lauf `20261212-153529-2900`):** Übertragung 292986/292986, danach C36E 3 und C36E 5 (Mainboard meldet Erfolg). Genau am C36E-5-Haltepunkt (`0x1ba04`) blieb der Originaldienst stehen: Hauptthread `State t`, `wchan=ptrace_stop`, GDB in `poll_schedule_timeout`, gdbserver in `sigsuspend`, TCP-Queues leer, kein weiteres GDB-Ereignis. Der Watchdog meldete korrekt nach 60 s `recovery-required` / `debugger_tracing_stalled`. Ursache offen; Arbeitshypothese: gdbserver hängt beim Weiterschieben eines anderen Threads über den Breakpoint, während alle anderen Threads angehalten sind. Belegen ließ sich das nicht, weil die Forensik nur den Hauptthread erfasste und die Schwärzung die Signalmasken unkenntlich machte.

**Umgesetzt (reine Diagnose, kein Eingriff in OTA-Ablauf oder Sicherheitsprüfungen; V1.0 und V1.2 getrennt, gleiche Logik):**

- **Schwärzung:** Signal-/Capability-Masken (`SigPnd`, `ShdPnd`, `SigBlk`, `SigIgn`, `SigCgt`, `Cap*`, genau 16 Hex-Zeichen), Kernel-Stackadressen (`[<…>] symbol+0x…/0x…`) und die numerischen Felder einer `/proc/<pid>/stat`-Zeile bleiben erhalten. Die Ausnahme greift nur, wenn die ganze Zeile diesem procfs-Format entspricht; lange Ziffernfolgen in freiem Text (Hostlogs, MQTT, IMEI/ICCID) werden weiterhin als `<REDACTED-ID>` geschwärzt.
- **Thread-Forensik im Supervisor** (`capture_debugger_forensics`, beide Supervisoren): für Dienst, GDB und gdbserver jeder Thread unter `/proc/<PID>/task/<TID>/` mit `status`, `stat`, `wchan`, `syscall` und, falls lesbar, `stack`.
- **Zeitversetzte Snapshots:** beim erkannten Stillstand (`debugger_tracing_stalled`, `board_completion_timeout`) drei Snapshots im Abstand von 5 s (`snapshot=1/3` … `3/3`) in `debugger-forensics.txt`. Das verzögert nur das ohnehin gesicherte `recovery-required`-Ergebnis um etwa 10 s.
- **Diagnosepaket** (automatisch und manuell, gleicher Exporter): `dtu-state/runtime_snapshot.txt` enthält jetzt alle Threads von Dienst, GDB und gdbserver. Zusätzlich werden `gdb-resume.log` und `gdbserver-resume.log` mitgenommen, sofern sie zum Lauf gehören.
- **Optionale GDB-Remote-Protokollierung (nur Forschung, Standard aus):** Existiert vor dem Lauf `/data/foxair_ota_runner/gdb-remote-log.enable` auf der DTU, schreibt GDB für die Haupt- und die Resume-Sitzung jedes Remote-Protokollpaket nach `/tmp/phnix_ota_hook/gdb-remote-main.log` bzw. `gdb-remote-resume.log`; beide landen im Diagnosepaket (Tail, max. 512 KiB). Aktivieren: `adb shell touch /data/foxair_ota_runner/gdb-remote-log.enable`, deaktivieren: `adb shell rm /data/foxair_ota_runner/gdb-remote-log.enable`. Das Paketlog kann rohe Speicherinhalte des Dienstes enthalten; nur auf Lab- oder eigenen Geräten verwenden. Hook-Hashes ändern sich durch die zusätzliche Funktion; ohne Markerdatei ist die GDB-Befehlszeile unverändert.

## v0.5.5: Mainboard-Erfolg, DTU-Betrieb und Bereitschaft getrennt (12.12.2026)

Freigegeben von Dominik am 12.12.2026, Grundlage RE FoxAir_private `d30daa3` (§13) und `76731be` (C544 §13, Abschluss §14).

- **Variante B (beide Hooks):** Nach C36E 5 löscht der Hook nur den C36E-Haltepunkt (`clear *0x1ba04` bzw. `*0x1b434`) und läuft dann weiter. gdbserver muss den uart485-Thread so nie über diesen Haltepunkt schieben. Die fota-Haltepunkte bleiben.
- **Abgestufte Nachweise (`mainboard_evidence` in `status.json`):** `transfer-complete` (100 %, kein Erfolg) → `c36e3` → `c36e5` (DTU-Neustart erlaubt, `dtu_restart_allowed`) → `c36e5-version` (Zielversion bestätigt) bzw. `c544` (Ersatznachweis ohne C36E 5). `dtu_operation_restored` ist ein eigener Zustand.
- **Passive Versionsquelle:** Softwarecode und Version aus den C544-Feldern im Dienst-RAM (V1.2 `0x935E1`/`0x935EA`, V1.0 `0xA0C7D`/`0xA0C86`). Ein Wert gilt als frisch, wenn der Dienstprozess nach dem Transferende gestartet wurde (neuer Boot oder Startzeit nach `last_transfer_uptime`), weil die Felder beim Prozessstart genullt sind. Im Prozess des Laufs selbst zählt nur eine Änderung gegenüber `board-identity.start`. Die Display-Eingabe ist nur Rückfall und an den Lauf gebunden.
- **`reboot-check`:** Laufgebundenes C36E 5 (oder C544-Ersatz) erlaubt den Neustart sofort. Ohne Nachweis gibt es keinen Neustartpfad.
- **`reboot-complete`:** Nach jedem Neustart `mainboard-success`, sobald die Version bestätigt ist. Der DTU-Betrieb hält die Sperre nicht.
- **Preflight (`load_package`, Codes 140 bis 147):** keine gdb-/gdbserver-Prozesse, Watchdogs laufen, keine MQTT-Sperrregel, kein HTTP-Server eines anderen Laufs, Idle-Flags (Step 12, Run-Step 11, bei V1.2 `ota_info[0]/[0x0A]/[0x16]` und `app[1]`), V1.0 MQTT verbunden. OTA_INFO wird nur gelesen: genau 220 Byte, CRC-16/X-25 über Byte 4 bis 219. Blockiert wird nur bei `0 < offset < length`, wenn die Boardversion abweicht oder unbekannt ist. `offset == length` erzeugt nur eine Warnung.
- **Host-seitig (`updater/dtu_ota/run_resolution.py`), auch für v0.5.4-Läufe:** „Lauf nachträglich abschließen“ (nur mit `c36e5-version` oder `c544`) und „Lauf verwerfen“ (ohne Erfolgsmeldung, nicht solange ein Debugger läuft). Beide verlangen vorher ein Diagnosepaket, laufen auf der DTU unter dem Kontroll-Lock des Laufs, prüfen den Status-Hash erneut und geben dann die Sperre frei. OTA_INFO wird nie geschrieben.
- **GUI:** drei Anzeigen (Mainboard, DTU-Betrieb, Bereitschaft), Knöpfe in den Experteneinstellungen, Klartext für die Preflight-Codes. Ein verwaister Lauf aus einem früheren Boot gilt nicht mehr als laufendes Update und blockiert „Originalzustand wiederherstellen“ nicht mehr. Über das Mainboard sagt er nichts aus.

Nur auf echter Hardware prüfbar: gdbserver-7.8-Step-over nach `clear` auf ARM, Watchdog-Zustände (`{helloworld}`, im Lab übersprungen), V1.0-MQTT-Bedingung (im Lab übersprungen), C544-Zeitpunkt nach reinem DTU-Neustart (Register-`0x0004`-Abfrage, etwa 50 s).

### v0.5.5 Nachbesserungen nach dem Labtest (2026-12-13)

- `run_resolution`: Ein fehlgeschlagener RAM-Lesezugriff (`ModemInfoReadError`) gilt als „kein RAM-Nachweis“ und blockiert weder „Lauf abschließen“ (Display-Rückfall bleibt möglich) noch „Lauf verwerfen“.
- Veraltete Hook-Marker unter `/tmp/phnix_ota_hook` werden nur dann als veraltet gewertet, wenn kein gdb/gdbserver und kein `phnix_ota_runtime_hook` läuft und der Dienst nicht getraced ist. Dann benennt „Lauf verwerfen“ bzw. der Paket-Preflight das Verzeichnis atomar in `/tmp/phnix_ota_hook.stale-<zeit>-<pid>` um (bleibt für die Diagnose erhalten). Sonst weiterhin Code 72.
- Code 72 hat einen Klartext in der GUI.
- `cleanup` akzeptiert `discarded`. Host-seitig verworfene Läufe (auch v0.5.4) räumt `run_resolution.cleanup_discarded` auf, weil der im Lauf gepinnte Supervisor `discarded` nicht kennt.
- Idle-Flags um den Board-Transfer-Substatus ergänzt (V1.2 app+0 = 624892, V1.0 app+2 = 1216898).
