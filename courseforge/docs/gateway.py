"""One gateway for every document kind: List, Fetch, (fixes), Push.

The five PowerShell gateways this replaces (Remediate-CanvasPptx, -Docx,
-PdfText, -OfficeText, Triage-CanvasPdfs) shared one shape and differed only
in which files they matched, which scanner they ran and which fixes file the
person (or the model) wrote. That shape lives here once; a `Kind` says what
differs.

    List   course files, unfiltered, matched here by extension or content type
           (a server-side type filter drops files uploaded with no type).
    Fetch  download `original.<ext>` per file under data/<cid>/docs/<kind>/<id>/
           beside a file.json, then run the kind's scan into work/.
    fixes  work/fixes.json (alt text, titles, heading promotions) or
           work/map.json (find -> replace), written by describe.py or a person.
    Push   apply -> fixed.<ext>, verify, and only then upload over the
           original: same name, same folder, on_duplicate=overwrite, so every
           link in the course keeps working. Dry run unless told otherwise.

Originals are never overwritten. A file that changed on Canvas since it was
fetched gets its old round moved to history/ before a fresh download.

Nothing here talks to the confirm gate or the ledger directly: `push` takes a
`gate` callable so the web route can pass `req.app._gate(...)` and the CLI can
pass a typed-yes prompt, and it returns what was written so the caller records
it. Every Canvas call goes through `app.content`, the client that cannot reach
student data.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import canvas_files
from ..canvas_files import file_ext
from .. import fsutil

AREA = "docs"


# --------------------------------------------------------------------------- kinds

class Adapter:
    """What differs per kind. Subclasses import their tool lazily so a missing
    library disables one kind, not the area."""

    module: str = ""

    def scan(self, original: Path, workdir: Path, options: dict) -> dict:
        raise NotImplementedError

    def apply(self, original: Path, fixes: dict, out: Path, options: dict) -> dict:
        raise NotImplementedError

    def verify(self, original: Path, fixed: Path, fixes: dict, options: dict) -> dict:
        raise NotImplementedError

    def summary(self, report: dict | None, fixes: dict | None) -> dict:
        """Counts the state table shows: issues, alt todo, hits, hazards."""
        return {}

    def has_fixes(self, report: dict | None, fixes: dict | None) -> bool:
        return False

    def changes(self, report: dict | None, fixes: dict | None) -> list[str]:
        """Plain phrases for the dry-run row: '3 alt texts', '1 slide title'."""
        return []

    def problem(self, report: dict | None) -> dict | None:
        """What is wrong with the original, worst first, or None if this kind
        does not judge accessibility (find and replace)."""
        return None


# What a Word or PowerPoint scan finds, as the Problem column says it. The
# column describes the original file, as the PDF one does; the Alt text
# column is where progress on the fixes shows. Severity is how hard Ally
# marks it down, so Worst first puts the files to open first at the top.
#   (severity, headline, one, many)
OFFICE_FINDINGS = [
    ("alt", 3, "Missing alt text", "picture with no usable description",
     "pictures with no usable description"),
    ("no_headings", 3, "No headings", "long document with no Heading styles",
     "long documents with no Heading styles"),
    ("untitled", 2, "Untitled slides", "slide with no title", "slides with no title"),
    ("tables", 2, "Tables without headers", "table with no header row",
     "tables with no header row"),
    ("skipped", 1, "Skipped heading level", "skipped heading level",
     "skipped heading levels"),
    ("faux", 1, "Bold used as headings", "bold line that looks like a heading",
     "bold lines that look like headings"),
    ("contrast", 1, "Low contrast", "run of text below 4.5:1, to check by eye",
     "runs of text below 4.5:1, to check by eye"),
]


def office_problem(report: dict | None) -> dict | None:
    if not report:
        return None
    if report.get("unsupported") or report.get("unreadable"):
        return LEGACY_PROBLEM
    issues = report.get("issues") or []
    types = [str(i.get("type") or "") for i in issues]
    counts = {
        "alt": sum(1 for im in (report.get("images") or []) if im.get("needs_alt")),
        "no_headings": types.count("no real headings"),
        "untitled": len(report.get("untitled") or []),
        "tables": sum(1 for t in (report.get("tables") or []) if not t.get("header_row")),
        "skipped": types.count("skipped heading level"),
        "faux": len(report.get("faux_heading_candidates") or []),
        "contrast": sum(1 for t in types if t.startswith("low-contrast")),
    }
    found = [(sev, head, "%d %s" % (counts[k], one if counts[k] == 1 else many))
             for k, sev, head, one, many in OFFICE_FINDINGS if counts[k]]
    if not found:
        return {"label": "No problems found", "why": "", "severity": 0, "count": 0}
    sev, head, _ = found[0]          # OFFICE_FINDINGS is already worst first
    return {"label": head, "why": " · ".join(f[2] for f in found),
            "severity": sev, "count": sum(counts.values())}


def problem_now(problem: dict | None, fixed: str = "", now: str = "") -> dict | None:
    """The Problem cell says what the ORIGINAL had wrong. This adds where the
    file stands now, so a file that has been fixed stops reading as if nobody
    had touched it:

        fixed  "canvas" (the fixed copy is in Canvas), "here" (fixed on this
               computer, not uploaded) or "" (something is still to do)
        now    one sentence about the copy on this computer
        severity_now  what Worst first sorts by: 0 once it is fixed

    A new dict every time; the problem passed in is never changed."""
    if not problem:
        return problem
    out = dict(problem)
    out["fixed"] = fixed if problem.get("severity") else ""
    out["now"] = now if problem.get("severity") else ""
    out["severity_now"] = 0 if out["fixed"] else int(problem.get("severity") or 0)
    return out


LEGACY_PROBLEM = {"label": "Old format", "severity": 3, "count": 1,
                  "why": "A .ppt or .doc file. Fetch & scan converts it to .pptx or .docx on this "
                         "computer; Upload then puts the new copy in Canvas in place of the old one"}


class _AltAdapter(Adapter):
    """pptx and docx: alt text, structure, opt-in appearance changes."""

    def _mod(self):
        import importlib
        return importlib.import_module(f"courseforge.docs.{self.module}")

    def scan(self, original, workdir, options):
        return self._mod().scan_report(str(original), str(workdir))

    def apply(self, original, fixes, out, options):
        return self._mod().apply(str(original), fixes, str(out))

    def verify(self, original, fixed, fixes, options):
        return self._mod().verify(str(original), str(fixed), fixes)

    def summary(self, report, fixes):
        from . import review
        report = report or {}
        fixes = fixes or {}
        images = report.get("images") or []
        todo = [im for im in images if im.get("needs_alt")]
        pics = review.picture_counts(fixes, [im["key"] for im in todo])
        return {
            "issues": len(report.get("issues") or []),
            "hard_issues": report.get("hard_issues", len(report.get("issues") or [])),
            "report_only": report.get("report_only", 0),
            "images": len(images),
            # alt_todo: pictures the uploaded copy would carry with no
            # description a person stands behind (drafts and nothing alike).
            # alt_drafts and alt_missing split it; alt_done is accepted.
            "alt_todo": pics["drafts"] + pics["none"],
            "alt_drafts": pics["drafts"],
            "alt_missing": pics["none"],
            "alt_done": pics["described"],
            "untitled": len(report.get("untitled") or []),
            "tables_without_header": sum(1 for t in (report.get("tables") or [])
                                         if not t.get("header_row")),
            "heading_candidates": len(report.get("faux_heading_candidates") or []),
        }

    def problem(self, report):
        return office_problem(report)

    def has_fixes(self, report, fixes):
        from . import review
        fixes = review.applied(fixes)      # a draft is not a fix until a person accepts it
        if any(v is not None for v in (fixes.get("alts") or {}).values()):
            return True
        if any((v or "").strip() for v in (fixes.get("titles") or {}).values()):
            return True
        if any(v not in (None, "", 0, "0") for v in (fixes.get("headings") or {}).values()):
            return True
        if fixes.get("table_headers", True) and report:
            return any(not t.get("header_row") for t in (report.get("tables") or []))
        return False

    def changes(self, report, fixes):
        from . import review
        fixes = review.applied(fixes)
        out = []
        alts = {k: v for k, v in (fixes.get("alts") or {}).items() if v is not None}
        described = sum(1 for v in alts.values() if (v or "").strip())
        decorative = len(alts) - described
        if described:
            out.append(_n(described, "alt text"))
        if decorative:
            out.append(_n(decorative, "decorative mark"))
        titles = sum(1 for v in (fixes.get("titles") or {}).values() if (v or "").strip())
        if titles:
            out.append(_n(titles, "slide title"))
        heads = sum(1 for v in (fixes.get("headings") or {}).values()
                    if v not in (None, "", 0, "0"))
        if heads:
            out.append(_n(heads, "heading promotion"))
        if fixes.get("table_headers", True) and report:
            n = sum(1 for t in (report.get("tables") or []) if not t.get("header_row"))
            if n:
                out.append(_n(n, "table header row"))
        return out


class PptxAdapter(_AltAdapter):
    module = "pptx"


class DocxAdapter(_AltAdapter):
    module = "docx"


class _MapAdapter(Adapter):
    """pdf-text and office-text: a find -> replace map, scanned with a regex."""

    def _mod(self):
        import importlib
        return importlib.import_module(f"courseforge.docs.{self.module}")

    def scan(self, original, workdir, options):
        pattern = options.get("pattern") or ""
        return self._mod().scan_file(str(original), pattern or r"(?!x)x")

    def summary(self, report, fixes):
        report = report or {}
        fixes = normalize_map(fixes)
        haz = []
        h = report.get("hazards") or {}
        if report.get("unsupported"):
            haz.append("legacy format: convert to .docx/.pptx/.xlsx first")
        if report.get("unreadable"):
            haz.append("unreadable: %s" % report.get("reason", ""))
        if h.get("signed"):
            haz.append("digitally signed: editing invalidates the signature")
        if h.get("low_text_pages"):
            haz.append("pages with little or no text: %s" %
                       ", ".join(map(str, h["low_text_pages"][:8])))
        if h.get("toc_entries"):
            haz.append("has an outline with %d entries" % h["toc_entries"])
        return {
            "hits": len(report.get("hits") or []),
            "issues": len(report.get("hits") or []),
            "hard_issues": len(report.get("hits") or []),
            "pages": report.get("pages"),
            "hazards": haz,
            "mappings": len(fixes.get("map") or []),
            "fills": len(fixes.get("fill") or []),
            "unsupported": bool(report.get("unsupported")),
        }

    def has_fixes(self, report, fixes):
        fixes = normalize_map(fixes)
        return bool(fixes.get("map") or fixes.get("fill") or
                    fixes.get("set_author") is not None or
                    fixes.get("set_title") is not None or
                    fixes.get("set_lastmodifiedby") is not None)

    def changes(self, report, fixes):
        fixes = normalize_map(fixes)
        out = []
        if fixes.get("map"):
            out.append(_n(len(fixes["map"]), "text replacement"))
        if fixes.get("fill"):
            out.append(_n(len(fixes["fill"]), "form value"))
        for k in ("set_author", "set_title", "set_lastmodifiedby"):
            if fixes.get(k) is not None:
                out.append(k.replace("set_", "").replace("lastmodifiedby", "last modified by"))
        return out


class PdfTextAdapter(_MapAdapter):
    module = "pdf_text"

    def apply(self, original, fixes, out, options):
        mod = self._mod()
        fixes = normalize_map(fixes)
        src = original
        result: dict[str, Any] = {"ok": True, "notes": [], "problems": []}
        if fixes.get("fill"):
            filled = out.with_name("filled.pdf")
            r = mod.fill_map(str(src), fixes["fill"], str(filled),
                             allow_signed=bool(fixes.get("allow_signed")),
                             strip_signature=bool(fixes.get("strip_signature")))
            result["fill"] = r
            result["notes"] += r.get("notes", [])
            if r.get("refused") or not r.get("ok"):
                result["ok"] = False
                result["refused"] = bool(r.get("refused"))
                result["problems"].append(
                    "form values were not written: " +
                    (r.get("reason") or "; ".join(
                        [u for u in r.get("unplaced", [])] +
                        ["#%s collides: %s" % (c["idx"], "; ".join(c["problems"]))
                         for c in r.get("collisions", [])]) or "see report"))
                return result
            src = filled
        r = mod.apply_map(str(src), fixes.get("map") or [], str(out),
                          set_author=fixes.get("set_author"), set_title=fixes.get("set_title"),
                          update_toc=bool(fixes.get("update_toc")),
                          allow_signed=bool(fixes.get("allow_signed")),
                          strip_signature=bool(fixes.get("strip_signature")))
        result["replace"] = r
        result["notes"] += r.get("notes", [])
        if r.get("refused"):
            result.update(ok=False, refused=True)
            result["problems"].append("the PDF is digitally signed; editing would invalidate "
                                      "the signature (choose strip signature or allow signed)")
        elif not r.get("ok"):
            result["ok"] = False
            result["problems"] += r.get("problems", [])
        return result

    def verify(self, original, fixed, fixes, options):
        fixes = normalize_map(fixes)
        r = self._mod().verify_file(str(original), str(fixed), fixes.get("map") or [])
        return {"ok": r["ok"], "checks": {"opens": r.get("opens", False),
                                          "pages_same": r.get("pages_same", False),
                                          "text_replaced": not any(r["residual"].values())},
                "problems": r["problems"], "residual": r["residual"]}


class OfficeTextAdapter(_MapAdapter):
    module = "office_text"

    def apply(self, original, fixes, out, options):
        fixes = normalize_map(fixes)
        r = self._mod().apply_map(str(original), fixes.get("map") or [], str(out),
                                  set_author=fixes.get("set_author"),
                                  set_lastmodifiedby=fixes.get("set_lastmodifiedby"))
        r.setdefault("problems", [])
        if r.get("refused"):
            r["problems"].append(r.get("reason", "unsupported file"))
        return r

    def verify(self, original, fixed, fixes, options):
        fixes = normalize_map(fixes)
        r = self._mod().verify_file(str(fixed), fixes.get("map") or [])
        return {"ok": r["ok"], "checks": {"zip_ok": r["zip_ok"],
                                          "text_replaced": not any(r["residual"].values())},
                "problems": r["problems"], "residual": r["residual"]}


class TriageAdapter(Adapter):
    module = "pdf_triage"

    def scan(self, original, workdir, options):
        from . import pdf_triage
        return pdf_triage.triage_one(str(original))

    def summary(self, report, fixes):
        report = report or {}
        return {"cls": report.get("cls"), "severity": report.get("severity"),
                "pages": report.get("pages"), "note": report.get("note"),
                "issues": 1 if (report.get("severity") or 0) >= 2 else 0,
                "hard_issues": 1 if (report.get("severity") or 0) >= 2 else 0}


@dataclass(frozen=True)
class Kind:
    id: str
    label: str
    singular: str
    plural: str
    exts: tuple
    legacy_exts: tuple
    adapter: Adapter
    fixes_name: str
    tools: tuple
    needs_pattern: bool = False
    report_only: bool = False
    has_alt: bool = False
    scan_name: str = "report.json"
    describe_label: str = ""
    verb: str = "fixed"


def _n(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


KINDS: dict[str, Kind] = {
    "pptx": Kind("pptx", "PowerPoint", "PowerPoint file", "PowerPoint files",
                 (".pptx",), (".ppt",), PptxAdapter(), "fixes.json",
                 ("python_pptx",), has_alt=True, describe_label="Describe images with Claude"),
    "docx": Kind("docx", "Word", "Word document", "Word documents",
                 (".docx",), (".doc",), DocxAdapter(), "fixes.json",
                 ("python_docx",), has_alt=True, describe_label="Describe images with Claude"),
    "pdf-text": Kind("pdf-text", "PDF text", "PDF file", "PDF files",
                     (".pdf",), (), PdfTextAdapter(), "map.json",
                     ("pymupdf",), needs_pattern=True, scan_name="scan.json", verb="edited"),
    "office-text": Kind("office-text", "Office text", "Office file", "Office files",
                        (".docx", ".pptx", ".xlsx"), (".doc", ".ppt", ".xls"),
                        OfficeTextAdapter(), "map.json", (), needs_pattern=True,
                        scan_name="scan.json", verb="edited"),
    "triage": Kind("triage", "PDF triage", "PDF file", "PDF files",
                   (".pdf",), (), TriageAdapter(), "", ("pypdf",),
                   report_only=True, scan_name="triage.json"),
}


def kind_of(kind_id: str) -> Kind:
    try:
        return KINDS[kind_id]
    except KeyError:
        raise ValueError(f"unknown document kind {kind_id!r}; one of {', '.join(KINDS)}") from None


CONTENT_TYPES = {ext: ct for ct, ext in canvas_files.DOC_TYPES.items()}
# What an old binary Office file becomes when it is converted here.
MODERN = {".ppt": ".pptx", ".doc": ".docx", ".xls": ".xlsx"}


# --------------------------------------------------------------------------- helpers

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False)
    fsutil.replace(tmp, path)


def sha_of(data) -> str:
    blob = json.dumps(data, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def normalize_map(fixes) -> dict:
    """map.json may be the old bare list [{find, replace}] or a dict with
    map / fill / set_author / set_title / update_toc / allow_signed / strip_signature."""
    if fixes is None:
        return {"map": []}
    if isinstance(fixes, list):
        return {"map": [m for m in fixes if isinstance(m, dict) and m.get("find")]}
    if isinstance(fixes, dict):
        out = dict(fixes)
        raw = out.get("map") or []
        if isinstance(raw, dict):
            raw = [{"find": k, "replace": v} for k, v in raw.items()]
        out["map"] = [m for m in raw if isinstance(m, dict) and m.get("find")]
        out["fill"] = [f for f in (out.get("fill") or []) if isinstance(f, dict) and f.get("text")]
        return out
    return {"map": []}


class _Quiet:
    """A log that goes nowhere, for library callers and tests."""

    def __call__(self, message, done=None, total=None):
        pass

    def item(self, key, state, detail="", finished=False):
        pass


class Printer:
    """A log that prints, for the command line."""

    def __call__(self, message, done=None, total=None):
        print(message if total is None else f"[{done}/{total}] {message}")

    def item(self, key, state, detail="", finished=False):
        pass


QUIET = _Quiet()


class Refused(Exception):
    """A push the person did not confirm on the command line."""


def kind_dir(app, cid, kind: Kind) -> Path:
    path = Path(app.course_dir(cid)) / AREA / kind.id
    path.mkdir(parents=True, exist_ok=True)
    return path


def item_dir(app, cid, kind: Kind, file_id) -> Path:
    return kind_dir(app, cid, kind) / str(file_id)


def course_name(app, cid) -> str:
    try:
        for c in app.store.courses() or []:
            if str(c.get("id")) == str(cid):
                return c.get("name") or c.get("course_code") or f"course {cid}"
    except Exception:  # noqa: BLE001
        pass
    return f"course {cid}"


_TOOLS_CACHE: dict = {"at": 0.0, "info": None}
_TOOLS_TTL_S = 30.0


def tool_needs(app, kind: Kind) -> list[str]:
    """Names of the missing tools this kind depends on, or [].

    `tools.detect` starts a process per binary, and the page asks for state
    every few seconds, so the answer is kept for half a minute. A tool that
    was just installed shows up on the next poll after that.
    """
    if not kind.tools:
        return []
    import time
    now = time.time()
    info = _TOOLS_CACHE["info"]
    if info is None or now - _TOOLS_CACHE["at"] > _TOOLS_TTL_S:
        try:
            from .. import tools
            info = tools.detect(getattr(app, "cfg", None))
        except Exception:  # noqa: BLE001
            return []
        _TOOLS_CACHE.update(at=now, info=info)
    return [t for t in kind.tools if not (info.get(t) or {}).get("ok")]


# --------------------------------------------------------------------------- per item

@dataclass
class Item:
    meta: dict
    dir: Path
    kind: Kind
    report: dict | None = None
    fixes: dict | None = None
    verify: dict | None = None
    push: dict | None = None
    extra: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        return str(self.meta.get("id"))

    @property
    def ext(self) -> str:
        return self.meta.get("ext") or file_ext(self.meta)

    @property
    def original(self) -> Path:
        return self.dir / f"original{self.ext}"

    @property
    def work_ext(self) -> str:
        """The format the file is worked on in: an old .ppt is worked on as
        the .pptx it was converted to."""
        return MODERN.get(self.ext, self.ext) if self.legacy else self.ext

    @property
    def converted(self) -> Path:
        return self.dir / f"converted{self.work_ext}"

    @property
    def source(self) -> Path:
        """What is scanned, fixed and checked: the original, or for an old
        format, the copy converted from it on this computer."""
        return self.converted if self.legacy else self.original

    @property
    def fixed(self) -> Path:
        return self.dir / f"fixed{self.work_ext}"

    @property
    def work(self) -> Path:
        return self.dir / "work"

    @property
    def fixes_path(self) -> Path:
        return self.work / self.kind.fixes_name

    @property
    def report_path(self) -> Path:
        return self.work / self.kind.scan_name

    @property
    def legacy(self) -> bool:
        return self.ext in self.kind.legacy_exts

    @property
    def fixes_sha(self) -> str:
        """What goes into the file, fingerprinted. For Word and PowerPoint that
        is the accepted view only: a new draft from Claude changes nothing that
        would be uploaded, so it does not make a file look changed."""
        if self.kind.has_alt and self.fixes:
            from . import review
            return sha_of(review.applied(self.fixes))
        return sha_of(self.fixes or {})

    def load(self) -> "Item":
        self.report = read_json(self.report_path)
        self.fixes = read_json(self.fixes_path) if self.kind.fixes_name else None
        self.verify = read_json(self.dir / "verify.json")
        self.push = read_json(self.dir / "push.json")
        if self.kind.has_alt and isinstance(self.fixes, dict) and \
                self.fixes.get("review_version") is None:
            self._migrate_review()
        return self

    def _migrate_review(self) -> None:
        """Read once: descriptions Claude wrote before review existed become
        drafts, unless the file went up to Canvas with them (see
        review.migrate_fixes). The upload and check records are re-keyed to the
        new fingerprint so a file already uploaded still reads as uploaded."""
        from . import review
        with review.FIXES_LOCK:
            fresh = read_json(self.fixes_path)
            if not isinstance(fresh, dict) or fresh.get("review_version") is not None:
                self.fixes = fresh if isinstance(fresh, dict) else self.fixes
                return
            old_sha = sha_of(fresh)
            push = self.push or {}
            # Uploaded as it stands, by either fingerprint: the old one, or the
            # new one if a run stopped after re-keying the records below but
            # before saving fixes.json (the records are written first, so a
            # crash between the two can never make an uploaded file look new).
            as_uploaded = review.migrate_fixes(fresh, True)
            sha_if_uploaded = sha_of(review.applied(as_uploaded))
            uploaded = bool(push) and push.get("fixes_sha") in (old_sha, sha_if_uploaded)
            migrated = as_uploaded if uploaded else review.migrate_fixes(fresh, False)
            drafts = any(s == review.DRAFT for s in (migrated.get("sources") or {}).values())
            new_sha = sha_of(review.applied(migrated)) if migrated else sha_of({})
            # Re-key only when what goes into the file is unchanged: a fixed
            # copy built with Claude's words in it must be built again.
            if not drafts and new_sha != old_sha:
                for name, rec in (("push.json", self.push), ("verify.json", self.verify)):
                    if rec and rec.get("fixes_sha") == old_sha:
                        rec["fixes_sha"] = new_sha
                        write_json(self.dir / name, rec)
            write_json(self.fixes_path, migrated)
            self.fixes = migrated

    @property
    def converts(self) -> bool:
        """An old .ppt or .doc on a tab that converts it (Word, PowerPoint)."""
        return self.legacy and self.kind.has_alt

    def has_changes(self) -> bool:
        """Something to send: saved fixes, or, for an old format, the
        conversion itself, which is the fix Ally cares about most."""
        if self.converts and self.converted.is_file():
            return True
        return bool(self.report) and bool(self.kind.adapter.has_fixes(self.report, self.fixes))

    def state(self) -> str:
        if self.legacy and not self.converts:
            return "unsupported"
        if not self.original.is_file():
            return "not fetched"
        if self.converts and not self.converted.is_file():
            return "unsupported"
        if self.kind.report_only:
            return "triaged" if self.report else "not scanned"
        if self.report is None:
            return "not scanned"
        if self.report.get("unsupported") or self.report.get("unreadable"):
            return "unsupported"
        has = self.has_changes()
        if self.converts and self.push and self.push.get("replace"):
            return "replaced"
        if self.push and self.push.get("fixes_sha") == self.fixes_sha and has:
            return "pushed"
        if not has:
            return "scanned"
        if self.verify and self.verify.get("fixes_sha") == self.fixes_sha:
            return "verified" if self.verify.get("ok") else "failed"
        return "fixes ready"

    def row(self) -> dict:
        s = self.kind.adapter.summary(self.report, self.fixes) if self.report else {}
        fetched = self.meta.get("fetched_at")
        return {
            "id": self.id,
            "name": self.meta.get("display_name") or "",
            "folder_id": self.meta.get("folder_id"),
            "folder": self.meta.get("folder") or "",
            "size": self.meta.get("size"),
            "content_type": self.meta.get("content_type") or "",
            "ext": self.ext,
            "modified": self.meta.get("updated_at") or self.meta.get("modified_at") or "",
            "state": self.state(),
            "fetched_at": fetched,
            "scanned": self.report is not None,
            "has_fixes": self.has_changes(),
            "changes": self.changes(),
            "legacy": self.legacy,
            "converted": self.converts and self.converted.is_file(),
            "convert_error": (read_json(self.dir / "convert.json") or {}).get("error") if self.converts else None,
            "new_name": self.new_name if self.converts else None,
            "verify": ({"ok": self.verify.get("ok"), "checks": self.verify.get("checks", {}),
                        "problems": self.verify.get("problems", []),
                        "remaining_hard": self.verify.get("remaining_hard"),
                        "stale": self.verify.get("fixes_sha") != self.fixes_sha}
                       if self.verify else None),
            "pushed_at": (self.push or {}).get("at"),
            # The file that took an old .ppt/.doc's place, so "Open in Canvas"
            # opens what students now see and not the hidden original.
            "new_id": (self.push or {}).get("new_id") if (self.push or {}).get("replace") else None,
            "canvas_changed": bool(self.extra.get("canvas_changed")),
            "problem": self._problem(),
            **s,
        }

    @property
    def new_name(self) -> str:
        name = self.meta.get("display_name") or f"file{self.ext}"
        return str(Path(name).with_suffix(self.work_ext)) if self.legacy else name

    def changes(self) -> list[str]:
        out = self.kind.adapter.changes(self.report, self.fixes) if self.report else []
        if self.converts and self.converted.is_file():
            out = [f"converted to {self.work_ext}"] + list(out)
        return out

    def _problem(self):
        """What the original had wrong, and where the file stands now."""
        found = self._problem_found()
        if not found or not found.get("severity") or self.kind.report_only:
            return problem_now(found)
        state = self.state()
        checked = bool(self.verify and self.verify.get("fixes_sha") == self.fixes_sha)
        left = (self.verify or {}).get("remaining_hard") if checked else None
        still = ("" if not left else " %d accessibility problem%s still in it."
                 % (left, " is" if left == 1 else "s are"))
        if state in ("pushed", "replaced"):
            return problem_now(found, "" if left else "canvas", "The fixed copy is in Canvas." + still)
        if state == "verified":
            if left:
                return problem_now(found, "", "The fixed copy passed its safety check." + still)
            return problem_now(found, "here", "Fixed in the copy on this computer. Upload puts it in Canvas.")
        if state == "failed":
            return problem_now(found, "", "The fixed copy did not pass its check, so it is not uploaded. "
                                          "Open the file's row in Review to see why.")
        if state == "fixes ready":
            return problem_now(found, "", "Fixes are saved on this computer and not checked yet. "
                                          "Apply checks them.")
        return problem_now(found)

    def _problem_found(self):
        # A .ppt or .doc is known to be a problem from its name alone, before
        # anything is downloaded; everything else needs the scan.
        if self.legacy and self.kind.adapter.problem({"unsupported": True}) is not None:
            replaced = bool(self.push and self.push.get("replace"))
            if self.converts and self.converted.is_file() and self.report:
                found = self.kind.adapter.problem(self.report) or {}
                if replaced:
                    return found or None
                why = (f"Converted to {self.work_ext} here; Upload puts it in Canvas in place of "
                       f"the {self.ext} and repoints every link to it")
                if found.get("severity"):
                    why += " · also: " + found.get("why", found.get("label", ""))
                return {**LEGACY_PROBLEM, "why": why}
            return LEGACY_PROBLEM
        return self.kind.adapter.problem(self.report) if self.report else None


def _meta_from_canvas(f: dict) -> dict:
    return {
        "id": f.get("id"),
        "display_name": f.get("display_name") or f.get("filename") or "",
        "folder_id": f.get("folder_id"),
        "size": f.get("size"),
        "content_type": f.get("content-type") or f.get("content_type") or "",
        "url": f.get("url") or "",
        "updated_at": f.get("updated_at") or f.get("modified_at") or "",
        "ext": file_ext(f),
        "hidden": bool(f.get("hidden")),
        "locked": bool(f.get("locked")),
        "locked_for_user": bool(f.get("locked_for_user")),
    }


def listed_files(app, cid, kind: Kind) -> dict:
    return read_json(kind_dir(app, cid, kind) / "files.json", {"at": None, "files": [], "folders": {}}) or \
        {"at": None, "files": [], "folders": {}}


def items(app, cid, kind: Kind, file_ids=None) -> list[Item]:
    """Every listed file as an Item, with local state loaded. Files that were
    fetched but have since left the listing are kept, marked missing."""
    listed = listed_files(app, cid, kind)
    folders = listed.get("folders") or {}
    wanted = {str(x) for x in (file_ids or [])} or None
    out: list[Item] = []
    seen = set()
    for f in listed.get("files") or []:
        fid = str(f.get("id"))
        if wanted and fid not in wanted:
            continue
        seen.add(fid)
        d = item_dir(app, cid, kind, fid)
        meta = dict(f)
        saved = read_json(d / "file.json")
        if saved:
            meta["fetched_at"] = saved.get("fetched_at")
            meta["fetched_size"] = saved.get("size")
        meta["folder"] = folders.get(str(f.get("folder_id")), "")
        it = Item(meta=meta, dir=d, kind=kind).load()
        if saved and saved.get("size") not in (None, f.get("size")) and it.original.is_file():
            it.extra["canvas_changed"] = it.push is None or it.push.get("size") != f.get("size")
        out.append(it)
    base = kind_dir(app, cid, kind)
    for d in sorted(p for p in base.iterdir() if p.is_dir() and p.name.isdigit()):
        if d.name in seen or (wanted and d.name not in wanted):
            continue
        saved = read_json(d / "file.json")
        if not saved:
            continue
        saved["folder"] = folders.get(str(saved.get("folder_id")), "")
        it = Item(meta=saved, dir=d, kind=kind).load()
        it.extra["missing_on_canvas"] = bool(listed.get("at"))
        out.append(it)
    out.sort(key=lambda it: (it.meta.get("folder") or "", (it.meta.get("display_name") or "").lower()))
    return out


# --------------------------------------------------------------------------- verbs

def list_files(app, cid, kind: Kind, log=QUIET) -> dict:
    """Refresh the course file list from Canvas and keep the ones this kind handles."""
    log(f"reading the file list of {course_name(app, cid)}")
    raw = app.content.course_files(cid)
    folders = folder_names(app, cid, log)
    out = store_listing(app, cid, kind, raw, folders)
    log(f"{out['listed']} {kind.plural if out['listed'] != 1 else kind.singular} among {len(raw)} files")
    return out


def folder_names(app, cid, log=QUIET) -> dict[str, str]:
    """Folder id to its path in the course's Files. Empty when Canvas will not say."""
    folders: dict[str, str] = {}
    try:
        for fo in app.content.course_folders(cid):
            folders[str(fo.get("id"))] = fo.get("full_name") or fo.get("name") or ""
    except Exception as exc:  # noqa: BLE001
        log(f"could not read folder names ({exc}); files are listed without them")
    return folders


def store_listing(app, cid, kind: Kind, raw: list, folders: dict) -> dict:
    """Keep, of a course file list already read from Canvas, the files this
    kind handles. Apart from list_files so one read of the course can fill
    every kind's list (hub/filelist.py does that when a course is opened)."""
    match = set(kind.exts) | set(kind.legacy_exts)
    files = [_meta_from_canvas(f) for f in raw if file_ext(f) in match]
    data = {"at": now_iso(), "files": files, "folders": folders, "total_files": len(raw)}
    write_json(kind_dir(app, cid, kind) / "files.json", data)
    # The list reads again, so a note saying it could not be read is out of date.
    if (last_fetch(app, cid, kind) or {}).get("list_failed"):
        (kind_dir(app, cid, kind) / LAST_FETCH).unlink(missing_ok=True)
    return {"listed": len(files), "total": len(raw), "at": data["at"]}


def _archive_round(it: Item, log) -> None:
    """Canvas has a different file than the one fetched: keep the old round."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    hist = it.dir / "history" / stamp
    hist.mkdir(parents=True, exist_ok=True)
    for p in list(it.dir.iterdir()):
        if p.name == "history":
            continue
        shutil.move(str(p), str(hist / p.name))
    log(f"{it.meta.get('display_name')}: the file on Canvas changed since it was fetched; "
        f"the earlier round is kept under history/{stamp}")


def scan_item(app, cid, kind: Kind, it: Item, options: dict | None = None, log=QUIET) -> dict:
    options = dict(options or {})
    if kind.needs_pattern and not options.get("pattern"):
        options["pattern"] = current_pattern(app, cid, kind)
    it.work.mkdir(parents=True, exist_ok=True)
    report = kind.adapter.scan(it.source, it.work, options)
    if kind.needs_pattern:
        report["pattern"] = options.get("pattern") or ""
    report["scanned_at"] = now_iso()
    write_json(it.report_path, report)
    it.report = report
    return report


def current_pattern(app, cid, kind: Kind) -> str:
    return (read_json(kind_dir(app, cid, kind) / "pattern.json", {}) or {}).get("pattern", "")


def set_pattern(app, cid, kind: Kind, pattern: str, log=QUIET) -> dict:
    """Remember the regex for this kind and rescan every fetched file with it."""
    if not kind.needs_pattern:
        raise ValueError(f"{kind.label} does not scan with a pattern")
    pattern = (pattern or "").strip()
    if pattern:
        re.compile(pattern)
    write_json(kind_dir(app, cid, kind) / "pattern.json", {"pattern": pattern, "at": now_iso()})
    scanned = 0
    todo = [it for it in items(app, cid, kind) if it.original.is_file() and not it.legacy]
    for n, it in enumerate(todo, 1):
        log(f"scanning {it.meta.get('display_name')}", n, len(todo))
        scan_item(app, cid, kind, it, {"pattern": pattern}, log)
        scanned += 1
    return {"pattern": pattern, "scanned": scanned}


LAST_FETCH = "fetch-last.json"


def last_fetch(app, cid, kind: Kind) -> dict | None:
    """What the last Fetch and scan could not do, for the page to show."""
    return read_json(kind_dir(app, cid, kind) / LAST_FETCH)


def _log_failure(log, f: dict, n=None, total=None) -> None:
    log(f"{f['name']}: {f['sentence']}" if f.get("name") else f["sentence"], n, total)
    if f.get("detail"):
        log(f"   for IT: {f['detail']}")


def list_failure(app, cid, kind: Kind, exc: BaseException, log=QUIET) -> dict:
    """The file list itself could not be read: say which kind of failure it
    was, keep every file already on this computer, and remember it for the page."""
    failure = canvas_files.classify_failure(exc, "list")
    _log_failure(log, {**failure, "name": ""})
    kept = sum(1 for it in items(app, cid, kind) if it.original.is_file())
    outcome = canvas_files.fetch_outcome(downloaded=0, kept=kept, failures=[],
                                         list_failed=failure, at=now_iso())
    write_json(kind_dir(app, cid, kind) / LAST_FETCH, outcome)
    return outcome


def fetch(app, cid, kind: Kind, file_ids=None, pattern: str | None = None,
          log=QUIET, refresh_list: bool = True) -> dict:
    """Download the originals (once) and scan them.

    One file failing does not stop the others. Every file that was not
    downloaded or scanned is named with its class (not allowed, the network,
    the file, Canvas busy) and a sentence; what did download stays here and is
    not downloaded again. A list that cannot be read is said plainly."""
    if refresh_list or not listed_files(app, cid, kind).get("at"):
        try:
            list_files(app, cid, kind, log)
        except Exception as exc:  # noqa: BLE001
            outcome = list_failure(app, cid, kind, exc, log)
            return {"fetched": 0, "scanned": 0, "kept": outcome["kept"], "converted": 0,
                    "unsupported": [], "failures": [], "list_failed": outcome["list_failed"],
                    "outcome": outcome}
    if kind.needs_pattern and pattern is not None:
        pattern = pattern.strip()
        if pattern:
            re.compile(pattern)
        write_json(kind_dir(app, cid, kind) / "pattern.json", {"pattern": pattern, "at": now_iso()})
    options = {"pattern": current_pattern(app, cid, kind)} if kind.needs_pattern else {}
    todo = [it for it in items(app, cid, kind, file_ids) if not it.extra.get("missing_on_canvas")]
    # A run over a few files (Try again, or ticked ones) keeps the earlier
    # failures of the files it did not try, and names any it was asked for
    # that the course no longer has, rather than saying all is well.
    previous = last_fetch(app, cid, kind)
    partial = bool(file_ids)
    gone: list[dict] = []
    if partial:
        present = {it.id for it in todo}
        names = {str(f.get("id")): f.get("name")
                 for f in canvas_files._earlier_failures(previous)}
        gone = [canvas_files.gone_entry(x, names.get(str(x)))
                for x in file_ids if str(x) not in present]
        for f in gone:
            _log_failure(log, f)
    fetched = scanned = skipped = converted = 0
    unsupported: list[str] = []
    failures: list[dict] = []
    total = len(todo)
    for n, it in enumerate(todo, 1):
        name = it.meta.get("display_name") or it.id
        if it.legacy and not it.converts:
            unsupported.append(name)
            it.dir.mkdir(parents=True, exist_ok=True)
            write_json(it.dir / "file.json", {**_saved_meta(it.meta), "fetched_at": None,
                                              "unsupported": "legacy binary Office format"})
            log(f"{name}: legacy format, cannot be read here; convert it to "
                f"{'.pptx' if it.ext == '.ppt' else '.docx' if it.ext == '.doc' else '.xlsx'} first",
                n, total)
            continue
        stage = "download"
        try:
            if it.original.is_file() and it.extra.get("canvas_changed"):
                _archive_round(it, log)
                it.load()
            if it.original.is_file():
                skipped += 1
                log(f"{name}: already fetched, keeping the original", n, total)
            else:
                log(f"downloading {name}", n, total)
                log.item(name, "working", "downloading")
                it.dir.mkdir(parents=True, exist_ok=True)
                app.content.download_file(it.meta["url"], it.original, it.meta.get("size"))
                fetched += 1
            # From here on the file is on this computer: a failure is reading
            # it here (open in Word, damaged), never a download problem.
            stage = "scan"
            write_json(it.dir / "file.json", {**_saved_meta(it.meta), "fetched_at": now_iso()})
            if it.converts and not it.converted.is_file():
                from . import convert
                log.item(name, "working", f"converting to {it.work_ext}")
                log(f"{name}: converting to {it.work_ext} on this computer", n, total)
                res = convert.convert(it.original, it.converted)
                write_json(it.dir / "convert.json", {**res, "at": now_iso()})
                if not res["ok"]:
                    unsupported.append(name)
                    log(f"{name}: not converted: {res['error']}", n, total)
                    log.item(name, "error", "not converted", finished=True)
                    continue
                converted += 1
            log.item(name, "working", "scanning")
            scan_item(app, cid, kind, it, options, log)
            scanned += 1
            log.item(name, "done", "", finished=True)
        except Exception as exc:  # noqa: BLE001
            f = canvas_files.failure_entry(exc, it.id, name, it.ext, it.meta, stage=stage)
            failures.append(f)
            _log_failure(log, f, n, total)
            log.item(name, "error", f["label"].lower(), finished=True)
    if kind.report_only:
        write_triage(app, cid, kind)
    failures = canvas_files.merged_failures(previous, file_ids, failures + gone, partial)
    outcome = canvas_files.fetch_outcome(downloaded=fetched, kept=skipped, failures=failures,
                                         scanned=scanned, at=now_iso())
    write_json(kind_dir(app, cid, kind) / LAST_FETCH, outcome)
    out = {"fetched": fetched, "scanned": scanned, "kept": skipped, "converted": converted,
           "unsupported": unsupported, "failures": failures, "list_failed": None,
           "outcome": outcome}
    log(f"fetched {fetched}, scanned {scanned}, kept {skipped} already on this computer"
        + (f", converted {converted} from an old format" if converted else "")
        + (f", {len(unsupported)} old-format files could not be converted" if unsupported else "")
        + (f", {len(failures)} could not be fetched or scanned" if failures else ""))
    if outcome["all_network"] and len(failures) > 1:
        log("every one of them failed the same way: this computer could not reach Canvas")
    return out


def _saved_meta(meta: dict) -> dict:
    keep = ("id", "display_name", "folder_id", "size", "content_type", "ext", "updated_at", "url")
    return {k: meta.get(k) for k in keep}


def write_triage(app, cid, kind: Kind) -> list[dict]:
    """The ranked census, worst first, for the report-only kind."""
    rows = []
    for it in items(app, cid, kind):
        if not it.report:
            continue
        rows.append({"id": it.id, "name": it.meta.get("display_name"), "folder": it.meta.get("folder"),
                     "size": it.meta.get("size"), **{k: it.report.get(k) for k in
                                                     ("cls", "severity", "pages", "text_pages",
                                                      "image_pages", "tagged", "note")}})
    rows.sort(key=lambda r: (-(r.get("severity") or 0), (r.get("name") or "").lower()))
    write_json(kind_dir(app, cid, kind) / "triage.json", {"at": now_iso(), "rows": rows})
    return rows


def save_fixes(app, cid, kind: Kind, file_id, incoming: dict) -> dict:
    """Store a person's edits. Any alt or title that differs from what was saved
    before is marked as written by a human, so a later describe run leaves it."""
    if not kind.fixes_name:
        raise ValueError(f"{kind.label} is report-only; there is nothing to save")
    it = next((i for i in items(app, cid, kind, [file_id])), None)
    if it is None:
        raise FileNotFoundError(f"file {file_id} is not in the {kind.label} list; refresh the list first")
    if not it.source.is_file():
        raise FileNotFoundError(f"{it.meta.get('display_name')} has not been fetched yet")
    from . import review
    with review.FIXES_LOCK:
        current = read_json(it.fixes_path) or {}
        if kind.fixes_name == "map.json":
            fixes = normalize_map(incoming)
            fixes["saved_at"] = now_iso()
        else:
            fixes = _merge_human(current if isinstance(current, dict) else {}, incoming or {})
        write_json(it.fixes_path, fixes)
    it.fixes = fixes
    return {"file_id": it.id, "fixes": fixes, "state": it.state(), "row": it.row()}


def _merge_human(current: dict, incoming: dict) -> dict:
    """A person's edits, key by key.

    Keys the page did not send are kept, so a page opened before a describe
    run cannot wipe the drafts that run added (the picture grid now sends only
    the keys a person changed). A picture's text that is the same as
    Claude's draft for it is NEVER taken as a person's words, whatever the
    picture's state: a page loaded while it was a draft would otherwise put
    the draft back over what a person decided since. Accepting Claude's words
    is its own action (review screen, or `accept_keys` in the request).
    A `null` for a picture with a draft gives it back its draft.
    """
    from . import review
    out = dict(current)
    accept_keys = {str(k) for k in (incoming.get("accept_keys") or [])}
    for field_name, src_name in (("alts", "sources"), ("titles", "title_sources")):
        new = incoming.get(field_name)
        if new is None:
            continue
        old = current.get(field_name) or {}
        sources = dict(current.get(src_name) or {})
        merged = dict(old)
        recs = {k: dict(v) for k, v in (current.get("review") or {}).items()} \
            if field_name == "alts" else {}
        for k, v in new.items():
            k = str(k)
            draft = review.draft_text(current, k) if field_name == "alts" else None
            if v is None:
                if draft is not None and not review.is_rejected(current, k) and \
                        sources.get(k) not in review.FINAL:
                    merged[k] = draft      # back to Claude's draft, still a draft
                    sources[k] = review.DRAFT
                    rec = recs.get(k) or {}
                    rec.update(state="draft")
                    recs[k] = rec
                else:
                    merged.pop(k, None)
                    sources.pop(k, None)
                continue
            if field_name == "alts" and draft is not None and isinstance(v, str) and \
                    review.clip(v) == review.clip(draft):
                if k in accept_keys and review.has_live_draft(current, k):
                    merged[k] = review.clip(draft)
                    sources[k] = review.ACCEPTED
                    rec = recs.get(k) or {}
                    rec.update(state="accepted", at=now_iso())
                    recs[k] = rec
                continue                  # Claude's words: never a person's by accident
            if k not in old or old.get(k) != v:
                merged[k] = v
                sources[k] = "human"
                if field_name == "alts":
                    rec = recs.get(k) or {}
                    if rec:
                        rec.update(state="decoration" if v == "" else "edited", at=now_iso())
                        recs[k] = rec
            else:
                merged[k] = v
                sources.setdefault(k, "human")
        out[field_name] = merged
        out[src_name] = {k: s for k, s in sources.items() if k in merged}
        if field_name == "alts" and recs:
            out["review"] = recs
    if "headings" in incoming:
        out["headings"] = {str(k): v for k, v in (incoming.get("headings") or {}).items()
                           if v not in (None, "", 0, "0")}
    if "table_headers" in incoming:
        out["table_headers"] = bool(incoming["table_headers"])
    out.setdefault("table_headers", True)
    out.setdefault("review_version", review.REVIEW_VERSION)
    out["saved_at"] = now_iso()
    return out


def prepare(app, cid, kind: Kind, it: Item, options: dict | None = None, log=QUIET) -> dict:
    """apply -> fixed.<ext>, then verify. Writes verify.json. Never touches Canvas."""
    options = options or {}
    name = it.meta.get("display_name") or it.id
    fixes = it.fixes if it.fixes is not None else ({"table_headers": True} if kind.fixes_name == "fixes.json" else {})
    if kind.has_alt:
        # Claude's drafts never go into the copy that is uploaded: only what a
        # person accepted or wrote. A picture still on a draft keeps what the
        # file has now.
        from . import review
        fixes = review.applied(fixes)
    result = {"file_id": it.id, "name": name, "fixes_sha": it.fixes_sha, "at": now_iso()}
    try:
        if it.fixed.exists():
            it.fixed.unlink()
        applied = kind.adapter.apply(it.source, fixes, it.fixed, options)
        result["applied"] = applied
        if applied.get("refused") or applied.get("ok") is False:
            result.update(ok=False, checks={}, problems=applied.get("problems") or
                          [applied.get("reason") or "apply failed"], refused=bool(applied.get("refused")))
        else:
            ver = kind.adapter.verify(it.source, it.fixed, fixes, options)
            result.update(ver)
            result["ok"] = bool(ver.get("ok"))
            # An ordinary file must clear every hard Ally issue before it is
            # called fixed. A converted old file is different: the .ppt in
            # Canvas has the same issues plus the old format, which is the one
            # Ally marks down hardest, so the converted copy goes up as soon as
            # every safety check passes (it opens; slides, text and pictures
            # match). What is still left is named, not hidden.
            checks = ver.get("checks") or {}
            if it.converts and not result["ok"] and checks and all(checks.values()):
                result["ok"] = True
                result["still_to_fix"] = ver.get("remaining_hard") or 0
    except Exception as exc:  # noqa: BLE001
        result.update(ok=False, checks={}, problems=[f"{type(exc).__name__}: {exc}"])
    if not result["ok"] and it.fixed.exists():
        # a file that failed verify must never be mistaken for one that passed
        try:
            it.fixed.rename(it.dir / f"rejected{it.work_ext}")
        except OSError:
            it.fixed.unlink(missing_ok=True)
    result["fixed_size"] = it.fixed.stat().st_size if it.fixed.is_file() else None
    result["original_size"] = it.source.stat().st_size if it.source.is_file() else None
    write_json(it.dir / "verify.json", result)
    it.verify = result
    return result


def plan(app, cid, kind: Kind, file_ids=None, options: dict | None = None, log=QUIET) -> dict:
    """The dry run: apply and verify every item with fixes, upload nothing."""
    if kind.report_only:
        raise ValueError(f"{kind.label} is report-only; nothing is ever uploaded")
    rows, blocked = [], []
    todo = [it for it in items(app, cid, kind, file_ids)
            if it.source.is_file() and (not it.legacy or it.converts)
            and it.report is not None and it.has_changes()]
    # Old formats are replaced, not overwritten: read once who links to them,
    # so the confirmation can say what will be repointed.
    fresh_legacy = [it.id for it in todo if it.converts and not (it.push and it.push.get("replace"))]
    refs: dict = {}
    if fresh_legacy:
        from . import replace
        log("reading the course for links and module items that point at the old files")
        try:
            refs = replace.find_references(app.content, cid, fresh_legacy)
        except Exception as exc:  # noqa: BLE001
            log(f"could not read the course's links ({type(exc).__name__}: {exc}); "
                "the upload will still find them before it changes anything")
    for n, it in enumerate(todo, 1):
        name = it.meta.get("display_name") or it.id
        log(f"applying and checking {name}", n, len(todo))
        log.item(name, "working", "apply and verify")
        res = prepare(app, cid, kind, it, options, log)
        log.item(name, "done" if res["ok"] else "error", "", finished=True)
        row = {
            "file_id": it.id, "name": name, "folder": it.meta.get("folder") or "",
            "folder_id": it.meta.get("folder_id"),
            "from": res.get("original_size"), "to": res.get("fixed_size"),
            "changes": it.changes(),
            "ok": res["ok"], "checks": res.get("checks", {}), "problems": res.get("problems", []),
            "remaining_hard": res.get("remaining_hard"),
            "already_pushed": bool(it.push and (it.push.get("replace") if it.converts
                                                 else it.push.get("fixes_sha") == it.fixes_sha)),
        }
        if kind.has_alt:
            row["pictures"] = _unreviewed_pictures(it)
            pics = row["pictures"]
            if not res["ok"] and (pics["drafts"] or pics["none"]):
                # Held back, and said plainly: a Word or PowerPoint file goes
                # up only once every flagged picture has a description a person
                # accepted (or is marked decoration). Claude's drafts do not count.
                row["held_for_pictures"] = True
                row["problems"] = [_held_sentence(pics)] + [
                    p for p in row["problems"] if "still in the file" not in str(p)]
        if it.converts:
            r = refs.get(it.id)
            row["still_to_fix"] = res.get("still_to_fix") or 0
            row.update(replaces=True, new_name=it.new_name,
                       links=len(r["bodies"]) if r else None,
                       module_items=len(r["module_items"]) if r else None)
        (rows if res["ok"] else blocked).append(row)
    fresh = [r for r in rows if not r["already_pushed"]]
    unreviewed = {"drafts": sum((r.get("pictures") or {}).get("drafts", 0) for r in fresh),
                  "none": sum((r.get("pictures") or {}).get("none", 0) for r in fresh),
                  "files": [{"name": r["name"], **r["pictures"]} for r in fresh
                            if (r.get("pictures") or {}).get("drafts") or
                            (r.get("pictures") or {}).get("none")]}
    held = [b for b in blocked if b.get("held_for_pictures")]
    unreviewed["held"] = [{"name": b["name"], **b["pictures"]} for b in held]
    unreviewed["held_drafts"] = sum(b["pictures"]["drafts"] for b in held)
    unreviewed["held_none"] = sum(b["pictures"]["none"] for b in held)
    sentence = _plan_sentence(app, cid, kind, fresh)
    if kind.has_alt and (unreviewed["drafts"] or unreviewed["none"]):
        sentence += " " + _unreviewed_sentence(unreviewed)
    if held:
        sentence += " " + _held_files_sentence(unreviewed)
    return {"kind": kind.id, "course_id": str(cid), "rows": rows, "blocked": blocked,
            "uploads": fresh, "count": len(fresh), "dry_run": True,
            "sentence": sentence, "unreviewed": unreviewed,
            "fingerprint": _fingerprint(cid, kind, fresh, app)}


def _held_sentence(pics: dict) -> str:
    from . import review
    bits = []
    if pics.get("drafts"):
        bits.append(review._plural(pics["drafts"], "picture") + " with only a draft from Claude")
    if pics.get("none"):
        bits.append(review._plural(pics["none"], "picture") + " with no description")
    return ("held back: " + " and ".join(bits) + ". It goes up once each one has a description a "
            "person accepted or is marked decoration (Review picture descriptions)")


def _held_files_sentence(u: dict) -> str:
    from . import review
    n = len(u.get("held") or [])
    bits = []
    if u.get("held_drafts"):
        bits.append(review._plural(u["held_drafts"], "picture") + " with only a draft from Claude")
    if u.get("held_none"):
        bits.append(review._plural(u["held_none"], "picture") + " with no description")
    # Named, so the designer knows which file to open: "1 file is held back"
    # on its own sends them looking through the list.
    names = [str(h.get("name") or "") for h in (u.get("held") or []) if h.get("name")]
    which = ""
    if names:
        which = " (" + ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "") + ")"
    return (f"{review._plural(n, 'file')}{which} {'is' if n == 1 else 'are'} held back and not uploaded: "
            + " and ".join(bits) + ". Claude's drafts are never uploaded; review the pictures, "
            "then upload.")


OFFICE_CARRIES = ("they go up without a usable description (each keeps what the file has "
                  "now); Claude's drafts are never uploaded")


def _unreviewed_pictures(it: Item) -> dict:
    """Of one file's flagged pictures: how many only have a draft, how many
    have nothing, how many a person has settled."""
    from . import review
    keys = [im["key"] for im in (it.report or {}).get("images") or [] if im.get("needs_alt")]
    return review.picture_counts(it.fixes, keys)


def _unreviewed_sentence(u: dict) -> str:
    from . import review
    files = len(u.get("files") or [])
    note = review.unreviewed_note(u.get("drafts", 0), u.get("none", 0), OFFICE_CARRIES)
    return (f"In {files} of these files, " + note + ".") if note else ""


def _fingerprint(cid, kind: Kind, rows: list[dict], app) -> dict:
    files = []
    for r in rows:
        it = Item(meta={"id": r["file_id"], "ext": ""}, dir=item_dir(app, cid, kind, r["file_id"]), kind=kind)
        saved = read_json(it.dir / "file.json") or {}
        it.meta["ext"] = saved.get("ext") or ""
        it.load()
        files.append({"id": str(r["file_id"]), "fixes": it.fixes_sha})
    files.sort(key=lambda f: f["id"])
    return {"course_id": str(cid), "kind": kind.id, "files": files}


def _plan_sentence(app, cid, kind: Kind, fresh: list[dict]) -> str:
    swaps = [r for r in fresh if r.get("replaces")]
    plain = len(fresh) - len(swaps)
    bits = [push_sentence(app, cid, kind, plain)] if plain else []
    if swaps:
        n = len(swaps)
        links = sum(r.get("links") or 0 for r in swaps)
        items_ = sum(r.get("module_items") or 0 for r in swaps)
        known = all(r.get("links") is not None for r in swaps)
        where = (f"point {links} link(s) in pages, assignments, discussions, quizzes and the "
                 f"syllabus and {items_} module item(s) at it, " if known else
                 "point every link and module item that opens the old file at it, ")
        bits.append(
            f"Replace {n} old-format {kind.singular if n == 1 else kind.plural} in "
            f"{course_name(app, cid)} with the converted copies: upload each next to the old one, "
            + where + "and hide the old file. Nothing is deleted, and Put the originals back undoes it.")
    return " ".join(bits) or push_sentence(app, cid, kind, 0)


def push_sentence(app, cid, kind: Kind, n: int) -> str:
    name = course_name(app, cid)
    what = f"1 {kind.verb} {kind.singular} over its original" if n == 1 else \
        f"{n} {kind.verb} {kind.plural} over their originals"
    tail = ("The text you mapped is replaced; names, folders and links stay the same; "
            "the originals are kept on this computer." if kind.needs_pattern else
            "Names, folders and links stay the same; the originals are kept on this computer.")
    return f"Upload {what} in {name}. {tail}"


def push(app, cid, kind: Kind, file_ids=None, apply: bool = False,
         gate: Callable[[dict, str, list], None] | None = None,
         options: dict | None = None, log=QUIET) -> dict:
    """Dry run by default. With apply=True: gate, upload the verified files,
    read the listing back, and return what was written for the ledger."""
    p = plan(app, cid, kind, file_ids, options, log)
    if not apply:
        log(f"check first: {p['count']} would be uploaded, {len(p['blocked'])} would not")
        return p
    if p["count"] == 0:
        p["dry_run"] = False
        p["uploaded"] = []
        for b in p.get("blocked") or []:
            log(f"{b['name']}: not uploaded: " + ("; ".join(b.get("problems") or []) or "it failed its check"))
        log("nothing to upload: no file passed its check that is not already on Canvas")
        return p
    # A JSON string, not a list: the confirm dialog parses the detail back
    # into rows a person reads. Handed a list, it printed "[object Object]"
    # for every file about to be overwritten.
    def _pics(r):
        p = r.get("pictures") or {}
        bits = []
        if p.get("drafts"):
            bits.append(f"{p['drafts']} picture(s) with only a draft")
        if p.get("none"):
            bits.append(f"{p['none']} with no description")
        return ("; " + " and ".join(bits) + ": they go up without one") if bits else ""

    def _note(r):
        if not r.get("replaces"):
            return ", ".join(r["changes"]) + _pics(r)
        where = ("" if r.get("links") is None else
                 f"; {r['links']} link(s) and {r['module_items']} module item(s) repointed")
        left = (f"; {r['still_to_fix']} accessibility issue(s) still to fix after"
                if r.get("still_to_fix") else "")
        return f"becomes {r['new_name']}{where}; the old file is hidden{left}" + _pics(r)
    detail = json.dumps([{"label": r["name"], "from": _kb(r["from"]), "to": _kb(r["to"]),
                          "note": _note(r)} for r in p["uploads"]])
    if gate is not None:
        gate(p["fingerprint"], p["sentence"], detail)
    uploaded, failed = [], []
    total = len(p["uploads"])
    for n, r in enumerate(p["uploads"], 1):
        it = next(i for i in items(app, cid, kind, [r["file_id"]]))
        name = it.meta.get("display_name") or it.id
        if not (it.verify and it.verify.get("ok") and it.verify.get("fixes_sha") == it.fixes_sha
                and it.fixed.is_file()):
            failed.append({"file_id": it.id, "name": name, "error": "not verified; refused"})
            log(f"{name}: refused, the fixed file did not pass verify", n, total)
            continue
        if it.converts:
            from . import replace
            log.item(name, "working", "replacing")
            log(f"{name}: replacing it with {it.new_name}", n, total)
            try:
                rec = replace.replace(
                    app.content, cid, old_id=it.id, old_name=name, folder_id=it.meta.get("folder_id"),
                    new_path=it.fixed, new_name=it.new_name,
                    content_type=CONTENT_TYPES.get(it.work_ext) or "application/octet-stream",
                    record_path=it.dir / "replace.json", log=lambda m, *a, **k: log(m))
            except Exception as exc:  # noqa: BLE001
                failed.append({"file_id": it.id, "name": name, "error": f"{type(exc).__name__}: {exc}"})
                log(f"{name}: replace failed: {exc}", n, total)
                log.item(name, "error", str(exc)[:80], finished=True)
                continue
            write_json(it.dir / "push.json", {
                "at": now_iso(), "replace": True, "new_id": rec["new_id"],
                "size": it.fixed.stat().st_size, "fixes_sha": it.fixes_sha,
                "folder_id": it.meta.get("folder_id"), "display_name": rec["new_name"],
                "verified_back": None, "errors": rec["errors"]})
            uploaded.append({"file_id": it.id, "name": rec["new_name"], "replaced": name,
                             "new_id": rec["new_id"], "size": it.fixed.stat().st_size,
                             "links": len(rec["bodies"]), "module_items": len(rec["module_items"]),
                             "errors": rec["errors"]})
            for e in rec["errors"]:
                log(f"{name}: {e}")
            log.item(name, "done" if not rec["errors"] else "error", "", finished=True)
            continue
        ct = CONTENT_TYPES.get(it.ext) or it.meta.get("content_type") or "application/octet-stream"
        log(f"uploading {name} over the original ({_kb(it.fixed.stat().st_size)})", n, total)
        log.item(name, "working", "uploading")
        try:
            resp = app.content.upload_course_file(cid, name, it.fixed, folder_id=it.meta.get("folder_id"),
                                                  content_type=ct, on_duplicate="overwrite")
        except Exception as exc:  # noqa: BLE001
            failed.append({"file_id": it.id, "name": name, "error": f"{type(exc).__name__}: {exc}"})
            log(f"{name}: upload failed: {exc}", n, total)
            log.item(name, "error", str(exc)[:80], finished=True)
            continue
        rec = {"at": now_iso(), "new_id": (resp or {}).get("id"), "size": it.fixed.stat().st_size,
               "fixes_sha": it.fixes_sha, "folder_id": it.meta.get("folder_id"),
               "display_name": name, "verified_back": None}
        write_json(it.dir / "push.json", rec)
        uploaded.append({"file_id": it.id, "name": name, "new_id": rec["new_id"], "size": rec["size"]})
        log.item(name, "done", "", finished=True)
    # Read back once and pair by (display_name, folder_id): an overwrite gets a fresh id.
    if uploaded:
        try:
            listing = app.content.course_files(cid)
            by_key = {(f.get("display_name"), str(f.get("folder_id"))): f for f in listing}
            for u in uploaded:
                d = item_dir(app, cid, kind, u["file_id"])
                rec = read_json(d / "push.json") or {}
                f = by_key.get((u["name"], str(rec.get("folder_id"))))
                ok = bool(f) and f.get("size") == u["size"]
                rec["verified_back"] = ok
                rec["canvas_id"] = (f or {}).get("id")
                write_json(d / "push.json", rec)
                u["verified_back"] = ok
                log(f"{u['name']}: Canvas now holds {_kb((f or {}).get('size'))}"
                    f"{' (matches)' if ok else ' (does not match what was sent)'}")
            list_files(app, cid, kind, log)
        except Exception as exc:  # noqa: BLE001
            log(f"could not read the file list back ({exc}); the uploads are recorded unverified")
    p.update(dry_run=False, uploaded=uploaded, failed=failed,
             sentence_done=_done_sentence(app, cid, kind, len(uploaded)))
    return p


def _done_sentence(app, cid, kind: Kind, n: int) -> str:
    what = f"1 {kind.verb} {kind.singular}" if n == 1 else f"{n} {kind.verb} {kind.plural}"
    return f"Uploaded {what} over the originals in {course_name(app, cid)}; the originals are kept on this computer"


def restore_plan(app, cid, kind: Kind, file_ids=None) -> dict:
    rows, suspect = [], []
    for it in items(app, cid, kind, file_ids):
        if not (it.push and it.original.is_file()):
            continue
        if it.converts and it.push.get("replace"):
            rows.append({"file_id": it.id, "name": it.meta.get("display_name"), "replace": True,
                         "new_name": it.push.get("display_name"), "folder_id": it.meta.get("folder_id"),
                         "size": it.original.stat().st_size, "pushed_at": it.push.get("at")})
            continue
        actual = it.original.stat().st_size
        recorded = it.meta.get("size")
        if recorded not in (None, "") and int(recorded) != actual:
            suspect.append({"file_id": it.id, "name": it.meta.get("display_name"),
                            "recorded": recorded, "actual": actual})
            continue
        rows.append({"file_id": it.id, "name": it.meta.get("display_name"),
                     "folder_id": it.meta.get("folder_id"), "size": actual,
                     "pushed_at": it.push.get("at")})
    n = len(rows)
    swaps = [r for r in rows if r.get("replace")]
    plain = n - len(swaps)
    bits = []
    if plain:
        bits.append(f"Put the original {kind.singular if plain == 1 else kind.plural} back over "
                    f"{'the fixed one' if plain == 1 else f'the {plain} fixed ones'} in "
                    f"{course_name(app, cid)}. Names, folders and links stay the same; the fixed "
                    "copies stay on this computer.")
    if swaps:
        k = len(swaps)
        bits.append(f"Undo {k} replacement{'' if k == 1 else 's'}: the old "
                    f"{'file is' if k == 1 else 'files are'} shown again, every link and module item "
                    f"that was repointed opens {'it' if k == 1 else 'them'} again, and the converted "
                    f"{'copy is' if k == 1 else 'copies are'} hidden. Nothing is deleted.")
    sentence = " ".join(bits) or "Nothing to put back."
    return {"rows": rows, "count": n, "suspect": suspect, "sentence": sentence,
            "fingerprint": {"course_id": str(cid), "kind": kind.id, "restore": sorted(r["file_id"] for r in rows)}}


def restore(app, cid, kind: Kind, file_ids=None, gate=None, log=QUIET) -> dict:
    """Upload the kept originals over the fixed files. Asks first, like push."""
    p = restore_plan(app, cid, kind, file_ids)
    if p["count"] == 0:
        return {**p, "restored": []}
    if gate is not None:
        gate(p["fingerprint"], p["sentence"],
             json.dumps([{"label": r["name"], "from": r.get("new_name") or "the converted copy",
                          "to": r["name"], "note": "links and module items open the old file again; "
                          "the converted copy is hidden"} if r.get("replace") else
                         {"label": r["name"], "from": "the fixed copy",
                          "to": _kb(r["size"]) + " original"} for r in p["rows"]]))
    restored, failed = [], []
    for n, r in enumerate(p["rows"], 1):
        it = next(i for i in items(app, cid, kind, [r["file_id"]]))
        name = it.meta.get("display_name") or it.id
        if r.get("replace"):
            from . import replace
            log(f"putting {name} back in place of {r.get('new_name')}", n, p["count"])
            rec = read_json(it.dir / "replace.json") or {}
            if not rec.get("old_id"):
                failed.append({"file_id": it.id, "name": name, "error": "no record of the replacement"})
                continue
            out = replace.undo(app.content, cid, rec, log=lambda m, *a, **k: log(m))
            write_json(it.dir / "restored.json", {**(it.push or {}), "restored_at": now_iso(),
                                                    "errors": out["errors"]})
            (it.dir / "push.json").unlink(missing_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            (it.dir / "replace.json").rename(it.dir / f"replace-undone-{stamp}.json")
            if out["errors"]:
                failed.append({"file_id": it.id, "name": name, "error": "; ".join(out["errors"])})
            else:
                restored.append({"file_id": it.id, "name": name})
            continue
        ct = CONTENT_TYPES.get(it.ext) or "application/octet-stream"
        log(f"putting the original {name} back", n, p["count"])
        try:
            app.content.upload_course_file(cid, name, it.original, folder_id=it.meta.get("folder_id"),
                                           content_type=ct, on_duplicate="overwrite")
            push_rec = read_json(it.dir / "push.json") or {}
            push_rec["restored_at"] = now_iso()
            write_json(it.dir / "restored.json", push_rec)
            (it.dir / "push.json").unlink(missing_ok=True)
            restored.append({"file_id": it.id, "name": name})
        except Exception as exc:  # noqa: BLE001
            failed.append({"file_id": it.id, "name": name, "error": f"{type(exc).__name__}: {exc}"})
    return {**p, "restored": restored, "failed": failed}


def _kb(n) -> str:
    if n is None:
        return ""
    n = int(n)
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


# --------------------------------------------------------------------------- state

def state(app, cid, kind: Kind) -> dict:
    listed = listed_files(app, cid, kind)
    rows = [it.row() for it in items(app, cid, kind)]
    counts = {
        "files": len(rows),
        "fetched": sum(1 for r in rows if r["state"] not in ("not fetched", "unsupported")),
        "with_issues": sum(1 for r in rows if (r.get("hard_issues") or 0) > 0),
        "alt_todo": sum(r.get("alt_todo") or 0 for r in rows),
        "alt_drafts": sum(r.get("alt_drafts") or 0 for r in rows),
        "alt_missing": sum(r.get("alt_missing") or 0 for r in rows),
        "alt_done": sum(r.get("alt_done") or 0 for r in rows),
        "hits": sum(r.get("hits") or 0 for r in rows),
        "fixes_ready": sum(1 for r in rows if r["state"] in ("fixes ready", "verified", "failed")),
        "verified": sum(1 for r in rows if r["state"] == "verified"),
        "failed": sum(1 for r in rows if r["state"] == "failed"),
        "pushed": sum(1 for r in rows if r["state"] == "pushed"),
        "unsupported": sum(1 for r in rows if r["state"] == "unsupported"),
    }
    out = {
        "kind": kind.id, "label": kind.label, "course_id": str(cid),
        "listed_at": listed.get("at"), "total_files": listed.get("total_files"),
        "items": rows, "summary": counts, "needs": tool_needs(app, kind),
        "has_alt": kind.has_alt, "needs_pattern": kind.needs_pattern,
        "report_only": kind.report_only, "fixes_name": kind.fixes_name,
        "describe_label": kind.describe_label,
        "last_fetch": last_fetch(app, cid, kind),
    }
    if kind.needs_pattern:
        out["pattern"] = current_pattern(app, cid, kind)
    if kind.report_only:
        out["triage"] = (read_json(kind_dir(app, cid, kind) / "triage.json") or {}).get("rows", [])
        out["summary"]["by_class"] = {}
        for r in out["triage"]:
            out["summary"]["by_class"][r.get("cls") or "?"] = out["summary"]["by_class"].get(r.get("cls") or "?", 0) + 1
    return out


def report_for(app, cid, kind: Kind, file_id) -> dict:
    """Everything the review pane needs for one file."""
    it = next((i for i in items(app, cid, kind, [file_id])), None)
    if it is None:
        raise FileNotFoundError(f"file {file_id} is not in the {kind.label} list")
    from . import review
    images = []
    for im in (it.report or {}).get("images") or []:
        images.append({k: im.get(k) for k in ("key", "hash", "slide", "current_alt", "decorative",
                                               "needs_alt", "slide_context", "name", "size_px", "ext")}
                      | {"has_picture": bool(im.get("path")) and Path(im["path"]).is_file(),
                         "review_state": review.item_state(it.fixes, im.get("key")) if kind.has_alt else "",
                         "draft": (review.draft_text(it.fixes, im.get("key")) or "") if kind.has_alt else ""})
    return {"meta": _saved_meta(it.meta) | {"folder": it.meta.get("folder", "")},
            "row": it.row(), "report": it.report, "fixes": it.fixes, "verify": it.verify,
            "push": it.push, "images": images}


def hub_status(app, cid) -> dict:
    """Local state only; the hub paints in tens of milliseconds."""
    lines, needs, actions = [], [], []
    badge = 0
    for kind in KINDS.values():
        base = Path(app.course_dir(cid)) / AREA / kind.id
        if not base.is_dir():
            continue
        listed = read_json(base / "files.json")
        if not listed or not listed.get("files"):
            continue
        rows = [it.row() for it in items(app, cid, kind)]
        n = len(rows)
        if kind.report_only:
            # Triage has no screen of its own now: the PDFs line on the same
            # card counts the scanned files, from the PDF fixer's backups.
            continue
        bits = [f"{n} {kind.plural if n != 1 else kind.singular}"]
        if kind.has_alt:
            drafts = sum(r.get("alt_drafts") or 0 for r in rows)
            missing = sum(r.get("alt_missing") or 0 for r in rows)
            done = sum(r.get("alt_done") or 0 for r in rows)
            if drafts:
                bits.append(f"{drafts} draft{'' if drafts == 1 else 's'} to review")
            if missing:
                bits.append(f"{missing} picture{'' if missing == 1 else 's'} with no description")
            if done and (drafts or missing):
                bits.append(f"{done} described")
            badge += drafts + missing
        else:
            hits = sum(r.get("hits") or 0 for r in rows)
            if hits:
                bits.append(f"{hits} matches to review")
        verified = sum(1 for r in rows if r["state"] == "verified")
        pushed = sum(1 for r in rows if r["state"] == "pushed")
        failed = sum(1 for r in rows if r["state"] == "failed")
        if verified:
            bits.append(f"{verified} verified, not yet uploaded")
            badge += verified
        if failed:
            bits.append(f"{failed} failed verify")
        if pushed:
            bits.append(f"{pushed} sent to Canvas")
        lines.append(f"{kind.label}: " + ", ".join(bits))
        for t in tool_needs(app, kind):
            if t not in needs:
                needs.append(t)
    if not lines:
        lines.append("No document files listed yet. Fetch and scan downloads copies and "
                     "reads them; nothing is sent to Canvas.")
    actions.append({"label": "PowerPoint", "href": f"#/c/{cid}/docs/pptx"})
    actions.append({"label": "Word", "href": f"#/c/{cid}/docs/docx"})
    return {"lines": lines, "badge": badge or None, "needs": needs, "actions": actions}
