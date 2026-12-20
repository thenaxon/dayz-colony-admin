import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import items  # noqa: E402


class ItemsTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.mission = self.root / "mission"
        (self.mission / "db").mkdir(parents=True)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_reads_types_and_economycore_files(self):
        (self.mission / "db" / "types.xml").write_text(
            "<types>"
            "<type name=\"AKM\"><category name=\"weapons\"/></type>"
            "<type name=\"Axe\"/>"
            "<type name=\"Land_House\"/>"
            "</types>",
            encoding="utf-8",
        )
        extra = self.mission / "extra"
        extra.mkdir()
        (extra / "types.xml").write_text(
            "<types><type name=\"Apple\"/></types>", encoding="utf-8"
        )
        (self.mission / "cfgeconomycore.xml").write_text(
            "<economycore><ce folder=\"extra\">"
            "<file name=\"types.xml\" type=\"types\"/>"
            "<file name=\"ignore.xml\" type=\"spawn\"/>"
            "</ce></economycore>",
            encoding="utf-8",
        )
        cache = items.ItemsCache(self.mission)
        self.assertEqual(
            cache.get(),
            [
                {"name": "AKM", "category": "weapons"},
                {"name": "Apple", "category": "misc"},
                {"name": "Axe", "category": "misc"},
            ],
        )

    def test_broken_file_only_costs_that_file(self):
        (self.mission / "db" / "types.xml").write_text(
            "<types><type name=\"Axe\"/></types>", encoding="utf-8"
        )
        extra = self.mission / "extra"
        extra.mkdir()
        (extra / "broken.xml").write_text("<types><type", encoding="utf-8")
        (extra / "good.xml").write_text(
            "<types><type name=\"AKM\"><category name=\"weapons\"/></type></types>",
            encoding="utf-8",
        )
        (self.mission / "cfgeconomycore.xml").write_text(
            "<economycore>"
            "<ce folder=\"extra\"><file name=\"broken.xml\" type=\"types\"/></ce>"
            "<ce folder=\"extra\"><file name=\"good.xml\" type=\"types\"/></ce>"
            "<ce folder=\"extra\"><file name=\"missing.xml\" type=\"types\"/></ce>"
            "</economycore>",
            encoding="utf-8",
        )
        names = [item["name"] for item in items.ItemsCache(self.mission).get()]
        self.assertEqual(names, ["AKM", "Axe"])

    def test_rejects_entities_and_path_escape(self):
        (self.mission / "db" / "types.xml").write_text(
            "<!DOCTYPE types [<!ENTITY x \"Secret\">]>"
            "<types><type name=\"&x;\"/><type name=\"Axe\"/></types>",
            encoding="utf-8",
        )
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "types.xml").write_text(
            "<types><type name=\"Leaked\"/></types>", encoding="utf-8"
        )
        crammed = self.root / "entity.xml"
        crammed.write_text(
            "<!ENTITY bomb \"boom\"><types><type name=\"Bomb\"/></types>",
            encoding="utf-8",
        )
        (self.mission / "cfgeconomycore.xml").write_text(
            "<economycore>"
            "<ce folder=\"..\"><file name=\"outside/types.xml\" type=\"types\"/></ce>"
            "<ce folder=\"\"><file name=\"" + str(crammed) + "\" type=\"types\"/></ce>"
            "</economycore>",
            encoding="utf-8",
        )
        self.assertEqual(items.ItemsCache(self.mission).get(), [])

    def test_cache_reloads_when_file_changes(self):
        types = self.mission / "db" / "types.xml"
        types.write_text("<types><type name=\"Axe\"/></types>", encoding="utf-8")
        cache = items.ItemsCache(self.mission)
        self.assertEqual([item["name"] for item in cache.get()], ["Axe"])
        time_before = types.stat().st_mtime_ns
        types.write_text(
            "<types><type name=\"Axe\"/><type name=\"AKM\"/></types>",
            encoding="utf-8",
        )
        os.utime(types, ns=(time_before + 1_000_000, time_before + 1_000_000))
        self.assertEqual(
            [item["name"] for item in cache.get()], ["AKM", "Axe"]
        )

    def test_missing_mission_directory(self):
        self.assertEqual(items.ItemsCache(None).get(), [])
        self.assertEqual(items.ItemsCache(self.root / "missing").get(), [])


if __name__ == "__main__":
    unittest.main()
