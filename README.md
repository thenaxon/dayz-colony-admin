# DayZ Colony Admin

A web admin panel for DayZ servers on **Linux**. No client mod, players install nothing.

*Deutsche Kurzfassung: [README.de.md](README.de.md)*

- **Live map**: where every player is, with health, blood and ping
- **Actions**: teleport, spawn items (next to a player, into the inventory, anywhere on the map), heal, message, kick, ban
- **Logbook**: who was on the server, when and how long, fights, deaths, building
- **Movements**: the path of every player on the map, with a timeline to play back
- **Structures**: fences, towers, tents and containers on the map, with the builder if the server log knows him
- **Languages**: English and German, switchable in the app
- **Maps**: Chernarus, Livonia, Sakhal and Nasdara were tested. Community maps should work too, because size, places and the image are read from your own server.

![Logbook and map](docs/screenshot.png)

## How it works

    browser -> web (Node) -> bridge (Python) -> files -> script in the mission (init.c)
                                             -> BattlEye RCon
                                             -> admin logs (*.ADM)

A small script is appended to the `init.c` of your mission before every server start. It writes the positions to a file and executes the commands of the admin. The bridge runs next to the DayZ server, the web interface on the same or on another machine.

**If a start with the script fails** (for example after a DayZ update), the server is restarted once without it after 6 minutes. The script then stays off until you switch it on again. Your mission is saved before the first start.

## Requirements

- Linux with systemd, root access
- A DayZ server that runs as a systemd service, with the start parameters `-profiles=...` and `-adminlog`. Other ways of starting (LinuxGSM, tmux, own scripts) work with a manual step, see below.
- Python 3.10 or newer (no further packages)
- For the map image: `python3-numpy` and `python3-pil`
- For the web interface: Node.js 20 or newer with npm, or Docker
- For kick, ban and messages to everyone: BattlEye RCon, that is `RConPassword` and `RConPort` in `beserver_x64.cfg`

Tested with DayZ 1.30 on Debian 13.

## Installation

```bash
git clone https://github.com/thenaxon/dayz-colony-admin.git
cd dayz-colony-admin

# 1. Look at what would happen. Changes nothing.
sudo ./install/install.sh --with-web --dry-run

# 2. Install. Asks for an admin password for the web interface.
sudo ./install/install.sh --with-web

# 3. Restart your DayZ server when it suits you. This activates the script.
sudo systemctl restart dayz

# 4. After 1 to 2 minutes
sudo colony-admin status
```

The installer finds the DayZ service and reads the folders, the mission and RCon from it. What it cannot find, it asks for. It never restarts the DayZ server and never changes your firewall. In your server configuration it only sets `adminLogPlacement = 1` and `adminLogBuildActions = 1` (after asking, with a backup copy), the logbook needs both for building.

Then open `http://127.0.0.1:8795` on the server. From your PC, use an SSH tunnel:

```bash
ssh -L 8795:127.0.0.1:8795 you@your-server
```

Or let the web interface listen on an address of your home network or VPN: `--web-host 192.0.2.10`.

### The map image

Without an image the app shows a grid with coordinates. Everything works, it just looks plain. This repository contains no map images, because they are content of Bohemia Interactive. You create the image from your own server:

```bash
sudo apt install python3-numpy python3-pil
sudo colony-admin build-map
```

**The DayZ server restarts twice and all players are disconnected.** Plan about 5 minutes. It is needed once per map.

### Web interface on another machine

1. On the DayZ server: install without `--with-web`, but with `--bridge-host <address>`. Open port 8799 **only for the other machine** in the firewall.
2. On the other machine, with Docker:

```bash
cd dayz-colony-admin/web
cp .env.example .env && chmod 600 .env
# Type the admin password, press Enter and then Ctrl+D. Copy both lines of the output into .env.
docker run --rm -i -v "$PWD:/app:ro" -w /app node:22-alpine node tools/hash-password.mjs --env
# Then set in .env: BRIDGE_URL=http://<dayz server>:8799
# and BRIDGE_TOKEN (on the DayZ server: sudo cat /etc/dayz-colony-admin/bridge-token)
docker compose up -d --build
```

The connection between web and bridge is not encrypted. Use it only inside your own network or through a VPN.

### Without a systemd service (LinuxGSM and others)

Leave the question for the service empty. Then run this before **every** start of the server, for example in your start script:

```bash
sudo colony-admin prestart
```

There is no automatic switch-off in this case. If the server does not come up, run `sudo colony-admin disable` and `sudo colony-admin prestart`, then start again. This way of starting has not been tested on a real server yet.

## Settings

Everything is in `/etc/dayz-colony-admin/config.env`, each line is explained in [config.env.example](install/config.env.example). The most important ones:

| Key | Meaning |
| --- | --- |
| `SERVER_NAME` | Name in the app |
| `DEFAULT_LANG` | `auto` (browser language), `en` or `de` |
| `TRACK_DAYS` | Movements are deleted after this many days (30) |
| `TIMEZONE` | Only if the DayZ server does not run in the time zone of the system, for example `Europe/Vienna` |
| `WEB_HOST`, `WEB_PORT` | Address of the web interface |
| `MISSION_DIR` | Change it when you switch the map |

After a change: `sudo systemctl restart dayz-colony-admin-bridge dayz-colony-admin-web`.

## Commands

| Command | Effect |
| --- | --- |
| `colony-admin status` | State of server, bridge, script and map |
| `colony-admin disable` / `enable` | Script off / on from the next restart (`--restart`: at once) |
| `colony-admin build-map` | Create the map image (two restarts) |
| `colony-admin password` | New password for the web interface |

**Update:** `git pull`, then `sudo ./install/install.sh`. Settings, password and logbook stay.

**Remove:** `sudo ./install/uninstall.sh`. Settings and logbook stay, with `--purge` they are deleted too.

## Security

- **Do not put the web interface on the open internet.** It has one password for everything, and whoever is in can kick, ban and spawn. Use a VPN or an SSH tunnel. If it has to be reachable from outside, put a reverse proxy with HTTPS and its own login in front, and set `COOKIE_SECURE=1`.
- The bridge has no encryption. Leave it on `127.0.0.1` or allow only the web machine.
- Anyone who may write into the profiles folder of the server can send commands to the script.
- Found a security problem? Please report it privately through "Security" on GitHub, not as a public issue.

## Data about players

The app stores names, player ids, times, positions, deaths and buildings of everyone who plays on your server. IP addresses are not stored. Movements are deleted after `TRACK_DAYS`, the logbook stays. If your server is public, tell your players, and check which rules apply to you (in the EU: GDPR).

## Known limits

- Version 1.0.0: teleport, heal, kick, ban and messages to a single player have not been tried with a real player yet in this version. Please report problems as an issue.
- Only what the DayZ server writes into its admin log appears in the logbook. Structures built before the installation have no builder name.
- Tents and containers without a builder are mostly loot of the game and hidden by default.
- A game update can break the script. The server then starts without it, and you need a new version of this project.
- DayZ servers on Linux sometimes crash at the very end of a shutdown, after everything is saved. This also happens without this project and does no harm, but it can leave a file `core.*` of several GB in the server folder. `LimitCORE=0` in the `[Service]` section of your DayZ unit prevents it.
- Other tools that replace `init.c` before the start must run before our step. The installer refuses missions whose `init.c` does not end in the usual `return new CustomMission();`.

## Development

The protocol between the parts is described in [docs/PROTOCOL.md](docs/PROTOCOL.md).

```bash
python3 -m unittest discover -s bridge
python3 -m unittest discover -s install
python3 -m unittest discover -s tools     # needs numpy and Pillow
cd web && npm ci && npm test
```

## License

[MIT](LICENSE). [Leaflet](https://leafletjs.com) (BSD 2-Clause) is included in `web/public/vendor/leaflet`.

This is an unofficial project. It is not affiliated with or endorsed by Bohemia Interactive. DayZ is a trademark of Bohemia Interactive a.s.
