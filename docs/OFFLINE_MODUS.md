# Offline-Modus: Update ohne Mobilfunk und Cloud

Stand: 27. Dezember 2026. Experimentell, nur DTU V1.2. Auf echter Hardware noch nicht getestet.

Der Offline-Modus ist ein eigener Update-Weg für LTE-Modems, die keine Verbindung zur Cloud bekommen. Das normale Update benutzt weiterhin unveränderte Skripte und Pakete.

## Voraussetzungen und Grenzen

| Fall | Offline-Modus |
| --- | --- |
| Kein Netz (Empfang, Antenne, vom Netz abgelehnte SIM) | vorgesehen |
| Eingebucht, aber kein Datendienst (z. B. abgelaufene SIM) | vorgesehen |
| Zugangsdaten vorhanden, aber kein MQTT | vorgesehen |
| SIM fehlt, defekt oder PIN-gesperrt | nicht möglich, der Originaldienst beendet sich beim Start |
| Mainboard antwortet nicht (kein ProductKey) | wird vor dem Start abgelehnt (Code 148) |
| DTU V1.0 | wird abgelehnt, dort gibt es eine weitere MQTT-Sperre |

Ist die Cloud verbunden, ist das normale Update der richtige Weg.

## Bedienung

- **Windows:** Expertenansicht → „Erweitert“ → „Offline-Modus“. Die Option fragt nach, wird nicht gespeichert und zeigt auf der Update-Seite einen Hinweis.
- **CLI:** `prepare --offline-mode`
- **Hinweis:** Ohne Offline-Modus liest die Vorprüfung bei DTU V1.2 aus, ob der Dienst seit seinem Start einmal mit der Cloud verbunden war und ob er eingebucht ist. Wenn nicht, erklärt sie den Grund und verweist auf den Offline-Modus. Beim Start kann der Nutzer abbrechen oder es trotzdem normal versuchen. Der Hinweis selbst ändert nichts am Ablauf.

## Was der Originaldienst ohne Cloud macht

Der normale Hook übergibt den Update-Auftrag in der MQTT-Schleife bei `0x1FE40`. Ohne Cloud kommt der Dienst dort nie an. Er wartet vorher:

| Adresse | Grund |
| --- | --- |
| `0x1FC74` | keine Netzregistrierung |
| `0x1FCE0` | IMEI noch nicht gelesen |
| `0x1FD78` | eingebucht, aber keine Cloud-Zugangsdaten |
| `0x1FDD0` | Zugangsdaten vorhanden, aber kein MQTT |

`dtu_run_step` steht dabei auf 5 oder 7 statt 11. `dtu_upgrade_pro` arbeitet aber nur mit 11. Außerdem startet der Dienst die DTU neu, wenn die Cloud 1800 s am Stück fehlt (Zähler `0x9892C`, ab Dienststart). Das fiele in das Ende einer normalen Übertragung.

## Was der Offline-Modus anders macht

1. **Bereitschaft:** Board-Schritt 12, UART frei, alle OTA-Merker 0 und ein vom Mainboard gelesener ProductKey. `dtu_run_step` darf 5, 7 oder 11 sein.
2. **Startpunkt:** Der Hook wartet an allen fünf Schleifen, prüft dieselben Leerlaufbedingungen und übergibt dort den Auftrag. Passt es nach 60 Versuchen nicht, bricht er ab, bevor etwas gesendet wurde.
3. **Cloud-Thread parken:** Nach dem Auftrag läuft der Thread bei `0x1FE40` weiter. Ohne MQTT schläft er dort nur. So startet während der Übertragung keine Anmeldung.
4. **`dtu_run_step`:** Wird für die Dauer des Updates auf 11 gesetzt.
5. **30-Minuten-Neustart:** Ein eigener kleiner Prozess setzt den Zähler alle 20 s zurück. Er überlebt auch einen Ausfall des Supervisors, endet mit dem Lauf oder nach spätestens 6 Stunden. Kann er nicht starten, beginnt das Update nicht (`offline_guard_failed`).
6. **Abschluss:** Nach bestätigtem Erfolg wird der LTE-Dienst einmal normal neu gestartet. Das hebt Punkt 3 und 4 auf.

Nichts davon wird dauerhaft in den Originaldienst geschrieben. Erfolg gilt nach denselben Regeln wie beim normalen Update (C36E 5, Schritt 12). 100 % Übertragung allein genügt nicht.

## Aufbau

`updater/dtu_ota/offline.py` erzeugt Hook und Supervisor für den Offline-Modus aus den normalen V1.2-Dateien plus `payload/dtu_offline_hook_part.sh` und `payload/dtu_offline_supervisor_part.sh`. Jede Änderungsstelle muss genau passen. Wird eine normale Datei später geändert und eine Stelle passt nicht mehr, entsteht kein Offline-Paket, und der Test `tests/test_dtu_offline_mode.py` schlägt fehl.

Offline-Pakete tragen zusätzlich `"offline_mode": true`. Normale Pakete enthalten das Feld nicht.
