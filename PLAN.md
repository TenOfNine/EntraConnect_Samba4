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
- Lesen: Konfiguration, Protokoll und SQLite-Datei gehören der Gruppe `entrasync`, die
  lesen darf. Der Administrator ist Mitglied dieser Gruppe.
- Läufe starten: Eine polkit-Regel erlaubt Mitgliedern von `entrasync`, die Units
  `entra-sync@*.service` ohne Passwort zu starten.
- Konfiguration speichern und OU-Baum aus Samba lesen: Ein kleines Hilfsprogramm, das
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

### Später zu entscheiden: Schutz vor versehentlichen Löschungen

Entra Connect bricht einen Lauf ab, wenn er mehr als eine einstellbare Anzahl Objekte
löschen würde (Standard 500, „prevent accidental deletes“). Dieses Projekt hat keine
solche Grenze. Sie ließe sich für alle Objekttypen einbauen und in der Oberfläche
einstellen.

### 2. Erweiterungen in `run_sync.py` (erledigt)

- Einträge `run_start` und `run_end` im JSON-Protokoll (Auslöser, Modus delta/full/preview,
  Status, Dauer, Anzahl Einträge je Typ). Alle Einträge eines Laufs tragen `run_id` und
  `dry_run`.
- Vorschau-Läufe schreiben zusätzlich in die Protokolldatei.
- Sperrdatei (`lockfile`, Standard: `dbpath` + `.lock`): Ein zweiter Lauf schreibt
  `run_skipped` und endet mit Exit-Code 75 (in der systemd-Unit später
  `SuccessExitStatus=75`).
- Parameter `--trigger`.
- Noch offen: Grenze für Löschungen (siehe oben).

### 3. Grundgerüst des Programms (erledigt)

- `ui/core/`: Konfiguration (Kommentare bleiben erhalten, Sicherungskopie, atomares
  Speichern), Protokoll in Läufe aufteilen, SQLite lesen, systemd und Sperrdatei abfragen.
  Ohne Qt, mit Tests in `tests/test_ui_core.py`.
- `ui/app.py`: Hauptfenster mit Navigation; Seite „Overview“ zeigt echte Daten, die
  übrigen Seiten sind Platzhalter.
- Start: `./run_ui.sh [--conf PFAD]`. Programmname vorläufig „Samba Sync Manager“.

### 4. Bereiche des Programms

| Bereich | Inhalt |
|---|---|
| Übersicht | Tenant, Domäne, aktive Funktionen, Staging-Modus (`dry_run`) an/aus, letzter Lauf mit Ergebnis, nächster geplanter Lauf |
| Konfiguration | Assistent, siehe unten |
| Läufe | Delta, Full oder Vorschau starten, mit Live-Protokoll |
| Historie | Läufe mit Zählern; per Klick Details und Fehler eines Laufs |
| Objekte | Suche in der SQLite-Datei: Benutzer, Gruppen, Geräte mit den zuletzt gesendeten Attributen und Zeitpunkten |

**Seiten des Assistenten:**

1. Verbindung zu Entra: `azureadname`, `tenant_id`, `entra_aba_dir`, `proxy`, `verify`,
   `token_retry_*`
2. Verbindung zu Samba: `url`, `pathsmbconf`, optional `user_ad`/`password_ad`
3. Filter nach OU: OU-Baum mit Häkchen, getrennt für Benutzer, Gruppen und Computer
   (`basedn_*`), dazu optional `custom_filter_*`
4. Eindeutige Identifizierung: `SourceAnchorAttr`, `write_msDSConsistencyGuid_if_empty`,
   `use_msDSConsistencyGuid_if_exist`, `alternate_login_id_attr`. Mit deutlicher
   Warnung, weil eine Änderung am Source Anchor zu Löschungen und Neuanlagen in Entra führt.
5. Optionale Funktionen: Password-Hash-Sync, Geräte/Hybrid Join (`sync_device`,
   `create_service_connection_point`), Seamless SSO, `do_delete`,
   `calculate_deletions_based_on_last_sync`, `warning_duplicate_mail_value`
6. Erweitert: `dbpath`, `logfile`, `folder_callback_python`
7. Zusammenfassung: Vergleich alt/neu, Sicherungskopie, speichern. Kommentare in der
   Datei bleiben erhalten (das Python-Modul `configparser` würde sie löschen).

**Historie aus der Zeit vor Schritt 2:** Alte Protokolleinträge haben keine Start- und
Ende-Markierung. Sie werden anhand der Zeitlücken in Läufe aufgeteilt. Bei 30 Minuten
Abstand zwischen den Läufen ist das zuverlässig.

### 5. Seamless SSO (optional)

Das Passwort des Kontos `AZUREADSSOACC` lässt sich heute nur erneuern, wenn das Skript
von Hand im Terminal läuft (Anmeldung per Gerätecode). Das Programm könnte diesen Schritt
per Knopfdruck anbieten.

### 6. Installation und Umzug auf die neue VM

- Debian-Pakete, Unit-Dateien, Timer, polkit-Regel, Gruppe, Starter im Anwendungsmenü
- Umzug von der alten VM. Folgendes muss mitkommen, sonst schickt der erste Lauf alles
  neu oder rechnet Löschungen falsch:
  - `/etc/azureconf/azure.conf`
  - Zertifikatsordner (`entra_aba_dir`, Standard `/root/entra_aba`)
  - SQLite-Datei (`dbpath`, Standard `/root/last_send_azuread.db`)
  - optional das bisherige Protokoll (`/var/log/azure_ad_sync`) für die Historie
  - der Callback-Ordner, falls verwendet
- Den Sync auf der alten VM vorher abschalten, damit nie zwei Systeme gleichzeitig
  synchronisieren.
- README-Abschnitt

### 7. Tests

- Automatische Tests für das Lesen und Schreiben der Konfiguration (Kommentare bleiben
  erhalten), das Auswerten des Protokolls und das Aufteilen in Läufe
- Start-Test der Oberfläche ohne Bildschirm (Qt `offscreen`)
- Test auf der VM durch den Administrator, zuerst im Vorschau-Modus

## Offene Punkte

- Prüfen, ob PySide6 in Debian 13 als Paket vorliegt. Sonst Installation per `pip` in
  der vorhandenen virtuellen Umgebung.
