# Protocol between the parts

    browser -> web (Node, login) -> bridge (Python, bearer token) -> files -> script/colony.c (inside the DayZ server)
                                                                  -> BattlEye RCon
                                                                  -> admin logs (*.ADM)

World coordinates are metres: `x` = east, `z` = north, `y` = height, origin bottom left. The size of the world is never assumed, it always comes from the server.

## 1. Messages: codes, not sentences

Script, bridge and web server never send translated text. Every result looks like this:

    {"ok": false, "code": "player_not_found", "params": {}, "message": "Player not found."}

`code` is `[a-z0-9_]+`, `params` a flat object of strings and numbers, `message` a plain English fallback for logs and unknown codes.
The browser translates `code` with its dictionaries (`web/public/i18n/en.json`, `de.json`) and falls back to `message`.

Script codes: `unreadable_command`, `unknown_command`, `uid_missing`, `player_not_found`, `player_dead`, `player_unconscious`, `player_in_vehicle`,
`outside_map`, `target_in_sea`, `teleported`, `invalid_item`, `item_not_allowed`, `invalid_count`, `unknown_mode`, `spawn_failed`,
`spawned_ground` {count,item}, `spawned_near` {count,item}, `spawned_inventory` {count,item}, `spawned_inventory_partly` {count,item,dropped},
`healed`, `text_missing`, `text_too_long`, `notified_all`, `notified`.

Bridge codes: `unauthorized`, `not_found`, `method_not_allowed`, `bad_request` {field}, `internal_error`, `write_failed`, `timeout`,
`rcon_unavailable`, `rcon_player_changed`, `kicked` {name}, `banned` {name,minutes}, `said`, `history_unavailable`, `no_map`.

Web codes: `login_required`, `bad_origin`, `too_many_attempts` {minutes}, `wrong_password`, `bridge_unreachable`, `bridge_timeout`, `bad_request` {field}.

## 2. Files between bridge and script, folder `$profile:colony/`

`state.json` (script, every 2 s, not atomic):

    {"seq": 12, "world": "chernarusplus", "worldSize": 15360.0, "hour": 14, "minute": 5,
     "players": [{"uid", "steam64", "name", "x", "y", "z", "dir", "health", "blood", "alive": 1, "unconscious": 0, "vehicle": 0}]}

`cmd/<id>.json` (bridge, atomic; the script deletes the file BEFORE it executes the command), id = `[0-9]{13}-[0-9a-f]{6}`:

    {"id", "type": "teleport|spawn|heal|notify", "uid", "x", "z", "item", "count", "mode": "near|inventory|ground", "text"}

`res/<id>.json` (script): `{"id", "ok": 1, "code": "spawned_near", "item": "Apple", "count": 2, "dropped": 0}`. The bridge turns this into the form of section 1.

`structures.json` (script, every 30 min): `{"seq", "complete": 1, "items": [{"type", "x", "y", "z", "parts"}]}`.

Control files, managed by `install/`: `attempt` (start with script tried), `started.txt` (script runs, written after 30 s), `disabled` (script stays out), `mapdump` (next start only dumps the map).

## 3. Map data

`script/mapdump.c` is used for one server start instead of `colony.c`. It writes to `$profile:mapdump/`:

- `meta.txt`: lines `world <name>`, `size <metres>`, `heightCell <metres>`, `heightCells <n>`, `surfaceCell <metres>`, `surfaceCells <n>`
- `height_<row>.txt`: integers in decimetres, cell centres, row = z; `surface_<row>.txt`: indices into `surfaces.txt` (`<index> <name>`)
- `places.txt`: `type|name|x|z`; `done.txt` at the very end

The surface cell is 5 m, larger on worlds where more than 4096 cells would be needed. The height cell is exactly three surface cells.

`tools/render_map.py` turns a dump into `MAP_DIR/<world>.webp`, `MAP_DIR/<world>.places.json` and `MAP_DIR/<world>.json`
(`{"world", "worldSize", "image": "<file>", "version": "<hash>"}`). The image is square, north up, and covers exactly `0..worldSize`.
Unknown surface names must get a sensible colour by keywords (`grass`, `forest`, `conifer`, `broadleaf`, `sand`, `snow`, `ice`, `rock`, `asphalt`, ...), so that every world works.

No game data is part of this repository. Map images, places and item lists are created on the server of the user.

## 4. Bridge HTTP, `Authorization: Bearer <token>`

- `GET /health` (no token): `{"ok": true}`
- `GET /state`: `{"online", "ageSeconds", "scriptActive", "world", "worldSize", "hour", "minute", "maxPlayers", "players": [...]}`; per player additionally `rconId` and `ping`.
  If `state.json` is older than 15 s: `scriptActive: false` and players only from RCon, without position. `world`/`worldSize` keep the last known value, also across a restart of the bridge.
- `GET /map`: `{"world", "worldSize", "hasImage", "version"}`; `GET /map/image`: webp; `GET /map/places`: `[{"name","type","x","z"}]`.
  Always for the current world. Without an image: `hasImage: false`, image 404 `no_map`, places `[]`.
- `GET /items`: `[{"name": "AKM", "category": "weapons"}]` from `db/types.xml` of the mission and all `types` files named in its `cfgeconomycore.xml`; cached, read again when one of the files changes.
- `POST /command`: a cmd without id; answer after 8 s at the latest, otherwise 504 `timeout` and the command file is removed.
- `POST /rcon/kick` `{rconId, name, reason}`, `POST /rcon/ban` `{rconId, name, minutes, reason}` (0 = permanent): checks right before the action that rconId still belongs to name, else 409 `rcon_player_changed`. `POST /rcon/say` `{text}`.
- `GET /log?limit=100`: `[{"ts": ISO, "action", "detail": {...}, "ok", "code", "params", "message"}]`, newest first. Entries of old versions may only have `message`.

### History (`HISTORY_DB`, SQLite)

If the history fails, everything else must keep working. IP addresses are never stored. Times are Unix seconds (UTC).
ADM times are local time of the server (`TIMEZONE`, empty = time zone of the system); the date comes from the header line, a step back of more than 12 h means the next day. `pos=<x, z, y>`: the third value is the height.

- `GET /history/players`: `[{"uid","name","names","firstSeen","lastSeen","sessions","playSeconds","deaths","online"}]`
- `GET /history/sessions?uid=`: `[{"start","end","seconds","open"}]`
- `GET /history/events?from=&to=&uid=&kinds=&limit=&before=`: `[{"id","ts","kind","code","params","uid","name","x","z","other_uid","other_name","count","text"}]`, `text` = English fallback without the player's name
- `GET /history/tracks?from=&to=&uid=`: `{"tracks": [{"uid","name","points": [[ts,x,z], null, ...]}]}`; `null` = gap (new session or more than 300 s)
- `GET /history/builds`: `{"scannedAt", "structures": [{"type","x","z","owner_uid","owner_name","builtAt","status": "present|gone|unknown","loot": false}]}`

Event `kind`: connect, disconnect, unconscious, conscious, death, kill, hit_player, hit_infected, hit_other, build, unbuild, other.
Event codes: `connected`, `disconnected`, `unconscious`, `conscious`, `died`, `drowned`, `bled_out`, `suicide`, `killed_by_player` {weapon,distance}, `hit_by_player`, `hit_by_infected` {count}, `hit_by` {source}, `hit_by_explosion`, `stunned`, `hurt`,
`placed` {object}, `built` {object,part}, `mounted` {object}, `dug_in` {object}, `raised` {object}, `dismantled` {object,part}, `destroyed` {object}, `folded` {object}, `packed` {object}, `unmounted` {object}, `dug_out` {object}, `lowered` {object}, `repaired` {object}, `teleported`, `unknown`.
`object` is a class name if it is known, otherwise the display name of the log. The browser translates class names; variants (`MediumTent_Orange`) use the name of the base type.

`loot: true`: a tent or container without build event and without fence, tower, flag pole, Hesco or stash within 40 m. The game spawns these itself, the browser hides them by default.

## 5. Web HTTP (browser)

- `GET /api/public` (no login): `{"serverName", "defaultLang": "auto|en|de", "version"}`
- `POST /api/login {password}`, `POST /api/logout`, `GET /api/session`
- with session: `GET /api/state`, `/api/map`, `/api/map/image`, `/api/map/places`, `/api/items`, `/api/log`, `/api/history/...`, `POST /api/command|kick|ban|say`. Forwarded to the bridge after a check of the parameters.

## 6. Settings

`/etc/dayz-colony-admin/config.env`, simple `KEY=value` lines (systemd `EnvironmentFile`), documented in `install/config.env.example`. Contains no secrets.

Bridge: `BRIDGE_HOST`, `BRIDGE_PORT`, `BRIDGE_TOKEN_FILE`, `PROFILES_DIR` (contains `colony/` and the ADM files), `MISSION_DIR`, `MAP_DIR`, `HISTORY_DB`, `LOG_FILE`, `TIMEZONE`, `TRACK_DAYS`, `MAX_PLAYERS`, `RCON_HOST`, `RCON_PORT`, `RCON_PASSWORD_FILE` (empty or missing = kick, ban and messages report `rcon_unavailable`).
Web: `WEB_HOST`, `WEB_PORT`, `BRIDGE_URL`, `SERVER_NAME`, `DEFAULT_LANG`, `COOKIE_SECURE`.
Installation: `DAYZ_SERVICE`, `DAYZ_USER`, `SERVER_DIR`, `SERVER_CFG`, `START_WAIT_SECONDS`.

Secrets of the web interface (`BRIDGE_TOKEN`, `ADMIN_PASSWORD_HASH`, `SESSION_SECRET`) are in `/etc/dayz-colony-admin/web-secrets.env`, with Docker in `web/.env`.
