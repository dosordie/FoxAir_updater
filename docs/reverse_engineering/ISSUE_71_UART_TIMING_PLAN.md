# Issue 71 — Vorbereitung des nicht blockierenden UART-Simulators

Ausgangsstand: Simulatorbranch `VM_OTA_Simulator`, Commit `5a54555`.
Entwicklung: `work/issue-71-simulator-timing`. Kein Deployment auf die belegte VM.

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
Die Vollübertragung V1.0/V3.5 mit Original-ELF, Runner `81dc88a` und neuem
UART-Timing läuft zur weiteren Abnahme. Ein endgültiger Step-6-Fix ist damit
noch nicht bewiesen. Keine produktiven Recovery-Gates verändert.

Der vorherige Benutzerlauf `20261208-143021-7500`, inklusive Payload,
temporärer Display-Datei und regulärer Diagnose-/UART-Dateien, wurde vor dem
Reset unter `/home/lte/issue71-timing-before` gesichert. Dessen Abschluss-
Watchdog bestätigt `board_completion_timeout`, C36E5 bei Step6; der im Status
gehaltene Offset ist ausdrücklich nicht mit einem frischen OTA_INFO-Read
gleichzusetzen.
