#!/usr/bin/env python3
"""History for dayz-admin: log, movement and structures in SQLite."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ADM_NAME_RE = re.compile(r"^DayZServer_.*\.ADM$")
ADM_FILE_DATE_RE = re.compile(
    r"^DayZServer_(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})\.ADM$"
)
HEADER_RE = re.compile(
    r"AdminLog started on (\d{4})-(\d{2})-(\d{2}) at (\d{2}):(\d{2}):(\d{2})"
)
LINE_RE = re.compile(r"^(\d{2}):(\d{2}):(\d{2}) \|(?: (.*))?$")
UID_RE = re.compile(r"^[A-Za-z0-9_=-]{1,64}$")
PREFIX_ID_RE = re.compile(r"([A-Za-z0-9+/=_-]+)(?: pos=<([^>]*)>)?\)")

ALLOWED_KINDS = (
    "connect",
    "disconnect",
    "unconscious",
    "conscious",
    "death",
    "kill",
    "hit_player",
    "hit_infected",
    "hit_other",
    "build",
    "unbuild",
    "other",
)

SCHEMA_VERSION = 1
TRACK_MAX_RANGE = 7 * 86400
TRACK_MAX_POINTS = 5000
GAP_SECONDS = 300
HIT_MERGE_SECONDS = 60
CLEANUP_CHUNK = 5000
CLEANUP_INTERVAL = 3600
STATE_MAX_AGE = 60.0

KIT_TO_STRUCTURE = {
    "FenceKit": "Fence",
    "WatchtowerKit": "Watchtower",
    "TerritoryFlagKit": "TerritoryFlag",
    "ShelterKit": "ShelterSite",
}

# Concrete GetType() class names scanned by the server script.
SCAN_STRUCTURE_TYPES = {
    "Fence",
    "Watchtower",
    "TerritoryFlag",
    "ShelterSite",
    "TentBase",
    "LargeTent",
    "CarTent",
    "MediumTent",
    "MediumTent_Green",
    "MediumTent_Orange",
    "MediumTentPlacing",
    "MediumTent_GreenPlacing",
    "MediumTent_OrangePlacing",
    "PartyTent",
    "PartyTent_Blue",
    "PartyTent_Brown",
    "PartyTent_Lunapark",
    "PartyTentPlacing",
    "PartyTent_BluePlacing",
    "PartyTent_BrownPlacing",
    "PartyTent_LunaparkPlacing",
    "ShelterBase",
    "ShelterFabric",
    "ShelterLeather",
    "ShelterStick",
    "UndergroundStash",
    "UndergroundStashSnow",
    "HescoBox",
    "SeaChest",
    "WoodenCrate",
    "Barrel_ColorBase",
    "Barrel_Green",
    "Barrel_Blue",
    "Barrel_Red",
    "Barrel_Yellow",
}

DISPLAY_ALIASES = {
    "fence": "Fence",
    "fence kit": "FenceKit",
    "watchtower": "Watchtower",
    "watchtower kit": "WatchtowerKit",
    "territory flag": "TerritoryFlag",
    "territory flag kit": "TerritoryFlagKit",
    "hesco box": "HescoBox",
    "large tent": "LargeTent",
    "medium tent": "MediumTent",
    "party tent": "PartyTent",
    "car tent": "CarTent",
    "sea chest": "SeaChest",
    "wooden crate": "WoodenCrate",
    "barrel": "Barrel_ColorBase",
    "underground stash": "UndergroundStash",
    "barbed wire": "BarbedWire",
    "combination lock": "CombinationLock",
}

VARIANT_BASES = (
    ("Barrel_", "Barrel_ColorBase"),
    ("MediumTent", "MediumTent"),
    ("LargeTent", "LargeTent"),
    ("CarTent", "CarTent"),
    ("PartyTent", "PartyTent"),
    ("UndergroundStash", "UndergroundStash"),
    ("ShelterFabric", "ShelterBase"),
    ("ShelterLeather", "ShelterBase"),
    ("ShelterStick", "ShelterBase"),
    ("Fence_", "Fence"),
)

EVENT_TEXTS = {
    "connected": "connected",
    "disconnected": "disconnected",
    "unconscious": "became unconscious",
    "conscious": "regained consciousness",
    "died": "died",
    "drowned": "drowned",
    "bled_out": "bled out",
    "suicide": "committed suicide",
    "hit_by_player": "hit by another player",
    "hit_by_explosion": "hit by an explosion",
    "stunned": "stunned",
    "hurt": "hurt",
    "placed": "placed {object}",
    "built": "built {part} on {object}",
    "mounted": "mounted {object}",
    "dug_in": "dug in {object}",
    "raised": "raised {object}",
    "dismantled": "dismantled {part} from {object}",
    "destroyed": "destroyed {object}",
    "folded": "folded {object}",
    "packed": "packed {object}",
    "unmounted": "unmounted {object}",
    "dug_out": "dug out {object}",
    "lowered": "lowered {object}",
    "repaired": "repaired {object}",
    "teleported": "teleported",
    "unknown": "unknown event",
}


class ParamError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


class Reporter:
    def __init__(self, stream=None, clock=None, interval=60.0):
        self.stream = stream if stream is not None else sys.stderr
        self.clock = clock if clock is not None else time.monotonic
        self.interval = float(interval)
        self.lock = threading.Lock()
        self.last = {}

    def report(self, message: str) -> None:
        key = str(message)
        now = self.clock()
        with self.lock:
            last = self.last.get(key)
            if last is not None and now - last < self.interval:
                return
            self.last[key] = now
        try:
            print(f"History: {key}", file=self.stream, flush=True)
        except Exception:
            pass


def base_object(type_name: str) -> str:
    if not type_name:
        return ""
    for prefix, base in VARIANT_BASES:
        if type_name.startswith(prefix):
            return base
    return type_name


def normalized_structure_type(type_name: str) -> str:
    if not type_name:
        return ""
    return base_object(KIT_TO_STRUCTURE.get(type_name, type_name))


def is_scan_structure_type(type_name: str) -> bool:
    return type_name in SCAN_STRUCTURE_TYPES


def build_type_key(type_name: str) -> str:
    norm = normalized_structure_type(type_name)
    if norm.startswith("Barrel_"):
        return "Barrel_ColorBase"
    return norm


def is_tent_or_container(type_name: str) -> bool:
    norm = normalized_structure_type(type_name)
    if norm in ("SeaChest", "WoodenCrate", "TentBase"):
        return True
    if norm.startswith("Barrel_"):
        return True
    if norm in (
        "LargeTent",
        "CarTent",
        "ShelterBase",
        "ShelterFabric",
        "ShelterLeather",
        "ShelterStick",
    ):
        return True
    return norm.startswith(("MediumTent", "PartyTent"))


def is_protection_type(type_name: str) -> bool:
    norm = normalized_structure_type(type_name)
    if norm.startswith("UndergroundStash"):
        return True
    return norm in ("Fence", "Watchtower", "TerritoryFlag", "HescoBox")


def _cell(value: float, size: float) -> int:
    return int(math.floor(value / size))


def _infer_type(display: str):
    if not display:
        return None
    text = display.strip()
    if not text:
        return None
    low = text.lower()
    if low in DISPLAY_ALIASES:
        return DISPLAY_ALIASES[low]
    if text in KIT_TO_STRUCTURE or text in SCAN_STRUCTURE_TYPES:
        return base_object(text)
    if re.fullmatch(r"[A-Za-z0-9_]+", text) and any(
        ch.isupper() for ch in text
    ):
        return base_object(text)
    return None


def params_json(params) -> str:
    return json.dumps(params or {}, ensure_ascii=False, separators=(",", ":"))


def decode_params(raw) -> dict:
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        key: val
        for key, val in value.items()
        if isinstance(key, str)
        and (
            isinstance(val, str)
            or (
                isinstance(val, (int, float))
                and not isinstance(val, bool)
                and math.isfinite(val)
            )
        )
    }


def event_text(code: str, params=None) -> str:
    params = params if isinstance(params, dict) else {}
    if code == "killed_by_player":
        weapon = params.get("weapon", "")
        text = f"killed by {weapon}".strip()
        if params.get("distance") is not None:
            text += f" from {params['distance']} m"
        return text
    if code == "hit_by_infected":
        count = params.get("count", 1)
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 1
        if count <= 1:
            return "hit by infected"
        return f"hit by infected {count} times"
    if code == "hit_by":
        source = params.get("source", "")
        return f"hit by {source}".strip()
    if code in ("built", "dismantled") and not params.get("part"):
        verb = "built" if code == "built" else "dismantled"
        return f"{verb} {params.get('object', '')}".strip()
    template = EVENT_TEXTS.get(code)
    if template is None:
        return code.replace("_", " ")
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        return template.replace("{object}", str(params.get("object", ""))).replace(
            "{part}", str(params.get("part", ""))
        )


def _is_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _parse_position(pos_text):
    if pos_text is None:
        return None
    parts = [p.strip() for p in pos_text.split(",")]
    if len(parts) < 2:
        return None
    try:
        x = float(parts[0])
        z = float(parts[1])
        if len(parts) >= 3:
            float(parts[2])
    except ValueError:
        return None
    if not (math.isfinite(x) and math.isfinite(z)):
        return None
    return x, z


def _prefix_candidates(text: str, start: int = 0):
    if not text.startswith('Player "', start):
        return []
    name_start = start + len("Player ")
    results = []
    search = start + len('Player "')
    while True:
        idx = text.find(" (id=", search)
        if idx == -1:
            break
        search = idx + len(" (id=")
        name_raw = text[name_start:idx]
        if not name_raw.startswith('"'):
            continue
        dead = False
        if name_raw.endswith(" (DEAD)"):
            dead = True
            name_raw = name_raw[: -len(" (DEAD)")]
        if len(name_raw) < 2 or not name_raw.endswith('"'):
            continue
        name = name_raw[1:-1]
        id_start = idx + len(" (id=")
        match = PREFIX_ID_RE.match(text, id_start)
        if not match:
            continue
        uid = match.group(1)
        has_pos = match.group(2) is not None
        pos = None
        if has_pos:
            pos = _parse_position(match.group(2))
            if pos is None:
                continue
        results.append(
            {
                "name": name,
                "uid": uid,
                "x": pos[0] if pos is not None else None,
                "z": pos[1] if pos is not None else None,
                "has_pos": has_pos,
                "dead": dead,
                "end": match.end(),
            }
        )
    return results


def _event(kind, code, params=None, text=None, **extra):
    params = params or {}
    result = {
        "event": True,
        "kind": kind,
        "code": code,
        "params": params,
        "text": text if text is not None else event_text(code, params),
    }
    result.update(extra)
    return result


def _build_parsed(
    kind, code, obj_type=None, part=None, placed=False, params=None
):
    obj = base_object(obj_type) if obj_type else obj_type
    built_params = dict(params or {})
    if obj:
        built_params.setdefault("object", obj)
    if code in ("built", "dismantled"):
        built_params.setdefault("part", part or "")
    return {
        "event": True,
        "kind": kind,
        "code": code,
        "params": built_params,
        "text": event_text(code, built_params),
        "obj_type": obj,
        "is_placed": placed,
    }


def _parse_message(remainder: str):
    stripped = remainder.lstrip(" ")
    if stripped.startswith("[HP:"):
        end = stripped.find("]")
        if end != -1:
            stripped = stripped[end + 1 :].lstrip(" ")
    s = stripped.rstrip()

    if s == "":
        return {"event": False}
    if s.startswith("performed Emote"):
        return {"event": False}
    if s == "is connecting":
        return {"event": False}
    if s == "is connected":
        return _event("connect", "connected")
    if s == "has been disconnected":
        return _event("disconnect", "disconnected")
    if s.startswith("is disconnecting while being "):
        return _event("disconnect", "disconnected")
    if s == "is unconscious":
        return _event("unconscious", "unconscious")
    if s == "regained consciousness":
        return _event("conscious", "conscious")

    if s == "died." or s.startswith("died. Stats>"):
        return _event("death", "died")
    if s == "drowned." or s.startswith("drowned. Stats>"):
        return _event("death", "drowned")
    if s == "has drowned while unconscious":
        return _event("death", "drowned")
    if s == "bled out":
        return _event("death", "bled_out")
    if s == "committed suicide":
        return _event("death", "suicide")
    if s == "is choosing to respawn":
        return _event("death", "died")

    if s.startswith("killed by "):
        source = s[len("killed by ") :]
        if source.startswith('Player "'):
            for cand in _prefix_candidates(source, 0):
                rem = source[cand["end"] :].lstrip()
                match = re.match(
                    r"^with (.+?)(?: from ([0-9]+(?:\.[0-9]+)?) meters?)?$", rem
                )
                if match:
                    weapon = match.group(1).strip()
                    if weapon.startswith("(") and weapon.endswith(")"):
                        weapon = weapon[1:-1].strip()
                    params = {"weapon": weapon}
                    dist = match.group(2)
                    if dist is not None:
                        try:
                            params["distance"] = int(round(float(dist)))
                        except ValueError:
                            params["distance"] = dist
                    return _event(
                        "kill",
                        "killed_by_player",
                        params,
                        other_uid=cand["uid"],
                        other_name=cand["name"],
                    )
                match = re.match(r"^\(([^()]*)\)$", rem)
                if match:
                    return _event(
                        "kill",
                        "killed_by_player",
                        {"weapon": match.group(1)},
                        other_uid=cand["uid"],
                        other_name=cand["name"],
                    )
        return _event("death", "died")

    if s.startswith("hit by explosion"):
        return _event("hit_other", "hit_by_explosion")
    if s.startswith("stunned by "):
        return _event("hit_other", "stunned")
    if s.startswith("hit by "):
        rest = s[len("hit by ") :]
        if rest.startswith('Player "'):
            for cand in _prefix_candidates(rest, 0):
                rem = rest[cand["end"] :].lstrip()
                if rem.startswith("into ") or rem.startswith("with "):
                    return _event(
                        "hit_player",
                        "hit_by_player",
                        other_uid=cand["uid"],
                        other_name=cand["name"],
                    )
        match = re.match(
            r"^(.+?) into .* for .* damage \(([^()]*)\)$", rest
        )
        if match:
            source = match.group(1).strip()
            ammo = match.group(2).strip()
            low_source = source.lower()
            low_ammo = ammo.lower()
            infected = (
                "infected" in low_source
                or "zombie" in low_source
                or low_source.startswith("zmb")
                or "infected" in low_ammo
            )
            if infected:
                return _event(
                    "hit_infected",
                    "hit_by_infected",
                    {"count": 1},
                    count=1,
                )
            return _event("hit_other", "hit_by", {"source": source})
        match = re.match(r"^(.+?) with ([^()]*)$", rest)
        if match:
            source = match.group(1).strip()
            low = source.lower()
            if "infected" in low or "zombie" in low:
                return _event(
                    "hit_infected",
                    "hit_by_infected",
                    {"count": 1},
                    count=1,
                )
            return _event("hit_other", "hit_by", {"source": source})
        return _event("hit_other", "hurt")

    match = re.match(r"^placed (.*)<([^<>]+)>$", s)
    if match:
        obj_type = base_object(match.group(2).strip())
        return _build_parsed("build", "placed", obj_type, placed=True)

    match = re.match(r"^Built (.+?) on (.+?) with (.+)$", s)
    if match:
        part = match.group(1).strip()
        target = match.group(2).strip()
        obj_type = _infer_type(target) or target
        return _build_parsed("build", "built", obj_type, part=part)

    match = re.match(r"^built (.+?) with Hands$", s)
    if match:
        source = match.group(1).strip()
        obj_type = _infer_type(source) or source
        return _build_parsed("build", "built", obj_type, part="")

    match = re.search(r"\bMounted BarbedWire on ([A-Za-z0-9_]+)", s)
    if match:
        return _build_parsed("build", "mounted", "BarbedWire")
    match = re.search(r"\bUnmounted BarbedWire from ([A-Za-z0-9_]+)", s)
    if match:
        return _build_parsed("unbuild", "unmounted", "BarbedWire")

    match = re.search(r"\bDug in (.+?) at position ", s)
    if match:
        raw = match.group(1).strip()
        obj_type = _infer_type(raw) or "UndergroundStash"
        return _build_parsed("build", "dug_in", obj_type)
    match = re.search(r"\bDug out (.+?) at position ", s)
    if match:
        raw = match.group(1).strip()
        obj_type = _infer_type(raw) or "UndergroundStash"
        return _build_parsed("unbuild", "dug_out", obj_type)

    match = re.match(r"^has (raised|lowered) (\S+) on (\S+) at ", s)
    if match:
        action = match.group(1)
        totem = match.group(3)
        obj_type = normalized_structure_type(totem)
        if action == "raised":
            return _build_parsed("build", "raised", obj_type)
        return _build_parsed("unbuild", "lowered", obj_type)

    match = re.match(r"^Dismantled (.+?) from (.+?) with (.+)$", s)
    if match:
        part = match.group(1).strip()
        target = match.group(2).strip()
        obj_type = _infer_type(target) or target
        return _build_parsed("unbuild", "dismantled", obj_type, part=part)

    match = re.match(r"^(?:destroyed|Destroyed) (.+?) with (.+)$", s)
    if match:
        target = match.group(1).strip()
        obj_type = _infer_type(target) or target
        return _build_parsed("unbuild", "destroyed", obj_type)

    match = re.match(r"^folded (.+)$", s)
    if match:
        target = match.group(1).strip()
        obj_type = _infer_type(target) or target
        return _build_parsed("unbuild", "folded", obj_type)

    match = re.match(r"^(?:re-packed|packed) (.+?) with Hands$", s)
    if match:
        target = match.group(1).strip()
        obj_type = _infer_type(target) or target
        return _build_parsed("unbuild", "packed", obj_type)

    match = re.match(r"^repaired (.+?) with (.+)$", s)
    if match:
        target = match.group(1).strip()
        obj_type = _infer_type(target) or target
        return _build_parsed("other", "repaired", obj_type)

    if s.startswith("was teleported from:"):
        return _event("other", "teleported")

    return None


def parse_adm_record(message: str):
    """Split an ADM line (without timestamp) into player prefix and event."""
    candidates = _prefix_candidates(message, 0)
    if not candidates:
        return None

    chosen = None
    parsed = None
    for cand in candidates:
        remainder = message[cand["end"] :]
        result = _parse_message(remainder)
        if result is not None:
            chosen = cand
            parsed = result
            break

    if parsed is None:
        for cand in candidates:
            remainder = message[cand["end"] :]
            if " (id=" not in remainder:
                chosen = cand
                break
        if chosen is None:
            first_rem = message[candidates[0]["end"] :]
            if 'Player "' in first_rem:
                chosen = candidates[0]
            else:
                chosen = candidates[-1]
        parsed = _event("other", "unknown")

    return {
        "event": bool(parsed.get("event", True)),
        "kind": parsed.get("kind"),
        "code": parsed.get("code", ""),
        "params": parsed.get("params", {}),
        "text": parsed.get("text", ""),
        "uid": chosen["uid"],
        "name": chosen["name"],
        "x": chosen["x"],
        "z": chosen["z"],
        "has_pos": chosen["has_pos"],
        "other_uid": parsed.get("other_uid"),
        "other_name": parsed.get("other_name"),
        "count": parsed.get("count"),
        "obj_type": parsed.get("obj_type"),
        "is_placed": bool(parsed.get("is_placed", False)),
    }


def _local_ts(day: date, tod: int, prev_ts=None, tz=None) -> int:
    hour = tod // 3600
    minute = (tod % 3600) // 60
    second = tod % 60
    naive = datetime(day.year, day.month, day.day, hour, minute, second)
    if tz is not None:
        ts = naive.replace(tzinfo=tz, fold=0).timestamp()
        if prev_ts is not None and ts < prev_ts and prev_ts - ts <= 12 * 3600:
            ts1 = naive.replace(tzinfo=tz, fold=1).timestamp()
            if ts1 >= prev_ts:
                ts = ts1
    else:
        ts = naive.astimezone().timestamp()
        if prev_ts is not None and ts < prev_ts and prev_ts - ts <= 12 * 3600:
            ts1 = naive.replace(fold=1).astimezone().timestamp()
            if ts1 >= prev_ts:
                ts = ts1
    return int(ts)


def _filename_date(name: str):
    match = ADM_FILE_DATE_RE.match(name)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


# --- Parameter validation --------------------------------------------------

def _first_value(query, name):
    if name not in query:
        return None
    values = query[name]
    if not values:
        raise ParamError(name, f"{name} is invalid.")
    return values[0]


def _parse_uint(value, field: str, default=None, minimum: int = 0, maximum=None):
    if value is None:
        return default
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,15}", value):
        raise ParamError(field, f"{field} is invalid.")
    number = int(value)
    if number < minimum or (maximum is not None and number > maximum):
        raise ParamError(field, f"{field} is invalid.")
    return number


def validate_uid(value) -> str:
    if not isinstance(value, str) or not UID_RE.fullmatch(value):
        raise ParamError("uid", "uid is invalid.")
    return value


def parse_sessions_uid(query) -> str:
    value = _first_value(query, "uid")
    if value is None:
        raise ParamError("uid", "uid is invalid.")
    return validate_uid(value)


def parse_events_params(query) -> dict:
    from_ts = _parse_uint(_first_value(query, "from"), "from")
    to_ts = _parse_uint(_first_value(query, "to"), "to")
    if from_ts is not None and to_ts is not None and to_ts < from_ts:
        raise ParamError("to", "to must not be before from.")

    uid_value = _first_value(query, "uid")
    uid = validate_uid(uid_value) if uid_value is not None else None

    kinds_raw = _first_value(query, "kinds")
    kinds = None
    if kinds_raw is not None:
        if kinds_raw == "":
            raise ParamError("kinds", "kinds is invalid.")
        parts = kinds_raw.split(",")
        if any(part not in ALLOWED_KINDS for part in parts):
            raise ParamError("kinds", "kinds is invalid.")
        kinds = list(dict.fromkeys(parts))

    limit = _parse_uint(
        _first_value(query, "limit"), "limit", default=200, minimum=1, maximum=1000
    )
    before = _parse_uint(
        _first_value(query, "before"), "before", default=None, minimum=0
    )
    return {
        "from_ts": from_ts,
        "to_ts": to_ts,
        "uid": uid,
        "kinds": kinds,
        "limit": limit,
        "before": before,
    }


def parse_tracks_params(query, now=None) -> dict:
    now_val = time.time() if now is None else float(now)
    from_ts = _parse_uint(_first_value(query, "from"), "from")
    to_ts = _parse_uint(_first_value(query, "to"), "to")
    if to_ts is None:
        to_ts = int(now_val)
    if from_ts is None:
        from_ts = max(0, to_ts - TRACK_MAX_RANGE)
    if to_ts < from_ts:
        raise ParamError("to", "to must not be before from.")
    if to_ts - from_ts > TRACK_MAX_RANGE:
        raise ParamError("to", "The range must not exceed 7 days.")

    uids = []
    if "uid" in query:
        values = query["uid"]
        if not values:
            raise ParamError("uid", "uid is invalid.")
        for value in values:
            uids.append(validate_uid(value))
        uids = list(dict.fromkeys(uids))
    return {"from_ts": from_ts, "to_ts": to_ts, "uids": uids}


# --- History ---------------------------------------------------------------

class History:
    def __init__(
        self,
        db_path,
        colony_dir,
        adm_dir=None,
        track_days=30.0,
        clock=None,
        reporter=None,
        timezone=None,
    ):
        self.db_path = Path(db_path)
        self.colony_dir = Path(colony_dir)
        self.adm_dir = Path(adm_dir) if adm_dir else None
        self.track_days = float(track_days)
        if not math.isfinite(self.track_days) or self.track_days < 0:
            raise ValueError("TRACK_DAYS is invalid.")
        if timezone is None:
            timezone = os.environ.get("TIMEZONE", "")
        timezone_name = timezone.strip() if isinstance(timezone, str) else ""
        self.tz = ZoneInfo(timezone_name) if timezone_name else None
        self.clock = clock if clock is not None else time.time
        self.reporter = reporter if reporter is not None else Reporter()
        self._write_lock = threading.RLock()
        self._stop = threading.Event()
        self.thread = None
        self._conn = None
        self._state_last = {}
        with self._write_lock:
            self._conn = self._open_writer()

    def _open_writer(self):
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            self._init_schema(conn)
        except Exception:
            conn.close()
            raise
        return conn

    def _create_tables(self, conn) -> None:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS meta ("
            "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS players ("
            "uid TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', "
            "first_seen INTEGER, last_seen INTEGER, "
            "deaths INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS player_names ("
            "uid TEXT NOT NULL, name TEXT NOT NULL, "
            "first_ts INTEGER NOT NULL, PRIMARY KEY (uid, name))"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_player_names_uid "
            "ON player_names(uid, first_ts)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sessions ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL, "
            "start INTEGER NOT NULL, end INTEGER, "
            "open INTEGER NOT NULL DEFAULT 1, file TEXT NOT NULL DEFAULT '')"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_uid_start "
            "ON sessions(uid, start DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_file_open "
            "ON sessions(file, open)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS tracks ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL, "
            "ts INTEGER NOT NULL, x REAL NOT NULL, z REAL NOT NULL, "
            "src TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tracks_uid_ts ON tracks(uid, ts)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_ts ON tracks(ts)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, "
            "kind TEXT NOT NULL, code TEXT NOT NULL DEFAULT 'legacy', "
            "params TEXT NOT NULL DEFAULT '{}', uid TEXT NOT NULL, "
            "name TEXT NOT NULL DEFAULT '', x REAL, z REAL, "
            "text TEXT NOT NULL DEFAULT '', other_uid TEXT, other_name TEXT, "
            "count INTEGER, obj_type TEXT, "
            "placed INTEGER NOT NULL DEFAULT 0, last_ts INTEGER, "
            "file TEXT NOT NULL DEFAULT '')"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_ts_id "
            "ON events(ts DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_uid_ts "
            "ON events(uid, ts DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_uid_id "
            "ON events(uid, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_kind_ts "
            "ON events(kind, ts DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_uid_kind_ts "
            "ON events(uid, kind, ts DESC)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS adm_files ("
            "name TEXT PRIMARY KEY, offset INTEGER NOT NULL DEFAULT 0, "
            "base_date TEXT, cur_date TEXT, last_tod INTEGER, last_ts INTEGER)"
        )

    def _init_schema(self, conn) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._create_tables(conn)
            columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(events)").fetchall()
            }
            old_schema = "code" not in columns or "params" not in columns
            if "placed" not in columns:
                conn.execute(
                    "ALTER TABLE events ADD COLUMN placed INTEGER NOT NULL DEFAULT 0"
                )
                conn.execute(
                    "UPDATE events SET placed=1 WHERE kind='build' "
                    "AND obj_type IN ('FenceKit', 'WatchtowerKit', "
                    "'TerritoryFlagKit', 'ShelterKit')"
                )
            if "code" not in columns:
                conn.execute(
                    "ALTER TABLE events ADD COLUMN code TEXT NOT NULL DEFAULT 'legacy'"
                )
            if "params" not in columns:
                conn.execute(
                    "ALTER TABLE events ADD COLUMN params TEXT NOT NULL DEFAULT '{}'"
                )
            if old_schema:
                self._migrate_v0(conn)
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _migrate_v0(self, conn) -> None:
        adm_dir = self.adm_dir
        names = [
            row["name"]
            for row in conn.execute("SELECT name FROM adm_files").fetchall()
        ]
        all_present = adm_dir is not None
        if all_present:
            for name in names:
                if (
                    not isinstance(name, str)
                    or not name
                    or "/" in name
                    or "\\" in name
                ):
                    all_present = False
                    break
                try:
                    if not (adm_dir / name).is_file():
                        all_present = False
                        break
                except OSError:
                    all_present = False
                    break
        adm_names = []
        if all_present and adm_dir is not None:
            try:
                adm_names = sorted(
                    entry.name
                    for entry in adm_dir.iterdir()
                    if entry.is_file() and ADM_NAME_RE.match(entry.name)
                )
            except OSError:
                all_present = False
        if all_present and not names and not adm_names:
            all_present = False
        if not all_present:
            return

        conn.execute("UPDATE players SET deaths=0")
        conn.execute("DELETE FROM player_names")
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM tracks WHERE src != 'state'")
        conn.execute("DELETE FROM adm_files")
        for index, name in enumerate(adm_names):
            path = adm_dir / name
            self._process_adm_file(conn, path, name, transactional=False)
            if index != len(adm_names) - 1:
                row = conn.execute(
                    "SELECT last_ts FROM adm_files WHERE name=?", (name,)
                ).fetchone()
                last_ts = row["last_ts"] if row is not None else None
                self._close_file_sessions(conn, name, last_ts)

    def _writer(self):
        if self._conn is None:
            self._conn = self._open_writer()
        return self._conn

    def _reset_writer(self) -> None:
        with self._write_lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def _read_conn(self):
        uri = self.db_path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def report_error(self, message: str) -> None:
        self.reporter.report(message)

    def start(self) -> None:
        if self.thread is not None:
            return
        self.thread = threading.Thread(
            target=self._run, name="history", daemon=True
        )
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self.thread is not None:
            self.thread.join(timeout=3.0)
            self.thread = None
        self._reset_writer()

    def _run(self) -> None:
        next_state = 0.0
        next_adm = 0.0
        while not self._stop.is_set():
            mono = time.monotonic()
            if mono >= next_state:
                try:
                    self.poll_state()
                except Exception as exc:
                    self.report_error(f"state.json: {type(exc).__name__}: {exc}")
                    if isinstance(exc, sqlite3.Error):
                        self._reset_writer()
                next_state = mono + 2.0
            if mono >= next_adm:
                try:
                    self.poll_adm()
                except Exception as exc:
                    self.report_error(f"ADM: {type(exc).__name__}: {exc}")
                    if isinstance(exc, sqlite3.Error):
                        self._reset_writer()
                try:
                    self.maybe_cleanup()
                except Exception as exc:
                    self.report_error(f"Cleanup: {type(exc).__name__}: {exc}")
                    if isinstance(exc, sqlite3.Error):
                        self._reset_writer()
                next_adm = mono + 5.0
            now_mono = time.monotonic()
            timeout = min(
                max(0.0, next_state - now_mono),
                max(0.0, next_adm - now_mono),
                1.0,
            )
            if timeout > 0:
                self._stop.wait(timeout)

    # --- Writer ------------------------------------------------------------

    @staticmethod
    def _upsert_player(conn, uid, name, ts, death_inc=0) -> None:
        if not uid:
            return
        name = name if isinstance(name, str) else ""
        row = conn.execute(
            "SELECT name, first_seen, last_seen FROM players WHERE uid=?", (uid,)
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO players(uid, name, first_seen, last_seen, deaths) "
                "VALUES(?, ?, ?, ?, ?)",
                (uid, name, ts, ts, death_inc),
            )
        else:
            old_name, first_seen, last_seen = row["name"], row["first_seen"], row["last_seen"]
            new_first = ts if first_seen is None or ts < first_seen else first_seen
            new_last = ts if last_seen is None or ts > last_seen else last_seen
            new_name = name if name else old_name
            conn.execute(
                "UPDATE players SET name=?, first_seen=?, last_seen=?, "
                "deaths=deaths+? WHERE uid=?",
                (new_name, new_first, new_last, death_inc, uid),
            )
        if name:
            conn.execute(
                "INSERT OR IGNORE INTO player_names(uid, name, first_ts) "
                "VALUES(?, ?, ?)",
                (uid, name, ts),
            )

    @staticmethod
    def _close_open_sessions(conn, uid, ts) -> None:
        rows = conn.execute(
            "SELECT id, start FROM sessions WHERE uid=? AND open=1", (uid,)
        ).fetchall()
        for row in rows:
            end = ts
            if end is None or end < row["start"]:
                end = row["start"]
            conn.execute(
                "UPDATE sessions SET end=?, open=0 WHERE id=?", (end, row["id"])
            )

    @staticmethod
    def _close_file_sessions(conn, filename, end_ts) -> None:
        if end_ts is None:
            conn.execute(
                "UPDATE sessions SET open=0 WHERE file=? AND open=1",
                (filename,),
            )
        else:
            conn.execute(
                "UPDATE sessions SET end=CASE WHEN ? < start THEN start ELSE ? END, "
                "open=0 WHERE file=? AND open=1",
                (end_ts, end_ts, filename),
            )

    def _apply_adm_record(self, conn, rec, ts, filename) -> None:
        uid = rec["uid"]
        name = rec["name"]
        event = rec["event"]
        kind = rec["kind"]
        code = rec.get("code") or ""
        params = rec.get("params") if isinstance(rec.get("params"), dict) else {}
        is_death = event and kind in ("death", "kill")
        duplicate = None
        if is_death:
            previous = conn.execute(
                "SELECT id, ts, kind, code, params, text, other_uid, other_name "
                "FROM events WHERE uid=? AND kind IN ('death', 'kill') "
                "ORDER BY ts DESC, id DESC LIMIT 1",
                (uid,),
            ).fetchone()
            if previous is not None and 0 <= ts - previous["ts"] <= 30:
                duplicate = previous
        death_inc = 1 if is_death and duplicate is None else 0
        self._upsert_player(conn, uid, name, ts, death_inc)
        if rec["has_pos"]:
            conn.execute(
                "INSERT INTO tracks(uid, ts, x, z, src) VALUES(?, ?, ?, ?, 'adm')",
                (uid, ts, rec["x"], rec["z"]),
            )
        if not event:
            return

        if kind == "connect":
            self._close_open_sessions(conn, uid, ts)
            conn.execute(
                "INSERT INTO sessions(uid, start, end, open, file) "
                "VALUES(?, ?, NULL, 1, ?)",
                (uid, ts, filename),
            )
        elif kind == "disconnect":
            self._close_open_sessions(conn, uid, ts)

        if duplicate is not None:
            old_kind = duplicate["kind"]
            old_code = duplicate["code"] or "legacy"
            better = False
            if kind == "kill" and old_kind != "kill":
                better = True
            elif old_code == "died" and code and code != "died":
                better = True
            if better:
                conn.execute(
                    "UPDATE events SET kind=?, code=?, params=?, text=?, "
                    "other_uid=?, other_name=?, count=?, obj_type=? WHERE id=?",
                    (
                        kind,
                        code or "unknown",
                        params_json(params),
                        rec.get("text", ""),
                        rec.get("other_uid"),
                        rec.get("other_name"),
                        rec.get("count"),
                        rec.get("obj_type"),
                        duplicate["id"],
                    ),
                )
            return

        if kind == "hit_infected":
            last = conn.execute(
                "SELECT id, kind, last_ts, count FROM events WHERE uid=? "
                "ORDER BY id DESC LIMIT 1",
                (uid,),
            ).fetchone()
            last_ts = last["last_ts"] if last is not None else None
            if (
                last is not None
                and last["kind"] == "hit_infected"
                and last_ts is not None
                and 0 <= ts - last_ts < HIT_MERGE_SECONDS
            ):
                count = (last["count"] or 1) + 1
                merged = {"count": count}
                text = event_text("hit_by_infected", merged)
                conn.execute(
                    "UPDATE events SET count=?, last_ts=?, code=?, params=?, "
                    "x=COALESCE(?, x), z=COALESCE(?, z), text=?, name=? "
                    "WHERE id=?",
                    (
                        count,
                        ts,
                        "hit_by_infected",
                        params_json(merged),
                        rec["x"],
                        rec["z"],
                        text,
                        name,
                        last["id"],
                    ),
                )
                return
            count = 1
            code = "hit_by_infected"
            params = {"count": 1}
            text = event_text(code, params)
        else:
            count = rec.get("count")
            if not code:
                code = "unknown"
            text = rec.get("text") or event_text(code, params)

        conn.execute(
            "INSERT INTO events(ts, kind, code, params, uid, name, x, z, text, "
            "other_uid, other_name, count, obj_type, placed, last_ts, file) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ts,
                kind,
                code,
                params_json(params),
                uid,
                name,
                rec["x"],
                rec["z"],
                text,
                rec.get("other_uid"),
                rec.get("other_name"),
                count,
                rec.get("obj_type"),
                1 if rec.get("is_placed") else 0,
                ts,
                filename,
            ),
        )

    def _process_adm_file(
        self, conn, path: Path, name: str, transactional: bool = True
    ) -> None:
        row = conn.execute(
            "SELECT offset, base_date, cur_date, last_tod, last_ts "
            "FROM adm_files WHERE name=?",
            (name,),
        ).fetchone()
        if row is None:
            conn.execute("INSERT INTO adm_files(name, offset) VALUES(?, 0)", (name,))
            offset = 0
            base_date_s = None
            cur_date_s = None
            last_tod = None
            last_ts = None
        else:
            offset = row["offset"]
            base_date_s = row["base_date"]
            cur_date_s = row["cur_date"]
            last_tod = row["last_tod"]
            last_ts = row["last_ts"]

        try:
            size = path.stat().st_size
        except OSError:
            return
        if size < offset:
            offset = 0
            base_date_s = None
            cur_date_s = None
            last_tod = None
            last_ts = None
            conn.execute(
                "UPDATE adm_files SET offset=0, base_date=NULL, cur_date=NULL, "
                "last_tod=NULL, last_ts=NULL WHERE name=?",
                (name,),
            )
        if size == offset:
            return

        try:
            with open(path, "rb") as fh:
                fh.seek(offset)
                data = fh.read()
        except OSError:
            raise
        if not data:
            return
        last_nl = data.rfind(b"\n")
        if last_nl == -1:
            return
        chunk = data[: last_nl + 1]
        raw_lines = chunk.split(b"\n")[:-1]

        cur_date = date.fromisoformat(cur_date_s) if cur_date_s else None
        base_date = date.fromisoformat(base_date_s) if base_date_s else None

        if transactional:
            conn.execute("BEGIN IMMEDIATE")
        try:
            for raw_line in raw_lines:
                line = raw_line.rstrip(b"\r").decode("utf-8", errors="replace")
                if not line:
                    continue
                header = HEADER_RE.search(line)
                if header and not LINE_RE.match(line):
                    try:
                        cur_date = date(
                            int(header.group(1)),
                            int(header.group(2)),
                            int(header.group(3)),
                        )
                        base_date = cur_date
                        tod = (
                            int(header.group(4)) * 3600
                            + int(header.group(5)) * 60
                            + int(header.group(6))
                        )
                        last_tod = tod
                        last_ts = _local_ts(cur_date, tod, tz=self.tz)
                    except ValueError:
                        pass
                    continue
                match = LINE_RE.match(line)
                if not match:
                    continue
                try:
                    tod = (
                        int(match.group(1)) * 3600
                        + int(match.group(2)) * 60
                        + int(match.group(3))
                    )
                except ValueError:
                    continue
                if cur_date is None:
                    cur_date = _filename_date(name) or date.today()
                    base_date = base_date or cur_date
                if last_tod is not None and last_tod - tod > 12 * 3600:
                    cur_date = cur_date + timedelta(days=1)
                ts = _local_ts(cur_date, tod, last_ts, tz=self.tz)
                last_tod = tod
                last_ts = ts

                body = match.group(4) or ""
                try:
                    rec = parse_adm_record(body)
                except Exception as exc:
                    self.report_error(f"ADM line: {type(exc).__name__}: {exc}")
                    rec = None
                if rec is not None:
                    self._apply_adm_record(conn, rec, ts, name)

            conn.execute(
                "UPDATE adm_files SET offset=?, base_date=?, cur_date=?, "
                "last_tod=?, last_ts=? WHERE name=?",
                (
                    offset + len(chunk),
                    base_date.isoformat() if base_date else None,
                    cur_date.isoformat() if cur_date else None,
                    last_tod,
                    last_ts,
                    name,
                ),
            )
            if transactional:
                conn.execute("COMMIT")
        except Exception:
            if transactional:
                conn.execute("ROLLBACK")
            raise

    def poll_adm(self, now=None) -> None:
        if self.adm_dir is None:
            return
        try:
            entries = list(self.adm_dir.iterdir())
        except FileNotFoundError:
            return
        names = sorted(
            entry.name
            for entry in entries
            if entry.is_file() and ADM_NAME_RE.match(entry.name)
        )
        if not names:
            return
        with self._write_lock:
            conn = self._writer()
            for index, name in enumerate(names):
                path = self.adm_dir / name
                self._process_adm_file(conn, path, name)
                if index != len(names) - 1:
                    row = conn.execute(
                        "SELECT last_ts FROM adm_files WHERE name=?", (name,)
                    ).fetchone()
                    last_ts = row["last_ts"] if row is not None else None
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        self._close_file_sessions(conn, name, last_ts)
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise

    def poll_state(self, now=None) -> None:
        explicit = now is not None
        now_val = float(now) if explicit else float(self.clock())
        path = self.colony_dir / "state.json"
        try:
            st = path.stat()
            raw = path.read_bytes()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise exc
        if not explicit and now_val - st.st_mtime > STATE_MAX_AGE:
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("players"), list):
            return

        ts = int(now_val)
        with self._write_lock:
            conn = self._writer()
            conn.execute("BEGIN IMMEDIATE")
            try:
                for player in data["players"]:
                    if not isinstance(player, dict):
                        continue
                    uid = player.get("uid")
                    if not isinstance(uid, str) or not uid:
                        continue
                    name = player.get("name", "")
                    if not isinstance(name, str):
                        name = ""
                    self._upsert_player(conn, uid, name, ts, 0)
                    if not player.get("alive", 1):
                        continue
                    x = player.get("x")
                    z = player.get("z")
                    if not (_is_number(x) and _is_number(z)):
                        continue
                    x = float(x)
                    z = float(z)
                    last = self._state_last.get(uid)
                    if last is None:
                        row = conn.execute(
                            "SELECT ts, x, z FROM tracks WHERE uid=? AND src='state' "
                            "ORDER BY ts DESC, id DESC LIMIT 1",
                            (uid,),
                        ).fetchone()
                        if row is not None:
                            last = (row["ts"], row["x"], row["z"])
                    if last is not None:
                        last_ts, last_x, last_z = last
                        distance = math.hypot(x - last_x, z - last_z)
                        interval = 60 if distance < 3.0 else 10
                        if ts - last_ts < interval:
                            continue
                    conn.execute(
                        "INSERT INTO tracks(uid, ts, x, z, src) "
                        "VALUES(?, ?, ?, ?, 'state')",
                        (uid, ts, x, z),
                    )
                    self._state_last[uid] = (ts, x, z)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def cleanup_old(self, now=None) -> int:
        now_val = float(self.clock()) if now is None else float(now)
        cutoff = now_val - self.track_days * 86400.0
        total = 0
        with self._write_lock:
            conn = self._writer()
            while True:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    cursor = conn.execute(
                        "DELETE FROM tracks WHERE id IN ("
                        "SELECT id FROM tracks WHERE ts < ? ORDER BY ts LIMIT ?"
                        ")",
                        (cutoff, CLEANUP_CHUNK),
                    )
                    deleted = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                total += deleted
                if deleted < CLEANUP_CHUNK:
                    break
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('last_cleanup', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(int(now_val)),),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        if total:
            # Only keep valid entries in the state cache
            stale = [
                uid
                for uid, (ts, _x, _z) in self._state_last.items()
                if ts < cutoff
            ]
            for uid in stale:
                self._state_last.pop(uid, None)
        return total

    def maybe_cleanup(self, now=None) -> int:
        now_val = float(self.clock()) if now is None else float(now)
        with self._write_lock:
            conn = self._writer()
            row = conn.execute(
                "SELECT value FROM meta WHERE key='last_cleanup'"
            ).fetchone()
        last = None
        if row is not None:
            try:
                last = float(row["value"])
            except (TypeError, ValueError):
                last = None
        if last is None or now_val - last >= CLEANUP_INTERVAL:
            return self.cleanup_old(now_val)
        return 0

    # --- Reader ------------------------------------------------------------

    def _read(self, func):
        try:
            conn = self._read_conn()
            try:
                return func(conn)
            finally:
                conn.close()
        except Exception as exc:
            self.report_error(f"{type(exc).__name__}: {exc}")
            raise

    def fetch_players(self, now=None):
        now_val = float(self.clock()) if now is None else float(now)

        def query(conn):
            rows = conn.execute(
                "SELECT uid, name, first_seen, last_seen, deaths FROM players "
                "ORDER BY last_seen DESC, uid ASC"
            ).fetchall()
            aggregate = {}
            for row in conn.execute(
                "SELECT uid, COUNT(*) AS cnt, "
                "SUM(CASE WHEN end IS NOT NULL THEN end - start "
                "ELSE MAX(0, ? - start) END) AS secs, "
                "MAX(CASE WHEN end IS NULL THEN 1 ELSE 0 END) AS is_open "
                "FROM sessions GROUP BY uid",
                (int(now_val),),
            ):
                aggregate[row["uid"]] = row
            names = {}
            for row in conn.execute(
                "SELECT uid, name FROM player_names ORDER BY uid, first_ts, rowid"
            ):
                names.setdefault(row["uid"], []).append(row["name"])
            result = []
            for row in rows:
                uid = row["uid"]
                agg = aggregate.get(uid)
                names_list = names.get(uid, [])
                if not names_list and row["name"]:
                    names_list = [row["name"]]
                result.append(
                    {
                        "uid": uid,
                        "name": row["name"],
                        "names": names_list,
                        "firstSeen": row["first_seen"],
                        "lastSeen": row["last_seen"],
                        "sessions": int(agg["cnt"]) if agg is not None else 0,
                        "playSeconds": int(agg["secs"] or 0) if agg is not None else 0,
                        "deaths": int(row["deaths"] or 0),
                        "online": bool(agg["is_open"]) if agg is not None else False,
                    }
                )
            return result

        return self._read(query)

    def fetch_sessions(self, uid: str, now=None):
        now_val = float(self.clock()) if now is None else float(now)

        def query(conn):
            rows = conn.execute(
                "SELECT start, end, open FROM sessions WHERE uid=? "
                "ORDER BY start DESC, id DESC LIMIT 500",
                (uid,),
            ).fetchall()
            result = []
            for row in rows:
                start = int(row["start"])
                is_open = bool(row["open"]) or row["end"] is None
                end = None if row["end"] is None else int(row["end"])
                effective_end = int(now_val) if end is None else end
                result.append(
                    {
                        "start": start,
                        "end": end,
                        "seconds": max(0, effective_end - start),
                        "open": is_open,
                    }
                )
            return result

        return self._read(query)

    def fetch_events(
        self,
        from_ts=None,
        to_ts=None,
        uid=None,
        kinds=None,
        limit=200,
        before=None,
    ):
        def query(conn):
            clauses = []
            params = []
            if from_ts is not None:
                clauses.append("ts >= ?")
                params.append(from_ts)
            if to_ts is not None:
                clauses.append("ts <= ?")
                params.append(to_ts)
            if uid is not None:
                clauses.append("uid = ?")
                params.append(uid)
            if kinds:
                clauses.append("kind IN (" + ",".join("?" for _ in kinds) + ")")
                params.extend(kinds)
            if before is not None:
                clauses.append("id < ?")
                params.append(before)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            params.append(limit)
            rows = conn.execute(
                "SELECT id, ts, kind, code, params, uid, name, x, z, text, "
                "other_uid, other_name, count FROM events"
                + where
                + " ORDER BY ts DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
            return [
                {
                    "id": int(row["id"]),
                    "ts": int(row["ts"]),
                    "kind": row["kind"],
                    "code": row["code"] or "legacy",
                    "params": decode_params(row["params"]),
                    "uid": row["uid"],
                    "name": row["name"],
                    "x": row["x"],
                    "z": row["z"],
                    "text": row["text"],
                    "other_uid": row["other_uid"],
                    "other_name": row["other_name"],
                    "count": row["count"],
                }
                for row in rows
            ]

        return self._read(query)

    def fetch_tracks(self, from_ts, to_ts, uids=None):
        def query(conn):
            if uids:
                target_uids = list(uids)
            else:
                target_uids = [
                    row["uid"]
                    for row in conn.execute(
                        "SELECT DISTINCT uid FROM tracks WHERE ts >= ? AND ts <= ? "
                        "ORDER BY uid",
                        (from_ts, to_ts),
                    )
                ]
            tracks = []
            for uid in target_uids:
                count_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM tracks WHERE uid=? AND ts >= ? AND ts <= ?",
                    (uid, from_ts, to_ts),
                ).fetchone()
                count = int(count_row["cnt"])
                if count == 0:
                    continue
                sessions = conn.execute(
                    "SELECT id, start, end FROM sessions WHERE uid=? AND start <= ? "
                    "AND (end IS NULL OR end >= ?) ORDER BY start ASC",
                    (uid, to_ts, from_ts),
                ).fetchall()
                session_ends = sorted(
                    int(s["end"]) for s in sessions if s["end"] is not None
                )
                name_row = conn.execute(
                    "SELECT name FROM players WHERE uid=?", (uid,)
                ).fetchone()
                name = name_row["name"] if name_row is not None else ""
                if count <= TRACK_MAX_POINTS:
                    selected = None
                else:
                    selected = set(
                        int(i * (count - 1) / (TRACK_MAX_POINTS - 1))
                        for i in range(TRACK_MAX_POINTS)
                    )
                points = []
                pending_break = False
                prev_ts = None
                prev_sid = None
                session_index = 0
                rows = conn.execute(
                    "SELECT id, ts, x, z FROM tracks WHERE uid=? AND ts >= ? "
                    "AND ts <= ? ORDER BY ts ASC, id ASC",
                    (uid, from_ts, to_ts),
                )
                index = 0
                for row in rows:
                    ts = int(row["ts"])
                    while session_index < len(sessions):
                        s = sessions[session_index]
                        if s["end"] is not None and int(s["end"]) < ts:
                            session_index += 1
                            continue
                        break
                    sid = None
                    if session_index < len(sessions):
                        s = sessions[session_index]
                        if int(s["start"]) <= ts and (
                            s["end"] is None or ts <= int(s["end"])
                        ):
                            sid = int(s["id"])
                    row_break = False
                    if index > 0:
                        if ts - prev_ts > GAP_SECONDS:
                            row_break = True
                        elif prev_sid != sid:
                            if prev_sid is not None:
                                row_break = True
                            elif sid is not None:
                                if any(prev_ts < end <= ts for end in session_ends):
                                    row_break = True
                    if row_break:
                        pending_break = True
                    if selected is None or index in selected:
                        if points and pending_break:
                            points.append(None)
                        points.append(
                            [
                                ts,
                                round(float(row["x"]), 1),
                                round(float(row["z"]), 1),
                            ]
                        )
                        pending_break = False
                    prev_ts = ts
                    prev_sid = sid
                    index += 1
                tracks.append({"uid": uid, "name": name, "points": points})
            return tracks

        return self._read(query)

    def _load_structures(self):
        path = self.colony_dir / "structures.json"
        try:
            st = path.stat()
            raw = path.read_bytes()
        except FileNotFoundError:
            return None, []
        except OSError as exc:
            self.report_error(f"structures.json: {exc}")
            return None, []
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            self.report_error(f"structures.json: {exc}")
            return None, []
        if not isinstance(data, dict):
            return None, []
        if data.get("complete") == 0 or data.get("complete") is False:
            return None, []
        items = data.get("items")
        if not isinstance(items, list):
            return None, []
        structures = []
        for item in items:
            if not isinstance(item, dict):
                continue
            typ = item.get("type")
            x = item.get("x")
            z = item.get("z")
            if not isinstance(typ, str) or not typ:
                continue
            if not (_is_number(x) and _is_number(z)):
                continue
            structures.append({"type": typ, "x": float(x), "z": float(z)})
        return int(st.st_mtime), structures

    def fetch_builds(self):
        scanned, structures = self._load_structures()

        def query(conn):
            scan_structures = [
                {
                    "type": structure["type"],
                    "key": build_type_key(structure["type"]),
                    "x": structure["x"],
                    "z": structure["z"],
                }
                for structure in structures
            ]

            event_rows = conn.execute(
                "SELECT id, ts, uid, name, x, z, obj_type, placed FROM events "
                "WHERE kind='build' AND obj_type IS NOT NULL "
                "AND x IS NOT NULL AND z IS NOT NULL ORDER BY ts ASC, id ASC"
            ).fetchall()
            events = []
            for row in event_rows:
                obj_type = row["obj_type"]
                norm = normalized_structure_type(obj_type)
                if not is_scan_structure_type(norm):
                    continue
                events.append(
                    {
                        "id": int(row["id"]),
                        "ts": int(row["ts"]),
                        "uid": row["uid"],
                        "name": row["name"],
                        "x": float(row["x"]),
                        "z": float(row["z"]),
                        "obj_type": obj_type,
                        "norm": norm,
                        "key": build_type_key(obj_type),
                        "placed": bool(row["placed"]),
                    }
                )

            unbuild_rows = conn.execute(
                "SELECT id, ts, x, z, obj_type FROM events "
                "WHERE kind='unbuild' AND obj_type IS NOT NULL "
                "AND x IS NOT NULL AND z IS NOT NULL ORDER BY ts ASC, id ASC"
            ).fetchall()
            unbuilds = []
            for row in unbuild_rows:
                norm = normalized_structure_type(row["obj_type"])
                if not is_scan_structure_type(norm):
                    continue
                unbuilds.append(
                    {
                        "ts": int(row["ts"]),
                        "x": float(row["x"]),
                        "z": float(row["z"]),
                        "key": build_type_key(row["obj_type"]),
                    }
                )

            # Grid for pairs within the 8 m radius
            cell_size = 8.0
            events_grid = {}
            for event_index, event in enumerate(events):
                cx = _cell(event["x"], cell_size)
                cz = _cell(event["z"], cell_size)
                events_grid.setdefault((event["key"], cx, cz), []).append(
                    event_index
                )
            structures_grid = {}
            for s_index, structure in enumerate(scan_structures):
                cx = _cell(structure["x"], cell_size)
                cz = _cell(structure["z"], cell_size)
                structures_grid.setdefault((structure["key"], cx, cz), []).append(
                    s_index
                )

            used_structures = set()
            used_events = set()
            match_for_structure = {}
            neighbor_offsets = (
                (-1, -1),
                (-1, 0),
                (-1, 1),
                (0, -1),
                (0, 0),
                (0, 1),
                (1, -1),
                (1, 0),
                (1, 1),
            )

            def assign_events(use_placed):
                pairs = []
                for s_index, structure in enumerate(scan_structures):
                    if s_index in used_structures:
                        continue
                    cx = _cell(structure["x"], cell_size)
                    cz = _cell(structure["z"], cell_size)
                    for dx, dz in neighbor_offsets:
                        bucket = events_grid.get(
                            (structure["key"], cx + dx, cz + dz)
                        )
                        if not bucket:
                            continue
                        for e_index in bucket:
                            if e_index in used_events:
                                continue
                            event = events[e_index]
                            if event["placed"] != use_placed:
                                continue
                            distance = math.hypot(
                                event["x"] - structure["x"],
                                event["z"] - structure["z"],
                            )
                            if distance <= 8.0:
                                pairs.append(
                                    (event["ts"], distance, s_index, e_index)
                                )
                pairs.sort()
                for _ts, _distance, s_index, e_index in pairs:
                    if s_index in used_structures or e_index in used_events:
                        continue
                    used_structures.add(s_index)
                    used_events.add(e_index)
                    match_for_structure[s_index] = e_index

            assign_events(True)
            assign_events(False)

            remaining = []
            for e_index, event in enumerate(events):
                if e_index in used_events:
                    continue
                cx = _cell(event["x"], cell_size)
                cz = _cell(event["z"], cell_size)
                near_structure = False
                for dx, dz in neighbor_offsets:
                    bucket = structures_grid.get((event["key"], cx + dx, cz + dz))
                    if not bucket:
                        continue
                    for s_index in bucket:
                        structure = scan_structures[s_index]
                        if (
                            math.hypot(
                                event["x"] - structure["x"],
                                event["z"] - structure["z"],
                            )
                            <= 8.0
                        ):
                            near_structure = True
                            break
                    if near_structure:
                        break
                if near_structure and (
                    (scanned is not None and event["ts"] <= scanned)
                    or not event["placed"]
                ):
                    continue
                remaining.append(event)

            groups = []
            group_grid = {}
            for event in remaining:
                key = event["key"]
                uid = event["uid"]
                cx = _cell(event["x"], cell_size)
                cz = _cell(event["z"], cell_size)
                found_group = None
                for dx, dz in neighbor_offsets:
                    bucket = group_grid.get(
                        (key, uid, cx + dx, cz + dz)
                    )
                    if not bucket:
                        continue
                    for group_index, px, pz in bucket:
                        if (
                            math.hypot(event["x"] - px, event["z"] - pz)
                            <= 8.0
                        ):
                            found_group = group_index
                            break
                    if found_group is not None:
                        break
                if found_group is None:
                    found_group = len(groups)
                    groups.append(
                        {
                            "key": key,
                            "type": event["norm"],
                            "uid": uid,
                            "name": event["name"],
                            "builtAt": event["ts"],
                            "x": event["x"],
                            "z": event["z"],
                            "points": [(event["x"], event["z"])],
                        }
                    )
                else:
                    group = groups[found_group]
                    group["points"].append((event["x"], event["z"]))
                    if event["ts"] < group["builtAt"]:
                        group["builtAt"] = event["ts"]
                group_grid.setdefault((key, uid, cx, cz), []).append(
                    (found_group, event["x"], event["z"])
                )

            unbuild_grid = {}
            for unbuild in unbuilds:
                cx = _cell(unbuild["x"], cell_size)
                cz = _cell(unbuild["z"], cell_size)
                unbuild_grid.setdefault((unbuild["key"], cx, cz), []).append(
                    unbuild
                )

            # Grid for the 40 m protection rule
            protection_size = 40.0
            protection_grid = {}
            for structure in scan_structures:
                if not is_protection_type(structure["type"]):
                    continue
                cx = _cell(structure["x"], protection_size)
                cz = _cell(structure["z"], protection_size)
                protection_grid.setdefault((cx, cz), []).append(structure)

            def has_nearby_protection(x, z):
                cx = _cell(x, protection_size)
                cz = _cell(z, protection_size)
                for dx, dz in neighbor_offsets:
                    bucket = protection_grid.get((cx + dx, cz + dz))
                    if not bucket:
                        continue
                    for structure in bucket:
                        if (
                            math.hypot(
                                structure["x"] - x, structure["z"] - z
                            )
                            <= 40.0
                        ):
                            return True
                return False

            result = []
            for s_index, structure in enumerate(scan_structures):
                typ = structure["type"]
                matched = s_index in match_for_structure
                loot = (
                    not matched
                    and is_tent_or_container(typ)
                    and not has_nearby_protection(
                        structure["x"], structure["z"]
                    )
                )
                entry = {
                    "type": typ,
                        "x": structure["x"],
                    "z": structure["z"],
                    "owner_uid": None,
                    "owner_name": None,
                    "builtAt": None,
                    "status": "present",
                    "loot": bool(loot),
                }
                if matched:
                    event = events[match_for_structure[s_index]]
                    entry["owner_uid"] = event["uid"]
                    entry["owner_name"] = event["name"]
                    entry["builtAt"] = event["ts"]
                result.append(entry)

            for group in groups:
                built_at = group["builtAt"]
                status = (
                    "gone"
                    if scanned is not None and scanned > built_at
                    else "unknown"
                )
                key = group["key"]
                if unbuild_grid:
                    for px, pz in group["points"]:
                        cx = _cell(px, cell_size)
                        cz = _cell(pz, cell_size)
                        found_unbuild = False
                        for dx, dz in neighbor_offsets:
                            bucket = unbuild_grid.get((key, cx + dx, cz + dz))
                            if not bucket:
                                continue
                            for unbuild in bucket:
                                if unbuild["ts"] <= built_at:
                                    continue
                                if (
                                    math.hypot(
                                        unbuild["x"] - px,
                                        unbuild["z"] - pz,
                                    )
                                    <= 8.0
                                ):
                                    found_unbuild = True
                                    break
                            if found_unbuild:
                                break
                        if found_unbuild:
                            status = "gone"
                            break
                result.append(
                    {
                        "type": group["type"],
                        "x": group["x"],
                        "z": group["z"],
                        "owner_uid": group["uid"],
                        "owner_name": group["name"],
                        "builtAt": built_at,
                        "status": status,
                        "loot": False,
                    }
                )
            return {"scannedAt": scanned, "structures": result}

        return self._read(query)
