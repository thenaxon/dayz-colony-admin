"""Render a map dump into a square WebP image, places and metadata."""
import argparse
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

MAX_IMAGE_SIZE = 6144

SURFACE_CLASSES = {
    "__sea": "sea",
    "__pond": "pond",
    "cp_gravel": "gravel",
    "gravel_large_ext": "gravel",
    "gravel_small_ext": "gravel",
    "cp_grass": "meadow",
    "cp_grass_tall": "tall_grass",
    "grass_dry_ext": "dry_grass",
    "cp_rock": "rock",
    "stone_ext": "rock",
    "stone_int": "building",
    "cp_dirt": "field",
    "dirt_ext": "dirt",
    "dirt_notdig_ext": "dirt",
    "cp_broadleaf_sparse1": "forest_sparse",
    "cp_broadleaf_sparse2": "forest_sparse",
    "cp_broadleaf_dense1": "forest",
    "cp_broadleaf_dense2": "forest",
    "cp_conifer_common1": "conifer",
    "cp_conifer_common2": "conifer",
    "cp_conifer_moss1": "conifer",
    "cp_conifer_moss2": "conifer",
    "asphalt_ext": "asphalt",
    "asphalt_felt_ext": "asphalt",
    "asphalt_destroyed_ext": "asphalt",
    "cp_concrete1": "concrete",
    "cp_concrete2": "concrete",
    "concrete_ext": "concrete",
    "concrete_stairs_ext": "concrete",
    "concrete_int": "building",
    "concrete_stairs_int": "building",
    "rubble_small_ext": "rubble",
    "rubble_large_ext": "rubble",
    "trash_notdig_ext": "trash",
    "metal_thin_ext": "building",
    "metal_thick_ext": "building",
    "metal_stairs_ext": "building",
    "wood_planks_stairs_int": "building",
    "textile_carpet_int": "building",
    "wood_planks_stairs_ext": "building",
    "wood_parquet_int": "building",
    "metal_thin_int": "building",
    "metal_stairs_int": "building",
    "metal_thin_mesh_ext": "building",
    "wood_planks_ext": "building",
    "wood_planks_int": "building",
    "ceramic_tiles_roof_ext": "building",
    "ceramic_tiles_ext": "building",
    "ceramic_tiles_int": "building",
    "lino_ext": "building",
    "lino_int": "building",
    "textile_carpet_ext": "building",
    "unknown": "default",
}

SURFACE_COLORS = {
    "sea": (62, 91, 104),
    "sea_shallow": (105, 133, 142),
    "sea_deep": (65, 91, 104),
    "pond": (76, 111, 124),
    "forest": (48, 76, 50),
    "forest_sparse": (62, 88, 58),
    "conifer": (38, 64, 48),
    "meadow": (146, 166, 132),
    "tall_grass": (130, 153, 111),
    "dry_grass": (157, 159, 116),
    "field": (174, 153, 117),
    "dirt": (146, 129, 104),
    "asphalt": (216, 212, 199),
    "gravel": (194, 186, 163),
    "concrete": (154, 152, 144),
    "rock": (132, 131, 125),
    "rubble": (152, 145, 132),
    "trash": (141, 134, 121),
    "building": (52, 47, 43),
    "default": (125, 132, 108),
    "sand": (192, 180, 145),
    "snow": (224, 224, 218),
    "ice": (198, 220, 228),
}

CLASS_NAMES = list(SURFACE_COLORS.keys())
CLASS_IDS = {name: i for i, name in enumerate(CLASS_NAMES)}

OMIT_PLACE_TYPES = {
    "DeerStand", "FeedShack", "LocalOffice", "Camp",
    "SmallMilitary", "MediumMilitary", "BigMilitary",
}


def classify_surface(name):
    n = (name or "").strip().lower()
    if n in SURFACE_CLASSES:
        return SURFACE_CLASSES[n]
    if n.endswith("_int") or n.startswith(("metal_", "wood_planks_", "ceramic_",
                                            "lino_", "textile_")):
        return "building"
    if n in ("__sea", "sea", "ocean", "water"):
        return "sea"
    if n in ("__pond", "pond", "lake"):
        return "pond"
    if "asphalt" in n or "tarmac" in n or "road" in n:
        return "asphalt"
    if "gravel" in n or "schotter" in n or "pebble" in n:
        return "gravel"
    if "concrete" in n or "cement" in n or "pavement" in n:
        return "concrete"
    if any(k in n for k in ("ice", "glacier", "frozen")):
        return "ice"
    if "snow" in n:
        return "snow"
    if "broadleaf" in n:
        return "forest_sparse" if "sparse" in n else "forest"
    if "conifer" in n or "spruce" in n or "fir" in n:
        return "conifer"
    if any(k in n for k in ("forest", "tree", "pine", "wood", "bush")):
        return "forest"
    if "tall" in n and "grass" in n:
        return "tall_grass"
    if "dry" in n and "grass" in n:
        return "dry_grass"
    if any(k in n for k in ("meadow", "grass", "lawn", "pasture")):
        return "meadow"
    if any(k in n for k in ("field", "farm", "crop", "wheat", "corn", "plow", "stubble", "hay")):
        return "field"
    if any(k in n for k in ("dirt", "mud", "soil")):
        return "dirt"
    if "rubble" in n:
        return "rubble"
    if "trash" in n:
        return "trash"
    if "sand" in n:
        return "sand"
    if any(k in n for k in ("rock", "stone", "cliff")):
        return "rock"
    if any(k in n for k in ("city", "urban", "building", "roof", "floor", "wall", "inside")):
        return "building"
    return "default"


def surface_color(name):
    return SURFACE_COLORS[classify_surface(name)]


def _parse_ints(text):
    if not text.strip():
        return np.empty(0, dtype=np.int32)
    try:
        return np.fromstring(text, dtype=np.int32, sep=" ")
    except (ValueError, TypeError):
        return np.array(text.split(), dtype=np.int32)


def _read_rows(directory, prefix, dtype=np.int32):
    directory = Path(directory)
    files = {}
    pattern = re.compile(rf"^{re.escape(prefix)}_(\d+)\.txt$")
    for path in directory.iterdir():
        match = pattern.match(path.name)
        if match:
            files[int(match.group(1))] = path
    if not files:
        raise FileNotFoundError(f"no {prefix}_*.txt files in {directory}")
    count = len(files)
    if sorted(files) != list(range(count)):
        raise ValueError(f"{prefix} rows are not contiguous from 0")
    rows = []
    expected = None
    for index in range(count):
        row = _parse_ints(files[index].read_text(encoding="utf-8")).astype(dtype, copy=False)
        if expected is None:
            expected = row.size
        elif row.size != expected:
            raise ValueError(f"{prefix}: inconsistent row lengths")
        rows.append(row)
    if expected == 0:
        raise ValueError(f"{prefix}: empty rows")
    return np.stack(rows)


def read_meta(root):
    path = Path(root) / "meta.txt"
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing")
    values = {}
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"{path}: invalid line {lineno}")
        values[parts[0]] = parts[1].strip()

    world = values.get("world", "").strip()
    if not world:
        raise ValueError(f"{path}: world is missing")
    if any(ch in world for ch in ("/", "\\", "\x00")) or world in (".", ".."):
        raise ValueError(f"{path}: invalid world name")

    def parse_float(key):
        if key not in values:
            raise ValueError(f"{path}: {key} is missing")
        try:
            value = float(values[key])
        except ValueError as exc:
            raise ValueError(f"{path}: invalid {key}") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{path}: invalid {key}")
        return value

    def parse_int(key):
        if key not in values:
            raise ValueError(f"{path}: {key} is missing")
        try:
            value = float(values[key])
        except ValueError as exc:
            raise ValueError(f"{path}: invalid {key}") from exc
        if not math.isfinite(value) or value != int(value) or value <= 0:
            raise ValueError(f"{path}: invalid {key}")
        return int(value)

    world_size = parse_float("size")
    height_cell = parse_float("heightCell")
    surface_cell = parse_float("surfaceCell")
    height_cells = parse_int("heightCells")
    surface_cells = parse_int("surfaceCells")
    return {
        "world": world,
        "size": world_size,
        "worldSize": world_size,
        "heightCell": height_cell,
        "heightCells": height_cells,
        "surfaceCell": surface_cell,
        "surfaceCells": surface_cells,
    }


def read_surfaces(path):
    entries = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            left, right = line.split("|", 1)
        else:
            parts = line.split(None, 1)
            if len(parts) < 2:
                continue
            left, right = parts
        entries[int(left)] = right.strip()
    if not entries:
        raise ValueError("surfaces.txt is empty")
    names = ["unknown"] * (max(entries) + 1)
    for idx, name in entries.items():
        if idx >= 0:
            names[idx] = name
    return names


def _keep_place(place):
    name = (place.get("name") or "").strip()
    typ = (place.get("type") or "").strip()
    return bool(name) and typ not in OMIT_PLACE_TYPES


def read_places(path):
    places = []
    path = Path(path)
    if not path.exists():
        return places
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.strip().split("|", 3)
        if len(parts) < 4:
            continue
        typ, name, x, z = parts
        place = {
            "name": name.strip(),
            "type": typ.strip(),
            "x": int(round(float(x))),
            "z": int(round(float(z))),
        }
        if _keep_place(place):
            places.append(place)
    return places


def load_dump(dump_dir):
    root = Path(dump_dir)
    if not (root / "done.txt").exists():
        raise FileNotFoundError(f"{root}/done.txt is missing (incomplete dump)")
    meta = read_meta(root)
    names = read_surfaces(root / "surfaces.txt")

    height_rows = _read_rows(root, "height", np.int32)
    heights = height_rows.astype(np.float32) / 10.0
    del height_rows
    if heights.shape != (meta["heightCells"], meta["heightCells"]):
        raise ValueError(
            f"height grid is {heights.shape}, meta says {meta['heightCells']} cells"
        )

    surface_rows = _read_rows(root, "surface", np.int32)
    if surface_rows.size and int(surface_rows.max()) >= len(names):
        raise ValueError("surface index is out of range for surfaces.txt")
    if surface_rows.size and int(surface_rows.max()) < 65536:
        surfaces = surface_rows.astype(np.uint16)
        del surface_rows
    else:
        surfaces = surface_rows
    if surfaces.shape != (meta["surfaceCells"], meta["surfaceCells"]):
        raise ValueError(
            f"surface grid is {surfaces.shape}, meta says {meta['surfaceCells']} cells"
        )

    return {
        "heights": heights,
        "surfaces": surfaces,
        "surfaces_list": names,
        "places": read_places(root / "places.txt"),
        "meta": meta,
        "world": meta["world"],
        "worldSize": meta["worldSize"],
        "world_size": meta["worldSize"],
    }


def load_buildings(xml_path):
    if not xml_path:
        return []
    path = Path(xml_path)
    if not path.exists():
        return []
    buildings = []
    root = ET.parse(path).getroot()
    for elem in root.iter("group"):
        pos = elem.get("pos")
        if pos:
            vals = pos.split()
            if len(vals) >= 3:
                angle = 0.0
                a = elem.get("a")
                rpy = elem.get("rpy")
                if a:
                    try:
                        angle = float(a.split()[0])
                    except ValueError:
                        angle = 0.0
                elif rpy:
                    parts = rpy.split()
                    if len(parts) >= 3:
                        try:
                            angle = float(parts[2])
                        except ValueError:
                            angle = 0.0
                buildings.append((elem.get("name") or "", float(vals[0]), float(vals[2]), angle))
    return buildings


def building_footprint(name):
    n = name.lower()
    if "houseblock" in n or "tenement" in n:
        return 16.0, 11.0
    if any(k in n for k in ("house", "hotel", "workshop", "garage", "school", "hospital",
                            "church", "office", "station", "hall", "factory", "mill",
                            "silo", "building", "pub", "store", "market", "warehouse",
                            "barracks", "hangar", "hanger")):
        return 9.0, 8.0
    if any(k in n for k in ("shed", "toilet", "deerstand", "stand", "feedshack",
                            "greenhouse", "polytunnel", "container", "boat", "ship",
                            "wreck", "truck", "car", "sedan", "hatchback", "offroad",
                            "uaz", "ural", "tractor", "bus", "ikarus", "motorbike",
                            "train", "wagon")):
        return 5.0, 3.0
    return 6.0, 5.0


def _world_box(rows, cols, cell_size, world_size):
    extent_y = rows * cell_size
    right = min(float(cols), world_size / cell_size)
    upper = max(0.0, (extent_y - world_size) / cell_size)
    # The visible world starts at x=0 and z=0, so the box starts at the left
    # and ends at the bottom of the north-up source grid.
    return (0.0, upper, right, float(rows))


def _resize_float(arr, width, height, box=None):
    img = Image.fromarray(np.ascontiguousarray(arr, dtype=np.float32))
    return np.array(
        img.resize((width, height), Image.Resampling.BILINEAR, box=box),
        dtype=np.float32,
    )


def _resize_mask(arr, width, height, box=None):
    img = Image.fromarray(np.ascontiguousarray(arr, dtype=np.uint8))
    return np.array(
        img.resize((width, height), Image.Resampling.BILINEAR, box=box),
        dtype=np.uint8,
    )


def _dilate(mask, radius):
    out = mask.copy()
    for _ in range(radius):
        p = np.pad(out, 1, constant_values=False)
        out = p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
    return out


def _shade_factor(heights_hi, y0, y1, mpp):
    total_rows = heights_hi.shape[0]
    ys = max(0, y0 - 1)
    ye = min(total_rows, y1 + 1)
    block = heights_hi[ys:ye, :]
    gy, gx = np.gradient(block, mpp)
    offset = y0 - ys
    gy = gy[offset:offset + (y1 - y0)]
    gx = gx[offset:offset + (y1 - y0)]
    light_nw = 0.70710678
    illum = (0.5 * gx + 0.5 * gy + light_nw) / np.sqrt(gx * gx + gy * gy + 1.0)
    factor = 1.0 + (np.clip(illum, 0.0, 1.0) - light_nw) * 0.55
    np.clip(factor, 0.72, 1.22, out=factor)
    return factor


def render_image(dump, buildings=(), size=6144, contour_interval=50.0):
    meta = dump["meta"]
    world_size = meta["worldSize"]
    height_cell = meta["heightCell"]
    surface_cell = meta["surfaceCell"]
    heights = dump["heights"]
    surf = dump["surfaces"]
    names = dump["surfaces_list"]
    nh_y, nh_x = heights.shape
    ns_y, ns_x = surf.shape
    width = height = max(1, min(int(size), MAX_IMAGE_SIZE))

    # North is up: dump row 0 is the south edge.
    h_up = heights[::-1, :]
    s_up = surf[::-1, :]

    height_box = _world_box(nh_y, nh_x, height_cell, world_size)
    surface_box = _world_box(ns_y, ns_x, surface_cell, world_size)

    heights_hi = _resize_float(h_up, width, height, box=height_box)

    idx_to_cls = np.array([CLASS_IDS[classify_surface(n)] for n in names], dtype=np.uint8)
    cls_src = idx_to_cls[s_up]
    present = {int(c) for c in np.unique(cls_src)}

    sea_id = CLASS_IDS["sea"]
    pond_id = CLASS_IDS["pond"]
    asphalt_id = CLASS_IDS["asphalt"]
    gravel_id = CLASS_IDS["gravel"]

    best_score = np.zeros((height, width), dtype=np.uint8)
    best_cls = np.full((height, width), CLASS_IDS["default"], dtype=np.uint8)
    skip_ids = {sea_id, asphalt_id, gravel_id}
    for cid in sorted(present):
        if cid in skip_ids:
            continue
        mask_src = (cls_src == cid).astype(np.uint8) * 255
        mask_hi = _resize_mask(mask_src, width, height, box=surface_box)
        upd = mask_hi > best_score
        best_score[upd] = mask_hi[upd]
        best_cls[upd] = cid
        del mask_src, mask_hi, upd
    del best_score

    road_mask = np.zeros((height, width), dtype=np.uint8)
    road_is_gravel = np.zeros((height, width), dtype=bool)
    for cid in (asphalt_id, gravel_id):
        if cid not in present:
            continue
        mask_src = (cls_src == cid).astype(np.uint8) * 255
        mask_hi = _resize_mask(mask_src, width, height, box=surface_box)
        del mask_src
        if cid == asphalt_id:
            road_mask = mask_hi
        else:
            upd = mask_hi > road_mask
            road_mask[upd] = mask_hi[upd]
            road_is_gravel[upd] = True
            del mask_hi, upd

    sea_src = (cls_src == sea_id)
    if sea_src.any():
        radius = max(1, int(round(15.0 / surface_cell)))
        sea_near = _dilate(sea_src, radius)
        sea_near_hi = _resize_mask(
            sea_near.astype(np.uint8) * 255, width, height, box=surface_box
        )
        sea_hi = (heights_hi < 0.0) & (sea_near_hi > 12)
        del sea_near, sea_near_hi
    else:
        sea_hi = np.zeros((height, width), dtype=bool)
    pond_hi = (best_cls == pond_id)
    water_hi = sea_hi | pond_hi

    palette = np.array([SURFACE_COLORS[n] for n in CLASS_NAMES], dtype=np.uint8)
    shallow = np.array(SURFACE_COLORS["sea_shallow"], dtype=np.float32)
    deep = np.array(SURFACE_COLORS["sea_deep"], dtype=np.float32)
    pond_color = np.array(SURFACE_COLORS["pond"], dtype=np.float32)
    asphalt_color = np.array(SURFACE_COLORS["asphalt"], dtype=np.float32)
    gravel_color = np.array(SURFACE_COLORS["gravel"], dtype=np.float32)

    out = np.empty((height, width, 3), dtype=np.uint8)
    strip = 512
    mpp = world_size / width
    for y0 in range(0, height, strip):
        y1 = min(height, y0 + strip)
        nrow = y1 - y0
        chunk = palette[best_cls[y0:y1]].astype(np.float32)
        factor = _shade_factor(heights_hi, y0, y1, mpp)
        chunk *= factor[:, :, None]
        del factor

        if contour_interval and contour_interval > 0:
            if y1 < height:
                hb = heights_hi[y0:y1 + 1, :]
            else:
                hb = heights_hi[y0:y1, :]
            bands = np.floor(hb / contour_interval).astype(np.int32)
            line = np.zeros((nrow, width), dtype=bool)
            line[:, :-1] = bands[:nrow, :-1] != bands[:nrow, 1:]
            if bands.shape[0] > nrow:
                line |= bands[:nrow, :] != bands[1:nrow + 1, :]
            line &= ~water_hi[y0:y1, :]
            chunk[line] *= 0.84
            del bands, line

        sea_s = sea_hi[y0:y1, :]
        if sea_s.any():
            h_s = heights_hi[y0:y1, :][sea_s]
            depth = np.clip(-h_s / 120.0, 0.0, 1.0)
            chunk[sea_s] = shallow[None, :] + depth[:, None] * (deep - shallow)[None, :]
        pond_s = pond_hi[y0:y1, :] & ~sea_s
        if pond_s.any():
            chunk[pond_s] = pond_color

        rm = road_mask[y0:y1, :]
        if rm.size and rm.max() > 0:
            alpha = np.clip((rm.astype(np.float32) - 51.0) / 102.0, 0.0, 1.0)
            if alpha.max() > 0.0:
                rcol = np.empty((nrow, width, 3), dtype=np.float32)
                rcol[:] = asphalt_color
                rcol[road_is_gravel[y0:y1, :]] = gravel_color
                chunk = chunk * (1.0 - alpha[..., None]) + rcol * alpha[..., None]
                del rcol, alpha

        np.clip(chunk, 0, 255, out=chunk)
        out[y0:y1, :, :] = chunk.astype(np.uint8)
        del chunk

    del heights_hi, water_hi, best_cls, sea_hi, pond_hi, road_mask, road_is_gravel

    image = Image.fromarray(out, mode="RGB")
    del out
    if buildings:
        draw = ImageDraw.Draw(image)
        mpp = world_size / width
        fill = (52, 47, 43)
        for name, x, z, angle in buildings:
            if not (0.0 <= x <= world_size and 0.0 <= z <= world_size):
                continue
            w_m, h_m = building_footprint(name)
            w_m = max(w_m, 2.4 * mpp)
            h_m = max(h_m, 2.4 * mpp)
            theta = math.radians(angle)
            c = math.cos(theta)
            s = math.sin(theta)
            poly = []
            for u, v in ((-w_m / 2, -h_m / 2), (w_m / 2, -h_m / 2),
                         (w_m / 2, h_m / 2), (-w_m / 2, h_m / 2)):
                wx = x + u * c - v * s
                wz = z + u * s + v * c
                px = wx / world_size * width
                py = (1.0 - wz / world_size) * height
                poly.append((px, py))
            draw.polygon(poly, fill=fill)
    return image


def write_places(places, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = [p for p in places if _keep_place(p)]
    path.write_text(json.dumps(kept, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def surface_name_counts(dump):
    surfaces = dump["surfaces"]
    names = dump["surfaces_list"]
    values, counts = np.unique(surfaces, return_counts=True)
    result = {}
    for idx, count in zip(values, counts):
        idx = int(idx)
        name = names[idx] if 0 <= idx < len(names) else "unknown"
        result[name] = result.get(name, 0) + int(count)
    return result


def unknown_surfaces(dump):
    unknown = [
        (name, count)
        for name, count in surface_name_counts(dump).items()
        if name.strip().lower() not in SURFACE_CLASSES
    ]
    unknown.sort(key=lambda item: (-item[1], item[0].lower(), item[0]))
    return unknown


def write_map_metadata(dump, image_name, path, version):
    meta = dump["meta"]
    data = {
        "world": meta["world"],
        "worldSize": meta["worldSize"],
        "image": image_name,
        "version": version,
    }
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description="Render a map dump")
    parser.add_argument("dump", nargs="?", default="mapdump")
    parser.add_argument("--out-dir", default="map")
    parser.add_argument("--mapgrouppos", default=None)
    parser.add_argument("--size", type=int, default=MAX_IMAGE_SIZE)
    args = parser.parse_args(argv)

    dump = load_dump(args.dump)
    buildings = load_buildings(args.mapgrouppos)
    image = render_image(dump, buildings, size=args.size)
    world = dump["meta"]["world"]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    image_name = f"{world}.webp"
    image_path = out_dir / image_name
    places_path = out_dir / f"{world}.places.json"
    map_path = out_dir / f"{world}.json"
    image.save(image_path, "WEBP", quality=84, method=4)
    version = hashlib.sha256(image_path.read_bytes()).hexdigest()
    write_places(dump["places"], places_path)
    write_map_metadata(dump, image_name, map_path, version)

    print(
        f"wrote: {image_path} ({image.size[0]}x{image.size[1]}), "
        f"{places_path} ({len(dump['places'])} places), {map_path}"
    )
    unknown = unknown_surfaces(dump)
    if unknown:
        print("surfaces coloured by keyword (no action needed):")
        for name, count in unknown:
            print(f"  {name}: {count}")
    else:
        print("all surfaces known")


if __name__ == "__main__":
    main()
