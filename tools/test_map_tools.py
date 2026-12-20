import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

try:
    import render_map
    HAVE_RENDER = True
except Exception:
    render_map = None
    HAVE_RENDER = False


def write_dump(root, height_grid, surface_grid, places=None, world="testworld",
               world_size=None, surface_cell=5.0, height_cell=15.0):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    height_cells = len(height_grid)
    surface_cells = len(surface_grid)
    if world_size is None:
        world_size = height_cells * height_cell
    names = []
    for row in surface_grid:
        for name in row:
            if name not in names:
                names.append(name)
    index = {name: i for i, name in enumerate(names)}
    for r, row in enumerate(surface_grid):
        (root / f"surface_{r}.txt").write_text(
            " ".join(str(index[name]) for name in row) + "\n", encoding="utf-8")
    for r, row in enumerate(height_grid):
        (root / f"height_{r}.txt").write_text(
            " ".join(str(int(round(h * 10))) for h in row) + "\n", encoding="utf-8")
    (root / "surfaces.txt").write_text(
        "".join(f"{i} {name}\n" for i, name in enumerate(names)), encoding="utf-8")
    (root / "places.txt").write_text("".join(
        f"{p['type']}|{p['name']}|{p['x']}|{p['z']}\n" for p in (places or [])),
        encoding="utf-8")
    (root / "meta.txt").write_text(
        f"world {world}\n"
        f"size {world_size}\n"
        f"heightCell {height_cell}\n"
        f"heightCells {height_cells}\n"
        f"surfaceCell {surface_cell}\n"
        f"surfaceCells {surface_cells}\n",
        encoding="utf-8")
    (root / "done.txt").write_text("done\n", encoding="utf-8")


def assert_rgb_close(test, pixel, expected, tol=5):
    test.assertTrue(all(abs(int(a) - int(b)) <= tol for a, b in zip(pixel[:3], expected)),
                    f"{pixel[:3]} != {expected}")


def lum(rgb):
    return sum(rgb) / 3.0


@unittest.skipUnless(HAVE_RENDER, "numpy and Pillow are required")
class MapRenderTest(unittest.TestCase):
    def test_north_is_up(self):
        surfaces = [["Field"] * 12 for _ in range(6)] + [["Forest"] * 12 for _ in range(6)]
        heights = [[0.0] * 4 for _ in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights, surfaces)
            dump = render_map.load_dump(tmp)
            img = render_map.render_image(dump, size=64)
        assert_rgb_close(self, img.getpixel((32, 8)), render_map.surface_color("Forest"))
        assert_rgb_close(self, img.getpixel((32, 56)), render_map.surface_color("Field"))

    def test_east_is_right(self):
        surfaces = [["Forest"] * 6 + ["Field"] * 6 for _ in range(12)]
        heights = [[0.0] * 4 for _ in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights, surfaces)
            dump = render_map.load_dump(tmp)
            img = render_map.render_image(dump, size=64)
        assert_rgb_close(self, img.getpixel((56, 32)), render_map.surface_color("Field"))
        assert_rgb_close(self, img.getpixel((8, 32)), render_map.surface_color("Forest"))

    def test_mixed_grid_sizes(self):
        # Heights are 4x4 at 15 m, surfaces 12x12 at 5 m, both 60 m.
        heights = [[0.0] * 4 for _ in range(4)]
        surfaces = []
        for r in range(12):
            row = ["Forest"] * 6 + ["Field"] * 6
            if r >= 6:
                row = ["Meadow"] * 6 + ["Field"] * 6
            surfaces.append(row)
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights, surfaces)
            dump = render_map.load_dump(tmp)
            self.assertEqual(dump["heights"].shape, (4, 4))
            self.assertEqual(dump["surfaces"].shape, (12, 12))
            self.assertEqual(dump["meta"]["worldSize"], 60.0)
            img = render_map.render_image(dump, size=64)
        assert_rgb_close(self, img.getpixel((56, 8)), render_map.surface_color("Field"))
        assert_rgb_close(self, img.getpixel((56, 56)), render_map.surface_color("Field"))
        assert_rgb_close(self, img.getpixel((8, 56)), render_map.surface_color("Forest"))
        assert_rgb_close(self, img.getpixel((8, 8)), render_map.surface_color("Meadow"))

    def test_non_divisible_world_size(self):
        # 58 m are covered by 4 height cells of 15 m and 12 surface cells of 5 m.
        heights = [[0.0] * 4 for _ in range(4)]
        surfaces = [["Meadow"] * 12 for _ in range(12)]
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights, surfaces, world_size=58.0)
            dump = render_map.load_dump(tmp)
            self.assertEqual(dump["meta"]["worldSize"], 58.0)
            self.assertEqual(dump["meta"]["surfaceCells"], 12)
            xml_path = Path(tmp) / "mapgrouppos.xml"
            xml_path.write_text(
                '<?xml version="1.0"?><map>'
                '<group name="Land_House_1W01" pos="57 100 57" rpy="0 0 0" a="0" />'
                '</map>', encoding="utf-8")
            buildings = render_map.load_buildings(xml_path)
            img = render_map.render_image(dump, buildings, size=64)
        assert_rgb_close(self, img.getpixel((62, 2)), (52, 47, 43))

    def test_building_at_right_pixel(self):
        surfaces = [["Meadow"] * 12 for _ in range(12)]
        heights = [[0.0] * 4 for _ in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            dump_dir = Path(tmp) / "dump"
            write_dump(dump_dir, heights, surfaces,
                       places=[{"type": "Capital", "name": "Testtown", "x": 30, "z": 45}])
            xml_path = Path(tmp) / "mapgrouppos.xml"
            xml_path.write_text(
                '<?xml version="1.0"?><map>'
                '<group name="Land_House_1W01" pos="45 100 45" rpy="0 0 0" a="0" />'
                '</map>', encoding="utf-8")
            dump = render_map.load_dump(dump_dir)
            buildings = render_map.load_buildings(xml_path)
            img = render_map.render_image(dump, buildings, size=64)

            self.assertEqual(dump["places"],
                             [{"name": "Testtown", "type": "Capital", "x": 30, "z": 45}])
            places_out = Path(tmp) / "places.json"
            render_map.write_places(dump["places"], places_out)
            self.assertEqual(json.loads(places_out.read_text(encoding="utf-8")), dump["places"])

        # x=45, z=45 in a 60x60 grid -> pixel (48, 16), north-east.
        assert_rgb_close(self, img.getpixel((48, 16)), (52, 47, 43))
        self.assertNotEqual(img.getpixel((16, 16))[:3], (52, 47, 43))
        self.assertNotEqual(img.getpixel((48, 48))[:3], (52, 47, 43))

    def test_road_survives_smoothing(self):
        surfaces = [["Meadow"] * 12 for _ in range(12)]
        for r in range(12):
            surfaces[r][6] = "Asphalt"
        heights = [[0.0] * 4 for _ in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights, surfaces)
            dump = render_map.load_dump(tmp)
            img = render_map.render_image(dump, size=64)
        # Column 6 (x=30..35 of 60 m) maps to pixels 32..37 and stays bright.
        bright = 0
        for y in range(4, 60):
            px = img.getpixel((35, y))
            if lum(px) > 190:
                bright += 1
        self.assertGreater(bright, 50, "asphalt road disappears")
        assert_rgb_close(self, img.getpixel((35, 32)),
                         render_map.surface_color("Asphalt"), tol=12)
        self.assertLess(lum(img.getpixel((20, 32))), 180)

    def test_coastline_from_height_near_sea(self):
        surfaces = [["__sea"] * 12 + ["Meadow"] * 12 for _ in range(24)]
        heights = [[-30.0] * 4 + [30.0] * 4 for _ in range(8)]
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights, surfaces, world_size=120.0)
            dump = render_map.load_dump(tmp)
            img = render_map.render_image(dump, size=64)
        sea_px = img.getpixel((8, 32))
        land_px = img.getpixel((56, 32))
        self.assertGreater(sea_px[2], sea_px[0] + 10)
        self.assertGreater(land_px[1], land_px[2] + 10)

        # Negative height without nearby sea cells stays land.
        surfaces2 = [["Meadow"] * 24 for _ in range(24)]
        heights2 = [[-50.0] * 8 for _ in range(8)]
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights2, surfaces2, world_size=120.0)
            dump = render_map.load_dump(tmp)
            img = render_map.render_image(dump, size=64)
        assert_rgb_close(self, img.getpixel((32, 32)), render_map.surface_color("Meadow"))

    def test_places_filtered(self):
        surfaces = [["Meadow"] * 12 for _ in range(12)]
        heights = [[0.0] * 4 for _ in range(4)]
        places = [
            {"type": "Capital", "name": "Testtown", "x": 1, "z": 2},
            {"type": "DeerStand", "name": "Hut", "x": 3, "z": 4},
            {"type": "FeedShack", "name": "Feed", "x": 5, "z": 6},
            {"type": "LocalOffice", "name": "Office", "x": 7, "z": 8},
            {"type": "Camp", "name": "Camp", "x": 9, "z": 10},
            {"type": "SmallMilitary", "name": "SmallMil", "x": 11, "z": 12},
            {"type": "MediumMilitary", "name": "MediumMil", "x": 13, "z": 14},
            {"type": "BigMilitary", "name": "BigMil", "x": 15, "z": 16},
            {"type": "City", "name": "", "x": 17, "z": 18},
            {"type": "Village", "name": "   ", "x": 19, "z": 20},
            {"type": "Village", "name": "Secondtown", "x": 21, "z": 22},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            write_dump(tmp, heights, surfaces, places=places)
            dump = render_map.load_dump(tmp)
            self.assertEqual([p["name"] for p in dump["places"]], ["Testtown", "Secondtown"])
            out = Path(tmp) / "places.json"
            render_map.write_places(places, out)
            self.assertEqual([p["name"] for p in json.loads(out.read_text(encoding="utf-8"))],
                             ["Testtown", "Secondtown"])

    def test_surfaces_distinguishable(self):
        names = ["__sea", "__pond", "Forest", "Meadow", "Field", "Asphalt", "Gravel"]
        colors = [render_map.surface_color(n) for n in names]
        self.assertEqual(len(set(colors)), len(colors))
        sea = render_map.surface_color("__sea")
        pond = render_map.surface_color("__pond")
        self.assertGreater(sea[2], sea[0])
        self.assertGreater(pond[2], pond[0])

    def test_unknown_surfaces_use_keywords_and_are_reported(self):
        surfaces = [["AlpineSnow"] * 4 + ["GlacierIce"] * 4 + ["cp_grass"] * 4 for _ in range(12)]
        heights = [[0.0] * 4 for _ in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            dump_dir = Path(tmp) / "dump"
            out_dir = Path(tmp) / "out"
            write_dump(dump_dir, heights, surfaces, world="myworld")
            dump = render_map.load_dump(dump_dir)
            self.assertEqual(render_map.classify_surface("AlpineSnow"), "snow")
            self.assertEqual(render_map.classify_surface("GlacierIce"), "ice")
            report = dict(render_map.unknown_surfaces(dump))
            self.assertEqual(report, {"AlpineSnow": 48, "GlacierIce": 48})
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                render_map.main([str(dump_dir), "--out-dir", str(out_dir)])
            printed = out.getvalue()
            self.assertIn("AlpineSnow: 48", printed)
            self.assertIn("GlacierIce: 48", printed)
            self.assertTrue((out_dir / "myworld.webp").exists())
            self.assertTrue((out_dir / "myworld.places.json").exists())
            map_json = json.loads((out_dir / "myworld.json").read_text(encoding="utf-8"))
            self.assertEqual(map_json["world"], "myworld")
            self.assertEqual(map_json["worldSize"], 60.0)
            self.assertEqual(map_json["image"], "myworld.webp")
            self.assertTrue(map_json["version"])

    def test_all_dump_surfaces_explicit(self):
        path = Path(__file__).resolve().parent.parent / ".ref" / "mapdump" / "surfaces.txt"
        if not path.exists():
            self.skipTest(".ref/mapdump/surfaces.txt is missing")
        names = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                names.append(line.split(None, 1)[1].strip())
        self.assertTrue(names)
        for name in names:
            low = name.lower()
            self.assertIn(low, render_map.SURFACE_CLASSES, name)
            cls = render_map.classify_surface(name)
            if low.endswith("_int") or low.startswith(("metal_", "wood_planks_", "ceramic_",
                                                      "lino_", "textile_")):
                self.assertEqual(cls, "building", name)
            elif low.startswith("cp_broadleaf"):
                expected = "forest_sparse" if "sparse" in low else "forest"
                self.assertEqual(cls, expected, name)
            elif low.startswith("cp_conifer"):
                self.assertEqual(cls, "conifer", name)
            elif low == "cp_grass":
                self.assertEqual(cls, "meadow", name)
            elif low == "cp_grass_tall":
                self.assertEqual(cls, "tall_grass", name)
            elif low == "cp_dirt":
                self.assertEqual(cls, "field", name)
            elif low == "cp_gravel" or low.startswith("gravel_"):
                self.assertEqual(cls, "gravel", name)
            elif low.startswith("asphalt_"):
                self.assertEqual(cls, "asphalt", name)
            elif low.startswith("cp_concrete") or low.startswith("concrete_"):
                self.assertEqual(cls, "concrete", name)
            elif low in ("cp_rock", "stone_ext"):
                self.assertEqual(cls, "rock", name)

        self.assertLess(lum(render_map.SURFACE_COLORS["conifer"]),
                        lum(render_map.SURFACE_COLORS["forest"]))
        self.assertLess(lum(render_map.SURFACE_COLORS["forest"]),
                        lum(render_map.SURFACE_COLORS["forest_sparse"]))
        self.assertLess(lum(render_map.SURFACE_COLORS["forest"]),
                        lum(render_map.SURFACE_COLORS["meadow"]))
        self.assertGreater(lum(render_map.SURFACE_COLORS["asphalt"]), 190)
        self.assertGreater(lum(render_map.SURFACE_COLORS["gravel"]), 160)
        self.assertLess(lum(render_map.SURFACE_COLORS["building"]), 80)
        shallow = render_map.SURFACE_COLORS["sea_shallow"]
        deep = render_map.SURFACE_COLORS["sea_deep"]
        self.assertGreater(shallow[2], shallow[0])
        self.assertGreater(lum(shallow), lum(deep))


if __name__ == "__main__":
    unittest.main()
