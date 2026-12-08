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

## Vorbereitete Sendekomponente

`tools/testvm/work_lab/serial_scheduler.py` enthält eine separat geprüfte
Sendewarteschlange. Sie wird **noch nicht vom Emulator verwendet** und ist keine
Behauptung, dass der Step-6-Fehler damit bereits behoben wäre.

- Monotone Fristen, keine Sleep-Aufrufe während Staging/Promotion.
- C371 hat Vorrang vor bereits fälligen Statusmeldungen.
- Getrennter Antwortvorlauf und Mindestabstand zwischen vollständigen Frames.
- Angefangene Frames werden bei partiellen Schreibvorgängen nicht vermischt.
- EAGAIN/EINTR behalten alle Bytes und setzen eine endliche Wiederholungsfrist.
- Statuswiederholungen werden zusammengefasst, ohne die Frist ständig zu
  verschieben. Ein Status darf dabei nicht durch einen anderen ersetzt werden.
- Veraltete, noch nicht begonnene Statuswiederholungen sind gezielt löschbar.

Die Vorgaben 40 ms Antwortvorlauf und 200 ms Frameabstand sind **Lab-Kandidaten**,
keine gemessenen Herstellervorgaben. Sie müssen anhand der tatsächlichen UART-
Reads und des unveränderten PHNIX-Workers dynamisch überprüft werden.

## Integration nach Freigabe der VM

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
