#!/usr/bin/env python3
"""Patch a DayZ init.c to activate a mission script and restore it again."""

import os
import re
import stat
import sys
import tempfile
from pathlib import Path

BOM_UTF8 = b"\xef\xbb\xbf"
ANCHOR_RE = re.compile(
    r"\breturn\s+new\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)\s*;"
)
BEGIN_RE = re.compile(
    r"^[ \t]*//[ \t]*dayz-admin:[ \t]*begin[ \t]+([A-Za-z0-9_.-]+)[ \t]*\r?$",
    re.MULTILINE,
)
END_RE = re.compile(
    r"^[ \t]*//[ \t]*dayz-admin:[ \t]*end[ \t]+([A-Za-z0-9_.-]+)[ \t]*\r?$",
    re.MULTILINE,
)
LEGACY_RE = re.compile(
    r"^[ \t]*//[ \t]*dayz-admin:[ \t]*colony\.c\b[^\r\n]*\r?$",
    re.MULTILINE,
)
CLASS_DECL_RE = re.compile(
    r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:extends|:)\s+([A-Za-z_][A-Za-z0-9_]*)"
)


class PatchError(Exception):
    pass


def _decode(data: bytes):
    bom = data.startswith(BOM_UTF8)
    raw = data[len(BOM_UTF8):] if bom else data
    return bom, raw.decode("latin-1")


def _encode(bom: bool, text: str) -> bytes:
    return (BOM_UTF8 if bom else b"") + text.encode("latin-1")


def _mask_code(text: str) -> str:
    chars = list(text)
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] not in "\r\n":
                chars[i] = " "
                i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            chars[i] = " "
            chars[i + 1] = " "
            i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                if text[i] not in "\r\n":
                    chars[i] = " "
                i += 1
            if i < n:
                chars[i] = " "
                if i + 1 < n:
                    chars[i + 1] = " "
                i += 2
        elif c in ('"', "'"):
            quote = c
            chars[i] = " "
            i += 1
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    if text[i] not in "\r\n":
                        chars[i] = " "
                    if text[i + 1] not in "\r\n":
                        chars[i + 1] = " "
                    i += 2
                    continue
                if text[i] == quote:
                    chars[i] = " "
                    i += 1
                    break
                if text[i] not in "\r\n":
                    chars[i] = " "
                i += 1
        else:
            i += 1
    return "".join(chars)


def _find_anchors(text: str):
    return list(ANCHOR_RE.finditer(_mask_code(text)))


def _replace_span(text: str, start: int, end: int, value: str) -> str:
    return text[:start] + value + text[end:]


def _restore_anchor(text: str, mission_class: str, base_class: str) -> str:
    matches = [m for m in _find_anchors(text) if m.group(1) == mission_class]
    if len(matches) != 1:
        raise PatchError(
            f"anchor returning class {mission_class} was found {len(matches)} times in init.c"
        )
    start, end = matches[0].span(1)
    return _replace_span(text, start, end, base_class)


def _base_class_from_block(block: str, mission_class: str) -> str:
    masked = _mask_code(block)
    match = re.search(
        r"\bclass\s+" + re.escape(mission_class)
        + r"\s+(?:extends|:)\s+([A-Za-z_][A-Za-z0-9_]*)",
        masked,
    )
    if match:
        return match.group(1)
    return "CustomMission"


def _remove_insertion(text: str) -> str:
    begins = list(BEGIN_RE.finditer(text))
    ends = list(END_RE.finditer(text))
    if begins or ends:
        if len(begins) != 1 or len(ends) != 1:
            raise PatchError("insertion markers are incomplete or not unique")
        begin = begins[0]
        end = ends[0]
        if end.start() <= begin.start():
            raise PatchError("insertion end marker is before the begin marker")
        if begin.group(1) != end.group(1):
            raise PatchError("insertion begin and end markers do not match")
        mission_class = begin.group(1)

        block_start = begin.start()
        if text[:block_start].endswith("\r\n"):
            block_start -= 2
        elif text[:block_start].endswith("\n"):
            block_start -= 1
        else:
            raise PatchError("insertion block has no leading line break")

        block = text[block_start:end.end()]
        base_class = _base_class_from_block(block, mission_class)
        restored = text[:block_start] + text[end.end():]
        return _restore_anchor(restored, mission_class, base_class)

    legacy = list(LEGACY_RE.finditer(text))
    if legacy:
        if len(legacy) != 1:
            raise PatchError("legacy insertion marker is not unique")
        start = legacy[0].start()
        block = text[start:]
        masked = _mask_code(block)
        declarations = list(CLASS_DECL_RE.finditer(masked))
        if declarations:
            mission_class = declarations[0].group(1)
            base_class = declarations[0].group(2)
        else:
            mission_class = "ColonyMission"
            base_class = "CustomMission"
        restored = text[:start]
        return _restore_anchor(restored, mission_class, base_class)

    return text


def _replace_script_base(script_text: str, mission_class: str, base_class: str) -> str:
    if base_class == "CustomMission":
        return script_text
    pattern = re.compile(
        r"(\bclass\s+" + re.escape(mission_class)
        + r"\s+(?:extends|:)\s+)CustomMission\b"
    )
    return pattern.sub(lambda m: m.group(1) + base_class, script_text, count=1)


def _build_block(script_text: str, mission_class: str, eol: str) -> str:
    begin = f"// dayz-admin: begin {mission_class}"
    end = f"// dayz-admin: end {mission_class}"
    block = eol + begin + eol + script_text
    if not script_text.endswith(("\n", "\r")):
        block += eol
    block += end
    return block


def apply_patch(init_data: bytes, script_data: bytes, mission_class: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", mission_class):
        raise PatchError(f"invalid mission class name: {mission_class}")

    bom, text = _decode(init_data)
    restored = _remove_insertion(text)

    anchors = _find_anchors(restored)
    if not anchors:
        raise PatchError("anchor 'return new <Class>();' not found in init.c")
    if len(anchors) > 1:
        raise PatchError("anchor 'return new <Class>();' found more than once in init.c")
    anchor = anchors[0]
    original_class = anchor.group(1)

    masked = _mask_code(restored)
    if not re.search(r"\bclass\s+" + re.escape(original_class) + r"\b", masked):
        raise PatchError(
            f"anchor returns class {original_class}, which is not defined in init.c"
        )

    start, end = anchor.span(1)
    anchored = _replace_span(restored, start, end, mission_class)

    script_text = script_data.decode("latin-1")
    script_text = _replace_script_base(script_text, mission_class, original_class)

    eol = "\r\n" if "\r\n" in restored else "\n"
    block = _build_block(script_text, mission_class, eol)
    return _encode(bom, anchored + block)


def remove_patch(init_data: bytes) -> bytes:
    bom, text = _decode(init_data)
    restored = _remove_insertion(text)
    return _encode(bom, restored)


def _write_atomic(path: str, data: bytes) -> None:
    target = Path(path)
    directory = str(target.parent) if str(target.parent) else "."
    st = os.stat(path)
    fd, tmp_path = tempfile.mkstemp(prefix="." + target.name + ".", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
            try:
                os.fchmod(fh.fileno(), stat.S_IMODE(st.st_mode))
            except AttributeError:
                os.chmod(tmp_path, stat.S_IMODE(st.st_mode))
            try:
                os.fchown(fh.fileno(), st.st_uid, st.st_gid)
            except (AttributeError, PermissionError):
                fst = os.fstat(fh.fileno())
                if fst.st_uid != st.st_uid or fst.st_gid != st.st_gid:
                    raise
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _read_bytes(path: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise PatchError(f"cannot read {path}: {exc}") from exc


def cmd_apply(init_path: str, script_path: str, mission_class: str) -> int:
    init_data = _read_bytes(init_path)
    script_data = _read_bytes(script_path)
    result = apply_patch(init_data, script_data, mission_class)
    if result != init_data:
        try:
            _write_atomic(init_path, result)
        except OSError as exc:
            raise PatchError(f"cannot write {init_path}: {exc}") from exc
    return 0


def cmd_remove(init_path: str) -> int:
    init_data = _read_bytes(init_path)
    result = remove_patch(init_data)
    if result != init_data:
        try:
            _write_atomic(init_path, result)
        except OSError as exc:
            raise PatchError(f"cannot write {init_path}: {exc}") from exc
    return 0


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 5 and argv[1] == "apply":
            return cmd_apply(argv[2], argv[3], argv[4])
        if len(argv) == 3 and argv[1] == "remove":
            return cmd_remove(argv[2])
        print(
            "Usage: patch_init.py apply <init.c> <script.c> <MissionClass> | "
            "patch_init.py remove <init.c>",
            file=sys.stderr,
        )
        return 1
    except (PatchError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
