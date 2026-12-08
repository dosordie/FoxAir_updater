# Issue 71 — Vorbereitung des nicht blockierenden UART-Simulators

Ausgangsstand: Simulatorbranch `VM_OTA_Simulator`, Commit `5a54555`.
Entwicklung: `work/issue-71-simulator-timing`. Kein Deployment auf die belegte VM.
Nach ausdrücklicher Freigabe am 08.12.2026 auf der VM getestet; vorherige
Benutzerdaten wurden vor dem Reset gesichert.

## Beobachtung und Hypothese

Im V1.0-/V3.5-Fehlversuch wurden vollständige, CRC-korrekte C5A8-Daten
rekonstruiert. Trotzdem blieb die DTU bei Step 6 und dem letzten Blockstart.
Mehrere C371-/C36E-Antworten des Simulators lagen weniger als 0,4 ms auseinander.
Die beobachteten 32-Byte-Empfänge mit CRC-Fehler passen zu 17 + 15 Byte.
Zusammengefasste Frames sind damit plausibel; die Ursache des ersten nicht
wirksam gewordenen finalen C371 ist noch nicht nachgewiesen.

## Sendekomponente und Integration

`tools/testvm/work_lab/serial_scheduler.py` wird nun vom Emulator verwendet.
Staging, Promotion und Blocktakt laufen über monotone Fristen. Die einzige
UART-Schreibstelle führt eine Sendewarteschlange aus; `BOARD -> DTU TX` und
`to-app.bin` enthalten tatsächlich geschriebene Frames. `QUEUED` bezeichnet
nur die Absicht. Der Streamparser verarbeitet auch mehrere vollständige
Requests je Read und behält fragmentierte Reste.

- Monotone Fristen, keine Sleep-Aufrufe während Staging/Promotion.
- C371 hat Vorrang vor bereits fälligen Statusmeldungen.
- Getrennter Antwortvorlauf und Mindestabstand zwischen vollständigen Frames.
- Angefangene Frames werden bei partiellen Schreibvorgängen nicht vermischt.
- EAGAIN/EINTR behalten alle Bytes und setzen eine endliche Wiederholungsfrist.
- Statuswiederholungen werden zusammengefasst, ohne die Frist ständig zu
  verschieben. Ein Status darf dabei nicht durch einen anderen ersetzt werden.
- Veraltete, noch nicht begonnene Statuswiederholungen sind gezielt löschbar.

40 ms Antwortvorlauf und 200 ms Abstand gelten zwischen C371-ACKs. Vor und nach
anderen Antworten gilt eine Sekunde (`--uart-status-gap`). Diese Werte sind
Lab-Vorgaben, keine gemessenen Herstellerzeiten. Ein erster echter V1.0-QEMU-
Versuch mit durchgehend 200 ms scheiterte bereits an C350: `read(13)=11` plus
`read(13)=15` wurden zur Modbus-Verarbeitung mit `len=26` zusammengefasst und
mit CRC-Fehler verworfen. Einzelne read()-Syscalls garantieren also noch keine
separaten PHNIX-Frames. Evidenz auf der VM: `/home/lte/issue71-timing-before/uart200ms`.

## Dynamische Abnahme nach Freigabe der VM

1. Tatsächlich installierte Dateien und Änderungen seit `5a54555` sichern und
   vergleichen. Keine ältere Simulatorfassung blind installieren.
2. Blockierende Phasen-Sleeps durch monotone Zustandsfristen ersetzen und UART
   währenddessen kontinuierlich lesen. Alle Antworten über dieselbe atomare
   Sendewarteschlange führen; Tx-Logs erst bei tatsächlich geschriebenen Bytes.
3. Finale C371-Sendung, Worker-/Offsetfortschritt und C36E 3/5 getrennt messen.
   Exakte CRC-/SSID-/Status-Prüfung der C37B-Quittierung übernehmen.
4. V1.0-Nullpadding, Registeranzahl 0x54 am kurzen letzten Block, Completion-
   Replays, Resume 40/40 Sekunden und den Reset-Fix unverändert erhalten.
5. Alten und neuen Ablauf einschließlich UART-read()-Bytefolge vergleichen.
   Nur der Originaldienst darf seinen Step-/Offsetübergang ausführen. Kein
   Schreiben von Step 12, keine künstliche Erfolgsbestätigung.

Die lokalen Tests prüfen die Queue unter deterministischen monotonen Zeiten.
Sie ersetzen keinen vollständigen QEMU-Lauf und keine Realhardware-Abnahme.

Am 08.12.2026 bestanden 23 gezielte Linux-Tests: Queue/Backpressure, Splitter,
exakte C37B-Quittierung, Resume-Fristen und zwei ausführende PTY-Läufe mit
V1.0-Nullpadding bzw. V1.2-FF-Padding. Wiederholte letzte Blöcke werden während
Staging und Promotion vor Ablauf der Phasenfrist quittiert; falsches C37B5
startet keine Promotion, normale Statusabfragen funktionieren nach Abschluss.
Die Vollübertragung V1.0/V3.5 mit Original-ELF und unverändertem Runner
`81dc88a` endete erfolgreich (`issue71-v10-uart-v35-02`): 292986/292986,
C36E 1/12, 2/12, 3/12, 5/12, reguläre Finish-Breakpoints, bestätigter Detach
und Cleanup. Die achtsekündige TCP-ADB-Unterbrechung bei 20 % unterbrach die
autonome Übertragung nicht. Beide Modem-Neustartwege wurden während C5A8
verweigert. V1.0-Gleichversion mit Runner `863a1d8` ebenfalls erfolgreich:
`issue71-v10-same-v35-01`, C36E0, kein C357/C5A8, Zustand wiederhergestellt.

Unabhängig rekonstruiert: 1744 unterschiedliche C5A8-Blöcke, 1774 Sendungen,
30 bytegleiche Wiederholungen, 0 ungültige CRCs, 292986 Bytes, SHA256
`BAD01A26AD8C8073D6A643B7171C9AFB55DA48B9B08D8C2FFCAD965C4B064FD9`.
Der finale C371 wurde nur einmal benötigt, bis C36E3 lagen 3,041 s.
Kein `modbus校验失败`, keine kombinierten len=32-Meldungen. Evidenz einschließlich
`uart-summary.json`: `/home/lte/issue71-timing-before/v10-success`.
Damit ist der frühere Fehler im Vergleichslauf verschwunden. Antwortvorlauf
und Trennung wurden gemeinsam geändert; welcher davon den ersten finalen ACK
rettet, ist nicht einzeln isoliert. Keine produktiven Recovery-Gates verändert.

Ein kombinierter V1.2/V3.5-Lauf mit Dienstcrash bei 50 % und 40/40-s-Resume
läuft zur weiteren Abnahme. Der zweite GDB-Attach nach normalem Detach bleibt
eine QEMU-Einschränkung (`vMustReplyEmpty: timeout`). Ein experimenteller
Stub-Wakeup behob sie nicht und wurde verworfen. Der Wrapper enthält nur
den separat geprüften QEMU-Interrupt-Bridge-Pfad, ergänzt um die Erkennung des
numerisch aufgelösten `FOXAIR_C544_PROBE`-Scripts. Kein neuer Wakeup-Signalpfad.

27 gezielte Simulatorprüfungen einschließlich beschädigter C37B-CRC bestanden.
Die gesamte ältere Simulatorbranch-Suite: 291 Tests, vier Fehler. Alle vier
wurden unverändert auf Baseline `5a54555` reproduziert (drei GUI-/Buildtests,
eine Watchdogfixture greift ohne Testisolierung auf `/var/lib` zu). Keine
Änderungen an GUI/Produktionscode, um diese unabhängigen Altfehler zu kaschieren.
Die getrennte aktuelle Runner-Suite besteht mit 350 Tests.

## Installation der UART-Komponente

Nur bei freiem Lab nach Sicherung des vorherigen Laufs installieren. Im
Checkout dieses Simulatorbranches müssen beide UART-Dateien zusammen kopiert
werden; `install.sh` lädt die neue Abhängigkeit ebenfalls:

```sh
sudo install -m755 tools/testvm/work_lab/rs485_fault_emulator.py /opt/phnix-lab/tools/rs485_fault_emulator.py
sudo install -m644 tools/testvm/work_lab/serial_scheduler.py /opt/phnix-lab/tools/serial_scheduler.py
sudo foxair-fake-adbctl reset success
```

Die bekannten Szenario-/Versionsschalter und die Text-GUI bleiben erhalten.
Phasenfristen sind weiterhin 3 + 3 + 12 Sekunden im schnellen Profil bzw.
gemessene 2 + 3 + 311 Sekunden im Real-Timing-Profil; UART-Verarbeitung läuft
währenddessen weiter. Dies simuliert Zeit und Protokoll des Mainboards,
keine echte Flashprogrammierung.

## Aussagegrenzen

- Getestet werden unveränderte Original-DTU-ELFs unter QEMU, kein physisches
  LTE-Modem. Mainboard-Flash, Promotion und Neustart sind Protokollmodelle.
- Die Warteschlange isoliert vollständige Antworten für den tatsächlich
  beobachteten PHNIX-Empfänger. Der Abstand ist kein Beweis einer exakten
  physischen RS485-Zeitkonstante.
- Der vorhandene Lab-Abschluss wartet auf passende C37B3/5. Die Boardanalyse
  beschreibt die reale Promotion nach C37B3 dagegen als unabhängig vom ACK;
  ein verlorenes Status-ACK ist daher kein vollständig originalgetreu
  abgebildeter Flash-/Recoveryfall. Normale bestätigte Abschlussfolgen und
  fehlerhafte Quittierungen werden im Lab getrennt geprüft.
- Ein QEMU-GDB-Stop ergibt im Host-procfs nicht zuverlässig den realen
  Linux-Zustand `t` mit eigenem `gdbserver` als Tracer. Positive 60-Sekunden-
  Tracing-Recovery und der darauf aufbauende aktive 45-Minuten-Neustart sind
  damit nicht allein durch einen normalen QEMU-Erfolg abgenommen. Keine
  nachgebildeten procfs-Erfolgswerte und keine gelockerten Produktivgates.
- Frisches C544 kann erst nach normalem Detach eintreffen. Das darf einen
  bestätigten Board-/Cleanup-Erfolg nicht nachträglich zum Fehler machen;
  `target_version_confirmed` bleibt dann separat unbestätigt.

## Weiterer Resume-Befund: destruktiver system()-Shim

Beim kombinierten V1.2-Crashtest bei 50 % startete der Runner den Originaldienst
korrekt neu und das Boardmodell sendete C544 nach 80 s. Danach fehlte jedoch
die tatsächliche Persistenz: OTA_INFO hatte Offset/Länge 0, während der
Supervisor korrekt nur seinen letzten 50-%-Stand hielt. Keine Freigabe und
kein vorgetäuschter Resume-Erfolg.

Ursache im VM-Shim `qemu_system_shim.c`: Er entschied nur danach, ob der
Dateiname im `system()`-Argument vorkommt. Damit führte sogar das in beiden
Original-ELFs enthaltene **lesende** `du -h /data/phnixIot_device_OTA_INFO` zu
O_TRUNC. Das wurde im Neustart-Syscalltrace ebenfalls beobachtet.

Der Shim bildet jetzt ausschließlich die zwei tatsächlich gefundenen
Mutationsbefehle ab: `rm -f /cache/phnixIot_device_OTA` und
`true > /data/phnixIot_device_OTA_INFO`. Umgebende Leerzeichen/Zeilenenden sind
erlaubt; Diagnosebefehle, ähnliche Dateinamen und GPIO-Noops verändern diese
Dateien nicht. Das Original-ELF und der produktive Runner bleiben unverändert.

Der native C-Regressionstest führt den unveränderten Dispatcher mit harmlosen
Syscall-Recordern aus: alte VM-Fassung scheitert, korrigierte Fassung besteht.
Auf der VM zusätzlich als ARM-Shared-Library ohne NEEDED-Abhängigkeiten gebaut.
Fehlversuch und beide UART-Kontexte vor erneutem Reset gesichert unter
`/home/lte/issue71-timing-before/v12-resume-shim-failure`.

Die Wiederholung löst den Crash bereits bei 10 % aus, um dieselbe unbedingte
Startdiagnose ohne weitere halbe Übertragung zu prüfen. Der Test archiviert
jetzt die tatsächlichen OTA_INFO-Bytes **vor** dem Crash samt unabhängig
berechneter CRC, Offset und Länge. Erst tatsächlicher erneuter Offsetfortschritt
gilt als Resume; C544 oder eine neue PID allein reichen nicht.

## V1.2-Abschluss: SIGFPE nach Detach

Die Wiederholung mit korrigiertem Dateishim setzte nach Crash bei 10 % korrekt
fort: gültige Persistenz vor/nach Prozessstart, C544 nach 80 s, danach
`resume confirmed baseline=30576 offset=30912`. Anschließend vollständige
292986/292986, C36E5 bei Step12 und beide regulären Finish-Breakpoints.
Der Cleanup blieb jedoch **zu Recht** gesperrt: Nach Detach sendete der Gast
sich SIGFPE (`tgkill`, SI_TKILL), QEMU endete und der VM-Watchdog ersetzte die
PID. Ergebnis `service_identity_changed`, kein terminaler Gesamterfolg.
Forensik: `/home/lte/issue71-timing-before/v12-postfinish-sigfpe`.

Die bereits dokumentierte QEMU-SIGFPE-Kompatibilität bestand bisher nur während
der GDB-Verbindung. Für den autonomen TLS-Lab-Gast gilt sie nun auch nach dem
Detach: ausschließlich der VM-Preload-Shim installiert bei explizitem
`FOXAIR_QEMU_SIGFPE_COMPAT=1` SIG_IGN für SIGFPE. Der Lab-Starter setzt diesen
Schalter nur für den autonomen `.tls-lab`-Prozess; mit
`LAB_QEMU_SIGFPE_COMPAT=0` lässt sich diese Kompatibilität zum Debuggen abschalten.
Kein zweiter Debugger wird dauerhaft verbunden gehalten.

Das ist eine dokumentierte **Simulationsabweichung**, keine Aussage, dass ein
SIGFPE auf echter DTU gefahrlos wäre. Das physische Signalverhalten und die
produktive PID-/Cleanup-Prüfung bleiben unverändert. Der native C-Test prüft
separate harmlose Prozesse: ohne Flag SIGFPE tödlich, mit Flag SIGFPE ignoriert,
SIGTERM weiterhin tödlich. `service-crash` verwendet unverändert SIGKILL.
Der SIGFPE-/Identitätsfall selbst bleibt als negativer Guard-Test archiviert.

Der vorherige Benutzerlauf `20261208-143021-7500`, inklusive Payload,
temporärer Display-Datei und regulärer Diagnose-/UART-Dateien, wurde vor dem
Reset unter `/home/lte/issue71-timing-before` gesichert. Dessen Abschluss-
Watchdog bestätigt `board_completion_timeout`, C36E5 bei Step6; der im Status
gehaltene Offset ist ausdrücklich nicht mit einem frischen OTA_INFO-Read
gleichzusetzen.

## CI-Bereinigung und V1.2-Folgelauf (08.12.2026)

Lauf 03 erreichte vollständigen Transfer, C36E5/Step12, reguläre Finish-Breakpoints und GDB-Detach. QEMU-Trace belegt rund 47 Minuten weitere Aktivität desselben Dienstes; der spätere PID-Wechsel passt zum 3600-s-Szenariolimit. Der Runner meldete dennoch detach_unconfirmed; Ursache weiterhin offen, kein terminaler Gesamterfolg. Die CI-Korrekturen aktualisieren historische GUI-/Build-Erwartungen, isolieren Prozessfixtures und vervollständigen den Legacy-ADB-Simulator. Keine Änderung der produktiven OTA-Sicherheitsbedingungen.
