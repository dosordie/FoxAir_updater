# FoxAir Updater Windows v0.5.5

Dieses Update verbessert vor allem den Abschluss von Firmwareupdates und die Wiederherstellung der LTE-Kommunikation.

## Was ist neu?

- **Mainboard-Erfolg und LTE-Betrieb getrennt:** Ein erfolgreich installiertes Mainboard-Update kann auch bei gestörter LTE-Kommunikation abgeschlossen werden.
- **Robusterer Updateabschluss:** Der C36E-Haltepunkt wird nach der Erfolgsmeldung entfernt, um einen möglichen Debugger-Stillstand zu vermeiden.
- **Automatische Versionsbestätigung:** Die laufende Mainboard-Version wird nach Möglichkeit passiv aus dem DTU-Dienst gelesen. Die Display-Eingabe bleibt eine Rückfalloption.
- **Manueller LTE-Neustart ohne 45-Minuten-Wartezeit:** Bei eindeutig nachgewiesenem Mainboard-Erfolg kann der Updater den Neustart früher freigeben.
- **Alte Updatevorgänge auflösen:** Unter Erweitert können auch hängende v0.5.4-Läufe nachträglich abgeschlossen oder nach Sicherheitsprüfung und Diagnosesicherung verworfen werden.
- **Erweiterte Vorprüfung:** Vor jedem Update werden der tatsächliche DTU-Zustand, verbliebene Prozesse, Leerlaufflags und der persistente OTA-Zustand geprüft. Die originale OTA_INFO wird nicht verändert.
- **Verbesserte Diagnose:** Zusätzliche Prozess- und Threadinformationen unterstützen die Untersuchung von Abschlussproblemen.

## Was tun, wenn das Update bei 100 % stehen bleibt?

100 % bedeutet zunächst nur, dass die Firmwaredaten übertragen wurden. Wärmepumpe und LTE-Modem eingeschaltet lassen. Über **Status prüfen** kann ein verspäteter Abschluss erkannt werden.

Wenn der Mainboard-Erfolg nachgewiesen ist, aber die LTE-Kommunikation nicht wiederhergestellt wurde, die angebotenen manuellen Recovery-Funktionen unter **Erweitert** verwenden. Ein Neustart betrifft nur das LTE-Modem. Die Firmwareversion wird nach Möglichkeit automatisch bestätigt; andernfalls die tatsächlich am Display abgelesene Version eingeben.

**Lauf verwerfen** ist eine Expertenfunktion für nicht auflösbare Vorgänge. Sie sichert die Diagnose, prüft die Sicherheitsbedingungen und meldet keinen Firmwareupdate-Erfolg. Kein weiteres Update oder einen Neustart erzwingen, solange der Mainboard-Zustand unklar ist.

## Hinweise

- Unterstützte DTUs: V1.0 und V1.2. Die regulären OTA-Pfade und ausgewählte Recovery-Szenarien wurden im Simulator geprüft; CI und Windows-Entwicklungsbuild waren erfolgreich.
- Die Änderungen am Debugger-Abschluss vermeiden gezielt einen möglichen Step-over-Hänger; eine Beseitigung aller Debugger-Hänger wird nicht zugesichert. V1.0-Crash-Resume und Abstürze unmittelbar am Übertragungsende bleiben offene Forschungsfälle.
- Kein automatischer LTE-Modem-Neustart bei einem festgefahrenen Abschluss. Experimentelle Debugger-Versionsabfrage und automatischer Detach bleiben Lab-only.
- Der gemeinsame Runner steht auch unter Linux / Raspberry Pi zur Verfügung. Die neuen Expertenfunktionen werden über die Windows-GUI bedient.
- ADB / Android Platform Tools sind weiterhin separat erforderlich. Die Windows-Dateien sind nicht kommerziell signiert.

Firmwareupdates erfolgen wie bisher auf eigenes Risiko.

Weitere technische Informationen: [Stabilisierung v0.5.5](https://github.com/dosordie/FoxAir_updater/blob/main/docs/V055_STABILISIERUNG.md).
