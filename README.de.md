# DayZ Colony Admin

Web-Admin für DayZ-Server unter **Linux**. Ohne Client-Mod, Spieler müssen nichts installieren.
Die ausführliche Anleitung steht in der [englischen README](README.md).

- **Live-Karte** mit Position, Gesundheit und Ping aller Spieler
- **Aktionen**: teleportieren, Items erzeugen, heilen, Nachricht, Kick, Bann
- **Logbuch**: wer wann wie lange da war, Kämpfe, Tode, Bauten
- **Bewegungen**: Wege der Spieler auf der Karte, mit Zeitleiste zum Abspielen
- **Bauten** auf der Karte, mit Erbauer, wenn das Server-Log ihn kennt
- Deutsch und Englisch, umschaltbar. Getestet mit Chernarus, Livonia, Sakhal und Nasdara.

## Installation

Voraussetzungen: Linux mit systemd, DayZ-Server als Dienst mit `-profiles=...` und `-adminlog`, Python ab 3.10, Node.js ab 20 mit npm.

```bash
git clone https://github.com/thenaxon/dayz-colony-admin.git
cd dayz-colony-admin
sudo ./install/install.sh --with-web --dry-run   # zeigt nur, was passieren würde
sudo ./install/install.sh --with-web             # fragt nach einem Admin-Passwort
sudo systemctl restart dayz                      # schaltet das Skript ein, wann es dir passt
sudo colony-admin status
```

Danach `http://127.0.0.1:8795` öffnen, vom eigenen PC aus mit SSH-Tunnel: `ssh -L 8795:127.0.0.1:8795 du@dein-server`

**Kartenbild:** Ohne Bild zeigt die App ein Koordinatengitter. Das Bild erzeugst du auf deinem eigenen Server, einmal je Karte. Der Server startet dabei zweimal neu, alle Spieler fliegen raus:

```bash
sudo apt install python3-numpy python3-pil
sudo colony-admin build-map
```

**Wenn der Server mit dem Skript nicht hochkommt**, startet er nach 6 Minuten automatisch ohne das Skript. Wieder einschalten: `sudo colony-admin enable`, dann den Server neu starten.

**Update:** `git pull`, dann `sudo ./install/install.sh`. **Entfernen:** `sudo ./install/uninstall.sh`.

## Wichtig

- **Nicht offen ins Internet stellen.** Ein Passwort gilt für alles. Nimm ein VPN oder einen SSH-Tunnel.
- Die App speichert Namen, Spieler-IDs, Zeiten und Positionen aller Spieler, aber keine IP-Adressen. Bewegungen werden nach 30 Tagen gelöscht (`TRACK_DAYS`). Bei einem öffentlichen Server solltest du deine Spieler darüber informieren (DSGVO).

Inoffizielles Projekt, keine Verbindung zu Bohemia Interactive. Lizenz: [MIT](LICENSE).
