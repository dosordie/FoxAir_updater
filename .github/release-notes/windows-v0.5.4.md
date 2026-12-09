FoxAir Updater Windows v0.5.4 – Stabilitäts- und Sicherheitsverbesserungen für DTU V1.0 und V1.2.

### Neu in v0.5.4
- **Verbesserte Abschlussüberwachung:** 100 % Übertragung sind noch kein Erfolg. Mainboard-Erfolgsmeldung, vollständiger Abschluss des OTA-Hooks und Kommunikationszustand werden getrennt bewertet. Nach 15 Minuten ohne bestätigten Abschluss bzw. bei anhaltendem Debugger-Tracing-Stopp wird der Zustand gesichert und ein Diagnosepaket erstellt, statt einen Erfolg vorzutäuschen.
- **Status / Wiederherstellung:** Verbesserte Wiederanbindung an laufende Updates, verständlichere Statusmeldungen und zusätzliche C36E-, Prozess- und Debugger-Diagnose. Ein verspäteter regulärer Abschluss kann anhand der gespeicherten Nachweise erkannt werden.
- **Resume robuster abgesichert:** Neue Hook-Instanzen erhalten einen eigenen Exitstatus. Bei fehlendem Abschlussnachweis bleiben Sperre und Diagnose erhalten; kein zweites Update wird gestartet.
- **LTE-Modem neu starten:** Neuer manueller Button unter Erweitert neben dem Neustart des PHNIX-Kommunikationsdienstes. Ohne aktiven OTA-Lauf kann das LTE-Modem nach Sicherheitsprüfung separat neu gestartet werden. Verwaiste Neustart-Reservierungen blockieren spätere Updates nicht mehr, sofern ihr Eigentümer nachweislich nicht mehr existiert.
- **DTU V1.0 und V1.2:** Separate Supervisoren und Runtime-Hooks, weiterhin exakt anhand SHA256 und ELF-Build-ID geprüft. Auch der gemeinsame autonome Linux-/Raspberry-Pi-Runner erhält die Abschluss- und Sicherheitsverbesserungen.

### Hinweise
- Die Firmwareübertragung erfolgt weiterhin durch den originalen PHNIX-Dienst. Ein laufendes Update nicht absichtlich unterbrechen oder die Wärmepumpe bzw. das LTE-Modem stromlos machen.
- Eine bestätigte Mainboard-Erfolgsmeldung ist nicht automatisch ein Nachweis der ausgelesenen Zielversion oder der wiederhergestellten LTE-/Cloud-Verbindung.
- Experimentelle Kommunikations-Recovery und der LTE-Neustart bei einem festgefahrenen OTA bleiben auf das QEMU-Lab beschränkt. Es erfolgt kein automatischer LTE-Neustart.
- Simulatorabnahme: reguläre Updates und Gleichversionserkennung für beide DTU-Builds; V1.2-Resume nach einem bzw. mehreren Dienstabstürzen erfolgreich, auch mit vollständiger V3.5-Firmware (ein Absturz). V1.0-Resume und der V1.2-Absturz unmittelbar am Transferende sind noch nicht abschließend geklärt; in den Labortests wurde kein falscher Erfolg gemeldet. Die Ergebnisse sind in Issue #71 dokumentiert.
- Portable ZIP und Setup EXE sind nicht kommerziell code-signiert und können Windows SmartScreen auslösen. ADB/Android Platform Tools sind separat erforderlich.
