"""What a person calls a course, from what Canvas calls it.

"202630 MAT 1313 002 College Algebra (Online)" reads "College Algebra", and
its badge code is "MAT 1313". Moved out of the term schedule, which Design
does not have, because the course list still needs both.
"""
from __future__ import annotations

import re

# A short course code pulled out of a Canvas course name such as
# "202630 MAT 2323 003 Statistics (Online)". Canvas's own course_code field is
# frequently null on these, so the name is the reliable source.
CODE = re.compile(r"\b([A-Z]{2,4})\s*[- ]?\s*(\d{4})\b")


def course_code(course: dict) -> str:
    """A short code for badges: "MAT 2323", falling back to the course name."""
    for field in (course.get("course_code"), course.get("name")):
        match = CODE.search(str(field or "").upper())
        if match:
            return f"{match.group(1)} {match.group(2)}"
    name = str(course.get("course_code") or course.get("name") or "").strip()
    return name[:14] or f"course {course.get('id')}"


# The registrar's prefix on a Canvas course name: a term code, the subject and
# catalogue number, then a section. "202630 IMT 1213 001 Game Theory and
# Mechanics" is four pieces of filing followed by the thing a person would
# actually call it.
RE_TERM_PREFIX = re.compile(r"^\s*\d{4,6}\s+")
RE_CODE_PREFIX = re.compile(r"^\s*[A-Z]{2,4}\s*-?\s*\d{3,4}\s+")
# A section is digits (001, 330) or a short all-caps tag (FOB). It is only
# looked for once a catalogue number has been removed, so "HC eSports" keeps its
# "HC" and a sandbox with no prefix at all is left alone.
RE_SECTION = re.compile(r"^(?:\d{2,4}|[A-Z]{2,4})\s+")
# A trailing "(Online)" is delivery, not the course. Only these words are
# removed, so a parenthetical that means something -- "(Lab)", "(Honors)" --
# stays on the name where its author put it.
RE_MODE_SUFFIX = re.compile(
    r"\s*\(\s*(?:online|web|hybrid|blended|remote|virtual|in[- ]?person|"
    r"face[- ]?to[- ]?face|f2f|a?synchronous)\s*\)\s*$", re.I)

def course_title(course: dict) -> str:
    """What a person would call this course: "Game Theory and Mechanics".

    The registrar's prefix and a trailing delivery mode both come off, so
    "202630 MAT 1313 002 College Algebra (Online)" reads "College Algebra".

    Two courses can end up with the same title -- this instructor teaches
    MAT 1313 and MAT 1314, both called College Algebra -- and that is accepted
    rather than papered over with the catalogue code. They keep separate badge
    colours, separate filter chips and separate counts, and the badge's tooltip
    carries the full Canvas name.
    """
    name = str(course.get("name") or "").strip()
    if not name:
        return course_code(course)

    rest = RE_TERM_PREFIX.sub("", name, count=1)
    trimmed = RE_CODE_PREFIX.sub("", rest, count=1)
    if trimmed != rest:
        # A section token only follows a catalogue number, and only strip it if
        # a real title survives: "IMT 2114 360 3D Game Engine I" must keep the
        # "3D", which is part of the name rather than a section.
        candidate = RE_SECTION.sub("", trimmed, count=1)
        if len(candidate.split()) >= 2:
            trimmed = candidate
    trimmed = RE_MODE_SUFFIX.sub("", trimmed)
    trimmed = trimmed.strip(" -\u2013\u2014:")
    return trimmed or name
