# FoxAir Updater Windows v0.5.4

Dieses Update verbessert vor allem die Stabilität und Sicherheit beim Abschluss eines Firmwareupdates.

## Was ist neu?

- **Sicherer Updateabschluss:** Auch wenn bereits 100 % angezeigt werden, wartet der Updater auf die Bestätigung, dass das Mainboard die Firmware übernommen hat und der Updatevorgang auf dem LTE-Modem abgeschlossen ist.
- **Bessere Fehlererkennung:** Bleibt die Abschlussbestätigung nach der Übertragung länger als 15 Minuten aus oder hängt die Kommunikation fest, meldet der Updater einen unklaren Abschluss und sichert die Diagnose. Es wird kein zweites Update gestartet.
- **Verbesserte Wiederaufnahme:** Nach einem Absturz des PHNIX-Kommunikationsdienstes wird der fortgesetzte Updatevorgang zuverlässiger überwacht.
- **Neuer Button „LTE-Modem neu starten“:** Unter **Erweitert** kann das LTE-Modem jetzt separat neu gestartet werden, sofern kein Update aktiv oder ungeklärt ist.

## Was tun, wenn das Update bei 100 % stehen bleibt?

1. Wärmepumpe und LTE-Modem eingeschaltet lassen. 100 % bedeutet zunächst nur, dass die Firmwaredaten übertragen wurden.
2. Falls der Updater einen unklaren Abschluss meldet, über **Status prüfen** den aktuellen Zustand erneut abfragen. Ein verspäteter erfolgreicher Abschluss kann dadurch erkannt werden.
3. Wenn der Updater einen Mainboard-Erfolg meldet, aber die neue Firmwareversion noch nicht bestätigen kann, die tatsächlich angezeigte Firmwareversion am Wärmepumpendisplay prüfen.
4. Ist unter **Erweitert** der Button **„Zielversion am Display bestätigen“** freigegeben, die abgelesene Version dort eingeben (z. B. `0035` für V3.5).
5. Meldet das Mainboard Erfolg, hängt aber die Kommunikation des LTE-Modems, kann unter **Erweitert** **„Kommunikation kontrolliert wiederherstellen“** ausgeführt werden. Der Updater löst dabei die Updateüberwachung kontrolliert und prüft anschließend Dienst und Verbindung.
6. Hilft das nicht und läuft das Update insgesamt seit mindestens 45 Minuten, wird **„LTE-Modem neu starten“** freigegeben, sofern das Mainboard den Abschluss gemeldet hat, die Zielversion bestätigt ist und alle weiteren Sicherheitsprüfungen erfolgreich sind. Nach dem Neustart die Version am Display **erneut** bestätigen; eine Bestätigung von vor dem Neustart wird bewusst nicht übernommen.
7. Bleibt der Abschluss unklar, das Diagnosepaket sichern und zur Fehleranalyse bereitstellen. Kein weiteres Firmwareupdate und keinen Neustart erzwingen.

Die manuelle Versionsbestätigung dokumentiert die laufende Firmwareversion. Sie allein beendet das Update nicht.

## Wann kann ich das LTE-Modem neu starten?

Wenn kein Firmwareupdate läuft oder ungeklärt ist, z. B. wenn WarmLink keine Verbindung mehr hat:

1. Unter **Erweitert** auf **LTE-Modem neu starten** klicken.
2. Die Sicherheitsabfrage bestätigen.
3. Nach dem Neustart die Verbindung erneut prüfen.

Dabei wird nur das LTE-Modem neu gestartet, nicht die Wärmepumpe. WarmLink und ADB sind vorübergehend nicht erreichbar.

**Wichtig:** Kommunikations-Recovery und Modem-Neustart bei einem festgefahrenen Firmwareupdate sind auf unterstützten DTUs (V1.0 und V1.2) nur **manuell** per Button verfügbar und werden vor der Ausführung auf der DTU erneut vollständig geprüft. Die Wiederherstellung eines festgefahrenen Abschlusses erfolgt ausschließlich manuell; es gibt keinen automatischen Modem-Neustart. Die abschließenden Tests der Windows-Version auf echter Hardware wurden vom Projektbetreiber erfolgreich gemeldet. Die automatische Versionsabfrage per Debugger bleibt dem Simulator vorbehalten.

## Hinweise

- DTU V1.0 und V1.2 werden weiterhin unterstützt. Reguläre Updates und Gleichversionserkennung wurden für beide Versionen im Simulator geprüft.
- Die automatische Wiederaufnahme nach einem Dienstabsturz wurde für V1.2 erfolgreich getestet, auch mit der vollständigen V3.5-Firmware. Die Wiederaufnahme bei V1.0 und ein Absturz unmittelbar am Ende der Übertragung sind noch Gegenstand der Untersuchung.
- Die Verbesserungen am gemeinsamen Update-Runner stehen auch unter Linux / Raspberry Pi zur Verfügung.
- ADB / Android Platform Tools sind weiterhin separat erforderlich. Die Windows-Dateien sind nicht kommerziell signiert; Windows SmartScreen kann deshalb eine Warnung anzeigen.

Firmwareupdates erfolgen wie bisher auf eigenes Risiko.

Weitere technische Informationen: [Issue #71](https://github.com/dosordie/FoxAir_updater/issues/71).
