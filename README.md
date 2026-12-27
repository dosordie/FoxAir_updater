# FoxAir Updater

Ein inoffizielles Werkzeug zum **Sichern, Prüfen und Aktualisieren der Mainboard-Firmware** von FoxAir-/PHNIX-Wärmepumpen.

Der Schwerpunkt liegt auf einer möglichst sicheren und nachvollziehbaren Bedienung unter **Windows**. Für Diagnose und Entwicklung stehen zusätzlich Linux-/Raspberry-Pi-Werkzeuge zur Verfügung.

> [!CAUTION]
> ## Firmwareupdates erfolgen auf eigenes Risiko
>
> Die **FoxAir BlueLine (BL)** und **FoxAir GreenLine(GL)** verwenden denselben Mainboard-Softwarecode **`82400644`** **BlueLine und GreenLine mit diesem Softwarecode verwenden dieselbe Mainboard-Firmwarelinie; die FW ist daher zwischen entsprechenden BL- und GL-Geräten der `82400644`-Familie kompatibel.**
>
> Wärmepumpe und LTE-Modul während eines laufenden Firmwareupdates nicht stromlos machen.
>
> **Nutzung ausschließlich auf eigenes Risiko.** Der Ersteller übernimmt keine Gewährleistung oder Haftung für Schäden oder Folgeschäden.

FoxAir Updater ist kein offizielles FoxAir- oder PHNIX-Produkt.

Für normale Steuerung, Modbus-Auswertung und Diagnose gibt es das Schwesterprojekt **[FoxAir Control](https://github.com/dosordie/FoxAir_Control)**.

## 💙 Unterstützung

Ich entwickle dieses Tool in meiner Freizeit.  
Wenn es dir hilft, freue ich mich über eine kleine Spende:

[![Spenden via PayPal](https://img.shields.io/badge/Spenden-PayPal-blue.svg?logo=paypal)](https://www.paypal.com/paypalme/AuhuberD)

---

## Windows-Version herunterladen

Die Windows-Version ist der empfohlene Weg für Endanwender.

Sie steht als **Portable-ZIP** und **Setup-EXE** auf der Releases-Seite bereit:

**[FoxAir Updater – GitHub Releases](https://github.com/dosordie/FoxAir_updater/releases)**

Eine separate Python-Installation ist nicht notwendig.

Für die Verbindung zum LTE-Modul wird **ADB** benötigt. ADB selbst wird aus Lizenz- und Wartungsgründen nicht mitgeliefert; die Anwendung verlinkt die offiziellen Android Platform Tools und die passende USB-/LTE-Anleitung.

> [!NOTE]
> Die Windows-Builds sind derzeit nicht mit einem kommerziellen Code-Signing-Zertifikat signiert. Windows SmartScreen kann deshalb beim ersten Start **„Der Computer wurde durch Windows geschützt“** anzeigen.
>
> Wenn die Datei bewusst von der offiziellen GitHub-Releases-Seite geladen wurde, **Weitere Informationen** und anschließend **Trotzdem ausführen** wählen.

---

## Was kann der FoxAir Updater?

Die Windows-Anwendung bietet unter anderem:

- Verbindung zum FoxAir-/PHNIX-LTE-Modul per USB;
- alternativ Verbindung über einen Raspberry Pi im Netzwerk;
- Firmware- und Diagnose-Backup vom LTE-Modul;
- Prüfung einer Firmwaredatei vor dem Update;
- automatische Prüfung von Dateigröße und Prüfsummen;
- Anzeige des Updatefortschritts;
- Fortsetzen der Statusanzeige nach einem kurzzeitigen Verbindungsverlust;
- Diagnose von LTE, SIM, Cloud-Verbindung und Mainboard;
- experimenteller Offline-Modus für LTE-Modems ohne Mobilfunk- oder Cloud-Verbindung (nur DTU V1.2);
- Export von Protokollen und Diagnosepaketen;
- erweiterte Wartungs- und Diagnosefunktionen für erfahrene Anwender.

Die Firmwaredatei wird vor dem Start geprüft. Ein Update wird nicht allein deshalb als erfolgreich betrachtet, weil die Datenübertragung 100 % erreicht hat: Das Programm wartet zusätzlich darauf, dass das Mainboard die neue Firmware vollständig geprüft und übernommen hat.

---

## Firmware-Versionen

### Aktuell real getestet

| Ausgangsversion | Zielversion | Status |
|---|---|---|
| V3.3 | V3.4 | ✅ real erfolgreich getestet |
| V1.2 | V3.4 | ✅ real erfolgreich getestet |
| V3.3 | V3.3 | ✅ gleiche Version wird korrekt abgelehnt |
| V3.4 / andere | V3.5 | ✅ real erfolgreich getestet |
| V3.5 | V3.4 | ✅ Downgrade real erfolgreich getestet |

### V3.5: BlueLine und GreenLine

Der Softwarecode `82400644` ist unter anderem bei Geräten der GL- und BL-Reihen belegt. Damit gilt für Geräte dieser Firmwarefamilie:

> **Die Mainboard-Firmware ist nicht grundsätzlich an die Bezeichnung BlueLine oder GreenLine gebunden. Entscheidend ist die gemeinsame Mainboard-Firmwarefamilie `82400644`.**

Die vorliegende V3.5 kann deshalb auf entsprechenden GreenLine-/GL-Geräten und BlueLine-/BL-Geräten derselben `82400644`-Familie verwendet werden.

Bei einem unbekannten Modell sollte trotzdem immer zuerst der tatsächlich ausgelesene Mainboard-Softwarecode geprüft werden.

---

## Typischer Ablauf unter Windows

1. FoxAir Updater herunterladen und starten.
2. LTE-Modul per USB oder Remote-ADB verbinden.
3. Unter **Verbindung** prüfen, ob das Gerät erreichbar ist.
4. Optional vorher ein Backup erstellen.
5. Unter **Firmwareupdate** die Update-Datei bzw. Firmware auswählen.
6. **Vorprüfung** ausführen.
7. Nur bei erfolgreicher Vorprüfung das Firmwareupdate starten.
8. Wärmepumpe und LTE-Modul während des Updates eingeschaltet lassen.
9. Warten, bis der Updater ausdrücklich meldet, dass das Mainboard-Firmwareupdate erfolgreich abgeschlossen wurde.
10. Bei Bedarf anschließend Protokoll oder Diagnosepaket speichern.

Die ausführliche Schritt-für-Schritt-Anleitung gibt es hier:

**[Firmwareupdate unter Windows](docs/HowTo/firmware_update_windows.md)**

---

## Offline-Modus (experimentell)

Das normale Firmwareupdate braucht ein LTE-Modem mit Cloud-Verbindung. Seit v0.6.1 gibt es für LTE-Modems ohne Netz oder mit abgelaufener SIM-Karte einen eigenen Offline-Modus in der Expertenansicht.

- Nur für **DTU V1.2**; die SIM-Karte muss eingelegt und lesbar sein.
- Bisher **nur im Simulator getestet, noch nicht an einer echten Wärmepumpe**.

Bedienung: **[Offline-Modus in der Windows-Anleitung](docs/HowTo/firmware_update_windows.md#9-offline-modus-experimentell)**. Technische Details: **[docs/OFFLINE_MODUS.md](docs/OFFLINE_MODUS.md)**.

---

## Was passiert bei einem Verbindungsverlust?

Nach dem Start läuft der eigentliche Firmwarevorgang auf dem LTE-Modul weiter.

Ein kurzzeitiger Verlust der Windows- oder ADB-Verbindung beendet einen bereits laufenden Updatevorgang daher normalerweise nicht.

Nach Wiederherstellung der Verbindung kann über **Status prüfen** der aktuelle Zustand erneut eingelesen werden. Dadurch wird **kein zweites Firmwareupdate gestartet**.

Das LTE-Modul bzw. die Wärmepumpe sollte während eines laufenden Updates trotzdem nicht absichtlich neu gestartet oder stromlos gemacht werden.

Seit v0.5.4 werden Firmwareübertragung, Mainboard-Erfolg und Abschluss des LTE-Hooks getrennt überwacht. Bleibt der Abschluss unklar, sichert der Runner den Zustand und hält die Update-Sperre. Über **Status prüfen** kann ein später bestätigter Abschluss erneut eingelesen werden. Bitte bei einem gesicherten Fehlerzustand das Diagnosepaket speichern, statt ein zweites Update oder einen Neustart zu erzwingen.

---

## Screenshots

> [!NOTE]
> Die Screenshots zeigen den grundsätzlichen Aufbau der Windows-GUI. Einzelne Texte und Optionen können je nach Programmversion abweichen.

| Verbindung | Backup |
|---|---|
| <img src="docs/DTU_1_connect.png" width="520" alt="FoxAir Updater Verbindung"> | <img src="docs/DTU_2_Backup.png" width="520" alt="FoxAir Updater Backup"> |

| Firmwareupdate | Modem Info / LTE Diagnose (Expertenansicht) |
|---|---|
| <img src="docs/DTU_3_update.png" width="520" alt="FoxAir Updater Firmwareupdate"> | <img src="docs/DTU_4_info.png" width="520" alt="FoxAir Updater Modem Info"> |

---

## Firmwaredateien

Firmwaredateien werden **nicht über dieses öffentliche GitHub-Repository verteilt**.

Der Updater lädt nicht automatisch irgendeine Mainboard-Firmware aus diesem Repository. Eine Firmwaredatei muss bewusst ausgewählt bzw. als passendes Updatepaket bereitgestellt werden.

Vor dem Update prüft der Updater unter anderem:

- Firmware-/Softwarecode;
- Firmwareversion;
- Dateigröße;
- Prüfsummen;
- Zusammengehörigkeit der ausgewählten Update-Dateien.

Die Firmwaredatei selbst wird dabei nicht verändert.

---

## Firmware-Backup

Unter Windows ist die grafische Backup-Funktion der empfohlene Weg.

Damit lassen sich die für Diagnose und Wiederherstellung interessanten Daten des LTE-Moduls sichern, ohne sie zu verändern.

Ausführliche Anleitung:

**[LTE-Modul verbinden und Firmware-Backup erstellen](docs/HowTo/firmware_backup_lte.md)**

Firmware- und Gerätedateien aus dem LTE-Modul sollten nicht ungeprüft öffentlich geteilt werden.

---

## Erweiterte Diagnose

Im Programm gibt es zusätzliche Diagnose- und Wartungsfunktionen, die für ein normales Firmwareupdate nicht benötigt werden.

Dazu gehören unter anderem:

- LTE-/SIM-Informationen;
- Cloud-/Verbindungsdiagnose;
- Mainboard-Informationen;
- LTE-DTU-Debugmonitor;
- Diagnosepaket;
- erweiterte Updateoptionen;
- kontrollierter Neustart des PHNIX-Dienstes bzw. des LTE-Modems unter **Erweitert**;
- Wartung ausgewählter interner Statistikzähler.

Seit v0.5.5 werden Mainboard-Erfolg, LTE-Betrieb und Bereitschaft für das nächste Update unabhängig bewertet. Bei eindeutig nachgewiesenem Mainboard-Erfolg kann der Updater einen manuellen LTE-Modem-Neustart ohne die bisherige 45-Minuten-Wartezeit freigeben. Die Zielversion wird nach Möglichkeit passiv aus dem DTU-Dienst gelesen; die Display-Bestätigung bleibt eine Rückfalloption. Ein unklarer Abschluss bleibt gesichert. Kein automatischer Modem-Neustart; automatischer Detach und experimentelle Debugger-Versionsabfrage bleiben Lab-only.

Unter **Erweitert** können alte Updatevorgänge nachträglich abgeschlossen oder nach Sicherheitsprüfung und Diagnosesicherung bewusst ohne Erfolgsmeldung verworfen werden. Die Vorprüfung bewertet den tatsächlichen DTU-Zustand vor jedem neuen Update.

Für ein normales Update sollten diese Einstellungen unverändert bleiben.

---

## Linux / Raspberry Pi

Für erfahrene Anwender gibt es weiterhin einen Linux-/Raspberry-Pi-Weg. Normale Firmwareupdates verwenden dort jetzt denselben **autonomen DTU-Runner** wie die Windows-Version.

Installation als normaler Benutzer:

```sh
cd ~
wget -O install.sh \
  https://raw.githubusercontent.com/dosordie/FoxAir_updater/main/updater/linux/install.sh
bash install.sh
```

Danach stehen unter anderem folgende Befehle zur Verfügung:

```text
./foxair-updater status
./foxair-updater check MANIFEST
./foxair-updater update MANIFEST
./foxair-updater restore
./foxair-updater download
./foxair-updater manifest FIRMWARE ...
./foxair-updater version
```

Beim normalen `update` ist die vollständige Firmware-/Manifestprüfung immer aktiv; ein `--full`-Schalter ist dafür nicht mehr nötig. Eine bereits installierte identische Firmware wird automatisch erkannt, deshalb gibt es keinen separaten Endanwender-`same-version`-Befehl mehr.

Nach dem Start läuft der OTA persistent auf dem LTE-Modem weiter. Der autonome Runner kann bei einem Ausfall von `phnixIot4G` den Dienst kontrolliert neu starten, das Monitoring wieder anbinden und einen begonnenen Transfer anhand des persistenten OTA-Zustands fortsetzen. Bei erfolgreichem Abschluss wird zuerst ein lokales Diagnosearchiv gespeichert und verifiziert; erst danach folgen ACK und Cleanup der gespeicherten Daten dieses OTA-Laufs. Fehler-/Recovery-Daten bleiben erhalten.

Der Raspberry Pi kann zusätzlich als **Netzwerk-Server für die Windows-GUI** verwendet werden. Der Linux-Installer richtet dafür zwei zunächst deaktivierte Dienste ein:

```text
Windows-GUI
  ├─ ADB         → Raspberry Pi :5038 → LTE-Modem
  └─ PHNIX Debug → Raspberry Pi :5039 → USB Interface 04 (read-only)
```

Der Zugriff wird bei Bedarf über den normalen Launcher gestartet:

```sh
./foxair-updater remote start
./foxair-updater remote status
```

Für einen dauerhaften Start beim Booten steht `./foxair-updater remote enable` zur Verfügung. Der PHNIX-Debugstream ist bewusst nur lesend; für diesen Windows-Remoteweg ist kein `ser2net` erforderlich.

Die **maßgebliche ausführliche Linux-/Raspberry-Pi-Anleitung** steht unter **[updater/linux/README.md](updater/linux/README.md)**.

Für Endanwender unter Windows ist die grafische Anwendung normalerweise deutlich einfacher.

---

## Weitere Dokumentation

- **[Firmwareupdate unter Windows](docs/HowTo/firmware_update_windows.md)**
- **[Endanwender-Anleitung](docs/HowTo/PHNIX_UPDATER_ENDANWENDER.md)**
- **[Offline-Modus (experimentell, nur DTU V1.2)](docs/OFFLINE_MODUS.md)**
- **[LTE-Modul / Firmware-Backup](docs/HowTo/firmware_backup_lte.md)**
- **[Technische Reverse-Engineering-Dokumentation](docs/reverse_engineering/)**

Die technischen Dokumente enthalten bewusst deutlich mehr interne Details als diese README.

---

## Projektumfang

FoxAir Updater beschäftigt sich mit:

- Mainboard-Firmwareupdates;
- Firmware-Backup;
- Update- und Recovery-Verhalten;
- LTE-DTU-/PHNIX-Kommunikation;
- Firmwareanalyse und Reverse Engineering;
- Diagnose- und Validierungswerkzeugen.

Für normale Wärmepumpensteuerung, Registeranzeige und Modbus-Parametrierung ist **[FoxAir Control](https://github.com/dosordie/FoxAir_Control)** das passendere Projekt.

---

## Lizenz

Dieses Repository steht unter der **GNU General Public License v3.0**, SPDX-Kennung **`GPL-3.0-only`**.

Siehe [LICENSE](LICENSE).

Weitergabe und Änderungen sind damit erlaubt. Abgeleitete Werke müssen bei Weitergabe ebenfalls unter den Bedingungen der GPLv3 stehen und der zugehörige Quellcode muss gemäß den Lizenzbedingungen verfügbar gemacht werden.

Die GPL enthält ausdrücklich einen Gewährleistungs- und Haftungsausschluss.
