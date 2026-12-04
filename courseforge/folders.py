"""Folder names a person can read, found by the number at the front.

    data/
      734736 - 3D Game Engine I (Fall 2026)/
        ledger.jsonl, record/, assistant/, build/ ...

Canvas ids stay the key. Every lookup goes by the leading number, so a bare
"734736" and "734736 - <any name>" are the same course, and a course renamed in
Canvas keeps working under its old folder name.

Windows still refuses paths of 260 characters or more here (LongPathsEnabled is
off), and the data folder can sit deep inside OneDrive, so names are cut to fit.
A name that cannot fit at all falls back to the bare number.
"""
from __future__ import annotations

import re
import threading
import unicodedata
from pathlib import Path

from .terms import OTHER_LABEL

SEP = " - "
MAX_PATH = 259
COURSE_CAP = 30         # the title; the term is added after it

# One name segment never longer than this, so three of them plus a data folder
# inside OneDrive still leave room under Windows' 260.
MAX_SEGMENT = 60

_FORBIDDEN = re.compile(r'[<>"?*\x00-\x1f\x7f]')
_SEPARATORS = re.compile(r"[/\\|]")
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
             *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def segment(text, fallback: str, cap: int = MAX_SEGMENT) -> str:
    """One folder or file name that Windows, macOS and OneDrive all accept."""
    name = unicodedata.normalize("NFC", str(text or ""))
    name = name.replace(":", " -")
    name = _SEPARATORS.sub("-", name)
    name = re.sub(r"\s+", " ", name)
    name = _FORBIDDEN.sub("", name).strip()
    if len(name) > cap:
        name = name[:cap]
    # Windows drops a trailing dot or space without saying so, and the name on
    # disk then differs from the one asked for.
    name = name.rstrip(" .").lstrip(" ")
    if not name or set(name) <= {".", "-", " "}:
        name = fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    return name


_LEAD = re.compile(r"^(\d+)(?: - .*)?$")

_cache: dict[tuple[str, str], Path] = {}
_cache_lock = threading.Lock()


def leading_id(name) -> str | None:
    """"734736 - 3D Game Engine I" -> "734736". None for anything else."""
    match = _LEAD.match(str(name or ""))
    return match.group(1) if match else None


def id_of(path) -> str:
    """The Canvas id a folder stands for, or its plain name if it has none."""
    name = Path(path).name
    return leading_id(name) or name


def find(parent: Path, ident) -> Path | None:
    """The existing folder for this id under parent, whatever its name says."""
    parent, ident = Path(parent), str(ident)
    exact = parent / ident
    if exact.is_dir():
        return exact
    key = (str(parent), ident)
    with _cache_lock:
        hit = _cache.get(key)
    if hit is not None and hit.is_dir():
        return hit
    found = None
    try:
        for child in parent.iterdir():
            if child.name.startswith(ident + SEP) and child.is_dir():
                found = child
                break
    except OSError:
        return None
    with _cache_lock:
        if found is None:
            _cache.pop(key, None)
        else:
            _cache[key] = found
    return found


def under(parent: Path, ident) -> Path:
    """find(), or where a bare-id folder would be. Creates nothing."""
    return find(parent, ident) or Path(parent) / str(ident)


def forget(parent: Path | None = None) -> None:
    """Drop cached lookups, after a rename or in a test."""
    with _cache_lock:
        if parent is None:
            _cache.clear()
        else:
            for key in [k for k in _cache if k[0] == str(parent)]:
                _cache.pop(key, None)


def children(parent: Path) -> list[Path]:
    """Every id folder directly under parent, bare or named."""
    try:
        return sorted((p for p in Path(parent).iterdir() if p.is_dir() and leading_id(p.name)),
                      key=lambda p: p.name)
    except OSError:
        return []


def label(ident, name, cap: int) -> str:
    """"<id> - <name>", the name cut to cap; the bare id when nothing fits."""
    ident = str(ident)
    if cap < 4 or not str(name or "").strip():
        return ident
    return f"{ident}{SEP}{text}" if (text := trim(name, cap)) else ident


def trim(name, cap: int) -> str:
    """segment(), cut at a word where it can be: "Game Analysis", not "Game Anal"."""
    full = segment(name, "", 500)
    if len(full) <= cap:
        return full
    cut = full[:cap]
    space = cut.rfind(" ")
    if space >= cap * 0.6:
        cut = cut[:space]
    return segment(cut.rstrip(" -—–&,(:;."), "", cap)


def course_label(course: dict | None, course_id, cap: int = COURSE_CAP) -> str:
    """"734736 - 3D Game Engine I (Fall 2026)". Sandboxes have no term worth naming."""
    course = course or {}
    title = course.get("title") or course.get("name") or ""
    term = course.get("term_label") or ""
    if not title:
        return str(course_id)
    tail = f" ({term})" if term and term != OTHER_LABEL else ""
    head = trim(title, max(4, cap))
    return label(course_id, head + tail, cap + len(tail))


def room(base: Path, ident, deepest: int, cap: int) -> int:
    """How long a name may be at this level so the deepest path below still fits.

    `deepest` is the length of the longest path under the new folder, relative
    to it and including its leading separator.
    """
    used = len(str(Path(base).absolute())) + 1 + len(str(ident)) + len(SEP) + deepest
    return max(0, min(cap, MAX_PATH - used))
