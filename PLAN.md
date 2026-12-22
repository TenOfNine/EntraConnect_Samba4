# Plan: Desktop-Oberfläche und Fehlerbehebungen

Stand: 10.12.2026. Grober Plan, noch nicht umgesetzt.

## Ziel

Ein Desktop-Programm auf der Sync-VM, das in einem Fenster vereint, was bei Microsoft
Entra Connect auf Konfigurationsassistent und Synchronization Service Manager verteilt ist:

- Konfiguration (`/etc/azureconf/azure.conf`) über einen Assistenten bearbeiten
- zusätzliche Läufe starten (Delta, Full, Vorschau)
- vergangene Läufe als Historie anzeigen

Nutzer ist vorerst nur der Administrator, der sich an der VM anmeldet und das Programm
dort startet. Es gibt keinen Webserver und keine eigene Anmeldung.

Der bestehende Sync-Code wird nur so weit wie nötig geändert, damit Updates aus dem
Original (tranquilit/AzureADConnect_Samba4) weiter übernommen werden können.

## Festgelegte Entscheidungen

| Thema | Entscheidung |
|---|---|
| Betriebssystem der neuen VM | Debian 13 mit Desktop. Laut README sind dort alle Abhängigkeiten als Debian-Pakete verfügbar. |
| Start des Syncs | **systemd-Timer statt Cron**, siehe unten |
| Oberfläche | Python mit Qt (PySide6, LGPL), angelehnt an das Aussehen von Entra Connect. Keine Microsoft-Namen oder -Logos. |
| Fehlerbehebungen | Beide gefundenen Fehler, nur im Fork |
| Git | Arbeit in einem eigenen Branch, nicht direkt in `main` |
| Sprache der Oberfläche | Englisch |
| Rechte | Vorschlag im Abschnitt „Rechte“ bestätigt |
| Umzug | Wie in Schritt 6 beschrieben, bestätigt |

### Start des Syncs: systemd-Timer

- Template-Unit `entra-sync@.service` (`Type=oneshot`) mit den Instanzen
  - `entra-sync@delta.service`: normaler Lauf
  - `entra-sync@full.service`: Lauf mit `--force`
  - `entra-sync@preview.service`: Lauf mit `--dryrun`
- `entra-sync.timer` startet `entra-sync@delta.service` alle 30 Minuten
  (`OnCalendar=*:0/30`, `Persistent=true`).
- `--service-mode` wird nicht mehr verwendet. Die Wartezeit regelt der Timer.

Vorteile gegenüber Cron:
- Die UI kann den nächsten geplanten Lauf direkt bei systemd abfragen.
- Ausgaben landen im Journal.
- Einen Lauf von Hand startet man genauso wie den geplanten.

Damit sich zwei Läufe nicht überschneiden (z. B. Timer und ein Full-Lauf aus der UI),
bekommt `run_sync.py` zusätzlich eine Sperrdatei (siehe Schritt 2).

### Rechte

Der Sync braucht root-Rechte. Ein Qt-Programm als root zu starten ist unter Linux
unpraktisch, unter Wayland meist gar nicht möglich. Vorschlag:

- Das Programm läuft unter dem normalen Benutzerkonto.
- Lesen: Protokoll und SQLite-Datei gehören der Gruppe `entrasync`, die lesen darf. Der
  Administrator ist Mitglied dieser Gruppe.
- Die Konfiguration darf nur root lesen, weil das Passwort des Samba-Kontos darin steht. Die
  Übersicht nutzt eine Kopie ohne Geheimnisse (`ui/core/view.py`).
- Läufe starten: Eine polkit-Regel erlaubt Mitgliedern von `entrasync`, die Units
  `entra-sync@*.service` ohne Passwort zu starten.
- Konfiguration öffnen und speichern, OU-Baum aus Samba lesen: Ein kleines Hilfsprogramm, das
  über `pkexec` mit root-Rechten läuft und nach dem Passwort fragt.

## Arbeitsschritte

### 1. Fehler beheben (erledigt)

- **Absturz bei Callbacks** (Commit `abb54c4`): `data['SourceAnchor']` wurde gelesen,
  bevor geprüft wurde, ob der Callback `None` zurückgegeben hat. Laut README soll `None`
  das Objekt überspringen; stattdessen brach der Lauf ab.
- **Löschungen von Geräten:** Das Original hatte das Auflisten der Geräte aus Entra am
  03.11.2024 bewusst abgeschaltet („Delete device not work“). Der Weg über Microsoft
  Graph braucht `Device.Read.All`, das die Anwendung nicht hat. Neu: Die Geräte werden aus
  den Synchronisationsobjekten von Entra gelesen (`ReadBackAzureADSyncObjects`,
  CloudAnchor beginnt mit `Device_`). Dafür sind keine neuen Rechte nötig. Jeder Lauf
  schreibt die Anzahl als Eintrag `entra_synchronized_devices` ins Protokoll.
  - **Auf der VM prüfen, bevor echte Läufe Geräte löschen dürfen:** erst Vorschau-Lauf
    (`--dryrun`). Die Anzahl in `entra_synchronized_devices` und die `delete`-Einträge
    für Geräte müssen plausibel sein.
  - Mit `calculate_deletions_based_on_last_sync=True` nimmt das Skript, wie schon für
    Benutzer und Gruppen, weiterhin die SQLite-Datei statt der Daten aus Entra.

### Sicherheit nach der Durchsicht (erledigt)

- **Löschgrenze** `max_deletions` (Standard 10, alle Objekttypen zusammen): Sind mehr
  Löschungen fällig, sendet und löscht der Lauf nichts und endet mit Fehler.
  `--max-deletions N` gilt für einen Lauf.
- **Vorschau ohne Nebenwirkungen:** keine Aktivierung der Synchronisation, kein neues
  SSO-Passwort, keine Zertifikatserneuerung oder Ersteinrichtung.
- **Erster Lauf ohne Terminal** geht, wenn die Synchronisation im Tenant aktiv ist; sonst
  sagt die Fehlermeldung, was zu tun ist.
- **`%` in Werten** wird so gelesen und geschrieben, wie `run_sync.py` es erwartet.
- **Hängende Läufe:** Zeitlimit für jede HTTP-Anfrage, höchstens 10 Token-Versuche ohne
  Terminal, `TimeoutStartSec=4h` in der Unit.
- **Sperre:** Ein Lauf wartet bis zu 5 Sekunden, damit die Statusabfrage der Oberfläche
  ihn nicht verdrängt.
- **`install.sh`:** lässt die Rechte des Konfigurationsordners unverändert, überschreibt keine
  vorhandene SQLite-Datei und warnt, wenn keine da ist.

### 2. Erweiterungen in `run_sync.py` (erledigt)

- Einträge `run_start` und `run_end` im JSON-Protokoll (Auslöser, Modus delta/full/preview,
  Status, Dauer, Anzahl Einträge je Typ). Alle Einträge eines Laufs tragen `run_id` und
  `dry_run`.
- Vorschau-Läufe schreiben zusätzlich in die Protokolldatei.
- Sperrdatei (`lockfile`, Standard: `dbpath` + `.lock`): Ein zweiter Lauf schreibt
  `run_skipped` und endet mit Exit-Code 75 (in der systemd-Unit später
  `SuccessExitStatus=75`).
- Parameter `--trigger`.

### 3. Grundgerüst des Programms (erledigt)

- `ui/core/`: Konfiguration (Kommentare bleiben erhalten, Sicherungskopie, atomares
  Speichern), Protokoll in Läufe aufteilen, SQLite lesen, systemd und Sperrdatei abfragen.
  Ohne Qt, mit Tests in `tests/test_ui_core.py`.
- `ui/app.py`: Hauptfenster mit Navigation; Seite „Overview“ zeigt echte Daten, die
  übrigen Seiten sind Platzhalter.
- Start: `./run_ui.sh [--conf PFAD]`. Programmname vorläufig „Samba Sync Manager“.

### 4. Bereiche des Programms (erledigt, auf der VM noch zu testen)

| Bereich | Stand |
|---|---|
| Overview | fertig |
| Configuration | Assistent mit sechs Schritten (`ui/core/schema.py`) und Zusammenfassung mit Warnungen. Speichern und OU-Baum über `ui/helper.py` mit `pkexec`. OU-Baum gegen eine Samba-Test-Domäne geprüft. |
| Run synchronization | Delta/Full/Preview über `systemctl start`, Live-Protokoll |
| History | Läufe mit Filtern, Einträge je Lauf, Details je Eintrag |
| Objects | Suche in der SQLite-Datei |

Noch nicht auf einer echten VM getestet: Start über systemd, `pkexec` und polkit
(kommen mit Schritt 6), Darstellung mit echtem Desktop.

### 5. Entra-Anmeldung, Seamless SSO und Samba-Test (erledigt, auf der VM noch zu testen)

- Seite „Microsoft Entra“: Zertifikatsstatus (aus dem Eintrag `entra_certificate`, den jeder
  Lauf schreibt, oder per „Read current status“) und Aufgaben mit Gerätecode-Anmeldung:
  Set up, Verify, Renew certificate, Enable directory synchronization, Renew SSO password.
  Läuft als root über `ui/helper.py entra-action` in einem Pseudo-Terminal
  (`ui/entra_actions.py`), weil das Submodul sich nur interaktiv anmeldet.
- Übersicht warnt ab 14 Tagen Restlaufzeit des Zertifikats.
- Assistent, Schritt „Connect to Samba“: „Test connection“ mit den noch nicht gespeicherten
  Werten (Verbindung, Anzahl Objekte, Lesbarkeit der Passwort-Hashes).
- Laufzeit des Zertifikats einstellbar (`entra_certificate_days`, 7–365, Standard 90). Erneuerung
  ab einem Drittel der Laufzeit (höchstens 30 Tage vorher), Warnung ab der Hälfte davon (höchstens 14).
  Umgesetzt, indem `libsync` den Aufruf von `ensure_identity` im Submodul mit diesen Werten umhüllt;
  das Submodul selbst bleibt unverändert.
- Abgelaufenes Zertifikat: Aufgabe „Recover expired certificate“ registriert nach Anmeldung als
  Administrator ein neues Zertifikat an der bestehenden Anwendung (ersetzt die abgelaufenen).
  Verweigert, solange das Zertifikat gültig ist oder die Anwendung ein anderes gültiges hat.
  Mit nachgestellter Graph-Schnittstelle getestet, nicht gegen einen echten Tenant.
- Nicht getestet: Anmeldung gegen einen echten Tenant, Samba-Test über LDAP gegen die Synology.

### 6. Installation und Umzug (erledigt, auf der VM noch zu testen)

- `deploy/install.sh --user ADMIN [--move-state] [--enable-timer] [--skip-packages]`
- systemd: `entra-sync@.service` mit den Instanzen `timer` (Auslöser `timer`), `delta`,
  `full`, `preview` (Auslöser `manual`) und `entra-sync.timer` alle 30 Minuten.
- polkit-Regel: Gruppe `entrasync` darf nur `entra-sync@delta|full|preview.service` starten.
- Rechte: Protokoll und SQLite-Datei für die Gruppe lesbar, Konfiguration nur für root; `--move-state`
  verlegt die SQLite-Datei nach `/var/lib/entra-sync` (setgid-Verzeichnis).
- logrotate für das Protokoll (wöchentlich, 8 Generationen), Menüeintrag.
- Der Timer wird nur mit `--enable-timer` eingeschaltet, und auch dann nicht, solange ein
  Cron-Job oder ein anderer Dienst `run_sync` startet.
- Umzugsanleitung im README („Moving to a new host“).
- Im Container mit nachgebautem `systemctl` getestet, nicht auf einem echten Debian 13.
  Offen: ob PySide6 dort als Paket vorliegt (sonst gibt das Skript die pip-Befehle aus).

### 7. Tests

- Automatische Tests für das Lesen und Schreiben der Konfiguration (Kommentare bleiben
  erhalten), das Auswerten des Protokolls und das Aufteilen in Läufe
- Start-Test der Oberfläche ohne Bildschirm (Qt `offscreen`)
- Test auf der VM durch den Administrator, zuerst im Vorschau-Modus

## Offene Punkte

- Prüfen, ob PySide6 in Debian 13 als Paket vorliegt. Sonst Installation per `pip` in
  der vorhandenen virtuellen Umgebung.
