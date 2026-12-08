# Issue 71 — Entwicklungsstand

Branch `work/issue-71-ota-watchdog`, Stand 08.12.2026. Aufbauend auf `e4ca33e`.
Kein Merge nach `main`, kein Release und keine Installation auf einer realen DTU.

## Freigabestand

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

## Nachträglicher Abschluss nach Abschluss-Watchdog (Branch `claude/fervent-mayer-8d1vz9`)

Die beiden Abschluss-Watchdogs (`debugger_tracing_stalled` nach 60 s Tracing-Stop,
`board_completion_timeout` nach 900 s) beenden den Supervisor, während der Hook
noch leben kann. Bisher beobachtete danach niemand mehr den Hook: Lief ein nur
vorübergehend hängender GDB später regulär zu Ende, blieb der Lauf dauerhaft
`recovery-required` mit gehaltener Sperre und HTTP-Staging.

Beide Supervisoren merken sich jetzt ausschließlich diese zwei Gründe in
`completion-guard` im Run-Verzeichnis. `classify` (bei jeder GUI-Statusabfrage)
schließt im selben Boot nur dann nachträglich mit `success` ab, wenn alle
bisherigen strengen Bedingungen erneut erfüllt sind:

- Hook-Prozess beendet, Hook-Status `success`/`terminal`/Step 12;
- Paket-, Hook-, Runner- und Dienst-Hashes, Run-Lock und C36E-Ereigniszahl
  passend (`completion_control_identity`), letzter C36E 5 ohne Widerspruch;
- gleicher Dienst-PID wie beim Lauf, Live-Step 12;
- `run.active`, `gdb.pid`, `gdbserver.pid` entfernt, Watchdogs laufen
  (außerhalb des Labs), Dienst ungetract, keine MQTT-Sperre
  (`communication_cleanup_verified false`, wie im regulären Erfolgspfad).

Es wird nichts signalisiert, detacht, neu gestartet oder erneut geflasht. Die
Hook-Skripte sind unverändert. Andere Guard-Gründe, Teiltransfer, Konflikte und
Boot-Wechsel werden davon nicht berührt; ein weiterhin hängender Hook bleibt
`recovery-required`. Der Hook-Exitcode ist für `classify` nicht verfügbar; jeder
Fehlerpfad des Hooks nach dem GDB-Ende überschreibt den Hook-Status über `fail`
mit `error`, daher gilt der verbleibende `success`-Status zusammen mit den
entfernten Laufzeitdateien als Nachweis.

Geprüft: Shell-Fixture beider Supervisoren mit einem Positivfall und zwölf
Negativfällen. **Offen:** dynamische Abnahme im QEMU-Lab (z. B. GDB künstlich
> 60 s anhalten und danach fortsetzen) für V1.0 und V1.2.
