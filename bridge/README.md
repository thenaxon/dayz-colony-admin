# Bridge

Python 3.10+, standard library only. Environment (see `docs/PROTOCOL.md`,
section 6): `BRIDGE_HOST`, `BRIDGE_PORT`, `BRIDGE_TOKEN_FILE`,
`PROFILES_DIR` (contains `colony/` and the ADM files), `MISSION_DIR`,
`MAP_DIR`, `HISTORY_DB`, `LOG_FILE`, `TIMEZONE`, `TRACK_DAYS`,
`MAX_PLAYERS`, `RCON_HOST`, `RCON_PORT`, `RCON_PASSWORD_FILE`.

`RCON_PASSWORD_FILE` is optional. If it is missing or empty, all non-RCon
features keep working and kick, ban and say report `rcon_unavailable`.

Example:

```sh
BRIDGE_HOST=127.0.0.1 \
BRIDGE_PORT=8799 \
BRIDGE_TOKEN_FILE=/path/to/bridge-token \
PROFILES_DIR=/path/to/profiles \
MISSION_DIR=/path/to/mission \
MAP_DIR=/path/to/map \
HISTORY_DB=/path/to/history.db \
LOG_FILE=/path/to/bridge.jsonl \
TIMEZONE=UTC \
TRACK_DAYS=30 \
MAX_PLAYERS=30 \
RCON_HOST=127.0.0.1 \
RCON_PORT=2310 \
RCON_PASSWORD_FILE=/path/to/rcon-password \
python3 bridge/bridge.py
```

Endpoints are described in `docs/PROTOCOL.md`. The history thread reads
`state.json` every 2 s and the ADM files every 5 s. Older history databases
are migrated with `PRAGMA user_version` in one transaction. Map files and
item lists come from `MAP_DIR` and `MISSION_DIR`.

Tests:

```sh
python3 -m unittest discover -s bridge
```
