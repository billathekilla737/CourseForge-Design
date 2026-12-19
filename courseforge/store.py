"""On-disk layout for cached Canvas data.

    data/
      courses.json                         the courses this account is enrolled in
      found-courses.json                   courses opened from a search
      <course_id> - <title> (<term>)/      found by the number; see folders.py
        ledger.jsonl, record/, assistant/, build/ ...   each area's own files

Everything under data/ is gitignored. Nothing here holds a student: Design
never downloads a roster, a submission or a grade.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from . import folders
from . import fsutil


_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def safe_id(value) -> str:
    """One path segment that stays inside the data folder.

    Course and assignment ids arrive from the URL. A Canvas id is digits; the
    account-wide record uses the word "account". Anything with a dot or a
    separator in it is not an id and would name a folder somewhere else.
    """
    text = str(value)
    if not _ID.match(text):
        raise ValueError(f"{text!r} is not a course or assignment id")
    return text


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        # Jobs run concurrently; a read-modify-write of one file holds this.
        self._lock = threading.RLock()

    @property
    def lock(self) -> threading.RLock:
        """For callers that need to read-modify-write a file as one step."""
        return self._lock

    # ------------------------------------------------------------- locations
    # A new folder assumes the deepest path below it is about this long, so a
    # typical file still fits under Windows' 260 (folders.room).
    COURSE_DEPTH = 128

    def find_course_dir(self, course_id) -> Path | None:
        """The course's folder if it exists, under any name. Creates nothing."""
        return folders.find(self.root, safe_id(course_id))

    def course_dir(self, course_id) -> Path:
        path = self.find_course_dir(course_id)
        if path is None:
            cid = safe_id(course_id)
            course = next((c for c in self.courses() if str(c.get("id")) == cid), None)
            cap = folders.room(self.root, cid, self.COURSE_DEPTH, folders.COURSE_CAP)
            path = self.root / folders.course_label(course, cid, cap)
            path.mkdir(parents=True, exist_ok=True)
        return path

    # ------------------------------------------------------------ primitives
    def read(self, path: Path, default: Any = None) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return default

    def write(self, path: Path, payload: Any) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        fsutil.replace(tmp, path)  # atomic-ish: never leave a half-written file
        return path

    def read_text(self, path: Path, default: str = "") -> str:
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return default

    def write_text(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    # --------------------------------------------------------------- courses
    def courses(self) -> list[dict]:
        return self.read(self.root / "courses.json", []) or []

    def save_courses(self, courses: list[dict]) -> None:
        self.write(self.root / "courses.json", courses)
