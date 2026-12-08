# Issue 71 — Entwicklungsstand

Branch `work/issue-71-ota-watchdog`, Stand 08.12.2026.

Beide getrennten Supervisoren beobachten nach dem Transfer einen eigenen
Abschlusszeitraum von 900 Sekunden auf Basis von /proc/uptime. Die
Statusdateien enthalten getrennte Uptime-Werte für Heartbeat, Offsetfortschritt,
C36E- und GDB-Ereignisse. GDB schreibt SSID-geprüfte C36E-Ereignisse in
runlokale Sidecar-Dateien. Der Supervisor protokolliert Änderungen des
Prozess-/Tracerzustands und liest den Hook-Status pro Schleifendurchlauf
aus einer konsistenten Kopie.

Ein über 60 Sekunden unveränderter eigener Tracing-Stop nach der Übertragung
oder ein Ablauf der Abschlussfrist führt zu Recovery mit erhaltenem Lock,
HTTP-Staging und Diagnose. Die Ursache des ursprünglichen Hängers ist weiter
offen. Automatische Debugger-Abbruch-/Detach-Eingriffe sind für diesen Zustand
noch nicht dynamisch validiert. Der aktuelle Pfad erhält deshalb den Zustand.

Board-Erfolg und Cleanup werden getrennt gespeichert. Der Supervisor wartet
nach der bestehenden Erfolgsgrenze auf den Hook-Exit und prüft Prozessidentität,
Servicehash, TracerPid, Prozesszustand, Runtime-Marker, Watchdogs und Cloud-Sperre.
Der bestehende paketierte Hook-Exit-Race-Fix bleibt enthalten und liest nun
ebenfalls einen frischen Status-Snapshot.

In der letzten Registerkarte Erweitert steht LTE-Modem neu starten neben dem
bestehenden Dienstneustart. Die Aktion pinnt eine eindeutige ADB-Seriennummer,
prüft den bekannten Servicebuild und reserviert den Neustart gegen einen
gleichzeitigen Runnerstart. Auf dem Modem werden Lock und OTA-Marker nochmals
unmittelbar vor dem Reboot geprüft. Danach werden neue Boot-ID und laufender,
ungetracter Originaldienst mit passendem Hash geprüft. Erfolgreiche passive
Statusabfragen erzeugen keine wiederholten Exit-0-Zeilen im sichtbaren GUI-Log.

Aktive und verwaiste OTA-Läufe sperren den manuellen Neustart. Die im Issue
vorgeschlagene Freigabe nach 45 Minuten bleibt bis zur Validierung der
Recovery-Fälle ausstehend. Die Zeit allein schaltet den Button nicht frei.

Lokale Shell-/Python-Regressionen sind vorbereitet und ausgeführt. Die
VM-Abnahme inklusive GDB-Stillstand, vollständigem Transfer, Resume,
USB-Unterbrechungen, GUI-Verfügbarkeit und Reboot/Reconnect folgt separat.
Die vorgeschlagenen 60-/900-Sekunden-Grenzen müssen dabei geprüft werden.

## Sichtbare Mainboard-Erfolgsmeldung

Eine zum Run gehörende, im Hook auf die erwartete SSID geprüfte C36E-5-Meldung
setzt `board_success_reported` dauerhaft im Laufstatus. Der dabei beobachtete
Board-Step steht separat in `board_success_report_step`. Die Meldung überlebt
weitere C36E-Ereignisse, Recovery und die Klassifizierung eines verlorenen Runners.
Der strengere bestehende Erfolgsabschluss bleibt in `board_success_confirmed`
und `cleanup_confirmed` nachvollziehbar.

Die Windows-Anzeige erhält die Mainboard-Erfolgsmeldung bei ausstehendem
LTE-Abschluss und nennt bei Recovery ausdrücklich die erforderliche
Kommunikationswiederherstellung. Laufende Zielversion und LTE-Cleanup werden
als eigene Zeilen angezeigt. Die laufende Zielversion bleibt ohne tatsächlichen
Versionsnachweis unbestätigt. `target_version_confirmed` wird durch eine
Erfolgsmeldung oder 100 Prozent Transfer nicht automatisch gesetzt.

Die tatsächliche Versionsabfrage/Displaybestätigung und die daran gebundene
aktive Kommunikations-Recovery mit gegebenenfalls freigegebenem DTU-Neustart
stehen als gesonderter Teil der Issue-Ergänzung weiter aus. Die aktuelle
Neustartaktion bleibt bei aktivem oder verwaistem OTA-Lauf gesperrt.
