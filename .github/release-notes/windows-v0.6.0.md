# FoxAir Updater Windows v0.6.0

Diese Version macht den FoxAir Updater vor allem **einfacher zu bedienen**. Am eigentlichen Firmwareupdate und an seinen Sicherheitsprüfungen ändert sich nichts.

## Was ist neu?

- **Aufgeräumte Oberfläche:** Normal sind nur noch vier Seiten zu sehen: **Verbindung**, **Backup**, **Firmwareupdate** und **Status / Wiederherstellung**. Alle weiteren Funktionen erscheinen über das Häkchen **Expertenansicht** unten rechts. Einstellungen bleiben dabei erhalten.
- **Verbindung in drei Schritten:** LTE-Modem anschließen, adb.exe festlegen, Verbindung prüfen. Steht die Verbindung, klappen die ersten beiden Schritte zusammen.
- **Statusleiste:** Zeigt jederzeit, ob das LTE-Modem verbunden ist, die DTU-Version und ob gerade ein Update läuft. Die Verbindung wird alle 10 Sekunden geprüft.
- **Update-Status wird beim Verbinden automatisch gelesen.** Ein früher gestartetes oder übrig gebliebenes Update wird so sofort erkannt.
- **„Update hängt?“:** Unter **Status / Wiederherstellung** erscheint nur dann eine Hilfe mit den passenden Schritten und Buttons, wenn sie wirklich gebraucht wird.
- **Sicher abbrechen** steht direkt unter **Firmwareupdate starten**, solange ein Abbruch noch möglich ist.
- **Diagnosepaket speichern** sichert immer alles, was verfügbar ist, auch ohne Verbindung zum LTE-Modem.
- **Gespeicherte Updatedaten löschen** geht erst, wenn die Protokolle dieses Updates lokal gesichert sind.
- **Kleinere Verbesserungen:** Das Fenster passt sich an die Bildschirmgröße an, alle Dialoge haben deutsche Ja/Nein-Buttons, und während eines Updates ist kein Backup möglich.
- **Originalzustand prüfen** erkennt jetzt auch LTE-Modems mit DTU V1.0.

## Hinweise

- Die Anleitung mit neuen Screenshots: [Firmware-Update unter Windows](https://github.com/dosordie/FoxAir_updater/blob/main/docs/HowTo/firmware_update_windows.md).
- ADB / Android Platform Tools sind weiterhin separat erforderlich. Die Windows-Dateien sind nicht kommerziell signiert.

Firmwareupdates erfolgen wie bisher auf eigenes Risiko.
