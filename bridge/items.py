#!/usr/bin/env python3
"""Item lists for the bridge, read from the mission files."""

from __future__ import annotations

import threading
import xml.etree.ElementTree as ET
from pathlib import Path

OMIT_PREFIXES = ("land_", "animal_", "zmb")

OMIT_WORDS = ("wreck",)

STATIC_NAMES = (
    "bonfire",
    "christmastree",
    "fence",
    "watchtower",
    "fireplacefirebarrel",
    "contaminatedarea_dynamic",
    "undergroundstashsnow",
)

VEHICLE_PREFIXES = (
    "boat_",
    "civiliansedan",
    "hatchback_",
    "motorbike_",
    "offroadhatchback",
    "offroad_0",
    "sedan_0",
    "truck_0",
)

ANIMAL_NAMES = ("deadfox", "deadlizard")


def derive_category(name):
    n = name.lower()
    if n.startswith(OMIT_PREFIXES):
        return None
    if n.startswith("static"):
        return None
    if n in STATIC_NAMES:
        return None
    if any(w in n for w in OMIT_WORDS):
        return None
    if n.startswith(VEHICLE_PREFIXES):
        return None
    if n in ANIMAL_NAMES:
        return None
    if any(
        k in n
        for k in (
            "pants",
            "jacket",
            "hood",
            "hat",
            "ghillie",
            "nbcpack",
            "carrier",
            "crookednose",
        )
    ):
        return "clothes"
    if any(
        k in n
        for k in (
            "meat",
            "steak",
            "trout",
            "pollock",
            "caviar",
            "mushroom",
            "easteregg",
        )
    ):
        return "food"
    if n.startswith("sks"):
        return "weapons"
    if "pelt" in n:
        return "lootdispatch"
    if any(k in n for k in ("bottle", "briefcase", "keys")):
        return "containers"
    if any(k in n for k in ("broom", "cauldron", "worm")):
        return "tools"
    return "misc"


def _parse_xml(path: Path):
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw[:4] in (
        b"\x00<\x00?",
        b"<\x00?\x00",
    ):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig")
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ValueError("XML entities are not allowed")
    return ET.fromstring(text)


def _parse_types(path: Path):
    root = _parse_xml(path)
    items = []
    for elem in root.findall("type"):
        name = (elem.get("name") or "").strip()
        if not name:
            continue
        low = name.lower()
        if low.startswith(OMIT_PREFIXES):
            continue
        cat_elem = elem.find("category")
        if cat_elem is not None and cat_elem.get("name"):
            category = cat_elem.get("name").strip()
        else:
            category = derive_category(name)
            if category is None:
                continue
        if not category:
            continue
        items.append({"name": name, "category": category})
    return items


class ItemsCache:
    def __init__(self, mission_dir=None):
        self.mission_dir = Path(mission_dir) if mission_dir else None
        self.lock = threading.Lock()
        self._signature = None
        self._items = []

    def _safe_path(self, *parts):
        if self.mission_dir is None:
            return None
        try:
            root = self.mission_dir.resolve()
            candidate = root.joinpath(*parts).resolve()
        except (OSError, TypeError, ValueError):
            return None
        if candidate != root and root not in candidate.parents:
            return None
        return candidate

    def _types_paths(self):
        if self.mission_dir is None:
            return [], None
        economy = self._safe_path("cfgeconomycore.xml")
        base = self._safe_path("db", "types.xml")
        paths = []
        if base is not None:
            paths.append(base)
        if economy is not None and economy.is_file():
            try:
                root = _parse_xml(economy)
            except (OSError, ValueError, ET.ParseError):
                root = None
            if root is not None:
                for ce in root.iter("ce"):
                    folder = ce.get("folder")
                    if folder is None:
                        folder = ""
                    if not isinstance(folder, str):
                        continue
                    for file_elem in ce.findall("file"):
                        if (file_elem.get("type") or "").strip() != "types":
                            continue
                        name = (file_elem.get("name") or "").strip()
                        if not name:
                            continue
                        candidate = self._safe_path(folder, name)
                        if candidate is not None and candidate not in paths:
                            paths.append(candidate)
        return paths, economy

    @staticmethod
    def _stat_key(path):
        if path is None:
            return None
        try:
            st = path.stat()
            return (str(path), st.st_mtime_ns, st.st_size)
        except OSError:
            return (str(path), None, None)

    def _signature_for(self):
        paths, economy = self._types_paths()
        return (
            self._stat_key(economy),
            tuple(self._stat_key(path) for path in paths),
        )

    def get(self):
        with self.lock:
            signature = self._signature_for()
            if signature == self._signature:
                return [dict(item) for item in self._items]
            paths, _economy = self._types_paths()
            by_name = {}
            for path in paths:
                if path is None:
                    continue
                try:
                    parsed = _parse_types(path)
                except (OSError, ValueError, ET.ParseError):
                    continue
                for item in parsed:
                    if item["name"] not in by_name:
                        by_name[item["name"]] = item
            items = sorted(
                by_name.values(),
                key=lambda item: (item["name"].lower(), item["name"]),
            )
            self._signature = signature
            self._items = items
            return [dict(item) for item in items]
