#!/usr/bin/env python3
"""HTTP bridge for dayz-admin: state.json, command files and BattlEye RCon."""

from __future__ import annotations

import hmac
import json
import math
import os
import re
import secrets
import select
import socket
import sqlite3
import struct
import sys
import threading
import time
import zlib
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_BRIDGE_DIR = str(Path(__file__).resolve().parent)
if _BRIDGE_DIR not in sys.path:
    sys.path.insert(0, _BRIDGE_DIR)

import history as history_mod
import items as items_mod

MAX_BODY = 64 * 1024
STATE_MAX_AGE = 15.0
DEFAULT_COMMAND_TIMEOUT = 8.0
DEFAULT_RCON_CACHE_TTL = 15.0
DEFAULT_RCON_TIMEOUT = 0.5
DEFAULT_RCON_RETRIES = 2

CLASS_RE = re.compile(r"^[A-Za-z0-9_]{1,80}$")
ID_RE = re.compile(r"^[A-Za-z0-9_=-]{1,64}$")
COMMAND_ID_RE = re.compile(r"^[0-9]{13}-[0-9a-f]{6}$")
WORLD_RE = re.compile(r"^[a-z0-9_]{1,64}$")
CODE_RE = re.compile(r"^[a-z0-9_]+$")

DEFAULT_MESSAGES = {
    "unauthorized": "Unauthorized.",
    "not_found": "Not found.",
    "method_not_allowed": "Method not allowed.",
    "bad_request": "Bad request.",
    "internal_error": "Internal server error.",
    "write_failed": "Could not write file.",
    "timeout": "Timed out.",
    "rcon_unavailable": "RCon is unavailable.",
    "rcon_player_changed": "The player assignment is no longer current.",
    "history_unavailable": "History is unavailable.",
    "no_map": "No map available.",
}

SCRIPT_MESSAGES = {
    "unreadable_command": "The command could not be read.",
    "unknown_command": "Unknown command type.",
    "uid_missing": "Player ID is missing.",
    "player_not_found": "Player not found.",
    "player_dead": "Player is dead.",
    "player_unconscious": "Player is unconscious.",
    "player_in_vehicle": "Player is in a vehicle.",
    "outside_map": "Target is outside the map.",
    "target_in_sea": "Target is in the sea.",
    "teleported": "Player teleported.",
    "invalid_item": "Invalid item class name.",
    "item_not_allowed": "Item class is not allowed.",
    "invalid_count": "Count must be between 1 and 20.",
    "unknown_mode": "Unknown spawn mode.",
    "spawn_failed": "Item could not be spawned.",
    "spawned_ground": "{count} x {item} spawned on the ground.",
    "spawned_near": "{count} x {item} spawned near the player.",
    "spawned_inventory": "{count} x {item} placed in inventory.",
    "spawned_inventory_partly": "{count} x {item} spawned ({dropped} on the ground).",
    "healed": "Player healed.",
    "text_missing": "Text is missing.",
    "text_too_long": "Text is too long.",
    "notified_all": "Message sent to all players.",
    "notified": "Message sent.",
}

class HttpError(Exception):
    def __init__(self, status: int, code: str, params=None, message=None):
        self.status = status
        self.code = code
        self.params = params if isinstance(params, dict) else {}
        if message is None:
            message = DEFAULT_MESSAGES.get(code, code.replace("_", " "))
        self.message = message
        super().__init__(message)


class ValidationError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_id(value, field: str = "uid") -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValidationError(field, f"{field} is invalid.")
    return value


def _validate_class_name(value) -> str:
    if not isinstance(value, str) or not CLASS_RE.fullmatch(value):
        raise ValidationError("item", "item is invalid.")
    return value


def _validate_coord(value, field: str, world_size=None) -> float:
    if not _is_number(value):
        raise ValidationError(field, f"{field} must be a number.")
    value = float(value)
    if value < 0.0:
        raise ValidationError(field, f"{field} must not be negative.")
    if world_size is not None and value > world_size:
        raise ValidationError(field, f"{field} is outside the map.")
    return value


def _validate_text(value, field: str, max_len: int = 500) -> str:
    if not isinstance(value, str):
        raise ValidationError(field, f"{field} must be text.")
    if value.strip() == "":
        raise ValidationError(field, f"{field} must not be empty.")
    if len(value) > max_len:
        raise ValidationError(field, f"{field} is too long.")
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValidationError(field, f"{field} contains invalid characters.")
    return value


def _validate_name(value) -> str:
    if not isinstance(value, str):
        raise ValidationError("name", "name must be text.")
    if value.strip() == "":
        raise ValidationError("name", "name must not be empty.")
    if len(value) > 128:
        raise ValidationError("name", "name is too long.")
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValidationError("name", "name contains invalid characters.")
    return value


def validate_command(data, world_size=None) -> dict:
    if not isinstance(data, dict):
        raise ValidationError("body", "JSON object expected.")
    if "id" in data:
        raise ValidationError("id", "id must not be sent.")

    cmd_type = data.get("type")
    if not isinstance(cmd_type, str) or not cmd_type:
        raise ValidationError("type", "type is missing.")

    cmd = {
        "id": "",
        "type": cmd_type,
        "uid": "",
        "x": 0.0,
        "z": 0.0,
        "item": "",
        "count": 0,
        "mode": "",
        "text": "",
    }

    if cmd_type == "teleport":
        cmd["uid"] = _validate_id(data.get("uid"))
        cmd["x"] = _validate_coord(data.get("x"), "x", world_size)
        cmd["z"] = _validate_coord(data.get("z"), "z", world_size)
        return cmd

    if cmd_type == "spawn":
        cmd["item"] = _validate_class_name(data.get("item"))
        count = data.get("count")
        if not _is_int(count) or count < 1 or count > 20:
            raise ValidationError("count", "count must be between 1 and 20.")
        cmd["count"] = count
        mode = data.get("mode")
        if mode not in ("near", "inventory", "ground"):
            raise ValidationError("mode", "mode is invalid.")
        cmd["mode"] = mode
        if mode == "ground":
            cmd["x"] = _validate_coord(data.get("x"), "x", world_size)
            cmd["z"] = _validate_coord(data.get("z"), "z", world_size)
        else:
            cmd["uid"] = _validate_id(data.get("uid"))
        return cmd

    if cmd_type == "heal":
        cmd["uid"] = _validate_id(data.get("uid"))
        return cmd

    if cmd_type == "notify":
        uid = data.get("uid", "")
        if not isinstance(uid, str):
            raise ValidationError("uid", "uid must be text.")
        if uid != "":
            _validate_id(uid)
        cmd["uid"] = uid
        cmd["text"] = _validate_text(data.get("text"), "text")
        return cmd

    raise ValidationError("type", "Unknown command type.")


def _validate_reason(value) -> str:
    if value is None:
        return "Admin"
    if not isinstance(value, str):
        raise ValidationError("reason", "reason must be text.")
    if value.strip() == "":
        return "Admin"
    if len(value) > 500:
        raise ValidationError("reason", "reason is too long.")
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValidationError("reason", "reason contains invalid characters.")
    return value


def validate_kick(data) -> tuple[int, str, str]:
    if not isinstance(data, dict):
        raise ValidationError("body", "JSON object expected.")
    rcon_id = data.get("rconId")
    if not _is_int(rcon_id) or rcon_id < 0 or rcon_id > 1000000000:
        raise ValidationError("rconId", "rconId is invalid.")
    name = _validate_name(data.get("name"))
    reason = _validate_reason(data.get("reason"))
    return rcon_id, name, reason


def validate_ban(data) -> tuple[int, str, int, str]:
    if not isinstance(data, dict):
        raise ValidationError("body", "JSON object expected.")
    rcon_id = data.get("rconId")
    if not _is_int(rcon_id) or rcon_id < 0 or rcon_id > 1000000000:
        raise ValidationError("rconId", "rconId is invalid.")
    name = _validate_name(data.get("name"))
    minutes = data.get("minutes")
    if not _is_int(minutes) or minutes < 0 or minutes > 5256000:
        raise ValidationError("minutes", "minutes is invalid.")
    reason = _validate_reason(data.get("reason"))
    return rcon_id, name, minutes, reason


def validate_say(data) -> str:
    if not isinstance(data, dict):
        raise ValidationError("body", "JSON object expected.")
    return _validate_text(data.get("text"), "text")


def script_message(code: str, params=None) -> str:
    params = params if isinstance(params, dict) else {}
    template = SCRIPT_MESSAGES.get(code)
    if template is None:
        return code.replace("_", " ")
    defaults = {"count": 0, "item": "", "dropped": 0}
    values = dict(defaults)
    values.update(params)
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def _flat_params(value) -> dict:
    if not isinstance(value, dict):
        return {}
    result = {}
    for key, val in value.items():
        if not isinstance(key, str):
            continue
        if isinstance(val, str):
            result[key] = val
        elif (
            isinstance(val, (int, float))
            and not isinstance(val, bool)
            and math.isfinite(val)
        ):
            result[key] = val
    return result


def normalize_script_result(data):
    ok_value = data.get("ok")
    if isinstance(ok_value, bool):
        ok = ok_value
    elif isinstance(ok_value, int):
        ok = ok_value != 0
    else:
        ok = False
    raw_message = data.get("message")
    if not isinstance(raw_message, str):
        raw_message = ""
    raw_code = data.get("code")
    if isinstance(raw_code, str) and CODE_RE.fullmatch(raw_code):
        code = raw_code
        params = _flat_params(data.get("params"))
        item = data.get("item")
        count = data.get("count")
        dropped = data.get("dropped")
        if code.startswith("spawned_"):
            if isinstance(item, str) and item and "item" not in params:
                params["item"] = item
            if _is_int(count) and "count" not in params:
                params["count"] = count
            if code == "spawned_inventory_partly":
                if _is_int(dropped) and "dropped" not in params:
                    params["dropped"] = dropped
        message = script_message(code, params)
        return {
            "ok": bool(ok),
            "code": code,
            "params": params,
            "message": message,
        }
    return {
        "ok": bool(ok),
        "code": "",
        "params": {},
        "message": raw_message,
    }


# --- BattlEye RCon ---------------------------------------------------------

def be_encode(payload: bytes) -> bytes:
    # BattlEye includes the 0xFF byte in the checksum
    body = b"\xFF" + payload
    return b"BE" + struct.pack("<I", zlib.crc32(body)) + body


def be_decode(data: bytes):
    if len(data) < 7:
        return None
    if data[0:2] != b"BE" or data[6] != 0xFF:
        return None
    expected = struct.unpack("<I", data[2:6])[0]
    payload = data[7:]
    if zlib.crc32(data[6:]) != expected:
        return None
    return payload


RCON_PLAYER_RE = re.compile(
    r"^\s*(\d+)\s+\S+:\d+\s+(-?\d+)\s+(\S+)\s+(.+?)\s*$"
)
RCON_GUID_RE = re.compile(r"^(?:[0-9a-fA-F]{32}\((?:OK|\?)\)|-)$")


def parse_rcon_players(text: str) -> list[dict]:
    players: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = RCON_PLAYER_RE.match(line)
        if not match:
            continue
        guid = match.group(3)
        if not RCON_GUID_RE.fullmatch(guid):
            continue
        rcon_id = int(match.group(1))
        ping = int(match.group(2))
        name = match.group(4).strip()
        if name.endswith(" (Lobby)"):
            name = name[: -len(" (Lobby)")].strip()
        if not name:
            continue
        players.append({"rconId": rcon_id, "name": name, "ping": ping})
    return players


class RconError(Exception):
    pass


class RconClient:
    def __init__(
        self,
        host: str,
        port: int,
        password: str,
        timeout: float = DEFAULT_RCON_TIMEOUT,
        retries: int = DEFAULT_RCON_RETRIES,
        cache_ttl: float = DEFAULT_RCON_CACHE_TTL,
    ):
        self.host = host
        self.port = int(port)
        self.password = password
        self.timeout = float(timeout)
        self.retries = max(1, int(retries))
        self.cache_ttl = float(cache_ttl)
        self.command_timeout = self.timeout * (self.retries + 1)
        self.lock = threading.Lock()
        self._players_cache = None
        self._players_cache_at = 0.0
        self._players_failed_at = None

    @staticmethod
    def _ack_server_message(sock: socket.socket, payload: bytes, addr) -> None:
        if len(payload) >= 2:
            sock.sendto(be_encode(b"\x02" + payload[1:2]), addr)

    def _login(self, sock: socket.socket) -> None:
        addr = (self.host, self.port)
        packet = be_encode(b"\x00" + self.password.encode("utf-8"))
        deadline = time.monotonic() + self.timeout * (self.retries + 1)
        next_send = 0.0

        while time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_send:
                sock.sendto(packet, addr)
                next_send = now + self.timeout

            wait = min(0.2, max(0.0, min(next_send, deadline) - time.monotonic()))
            if wait <= 0:
                continue
            ready, _, _ = select.select([sock], [], [], wait)
            if not ready:
                continue
            try:
                data, from_addr = sock.recvfrom(65535)
            except OSError:
                continue
            payload = be_decode(data)
            if not payload:
                continue
            ptype = payload[0]
            if ptype == 0x02:
                self._ack_server_message(sock, payload, from_addr)
                continue
            if ptype == 0x00:
                if len(payload) >= 2 and payload[1] == 1:
                    return
                raise RconError("RCon login failed.")

        raise RconError("No response from the RCon server.")

    def _open_and_login(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._login(sock)
        except Exception:
            sock.close()
            raise
        return sock

    def _command_on_sock(self, sock: socket.socket, seq: int, command: str) -> str:
        addr = (self.host, self.port)
        seq_byte = seq & 0xFF
        packet = be_encode(b"\x01" + bytes([seq_byte]) + command.encode("utf-8"))
        deadline = time.monotonic() + self.command_timeout
        next_send = 0.0
        parts: dict[int, bytes] = {}
        total = None

        while time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_send:
                sock.sendto(packet, addr)
                next_send = now + self.timeout

            wait = min(0.2, max(0.0, min(next_send, deadline) - time.monotonic()))
            if wait <= 0:
                continue
            ready, _, _ = select.select([sock], [], [], wait)
            if not ready:
                continue
            try:
                data, from_addr = sock.recvfrom(65535)
            except OSError:
                continue
            payload = be_decode(data)
            if not payload:
                continue

            ptype = payload[0]
            if ptype == 0x02:
                self._ack_server_message(sock, payload, from_addr)
                continue
            if ptype != 0x01:
                continue
            if len(payload) < 2 or payload[1] != seq_byte:
                continue

            if len(payload) >= 5 and payload[2] == 0x00:
                count = payload[3]
                index = payload[4]
                if count < 1 or index >= count:
                    continue
                if total is None or total != count:
                    total = count
                    parts = {}
                parts[index] = payload[5:]
                if len(parts) == total and all(i in parts for i in range(total)):
                    chunks = [parts[i] for i in range(total)]
                    return b"".join(chunks).decode("utf-8", errors="replace")
            else:
                return payload[2:].decode("utf-8", errors="replace")

        raise RconError("Timed out waiting for the RCon response.")

    def get_players(self, force: bool = False, nonblocking: bool = False) -> list[dict]:
        if nonblocking:
            if not self.lock.acquire(blocking=False):
                if self._players_cache is not None:
                    return [dict(p) for p in self._players_cache]
                raise RconError("RCon is busy.")
        else:
            self.lock.acquire()
        try:
            now = time.monotonic()
            if (
                not force
                and self._players_cache is not None
                and (now - self._players_cache_at) < self.cache_ttl
            ):
                return [dict(p) for p in self._players_cache]

            if (
                not force
                and self._players_failed_at is not None
                and (now - self._players_failed_at) < self.cache_ttl
            ):
                raise RconError("RCon is not reachable.")

            try:
                sock = self._open_and_login()
                try:
                    text = self._command_on_sock(sock, 0, "players")
                finally:
                    sock.close()
                players = parse_rcon_players(text)
            except (RconError, OSError):
                self._players_failed_at = time.monotonic()
                raise

            self._players_cache = players
            self._players_cache_at = time.monotonic()
            self._players_failed_at = None
            return [dict(p) for p in players]
        finally:
            self.lock.release()

    def _moderate_if_match(self, rcon_id: int, name: str, command: str):
        with self.lock:
            sock = self._open_and_login()
            try:
                text = self._command_on_sock(sock, 0, "players")
                players = parse_rcon_players(text)
                self._players_cache = players
                self._players_cache_at = time.monotonic()
                self._players_failed_at = None

                match = None
                for player in players:
                    if player["rconId"] == rcon_id:
                        match = player
                        break
                if match is None or match["name"] != name:
                    return False, "The player assignment is no longer current."

                self._command_on_sock(sock, 1, command)
                self._players_cache = None
                self._players_cache_at = 0.0
                self._players_failed_at = None
                return True, ""
            finally:
                sock.close()

    def kick_if_match(self, rcon_id: int, name: str, reason: str):
        return self._moderate_if_match(rcon_id, name, f"kick {rcon_id} {reason}")

    def ban_if_match(self, rcon_id: int, name: str, minutes: int, reason: str):
        return self._moderate_if_match(
            rcon_id, name, f"ban {rcon_id} {minutes} {reason}"
        )

    def say(self, text: str):
        with self.lock:
            sock = self._open_and_login()
            try:
                return self._command_on_sock(sock, 0, f"say -1 {text}")
            finally:
                sock.close()


# --- State -----------------------------------------------------------------

def validate_state(data) -> bool:
    if not isinstance(data, dict):
        return False
    players = data.get("players")
    if not isinstance(players, list):
        return False
    for player in players:
        if not isinstance(player, dict):
            return False
        if not isinstance(player.get("uid"), str):
            return False
        if not isinstance(player.get("name"), str):
            return False
    return True


class StateCache:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.last_state = None
        self.last_mtime = None

    def get(self):
        with self.lock:
            for attempt in range(2):
                try:
                    st = self.path.stat()
                    raw = self.path.read_bytes()
                except OSError:
                    break

                try:
                    data = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    data = None

                if data is not None and validate_state(data):
                    self.last_state = data
                    self.last_mtime = st.st_mtime
                    return data, st.st_mtime

                if attempt == 0:
                    time.sleep(0.05)

            return self.last_state, self.last_mtime


def _script_player_output(player: dict, rcon_id, ping) -> dict:
    return {
        "uid": player.get("uid", ""),
        "steam64": player.get("steam64", ""),
        "name": player.get("name", ""),
        "x": player.get("x", 0.0),
        "y": player.get("y", 0.0),
        "z": player.get("z", 0.0),
        "dir": player.get("dir", 0.0),
        "health": player.get("health", 0.0),
        "blood": player.get("blood", 0.0),
        "alive": player.get("alive", 0),
        "unconscious": player.get("unconscious", 0),
        "vehicle": player.get("vehicle", 0),
        "rconId": rcon_id,
        "ping": ping,
    }


def build_state_response(app) -> dict:
    state, mtime = app.state_cache.get()
    now = time.time()
    if state is not None and mtime is not None:
        age = max(0.0, now - mtime)
        script_active = age <= STATE_MAX_AGE
    else:
        age = None
        script_active = False

    if state is not None:
        app.update_world_from_state(state)
    world, world_size = app.world_values()

    rcon_players = []
    rcon_ok = False
    if app.rcon is not None:
        try:
            rcon_players = app.rcon.get_players(nonblocking=True)
            rcon_ok = True
        except (RconError, OSError):
            rcon_players = []
            rcon_ok = False

    online = script_active or rcon_ok

    response = {
        "online": online,
        "ageSeconds": round(age, 3) if age is not None else None,
        "scriptActive": script_active,
        "world": world,
        "worldSize": world_size,
        "hour": state.get("hour") if state is not None else None,
        "minute": state.get("minute") if state is not None else None,
        "maxPlayers": app.max_players,
        "players": [],
    }

    if script_active:
        script_players = state.get("players", [])
        script_name_counts = Counter(p.get("name", "") for p in script_players)
        rcon_name_counts = Counter(p["name"] for p in rcon_players)
        rcon_by_name: dict[str, list[dict]] = {}
        for rp in rcon_players:
            rcon_by_name.setdefault(rp["name"], []).append(rp)

        for player in script_players:
            name = player.get("name", "")
            rcon_id = None
            ping = None
            if (
                name != ""
                and script_name_counts[name] == 1
                and rcon_name_counts.get(name, 0) == 1
            ):
                rp = rcon_by_name[name][0]
                rcon_id = rp["rconId"]
                ping = rp["ping"]
            response["players"].append(_script_player_output(player, rcon_id, ping))
    else:
        response["players"] = [
            {"rconId": rp["rconId"], "name": rp["name"], "ping": rp["ping"]}
            for rp in rcon_players
        ]

    return response


# --- Map, files and protocol ------------------------------------------------

def _map_paths(map_dir, world):
    if map_dir is None or not isinstance(world, str):
        return None, None, None
    if not WORLD_RE.fullmatch(world):
        return None, None, None
    base = Path(map_dir)
    return (
        base / f"{world}.json",
        base / f"{world}.webp",
        base / f"{world}.places.json",
    )


def _read_map_meta(path):
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def map_state(app):
    world, world_size = app.get_world()
    meta_path, image_path, places_path = _map_paths(app.map_dir, world)
    meta = _read_map_meta(meta_path)
    has_image = image_path is not None and image_path.is_file()
    version = None
    if has_image and meta is not None:
        raw_version = meta.get("version")
        if isinstance(raw_version, str) and raw_version:
            version = raw_version
    if has_image and meta is not None and world_size is None:
        meta_size = meta.get("worldSize")
        if _is_number(meta_size) and meta_size > 0:
            world_size = float(meta_size)
    return {
        "world": world,
        "worldSize": world_size,
        "hasImage": bool(has_image),
        "version": version,
    }, meta, image_path, places_path


def write_command_file(app, cmd: dict) -> tuple[str, Path]:
    data_body = dict(cmd)
    with app.cmd_lock:
        while True:
            ts = int(time.time() * 1000)
            cid = f"{ts:013d}-{secrets.token_hex(3)}"
            if not COMMAND_ID_RE.fullmatch(cid):
                continue
            target = app.cmd_dir / f"{cid}.json"
            if not target.exists():
                break

        data_body["id"] = cid
        ordered = {
            "id": cid,
            "type": data_body.get("type", ""),
            "uid": data_body.get("uid", ""),
            "x": data_body.get("x", 0.0),
            "z": data_body.get("z", 0.0),
            "item": data_body.get("item", ""),
            "count": data_body.get("count", 0),
            "mode": data_body.get("mode", ""),
            "text": data_body.get("text", ""),
        }
        payload = json.dumps(ordered, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        tmp = app.cmd_dir / f".{cid}.tmp"
        with open(tmp, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    return cid, target


def wait_for_result(res_path: Path, cid: str, timeout: float):
    deadline = time.monotonic() + timeout
    while True:
        if res_path.exists():
            try:
                raw = res_path.read_text(encoding="utf-8")
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("id") == cid:
                    try:
                        res_path.unlink()
                    except OSError:
                        pass
                    return normalize_script_result(data)
            except (OSError, ValueError, json.JSONDecodeError):
                pass

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(0.05, remaining))


def log_action(app, action: str, detail: dict, ok: bool, code: str, params, message: str) -> None:
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "action": action,
        "detail": detail,
        "ok": bool(ok),
        "code": code,
        "params": _flat_params(params),
        "message": message,
    }
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with app.log_lock:
        try:
            app.log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(app.log_file, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


def read_log(app, limit: int) -> list[dict]:
    with app.log_lock:
        try:
            lines = app.log_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
    entries = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            entries.append(
                {
                    "ts": entry.get("ts"),
                    "action": entry.get("action", ""),
                    "detail": entry.get("detail") if isinstance(entry.get("detail"), dict) else {},
                    "ok": bool(entry.get("ok", False)),
                    "code": entry.get("code") if isinstance(entry.get("code"), str) else "",
                    "params": entry.get("params") if isinstance(entry.get("params"), dict) else {},
                    "message": entry.get("message") if isinstance(entry.get("message"), str) else "",
                }
            )
        if len(entries) >= limit:
            break
    return entries


# --- App and HTTP ----------------------------------------------------------

class BridgeApp:
    def __init__(
        self,
        env=None,
        *,
        command_timeout: float = DEFAULT_COMMAND_TIMEOUT,
        rcon_timeout: float = DEFAULT_RCON_TIMEOUT,
        rcon_cache_ttl: float = DEFAULT_RCON_CACHE_TTL,
        rcon_retries: int = DEFAULT_RCON_RETRIES,
    ):
        env = os.environ if env is None else env

        self.host = env.get("BRIDGE_HOST", "127.0.0.1")
        self.port = int(env.get("BRIDGE_PORT", "8799"))

        token_path = Path(env["BRIDGE_TOKEN_FILE"])
        self.token = token_path.read_text(encoding="utf-8").rstrip("\r\n")
        if not self.token:
            raise ValueError("BRIDGE_TOKEN_FILE is empty.")

        self.profiles_dir = Path(env["PROFILES_DIR"])
        self.colony_dir = self.profiles_dir / "colony"
        self.cmd_dir = self.colony_dir / "cmd"
        self.res_dir = self.colony_dir / "res"
        self.state_path = self.colony_dir / "state.json"
        self.world_file = self.colony_dir / "world.json"
        self.cmd_dir.mkdir(parents=True, exist_ok=True)
        self.res_dir.mkdir(parents=True, exist_ok=True)
        self._clear_dir(self.cmd_dir)
        self._clear_dir(self.res_dir)

        self.log_file = Path(env["LOG_FILE"])
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.log_lock = threading.Lock()
        self.cmd_lock = threading.Lock()

        map_dir = env.get("MAP_DIR", "")
        self.map_dir = Path(map_dir) if isinstance(map_dir, str) and map_dir.strip() else None
        mission_dir = env.get("MISSION_DIR", "")
        self.items_cache = items_mod.ItemsCache(
            mission_dir if isinstance(mission_dir, str) and mission_dir.strip() else None
        )

        rcon_password = ""
        rcon_password_file = env.get("RCON_PASSWORD_FILE", "")
        if isinstance(rcon_password_file, str) and rcon_password_file.strip():
            try:
                rcon_password = (
                    Path(rcon_password_file.strip())
                    .read_text(encoding="utf-8")
                    .rstrip("\r\n")
                )
            except OSError:
                rcon_password = ""
        if rcon_password:
            self.rcon = RconClient(
                env.get("RCON_HOST", "127.0.0.1"),
                int(env.get("RCON_PORT", "2310")),
                rcon_password,
                timeout=rcon_timeout,
                retries=rcon_retries,
                cache_ttl=rcon_cache_ttl,
            )
        else:
            self.rcon = None

        self.max_players = int(env.get("MAX_PLAYERS", "30"))
        self.command_timeout = float(
            env.get("BRIDGE_COMMAND_TIMEOUT", command_timeout)
        )
        self.state_cache = StateCache(self.state_path)

        self._world_lock = threading.Lock()
        self._known_world = None
        self._known_world_size = None
        self._load_world()

        self.history = None
        self.history_enabled = False
        self.history_reporter = history_mod.Reporter()
        self._history_lock = threading.Lock()
        self._history_stop = threading.Event()
        self._history_thread = None
        history_db = env.get("HISTORY_DB", "")
        if isinstance(history_db, str) and history_db.strip():
            self.history_enabled = True
            track_days = env.get("TRACK_DAYS", "30")
            timezone = env.get("TIMEZONE", "")
            db_path = history_db.strip()
            if self._needs_background_migration(db_path):
                self._history_thread = threading.Thread(
                    target=self._init_history,
                    args=(db_path, timezone, track_days),
                    name="history-init",
                    daemon=True,
                )
                self._history_thread.start()
            else:
                self._init_history(db_path, timezone, track_days)

    @staticmethod
    def _needs_background_migration(db_path: str) -> bool:
        path = Path(db_path)
        try:
            if not path.is_file():
                return False
        except OSError:
            return False
        try:
            conn = sqlite3.connect(
                path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0
            )
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                has_events = None
                if version < history_mod.SCHEMA_VERSION:
                    has_events = conn.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='table' AND name='events'"
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return False
        return version < history_mod.SCHEMA_VERSION and has_events is not None

    def _load_world(self):
        try:
            data = json.loads(self.world_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        world = data.get("world")
        if isinstance(world, str) and world.strip():
            self._known_world = world.strip()
        size = data.get("worldSize")
        if _is_number(size) and size > 0:
            self._known_world_size = float(size)

    def _save_world(self):
        payload = {
            "world": self._known_world,
            "worldSize": self._known_world_size,
        }
        tmp = self.world_file.with_name(f".{self.world_file.name}.tmp")
        try:
            self.world_file.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as fh:
                fh.write(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
                        "utf-8"
                    )
                )
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.world_file)
        except OSError:
            pass

    def remember_world(self, world=None, world_size=None):
        valid_world = (
            world.strip()
            if isinstance(world, str) and world.strip()
            else None
        )
        valid_size = (
            float(world_size)
            if _is_number(world_size) and world_size > 0
            else None
        )
        with self._world_lock:
            changed = False
            if valid_world is not None and valid_world != self._known_world:
                self._known_world = valid_world
                self._known_world_size = valid_size
                changed = True
            if valid_size is not None and valid_size != self._known_world_size:
                self._known_world_size = valid_size
                changed = True
            if changed:
                self._save_world()

    def update_world_from_state(self, state):
        if not isinstance(state, dict):
            return
        world = state.get("world")
        size = state.get("worldSize")
        self.remember_world(world, size)

    def world_values(self):
        with self._world_lock:
            return self._known_world, self._known_world_size

    def get_world(self):
        state, _mtime = self.state_cache.get()
        if state is not None:
            self.update_world_from_state(state)
        return self.world_values()

    def _init_history(self, db_path, timezone, track_days_raw):
        try:
            track_days = float(track_days_raw)
            if not math.isfinite(track_days) or track_days < 0:
                raise ValueError("TRACK_DAYS is invalid.")
            hist = history_mod.History(
                db_path,
                self.colony_dir,
                adm_dir=self.profiles_dir,
                track_days=track_days,
                reporter=self.history_reporter,
                timezone=timezone,
            )
        except Exception as exc:
            self.history_reporter.report(f"unavailable: {exc}")
            return
        with self._history_lock:
            if self._history_stop.is_set():
                hist.stop()
                return
            self.history = hist
            hist.start()

    def stop_history(self):
        self._history_stop.set()
        thread = self._history_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
        with self._history_lock:
            hist = self.history
        if hist is not None:
            hist.stop()

    @staticmethod
    def _clear_dir(directory: Path) -> None:
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_file() or entry.is_symlink():
                    entry.unlink()
            except OSError:
                pass


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    timeout = 10

    def log_message(self, format, *args):
        pass

    @property
    def app(self) -> BridgeApp:
        return self.server.app

    def _json(self, status: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        self._bytes(status, body, "application/json; charset=utf-8")

    def _bytes(self, status: int, body: bytes, content_type: str, headers=None) -> None:
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            try:
                self.wfile.write(body)
            except OSError:
                pass

    def _error(self, status: int, code: str, params=None, message=None) -> None:
        if message is None:
            message = DEFAULT_MESSAGES.get(code, code.replace("_", " "))
        self._json(
            status,
            {
                "ok": False,
                "code": code,
                "params": _flat_params(params),
                "message": message,
            },
        )

    def _require_auth(self) -> bool:
        auth = self.headers.get("Authorization")
        if not auth or not auth.startswith("Bearer "):
            self._error(401, "unauthorized")
            return False
        supplied = auth[7:]
        if not hmac.compare_digest(
            supplied.encode("utf-8"), self.app.token.encode("utf-8")
        ):
            self._error(401, "unauthorized")
            return False
        return True

    def _read_json(self) -> dict:
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            raise HttpError(
                411,
                "bad_request",
                {"field": "Content-Length"},
                "Content-Length is missing.",
            )
        try:
            length = int(length_header)
        except ValueError:
            raise HttpError(
                400,
                "bad_request",
                {"field": "Content-Length"},
                "Content-Length is invalid.",
            )
        if length < 0:
            raise HttpError(
                400,
                "bad_request",
                {"field": "Content-Length"},
                "Content-Length is invalid.",
            )
        if length > MAX_BODY:
            self.close_connection = True
            raise HttpError(
                413,
                "bad_request",
                {"field": "body"},
                "Request is too large.",
            )

        raw = self.rfile.read(length)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise HttpError(
                400,
                "bad_request",
                {"field": "body"},
                "Invalid encoding.",
            )
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise HttpError(
                400,
                "bad_request",
                {"field": "body"},
                "Invalid JSON.",
            )
        if not isinstance(data, dict):
            raise HttpError(
                400,
                "bad_request",
                {"field": "body"},
                "JSON object expected.",
            )
        return data

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/health":
                self._json(200, {"ok": True})
                return

            if not self._require_auth():
                return

            if path == "/state":
                self._json(200, build_state_response(self.app))
                return

            if path == "/map":
                info, _meta, _image, _places = map_state(self.app)
                self._json(200, info)
                return

            if path == "/map/image":
                self._handle_map_image()
                return

            if path == "/map/places":
                self._handle_map_places()
                return

            if path == "/items":
                self._json(200, self.app.items_cache.get())
                return

            if path.startswith("/history/"):
                self._handle_history(path, parsed.query)
                return

            if path == "/log":
                query = parse_qs(parsed.query)
                limit_values = query.get("limit", ["100"])
                try:
                    limit = int(limit_values[0])
                except (ValueError, IndexError):
                    raise HttpError(
                        400, "bad_request", {"field": "limit"}, "limit is invalid."
                    )
                if limit < 1 or limit > 1000:
                    raise HttpError(
                        400, "bad_request", {"field": "limit"}, "limit is invalid."
                    )
                self._json(200, read_log(self.app, limit))
                return

            if path in ("/command", "/rcon/kick", "/rcon/ban", "/rcon/say"):
                raise HttpError(405, "method_not_allowed")

            raise HttpError(404, "not_found")
        except HttpError as exc:
            self._error(exc.status, exc.code, exc.params, exc.message)
        except Exception:
            self._error(500, "internal_error")

    def do_POST(self) -> None:
        try:
            path = urlparse(self.path).path

            if path == "/health":
                self._error(405, "method_not_allowed")
                return

            if not self._require_auth():
                return

            if path == "/command":
                self._handle_command()
                return
            if path == "/rcon/kick":
                self._handle_kick()
                return
            if path == "/rcon/ban":
                self._handle_ban()
                return
            if path == "/rcon/say":
                self._handle_say()
                return
            if path in (
                "/state",
                "/map",
                "/map/image",
                "/map/places",
                "/items",
                "/log",
            ) or path.startswith("/history/"):
                raise HttpError(405, "method_not_allowed")

            raise HttpError(404, "not_found")
        except HttpError as exc:
            self._error(exc.status, exc.code, exc.params, exc.message)
        except Exception:
            self._error(500, "internal_error")

    def _handle_map_image(self) -> None:
        info, _meta, image_path, _places = map_state(self.app)
        if not info["hasImage"] or image_path is None:
            raise HttpError(404, "no_map")
        try:
            body = image_path.read_bytes()
        except OSError:
            raise HttpError(404, "no_map")
        headers = {}
        version = info.get("version")
        if isinstance(version, str) and version:
            etag = f'"{version}"'
            headers["ETag"] = etag
            inm = self.headers.get("If-None-Match")
            if inm:
                candidates = [part.strip() for part in inm.split(",")]
                if etag in candidates or "*" in candidates:
                    self._bytes(304, b"", "", headers)
                    return
        self._bytes(200, body, "image/webp", headers)

    def _handle_map_places(self) -> None:
        info, _meta, _image_path, places_path = map_state(self.app)
        if not info["hasImage"] or places_path is None:
            self._json(200, [])
            return
        try:
            data = json.loads(places_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            data = []
        if not isinstance(data, list):
            data = []
        result = []
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            typ = item.get("type")
            x = item.get("x")
            z = item.get("z")
            if not isinstance(name, str) or not isinstance(typ, str):
                continue
            if not (_is_number(x) and _is_number(z)):
                continue
            result.append({"name": name, "type": typ, "x": x, "z": z})
        self._json(200, result)

    def _handle_history(self, path: str, query_string: str) -> None:
        known = (
            "/history/players",
            "/history/sessions",
            "/history/events",
            "/history/tracks",
            "/history/builds",
        )
        if path not in known:
            raise HttpError(404, "not_found")
        if not self.app.history_enabled:
            raise HttpError(503, "history_unavailable")
        hist = self.app.history
        if hist is None:
            raise HttpError(503, "history_unavailable")
        query = parse_qs(query_string, keep_blank_values=True)
        try:
            if path == "/history/players":
                self._json(200, hist.fetch_players())
                return
            if path == "/history/sessions":
                uid = history_mod.parse_sessions_uid(query)
                self._json(200, hist.fetch_sessions(uid))
                return
            if path == "/history/events":
                params = history_mod.parse_events_params(query)
                self._json(
                    200,
                    hist.fetch_events(
                        from_ts=params["from_ts"],
                        to_ts=params["to_ts"],
                        uid=params["uid"],
                        kinds=params["kinds"],
                        limit=params["limit"],
                        before=params["before"],
                    ),
                )
                return
            if path == "/history/tracks":
                params = history_mod.parse_tracks_params(query, now=hist.clock())
                tracks = hist.fetch_tracks(
                    params["from_ts"],
                    params["to_ts"],
                    params["uids"],
                )
                self._json(200, {"tracks": tracks})
                return
            self._json(200, hist.fetch_builds())
        except history_mod.ParamError as exc:
            raise HttpError(400, "bad_request", {"field": exc.field}, str(exc))
        except HttpError:
            raise
        except Exception as exc:
            hist.report_error(f"{type(exc).__name__}: {exc}")
            raise HttpError(503, "history_unavailable")

    def _handle_command(self) -> None:
        data = self._read_json()
        _world, world_size = self.app.get_world()
        try:
            cmd = validate_command(data, world_size)
        except ValidationError as exc:
            self._error(400, "bad_request", {"field": exc.field}, str(exc))
            return

        try:
            cid, cmd_path = write_command_file(self.app, cmd)
        except OSError:
            self._error(500, "write_failed")
            return

        res_path = self.app.res_dir / f"{cid}.json"
        result = wait_for_result(res_path, cid, self.app.command_timeout)

        detail = dict(cmd)
        detail["id"] = cid

        if result is None:
            try:
                cmd_path.unlink()
                discarded = True
            except OSError:
                discarded = False
            try:
                res_path.unlink()
            except OSError:
                pass
            if discarded:
                message = "The script did not answer; the command was discarded."
            else:
                message = (
                    "The command was picked up but not confirmed. Check before repeating it."
                )
            log_action(self.app, cmd["type"], detail, False, "timeout", {}, message)
            self._error(504, "timeout", {}, message)
            return

        ok = result["ok"]
        code = result["code"]
        params = result["params"]
        message = result["message"]
        log_action(self.app, cmd["type"], detail, ok, code, params, message)
        self._json(
            200,
            {
                "ok": bool(ok),
                "code": code,
                "params": params,
                "message": message,
            },
        )

    def _handle_kick(self) -> None:
        data = self._read_json()
        try:
            rcon_id, name, reason = validate_kick(data)
        except ValidationError as exc:
            self._error(400, "bad_request", {"field": exc.field}, str(exc))
            return

        detail = {"rconId": rcon_id, "name": name, "reason": reason}
        if self.app.rcon is None:
            message = DEFAULT_MESSAGES["rcon_unavailable"]
            log_action(
                self.app, "kick", detail, False, "rcon_unavailable", {}, message
            )
            self._error(503, "rcon_unavailable", {}, message)
            return
        try:
            ok, _text = self.app.rcon.kick_if_match(rcon_id, name, reason)
        except (RconError, OSError):
            message = DEFAULT_MESSAGES["rcon_unavailable"]
            log_action(
                self.app, "kick", detail, False, "rcon_unavailable", {}, message
            )
            self._error(502, "rcon_unavailable", {}, message)
            return

        if not ok:
            message = DEFAULT_MESSAGES["rcon_player_changed"]
            log_action(
                self.app, "kick", detail, False, "rcon_player_changed", {}, message
            )
            self._error(409, "rcon_player_changed", {}, message)
            return

        params = {"name": name}
        message = f"Player {name} was kicked."
        log_action(self.app, "kick", detail, True, "kicked", params, message)
        self._json(
            200,
            {"ok": True, "code": "kicked", "params": params, "message": message},
        )

    def _handle_ban(self) -> None:
        data = self._read_json()
        try:
            rcon_id, name, minutes, reason = validate_ban(data)
        except ValidationError as exc:
            self._error(400, "bad_request", {"field": exc.field}, str(exc))
            return

        detail = {
            "rconId": rcon_id,
            "name": name,
            "minutes": minutes,
            "reason": reason,
        }
        if self.app.rcon is None:
            message = DEFAULT_MESSAGES["rcon_unavailable"]
            log_action(
                self.app, "ban", detail, False, "rcon_unavailable", {}, message
            )
            self._error(503, "rcon_unavailable", {}, message)
            return
        try:
            ok, _text = self.app.rcon.ban_if_match(rcon_id, name, minutes, reason)
        except (RconError, OSError):
            message = DEFAULT_MESSAGES["rcon_unavailable"]
            log_action(
                self.app, "ban", detail, False, "rcon_unavailable", {}, message
            )
            self._error(502, "rcon_unavailable", {}, message)
            return

        if not ok:
            message = DEFAULT_MESSAGES["rcon_player_changed"]
            log_action(
                self.app, "ban", detail, False, "rcon_player_changed", {}, message
            )
            self._error(409, "rcon_player_changed", {}, message)
            return

        params = {"name": name, "minutes": minutes}
        if minutes == 0:
            message = f"Player {name} was banned permanently."
        else:
            message = f"Player {name} was banned for {minutes} minutes."
        log_action(self.app, "ban", detail, True, "banned", params, message)
        self._json(
            200,
            {"ok": True, "code": "banned", "params": params, "message": message},
        )

    def _handle_say(self) -> None:
        data = self._read_json()
        try:
            text = validate_say(data)
        except ValidationError as exc:
            self._error(400, "bad_request", {"field": exc.field}, str(exc))
            return

        detail = {"text": text}
        if self.app.rcon is None:
            message = DEFAULT_MESSAGES["rcon_unavailable"]
            log_action(self.app, "say", detail, False, "rcon_unavailable", {}, message)
            self._error(503, "rcon_unavailable", {}, message)
            return
        try:
            self.app.rcon.say(text)
        except (RconError, OSError):
            message = DEFAULT_MESSAGES["rcon_unavailable"]
            log_action(self.app, "say", detail, False, "rcon_unavailable", {}, message)
            self._error(502, "rcon_unavailable", {}, message)
            return

        message = "Message sent."
        log_action(self.app, "say", detail, True, "said", {}, message)
        self._json(
            200,
            {"ok": True, "code": "said", "params": {}, "message": message},
        )


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, app: BridgeApp):
        self.app = app
        super().__init__(server_address, BridgeHandler)

    def shutdown(self):
        super().shutdown()
        self.app.stop_history()


def main() -> int:
    try:
        app = BridgeApp()
    except (KeyError, OSError, ValueError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    server = BridgeServer((app.host, app.port), app)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.stop_history()
    return 0


if __name__ == "__main__":
    sys.exit(main())
