import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "patch_init.py"
SAMPLE_INIT = HERE / "testdata" / "example_init.c"
COLONY = HERE.parent / "script" / "colony.c"
MAPDUMP = HERE.parent / "script" / "mapdump.c"


class PatchInitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.init_path = Path(self.tmp.name) / "init.c"
        self.init_path.write_bytes(SAMPLE_INIT.read_bytes())

    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *map(str, args)],
            capture_output=True,
            text=True,
        )

    def apply(self, mission="ColonyMission", script=COLONY, init_path=None):
        return self.run_tool("apply", init_path or self.init_path, script, mission)

    def remove(self, init_path=None):
        return self.run_tool("remove", init_path or self.init_path)

    def test_apply_replaces_anchor_and_appends_script(self):
        original = self.init_path.read_bytes()
        self.assertFalse(original.endswith(b"\n"))
        self.assertIn(b"\r\n", original)

        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)

        patched = self.init_path.read_bytes()
        self.assertNotIn(b"return new CustomMission();", patched)
        self.assertEqual(patched.count(b"return new ColonyMission();"), 1)
        self.assertIn(b"// dayz-admin: begin ColonyMission", patched)
        self.assertIn(b"// dayz-admin: end ColonyMission", patched)
        self.assertEqual(
            patched.count(b"class ColonyMission extends CustomMission"), 1
        )
        self.assertTrue(patched.rstrip(b"\r\n").endswith(b"// dayz-admin: end ColonyMission"))

    def test_apply_is_idempotent(self):
        self.assertEqual(self.apply().returncode, 0)
        first = self.init_path.read_bytes()
        second = self.apply()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.init_path.read_bytes(), first)
        self.assertEqual(first.count(b"class ColonyMission extends CustomMission"), 1)

    def test_remove_restores_file_exactly(self):
        original = self.init_path.read_bytes()
        self.assertEqual(self.apply().returncode, 0)
        self.assertEqual(self.remove().returncode, 0)
        self.assertEqual(self.init_path.read_bytes(), original)

    def test_whitespace_anchor_bom_and_remove_exact(self):
        original = (
            b"\xef\xbb\xbfclass CustomMission extends MissionServer\r\n{\r\n}\r\n"
            b"Mission CreateCustomMission(string path)\r\n{\r\n"
            b"    return new CustomMission ( ) ;\r\n}\r\n"
        )
        self.init_path.write_bytes(original)
        self.assertEqual(self.apply().returncode, 0)
        patched = self.init_path.read_bytes()
        self.assertTrue(patched.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"return new ColonyMission ( ) ;", patched)
        self.assertEqual(self.remove().returncode, 0)
        self.assertEqual(self.init_path.read_bytes(), original)

    def test_anchor_in_comments_is_ignored(self):
        original = (
            b"// return new CustomMission();\r\n"
            b"/* return new CustomMission(); */\r\n"
            b"class CustomMission extends MissionServer\r\n{\r\n}\r\n"
            b"Mission CreateCustomMission(string path)\r\n{\r\n"
            b"    return new CustomMission();\r\n}\r\n"
        )
        self.init_path.write_bytes(original)
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        patched = self.init_path.read_bytes()
        self.assertIn(b"// return new CustomMission();", patched)
        self.assertIn(b"/* return new CustomMission(); */", patched)
        self.assertEqual(patched.count(b"return new ColonyMission();"), 1)
        self.assertEqual(self.remove().returncode, 0)
        self.assertEqual(self.init_path.read_bytes(), original)

    def test_missing_anchor_leaves_file_unchanged(self):
        broken = b"void main()\r\n{\r\n}"
        self.init_path.write_bytes(broken)
        result = self.apply()
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.strip())
        self.assertEqual(self.init_path.read_bytes(), broken)

    def test_anchor_only_in_comment_is_missing(self):
        broken = b"// return new CustomMission();\r\nclass CustomMission {}\r\n"
        self.init_path.write_bytes(broken)
        result = self.apply()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.init_path.read_bytes(), broken)

    def test_replacement_without_class_is_not_already_patched(self):
        broken = SAMPLE_INIT.read_bytes().replace(
            b"return new CustomMission();", b"return new ColonyMission();"
        )
        self.assertNotIn(b"class ColonyMission", broken)
        self.init_path.write_bytes(broken)
        result = self.apply()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.init_path.read_bytes(), broken)

    def test_duplicate_anchor_leaves_file_unchanged(self):
        original = self.init_path.read_bytes()
        broken = original + b"\r\nMission X() { return new CustomMission(); }"
        self.init_path.write_bytes(broken)
        result = self.apply()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.init_path.read_bytes(), broken)

    def test_custom_mission_class_is_used_as_base(self):
        original = (
            b"class MyMission extends MissionServer\n{\n}\n"
            b"Mission CreateCustomMission(string path)\n{\n"
            b"    return new MyMission();\n}\n"
        )
        self.init_path.write_bytes(original)
        script = Path(self.tmp.name) / "mission.c"
        script.write_bytes(
            b"// custom script\nclass ColonyMission extends CustomMission\n{\n}\n"
        )
        result = self.apply(script=script)
        self.assertEqual(result.returncode, 0, result.stderr)
        patched = self.init_path.read_bytes()
        self.assertIn(b"return new ColonyMission();", patched)
        self.assertIn(b"class ColonyMission extends MyMission", patched)
        self.assertNotIn(b"extends CustomMission", patched)
        self.assertEqual(self.remove().returncode, 0)
        self.assertEqual(self.init_path.read_bytes(), original)

    def test_mapdump_mission_markers(self):
        original = self.init_path.read_bytes()
        result = self.apply("MapDumpMission", MAPDUMP)
        self.assertEqual(result.returncode, 0, result.stderr)
        patched = self.init_path.read_bytes()
        self.assertIn(b"return new MapDumpMission();", patched)
        self.assertIn(b"// dayz-admin: begin MapDumpMission", patched)
        self.assertIn(b"class MapDumpMission extends CustomMission", patched)
        self.assertEqual(self.remove().returncode, 0)
        self.assertEqual(self.init_path.read_bytes(), original)

    def test_legacy_insertion_is_removed(self):
        original = SAMPLE_INIT.read_bytes()
        legacy = original.replace(
            b"return new CustomMission();", b"return new ColonyMission();"
        ) + (
            b"\r\n// dayz-admin: colony.c (dz-server)\r\n"
            b"class ColonyMission extends CustomMission\r\n{\r\n}\r\n"
        )
        self.init_path.write_bytes(legacy)
        result = self.remove()
        self.assertEqual(result.returncode, 0, result.stderr)
        restored = self.init_path.read_bytes()
        self.assertIn(b"return new CustomMission();", restored)
        self.assertNotIn(b"dayz-admin: colony.c", restored)
        self.assertNotIn(b"class ColonyMission", restored)

    def test_apply_replaces_legacy_insertion(self):
        original = SAMPLE_INIT.read_bytes()
        legacy = original.replace(
            b"return new CustomMission();", b"return new ColonyMission();"
        ) + b"\r\n// dayz-admin: colony.c (dz-server)\r\n"
        self.init_path.write_bytes(legacy)
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        patched = self.init_path.read_bytes()
        self.assertNotIn(b"// dayz-admin: colony.c", patched)
        self.assertEqual(patched.count(b"// dayz-admin: begin ColonyMission"), 1)
        self.assertEqual(patched.count(b"// dayz-admin: end ColonyMission"), 1)

    def test_permissions_are_preserved(self):
        os.chmod(self.init_path, 0o640)
        before = os.stat(self.init_path)
        self.assertEqual(self.apply().returncode, 0)
        after = os.stat(self.init_path)
        self.assertEqual(after.st_mode & 0o777, before.st_mode & 0o777)
        self.assertEqual(after.st_uid, before.st_uid)
        self.assertEqual(after.st_gid, before.st_gid)
        self.assertEqual(self.remove().returncode, 0)

    def test_incomplete_markers_leave_file_unchanged(self):
        broken = SAMPLE_INIT.read_bytes() + b"\r\n// dayz-admin: begin ColonyMission\r\n"
        self.init_path.write_bytes(broken)
        result = self.remove()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.init_path.read_bytes(), broken)

    def test_remove_without_insertion_is_idempotent(self):
        original = self.init_path.read_bytes()
        result = self.remove()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.init_path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
