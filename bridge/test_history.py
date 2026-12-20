import contextlib
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import bridge  # noqa: E402
import history  # noqa: E402

TOKEN = "test-token-history"


def ts_utc(year, month, day, hour, minute, second):
    return int(
        datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc).timestamp()
    )


def write_adm(path: Path, date_text: str, time_text: str, lines):
    body = (
        "\n"
        + "*" * 78
        + "\n"
        + f"AdminLog started on {date_text} at {time_text}\n"
        + "".join(line + "\n" for line in lines)
    )
    path.write_text(body, encoding="utf-8")


def create_old_database(path: Path):
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE players (
                uid TEXT PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                first_seen INTEGER,
                last_seen INTEGER,
                deaths INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE player_names (
                uid TEXT NOT NULL,
                name TEXT NOT NULL,
                first_ts INTEGER NOT NULL,
                PRIMARY KEY (uid, name)
            );
            CREATE INDEX idx_player_names_uid ON player_names(uid, first_ts);
            CREATE TABLE sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT NOT NULL,
                start INTEGER NOT NULL,
                end INTEGER,
                open INTEGER NOT NULL DEFAULT 1,
                file TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX idx_sessions_uid_start ON sessions(uid, start DESC);
            CREATE INDEX idx_sessions_file_open ON sessions(file, open);
            CREATE TABLE tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT NOT NULL,
                ts INTEGER NOT NULL,
                x REAL NOT NULL,
                z REAL NOT NULL,
                src TEXT NOT NULL
            );
            CREATE INDEX idx_tracks_uid_ts ON tracks(uid, ts);
            CREATE INDEX idx_tracks_ts ON tracks(ts);
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                kind TEXT NOT NULL,
                uid TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                x REAL,
                z REAL,
                text TEXT NOT NULL DEFAULT '',
                other_uid TEXT,
                other_name TEXT,
                count INTEGER,
                obj_type TEXT,
                placed INTEGER NOT NULL DEFAULT 0,
                last_ts INTEGER,
                file TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX idx_events_ts_id ON events(ts DESC, id DESC);
            CREATE INDEX idx_events_uid_ts ON events(uid, ts DESC);
            CREATE INDEX idx_events_uid_id ON events(uid, id DESC);
            CREATE INDEX idx_events_kind_ts ON events(kind, ts DESC);
            CREATE INDEX idx_events_uid_kind_ts ON events(uid, kind, ts DESC);
            CREATE TABLE adm_files (
                name TEXT PRIMARY KEY,
                offset INTEGER NOT NULL DEFAULT 0,
                base_date TEXT,
                cur_date TEXT,
                last_tod INTEGER,
                last_ts INTEGER
            );
            """
        )
        conn.execute("PRAGMA user_version=0")
        conn.commit()
    finally:
        conn.close()


class HistoryTestBase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.colony = self.root / "colony"
        self.colony.mkdir()
        self.adm = self.root / "adm"
        self.adm.mkdir()
        self.db_path = self.root / "history.db"
        self.histories = []

    def tearDown(self):
        for hist in self.histories:
            try:
                hist.stop()
            except Exception:
                pass
        self.tempdir.cleanup()

    def make_history(self, track_days=30, start=False):
        hist = history.History(
            self.db_path,
            self.colony,
            adm_dir=self.adm,
            track_days=track_days,
            reporter=history.Reporter(stream=io.StringIO()),
            timezone="UTC",
        )
        self.histories.append(hist)
        if start:
            hist.start()
        return hist


class ParserTests(unittest.TestCase):
    def parse(self, line):
        rec = history.parse_adm_record(line)
        self.assertIsNotNone(rec, line)
        return rec

    def test_connection_and_status_messages(self):
        rec = self.parse('Player "Alice" (id=uidA=) is connected')
        self.assertEqual(rec["uid"], "uidA=")
        self.assertEqual(rec["name"], "Alice")
        self.assertEqual(rec["kind"], "connect")
        self.assertEqual(rec["code"], "connected")
        self.assertEqual(rec["text"], "connected")
        self.assertFalse(rec["has_pos"])

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<10.5, 20.5, 1.5>) has been disconnected'
        )
        self.assertEqual(rec["kind"], "disconnect")
        self.assertEqual(rec["code"], "disconnected")
        self.assertEqual(rec["text"], "disconnected")
        self.assertEqual((rec["x"], rec["z"]), (10.5, 20.5))

        rec = self.parse('Player "Alice" (id=uidA= pos=<1, 2, 3>) is unconscious')
        self.assertEqual(rec["kind"], "unconscious")
        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<1, 2, 3>) regained consciousness'
        )
        self.assertEqual(rec["kind"], "conscious")

        rec = self.parse(
            'Player "Alice" (id=uidA=) is connecting'
        )
        self.assertFalse(rec["event"])

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<1, 2, 3>) performed EmoteSitA'
        )
        self.assertFalse(rec["event"])
        self.assertEqual((rec["x"], rec["z"]), (1.0, 2.0))

    def test_death_and_kill_messages(self):
        rec = self.parse(
            'Player "Alice" (DEAD) (id=uidA= pos=<1, 2, 3>) died. '
            "Stats> Water: 10 Energy: 20 Bleed sources: 0"
        )
        self.assertEqual(rec["kind"], "death")
        self.assertEqual(rec["code"], "died")
        self.assertEqual(rec["text"], "died")
        self.assertEqual(rec["name"], "Alice")

        for suffix in (
            "drowned. Stats> Water: 1 Energy: 2 Bleed sources: 0",
            "has drowned while unconscious",
            "bled out",
            "committed suicide",
            "killed by ZmbM_HermitSkinny_Beige",
        ):
            with self.subTest(suffix=suffix):
                rec = self.parse(
                    f'Player "Alice" (id=uidA= pos=<1, 2, 3>) {suffix}'
                )
                self.assertEqual(rec["kind"], "death")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<100, 200, 5>) killed by '
            'Player "Killer" (id=uidK= pos=<110, 205, 5>) with AKM from '
            "12.345 meters "
        )
        self.assertEqual(rec["kind"], "kill")
        self.assertEqual(rec["code"], "killed_by_player")
        self.assertEqual(rec["params"], {"weapon": "AKM", "distance": 12})
        self.assertEqual(rec["uid"], "uidV=")
        self.assertEqual(rec["other_uid"], "uidK=")
        self.assertEqual(rec["other_name"], "Killer")
        self.assertEqual(rec["text"], "killed by AKM from 12 m")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>) killed by '
            'Player "Bob" (id=uidD=) (Motorbike_2_Blue)'
        )
        self.assertEqual(rec["kind"], "kill")
        self.assertEqual(rec["code"], "killed_by_player")
        self.assertEqual(rec["params"], {"weapon": "Motorbike_2_Blue"})
        self.assertEqual(rec["text"], "killed by Motorbike_2_Blue")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>) killed by '
            'Player "Killer" (id=uidK=) with (MeleeFist)'
        )
        self.assertEqual(rec["kind"], "kill")
        self.assertEqual(rec["code"], "killed_by_player")
        self.assertEqual(rec["params"], {"weapon": "MeleeFist"})
        self.assertEqual(rec["text"], "killed by MeleeFist")

    def test_hit_messages(self):
        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>)[HP: 90] hit by '
            'Player "Killer" (id=uidK= pos=<4, 5, 6>) into Torso(1) for '
            "12.5 damage (MeleeFists) with Fists"
        )
        self.assertEqual(rec["kind"], "hit_player")
        self.assertEqual(rec["other_uid"], "uidK=")
        self.assertEqual(rec["other_name"], "Killer")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>)[HP: 90] hit by '
            'Player "Bob" (id=uidK=) with TransportHit (Motorbike_2_Blue)'
        )
        self.assertEqual(rec["kind"], "hit_player")
        self.assertEqual(rec["other_name"], "Bob")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>)[HP: 90] hit by '
            "Infected into LeftLeg(8) for 5.85 damage (MeleeInfected)"
        )
        self.assertEqual(rec["kind"], "hit_infected")
        self.assertEqual(rec["count"], 1)

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>)[HP: 90] hit by '
            "Infected into Torso(1) for 6 damage (Dummy_Light)"
        )
        self.assertEqual(rec["kind"], "hit_infected")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>)[HP: 90] hit by '
            "FallDamageHealth"
        )
        self.assertEqual(rec["kind"], "hit_other")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>)[HP: 90] hit by '
            "Fireplace with FireDamage"
        )
        self.assertEqual(rec["kind"], "hit_other")

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>)[HP: 90] hit by '
            "explosion (Landmine)"
        )
        self.assertEqual(rec["kind"], "hit_other")

    def test_build_and_unbuild_messages(self):
        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) placed '
            "Fence Kit<FenceKit>"
        )
        self.assertEqual(rec["kind"], "build")
        self.assertEqual(rec["code"], "placed")
        self.assertEqual(rec["params"], {"object": "FenceKit"})
        self.assertEqual(rec["obj_type"], "FenceKit")
        self.assertEqual(rec["text"], "placed FenceKit")
        self.assertTrue(rec["is_placed"])

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>)Built wall_low on '
            "Fence with Hammer"
        )
        self.assertEqual(rec["kind"], "build")
        self.assertEqual(rec["code"], "built")
        self.assertEqual(rec["params"], {"object": "Fence", "part": "wall_low"})
        self.assertEqual(rec["obj_type"], "Fence")
        self.assertEqual(rec["text"], "built wall_low on Fence")
        self.assertFalse(rec["is_placed"])

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) Dismantled wall_low '
            "from Fence with Hammer"
        )
        self.assertEqual(rec["kind"], "unbuild")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) destroyed Fence '
            "with Hammer"
        )
        self.assertEqual(rec["kind"], "unbuild")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) folded Large Tent'
        )
        self.assertEqual(rec["kind"], "unbuild")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) packed Large Tent '
            "with Hands "
        )
        self.assertEqual(rec["kind"], "unbuild")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) has raised '
            "Flag_DayZ on TerritoryFlag at <1 2 3>"
        )
        self.assertEqual(rec["kind"], "build")
        self.assertEqual(rec["obj_type"], "TerritoryFlag")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) has lowered '
            "Flag_DayZ on TerritoryFlag at <1 2 3>"
        )
        self.assertEqual(rec["kind"], "unbuild")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<100, 200, 5>) placed '
            "Nameless Object<HescoBox>"
        )
        self.assertEqual(rec["kind"], "build")
        self.assertEqual(rec["code"], "placed")
        self.assertEqual(rec["obj_type"], "HescoBox")
        self.assertEqual(rec["params"], {"object": "HescoBox"})

    def test_second_player_and_no_space_messages(self):
        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<10, 20, 3>)Player "Alice" '
            "(id=uidA= pos=<10, 20, 3>) Mounted BarbedWire on Fence"
        )
        self.assertEqual(rec["uid"], "uidA=")
        self.assertEqual(rec["name"], "Alice")
        self.assertEqual(rec["kind"], "build")
        self.assertEqual(rec["obj_type"], "BarbedWire")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<10, 20, 3>)Player "Alice" '
            "(id=uidA= pos=<10, 20, 3>) Unmounted BarbedWire from Fence"
        )
        self.assertEqual(rec["uid"], "uidA=")
        self.assertEqual(rec["kind"], "unbuild")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<10, 20, 3>)Player "Alice" '
            "(id=uidA= pos=<10, 20, 3>) Dug in object at position <1 2 3>"
        )
        self.assertEqual(rec["uid"], "uidA=")
        self.assertEqual(rec["kind"], "build")
        self.assertEqual(rec["obj_type"], "UndergroundStash")

    def test_base_object_for_variants(self):
        cases = {
            "MediumTent_Orange": "MediumTent",
            "MediumTent_Green": "MediumTent",
            "LargeTent_Blue": "LargeTent",
            "CarTent_Red": "CarTent",
            "PartyTent_Lunapark": "PartyTent",
            "Barrel_Blue": "Barrel_ColorBase",
            "Barrel_Orange": "Barrel_ColorBase",
            "UndergroundStashSnow": "UndergroundStash",
            "ShelterFabric": "ShelterBase",
            "Fence_Weird": "Fence",
            "UnknownType": "UnknownType",
        }
        for typ, expected in cases.items():
            with self.subTest(typ=typ):
                self.assertEqual(history.base_object(typ), expected)

    def test_unknown_and_teleport_messages(self):
        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<10, 20, 3>) was teleported from: '
            "<1, 2, 3> to: <100, 200, 3>. Reason: test"
        )
        self.assertEqual(rec["kind"], "other")
        self.assertEqual(rec["code"], "teleported")
        self.assertEqual(rec["text"], "teleported")
        self.assertEqual(rec["uid"], "uidA=")

        rec = self.parse(
            'Player "Alice" (id=uidA= pos=<10, 20, 3>) something completely new'
        )
        self.assertEqual(rec["kind"], "other")
        self.assertEqual(rec["code"], "unknown")
        self.assertEqual(rec["uid"], "uidA=")
        self.assertEqual(rec["text"], "unknown event")

    def test_hostile_player_names(self):
        rec = self.parse(
            'Player "Bad"Name [Admin] pos=<9, 9, 9>" '
            '(id=uidReal= pos=<42, 43, 44>) is connected'
        )
        self.assertEqual(rec["uid"], "uidReal=")
        self.assertEqual(rec["name"], 'Bad"Name [Admin] pos=<9, 9, 9>')
        self.assertEqual((rec["x"], rec["z"]), (42.0, 43.0))

        rec = self.parse(
            'Player "Evil" (id=FAKE= pos=<1, 2, 3>) is connected" '
            "(id=REAL= pos=<42, 43, 44>) is connected"
        )
        self.assertEqual(rec["uid"], "REAL=")
        self.assertEqual(
            rec["name"],
            'Evil" (id=FAKE= pos=<1, 2, 3>) is connected',
        )
        self.assertEqual(rec["kind"], "connect")
        self.assertEqual((rec["x"], rec["z"]), (42.0, 43.0))

        rec = self.parse(
            'Player "Victim" (id=uidV= pos=<1, 2, 3>) killed by '
            'Player "Killer" (id=FAKE= pos=<9, 9, 9>) killed by '
            'Player "Killer" (id=uidK= pos=<4, 5, 6>) with AKM '
            "from 5 meters "
        )
        self.assertEqual(rec["uid"], "uidV=")
        self.assertEqual(rec["other_uid"], "uidK=")
        self.assertEqual(
            rec["other_name"],
            'Killer" (id=FAKE= pos=<9, 9, 9>) killed by Player "Killer',
        )


class ImporterTests(HistoryTestBase):
    def test_midnight_date_rollover(self):
        adm = self.adm / "DayZServer_2026-12-19_23-50-00.ADM"
        write_adm(
            adm,
            "2026-12-19",
            "23:50:00",
            [
                '23:59:50 | Player "Alice" (id=uidA= pos=<1, 2, 3>) is connected',
                '00:00:10 | Player "Alice" (id=uidA= pos=<1, 2, 3>) has been disconnected',
            ],
        )
        hist = self.make_history()
        hist.poll_adm()
        events = hist.fetch_events(uid="uidA=")
        self.assertEqual([e["kind"] for e in events], ["disconnect", "connect"])
        self.assertEqual(events[0]["ts"], ts_utc(2026, 12, 20, 0, 0, 10))
        self.assertEqual(events[1]["ts"], ts_utc(2026, 12, 19, 23, 59, 50))
        tracks = hist.fetch_tracks(
            ts_utc(2026, 12, 19, 23, 0, 0),
            ts_utc(2026, 12, 20, 1, 0, 0),
            ["uidA="],
        )
        self.assertEqual(len(tracks), 1)
        self.assertEqual(
            [p[0] for p in tracks[0]["points"]],
            [
                ts_utc(2026, 12, 19, 23, 59, 50),
                ts_utc(2026, 12, 20, 0, 0, 10),
            ],
        )

    def test_resume_after_restart_without_duplicates_and_half_line(self):
        adm = self.adm / "DayZServer_2026-12-19_10-00-00.ADM"
        header = (
            "\n" + "*" * 78 + "\nAdminLog started on 2026-12-19 at 10:00:00\n"
        )
        first = (
            '10:00:05 | Player "Alice" (id=uidA= pos=<1, 2, 3>) is connected\n'
        )
        half = (
            '10:01:00 | Player "Alice" (id=uidA= pos=<2, 3, 4>) '
            "has been disconnected"
        )
        adm.write_text(header + first + half, encoding="utf-8")

        hist = self.make_history()
        hist.poll_adm()
        events = hist.fetch_events(uid="uidA=")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "connect")
        hist.stop()

        with open(adm, "a", encoding="utf-8") as fh:
            fh.write("\n")
        hist2 = self.make_history()
        hist2.poll_adm()
        hist2.poll_adm()
        events = hist2.fetch_events(uid="uidA=")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["kind"], "disconnect")
        self.assertEqual(events[0]["ts"], ts_utc(2026, 12, 19, 10, 1, 0))
        hist2.stop()

        with open(adm, "a", encoding="utf-8") as fh:
            fh.write(
                '10:02:00 | Player "Alice" (id=uidA= pos=<3, 4, 5>) is connected\n'
            )
        hist3 = self.make_history()
        hist3.poll_adm()
        events = hist3.fetch_events(uid="uidA=")
        self.assertEqual(len(events), 3)
        self.assertEqual(
            [e["kind"] for e in events],
            ["connect", "disconnect", "connect"],
        )
        tracks = hist3.fetch_tracks(
            ts_utc(2026, 12, 19, 9, 0, 0),
            ts_utc(2026, 12, 19, 12, 0, 0),
            ["uidA="],
        )
        self.assertEqual(
            [p for p in tracks[0]["points"] if p is not None],
            [
                [ts_utc(2026, 12, 19, 10, 0, 5), 1.0, 2.0],
                [ts_utc(2026, 12, 19, 10, 1, 0), 2.0, 3.0],
                [ts_utc(2026, 12, 19, 10, 2, 0), 3.0, 4.0],
            ],
        )
        self.assertIn(None, tracks[0]["points"])

    def test_sessions_and_server_restart(self):
        write_adm(
            self.adm / "DayZServer_2026-12-19_10-00-00.ADM",
            "2026-12-19",
            "10:00:00",
            [
                '10:00:05 | Player "Alice" (id=uidA= pos=<1, 2, 3>) is connected',
                '10:00:10 | Player "Alice" (id=uidA= pos=<1, 2, 3>)[HP: 90] '
                "hit by Infected into Torso(1) for 5 damage (MeleeInfected)",
            ],
        )
        write_adm(
            self.adm / "DayZServer_2026-12-19_11-00-00.ADM",
            "2026-12-19",
            "11:00:00",
            [
                '11:00:05 | Player "Bob" (id=uidB= pos=<1, 2, 3>) is connected',
                '11:00:20 | Player "Alice" (id=uidA= pos=<1, 2, 3>) is connected',
                '11:00:30 | Player "Alice" (id=uidA= pos=<1, 2, 3>) has been disconnected',
                '11:00:40 | Player "Bob" (id=uidB= pos=<1, 2, 3>) is connected',
            ],
        )
        hist = self.make_history()
        hist.poll_adm()
        a_sessions = hist.fetch_sessions("uidA=")
        self.assertEqual(len(a_sessions), 2)
        self.assertEqual(a_sessions[0]["start"], ts_utc(2026, 12, 19, 11, 0, 20))
        self.assertEqual(a_sessions[0]["end"], ts_utc(2026, 12, 19, 11, 0, 30))
        self.assertFalse(a_sessions[0]["open"])
        self.assertEqual(a_sessions[0]["seconds"], 10)
        self.assertEqual(a_sessions[1]["start"], ts_utc(2026, 12, 19, 10, 0, 5))
        self.assertEqual(a_sessions[1]["end"], ts_utc(2026, 12, 19, 10, 0, 10))
        self.assertFalse(a_sessions[1]["open"])
        self.assertEqual(a_sessions[1]["seconds"], 5)

        b_sessions = hist.fetch_sessions("uidB=")
        self.assertEqual(len(b_sessions), 2)
        self.assertTrue(b_sessions[0]["open"])
        self.assertIsNone(b_sessions[0]["end"])
        self.assertEqual(b_sessions[0]["start"], ts_utc(2026, 12, 19, 11, 0, 40))
        self.assertFalse(b_sessions[1]["open"])
        self.assertEqual(b_sessions[1]["end"], ts_utc(2026, 12, 19, 11, 0, 40))

        now = ts_utc(2026, 12, 19, 11, 1, 0)
        players = hist.fetch_players(now=now)
        by_uid = {p["uid"]: p for p in players}
        self.assertTrue(by_uid["uidB="]["online"])
        self.assertFalse(by_uid["uidA="]["online"])
        self.assertEqual(by_uid["uidA="]["sessions"], 2)
        self.assertEqual(by_uid["uidA="]["playSeconds"], 15)
        self.assertEqual(by_uid["uidB="]["playSeconds"], 35 + 20)

    def test_hit_infected_merging(self):
        write_adm(
            self.adm / "DayZServer_2026-12-19_10-00-00.ADM",
            "2026-12-19",
            "10:00:00",
            [
                '10:00:01 | Player "Alice" (id=uidA= pos=<1, 2, 3>)[HP: 99] '
                "hit by Infected into Torso(1) for 5 damage (MeleeInfected)",
                '10:00:20 | Player "Alice" (id=uidA= pos=<1, 2, 3>)[HP: 94] '
                "hit by Infected into Torso(1) for 5 damage (MeleeInfected)",
                '10:00:50 | Player "Alice" (id=uidA= pos=<1, 2, 3>)[HP: 89] '
                "hit by Infected into Torso(1) for 5 damage (MeleeInfected)",
                '10:02:00 | Player "Alice" (id=uidA= pos=<1, 2, 3>)[HP: 84] '
                "hit by Infected into Torso(1) for 5 damage (MeleeInfected)",
            ],
        )
        hist = self.make_history()
        hist.poll_adm()
        events = hist.fetch_events(uid="uidA=", kinds=["hit_infected"])
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1]["count"], 3)
        self.assertEqual(events[1]["ts"], ts_utc(2026, 12, 19, 10, 0, 1))
        self.assertEqual(events[0]["count"], 1)
        self.assertEqual(events[0]["ts"], ts_utc(2026, 12, 19, 10, 2, 0))
        self.assertEqual(events[1]["code"], "hit_by_infected")
        self.assertEqual(events[1]["params"], {"count": 3})
        self.assertEqual(events[1]["text"], "hit by infected 3 times")

    def test_duplicate_death_within_30_seconds(self):
        write_adm(
            self.adm / "DayZServer_2026-12-19_10-00-00.ADM",
            "2026-12-19",
            "10:00:00",
            [
                '10:00:01 | Player "Alice" (id=uidA= pos=<1, 2, 3>) committed suicide',
                '10:00:01 | Player "Alice" (DEAD) (id=uidA= pos=<1, 2, 3>) died. '
                "Stats> Water: 0 Energy: 0 Bleed sources: 0",
                '10:00:20 | Player "Alice" (id=uidA= pos=<1, 2, 3>) is unconscious',
                '10:00:25 | Player "Alice" (id=uidA= pos=<1, 2, 3>) killed by '
                'Player "Bob" (id=uidB= pos=<4, 5, 6>) with AKM from 10.0 meters ',
                '10:01:00 | Player "Bob" (DEAD) (id=uidB= pos=<4, 5, 6>) died. '
                "Stats> Water: 0 Energy: 0 Bleed sources: 0",
                '10:01:10 | Player "Bob" (DEAD) (id=uidB= pos=<4, 5, 6>) drowned. '
                "Stats> Water: 0 Energy: 0 Bleed sources: 0",
                '10:02:00 | Player "Carol" (id=uidC= pos=<7, 8, 9>) bled out',
                '10:02:31 | Player "Carol" (DEAD) (id=uidC= pos=<7, 8, 9>) died. '
                "Stats> Water: 0 Energy: 0 Bleed sources: 0",
                '10:03:00 | Player "Carol" (DEAD) (id=uidD= pos=<1, 1, 1>) drowned. '
                "Stats> Water: 0 Energy: 0 Bleed sources: 0",
                '10:03:05 | Player "Carol" (DEAD) (id=uidD= pos=<1, 1, 1>) died. '
                "Stats> Water: 0 Energy: 0 Bleed sources: 0",
            ],
        )
        hist = self.make_history()
        hist.poll_adm()

        alice = hist.fetch_events(uid="uidA=", kinds=["death", "kill"])
        self.assertEqual(len(alice), 1)
        self.assertEqual(alice[0]["kind"], "kill")
        self.assertEqual(alice[0]["code"], "killed_by_player")
        self.assertEqual(alice[0]["params"], {"weapon": "AKM", "distance": 10})
        self.assertEqual(alice[0]["text"], "killed by AKM from 10 m")
        self.assertEqual(alice[0]["other_uid"], "uidB=")
        self.assertEqual(alice[0]["other_name"], "Bob")
        self.assertEqual(alice[0]["ts"], ts_utc(2026, 12, 19, 10, 0, 1))

        bob = hist.fetch_events(uid="uidB=", kinds=["death", "kill"])
        self.assertEqual(len(bob), 1)
        self.assertEqual(bob[0]["kind"], "death")
        self.assertEqual(bob[0]["code"], "drowned")
        self.assertEqual(bob[0]["text"], "drowned")
        self.assertEqual(bob[0]["ts"], ts_utc(2026, 12, 19, 10, 1, 0))

        cara = hist.fetch_events(uid="uidC=", kinds=["death", "kill"])
        self.assertEqual(len(cara), 2)
        self.assertEqual([e["kind"] for e in cara], ["death", "death"])

        dan = hist.fetch_events(uid="uidD=", kinds=["death", "kill"])
        self.assertEqual(len(dan), 1)
        self.assertEqual(dan[0]["text"], "drowned")

        players = {p["uid"]: p for p in hist.fetch_players(now=ts_utc(2026, 12, 19, 11, 0, 0))}
        self.assertEqual(players["uidA="]["deaths"], 1)
        self.assertEqual(players["uidB="]["deaths"], 1)
        self.assertEqual(players["uidC="]["deaths"], 2)
        self.assertEqual(players["uidD="]["deaths"], 1)

    def test_state_tracking_intervals(self):
        hist = self.make_history()
        state_path = self.colony / "state.json"
        state = {
            "seq": 1,
            "players": [
                {
                    "uid": "uidA=",
                    "name": "Alice",
                    "x": 100.0,
                    "y": 5.0,
                    "z": 200.0,
                    "alive": 1,
                }
            ],
        }
        state_path.write_text(json.dumps(state), encoding="utf-8")
        hist.poll_state(now=1000)
        hist.poll_state(now=1005)
        state["players"][0]["x"] = 120.0
        state_path.write_text(json.dumps(state), encoding="utf-8")
        hist.poll_state(now=1010)
        hist.poll_state(now=1030)
        hist.poll_state(now=1070)
        state["players"][0]["alive"] = 0
        state_path.write_text(json.dumps(state), encoding="utf-8")
        hist.poll_state(now=1200)
        tracks = hist.fetch_tracks(900, 1300, ["uidA="])
        self.assertEqual(
            [p[0] for p in tracks[0]["points"]],
            [1000, 1010, 1070],
        )
        # Living players are seen even without movement points
        players = hist.fetch_players(now=1300)
        self.assertEqual(players[0]["name"], "Alice")


class MigrationTests(HistoryTestBase):
    def _make_history(self):
        hist = history.History(
            self.db_path,
            self.colony,
            adm_dir=self.adm,
            timezone="UTC",
            reporter=history.Reporter(stream=io.StringIO()),
        )
        self.histories.append(hist)
        return hist

    def test_rebuild_from_present_adm_files_and_keep_state_tracks(self):
        adm = self.adm / "DayZServer_2026-12-19_10-00-00.ADM"
        write_adm(
            adm,
            "2026-12-19",
            "10:00:00",
            [
                '10:00:05 | Player "Alice" (id=uidA= pos=<10, 20, 3>) is connected',
                '10:00:10 | Player "Alice" (id=uidA= pos=<12, 22, 3>) placed '
                "Fence Kit<FenceKit>",
                '10:00:20 | Player "Alice" (id=uidA= pos=<11, 21, 3>) has been '
                "disconnected",
                '10:00:25 | Player "Alice" (id=uidA= pos=<11, 21, 3>) bled out',
            ],
        )
        create_old_database(self.db_path)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT INTO players(uid, name, first_seen, last_seen, deaths) "
                "VALUES('uidA=', 'Alice', 100, 9999999999, 7)"
            )
            conn.execute(
                "INSERT INTO player_names(uid, name, first_ts) "
                "VALUES('uidA=', 'Alice', 100)"
            )
            conn.execute(
                "INSERT INTO sessions(uid, start, end, open, file) "
                "VALUES('uidA=', 100, 200, 0, 'old.ADM')"
            )
            conn.execute(
                "INSERT INTO events(ts, kind, uid, name, x, z, text, file) "
                "VALUES(150, 'death', 'uidA=', 'Alice', 1, 2, 'ist gestorben', 'old.ADM')"
            )
            conn.execute(
                "INSERT INTO tracks(uid, ts, x, z, src) "
                "VALUES('uidA=', 180, 9, 9, 'adm')"
            )
            conn.execute(
                "INSERT INTO tracks(uid, ts, x, z, src) "
                "VALUES('uidA=', 185, 5, 5, 'state')"
            )
            conn.execute(
                "INSERT INTO adm_files(name, offset) VALUES(?, ?)",
                (adm.name, adm.stat().st_size),
            )
            conn.commit()
        finally:
            conn.close()

        hist = self._make_history()
        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(
                conn.execute("PRAGMA user_version").fetchone()[0], 1
            )
            columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(events)").fetchall()
            }
        finally:
            conn.close()
        self.assertIn("code", columns)
        self.assertIn("params", columns)

        events = hist.fetch_events(uid="uidA=")
        self.assertEqual(
            [event["code"] for event in events],
            ["bled_out", "disconnected", "placed", "connected"],
        )
        self.assertEqual(events[2]["params"], {"object": "FenceKit"})
        self.assertEqual(events[2]["text"], "placed FenceKit")
        self.assertFalse(any("gestorben" in event["text"] for event in events))

        sessions = hist.fetch_sessions("uidA=")
        self.assertEqual(len(sessions), 1)
        self.assertEqual(
            sessions[0]["start"], ts_utc(2026, 12, 19, 10, 0, 5)
        )
        self.assertEqual(sessions[0]["end"], ts_utc(2026, 12, 19, 10, 0, 20))
        self.assertEqual(sessions[0]["seconds"], 15)
        self.assertFalse(sessions[0]["open"])

        players = hist.fetch_players(now=ts_utc(2026, 12, 19, 11, 0, 0))
        self.assertEqual(players[0]["firstSeen"], 100)
        self.assertEqual(players[0]["lastSeen"], 9999999999)
        self.assertEqual(players[0]["deaths"], 1)
        self.assertEqual(players[0]["sessions"], 1)

        tracks = hist.fetch_tracks(0, 10_000_000_000, ["uidA="])
        points = [point for point in tracks[0]["points"] if point is not None]
        self.assertIn([185, 5.0, 5.0], points)
        self.assertFalse(any(point[0] == 180 for point in points))

    def test_missing_adm_file_keeps_legacy_events_and_continues(self):
        create_old_database(self.db_path)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT INTO players(uid, name, first_seen, last_seen, deaths) "
                "VALUES('uidA=', 'Alice', 50, 60, 2)"
            )
            conn.execute(
                "INSERT INTO events(ts, kind, uid, name, x, z, text, file) "
                "VALUES(55, 'death', 'uidA=', 'Alice', 1, 2, "
                "'ist gestorben', 'DayZServer_Missing.ADM')"
            )
            conn.execute(
                "INSERT INTO tracks(uid, ts, x, z, src) "
                "VALUES('uidA=', 57, 9, 9, 'adm')"
            )
            conn.execute(
                "INSERT INTO tracks(uid, ts, x, z, src) "
                "VALUES('uidA=', 58, 5, 5, 'state')"
            )
            conn.execute(
                "INSERT INTO adm_files(name, offset) "
                "VALUES('DayZServer_Missing.ADM', 10)"
            )
            conn.commit()
        finally:
            conn.close()
        write_adm(
            self.adm / "DayZServer_2026-12-19_10-00-00.ADM",
            "2026-12-19",
            "10:00:00",
            ['10:00:05 | Player "Alice" (id=uidA= pos=<10, 20, 3>) is connected'],
        )
        hist = self._make_history()
        events = hist.fetch_events(uid="uidA=")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["code"], "legacy")
        self.assertEqual(events[0]["params"], {})
        self.assertEqual(events[0]["text"], "ist gestorben")
        players = hist.fetch_players(now=100)
        self.assertEqual(players[0]["firstSeen"], 50)
        self.assertEqual(players[0]["lastSeen"], 60)
        tracks = hist.fetch_tracks(0, 100, ["uidA="])
        self.assertEqual(
            tracks[0]["points"],
            [[57, 9.0, 9.0], [58, 5.0, 5.0]],
        )

        hist.poll_adm()
        events = hist.fetch_events(uid="uidA=")
        self.assertEqual([event["code"] for event in events], ["connected", "legacy"])
        self.assertEqual(events[1]["text"], "ist gestorben")
        players = hist.fetch_players(now=100)
        self.assertEqual(players[0]["firstSeen"], 50)
        self.assertGreaterEqual(players[0]["lastSeen"], 60)

    def test_migration_rolls_back_on_error(self):
        adm = self.adm / "DayZServer_2026-12-19_10-00-00.ADM"
        write_adm(
            adm,
            "2026-12-19",
            "10:00:00",
            ['10:00:05 | Player "Alice" (id=uidA= pos=<10, 20, 3>) is connected'],
        )
        create_old_database(self.db_path)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT INTO sessions(uid, start, end, open, file) "
                "VALUES('uidA=', 10, 20, 0, ?)",
                (adm.name,),
            )
            conn.execute(
                "INSERT INTO events(ts, kind, uid, name, x, z, text, file) "
                "VALUES(15, 'death', 'uidA=', 'Alice', 1, 2, "
                "'ist gestorben', ?)",
                (adm.name,),
            )
            conn.execute(
                "INSERT INTO adm_files(name, offset) VALUES(?, ?)",
                (adm.name, adm.stat().st_size),
            )
            conn.commit()
        finally:
            conn.close()

        with mock.patch.object(
            history.History,
            "_process_adm_file",
            side_effect=RuntimeError("boom"),
        ):
            with self.assertRaises(RuntimeError):
                history.History(
                    self.db_path,
                    self.colony,
                    adm_dir=self.adm,
                    timezone="UTC",
                    reporter=history.Reporter(stream=io.StringIO()),
                )

        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(
                conn.execute("PRAGMA user_version").fetchone()[0], 0
            )
            columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(events)").fetchall()
            }
            self.assertNotIn("code", columns)
            self.assertNotIn("params", columns)
            event = conn.execute(
                "SELECT text FROM events WHERE kind='death'"
            ).fetchone()
            self.assertEqual(event[0], "ist gestorben")
            session = conn.execute(
                "SELECT start, end FROM sessions"
            ).fetchone()
            self.assertEqual(session, (10, 20))
            adm_row = conn.execute(
                "SELECT offset FROM adm_files WHERE name=?", (adm.name,)
            ).fetchone()
            self.assertEqual(adm_row[0], adm.stat().st_size)
        finally:
            conn.close()

    def test_state_answers_while_rebuild_runs(self):
        adm = self.adm / "DayZServer_2026-12-19_10-00-00.ADM"
        write_adm(
            adm,
            "2026-12-19",
            "10:00:00",
            ['10:00:05 | Player "Alice" (id=uidA= pos=<10, 20, 3>) is connected'],
        )
        create_old_database(self.db_path)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT INTO adm_files(name, offset) VALUES(?, 0)",
                (adm.name,),
            )
            conn.commit()
        finally:
            conn.close()

        original = history.History._process_adm_file

        def slow_process(self, *args, **kwargs):
            time.sleep(0.3)
            return original(self, *args, **kwargs)

        with mock.patch.object(history.History, "_process_adm_file", slow_process):
            fx = HistoryBridgeFixture(
                history_db=self.db_path, adm_dir=self.adm
            )
            try:
                started = time.monotonic()
                status, data = fx.request("/state")
                elapsed = time.monotonic() - started
                self.assertEqual(status, 200)
                self.assertLess(elapsed, 0.2)
                deadline = time.time() + 3.0
                events = []
                while time.time() < deadline:
                    status, events = fx.request("/history/events?uid=uidA%3D")
                    if status == 200 and len(events) >= 1:
                        break
                    time.sleep(0.05)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["code"], "connected")
            finally:
                fx.close()


class QueryTests(HistoryTestBase):
    def _insert(self, sql, params=()):
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _insert_tracks(self, rows):
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.executemany(
                "INSERT INTO tracks(uid, ts, x, z, src) VALUES(?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    def test_downsampling_and_gaps_and_sessions(self):
        hist = self.make_history()
        rows = [
            ("uidD=", 1000 + i, float(i), float(i), "adm")
            for i in range(6000)
        ]
        self._insert_tracks(rows)
        tracks = hist.fetch_tracks(0, 10000, ["uidD="])
        points = tracks[0]["points"]
        self.assertEqual(len(points), 5000)
        self.assertEqual(points[0], [1000, 0.0, 0.0])
        self.assertEqual(points[-1], [6999, 5999.0, 5999.0])
        self.assertTrue(all(isinstance(p, list) for p in points))

        self._insert_tracks(
            [
                ("uidG=", 100, 1.0, 1.0, "adm"),
                ("uidG=", 101, 2.0, 2.0, "adm"),
                ("uidG=", 500, 3.0, 3.0, "adm"),
            ]
        )
        tracks = hist.fetch_tracks(0, 1000, ["uidG="])
        self.assertEqual(
            tracks[0]["points"],
            [[100, 1.0, 1.0], [101, 2.0, 2.0], None, [500, 3.0, 3.0]],
        )

        self._insert_tracks(
            [
                ("uidS=", 1000, 1.0, 1.0, "adm"),
                ("uidS=", 1200, 2.0, 2.0, "adm"),
            ]
        )
        self._insert(
            "INSERT INTO sessions(uid, start, end, open, file) "
            "VALUES('uidS=', 990, 1010, 0, 'x')"
        )
        self._insert(
            "INSERT INTO sessions(uid, start, end, open, file) "
            "VALUES('uidS=', 1190, 1300, 0, 'x')"
        )
        tracks = hist.fetch_tracks(0, 2000, ["uidS="])
        self.assertEqual(
            tracks[0]["points"],
            [[1000, 1.0, 1.0], None, [1200, 2.0, 2.0]],
        )

    def test_cleanup_after_deadline(self):
        hist = self.make_history(track_days=30)
        now = 1_800_000_000
        old_ts = now - 31 * 86400
        recent_ts = now - 86400
        rows = [("uidA=", old_ts - i, 1.0, 2.0, "adm") for i in range(5100)]
        rows.append(("uidA=", recent_ts, 3.0, 4.0, "adm"))
        self._insert_tracks(rows)
        deleted = hist.cleanup_old(now=now)
        self.assertEqual(deleted, 5100)
        conn = sqlite3.connect(str(self.db_path))
        try:
            remaining = conn.execute(
                "SELECT ts FROM tracks WHERE uid='uidA='"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([row[0] for row in remaining], [recent_ts])

    def test_build_matching_phantoms_and_groups(self):
        scan_ts = ts_utc(2026, 12, 19, 12, 0, 10)
        structures = {
            "seq": 1,
            "complete": 1,
            "items": [
                {"type": "Fence", "x": 100.0, "y": 5.0, "z": 100.0, "parts": 4},
                {"type": "Watchtower", "x": 800.0, "y": 5.0, "z": 800.0, "parts": 4},
            ],
        }
        path = self.colony / "structures.json"
        path.write_text(json.dumps(structures), encoding="utf-8")
        os.utime(path, (scan_ts, scan_ts))

        write_adm(
            self.adm / "DayZServer_2026-12-19_12-00-00.ADM",
            "2026-12-19",
            "12:00:00",
            [
                '12:00:05 | Player "Alice" (id=uidA= pos=<100, 101, 5>) placed '
                "Fence Kit<FenceKit>",
                '12:00:06 | Player "Alice" (id=uidA= pos=<100, 101, 5>)Built '
                "wall_low on Fence with Hammer",
                '12:00:06 | Player "Carol" (id=uidC= pos=<800, 800, 5>)Built '
                "level_1 on Watchtower with Hammer",
                '12:00:07 | Player "Carol" (id=uidC= pos=<800, 801, 5>)Built '
                "level_2 on Watchtower with Hammer",
                '12:00:07 | Player "Bob" (id=uidB= pos=<104, 100, 5>) placed '
                "Fence Kit<FenceKit>",
                '12:00:08 | Player "Carol" (id=uidD= pos=<400, 400, 5>) placed '
                "Fence Kit<FenceKit>",
                '12:00:09 | Player "Carol" (id=uidD= pos=<400, 401, 5>)Built '
                "wall_low on Fence with Hammer",
                '12:00:15 | Player "Alice" (id=uidE= pos=<500, 500, 5>) placed '
                "Fence Kit<FenceKit>",
                '12:00:15 | Player "Bob" (id=uidF= pos=<600, 600, 5>) placed '
                "Fence Kit<FenceKit>",
                '12:00:20 | Player "Bob" (id=uidF= pos=<600, 601, 5>) '
                "Dismantled wall_low from Fence with Hammer",
            ],
        )
        hist = self.make_history()
        hist.poll_adm()
        result = hist.fetch_builds()
        self.assertEqual(result["scannedAt"], int(scan_ts))
        self.assertEqual(len(result["structures"]), 5)

        def find(x, z):
            matches = [
                s
                for s in result["structures"]
                if s["x"] == x and s["z"] == z
            ]
            self.assertEqual(len(matches), 1, matches)
            return matches[0]

        fence = find(100.0, 100.0)
        self.assertEqual(fence["type"], "Fence")
        self.assertEqual(fence["owner_uid"], "uidA=")
        self.assertEqual(fence["owner_name"], "Alice")
        self.assertEqual(fence["builtAt"], ts_utc(2026, 12, 19, 12, 0, 5))
        self.assertEqual(fence["status"], "present")

        tower = find(800.0, 800.0)
        self.assertEqual(tower["owner_uid"], "uidC=")
        self.assertEqual(tower["builtAt"], ts_utc(2026, 12, 19, 12, 0, 6))
        self.assertEqual(tower["status"], "present")

        dan = find(400.0, 400.0)
        self.assertEqual(dan["owner_uid"], "uidD=")
        self.assertEqual(dan["builtAt"], ts_utc(2026, 12, 19, 12, 0, 8))
        self.assertEqual(dan["status"], "gone")

        eva = find(500.0, 500.0)
        self.assertEqual(eva["owner_uid"], "uidE=")
        self.assertEqual(eva["builtAt"], ts_utc(2026, 12, 19, 12, 0, 15))
        self.assertEqual(eva["status"], "unknown")

        frank = find(600.0, 600.0)
        self.assertEqual(frank["owner_uid"], "uidF=")
        self.assertEqual(frank["builtAt"], ts_utc(2026, 12, 19, 12, 0, 15))
        self.assertEqual(frank["status"], "gone")

        # Phantom events do not appear as separate structures
        coords = {(s["x"], s["z"]) for s in result["structures"]}
        self.assertEqual(
            coords,
            {
                (100.0, 100.0),
                (800.0, 800.0),
                (400.0, 400.0),
                (500.0, 500.0),
                (600.0, 600.0),
            },
        )

        conn = sqlite3.connect(str(self.db_path))
        try:
            placed = dict(
                conn.execute(
                    "SELECT text, placed FROM events WHERE kind='build'"
                ).fetchall()
            )
        finally:
            conn.close()
        self.assertTrue(placed["placed FenceKit"])
        self.assertFalse(placed["built wall_low on Fence"])

    def test_builds_only_scan_types(self):
        scan_ts = ts_utc(2026, 12, 19, 12, 0, 10)
        path = self.colony / "structures.json"
        path.write_text(
            json.dumps(
                {
                    "seq": 1,
                    "complete": 1,
                    "items": [
                        {
                            "type": "Fence",
                            "x": 100.0,
                            "y": 5.0,
                            "z": 100.0,
                            "parts": 4,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        os.utime(path, (scan_ts, scan_ts))
        write_adm(
            self.adm / "DayZServer_2026-12-19_12-00-00.ADM",
            "2026-12-19",
            "12:00:00",
            [
                '12:00:05 | Player "Alice" (id=uidA= pos=<10, 10, 5>) placed '
                "Barbed Wire<BarbedWire>",
                '12:00:06 | Player "Alice" (id=uidA= pos=<10, 11, 5>) destroyed '
                "combination lock with Hammer",
                '12:00:07 | Player "Alice" (id=uidA= pos=<200, 200, 5>) Player '
                '"Alice" (id=uidA= pos=<200, 200, 5>) Mounted BarbedWire on Fence',
                '12:00:08 | Player "Alice" (id=uidA= pos=<300, 300, 5>) placed '
                "Large Tent<LargeTent>",
                '12:00:08 | Player "Alice" (id=uidA= pos=<320, 320, 5>) placed '
                "Barrel<Barrel_Red>",
            ],
        )
        hist = self.make_history()
        hist.poll_adm()
        events = hist.fetch_events(uid="uidA=")
        self.assertGreaterEqual(len(events), 5)
        self.assertTrue(any(e["kind"] == "unbuild" for e in events))
        self.assertTrue(any(e["code"] == "mounted" for e in events))
        self.assertTrue(
            any(e["params"].get("object") == "BarbedWire" for e in events)
        )

        builds = hist.fetch_builds()["structures"]
        types = {s["type"] for s in builds}
        self.assertEqual(types, {"Fence", "LargeTent", "Barrel_ColorBase"})
        self.assertNotIn("BarbedWire", types)
        self.assertNotIn("CombinationLock", types)
        by_type = {s["type"]: s for s in builds}
        self.assertEqual(by_type["LargeTent"]["status"], "gone")
        self.assertEqual(by_type["Barrel_ColorBase"]["status"], "gone")


    def test_builds_loot_flag_40m_and_events(self):
        scan_ts = ts_utc(2026, 12, 19, 12, 0, 10)
        structures = {
            "seq": 1,
            "complete": 1,
            "items": [
                {"type": "LargeTent", "x": 1000.0, "y": 0.0, "z": 1000.0, "parts": 0},
                {"type": "LargeTent", "x": 1200.0, "y": 0.0, "z": 1200.0, "parts": 0},
                {"type": "Fence", "x": 1239.0, "y": 0.0, "z": 1200.0, "parts": 4},
                {"type": "LargeTent", "x": 1400.0, "y": 0.0, "z": 1400.0, "parts": 0},
                {"type": "Fence", "x": 1441.0, "y": 0.0, "z": 1400.0, "parts": 4},
                {"type": "Barrel_Red", "x": 1600.0, "y": 0.0, "z": 1600.0, "parts": 0},
                {"type": "HescoBox", "x": 1620.0, "y": 0.0, "z": 1600.0, "parts": 4},
                {"type": "SeaChest", "x": 1800.0, "y": 0.0, "z": 1800.0, "parts": 0},
                {"type": "UndergroundStashSnow", "x": 1810.0, "y": 0.0, "z": 1800.0, "parts": 0},
                {"type": "WoodenCrate", "x": 2000.0, "y": 0.0, "z": 2000.0, "parts": 0},
                {"type": "Watchtower", "x": 2040.0, "y": 0.0, "z": 2000.0, "parts": 4},
                {"type": "PartyTent_Blue", "x": 2200.0, "y": 0.0, "z": 2200.0, "parts": 0},
                {"type": "TerritoryFlag", "x": 2201.0, "y": 0.0, "z": 2200.0, "parts": 4},
                {"type": "Barrel_Green", "x": 2400.0, "y": 0.0, "z": 2400.0, "parts": 0},
                {"type": "Fence", "x": 2600.0, "y": 0.0, "z": 2600.0, "parts": 4},
                {"type": "MediumTent_Green", "x": 2800.0, "y": 0.0, "z": 2800.0, "parts": 0},
            ],
        }
        path = self.colony / "structures.json"
        path.write_text(json.dumps(structures), encoding="utf-8")
        os.utime(path, (scan_ts, scan_ts))
        write_adm(
            self.adm / "DayZServer_2026-12-19_12-00-00.ADM",
            "2026-12-19",
            "12:00:00",
            [
                '12:00:05 | Player "Alice" (id=uidA= pos=<2403, 2400, 5>) placed '
                "Barrel<Barrel_Green>",
                '12:00:06 | Player "Bob" (id=uidB= pos=<3200, 3200, 5>) placed '
                "Fence Kit<FenceKit>",
                '12:00:07 | Player "Carol" (id=uidC= pos=<3400, 3400, 5>) placed '
                "Large Tent<LargeTent>",
            ],
        )
        hist = self.make_history()
        hist.poll_adm()
        entries = hist.fetch_builds()["structures"]
        by_coord = {(s["x"], s["z"]): s for s in entries}
        self.assertTrue(all(isinstance(s["loot"], bool) for s in entries))

        self.assertTrue(by_coord[(1000.0, 1000.0)]["loot"])
        self.assertFalse(by_coord[(1200.0, 1200.0)]["loot"])
        self.assertTrue(by_coord[(1400.0, 1400.0)]["loot"])
        self.assertFalse(by_coord[(1600.0, 1600.0)]["loot"])
        self.assertFalse(by_coord[(1800.0, 1800.0)]["loot"])
        self.assertFalse(by_coord[(2000.0, 2000.0)]["loot"])
        self.assertFalse(by_coord[(2200.0, 2200.0)]["loot"])
        self.assertFalse(by_coord[(2400.0, 2400.0)]["loot"])
        self.assertEqual(by_coord[(2400.0, 2400.0)]["owner_uid"], "uidA=")
        self.assertFalse(by_coord[(2600.0, 2600.0)]["loot"])
        self.assertTrue(by_coord[(2800.0, 2800.0)]["loot"])
        self.assertNotIn("label", by_coord[(2800.0, 2800.0)])
        self.assertFalse(by_coord[(1239.0, 1200.0)]["loot"])
        self.assertFalse(by_coord[(1441.0, 1400.0)]["loot"])

        event_only_fence = by_coord[(3200.0, 3200.0)]
        event_only_tent = by_coord[(3400.0, 3400.0)]
        self.assertFalse(event_only_fence["loot"])
        self.assertFalse(event_only_tent["loot"])
        self.assertEqual(event_only_tent["status"], "gone")

    def test_builds_performance_1000_objects_5000_events(self):
        hist = self.make_history()
        types = ("Fence", "LargeTent", "Barrel_Red", "Watchtower", "SeaChest")
        items = []
        event_rows = []
        base_ts = 1_700_000_000
        for i in range(1000):
            col = i % 40
            row = i // 40
            typ = types[i % len(types)]
            x = 100.0 + col * 300.0
            z = 100.0 + row * 300.0
            items.append(
                {"type": typ, "x": x, "y": 0.0, "z": z, "parts": 2}
            )
            for j in range(5):
                if j == 0:
                    ev_type = "FenceKit" if typ == "Fence" else typ
                    placed = 1
                else:
                    ev_type = typ
                    placed = 0
                ts = base_ts + i * 10 + j
                uid = f"uid{i:04d}="
                event_rows.append(
                    (
                        ts,
                        "build",
                        uid,
                        "Player",
                        x + j * 0.2,
                        z + j * 0.1,
                        "built",
                        None,
                        None,
                        None,
                        ev_type,
                        placed,
                        ts,
                        "perf.ADM",
                    )
                )
        path = self.colony / "structures.json"
        path.write_text(
            json.dumps({"seq": 1, "complete": 1, "items": items}),
            encoding="utf-8",
        )
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.executemany(
                "INSERT INTO events(ts, kind, uid, name, x, z, text, other_uid, "
                "other_name, count, obj_type, placed, last_ts, file) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                event_rows,
            )
            conn.commit()
        finally:
            conn.close()
        started = time.perf_counter()
        result = hist.fetch_builds()
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0)
        self.assertEqual(len(result["structures"]), 1000)


class HistoryBridgeFixture:
    def __init__(self, history_db=None, adm_dir=None, track_days="30"):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        token_file = self.root / "token"
        password_file = self.root / "rcon-password"
        token_file.write_text(TOKEN + "\n", encoding="utf-8")
        password_file.write_text("pw\n", encoding="utf-8")
        if adm_dir is not None:
            self.profiles = Path(adm_dir)
        else:
            self.profiles = self.root / "profiles"
        self.colony = self.profiles / "colony"
        self.colony.mkdir(parents=True, exist_ok=True)
        env = {
            "BRIDGE_HOST": "127.0.0.1",
            "BRIDGE_PORT": "0",
            "BRIDGE_TOKEN_FILE": str(token_file),
            "PROFILES_DIR": str(self.profiles),
            "TIMEZONE": "UTC",
            "RCON_HOST": "127.0.0.1",
            "RCON_PORT": "1",
            "RCON_PASSWORD_FILE": str(password_file),
            "LOG_FILE": str(self.root / "log.jsonl"),
            "MAX_PLAYERS": "30",
        }
        if history_db is not None:
            env["HISTORY_DB"] = str(history_db)
            env["TRACK_DAYS"] = str(track_days)
        with contextlib.redirect_stderr(io.StringIO()):
            self.app = bridge.BridgeApp(
                env, rcon_timeout=0.05, rcon_retries=1
            )
        self.server = bridge.BridgeServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}"

    def request(self, path, token=TOKEN):
        req = urllib.request.Request(self.base_url + path, method="GET")
        if token is not None:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw)
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read().decode("utf-8")
                return exc.code, json.loads(raw)
            finally:
                exc.close()

    def close(self):
        if self.app.history is not None:
            self.app.history.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tempdir.cleanup()


class BridgeHistoryTests(unittest.TestCase):
    def test_missing_history_db_returns_503_and_state_works(self):
        fx = HistoryBridgeFixture(history_db=None)
        try:
            status, data = fx.request("/state")
            self.assertEqual(status, 200)
            status, data = fx.request("/history/players")
            self.assertEqual(status, 503)
            self.assertFalse(data["ok"])
            self.assertEqual(data["code"], "history_unavailable")
            status, data = fx.request("/history/builds")
            self.assertEqual(status, 503)
        finally:
            fx.close()

    def test_database_failure_leaves_state_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fx = HistoryBridgeFixture(history_db=root)
            try:
                status, data = fx.request("/state")
                self.assertEqual(status, 200)
                status, data = fx.request("/history/players")
                self.assertEqual(status, 503)
                self.assertFalse(data["ok"])
                self.assertEqual(data["code"], "history_unavailable")
            finally:
                fx.close()

    def test_history_parameter_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adm = root / "adm"
            adm.mkdir()
            fx = HistoryBridgeFixture(
                history_db=root / "history.db", adm_dir=adm
            )
            try:
                bad = [
                    "/history/sessions",
                    "/history/sessions?uid=bad/id",
                    "/history/sessions?uid=",
                    "/history/events?from=abc",
                    "/history/events?to=-1",
                    "/history/events?from=20&to=10",
                    "/history/events?uid=bad%20id",
                    "/history/events?kinds=build,foo",
                    "/history/events?kinds=",
                    "/history/events?limit=0",
                    "/history/events?limit=1001",
                    "/history/events?limit=x",
                    "/history/events?before=x",
                    "/history/tracks?from=0&to=604801",
                    "/history/tracks?from=20&to=10",
                    "/history/tracks?uid=",
                    "/history/tracks?uid=bad%2Fid",
                    "/history/unknown",
                ]
                for path in bad:
                    with self.subTest(path=path):
                        status, data = fx.request(path)
                        self.assertIn(status, (400, 404))
                        self.assertFalse(data["ok"])
                        self.assertIsInstance(data["message"], str)
                        if status == 400:
                            self.assertEqual(data["code"], "bad_request")
                            self.assertIsInstance(data["params"].get("field"), str)
                        else:
                            self.assertEqual(data["code"], "not_found")

                good = [
                    "/history/players",
                    "/history/sessions?uid=uidA%3D",
                    "/history/events?kinds=build,kill&limit=10&before=100&from=1&to=9999999999",
                    "/history/tracks?uid=uidA%3D&uid=uidB%3D&from=0&to=604800",
                    "/history/builds",
                ]
                for path in good:
                    with self.subTest(path=path):
                        status, data = fx.request(path)
                        self.assertEqual(status, 200, data)
            finally:
                fx.close()

    def _imported_bridge_fixture(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        adm = root / "adm"
        adm.mkdir()
        write_adm(
            adm / "DayZServer_2026-12-19_10-00-00.ADM",
            "2026-12-19",
            "10:00:00",
            [
                '10:00:05 | Player "Alice" (id=uidA= pos=<10, 20, 3>) is connected',
                '10:00:10 | Player "Alice" (id=uidA= pos=<12.34, 22.56, 3>) placed '
                "Fence Kit<FenceKit>",
                '10:00:20 | Player "Alice" (id=uidA= pos=<11, 21, 3>) has been '
                "disconnected",
            ],
        )
        fx = HistoryBridgeFixture(history_db=root / "history.db", adm_dir=adm)
        self.addCleanup(fx.close)
        deadline = time.time() + 3.0
        while time.time() < deadline:
            status, data = fx.request("/history/events?uid=uidA%3D")
            if status == 200 and len(data) >= 3:
                break
            time.sleep(0.05)
        return fx

    def test_http_players_shape(self):
        fx = self._imported_bridge_fixture()
        status, data = fx.request("/history/players")
        self.assertEqual(status, 200)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 1)
        self.assertEqual(
            set(data[0].keys()),
            {
                "uid",
                "name",
                "names",
                "firstSeen",
                "lastSeen",
                "sessions",
                "playSeconds",
                "deaths",
                "online",
            },
        )
        self.assertIsInstance(data[0]["names"], list)

    def test_http_sessions_shape(self):
        fx = self._imported_bridge_fixture()
        status, data = fx.request("/history/sessions?uid=uidA%3D")
        self.assertEqual(status, 200)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 1)
        self.assertEqual(
            set(data[0].keys()), {"start", "end", "seconds", "open"}
        )

    def test_http_events_shape(self):
        fx = self._imported_bridge_fixture()
        status, data = fx.request("/history/events?uid=uidA%3D")
        self.assertEqual(status, 200)
        self.assertIsInstance(data, list)
        self.assertGreaterEqual(len(data), 1)
        for event in data:
            self.assertEqual(
                set(event.keys()),
                {
                    "id",
                    "ts",
                    "kind",
                    "code",
                    "params",
                    "uid",
                    "name",
                    "x",
                    "z",
                    "text",
                    "other_uid",
                    "other_name",
                    "count",
                },
            )

    def test_http_tracks_shape_and_rounding(self):
        fx = self._imported_bridge_fixture()
        start = ts_utc(2026, 12, 19, 10, 0, 0)
        end = ts_utc(2026, 12, 19, 10, 1, 0)
        status, data = fx.request(
            f"/history/tracks?uid=uidA%3D&from={start}&to={end}"
        )
        self.assertEqual(status, 200)
        self.assertIsInstance(data, dict)
        self.assertEqual(set(data.keys()), {"tracks"})
        self.assertIsInstance(data["tracks"], list)
        self.assertEqual(len(data["tracks"]), 1)
        track = data["tracks"][0]
        self.assertEqual(set(track.keys()), {"uid", "name", "points"})
        self.assertEqual(track["uid"], "uidA=")
        self.assertIsInstance(track["points"], list)
        real_points = [p for p in track["points"] if p is not None]
        self.assertEqual(len(real_points), 3)
        for point in real_points:
            self.assertEqual(len(point), 3)
            self.assertEqual(point[1], round(point[1], 1))
            self.assertEqual(point[2], round(point[2], 1))
        placed_ts = ts_utc(2026, 12, 19, 10, 0, 10)
        placed = [p for p in real_points if p[0] == placed_ts]
        self.assertEqual(len(placed), 1)
        self.assertEqual(placed[0][1], 12.3)
        self.assertEqual(placed[0][2], 22.6)

    def test_http_builds_shape(self):
        fx = self._imported_bridge_fixture()
        scan_ts = ts_utc(2026, 12, 19, 10, 0, 30)
        structures_path = fx.colony / "structures.json"
        structures_path.write_text(
            json.dumps(
                {
                    "seq": 1,
                    "complete": 1,
                    "items": [
                        {
                            "type": "Fence",
                            "x": 12.3,
                            "y": 3.0,
                            "z": 22.6,
                            "parts": 4,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        os.utime(structures_path, (scan_ts, scan_ts))
        status, data = fx.request("/history/builds")
        self.assertEqual(status, 200)
        self.assertIsInstance(data, dict)
        self.assertEqual(set(data.keys()), {"scannedAt", "structures"})
        self.assertEqual(data["scannedAt"], int(scan_ts))
        self.assertIsInstance(data["structures"], list)
        self.assertEqual(len(data["structures"]), 1)
        self.assertEqual(
            set(data["structures"][0].keys()),
            {
                "type",
                "x",
                "z",
                "owner_uid",
                "owner_name",
                "builtAt",
                "status",
                "loot",
            },
        )
        self.assertIsInstance(data["structures"][0]["loot"], bool)

    def test_history_endpoints_with_imported_adm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adm = root / "adm"
            adm.mkdir()
            write_adm(
                adm / "DayZServer_2026-12-19_10-00-00.ADM",
                "2026-12-19",
                "10:00:00",
                [
                    '10:00:05 | Player "Alice" (id=uidA= pos=<10, 20, 3>) is connected',
                    '10:00:10 | Player "Alice" (id=uidA= pos=<12, 22, 3>) placed '
                    "Fence Kit<FenceKit>",
                ],
            )
            fx = HistoryBridgeFixture(
                history_db=root / "history.db", adm_dir=adm
            )
            try:
                deadline = time.time() + 3.0
                events = []
                while time.time() < deadline:
                    status, data = fx.request("/history/events?uid=uidA%3D")
                    if status == 200 and len(data) >= 2:
                        events = data
                        break
                    time.sleep(0.05)
                self.assertEqual(len(events), 2)
                self.assertEqual(events[0]["kind"], "build")
                self.assertEqual(events[0]["code"], "placed")
                self.assertEqual(events[0]["params"], {"object": "FenceKit"})
                self.assertEqual(events[0]["text"], "placed FenceKit")

                status, players = fx.request("/history/players")
                self.assertEqual(status, 200)
                self.assertEqual(players[0]["uid"], "uidA=")
                self.assertTrue(players[0]["online"])

                status, builds = fx.request("/history/builds")
                self.assertEqual(status, 200)
                self.assertIsNone(builds["scannedAt"])
                self.assertEqual(builds["structures"][0]["status"], "unknown")
            finally:
                fx.close()


class IsolationTests(unittest.TestCase):
    def test_bridge_starts_with_isolated_python_from_other_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            token_file = root / "token"
            password_file = root / "rcon-password"
            token_file.write_text(TOKEN + "\n", encoding="utf-8")
            password_file.write_text("pw\n", encoding="utf-8")
            profiles = root / "profiles"
            (profiles / "colony").mkdir(parents=True)
            elsewhere = root / "elsewhere-cwd"
            elsewhere.mkdir()
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()
            env = {
                "BRIDGE_HOST": "127.0.0.1",
                "BRIDGE_PORT": str(port),
                "BRIDGE_TOKEN_FILE": str(token_file),
                "PROFILES_DIR": str(profiles),
                "RCON_HOST": "127.0.0.1",
                "RCON_PORT": "1",
                "RCON_PASSWORD_FILE": str(password_file),
                "LOG_FILE": str(root / "log.jsonl"),
                "MAX_PLAYERS": "30",
                "PYTHONPATH": "/does/not/exist",
            }
            script = Path(__file__).resolve().parent / "bridge.py"
            proc = subprocess.Popen(
                [sys.executable, "-I", str(script)],
                cwd=str(elsewhere),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            try:
                deadline = time.time() + 5.0
                healthy = False
                while time.time() < deadline:
                    if proc.poll() is not None:
                        error = proc.stderr.read().decode("utf-8", errors="replace")
                        self.fail(f"Bridge exited: {error}")
                    try:
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/health", timeout=0.3
                        ) as response:
                            if response.status == 200:
                                data = json.loads(response.read().decode("utf-8"))
                                if data == {"ok": True}:
                                    healthy = True
                                    break
                    except (urllib.error.URLError, OSError):
                        time.sleep(0.05)
                self.assertTrue(healthy)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                if proc.stderr is not None:
                    proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
