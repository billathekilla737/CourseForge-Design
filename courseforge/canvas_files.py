"""Course files for CanvasClient: list, download safely, upload in place.

Mixed into CanvasClient (see canvas.py).

Three things this gets right that a naive version does not:

- **Listing is unfiltered.** A server-side `content_types[]` filter drops files
  uploaded with an empty content type, which is how a surprising share of
  course PDFs arrive. List everything and match on name or type here.
- **Downloads are the one path that can destroy content.** A truncated
  `original.pdf` would later be rolled back over the good file. So the download
  goes to a `.part` file, is compared against the byte count Canvas reported,
  and is deleted on any mismatch. Pre-signed URLs are fetched without the token.
- **Uploads overwrite in place.** Same name + same folder + `on_duplicate=
  overwrite` keeps every link in the course working. Canvas issues a NEW file
  id for the replacement and chains the old one, so post-upload verification
  pairs by (display_name, folder_id), never by the old id.
"""
from __future__ import annotations

import io
import json
import os
import secrets as _secrets
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import canvas_policy

DOC_EXT = {".pdf", ".pptx", ".docx", ".xlsx", ".ppt", ".doc", ".xls"}
DOC_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/msword": ".doc",
    "application/vnd.ms-excel": ".xls",
}


# --------------------------------------------------------------- why it failed
# A download or a file list can fail in many ways, and the person at the
# screen needs to know only which of four it was, because each has a different
# next step: ask for access, check the Wi-Fi, look at the file, or wait.
#
#   denied   Canvas said no: 401/403, or a file locked or hidden from this account
#   network  this computer could not reach Canvas: timeout, DNS, refused, reset, TLS, proxy
#   file     the file itself: gone since listed, empty, cut short, not what its name says, too big
#   busy     Canvas is rate limiting or erroring: 429, 5xx
#
# Each failure carries a plain sentence an instructor can read and a `detail`
# line for IT ("HTTP 403 from /api/v1/courses/12/files"). Neither ever holds a
# stack trace, a raw exception as the sentence, or a URL's query string (a
# Canvas download link carries its access verifier there).

DENIED, NETWORK, FILE, BUSY = "denied", "network", "file", "busy"
FAIL_CLASSES = (DENIED, NETWORK, FILE, BUSY)
CLASS_LABELS = {
    DENIED: "Not allowed",
    NETWORK: "Could not reach Canvas",
    FILE: "A problem with the file",
    BUSY: "Canvas is busy",
}
# A document bigger than this is not something to scan on a shared screen.
FILE_LIMIT = 500 * 1024 * 1024

_KIND_WORDS = {".pdf": "PDF", ".pptx": "PowerPoint file", ".docx": "Word document",
               ".xlsx": "Excel file", ".ppt": "PowerPoint file", ".doc": "Word document",
               ".xls": "Excel file"}


def _sentence(cls: str, reason: str, where: str, ext: str = "") -> str:
    if cls == DENIED and reason == "token":
        return ("Canvas did not accept this app's Canvas token: it has expired or was "
                "replaced. Set the token again with the Canvas token button at the top of "
                "the app, then try again. Nothing is wrong with the course.")
    if cls == DENIED and reason == "login":
        return ("Canvas asked this account to sign in instead of sending this file, so it was "
                "not downloaded. Open the file in Canvas to check this account can see it.")
    if cls == DENIED and reason == "redirect":
        return ("Canvas passed this download on to another address and the file never arrived. "
                "Try again; if it keeps happening, the file may be stored somewhere this app "
                "does not follow: send the line below to whoever looks after this app.")
    if cls == DENIED:
        if where == "list":
            return ("Canvas would not let this account open the course's Files area, so no "
                    "files could be listed. Its permissions may have changed: ask the "
                    "instructor or a Canvas admin to check this account's access to Files "
                    "in this course.")
        return ("Canvas would not let this account download this file. It may be locked, "
                "hidden, or open only on certain dates: check it in the course's Files area.")
    if cls == NETWORK:
        return ("This computer could not reach Canvas. The network (Wi-Fi, VPN or a proxy) "
                "is the likely cause; nothing is wrong with the course or its files.")
    if cls == BUSY:
        return "Canvas is busy or having trouble right now. Try again in a minute."
    what = _KIND_WORDS.get((ext or "").lower(), "document")
    return {
        "gone": ("This file is no longer in Canvas: it was moved or deleted after the list "
                 "was read. Refresh the file list."),
        "empty": ("Canvas sent an empty file (0 bytes). Open it in Canvas to check it; it "
                  "may need uploading again."),
        "short": ("The download stopped before the whole file arrived. Try again; if it "
                  "keeps happening, the connection is dropping out."),
        "not_type": (f"This file is not really a {what} inside, even though its name says "
                     f"it is, so it cannot be scanned. Open it in Canvas to see what it is."),
        "too_large": "This file is too large to download and scan here.",
        "password": (f"This {what} is password-protected, so it cannot be opened or "
                     f"scanned without the password. Ask its owner for an unprotected copy."),
        "gone_from_course": ("This file is no longer in the course: it was moved or deleted "
                             "since the last try. Nothing is left to download."),
        "scan_in_use": (f"It downloaded, but could not be read on this computer: the copy "
                        f"here is in use. Close it in Word or PowerPoint if it is open, then "
                        f"try again."),
        "scan": (f"It downloaded, but could not be read on this computer: the {what} may "
                 f"be damaged or saved in an unusual way. Close it in Word or PowerPoint if "
                 f"it is open, then try again."),
        "local": ("This computer could not save the file. Its disk may be full, or the "
                  "folder may not be writable."),
    }.get(reason, "This file downloaded but could not be opened or read. It may be damaged "
                  "or saved in an unusual way.")


def short_url(url: str | None) -> str:
    """A URL fit for a screenshot: path only, never the query (verifiers)."""
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(str(url))
    except ValueError:
        return ""
    return parts.path or parts.netloc or ""


def _host(url: str | None) -> str:
    try:
        return urllib.parse.urlsplit(str(url or "")).hostname or ""
    except ValueError:
        return ""


class DownloadError(RuntimeError):
    """A download that did not happen, with its class already decided."""

    def __init__(self, cls: str, reason: str, detail: str, name: str = ""):
        self.cls = cls if cls in FAIL_CLASSES else FILE
        self.reason = reason
        self.detail = detail
        super().__init__(f"could not download {name or 'the file'}: {detail}")


def _http_class(status: int, body: str = "") -> tuple[str, str]:
    if status == 403 and "rate limit" in (body or "").lower():
        return BUSY, "rate_limited"
    if status == 401:
        return DENIED, "token"
    if status == 403:
        return DENIED, "http"
    if status == 404:
        return FILE, "gone"
    if status in (407, 408):
        return NETWORK, "proxy" if status == 407 else "timeout"
    if status == 429 or status >= 500:
        return BUSY, "http"
    if status in (301, 302, 303, 307, 308):
        # A redirect nobody could follow: Canvas sending an anonymous request
        # to its login page is the usual one.
        return DENIED, "redirect"
    return BUSY, "http"


def _network_words(exc: BaseException) -> str:
    import socket
    import ssl
    reason = getattr(exc, "reason", None) or exc
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "timed out"
    if isinstance(reason, socket.gaierror):
        return "the name could not be looked up (DNS)"
    if isinstance(reason, ConnectionRefusedError):
        return "the connection was refused"
    if isinstance(reason, ConnectionResetError):
        return "the connection was reset"
    if isinstance(reason, ssl.SSLError):
        return "the secure connection (TLS) failed"
    text = str(reason)
    if "tunnel" in text.lower() or "proxy" in text.lower():
        return "the proxy refused the connection"
    return "the connection failed"


def classify_failure(exc: BaseException, where: str = "file", ext: str = "",
                     url: str | None = None) -> dict:
    """Which of the four classes a failure is, the sentence for it, and a
    one-line detail for IT. `where` is "list" for the course file list and
    "file" for one download or scan."""
    import http.client
    import socket
    import ssl
    from . import canvas_policy as _policy

    cls, reason, detail = FILE, "unreadable", ""
    status = getattr(exc, "status", None) if not isinstance(exc, urllib.error.HTTPError) else exc.code
    if isinstance(exc, DownloadError):
        cls, reason, detail = exc.cls, exc.reason, exc.detail
    elif isinstance(exc, urllib.error.HTTPError) or (isinstance(status, int) and hasattr(exc, "url")):
        body = getattr(exc, "body", "") or ""
        cls, reason = _http_class(int(status), body)
        if reason == "token" and isinstance(exc, urllib.error.HTTPError):
            # A bare 401 on a download link (often a pre-signed file host) is
            # the link refusing, not this app's token: only an API answer
            # (CanvasError, sent with the token) means the token is bad.
            reason = "http"
        where_url = getattr(exc, "url", None) or getattr(exc, "filename", None) or url
        detail = f"HTTP {status} from {short_url(where_url) or _host(where_url)}"
    elif isinstance(exc, _policy.PolicyDenied):
        cls, reason, detail = DENIED, "policy", str(exc).splitlines()[0][:200]
    elif isinstance(exc, http.client.IncompleteRead):
        cls, reason = FILE, "short"
        detail = f"the connection closed after {len(exc.partial)} bytes"
    elif getattr(exc, "unreachable", False) or isinstance(
            exc, (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError,
                  ssl.SSLError, socket.gaierror, http.client.HTTPException)):
        cls, reason = NETWORK, "unreachable"
        target = getattr(exc, "url", None) or url
        detail = f"{_network_words(getattr(exc, 'cause', None) or exc)} reaching " \
                 f"{_host(target) or 'Canvas'}"
    elif isinstance(exc, OSError):
        cls, reason = FILE, "local"
        detail = (exc.strerror or str(exc) or type(exc).__name__)[:200]
    elif isinstance(exc, ValueError) and "url" in str(exc).lower():
        cls, reason, detail = DENIED, "no_url", "Canvas gave no download link for this file"
    else:
        first = (str(exc).strip().splitlines() or [""])[0]
        detail = (f"{type(exc).__name__}: {first}" if first else type(exc).__name__)[:200]
    if cls == DENIED and where != "list":
        where = "file"
    return {"cls": cls, "label": CLASS_LABELS[cls], "reason": reason,
            "sentence": _sentence(cls, reason, where, ext), "detail": detail,
            "where": where}


def sniff_problem(path: Path, ext: str) -> tuple[str, str, str] | None:
    """(class, reason, detail) if the bytes are not what the name says.

    The one that matters most: Canvas answering a download with its own HTML
    sign-in page, status 200. That is a permission problem dressed as a file.
    """
    ext = (ext or "").lower()
    if ext not in DOC_EXT:
        return None
    try:
        with open(path, "rb") as fh:
            head = fh.read(2048)
    except OSError:
        return None
    lead = head.lstrip()[:512].lower()
    if lead.startswith(b"<") and (b"<html" in lead or b"<!doctype" in lead):
        return DENIED, "login_page", "Canvas answered with a web page instead of the file"
    if ext == ".pdf" and b"%PDF" not in head[:1024]:
        return FILE, "not_type", "the file does not start like a PDF"
    if ext in (".pptx", ".docx", ".xlsx") and head.startswith(b"\xd0\xcf\x11\xe0"):
        # Office keeps a password-protected .docx/.pptx in an OLE container.
        return FILE, "password", "the file is an encrypted (password-protected) Office package"
    if ext in (".pptx", ".docx", ".xlsx") and not head.startswith(b"PK"):
        return FILE, "not_type", f"the file is not a {ext} (zip) package"
    return None


def scan_failure(exc: BaseException, ext: str = "") -> dict:
    """A file that IS on this computer but could not be read here. Never
    "the disk may be full" or a download sentence: the download worked."""
    in_use = isinstance(exc, OSError)
    reason = "scan_in_use" if in_use else "scan"
    first = (str(exc).strip().splitlines() or [""])[0]
    detail = (f"{type(exc).__name__}: {first}" if first else type(exc).__name__)[:200]
    return {"cls": FILE, "label": CLASS_LABELS[FILE], "reason": reason,
            "sentence": _sentence(FILE, reason, "file", ext), "detail": detail,
            "where": "file"}


def failure_entry(exc: BaseException, file_id, name: str, ext: str = "",
                  meta: dict | None = None, stage: str = "download") -> dict:
    """One file that was not downloaded or scanned, as the result carries it.
    `stage` is "download" or "scan" (it came down, but could not be read)."""
    info = scan_failure(exc, ext) if stage == "scan" else classify_failure(exc, "file", ext)
    meta = meta or {}
    if info["cls"] == DENIED and (meta.get("locked") or meta.get("locked_for_user")):
        info["detail"] = (info["detail"] + "; " if info["detail"] else "") + \
            "Canvas lists this file as locked"
    elif info["cls"] == DENIED and meta.get("hidden"):
        info["detail"] = (info["detail"] + "; " if info["detail"] else "") + \
            "Canvas lists this file as hidden"
    return {"id": str(file_id), "name": name, **info, "stage": stage,
            # The old key, for anything that still prints `error`: now the sentence.
            "error": info["sentence"]}


_GROUP_ORDER = (NETWORK, DENIED, BUSY, FILE)


def fetch_outcome(*, downloaded: int, kept: int, failures: list[dict],
                  list_failed: dict | None = None, scanned: int | None = None,
                  at: str = "") -> dict:
    """What the page shows after a fetch: a headline, the failures grouped by
    class, and the ids a "Try again" button sends back."""
    m = len(failures)
    files = lambda n: "%d file%s" % (n, "" if n == 1 else "s")  # noqa: E731
    groups = []
    for cls in _GROUP_ORDER:
        mine = [f for f in failures if f.get("cls") == cls]
        if not mine:
            continue
        groups.append({
            "cls": cls, "label": CLASS_LABELS[cls], "count": len(mine),
            # One sentence for the group, except "the file", where each file
            # has its own reason (gone, empty, not what its name says...).
            "sentence": None if cls == FILE else mine[0]["sentence"],
            "files": [{k: f.get(k) for k in ("id", "name", "reason", "sentence", "detail", "stage")}
                      for f in mine],
        })
    all_network = bool(m) and all(f.get("cls") == NETWORK for f in failures)
    if list_failed:
        headline = "The course's file list could not be read, so nothing was downloaded."
        if kept:
            headline += " The %s already on this computer %s still here." % (
                files(kept), "is" if kept == 1 else "are")
    elif m:
        unread = sum(1 for f in failures if f.get("stage") == "scan")
        not_down = m - unread
        if not_down:
            headline = "%s downloaded, %d could not be." % (files(downloaded), not_down)
        else:
            headline = "%s downloaded." % files(downloaded)
        if unread:
            headline += " %s came down but could not be read on this computer." % files(unread)
        if kept:
            headline += " %s already on this computer." % files(kept)
    else:
        headline = "%s downloaded%s; nothing failed." % (
            files(downloaded), ", %d already on this computer" % kept if kept else "")
    return {
        "at": at, "ok": not m and not list_failed, "headline": headline,
        "downloaded": downloaded, "kept": kept, "failed": m,
        "scanned": scanned, "list_failed": list_failed, "groups": groups,
        "all_network": all_network,
        "network_sentence": (failures[0]["sentence"] if all_network else None),
        # A file gone from the course has nothing to try again.
        "retry_ids": [f["id"] for f in failures if f.get("reason") != "gone_from_course"],
        "failures": failures,
    }


def _earlier_failures(previous: dict | None) -> list[dict]:
    """Failures recorded by an earlier outcome (older records keep them only
    inside the groups)."""
    if not previous or previous.get("list_failed"):
        return []
    if isinstance(previous.get("failures"), list):
        return [dict(f) for f in previous["failures"]]
    out = []
    for g in previous.get("groups") or []:
        for f in g.get("files") or []:
            out.append({**f, "cls": g.get("cls"), "label": g.get("label") or CLASS_LABELS.get(g.get("cls"), "")})
    return out


def gone_entry(file_id, name: str = "") -> dict:
    """A file a retry asked for that the course no longer lists."""
    return {"id": str(file_id), "name": name or f"file {file_id}", "cls": FILE,
            "label": CLASS_LABELS[FILE], "reason": "gone_from_course",
            "sentence": _sentence(FILE, "gone_from_course", "file"),
            "detail": "not in the course's file list any more", "where": "file",
            "stage": "download", "error": _sentence(FILE, "gone_from_course", "file")}


def merged_failures(previous: dict | None, attempted_ids, new_failures: list[dict],
                    partial: bool) -> list[dict]:
    """A run over a few ticked files (or a retry) keeps the earlier failures
    of every file it did not try again; a full run replaces them."""
    if not partial:
        return list(new_failures)
    tried = {str(x) for x in attempted_ids or []}
    kept = [f for f in _earlier_failures(previous) if str(f.get("id")) not in tried]
    return kept + list(new_failures)


def file_ext(meta: dict) -> str:
    """The extension a Canvas file record really has, by name first, type second."""
    name = (meta.get("display_name") or meta.get("filename") or "").lower()
    ext = os.path.splitext(name)[1]
    if ext in DOC_EXT:
        return ext
    return DOC_TYPES.get((meta.get("content-type") or meta.get("content_type") or "").lower(), ext)


class _ConcatReader(io.RawIOBase):
    """Stream head + a file + tail without holding the file in memory twice."""

    def __init__(self, head: bytes, path: Path, tail: bytes):
        self._parts = [io.BytesIO(head), open(path, "rb"), io.BytesIO(tail)]
        self.length = len(head) + path.stat().st_size + len(tail)
        self._i = 0

    def readable(self):
        return True

    def read(self, n: int = -1) -> bytes:  # type: ignore[override]
        if n is None or n < 0:
            return b"".join(p.read() for p in self._parts[self._i:])
        out = b""
        while len(out) < n and self._i < len(self._parts):
            chunk = self._parts[self._i].read(n - len(out))
            if not chunk:
                self._i += 1
                continue
            out += chunk
        return out

    def close(self):
        for p in self._parts:
            try:
                p.close()
            except Exception:  # noqa: BLE001
                pass
        super().close()


class FilesOps:
    # ---------------------------------------------------------------- list
    def course_files(self, course_id, on_progress=None) -> list[dict]:
        """Every file in the course. Filter on the caller's side (see file_ext).
        `on_progress(n)` is told how many have arrived so far, a page at a time."""
        out: list[dict] = []
        for f in self.paged(f"/courses/{course_id}/files"):
            out.append(f)
            if on_progress is not None and len(out) % 50 == 0:
                on_progress(len(out))
        if on_progress is not None:
            on_progress(len(out))
        return out

    def course_documents(self, course_id, exts: set[str] | None = None) -> list[dict]:
        exts = exts or DOC_EXT
        out = []
        for f in self.course_files(course_id):
            ext = file_ext(f)
            if ext in exts:
                f["_ext"] = ext
                out.append(f)
        return out

    def course_folders(self, course_id) -> list[dict]:
        return list(self.paged(f"/courses/{course_id}/folders"))

    def file_info(self, file_id) -> dict:
        return self.get(f"/files/{file_id}")

    def set_file_hidden(self, file_id, hidden: bool = True) -> dict:
        """Hide a file from students in Files, or show it again. Not a delete:
        the file and its id stay, and the instructor still sees it."""
        import json as _json
        body = _json.dumps({"hidden": bool(hidden)}).encode("utf-8")
        payload, _ = self._request("PUT", f"/files/{file_id}", body, "application/json")
        return payload

    def folder_files(self, folder_id) -> list[dict]:
        return list(self.paged(f"/folders/{folder_id}/files"))

    # ------------------------------------------------------------ download
    MAX_HOPS = 5

    def _open_following(self, url: str, use_token: bool, timeout: int):
        """Open a file link and follow its redirects by hand, up to five.

        A Canvas download link does not answer with the file. It redirects to
        the file service, which may redirect to storage, which may redirect
        once more to a regional bucket; and a file that lives on another part
        of Canvas (its id reads like 1613~113236383) is first redirected to
        that address ON Canvas, which needs the token again. Following only
        one hop reported such a file as "not allowed".

        Three rules hold on every hop:
          * the token goes only on a request to the Canvas host itself;
          * a hop on the Canvas host must pass the content policy;
          * a redirect may only lead to Canvas or one of its file hosts, and
            never to a sign-in page.
        """
        from .canvas import _keep_cookies          # here: canvas.py imports this module
        redirects = (301, 302, 303, 307, 308)
        allowed_hosts = getattr(self, "allowed_hosts", None)
        target = url
        cookies: dict = {}
        seen: set[str] = set()
        for hop in range(self.MAX_HOPS + 1):
            if target in seen:
                raise DownloadError(BUSY, "redirect_loop", "Canvas sent the download round in a circle "
                                    f"at {short_url(target) or _host(target)}")
            seen.add(target)
            on_canvas = canvas_policy.same_host(self.base, target)
            if hop:
                if not canvas_policy.file_url_allowed(target, self.base, allowed_hosts):
                    raise DownloadError(DENIED, "redirect", "Canvas sent the download to "
                                        f"{_host(target) or 'an address'} which is not one of its file hosts")
                path = (urllib.parse.urlsplit(target).path or "").lower()
                if on_canvas and (path == "/login" or path.startswith("/login/")):
                    raise DownloadError(DENIED, "login", "Canvas asked this account to sign in "
                                        "instead of sending the file")
                if on_canvas:
                    canvas_policy.check_scope(self.scope, "GET", target)
            try:
                resp = self._open_url(target, bool(use_token and on_canvas), timeout, cookies)
            except urllib.error.HTTPError as exc:
                loc = (exc.headers.get("Location") or "").strip() if exc.code in redirects else ""
                if not loc or hop >= self.MAX_HOPS:
                    raise
                _keep_cookies(exc.headers, target, cookies)
                target = urllib.parse.urljoin(target, loc)
                continue
            code = getattr(resp, "status", None) or 200
            if code in redirects:                      # an opener that hands the 3xx back
                loc = (resp.headers.get("Location") or "").strip()
                try:
                    if not loc or hop >= self.MAX_HOPS:
                        raise DownloadError(BUSY, "redirect", f"HTTP {code} with nowhere to go from "
                                            f"{short_url(target) or _host(target)}")
                    _keep_cookies(resp.headers, target, cookies)
                finally:
                    resp.close()
                target = urllib.parse.urljoin(target, loc)
                continue
            return resp
        raise DownloadError(BUSY, "redirect_loop", "Canvas redirected the download more than "
                            f"{self.MAX_HOPS} times")

    def download_file(self, url: str, dest: Path, expect_size: int | None = None) -> Path:
        """Fetch a Canvas file URL to `dest`, atomically, verifying the byte count.

        Pre-signed URLs (S3/CloudFront) reject a bearer token, so the first try
        is unauthenticated; the token is only attached when the URL is on the
        Canvas host itself.

        Every failure is raised as a DownloadError whose `cls` says which of
        the four kinds it was (see classify_failure), so the screen can say
        "not allowed" or "the network" rather than an exception's name.
        """
        dest = Path(dest)
        ext = dest.suffix.lower()
        # Only course documents are capped; an export cartridge may be bigger.
        limit = FILE_LIMIT if ext in DOC_EXT else 0
        if not url:
            # Canvas leaves the link out of a file locked or hidden from this account.
            raise DownloadError(DENIED, "no_url", "Canvas gave no download link for this file "
                                "(locked or hidden from this account)", dest.name)
        if limit and expect_size and int(expect_size) > limit:
            raise DownloadError(FILE, "too_large", f"{int(expect_size)} bytes, over the "
                                f"{FILE_LIMIT // (1024 * 1024)} MB limit", dest.name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        on_canvas = canvas_policy.same_host(self.base, url)
        if on_canvas:
            canvas_policy.check_scope(self.scope, "GET", url)
        # With the token first when the link is on Canvas: without it Canvas
        # may answer with its sign-in page. The token is only ever put on a
        # request to the Canvas host itself (see _open_following).
        attempts = [True, False] if on_canvas else [False]
        last: BaseException | None = None
        for use_token in attempts:
            try:
                resp = self._open_following(url, use_token, max(self.timeout, 300))
                with resp:
                    declared = resp.headers.get("Content-Length")
                    if limit and declared and declared.isdigit() and int(declared) > limit:
                        raise DownloadError(FILE, "too_large", f"{declared} bytes, over the "
                                            f"{FILE_LIMIT // (1024 * 1024)} MB limit", dest.name)
                    total = 0
                    with open(part, "wb") as fh:
                        while True:
                            chunk = resp.read(1 << 18)
                            if not chunk:
                                break
                            fh.write(chunk)
                            total += len(chunk)
                            if limit and total > limit:
                                raise DownloadError(FILE, "too_large", f"over the "
                                                    f"{FILE_LIMIT // (1024 * 1024)} MB limit",
                                                    dest.name)
                want = expect_size if expect_size else (int(declared) if declared else None)
                if total == 0:
                    last = DownloadError(FILE, "empty", "Canvas sent 0 bytes", dest.name)
                    continue
                # What the bytes are comes before how many there are: Canvas's
                # sign-in page is always shorter than the file it stands in
                # for, and it is an access problem, not a download cut short.
                bad = sniff_problem(part, ext)
                if bad:
                    last = DownloadError(bad[0], bad[1], bad[2], dest.name)
                    continue
                if want is not None and total != int(want):
                    last = DownloadError(FILE, "short", f"got {total} bytes, expected {want}",
                                         dest.name)
                    continue
                os.replace(part, dest)
                return dest
            except DownloadError as exc:
                last = exc
                if exc.reason == "too_large":
                    break
            except Exception as exc:  # noqa: BLE001
                last = exc
            finally:
                if part.exists():
                    try:
                        part.unlink()
                    except OSError:
                        pass
        if isinstance(last, DownloadError):
            raise last
        info = classify_failure(last or RuntimeError("no attempt was made"), "file", ext, url)
        raise DownloadError(info["cls"], info["reason"], info["detail"], dest.name) from last

    # -------------------------------------------------------------- upload
    # Canvas takes three steps, and they want different treatment when you are
    # uploading a whole course's worth of files:
    #
    #   1. POST /courses/:id/files asks for a slot        (token, form)
    #   2. POST the multipart to the pre-signed URL       (NO token)
    #   3. follow the Location Canvas answers with        (token) to confirm
    #
    # Step 1 is small, rate-limited, and hands back a single-use slot, so it is
    # asked for one file at a time. Step 2 is the whole file on the wire, so on
    # a slow link it is worth running several at once. `upload_course_file` does
    # all three for one file; a caller pushing hundreds of them calls
    # `request_upload_slot` in sequence and `send_upload_body` in parallel.
    def request_upload_slot(self, course_id, name: str, size: int,
                            folder_id: int | str | None = None,
                            content_type: str = "application/octet-stream",
                            on_duplicate: str = "overwrite") -> dict:
        """Step 1 on its own. The slot it returns is single-use: a failed body
        send needs a fresh one, so never retry step 2 against the same offer."""
        fields = [("name", name), ("size", str(size)), ("content_type", content_type),
                  ("on_duplicate", on_duplicate)]
        if folder_id is not None:
            fields.append(("parent_folder_id", str(folder_id)))
        return self._post_form("POST", f"/courses/{course_id}/files", fields)

    def send_upload_body(self, offer: dict, name: str, path: Path,
                         content_type: str = "application/octet-stream") -> dict:
        """Steps 2 and 3 for a slot from `request_upload_slot`, streamed from
        disk. Safe to run several of these at once."""
        return self._finish_upload(offer, name, Path(path), content_type)

    def upload_course_file(self, course_id, name: str, path: Path,
                           folder_id: int | str | None = None,
                           content_type: str = "application/octet-stream",
                           on_duplicate: str = "overwrite") -> dict:
        """All three steps for one file."""
        path = Path(path)
        offer = self.request_upload_slot(course_id, name, path.stat().st_size,
                                         folder_id, content_type, on_duplicate)
        return self.send_upload_body(offer, name, path, content_type)

    def _finish_upload(self, offer: dict, name: str, path: Path, content_type: str) -> dict:
        url = (offer or {}).get("upload_url")
        if not url:
            raise RuntimeError(f"Canvas did not offer an upload slot for {name}: {offer}")
        boundary = "----courseforge" + _secrets.token_hex(16)
        head = bytearray()
        for key, value in (offer.get("upload_params") or {}).items():
            head += f"--{boundary}\r\n".encode()
            head += f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode()
            head += str(value).encode("utf-8") + b"\r\n"
        # A course-authored display name could otherwise end the header early.
        safe = name.replace("\r", " ").replace("\n", " ").replace('"', "%22")
        head += f"--{boundary}\r\n".encode()
        head += (f'Content-Disposition: form-data; name="file"; filename="{safe}"\r\n'
                 f"Content-Type: {content_type}\r\n\r\n").encode("utf-8")
        tail = f"\r\n--{boundary}--\r\n".encode()
        body = _ConcatReader(bytes(head), path, tail)
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("Content-Length", str(body.length))
        req.add_header("User-Agent", self.user_agent())
        req.add_header("Accept", "application/json")
        opener = urllib.request.build_opener(self._NoRedirect)
        try:
            with opener.open(req, timeout=max(self.timeout, 600)) as resp:
                status, raw, location = resp.status, resp.read(), resp.headers.get("Location")
        except urllib.error.HTTPError as exc:
            status, raw, location = exc.code, exc.read(), exc.headers.get("Location")
            if status >= 400:
                from .canvas import CanvasError
                raise CanvasError(status, url, raw.decode("utf-8", "replace")) from None
        finally:
            body.close()
        if status in (301, 302, 303, 307, 308) and location:
            payload_back, _ = self._request("GET", location)
            return payload_back or {}
        text = raw.decode("utf-8", "replace")
        return json.loads(text) if text.strip() else {}

    def find_course_file(self, course_id, display_name: str, folder_id=None) -> dict | None:
        """Pair by (display_name, folder_id): an overwrite gets a fresh id."""
        for f in self.course_files(course_id):
            if f.get("display_name") == display_name and \
                    (folder_id is None or str(f.get("folder_id")) == str(folder_id)):
                return f
        return None

    def user_agent(self) -> str:
        from .canvas import USER_AGENT
        return USER_AGENT
