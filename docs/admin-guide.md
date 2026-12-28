# home-central — Admin-Guide

Einrichtung und Betrieb von **home-central**, dem Datenlieferanten für den
[esp-infoscreen](https://github.com/peterhagelhof7-cmd/esp-infoscreen). Kurzfassung und API: siehe
[README](../README.md).

---

## 1. Überblick

home-central übernimmt alles, was der Infoscreen früher selbst aus dem Internet geholt hat, und
liefert es ihm aufbereitet als kompaktes JSON:

| Aufgabe | Wie |
|---|---|
| Datenquellen | OpenWeatherMap, Spessartwetter, DWD (Bright Sky), BBK/NINA, Bitstamp, Fritzbox (UPnP), Müll (MyMüll **oder** AWIDO), Kino, Flugzeuge, Satelliten/Asteroiden, Feiertage, eigene Termine – gleiche Intervalle und Auswertung wie früher im ESP |
| Telegram-Bot | komplett (Message Board, Kommandos, Warnungen, 6-Uhr-Bericht, Sonntags-Kino, Download-Wächter, „Infoscreen offline“) |
| Weiterleitung an ntfy | Gruppennachrichten und Warnungen für Familienmitglieder ohne Telegram (nur empfangen, siehe 3.5) |
| Einstellungen | alles außer WLAN/IP des Infoscreens, inkl. Anzeige (Helligkeit, Slides, Intervall, Drehung) |
| Uhrzeit | NTP-Server (chrony) für das LAN |
| Auffindbarkeit | mDNS-Dienst `_home-central._tcp` (Avahi) |

Der Infoscreen (Firmware ≥ v1.3.0) findet home-central selbst, koppelt sich nach einer Freigabe und
läuft dann im **Client-Modus**. Fällt home-central aus, arbeitet er mit den letzten Daten weiter und
schaltet nach 30 min in den Notbetrieb (Details im Admin-Guide des Infoscreens, Abschnitt 2.4).

**Referenzsystem:** Debian 13 (trixie) als VM unter Proxmox (2 vCPU, 4 GB RAM, 30 GB) mit fester IP.
Der Dienst selbst braucht ~30–40 MB RAM; ein Raspberry Pi mit Debian/Raspberry Pi OS (trixie) genügt.

**Lizenz:** GPL-3.0 (siehe [LICENSE](../LICENSE)).

---

## 2. Installation und Update

### 2.1 Voraussetzungen

- Debian 13 mit fester IP im selben Netz/Subnetz wie der Infoscreen (mDNS muss durchkommen:
  kein Gäste-WLAN, keine Client-Isolation).
- Root-Rechte (`sudo` oder `su`), Internetzugang für `apt`.
- Port 80 frei (kein anderer Webserver).

### 2.2 Erstinstallation

Vom Entwicklungsrechner aus dem Repo-Ordner:

```sh
tar -czf - hc deploy | ssh <user>@<host> 'rm -rf ~/hc-src && mkdir ~/hc-src && tar -xzf - -C ~/hc-src'
ssh <user>@<host> 'sudo sh ~/hc-src/deploy/install.sh <web-passwort>'
```

`deploy/install.sh` erledigt:

1. Pakete aus Debian: `python3-fastapi python3-uvicorn python3-httpx python3-jinja2
   python3-multipart python3-itsdangerous python3-cryptography chrony avahi-daemon` (keine pip-Pakete).
2. Systembenutzer `home-central`, Datenverzeichnis `/var/lib/home-central` (0750).
3. Code nach `/opt/home-central` (die vorige Version bleibt als `/opt/home-central.old`).
4. chrony als LAN-Zeitserver (`/etc/chrony/conf.d/home-central.conf`, `allow <LAN>/24`,
   `local stratum 10` → liefert Zeit auch bei Internet-Ausfall).
5. Avahi-Dienst `/etc/avahi/services/home-central.service`.
6. systemd-Dienst `home-central` (Port 80 über `CAP_NET_BIND_SERVICE`, ohne root; `ProtectSystem=strict`).
7. Mit Argument: Web-Passwort setzen.

> **Netz anpassen:** In `deploy/chrony-lan.conf` steht als Beispiel `allow 192.168.79.0/24`. Vor der
> Installation auf das eigene LAN ändern (z. B. `allow 192.168.178.0/24`), sonst bekommt der
> Infoscreen keine Zeit von home-central.

### 2.3 Update

Gleicher Befehl wie bei der Installation, **ohne** Passwort-Argument – Einstellungen, Passwort,
API-Token und Kopplungen in `/var/lib/home-central` bleiben erhalten. Der Dienst startet neu; der
Infoscreen überbrückt die paar Sekunden mit seinen letzten Daten.

> **Update auf 0.4.0:** Ortsbezogene Werte (Standort, Warnregion, Müll, Kino) haben keinen Standard
> mehr. Wer sie bisher nie gespeichert hat, sieht nach dem Update „nicht eingerichtet“. Vorher prüfen,
> ob sie in `/var/lib/home-central/config.json` stehen (`planes_lat`, `planes_lon`, `nina_ars`,
> `muell_id` bzw. `muell_aw_*`, `kino_id`), sonst nach dem Update in den Einstellungen eintragen (3.3).

### 2.4 Passwort vergessen

```sh
cd /opt/home-central && sudo -u home-central env HC_DATA_DIR=/var/lib/home-central \
  python3 -m hc.main --set-password '<neues-passwort>' && sudo systemctl restart home-central
```

---

## 3. Weboberfläche

Erreichbar unter `http://<host>` (IP-Adresse des Servers oder `http://home-central.local`).
Anmeldung mit dem Web-Passwort; nach 5 Fehlversuchen ist das Login 5 min gesperrt.
**Startpasswort nach der Installation sofort ändern** (Einstellungen → System).

### 3.1 Übersicht

- **Kopplungsanfrage** (nur wenn vorhanden, orange umrandet): Name, IP, MAC, Firmware eines
  Infoscreens, der home-central nutzen möchte → **Freigeben** oder **Ablehnen**. Anfragen
  verfallen nach 15 min, der Infoscreen fragt alle 30 s erneut.
- **Infoscreen:** online/offline, letzter Abruf, Statusmeldung (Firmware, Uptime, RAM, WLAN),
  Innenraum-Werte; **Infoscreen neu starten**; aufklappbar die **gekoppelten Geräte** mit
  Entkoppeln-Knopf.
- **Datenquellen:** je Quelle Ampel, Zeitpunkt des letzten Erfolgs, letzte Fehlermeldung und
  ↻ zum sofortigen Abruf.
- **Live-Slides:** Nachbau aller Display-Slides (800×480, skaliert) mit den aktuellen Daten, im
  eingestellten Intervall rotierend; ◀ ▶, Pause, Punkte zum Springen. Reihenfolge und Titel kommen
  aus dem Slide-Katalog des Infoscreens – neue Slides erscheinen automatisch (ohne passende
  Vorschau mit Platzhalter).
- **Message Board:** Chatverlauf der Telegram-Gruppe mit Sendefeld.

### 3.2 Einstellungen

| Karte | Inhalt |
|---|---|
| **Anzeige** | Helligkeit, Untergrenze (Panel-Kalibrierung), 180°-Drehung, Slide-Auswahl, Intervall. Helligkeit wirkt sofort; Drehung/Slides/Intervall → automatischer Neustart des Infoscreens |
| **Termine** | eigene Termine anlegen/löschen (vergangene werden alle 30 min entfernt) |
| **Wetter** | OpenWeatherMap-Key (leer lassen = behalten), Ort (leer = Standort) |
| **Standort & Flugzeuge** | Breite/Länge (auch für DWD und Satelliten), Flugzeug-Radius |
| **Nachtobjekte** | N2YO-Key, NASA-Key (ohne = DEMO_KEY), Beobachterhöhe |
| **Warnungen** | Regionalschlüssel (ARS) für BBK/NINA |
| **Müll** | MyMüll-ID **oder** AWIDO mit Auswahl Mandant → Gemeinde → Ortsteil/Straße → Hausnummer; Wechsel greift sofort (kein Neustart) |
| **Kino** | Kino-ID (siehe 3.3) |
| **Feiertage** | Bundesland |
| **Fritzbox** | Adresse (leer = Gateway von home-central) |
| **Telegram** | Bot-Token (leer = behalten), Gruppen-Chat-ID |
| **Weiterleitung an ntfy** | Aktiv, Gruppennachrichten, Bot-Antworten/Berichte, Warnungen, Server, Kanal; **Testnachricht senden**, **Neuen Kanal erzeugen** (siehe 3.5) |
| **Tanken** | Tankerkönig-Key (leer = behalten), Ort (leer = Standort), Umkreis; **Abruf testen** (siehe 3.11) |
| **Infoscreen-Anbindung** | Server-Adresse, API-Token, NTP-Server; **Neuen API-Token erzeugen** (gekoppelte Geräte holen ihn automatisch) |
| **System** | Import des Infoscreen-Exports, Export der eigenen Einstellungen, Log-Download, Passwort ändern |

Nach dem Speichern werden die betroffenen Quellen sofort neu abgerufen.

### 3.3 Ersteinrichtung: Ort und Region

Ortsbezogene Werte haben **keinen Standard** – bis sie eingetragen sind, steht die Quelle in der Übersicht
rot mit „nicht eingerichtet: …“. Wer vorher den Infoscreen im Direkt-Modus genutzt hat, übernimmt alles
per Import (3.4).

| Wert | Karte | Wo finde ich ihn? |
|---|---|---|
| **Standort** (Breite/Länge, Dezimalgrad) | Standort & Flugzeuge | Karten-App: Rechtsklick/langes Tippen auf den Ort → Koordinaten, z. B. `49.79` / `9.95`. Wird für Wetter (ohne Ortsnamen), DWD-Warnungen, Flugzeuge und Satelliten genutzt. |
| **Wetter-Ort** (optional) | Wetter | Ortsname für OpenWeatherMap, z. B. `Würzburg,DE`; leer = Standort |
| **Warnregion (ARS)** | Warnungen | 12-stelliger Amtlicher Regionalschlüssel. Für einen ganzen Landkreis: 5-stelliger Kreisschlüssel + `0000000` (z. B. `096790000000` = Landkreis Würzburg). Kreis- und Gemeindeschlüssel stehen im Gemeindeverzeichnis von Destatis. |
| **Müll – MyMüll** | Müll | Ortsteil-ID: Liste aller Orte als JSON unter `https://mymuell.jumomind.com/mmapp/api.php?r=cities` (Feld `id`). Die Termine lassen sich mit `…api.php?r=dates&city_id=<id>&area_id=<id>` prüfen. |
| **Müll – AWIDO** | Müll | Datenquelle „Abfall-App (AWIDO)“, dann Mandant → Gemeinde → Ortsteil/Straße → Hausnummer wählen; die ID setzt die Auswahl. Fehlt der Mandant: Kürzel aus der Adresse des Web-Abfuhrkalenders (`awido.cubefour.de/Customer/<kürzel>/…`). |
| **Kino** (optional) | Kino | ID des Kinos im kino.de-Backend. Prüfen: `https://kntkapi.apps.stroeermb.de/api/cinema/<id>/` im Browser öffnen – `name` zeigt das Kino. Leer = Bot-Befehl `kino` meldet „nicht eingerichtet“. |
| **Feiertage** | Feiertage | Bundesland (Standard Bayern) |

Die Slide **Spessartwetter** zeigt eine feste regionale Wetterstation (spessartwetter.de, im
Spessart). Außerhalb der Region in der Karte *Anzeige* abwählen.

### 3.4 Einstellungen vom Infoscreen übernehmen

Im Infoscreen (Direkt-Modus) unter **System → Einstellungen herunterladen** die JSON-Datei holen und
in home-central unter **System → Importieren** hochladen. Übernommen wird alles außer `wifi_*` und
`dev_name`. **Telegram-Token:** Läuft der Bot noch im Infoscreen, den Token erst nach der Umstellung
auf den Client-Modus in home-central eintragen – sonst laufen zwei Bots mit demselben Token.

### 3.5 Weiterleitung an ntfy (Familie ohne Telegram)

Telegram ist im Play Store erst ab 18 freigegeben. Damit Kinder trotzdem mitbekommen, was in der
Gruppe passiert, leitet home-central Nachrichten an einen Kanal von [ntfy](https://ntfy.sh) weiter.
ntfy ist eine reine Benachrichtigungs-App: kein Konto, keine Kontakte, kein Chat – die Kinder können
nur empfangen, nicht in die Gruppe schreiben.

**Was weitergeleitet wird** (einzeln abschaltbar):

| Häkchen | Inhalt | Darstellung in ntfy |
|---|---|---|
| Gruppennachrichten | jede Textnachricht aus der Telegram-Gruppe (auch Fragen an den Bot), außerdem Nachrichten, die über das Message Board (home-central oder Infoscreen) in die Gruppe gehen | Titel = Vorname des Absenders bzw. „Message Board“/„Infoscreen“ |
| Antworten und Berichte des Bots | Antworten auf Befehle (`@<botname> wetter` …), 6-Uhr-Bericht mit Terminen, Wochenliste (sonntags), Müll-Erinnerung (17 Uhr), Sonntags-Kino | Titel = Bot-Name |
| Warnungen | DWD-Wetterwarnung, NINA/BBK-Warnung, Windböen ≥ 50 km/h – jede Warnung einmal | Titel „Warnung“, hohe Priorität |

**Nicht** weitergeleitet: Slash-Befehle (`/start` …) und technische Meldungen (home-central gestartet,
Download-Problem, Infoscreen offline/online, Stack-Daten). Warnungen kommen nur über das Häkchen
„Warnungen“, nie doppelt.

**Einrichten:**

1. Einstellungen → **Weiterleitung an ntfy** → „Weiterleitung aktiv“ anhaken → Speichern.
   Ist das Feld *Kanal* leer, wird ein zufälliger Name wie `hc-…` erzeugt.
2. **Testnachricht senden** – die Meldung muss in der ntfy-App (bzw. unter `https://ntfy.sh/<kanal>`)
   ankommen.
3. Auf jedem Kinder-Handy: ntfy aus dem Play Store installieren (Freigabe über Family Link),
   „+“ → Kanalname eintragen, Server ntfy.sh belassen → Abonnieren.

**Voraussetzung:** Der Bot muss alle Gruppennachrichten sehen dürfen (Datenschutz-Modus aus:
@BotFather → `/setprivacy` → Disable, danach den Bot einmal aus der Gruppe entfernen und neu
hinzufügen).

**Wichtig zum Kanalnamen:** Auf ntfy.sh ist ein Kanal öffentlich, aber nur über seinen Namen
auffindbar. Wer den Namen kennt, kann **mitlesen und selbst Nachrichten hineinschicken**. Deshalb:
Namen nur an die Familie geben, nicht verkürzen. Ist er in falsche Hände geraten → **Neuen Kanal
erzeugen** und auf allen Geräten neu abonnieren. Die Nachrichten laufen über den Server von ntfy.sh
(dort ~12 h zwischengespeichert); home-central schickt nur nach außen und bleibt selbst unerreichbar.
Der Kanalname steht in `config.json` und im Einstellungs-Export, er wird nicht an den Infoscreen
gespiegelt.

### 3.6 MeshCore-Kanäle an Telegram (ab 0.3.0)

home-central kann Nachrichten aus Kanälen eines **esp-meshcore-gateway** (Firmware ab 0.10.0) in die
Telegram-Gruppe weiterleiten, z. B. die Alarme der Überwachung. Das Gateway muss von home-central aus
**im Netz erreichbar** sein.

1. Im Gateway: **System → Kanal-API → Schlüssel erzeugen**, Schlüssel kopieren.
2. In home-central: **Einstellungen → MeshCore-Gateway**: Adresse (IP oder Hostname des Gateways) und
   API-Schlüssel eintragen, **Speichern**, dann **Verbindung testen**. Danach erscheinen die Kanäle des
   Gateways als Häkchen.
3. Gewünschte Kanäle anhaken, **Weiterleitung aktiv** setzen, speichern.

- **auch Meldungen des Gateways selbst**: Alarme, die das Gateway in einen Kanal sendet, kommen mit.
  Ohne Haken nur Nachrichten anderer Teilnehmer.
- **zusätzlich an ntfy**: dieselben Nachrichten auch in den ntfy-Kanal (wenn ntfy aktiv ist).
- In Telegram sieht eine Nachricht so aus: `📡 sps-alarm · DE-BY-SUL02-SPS-GW:` und darunter der Text.
  Mehrere Nachrichten aus einer Abfrage kommen gesammelt in einer Telegram-Nachricht.
- Abfrage alle 15 s. Beim **ersten** Abruf (oder nach Wechsel der Adresse) werden vorhandene Nachrichten
  übersprungen, damit kein alter Verlauf in die Gruppe kommt. Danach merkt sich home-central die
  Position, auch über einen eigenen Neustart hinweg.
- Startet das **Gateway** neu, liest home-central dessen Kanäle wieder von vorn: alles seit dem Neustart
  ist neu und wird weitergeleitet.
- Das Gateway hält nur die letzten 200 Kanal-Zeilen im RAM. War home-central länger nicht erreichbar,
  kommt der Hinweis **„Nachrichten verpasst“**.
- Kann Telegram nicht senden, bleibt die Position stehen: beim nächsten Abruf (1 min) wird nachgeliefert.

**Warnungen ins Mesh senden:** Dieselben Warnungen, die in die Telegram-Gruppe gehen, kann home-central auch in
einen MeshCore-Kanal schicken. So erreichen sie auch Leute ohne Internet.
1. Im Gateway: System → Kanal-API → **„Senden erlauben in“** den Kanal wählen (z. B. `warnungen`), „Übernehmen“.
2. In home-central, Karte MeshCore-Gateway: **Warnungen ins Mesh senden** aktivieren, denselben Kanal wählen und
   die Arten anhaken: **DWD** (Wetterwarnungen), **NINA** (Bevölkerungsschutz: MoWaS, KATWARN, BIWAPP, Polizei,
   Hochwasser), **Windböen** (Spessartwetter).

- Jede Warnung geht **einmal** ins Mesh (wie bei Telegram). Ein Neustart von home-central meldet eine noch
  laufende Warnung einmal neu.
- Mehrzeilige Texte werden zu einer Zeile, zu lange kürzt das Gateway (Platz ca. 140 Zeichen).
- Das Gateway nimmt höchstens **10 Nachrichten pro Stunde** an. Lehnt es ab (Limit, Kanal nicht freigegeben),
  versucht home-central es alle 30 s erneut; der Grund steht im Log (`Senden ins Mesh abgelehnt`).
- Was home-central selbst ins Mesh schickt, wird beim Weiterleiten Mesh → Telegram übersprungen, damit
  Warnungen nicht doppelt in der Gruppe landen.

### 3.7 Heizung über esp-p4d (ab 0.5.0)

Das **[esp-p4d](https://github.com/peterhagelhof7-cmd/esp-p4d)** (Firmware ab 0.2.0, Vitalwerte ab 0.3.0;
[Web-Flasher](https://peterhagelhof7-cmd.github.io/esp-p4d/)) liest eine Fröling-Heizung (Lambdatronic S3200) über deren
Service-Schnittstelle COM1 aus. home-central holt sich davon Zustand, Störung und Werte.

1. Im esp-p4d: **Einstellungen → API für home-central**, Schlüssel kopieren. Unter **Werte** die Werte
   anhaken, die home-central bekommen soll (ohne Haken: alle).
2. In home-central: **Einstellungen → Heizung (esp-p4d)**: Adresse und Schlüssel eintragen,
   **Abruf aktiv**, speichern, **Verbindung testen**.

- Als Adresse die **IP** nehmen (im Router fest vergeben). `esp-p4d.local` funktioniert auf dem Server
  nur, wenn dort mDNS-Namensauflösung (`libnss-mdns`) eingerichtet ist.
- Abfrage alle 30 s. Die Startseite zeigt eine Karte **Heizung** mit Zustand, Störung und Werten.
- Telegram: **`@bot heizung`** antwortet mit Zustand, Störung und den Werten (höchstens 30).
- Telegram (ab 0.8.0): **`@bot heizung verlauf`** schickt ein Diagramm der letzten 12 h aus dem
  Verlauf (unten), **`@bot heizung verlauf 24`** für 24 h (1–168). Oben Kessel, Puffer oben/mitte/unten
  und Warmwasser, darunter Abgas; grau = Feuer an. Welche Werte das sind, legt die **Zuordnung** auf
  der Seite *Verlauf* fest. Braucht auf dem Server `python3-matplotlib` (installiert `install.sh`
  ab 0.8.0; bei älteren Installationen einmal
  `sudo apt install --no-install-recommends python3-matplotlib`, ca. 70 MB).
- Telegram (ab 0.12.1): **`@bot nachlegen`** gibt eine Empfehlung, wie viel Holz beim nächsten
  Anfeuern sinnvoll ist. Grundlage ist der berechnete Pufferladezustand (Puffer oben/mitte/unten,
  Grenzen `hz_buf_min`/`hz_buf_max`): Eine Auswertung von 36 Abbränden (23.10.–22.11.2026) zeigte,
  dass die Heizphase fast immer ~5 h dauert und danach der Puffer voll ist – übriges Holz brennt in der
  ineffizienten **Feuererhaltung** ab. Entscheidend ist der Puffer *vor* dem Anfeuern, die
  Außentemperatur spielt keine Rolle.

  | Puffer geladen | Empfehlung | Feuererhaltung bisher (Median) |
  |---|---|---|
  | bis 15 % | ✅ volle Ladung | 0 % |
  | 16–35 % | 🟡 etwas weniger als voll | 36 % |
  | 36–60 % | 🟠 halbe Ladung oder später anfeuern | 55 % |
  | über 60 % | ⛔ noch nicht anfeuern | 68 % |

  Brennt der Kessel noch (Anheizen/Heizen/Feuererhaltung), gibt es keine Empfehlung, nur den
  Pufferstand. Meldet der Kessel einen Wert „Holzmenge“, wird er mit angezeigt. Die Stufen stehen in
  `hc/heizung.py` (`NACHLEGEN_STUFEN`); die Holzmenge selbst wird nicht erfasst.
- **Meldungen** (in die Telegram-Gruppe, zusätzlich an ntfy, wenn dort Warnungen an sind):
  - **Störung**: Meldet der Kessel eine Störung, kommt sie einmal; eine andere Störung wird neu gemeldet,
    danach „Heizungsstörung behoben“.
  - **ohne Daten**: Ist das esp-p4d länger als 10 min nicht erreichbar oder antwortet der Kessel dem
    esp-p4d so lange nicht, kommt eine Meldung; wenn wieder Daten kommen, eine Entwarnung.
  - **Feuer aus** (ab 0.8.0): Wechselt der Kessel nach „Anheizen“/„Heizen“ auf „Feuer Aus“
    (Zwischenzustände wie „Ausbrand“ oder „Tür offen“ sind egal), kommt eine Meldung mit Heizdauer,
    Puffer oben/mitte/unten (laut Zuordnung), Pufferladezustand und empfohlener Holzmenge (sofern der
    Kessel diese Werte liefert). Startete home-central erst während des Heizens, wird der Beginn aus dem
    Verlauf genommen, sonst steht „mind.“ vor der Dauer.
    Ab 0.11.0: War die Heizphase kürzer als **30 min**, kommt stattdessen **„Anheizen fehlgeschlagen“**
    (Holz hat nicht gezündet) mit Dauer und Uhrzeit – gleicher Haken. Ab 0.11.1: Lag der eigene
    Pufferladezustand dabei schon bei **60 % oder mehr**, heißt die Meldung stattdessen „Feuer nach … wieder
    aus – Puffer war schon voll“ (mit Puffer oben/mitte/unten): Dann hat vermutlich der Kessel abgebrochen,
    weil kein Platz mehr war, und es ist keine Fehlzündung.
    Ebenfalls ab 0.11.0 zeigt „Feuer aus“ die Zeile **„davon Feuererhaltung X h Y min (Z %)“**, berechnet
    aus den aufgezeichneten Kesselzuständen (Raster ca. 5 min). Feuererhaltung ist ineffizient – das Ziel
    ist eine Holzmenge, bei der der Puffer voll wird, ohne dass der Kessel danach lange in Glut weiterläuft.
    Ab 0.9.1 rechnet home-central den Pufferladezustand zusätzlich selbst aus oben/mitte/unten: je
    Fühler linear zwischen „0 % bei“ (Standard 30 °C) und „100 % bei“ (Standard 80 °C), gemittelt;
    beide Grenzen unter *Einstellungen → Heizung*. Der Wert des Kessels steht dahinter („· Kessel 65 %“).
    Grund: Der Kessel kann Fühler einrechnen, die gar nicht im Puffer sitzen (bei der S3200 hier ist
    „Puffertemperatur Fühler 2“ derselbe Eingang wie der Kollektorfühler).
  - **Puffer mitte unter Vorlauf-Soll** (ab 0.9.5): Liegt *Puffer mitte* unter der Vorlauf-Solltemperatur
    von Heizkreis 1 (beide laut Zuordnung auf der Seite *Verlauf*, neue Rolle „Vorlauf-Soll Heizkreis 1“;
    ohne gespeicherte Zuordnung gilt der Vorschlag), kommt einmal „Zeit zum Anheizen“. Erneut erst,
    nachdem der Puffer mindestens 3 K über dem Soll lag. Keine Meldung, solange der Kessel „Anheizen“/
    „Heizen“ meldet oder das Soll 0 ist (Heizkreis aus). Werte aus der 5-min-Aufzeichnung.
  - **Kesseltüre offen** (ab 0.12.0): Meldet der Kessel länger als **20 min** den Zustand „Tür offen“,
    kommt **jede Minute** „🚪🔥 Kesseltüre offen, ACHTUNG! (seit N min)“ an Telegram und ntfy (dort nur,
    wenn „Warnungen“ an ist; nicht ins Mesh). Die Wiederholung endet erst, wenn die Tür **2 min am Stück**
    zu ist. Dann kommt einmal „✅ Kesseltüre wieder zu.“ War sie nur kurz zu und dann wieder offen
    (Schalterprellen), läuft alles weiter, auch die 20 min vor dem ersten Alarm zählen ab dem ersten Öffnen.
    Der Zustand wird alle 30 s abgefragt. Ist der Kessel bzw. das esp-p4d nicht erreichbar, bleibt der letzte
    bekannte Stand bestehen, ein laufender Alarm wiederholt sich also weiter (dazu kommt die Meldung „ohne Daten“).
  - **Zustand des esp-p4d** (ab 0.9.0, esp-p4d-Firmware ab 0.3.0; Abruf von `/api/v1/status` jede
    Minute): Neustart nach Absturz, Watchdog oder Spannungseinbruch (normale Neustarts wie Update
    oder Strom an nicht); WLAN-Signal länger als 10 min unter −80 dBm (Entwarnung ab −75 dBm); Chip
    ab 75 °C (Entwarnung unter 70 °C); kleinster freier Speicher unter 20 KB; mehr als 10 % Fehler bei
    den COM1-Abfragen einer Werte-Runde (Entwarnung ab 2 %). `@bot heizung` hängt eine Zeile mit
    Signal, Chip-Temperatur, Laufzeit und Neustart-Grund an. Der Verlauf zeichnet unter „p4d“ Signal,
    Chip-Temperatur, Speicher, längsten Schleifendurchlauf und COM1-Runde mit auf.
- Die Heizungs-Einstellungen gehen nicht in die Einstellungs-Kopie für den Infoscreen.
- **Verlauf** (ab 0.7.0, Seite *Verlauf* oben auf der Übersicht): Grundlage für die geplante
  Anfeuer-Empfehlung. Alle 5 min zeichnet home-central **alle** Werte des esp-p4d auf, dazu Innenraum
  (Infoscreen), Spessartwetter und OWM. Zustandswechsel des Kessels (Betriebsart, Zustand, Störung)
  werden mit Zeitpunkt gespeichert, die stündliche Vorhersage von **Open-Meteo** (Temperatur,
  Sonneneinstrahlung, Bewölkung, Wind, Luftfeuchte) alle 3 h mit dem Zeitpunkt des Laufs.
  - Datei `/var/lib/home-central/history.db` (SQLite), etwa 10–20 MB pro Jahr. Unveränderte Werte
    werden höchstens alle 30 min geschrieben; Rohdaten älter als 90 Tage werden nachts zu
    Stundenmitteln verdichtet. Gesichert wird sie mit dem Backup der VM.
  - **Zuordnung:** Auf der Seite *Verlauf* festlegen, welcher Kesselwert Puffer oben/mitte/unten,
    Warmwasser, Vorlauf, Außen, Kollektor usw. ist. home-central schlägt die Zuordnung anhand
    der Namen vor (bitte prüfen und speichern). Aufgezeichnet wird unabhängig davon alles.
  - **Raumtemperatur:** Die S3200-Werte „Raumtemperatur“ (einer je Heizkreis) sind Sollwerte, keine
    Messwerte (z. B. konstant 20 °C). Seit 0.9.4 gibt es dafür keine Rolle mehr; Web-Diagramm und
    `heizung verlauf` zeigen stattdessen die Innentemperatur vom Infoscreen (DHT22) als „Innen“.
  - **Diagramm** über 24 h, 7 Tage, 30 Tage oder 1 Jahr; **CSV-Export** (Semikolon, Dezimalkomma).
  - Mischerstellung und Pumpen (z. B. Solarpumpe) sind beim S3200 Ausgänge, die das esp-p4d noch
    nicht liest.
- **Infoscreen-Slide „Heizung“** (ab home-central 0.6.0 + Infoscreen-Firmware 1.4.0): Zustand, Störung
  und die ersten **12** Werte (Reihenfolge wie im esp-p4d). Der Slide ist nur an, solange die Heizung hier
  eingerichtet ist; ausblenden wie jeden Slide unter *Anzeige*. Ältere Infoscreen-Firmware ignoriert die
  Heizungsdaten einfach. Die Live-Slides auf der Startseite zeigen ihn ebenfalls.
  Ab 0.9.2 gehen die Namen gekürzt an den Slide („Puffertemperatur Mitte“ → „Puffer mitte“,
  „Kesseltemperatur“ → „Kessel“, „Empfohlene Holzmenge beim Nachlegen“ → „Holz nachlegen“), damit Name und
  Wert gleich groß stehen können (Infoscreen-Firmware ab 1.4.2); Bot und Weboberfläche zeigen weiter die vollen Namen.

### 3.8 Medikamente (therapy, ab 0.10.0)

Seite **Medikamente** (Startseite → 💊). Pro Medikament: Name, Person (für wen; Vorschläge aus den
schon angelegten), Einheit (Standard „Stück“), Packungsgröße, Rhythmus **täglich** oder **wöchentlich**
(mit Wochentag), Dosis pro Einnahmetag in halben Schritten (0,5 / 1 / 1,5 …), aktueller Bestand, Notiz.

- **Der Bestand wird berechnet**, nicht täglich abgehakt: Rest = gezählter Bestand − Dosis × Einnahmetage
  seit dem Zählen. Der eingegebene Bestand gilt **nach** der heutigen Einnahme, ebenso der angezeigte
  Rest. „Reicht noch N Tage“ = voll gedeckte Tage ab morgen, „leer ab“ = erster Tag ohne volle Dosis.
- **+1 Packung gekauft** zählt eine Packungsgröße dazu. **Gezählt** übernimmt den echten Bestand, wenn
  Rechnung und Schachtel auseinanderlaufen. **Pausieren** friert den Rest ein, **Fortsetzen** zählt ab
  heute weiter. Ändert man beim Bearbeiten Dosis oder Rhythmus, gilt ab heute neu gerechnet.
- **Meldungen** (nur Telegram, weder ntfy noch Mesh – Gesundheitsdaten):
  - **Sonntags 10 Uhr**, direkt nach der Kino-Vorschau, eine eigene Meldung „Medikament nachbestellen“
    mit allen Medikamenten unter **30 % einer Packung oder unter 14 Tagen Reichweite** – nur wenn es
    etwas nachzubestellen gibt. Läuft home-central sonntags erst nach 10 Uhr an, wird nicht nachgeholt
    (wie beim Kino).
  - **Sofort-Meldung** (auch unter der Woche), wenn die Reichweite unter **7 Tage** fällt – einmal pro
    Engpass; nach Kauf, Zählen, Bearbeiten oder Pausieren wieder scharf. 0 = aus.
  - Schwellen auf der Seite unter *Nachbestellen* änderbar.
- **Bot:** `@bot therapy` (oder `@bot medikamente`) meldet alle Bestände, nach Person gruppiert, mit Notiz (ab 0.10.1). Die Frage
  selbst geht wie jede Gruppennachricht an ntfy weiter (nur das Wort, keine Bestände), die Antwort nicht.
- **Speicher:** eigene Datei `/var/lib/home-central/therapy.json` (0600). Sie ist **nicht** im
  Einstellungs-Export und nicht im Infoscreen-Spiegel; Sicherung über die Seite (*Sicherung herunterladen /
  einspielen*, Einspielen ersetzt alles) oder mit dem Datenverzeichnis. Namen erscheinen nicht im Log.

### 3.9 Feste Meldungen des Bots (Zeitplan)

| Wann | Meldung |
|---|---|
| täglich 6 Uhr | **Tagesübersicht:** Wetter jetzt/heute mit Hinweisen (Glätte, Regen, Sturm …), DWD-Warnung, ab 0.12.0 **Heizungsstand** (Modus/Zustand, Störung, Puffer oben/mitte/unten mit berechnetem Ladezustand) und **Außentemperatur vom Kesselfühler**, nächster Feiertag. Danach die nächsten 5 Termine (eigene, Müll, Feiertage) mit Wochentag, z. B. „Montag 16.11. Abfuhr: Biomüll“. |
| sonntags 6 Uhr | zusätzlich **alle Termine der kommenden Woche** (Montag bis Sonntag) |
| sonntags 10 Uhr | Kino-Vorschau, danach ggf. Medikamente (3.8) |
| täglich 17 Uhr | ab 0.12.0 **Müll-Erinnerung** am Vorabend jeder Abfuhr: „🗑 Morgen Biomüll – bitte rausstellen!“ (mehrere Tonnen in einer Meldung) |

Heizungszeilen gibt es nur, wenn die Heizung eingerichtet ist (3.7); fehlen Daten seit über 10 min,
steht dort der Grund. Puffer und Außentemperatur kommen über die Rollen der Seite *Heizung*.
Startet home-central erst nach dem jeweiligen Zeitpunkt (Update, Neustart), wird die Meldung an diesem
Tag nicht nachgeholt. Tagesübersicht, Wochenliste und Müll-Erinnerung gehen auch an ntfy (3.5).

### 3.10 Shellys über den shelly-watcher (ab 0.13.0)

home-central spricht nicht direkt mit den Shellys, sondern mit dem
**[shelly-watcher](https://github.com/peterhagelhof7-cmd/shelly-watcher)** (ab 1.3.0).

1. Im shelly-watcher unter **Einstellungen**: Web-Passwort setzen, unter **API** einen Schlüssel erzeugen und
   zum Schalten **Aktionen erlauben** einschalten (ohne: nur Anzeige).
2. In home-central: **Einstellungen → Shellys (shelly-watcher)**: Adresse und Schlüssel eintragen,
   **Anbindung aktiv**, speichern, **Verbindung testen**.

**Telegram** (immer mit `@bot`, der Befehl steht am Anfang):

| Befehl | Wirkung |
|---|---|
| `shelly` | alle schaltbaren Shellys mit Zustand und Leistung, aktive Automatiken |
| `stop Name` (auch `aus`) | ausschalten |
| `start Name` (auch `ein`) | einschalten |
| `cycle Name`, `cycle Name 30s` | ausschalten und nach 10 s (einstellbar) bzw. 30 s wieder ein |

- **Name** ist der Gerätename im shelly-watcher; Groß/klein, Leerzeichen und Bindestriche sind egal. Bei mehreren
  Kanälen der Kanalname oder die Nummer (`stop Heizraum 2`). Kanalnamen kennt der shelly-watcher erst nach der
  ersten Sicherung des Geräts. Geschaltet wird nur bei genau einem exakten Treffer, sonst kommen Vorschläge.
- **cycle** schaltet der Shelly selbst wieder ein (Timer im Gerät). Deshalb funktioniert es auch, wenn am Shelly
  der Router hängt. Ein ausgeschalteter Shelly bleibt aus. Danach meldet home-central, ob er wieder an ist.
  Solange steht als Zustand **Cycle, wieder an in … s** statt *aus* (Seite *Shellys* und Telegram-Liste).
- Befehle, die älter als **2 min** sind (Internetausfall), werden nicht mehr ausgeführt.
- Schalten kann **jeder in der Telegram-Gruppe**. Einzelne Kanäle lassen sich auf der Seite *Shellys* **sperren**;
  die Sperre gilt für Telegram, Automatik und Weboberfläche von home-central.

**Automatik** (Seite *Shellys*): *Internet* oder *ein Gerät im Netz* länger als X min nicht erreichbar → Shelly
aus/ein, aus, ein oder neu starten.

- **Internet** gilt als weg, wenn 1.1.1.1, 9.9.9.9 und 8.8.8.8 (Port 443, ohne DNS) gleichzeitig nicht antworten.
  Ein **Gerät** wird per TCP geprüft (ohne Angabe Port 80); auch „Port geschlossen“ zählt als erreichbar.
  Verwirft das Gerät Pakete auf dem Port, einen offenen Port angeben, z. B. `192.168.1.20:22`.
- Geprüft wird alle 30 s, eine erfolgreiche Prüfung setzt die Zeit zurück. Je Ausfall höchstens so viele Versuche
  wie eingestellt (Standard 3) mit Pause dazwischen (Standard 15 min). Die Pause muss länger sein, als Router oder
  Modem zum Hochfahren brauchen. Konnte sicher nichts geschaltet werden, folgt nach 2 min ein neuer Anlauf.
- Meldungen gehen an Telegram und ntfy (Warnungen). Während eines Internetausfalls werden sie gesammelt und mit
  Uhrzeit nachgeliefert. Die Automatik braucht home-central, shelly-watcher und Shelly im selben, laufenden
  LAN/WLAN: Hängt auch der Switch oder Access Point am Shelly, geht nur `cycle`.
- Regeln, Sperren und Zählerstand: `/var/lib/home-central/shelly.json` (nicht im Einstellungs-Export). Ein Neustart
  setzt die Zahl der Versuche nicht zurück.

### 3.11 Tanken (ab 0.14.0)

1. Kostenlosen Key unter <https://onboarding.tankerkoenig.de> beantragen (wird dort von Hand freigeschaltet).
   Jede Installation braucht einen eigenen; Keys nicht veröffentlichen.
2. **Einstellungen → Tanken**: Key eintragen, bei Bedarf eigenen Ort und Umkreis (1–25 km), **Speichern**,
   dann **Abruf testen**.

| Befehl (mit `@bot`) | Antwort |
|---|---|
| `tanken Benzin` | die 5 günstigsten offenen Tankstellen für E10 |
| `tanken Diesel` | dasselbe für Diesel (B7) |
| `tanken` | je 3 für beide Sorten |

- Abgefragt wird nur auf Befehl; innerhalb von 5 Minuten gilt der letzte Abruf (Vorgabe von Tankerkönig).
- Quelle: Tankerkönig mit Daten der Markttransparenzstelle für Kraftstoffe, CC BY 4.0. Die Antwort geht wie andere
  Bot-Antworten auch an ntfy (3.5). Key und Ort werden nicht an den Infoscreen gespiegelt.
- „Key existiert nicht oder ist deaktiviert“: Key prüfen; bei Sperre Tankerkönig anschreiben, keinen zweiten beantragen.

---

## 4. Infoscreen koppeln

1. Infoscreen auf Firmware ≥ v1.3.0 bringen (OTA oder Web-Flasher); Datenquelle „Automatisch“.
2. Nach spätestens ~2 min erscheint in der Übersicht die **Kopplungsanfrage** → **Freigeben**.
3. Innerhalb von 30 s holt der Infoscreen den Token, startet neu und ist danach **online**
   (Übersicht → Infoscreen).
4. Telegram-Token eintragen (falls noch nicht geschehen).

Ab dann:
- Der Infoscreen ruft alle 15 s `/api/v1/screen` ab und meldet sich jede Minute mit Status.
- Ändert sich eine Einstellung, spiegelt der Infoscreen sie für den Notbetrieb in seinen Speicher.
- Bot-Kommando `reboot` bzw. **Infoscreen neu starten** wirken beim nächsten Abruf.

**Entkoppeln:** Übersicht → Gekoppelte Geräte → ✕. Dabei wird der API-Token erneuert: Der
entkoppelte Infoscreen bekommt 401 und fragt erneut an (neue Freigabe nötig); weiterhin gekoppelte
Geräte holen den neuen Token automatisch. Im Infoscreen selbst: Datenquelle → „Kopplung lösen“.

---

## 5. Betrieb

| Was | Befehl / Ort |
|---|---|
| Status | `systemctl status home-central` |
| Log | `journalctl -u home-central -f` oder Übersicht → Einstellungen → System → Log herunterladen |
| Neustart | `sudo systemctl restart home-central` |
| Einstellungen | `/var/lib/home-central/config.json` |
| Geheimnisse | `/var/lib/home-central/secrets.json` (Passwort-Hash, API-Token, Session-Schlüssel, Kopplungen) |
| Medikamente | `/var/lib/home-central/therapy.json` (Gesundheitsdaten, siehe 3.8) |
| Zeitserver | `chronyc tracking`, `chronyc clients` |
| mDNS | `avahi-browse -rt _home-central._tcp` (Paket `avahi-utils`) |

**Backup:** `/var/lib/home-central` sichern (enthält Keys und Token – vertraulich behandeln).
Alternativ Einstellungen → System → **Einstellungen herunterladen** (ohne Passwort/Token/Kopplungen).

**Abfrage-Intervalle:** Wetter 20 min (Vorhersage ~3 h), Spessart 30 min, DWD/NINA 15 min,
Kurse 5 min, Fritzbox 10 s, Müll 6 h, Kino 6 h, Flugzeuge 4 min (adsb.lol erlaubt nur 500 Abfragen am Tag; ist das Kontingent aus, wartet home-central bis zur Freigabe), Satelliten 2 h / Asteroiden 6 h.
Nach einem Fehler wird früher erneut versucht; die letzten guten Daten bleiben erhalten.

---

## 6. Fehlersuche

**Keine Kopplungsanfrage.** Infoscreen-Webinterface → Datenquelle zeigt den Zustand. „Im Netz nicht
gefunden“ → `systemctl status avahi-daemon`, beide Geräte im selben Subnetz? Windows-Rechner sehen
mDNS-Antworten oft wegen der Firewall nicht – das sagt nichts über den Infoscreen aus.

**Quelle rot in der Übersicht.** Fehlermeldung steht darunter. Typisch: Key fehlt/ungültig (OWM,
N2YO), Fritzbox ohne UPnP-Statusinformationen, Zeitüberschreitung bei NASA (wird nach 15 min erneut
versucht). Meldet eine Quelle > 1 h Fehler, schickt der Bot einmal „Download-Problem“.

**`CERTIFICATE_VERIFY_FAILED … unable to get local issuer certificate`.** Der Server schickt sein
Zwischenzertifikat nicht mit (so bei warnung.bund.de/NINA am 26.10.2026). Browser stört das nicht, Python
schon. Ab 0.9.3 lädt home-central das fehlende Zertifikat einmal über die im Serverzertifikat angegebene
Adresse (AIA) nach – im Log `Zwischenzertifikat nachgeladen`. Die Kette muss trotzdem bis zu einer
Wurzel aus `ca-certificates` reichen; selbstsignierte, abgelaufene oder fremde Zertifikate bleiben abgelehnt.

**Bot antwortet nicht / doppelt.** Läuft der Bot noch irgendwo anders mit demselben Token (alter
Infoscreen im Direkt-Modus, Notbetrieb)? Im Log nach `getUpdates`-Warnungen suchen.

**ntfy: nichts kommt an.** Weiterleitung aktiv und Häkchen gesetzt? **Testnachricht senden** – meldet
die Seite einen Fehler, steht der Grund im Log (`ntfy fehlgeschlagen: …`). Kommt der Test an, aber keine
Gruppennachrichten: Datenschutz-Modus des Bots prüfen (siehe 3.5). Im Handy ntfy vom
Akku-Sparen ausnehmen, sonst kommen Benachrichtigungen verspätet.

**MeshCore: nichts kommt an.** Übersicht → Zeile „MeshCore-Gateway“ zeigt den letzten Fehler.
`HTTP 401` = Schlüssel falsch (im Gateway neu erzeugt?), `HTTP 403` = Kanal-API im Gateway
ausgeschaltet, `ConnectTimeout` = Gateway von home-central aus nicht erreichbar (anderes Netz, keine
Route). Kanal angehakt? Kanalnamen müssen exakt wie im Gateway heißen; ein umbenannter Kanal steht als
„(fehlt am Gateway)“ in der Liste.

**Infoscreen „offline“.** Er ruft seit > 10 min nicht ab: WLAN, Stromversorgung, Firmware-Modus
(Datenquelle) prüfen. Nach 30 min ohne home-central wechselt er selbst in den Notbetrieb.

**Weboberfläche nicht erreichbar.** `systemctl status home-central`; belegt ein anderer Dienst Port 80?
`ss -tlnp | grep :80`.

---

## 7. Sicherheit

- Weboberfläche mit Passwort (scrypt-Hash) und Session-Cookie; ohne Login sind alle Seiten und
  internen APIs gesperrt.
- Die Infoscreen-API braucht den **API-Token** (`X-HC-Token`); neue Geräte bekommen ihn nur nach
  **Freigabe** in der Weboberfläche. Ohne Token sind nur `/api/v1/health` und die Kopplungsanfrage
  erreichbar.
- Keys, Token und Kopplungen liegen nur in `/var/lib/home-central` (0600, Benutzer `home-central`),
  nie im Repo.
- Kein HTTPS: für das Heimnetz gedacht, nicht ins Internet freigeben.
- Medikamente (3.8) sind Gesundheitsdaten: eigene Datei, nur Telegram-Meldungen, nicht an ntfy, Mesh
  oder Infoscreen, nicht im Einstellungs-Export. Wer in der Telegram-Gruppe ist, sieht die Bestände.
- ntfy-Weiterleitung: Wer den Kanalnamen kennt, kann lesen und schreiben (siehe 3.5).
- MeshCore-Gateway: Der API-Schlüssel erlaubt das Lesen von Kanälen und Nachrichten und – nur wenn im
  Gateway freigegeben – das Senden in genau einen Kanal (max. 10 pro Stunde). Er steht in
  `config.json` und im Einstellungs-Export (wie die übrigen Keys), wird aber nicht an den Infoscreen
  gespiegelt und nie im Klartext in der Weboberfläche angezeigt. Die Abfrage läuft per HTTP durchs LAN.
