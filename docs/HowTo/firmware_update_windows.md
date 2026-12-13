# Firmware-Update mit dem FoxAir Updater unter Windows

Stand: 13. Dezember 2026

Diese Anleitung beschreibt **nur den normalen Firmware-Update-Ablauf für Endanwender unter Windows**.

**Systemvoraussetzung:** Die Windows-GUI des FoxAir Updaters benötigt **mindestens Windows 10**. Windows 7 und Windows 8/8.1 werden nicht unterstützt. Alternativ kann der Updater unter Linux / Raspberry Pi verwendet werden.

Die Einrichtung der USB-/ADB-Verbindung zum LTE-Modem ist identisch mit dem Verbindungsweg für das Firmware-Backup und wird separat beschrieben:

**[LTE-Modem verbinden / Firmware-Backup](firmware_backup_lte.md)**

> [!CAUTION]
> Ein Firmwareupdate verändert die Firmware des Mainboards und erfolgt **auf eigenes Risiko**. Während des laufenden Updates Wärmepumpe und LTE-Modem **nicht stromlos machen**.
>
> Real erfolgreich bestätigt sind inzwischen vollständige Firmwarewechsel **V3.3 → V3.4**, **V1.2 / V1.3 (Auslieferungszustand) → V3.4 / V3.5**, sowie der Downgrade **V3.5 → V3.4**.
>
> Die untersuchte **V3.5 stammt von einer FoxAir BlueLine (BL)**. BlueLine und GreenLine (GL) mit Mainboard-Softwarecode **`82400644`** verwenden dieselbe Mainboard-Firmwarelinie. Die V3.5 ist deshalb für entsprechende BL- und GL-Geräte dieser `82400644`-Familie untereinander kompatibel. Bei unbekannten Modellen sollte vor dem Update trotzdem immer der tatsächlich ausgelesene Mainboard-Softwarecode geprüft werden.
>
> Diese realen Tests sind keine Garantie für beliebige andere Firmwarestände oder Hardwarevarianten.

## Kurzfassung

1. Update-ZIP entpacken. Firmwaredatei und JSON-Datei im selben Ordner lassen.
2. LTE-Modem verbinden. Im FoxAir Updater unter **Verbindung** prüfen, ob das Modem erkannt wird.
3. **Firmwareupdate** öffnen, über **Update-Datei…** die JSON-Datei wählen und **Vorprüfung** starten.
4. Nur bei erfolgreicher Vorprüfung den Risikohinweis abhaken, auf **Firmwareupdate starten** klicken und die Abfrage bestätigen.
5. Auf die ausdrückliche Erfolgsmeldung warten. **100 % bedeuten nur, dass die Übertragung fertig ist. Wärmepumpe und LTE-Modem nicht ausschalten.**
6. Wenn die Verbindung abbricht: wieder verbinden und **Status prüfen** wählen. Kein zweites Update starten.

## 1. Updatepaket vorbereiten

Die für ein Update verteilte ZIP-Datei enthält normalerweise:

- die eigentliche **Firmwaredatei**;
- eine dazugehörige **Update-Datei im JSON-Format**.

Die JSON-Datei enthält die zum Update gehörenden Firmwareinformationen und Prüfdaten. Beide Dateien gehören zusammen.

1. Die erhaltene ZIP-Datei in einen **lokalen Ordner auf dem Windows-PC entpacken**.
2. Firmwaredatei und JSON-Datei im selben Ordner belassen und nicht umbenennen.

> [!IMPORTANT]
> Firmwaredateien werden **nicht über das öffentliche GitHub-Repository bereitgestellt**. Sie werden separat über die vorgesehenen Foren-/Community-Kanäle verteilt.
>
> Firmwarepakete bitte **nicht eigenständig öffentlich spiegeln, in öffentliche Repositories hochladen oder anderweitig öffentlich bereitstellen**.

## 2. Verbindung zum LTE-Modem herstellen

FoxAir Updater starten und unter **Verbindung** die ADB-Verbindung prüfen.

Das LTE-Modem muss erreichbar sein und von ADB im Status `device` erkannt werden.

Falls die Verbindung noch nicht eingerichtet ist, zuerst die separate Anleitung verwenden:

**[Firmware-Backup des LTE-Modems über Micro-USB](firmware_backup_lte.md)**

Dort sind sowohl der direkte Anschluss an einen Windows-PC als auch der neue Raspberry-Pi-Serverweg beschrieben.

## 3. Update-Datei laden

1. Im FoxAir Updater die Registerkarte **Firmwareupdate** öffnen.
2. Auf **Update-Datei…** klicken.
3. Die zum Firmwarepaket gehörende **JSON-Datei** auswählen.
4. Prüfen, ob die angezeigten Informationen zur vorgesehenen Firmware passen und die Firmwaredatei als vorhanden erkannt wird.

## 4. Vorprüfung durchführen

Auf **Vorprüfung** klicken.

Die Vorprüfung kontrolliert unter anderem Update-Datei, Prüfsummen, verfügbaren Speicherplatz und den Zustand des LTE-Modems. Dabei wird **noch keine Firmware an das Mainboard übertragen**.

Nur fortfahren, wenn **Vorprüfung erfolgreich** angezeigt wird.

> [!WARNING]
> Schlägt die Vorprüfung fehl, das Firmwareupdate **nicht starten**. Die Fehlermeldungen stehen im Protokoll und sollten für die weitere Analyse gesichert werden.

## 5. Firmwareupdate starten

Nach erfolgreicher Vorprüfung:

1. Den Haken bei **Risiko des Firmwareupdates verstanden.** setzen.
2. Auf **Firmwareupdate starten** klicken.
3. Die zusätzliche Sicherheitsabfrage bestätigen.
4. Den Updatevorgang vollständig abwarten.

Nach dem Start läuft das Update auf dem LTE-Modem weiter. Der Updater zeigt dir den Fortschritt an.

![Laufendes Firmwareupdate im FoxAir Updater](LTE_update_aktiv.png)

> [!IMPORTANT]
> **100 % Übertragung, aber noch keine Erfolgsmeldung?** Warte weiter. Das Mainboard verarbeitet die Firmware noch oder der Updater kann den Abschluss noch nicht bestätigen. Wärmepumpe und LTE-Modem nicht ausschalten und kein zweites Update starten.

![Firmware vollständig übertragen, Mainboard verarbeitet noch](LTE_upload_fertig.png)

Sobald **„Das Mainboard-Firmwareupdate wurde erfolgreich abgeschlossen.“** erscheint, ist das Update des Mainboards bestätigt. Wenn das LTE-Modem danach noch nicht bereit ist, heißt das nicht, dass das Mainboard-Update fehlgeschlagen ist. **LTE-Modem nur neu starten, wenn der Updater den Neustart ausdrücklich freigibt.** Keinen Neustart erzwingen.

![Firmwareupdate erfolgreich abgeschlossen](LTE_update_erfolgreich.png)

## 6. Status und Wiederaufnahme der Anzeige

**Verbindung unterbrochen?** Ein bereits gestartetes Update läuft auf dem LTE-Modem weiter.

1. Verbindung zum LTE-Modem wiederherstellen.
2. Im Updater **Status prüfen** klicken. Damit siehst du den aktuellen Stand, ohne ein zweites Update zu starten.

Kann der Updater den Abschluss noch nicht bestätigen, bleibt ein weiteres Update gesperrt. Warte weiter oder sichere bei einer Fehlermeldung das Protokoll. Ein sicherer Abbruch ist nur möglich, solange noch keine Firmware an das Mainboard übertragen wurde.

## 7. Protokoll sichern

Der FoxAir Updater führt während Vorprüfung und Firmwareupdate ein sichtbares Protokoll. Zusätzlich werden bei einem Update automatische Controller-/LTE-Protokolle im Firmwareordner unter `Logs` angelegt, soweit der Ordner beschreibbar ist.

Das sichtbare Protokoll kann über **Protokoll speichern…** als Datei gesichert werden.

Das ist besonders sinnvoll:

- nach einem erfolgreichen Update als eigene Dokumentation;
- bei einer Warnung oder einem fehlgeschlagenen Update;
- wenn Protokolle zur Analyse weitergegeben werden sollen.

Bei Problemen möglichst **die vollständigen Protokolle sichern**, bevor Daten gelöscht oder das Programm beendet werden.

## 8. Erweiterte Optionen

Unter **Erweitert** befinden sich Optionen, die im normalen Ablauf normalerweise nicht geändert werden müssen.

- **phnixIot4G vor Firmwareupdate neu starten:** Der kontrollierte Neustart des LTE-Kommunikationsdienstes kann für den Updatepfad angefordert werden. Der Runner verifiziert dabei, dass tatsächlich eine neue, einzelne und nicht von einem Debugger belegte Dienstinstanz läuft, bevor das Update fortgesetzt wird.
- **MQTT bei Update aus:** optionale Test-/Sonderfunktion. Im normalen Updatepfad bleibt MQTT verbunden.

Die Wartungsfunktionen für persistente Statistikzähler gehören **nicht** zum normalen Firmwareupdate und sollten nur gezielt verwendet werden.

## Für Fortgeschrittene

Beim Remoteweg stellt der Raspberry Pi der Windows-GUI standardmäßig **ADB auf TCP 5038** und zusätzlich den ausschließlich lesenden **PHNIX-Debugstream auf TCP 5039** bereit. In der Windows-GUI wird nur die Raspberry-Pi-IP mit ADB-Port `5038` eingetragen; der Debugkanal verwendet automatisch denselben Host auf **ADB-Port + 1**.

Seit v0.5.5 prüft der Updater den Abschluss des Mainboard-Updates getrennt vom Betriebszustand des LTE-Modems. Ein nachträglicher Abschluss erfordert eine Abschlussmeldung, die zu diesem Updatevorgang gehört, und die bestätigte Zielversion bzw. einen qualifizierten Versionsnachweis. Die Zielversion wird möglichst automatisch bestätigt. Bei unklarem Abschluss speichert der Runner den Zustand und behält die Updatesperre. Nach Beginn der Übertragung steuert der originale LTE-Dienst das laufende Mainboard-Update.
