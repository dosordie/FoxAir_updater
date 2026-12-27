# Firmware-Update mit dem FoxAir Updater unter Windows

Stand: 28. Dezember 2026 (FoxAir Updater ab v0.6.1)

Diese Anleitung beschreibt **nur den normalen Firmware-Update-Ablauf für Endanwender unter Windows**.

**Systemvoraussetzung:** Die Windows-GUI des FoxAir Updaters benötigt **mindestens Windows 10**. Windows 7 und Windows 8/8.1 werden nicht unterstützt. Alternativ kann der Updater unter Linux / Raspberry Pi verwendet werden.

Die Einrichtung der USB-/ADB-Verbindung zum LTE-Modem ist identisch mit dem Verbindungsweg für das Firmware-Backup und wird separat beschrieben:

**[LTE-Modem verbinden / Firmware-Backup](firmware_backup_lte.md)**

> [!CAUTION]
> Ein Firmwareupdate verändert die Firmware des Mainboards und erfolgt **auf eigenes Risiko**. Während des laufenden Updates Wärmepumpe und LTE-Modem **nicht stromlos machen**.
>
> Real erfolgreich bestätigt sind inzwischen vollständige Firmwarewechsel **V3.3 → V3.4**, **V1.2 / V1.3 (Auslieferungszustand) → V3.4 / V3.5**, sowie der Downgrade **V3.5 → V3.4**.
>
> FoxAir BlueLine (BL) und GreenLine (GL) mit Mainboard-Softwarecode **`82400644`** verwenden dieselbe Mainboard-Firmwarelinie. Die V3.5 ist deshalb für entsprechende BL- und GL-Geräte dieser `82400644`-Familie untereinander kompatibel. Bei unbekannten Modellen sollte vor dem Update trotzdem immer der tatsächlich ausgelesene Mainboard-Softwarecode geprüft werden.
>
> Diese realen Tests sind keine Garantie für beliebige andere Firmwarestände oder Hardwarevarianten.

## Kurzfassung

1. Update-ZIP entpacken. Firmwaredatei und JSON-Datei im selben Ordner lassen.
2. LTE-Modem verbinden. Im FoxAir Updater unter **Verbindung** die drei Schritte abarbeiten, bis **LTE-Modem verbunden** angezeigt wird.
3. **Firmwareupdate** öffnen, über **Update-Datei…** die JSON-Datei wählen und **Vorprüfung** starten.
4. Nur bei erfolgreicher Vorprüfung den Risikohinweis abhaken, auf **Firmwareupdate starten** klicken und die Abfrage bestätigen.
5. Auf die ausdrückliche Erfolgsmeldung warten. **100 % bedeuten nur, dass die Übertragung fertig ist. Wärmepumpe und LTE-Modem nicht ausschalten.**
6. Wenn die Verbindung abbricht: wieder verbinden. Der Updater liest den Update-Status dann selbst. Kein zweites Update starten.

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

FoxAir Updater starten. Die Startseite **Verbindung** führt in drei Schritten zur Verbindung. Oben im Kasten **Links / Infos** stehen alle Links (USB-Treiber, Android Platform Tools und Anleitungen).

1. **LTE-Modem anschließen:** *Lokal* wählen, wenn das LTE-Modem per USB direkt an diesem Windows-PC hängt (dafür einmalig den SIMCom-USB-Treiber installieren), oder *Remote*, wenn es am Raspberry Pi hängt. Bei Remote die IP-Adresse des Raspberry Pi eintragen.
2. **ADB-Programm (adb.exe):** Meist wird `adb.exe` automatisch gefunden; das wird dann angezeigt. Sonst die Android Platform Tools herunterladen und `adb.exe` auswählen.
3. **Verbindung prüfen:** Der Updater prüft die ADB-Verbindung alle 10 Sekunden selbst. Grün mit **LTE-Modem verbunden** bedeutet, dass das Modem im Status `device` erkannt wird. Mit **ADB prüfen** bzw. **ADB neu verbinden** lässt sich das jederzeit von Hand auslösen.

Steht die Verbindung, klappen Schritt 1 und 2 zu einer Zeile zusammen; über **Ändern…** lassen sie sich wieder öffnen. Die Statusleiste unten im Fenster zeigt jederzeit ADB-Verbindung, DTU-Version und den Zustand des Updates.

Beim Verbinden liest der Updater den gespeicherten Update-Status des LTE-Modems einmal automatisch (nur lesend). So werden auch frühere, nicht abgeschlossene Updates erkannt, egal an welchem PC sie gestartet wurden.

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

### Meldung „LTE-Modem ist offline“

Das normale Firmwareupdate braucht ein LTE-Modem mit Cloud-Verbindung. Bei DTU V1.2 meldet die Vorprüfung, wenn diese Verbindung fehlt. Dann:

1. Wurde das LTE-Modem gerade erst eingeschaltet, etwa 5 Minuten warten und die Vorprüfung wiederholen.
2. Sonst Antenne, Empfang und SIM-Karte prüfen.
3. Bleibt das LTE-Modem offline, ist das Update nur im [Offline-Modus](#9-offline-modus-experimentell) möglich.

## 5. Firmwareupdate starten

Nach erfolgreicher Vorprüfung:

1. Den Haken bei **Risiko des Firmwareupdates verstanden.** setzen.
2. Auf **Firmwareupdate starten** klicken.
3. Die zusätzliche Sicherheitsabfrage bestätigen.
4. Den Updatevorgang vollständig abwarten.

Nach dem Start läuft das Update auf dem LTE-Modem weiter. Der Updater zeigt dir den Fortschritt an.

Solange noch keine Firmwaredaten an das Mainboard übertragen werden (Vorbereitung, Vorprüfung, Dienstneustart), erscheint direkt unter **Firmwareupdate starten** der Button **Firmwareupdate sicher abbrechen**. Sobald die Übertragung beginnt, verschwindet er, weil ein sicherer Abbruch dann nicht mehr möglich ist.

![Laufendes Firmwareupdate im FoxAir Updater](LTE_update_aktiv.png)

> [!IMPORTANT]
> **100 % Übertragung, aber noch keine Erfolgsmeldung?** Warte weiter. Das Mainboard verarbeitet die Firmware noch oder der Updater kann den Abschluss noch nicht bestätigen. Wärmepumpe und LTE-Modem nicht ausschalten und kein zweites Update starten.

![Firmware vollständig übertragen, Mainboard verarbeitet noch](LTE_upload_fertig.png)

Sobald **„Das Mainboard-Firmwareupdate wurde erfolgreich abgeschlossen.“** erscheint, ist das Update des Mainboards bestätigt. Wenn das LTE-Modem danach noch nicht bereit ist, heißt das nicht, dass das Mainboard-Update fehlgeschlagen ist. **LTE-Modem nur neu starten, wenn der Updater den Neustart ausdrücklich freigibt.** Keinen Neustart erzwingen.

![Firmwareupdate erfolgreich abgeschlossen](LTE_update_erfolgreich.png)

## 6. Status und Wiederaufnahme der Anzeige

**Verbindung unterbrochen?** Ein bereits gestartetes Update läuft auf dem LTE-Modem weiter.

1. Verbindung zum LTE-Modem wiederherstellen.
2. Der Updater liest den Update-Status beim Verbinden automatisch. Unter **Status / Wiederherstellung** kann er mit **Update-Status lesen** jederzeit erneut gelesen werden, ohne ein zweites Update zu starten.

Kann der Updater den Abschluss noch nicht bestätigen, bleibt ein weiteres Update gesperrt. Warte weiter oder sichere bei einer Fehlermeldung das Diagnosepaket.

### Update hängt?

Unter **Status / Wiederherstellung** erscheint die Gruppe **Update hängt?** nur dann, wenn eine Aktion tatsächlich möglich ist. Es werden nur die gerade freigegebenen Buttons angezeigt, mit einer kurzen Anleitung:

- **Das Mainboard hat den Erfolg gemeldet, das LTE-Modem konnte den Abschluss aber nicht bestätigen:**
  1. Falls angeboten: Firmwareversion am Display der Wärmepumpe ablesen und über **Zielversion am Display bestätigen** eingeben.
  2. In der WarmLink-App prüfen, ob die Wärmepumpe online ist. *Online:* dort die angezeigte Firmwareversion prüfen. Steht dort bereits die neue Version, war das Mainboard-Update sehr wahrscheinlich erfolgreich; danach **Update-Status lesen**. Bleibt der Hinweis, Diagnosepaket speichern und melden. *Offline:* **Kommunikation kontrolliert wiederherstellen** klicken.
  3. Bleibt sie danach offline: **LTE-Modem neu starten**. Danach liest der Updater die Version erneut aus.
- **Ein früherer Update-Lauf ist übrig** (z. B. nach einem Neustart oder Stromausfall des LTE-Modems): **Lauf nachträglich abschließen** prüft zuerst, ob das Mainboard den Erfolg nachweislich gemeldet hat, und schließt den Lauf nur dann ab. Ist kein Nachweis möglich, Diagnosepaket speichern und melden.
- **Die Vorprüfung meldet Reste eines früheren Updates** und bittet um einen Neustart des LTE-Modems: **LTE-Modem neu starten** und das Update danach erneut starten.

Die Versionsanzeige in WarmLink ist nur ein Plausibilitätshinweis. Der Updater selbst wertet sie nicht als Nachweis; seine Erfolgskriterien bleiben unverändert.

### Abschluss & Aufräumen

Nach einem erfolgreichen Update (oder gleicher Firmware) sichert der Updater die Protokolle automatisch lokal, bestätigt das Ergebnis und entfernt die gespeicherten Laufdaten vom LTE-Modem. Die Buttons **Abgeschlossenes Ergebnis bestätigen** und **Gespeicherte Updatedaten löschen** erscheinen nur, wenn das nicht automatisch geklappt hat oder ein fehlgeschlagener Lauf aufgeräumt werden soll. **Gespeicherte Updatedaten löschen** ist erst möglich, wenn die Protokolle dieses Laufs lokal gespeichert sind.

## 7. Protokoll sichern

Der FoxAir Updater führt während Vorprüfung und Firmwareupdate ein sichtbares Protokoll. Zusätzlich werden bei einem Update automatische Controller-/LTE-Protokolle im Firmwareordner unter `Logs` angelegt, soweit der Ordner beschreibbar ist.

Über **Diagnosepaket speichern…** wird immer alles Verfügbare in einer ZIP-Datei gesichert: das sichtbare Programmprotokoll, die Windows-Update-Logs des Tages und, sofern das LTE-Modem per ADB erreichbar ist, die DTU-Protokolle. Ist das LTE-Modem nicht erreichbar, nimmt der Updater stattdessen das zuletzt lokal gesicherte DTU-Protokoll bzw. nur die lokalen Protokolle und weist darauf hin.

Das ist besonders sinnvoll:

- nach einem erfolgreichen Update als eigene Dokumentation;
- bei einer Warnung oder einem fehlgeschlagenen Update;
- wenn Protokolle zur Analyse weitergegeben werden sollen.

Bei Problemen möglichst **die vollständigen Protokolle sichern**, bevor Daten gelöscht oder das Programm beendet werden.

## 8. Expertenansicht und erweiterte Optionen

Im Normalfall zeigt der Updater nur die vier Seiten **Verbindung**, **Backup**, **Firmwareupdate** und **Status / Wiederherstellung**. Mit der Checkbox **Expertenansicht** unten rechts in der Statusleiste werden zusätzlich **Modem Info / LTE Diagnose**, **Update-Datei / Manifest** und **Erweitert** sowie weitere Expertenfunktionen eingeblendet (u. a. **Lauf verwerfen**, technisches Laufprotokoll, vollständige DTU-Bereinigung, **Protokoll speichern…**). Einstellungen bleiben beim Ausblenden der Expertenansicht unverändert.

Unter **Erweitert** befinden sich Optionen, die im normalen Ablauf normalerweise nicht geändert werden müssen.

- **phnixIot4G vor Firmwareupdate neu starten:** Der kontrollierte Neustart des LTE-Kommunikationsdienstes kann für den Updatepfad angefordert werden. Der Runner verifiziert dabei, dass tatsächlich eine neue, einzelne und nicht von einem Debugger belegte Dienstinstanz läuft, bevor das Update fortgesetzt wird.
- **MQTT bei Update aus:** optionale Test-/Sonderfunktion. Im normalen Updatepfad bleibt MQTT verbunden.

Die Wartungsfunktionen für persistente Statistikzähler gehören **nicht** zum normalen Firmwareupdate und sollten nur gezielt verwendet werden.

## 9. Offline-Modus (experimentell)

Der Offline-Modus ist ein eigener Update-Weg für LTE-Modems, die keine Mobilfunk- oder Cloud-Verbindung bekommen, zum Beispiel ohne Empfang oder mit abgelaufener SIM-Karte.

> [!WARNING]
> Der Offline-Modus ist bisher **nur im Simulator getestet, noch nicht an einer echten Wärmepumpe**. Hat das LTE-Modem eine Cloud-Verbindung, das normale Update verwenden.

**Voraussetzungen:**

- LTE-Modem mit **DTU V1.2**. DTU V1.0 wird abgelehnt.
- Die SIM-Karte ist eingelegt und lesbar, auch wenn sie abgelaufen ist. Mit fehlender, defekter oder PIN-gesperrter SIM-Karte geht es nicht.
- Das LTE-Modem hat die Wärmepumpe bereits erkannt.
- Das LTE-Modem war seit dem letzten Start seines LTE-Dienstes nicht mit der Cloud verbunden. Sonst lehnt der Updater den Offline-Modus ab; dann das LTE-Modem neu starten und es erneut versuchen.

**Ablauf:**

1. Unten rechts **Expertenansicht** einschalten und **Erweitert** öffnen.
2. **Offline-Modus: Update ohne Mobilfunk/Cloud** anhaken und die Abfrage bestätigen. Auf der Seite **Firmwareupdate** steht danach der Hinweis **Offline-Modus ist eingeschaltet.**
3. **Vorprüfung** und **Firmwareupdate starten** wie beim normalen Update (Abschnitte 4 und 5). Auch hier auf die ausdrückliche Erfolgsmeldung warten; 100 % Übertragung reichen nicht.
4. Am Ende startet der Updater den LTE-Dienst einmal neu. Bittet er stattdessen um einen Neustart des LTE-Modems, das LTE-Modem einmal neu starten.

Die Einstellung gilt nur, bis das Programm beendet wird. Bei Problemen bitte das Diagnosepaket speichern und melden.

Technische Details: [Offline-Modus](../OFFLINE_MODUS.md).

## Für Fortgeschrittene

Beim Remoteweg stellt der Raspberry Pi der Windows-GUI standardmäßig **ADB auf TCP 5038** und zusätzlich den ausschließlich lesenden **PHNIX-Debugstream auf TCP 5039** bereit. In der Windows-GUI wird nur die Raspberry-Pi-IP mit ADB-Port `5038` eingetragen; der Debugkanal verwendet automatisch denselben Host auf **ADB-Port + 1**.

Seit v0.5.5 prüft der Updater den Abschluss des Mainboard-Updates getrennt vom Betriebszustand des LTE-Modems. Ein nachträglicher Abschluss erfordert eine Abschlussmeldung, die zu diesem Updatevorgang gehört, und die bestätigte Zielversion bzw. einen qualifizierten Versionsnachweis. Die Zielversion wird möglichst automatisch bestätigt. Bei unklarem Abschluss speichert der Runner den Zustand und behält die Updatesperre. Nach Beginn der Übertragung steuert der originale LTE-Dienst das laufende Mainboard-Update.
