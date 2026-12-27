# FoxAir Updater Windows v0.6.1

Neu ist vor allem ein **Offline-Modus (experimentell)** für LTE-Modems ohne Mobilfunk- oder Cloud-Verbindung. Das normale Firmwareupdate läuft ab wie bisher.

## Was ist neu?

- **Offline-Modus:** Damit ist ein Firmwareupdate auch möglich, wenn das LTE-Modem kein Netz hat oder die SIM-Karte abgelaufen ist. Einschalten: **Expertenansicht → Erweitert → Offline-Modus**.
- **Hinweis bei Offline-Modem:** Bei DTU V1.2 erkennt die Vorprüfung, wenn das LTE-Modem keine Verbindung zur Cloud hat, und erklärt, was zu tun ist.
- **Verständliche Fehlermeldungen:** Schlägt die Vorprüfung fehl, steht der Grund jetzt direkt im Fenster und nicht mehr nur im Protokoll.
- **Kein Einfrieren mehr bei sehr vielen Protokollzeilen:** Massenhaft gleiche Zeilen werden gekürzt.
- **Diagnose stört den LTE-Dienst nicht mehr:** Das Speichern eines Diagnosepakets konnte bisher einen Neustart des LTE-Dienstes auslösen.

## Wichtig zum Offline-Modus

- Er ist bisher **nur im Simulator getestet, noch nicht an einer echten Wärmepumpe**.
- Er funktioniert nur mit **DTU V1.2**.
- Die SIM-Karte muss eingelegt und lesbar sein, auch wenn sie abgelaufen ist. Ohne SIM-Karte oder mit PIN-Sperre geht es nicht.
- Hat das LTE-Modem eine Cloud-Verbindung, bitte das normale Update verwenden.

## Hinweise

- Anleitung: [Firmware-Update unter Windows](https://github.com/dosordie/FoxAir_updater/blob/main/docs/HowTo/firmware_update_windows.md#9-offline-modus-experimentell).
- ADB / Android Platform Tools sind weiterhin separat erforderlich. Die Windows-Dateien sind nicht kommerziell signiert.

Firmwareupdates erfolgen wie bisher auf eigenes Risiko.
