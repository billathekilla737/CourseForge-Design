"""More checks: three looks at a course that the accessibility scans do not take.

    /api/visit/{cid}/checks       GET   the last results, with the marks made here
    /api/visit/{cid}/checks/run   POST  (job) read the course and check it again
    /api/visit/{cid}/checks/mark  POST  {what: file|video|dated, id, on}  a local mark

1. Files nothing links to: course files no page, assignment, discussion, quiz
   description, the syllabus or a module points at. The designer asks the
   instructor whether they are still used before spending time fixing them.
2. Videos to check for captions: embedded or linked video, with the page it is
   on. Whether a video has captions cannot be told from here, except for a
   <video> with a captions or subtitles <track>.
3. Links that do not work: every outside link is tried (HEAD, then GET), with
   no Canvas token, cookie or other credential, and never to a local or
   private network address. Links to a course file that is gone are flagged.
4. Out-of-date content: an earlier term, a full date in an earlier year, and
   office hours and email addresses to double-check. Conservative on purpose.

Everything here READS Canvas through app.content; nothing is written to
Canvas. Results and marks are kept in the course's visit folder.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin, urlsplit

from .. import terms
from ..canvas_files import file_ext
from ..routing import HTTPError, route
from . import core

RESULTS = "checks.json"
MARKS = "checks-marks.json"

TIMEOUT = 8                 # seconds for each outside request
WORKERS = 8                 # outside links checked at a time
MAX_REDIRECTS = 5
MAX_LINKS = 3000            # distinct outside links checked in one run
MAX_DATED = 300
# Only these two headers ever go to an outside site: no token, no cookie.
USER_AGENT = "CourseForge-Design link check"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "*/*"}

WORKS, BROKEN, UNCHECKED, GONE = "works", "broken", "unchecked", "gone"


def _n(n: int, one: str, many: str | None = None) -> str:
    return core._n(n, one, many)


def _id(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


def size_text(n) -> str:
    n = float(n or 0)
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} bytes" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


# ------------------------------------------------------------- reading HTML
BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
         "section", "article", "blockquote", "pre", "ul", "ol", "table", "hr", "dd", "dt",
         "header", "footer", "figure", "figcaption", "caption"}


class _Scan(HTMLParser):
    """One pass over a body: what it points at, its <video>s, and its words."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs: list[dict] = []
        self.videos: list[dict] = []
        self.parts: list[str] = []
        self._a = None
        self._video = None
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag in BLOCK:
            self.parts.append("\n")
        in_video = self._video is not None
        if tag == "a":
            ref = {"tag": "a", "url": a.get("href", ""), "text": "", "cls": a.get("class", ""),
                   "ident": a.get("id", ""), "in_video": in_video}
            self.refs.append(ref)
            self._a = ref
        elif tag in ("iframe", "img", "embed", "source", "object"):
            url = a.get("data", "") if tag == "object" else a.get("src", "")
            text = a.get("title") or a.get("alt") or a.get("aria-label") or ""
            self.refs.append({"tag": tag, "url": url, "text": text, "cls": a.get("class", ""),
                              "ident": a.get("id", ""), "in_video": in_video})
            if self._a is not None and not self._a["text"] and text:
                self._a["text"] = text
            if tag == "source" and in_video:
                self._video["srcs"].append(url)
        elif tag == "video":
            self._video = {"src": a.get("src", ""), "srcs": [], "tracks": [],
                           "title": a.get("title") or a.get("aria-label") or ""}
            self.videos.append(self._video)
        elif tag == "track" and in_video:
            # A <track> with no kind is subtitles (HTML).
            self._video["tracks"].append((a.get("kind") or "subtitles").strip().lower())

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a":
            self._a = None
        elif tag == "video":
            self._video = None
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        self.parts.append(data)
        if self._a is not None:
            self._a["text"] += data

    def lines(self) -> list[str]:
        text = "".join(self.parts)
        return [ln for ln in (" ".join(x.split()) for x in text.split("\n")) if ln]


def scan(body: str) -> _Scan:
    p = _Scan()
    try:
        p.feed(str(body or ""))
        p.close()
    except Exception:  # noqa: BLE001 -- a malformed page still gives what was read
        pass
    for r in p.refs:
        r["url"] = str(r["url"]).strip()
        r["text"] = " ".join(str(r["text"]).split())[:160]
    return p


# ------------------------------------------------------------------- files
FILE_REF = re.compile(r"/(?:files|media_attachments(?:_iframe)?)/(\d+)")
GROUPS = (
    ("old", "Old-format PowerPoint and Word files (.ppt, .doc)", {".ppt", ".pps", ".doc"}),
    ("pdf", "PDFs", {".pdf"}),
    ("pptx", "PowerPoint", {".pptx", ".ppsx", ".potx"}),
    ("docx", "Word", {".docx", ".dotx"}),
    ("other", "Everything else", None),
)


def _folder_names(folders) -> dict:
    out = {}
    for f in folders or []:
        name = str(f.get("full_name") or f.get("name") or "")
        if name.lower().startswith("course files"):
            name = name[len("course files"):].lstrip("/")
        out[str(f.get("id"))] = name
    return out


def linked_file_ids(bodies, modules) -> set[str]:
    """Every course file id a body or a module points at."""
    ids: set[str] = set()
    for it in bodies:
        ids.update(FILE_REF.findall(it.get("body") or ""))
    for m in modules or []:
        for mi in m.get("items") or []:
            if str(mi.get("type") or "") == "File" and mi.get("content_id") is not None:
                ids.add(str(mi["content_id"]))
    return ids


def unused_files(files, folders, bodies, modules) -> dict:
    linked = linked_file_ids(bodies, modules)
    names = _folder_names(folders)
    groups = {g[0]: [] for g in GROUPS}
    for f in files or []:
        fid = str(f.get("id"))
        if fid in linked:
            continue
        ext = file_ext(f)
        gid = next((g[0] for g in GROUPS if g[2] and ext in g[2]), "other")
        groups[gid].append({"id": fid, "name": str(f.get("display_name") or f.get("filename") or fid),
                            "folder": names.get(str(f.get("folder_id")), ""),
                            "size": int(f.get("size") or 0)})
    out = []
    for gid, label, _exts in GROUPS:
        rows = sorted(groups[gid], key=lambda r: (-r["size"], r["name"].lower()))
        if rows:
            out.append({"id": gid, "label": label, "files": rows})
    return {"groups": out, "listed": len(files or [])}


# ------------------------------------------------------------------ videos
VIDEO_EXT = (".mp4", ".mov", ".webm", ".m4v")


def _abs(url: str) -> str:
    return "https:" + url if url.startswith("//") else url


def _host(url: str) -> str:
    try:
        return (urlsplit(_abs(url)).hostname or "").lower()
    except ValueError:
        return ""


def _host_is(host: str, *domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def provider(url: str, cls: str = "", ident: str = "") -> str:
    """Which kind of video a link or embed is, or "" when it is not one."""
    u = unquote(str(url or "")).lower()
    host = _host(u)
    if _host_is(host, "youtube.com", "youtube-nocookie.com", "youtu.be"):
        return "YouTube"
    if _host_is(host, "vimeo.com"):
        return "Vimeo"
    if "kaltura" in u:
        return "Kaltura"
    if "panopto" in u:
        return "Panopto"
    if ("media_comment" in (cls or "").lower() or (ident or "").lower().startswith("media_comment")
            or "/media_objects" in u or "media_attachments" in u):
        return "Canvas media"
    try:
        path = urlsplit(_abs(u)).path
    except ValueError:
        path = ""
    if path.endswith(VIDEO_EXT):
        return "Video file"
    return ""


def find_videos(item: dict, sc: _Scan, video_files: dict) -> list[dict]:
    rows, seen = [], set()

    def add(kind, url, text, captions=False):
        norm = url.split("#")[0]
        vid = _id(item["key"], norm or text)
        if vid in seen:
            return
        seen.add(vid)
        link = _abs(url)
        rows.append({"id": vid, "provider": kind, "text": text[:160],
                     "video_url": link if link.lower().startswith(("http://", "https://")) else "",
                     "key": item["key"], "title": item["title"], "page_url": item["url"],
                     "captions_track": bool(captions)})

    for n, v in enumerate(sc.videos):
        src = v["src"] or next((s for s in v["srcs"] if s), "")
        tracks = [k for k in v["tracks"] if k in ("captions", "subtitles")]
        add("Video in the page", src or f"video-{n}", v["title"] or "A video placed in the page",
            captions=bool(tracks))
    for r in sc.refs:
        if r["in_video"] or r["tag"] not in ("a", "iframe", "embed", "object"):
            continue
        kind = provider(r["url"], r["cls"], r["ident"])
        if not kind:
            m = FILE_REF.search(r["url"])
            if m and m.group(1) in video_files:
                kind = "Video file in the course"
                if not r["text"]:
                    r["text"] = video_files[m.group(1)]
        if kind:
            add(kind, r["url"], r["text"] or ("An embedded video" if r["tag"] != "a" else "A video link"))
    return rows


# ------------------------------------------------------------------- links
class Blocked(Exception):
    """The address is local, private or otherwise not on the open internet."""


def _resolve(host: str, port: int) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def vet(host: str, port: int) -> str:
    """The address to connect to, once every address the name has is public.
    Raises Blocked for localhost, private, loopback, link-local and the like."""
    host = (host or "").strip("[]").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".localhost"):
        raise Blocked(host)
    try:
        addrs = [str(ipaddress.ip_address(host))]
    except ValueError:
        addrs = _resolve(host, port)
    if not addrs:
        raise socket.gaierror("no address")
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            ip = mapped
        if (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
            raise Blocked(host)
    return addrs[0].split("%")[0]


class _PinnedHTTP(http.client.HTTPConnection):
    """Connects to the address that was checked, not to a fresh lookup."""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _fetch(method: str, url: str, ip: str) -> tuple[int, str]:
    """One request, no redirects followed, only HEADERS sent. -> (status, Location)."""
    parts = urlsplit(url)
    https = parts.scheme.lower() == "https"
    port = parts.port or (443 if https else 80)
    cls = _PinnedHTTPS if https else _PinnedHTTP
    conn = cls(parts.hostname, port, ip, TIMEOUT)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if parts.query:
        path += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=~-._?")
    try:
        conn.request(method, path, headers=dict(HEADERS))
        resp = conn.getresponse()
        return resp.status, resp.getheader("Location") or ""
    finally:
        conn.close()


def _verdict(status: str, reason: str, code=None, blocked=False) -> dict:
    out = {"status": status, "reason": reason, "code": code}
    if blocked:
        out["blocked"] = True
    return out


def classify(code: int) -> dict:
    if 200 <= code < 300:
        return _verdict(WORKS, "", code)
    if code in (404, 410):
        return _verdict(BROKEN, "The page is not there any more." if code == 404
                        else "The site says the page has been removed.", code)
    if code >= 500:
        return _verdict(BROKEN, "The site answered with an error.", code)
    if code in (401, 403, 405, 429):
        return _verdict(UNCHECKED, "The site turns away automatic checks. Open it by hand.", code)
    return _verdict(UNCHECKED, "The site gave an unusual answer. Open it by hand.", code)


def check_url(url: str, fetch=None) -> dict:
    """Try one outside link: HEAD, then GET if HEAD does not settle it.
    Redirects are followed by hand, and every address is checked again."""
    fetch = fetch or _fetch
    current = _abs(url)
    for _hop in range(MAX_REDIRECTS + 1):
        try:
            parts = urlsplit(current)
            scheme, host, port = parts.scheme.lower(), parts.hostname, parts.port
        except ValueError:
            return _verdict(UNCHECKED, "The web address is not written correctly.")
        if scheme not in ("http", "https") or not host:
            return _verdict(UNCHECKED, "It leads to something other than a web page. Open it by hand.")
        port = port or (443 if scheme == "https" else 80)
        try:
            ip = vet(host, port)
            try:
                code, loc = fetch("HEAD", current, ip)
            except (socket.gaierror, ConnectionRefusedError, TimeoutError, socket.timeout):
                raise
            except Exception:  # noqa: BLE001 -- some sites drop HEAD; GET settles it
                code, loc = None, ""
            if code is None or not (200 <= code < 400):
                code, loc = fetch("GET", current, ip)
        except Blocked:
            return _verdict(UNCHECKED, "It points at a local or private network address, so it "
                            "was not opened from here. Open it by hand if it matters.", blocked=True)
        except socket.gaierror:
            return _verdict(BROKEN, "The site's name could not be found.")
        except ConnectionRefusedError:
            return _verdict(BROKEN, "The site refused the connection.")
        except (TimeoutError, socket.timeout):
            return _verdict(UNCHECKED, f"The site took longer than {TIMEOUT} seconds to answer. "
                            "Open it by hand.")
        except ssl.SSLError:
            return _verdict(UNCHECKED, "The site's security certificate did not check out. "
                            "Open it by hand.")
        except (OSError, http.client.HTTPException, ValueError):
            return _verdict(UNCHECKED, "The site could not be reached. Open it by hand.")
        if code in (301, 302, 303, 307, 308) and loc:
            current = urljoin(current, loc)
            continue
        if 300 <= code < 400:
            return _verdict(UNCHECKED, "The site sends visitors somewhere else. Open it by hand.", code)
        return classify(code)
    return _verdict(UNCHECKED, "The site sends visitors round in circles. Open it by hand.")


def _canvas_hosts(app) -> set[str]:
    hosts = set()
    for base in (getattr(getattr(app, "cfg", None), "base_url", ""),
                 getattr(getattr(app, "content", None), "base", "")):
        h = _host(str(base or ""))
        if h:
            hosts.add(h)
    return hosts


def _is_canvas(host: str, canvas: set[str]) -> bool:
    return not host or host in canvas or host.endswith(".instructure.com")


def collect_links(items, canvas: set[str], cid, file_ids: set[str] | None):
    """-> (outside: {url: [use]}, gone: [use]). A use is where one link sits."""
    outside: dict[str, list] = {}
    gone: list = []
    own = re.compile(r"^(?:/api/v1)?(?:/courses/" + re.escape(str(cid)) + r")?/files/(\d+)")
    for it, sc in items:
        seen = set()
        for r in sc.refs:
            url = r["url"]
            if not url or url.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
                continue
            full = _abs(url)
            low = full.lower()
            if low.startswith(("http://", "https://")) and not _is_canvas(_host(full), canvas):
                key = full.split("#")[0]
                if (it["key"], key) in seen:
                    continue
                seen.add((it["key"], key))
                outside.setdefault(key, []).append({"key": it["key"], "url": key, "text": r["text"]})
                continue
            if file_ids is None:
                continue
            try:
                path = urlsplit(full).path if low.startswith(("http://", "https://")) else url.split("?")[0]
            except ValueError:
                continue
            m = own.match(path)
            if m and m.group(1) not in file_ids and (it["key"], m.group(1)) not in seen:
                seen.add((it["key"], m.group(1)))
                gone.append({"key": it["key"], "url": url, "text": r["text"], "status": GONE,
                             "reason": "It points at a course file that is no longer in the course.",
                             "code": None})
    return outside, gone


def check_links(urls: list[str], log=None, fetch=None) -> tuple[dict, bool]:
    """Check each url, WORKERS at a time. -> ({url: verdict}, stopped)."""
    log = log or core.gateway.QUIET
    out: dict[str, dict] = {}
    stopped = False
    total = len(urls)
    if not total:
        return out, False
    pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="cf-linkcheck")
    try:
        futs = {pool.submit(check_url, u, fetch): u for u in urls}
        for done, fut in enumerate(as_completed(futs), 1):
            u = futs[fut]
            try:
                out[u] = fut.result()
            except Exception:  # noqa: BLE001
                out[u] = _verdict(UNCHECKED, "The check did not finish. Open it by hand.")
            if done % 5 == 0 or done == total:
                log(f"Tried {done} of {_n(total, 'outside link')}", done, total)
            if getattr(log, "stopped", False):
                stopped = True
                for f in futs:
                    f.cancel()
                break
    finally:
        pool.shutdown(wait=not stopped, cancel_futures=True)
    return out, stopped


# ------------------------------------------------------------ out of date
SEASON = {"spring": 1, "summer": 2, "fall": 3, "autumn": 3, "winter": 4}
TERM_RE = re.compile(r"\b(Spring|Summer|Fall|Autumn|Winter|SPRING|SUMMER|FALL|AUTUMN|WINTER)"
                     r"(?:\s+(?:[Ss]emester|[Tt]erm|[Ss]ession|[Qq]uarter))?(?:\s+of)?,?\s+'?(20\d{2})\b")
MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
         r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
DATE_RES = (
    re.compile(r"\b" + MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+(20\d{2})\b"),
    re.compile(r"\b\d{1,2}\s+" + MONTH + r"\.?,?\s+(20\d{2})\b"),
    re.compile(r"\b(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/(20\d{2})\b"),
    re.compile(r"\b(20\d{2})-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b"),
)
# A date right after one of these is a citation or a record, not a deadline.
CITED = re.compile(r"(retrieved|accessed|published|copyright|©|\(c\)|updated|revised|posted|cited|"
                   r"edition|founded|established|since|issued|released|archived|written)\W*(on|in)?\W*$",
                   re.I)
OFFICE_RE = re.compile(r"\boffice\s+hours?\b", re.I)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
EXAMPLE_DOMAINS = ("example.com", "example.org", "example.net", "example.edu", "test")

DATED_LABELS = {
    "term": "Names an earlier term",
    "date": "A date in an earlier year",
    "office": "Office hours: check they are still right",
    "email": "Email address: check it is still right",
}


def current_term(app, cid, today: date | None = None) -> tuple[int, int, str]:
    """(year, season order, label) of the course's term; the calendar's if unknown."""
    label = ""
    try:
        for c in app.courses() or []:
            if str(c.get("id")) == str(cid):
                label = str(c.get("term_label") or c.get("term") or "")
                break
    except Exception:  # noqa: BLE001 -- no list to hand: the calendar decides
        label = ""
    m = TERM_RE.search(label) if label else None
    if m:
        return int(m.group(2)), SEASON[m.group(1).lower()], f"{m.group(1).title()} {m.group(2)}"
    code = terms.current_code(today)
    return int(code[:4]), SEASON[terms.SEASONS[code[4:]][0].lower()], terms.label_for(code)


def _snip(line: str, start: int, end: int, width: int = 80) -> dict:
    a, b = max(0, start - width), min(len(line), end + width)
    return {"before": ("…" if a > 0 else "") + line[a:start], "match": line[start:end],
            "after": line[end:b] + ("…" if b < len(line) else "")}


def find_dated(item: dict, lines: list[str], term: tuple, today: date | None = None) -> list[dict]:
    year, season = term[0], term[1]
    date_year = min(year, (today or date.today()).year)
    out, seen = [], set()
    office = 0

    def add(kind, line, m, dedupe):
        if dedupe in seen:
            return
        seen.add(dedupe)
        out.append({"id": _id(item["key"], kind, dedupe), "kind": kind, "label": DATED_LABELS[kind],
                    "key": item["key"], "title": item["title"], "page_url": item["url"],
                    **_snip(line, m.start(), m.end())})

    for line in lines:
        taken = []
        for m in TERM_RE.finditer(line):
            if (int(m.group(2)), SEASON[m.group(1).lower()]) < (year, season):
                add("term", line, m, ("term", m.group(0).lower(), line[:40]))
            taken.append((m.start(), m.end()))
        for rx in DATE_RES:
            for m in rx.finditer(line):
                if any(s <= m.start() < e for s, e in taken):
                    continue
                y = int(next(g for g in m.groups() if g and g.startswith("20")))
                if y >= date_year or CITED.search(line[max(0, m.start() - 40):m.start()]):
                    continue
                taken.append((m.start(), m.end()))
                add("date", line, m, ("date", m.group(0), line[:40]))
        m = OFFICE_RE.search(line)
        if m and office < 2 and ("office", line[:120]) not in seen:
            add("office", line, m, ("office", line[:120]))
            office += 1
        for m in EMAIL_RE.finditer(line):
            domain = m.group(0).rsplit("@", 1)[1].lower()
            if any(domain == d or domain.endswith("." + d) for d in EXAMPLE_DOMAINS):
                continue
            add("email", line, m, ("email", m.group(0).lower()))
    return out


# ------------------------------------------------------------------ the run
def _paths(app, cid):
    d = core.vdir(app, cid)
    return d / RESULTS, d / MARKS


def run(app, cid, log=None, fetch=None, today: date | None = None) -> dict:
    """Read the course and run the checks. Reads Canvas; writes only here."""
    log = log or core.gateway.QUIET
    cid = str(cid)
    errors: list[str] = []
    stopped = False

    def stop_now():
        return bool(getattr(log, "stopped", False))

    log("Reading the pages, assignments, discussions, quizzes and syllabus")
    bodies: list[dict] = []
    try:
        for it in app.content.iter_content_bodies(cid):
            bodies.append({"kind": it.get("kind"), "key": str(it.get("key") or ""),
                           "title": str(it.get("title") or "Untitled"),
                           "url": str(it.get("url") or ""), "body": it.get("body") or ""})
            if len(bodies) % 10 == 0:
                log(f"Read {_n(len(bodies), 'page or other item')}")
            if stop_now():
                stopped = True
                break
    except Exception as exc:  # noqa: BLE001
        errors.append(f"The course's pages could not all be read: {exc}"[:300])

    def read(label, fn):
        if stopped:
            return None
        log(f"Reading the course's {label}")
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 -- one list failing must not stop the rest
            errors.append(f"The course's {label} could not be read: {exc}"[:300])
            return None

    files = read("files", lambda: list(app.content.course_files(cid)))
    folders = read("folders", lambda: list(app.content.course_folders(cid))) or []
    modules = read("modules", lambda: list(app.content.modules(cid, include_items=True)))

    items = [(b, scan(b["body"])) for b in bodies]
    file_ids = {str(f.get("id")) for f in files} if files is not None else None

    unused = None
    if files is not None and modules is not None and not stopped:
        unused = unused_files(files, folders, bodies, modules)

    video_files = {str(f.get("id")): str(f.get("display_name") or "")
                   for f in files or []
                   if str(f.get("content-type") or f.get("content_type") or "").startswith("video/")
                   or str(f.get("display_name") or "").lower().endswith(VIDEO_EXT)}
    videos = [v for it, sc in items for v in find_videos(it, sc, video_files)]

    term = current_term(app, cid, today)
    dated = [d for it, sc in items for d in find_dated(it, sc.lines(), term, today)][:MAX_DATED]

    outside, gone = collect_links(items, _canvas_hosts(app), cid, file_ids)
    urls = list(outside)[:MAX_LINKS]
    skipped = max(0, len(outside) - len(urls))
    verdicts: dict = {}
    if urls and not stopped:
        log(f"Trying {_n(len(urls), 'outside link')}, {WORKERS} at a time", 0, len(urls))
        verdicts, stopped = check_links(urls, log, fetch)

    titles = {b["key"]: (b["title"], b["url"]) for b in bodies}
    counts = {WORKS: 0, BROKEN: 0, UNCHECKED: 0, GONE: len(gone), "not_tried": 0}
    by_page: dict[str, list] = {}
    for url, uses in outside.items():
        v = verdicts.get(url)
        if v is None:
            counts["not_tried"] += len(uses)
            continue
        counts[v["status"]] += len(uses)
        if v["status"] == WORKS:
            continue
        for u in uses:
            by_page.setdefault(u["key"], []).append({**u, **v})
    for g in gone:
        by_page.setdefault(g["key"], []).append(g)
    order = {b["key"]: n for n, b in enumerate(bodies)}
    rank = {BROKEN: 0, GONE: 0, UNCHECKED: 1}
    pages = [{"key": k, "title": titles.get(k, ("", ""))[0], "page_url": titles.get(k, ("", ""))[1],
              "links": sorted(v, key=lambda x: (rank.get(x["status"], 2), x["url"]))}
             for k, v in sorted(by_page.items(), key=lambda kv: order.get(kv[0], 1 << 30))]

    rec = {"at": core.now_iso(), "stopped": stopped, "errors": errors,
           "term": term[2], "items_read": len(bodies),
           "unused": unused,
           "videos": videos,
           "links": {"pages": pages, "counts": counts, "outside": len(outside),
                     "over_limit": skipped},
           "dated": dated}
    core._write(_paths(app, cid)[0], rec)
    log("Stopped; what was checked so far is kept" if stopped else "The checks are done")
    return state(app, cid)


# ---------------------------------------------------------------- the state
def _marks(app, cid) -> dict:
    m = core._read(_paths(app, cid)[1], {}) or {}
    return {k: dict(m.get(k) or {}) for k in ("files", "videos", "dated")}


def state(app, cid) -> dict:
    """The last results with the marks made here. Reads this computer only."""
    rec = core._read(_paths(app, cid)[0])
    if not rec:
        return {"course_id": str(cid), "at": None, "counts": {}}
    marks = _marks(app, cid)
    unused = rec.get("unused")
    if unused:
        for g in unused.get("groups") or []:
            for f in g["files"]:
                f["set_aside"] = f["id"] in marks["files"]
            g["count"] = sum(1 for f in g["files"] if not f["set_aside"])
            g["bytes"] = sum(f["size"] for f in g["files"] if not f["set_aside"])
            g["size_text"] = size_text(g["bytes"])
            for f in g["files"]:
                f["size_text"] = size_text(f["size"])
    for v in rec.get("videos") or []:
        v["confirmed"] = v["id"] in marks["videos"]
    for d in rec.get("dated") or []:
        d["dismissed"] = d["id"] in marks["dated"]
    rec["course_id"] = str(cid)
    rec["counts"] = counts(rec)
    return rec


def counts(rec: dict) -> dict:
    """What is still to look at, after the marks; rec as state() returns it."""
    lc = (rec.get("links") or {}).get("counts") or {}
    groups = (rec.get("unused") or {}).get("groups") or []
    return {
        "broken": int(lc.get(BROKEN, 0)) + int(lc.get(GONE, 0)),
        "unchecked": int(lc.get(UNCHECKED, 0)),
        "unused": sum(g.get("count", 0) for g in groups),
        "unused_bytes": sum(g.get("bytes", 0) for g in groups),
        "videos": sum(1 for v in rec.get("videos") or []
                      if not v.get("confirmed") and not v.get("captions_track")),
        "dated": sum(1 for d in rec.get("dated") or [] if not d.get("dismissed")),
    }


def mark(app, cid, what: str, item_id: str, on: bool = True) -> dict:
    kinds = {"file": "files", "video": "videos", "dated": "dated"}
    if what not in kinds:
        raise ValueError("Mark a file, a video or a finding.")
    item_id = str(item_id or "")[:64]
    rec = core._read(_paths(app, cid)[0]) or {}
    known = {
        "files": {f["id"] for g in (rec.get("unused") or {}).get("groups") or [] for f in g["files"]},
        "videos": {v["id"] for v in rec.get("videos") or []},
        "dated": {d["id"] for d in rec.get("dated") or []},
    }[kinds[what]]
    if item_id not in known:
        raise ValueError("That is no longer on the list. Run the checks again.")
    marks = _marks(app, cid)
    if on:
        marks[kinds[what]][item_id] = core.now_iso()
    else:
        marks[kinds[what]].pop(item_id, None)
    core._write(_paths(app, cid)[1], marks)
    return state(app, cid)


# ------------------------------------------------- report card and summary
def _lines(app, cid) -> tuple[list[str], dict] | None:
    st = state(app, cid)
    if not st.get("at"):
        return None
    c = st["counts"]
    lines = []
    if c["broken"]:
        lines.append(_n(c["broken"], "link") + (" does not work" if c["broken"] == 1 else " do not work"))
    if c["unused"]:
        lines.append(_n(c["unused"], "file") + " nothing links to")
    if c["videos"]:
        lines.append(_n(c["videos"], "video") + " to check for captions")
    if c["dated"]:
        lines.append(_n(c["dated"], "date, term or contact detail", "dates, terms or contact details")
                     + " that may be out of date")
    return lines, c


def card_extra(app, cid) -> dict:
    got = _lines(app, cid)
    if not got:
        return {}
    lines, c = got
    href = f"#/c/{cid}/visit/checks"
    return {"first": [{"text": t, "href": href} for t in lines], "checks": c}


def summary_extra(app, cid, summary) -> dict | None:
    got = _lines(app, cid)
    if not got:
        return None
    lines, c = got
    out = []
    for t in lines:
        if t.endswith("nothing links to"):
            t += f" ({size_text(c['unused_bytes'])}). Are they still used?"
        out.append(t)
    if c["unchecked"]:
        out.append(_n(c["unchecked"], "link") + " could not be checked automatically; "
                   "open " + ("it" if c["unchecked"] == 1 else "them") + " by hand")
    return {"title": "Also found", "lines": out} if out else None


core.CARD_EXTRAS.append(card_extra)
core.SUMMARY_EXTRAS.append(summary_extra)


# ------------------------------------------------------------------ routes
@route("GET", "/api/visit/{cid}/checks", "visit")
def get_state(req):
    return state(req.app, req.params["cid"])


@route("POST", "/api/visit/{cid}/checks/run", "visit")
def start_run(req):
    cid = req.params["cid"]
    app = req.app

    def job(log):
        return run(app, cid, log)
    jobs = getattr(app, "jobs", None)
    if jobs is not None and hasattr(jobs, "start"):
        # Started here rather than through req.job so Stop can be offered:
        # this job checks log.stopped between links and keeps what it found.
        return {"job": jobs.start("visit.checks.run", job, key=f"visit.checks.{cid}",
                                  cancellable=True)}
    return req.job("visit.checks.run", job)


@route("POST", "/api/visit/{cid}/checks/mark", "visit")
def post_mark(req):
    body = req.body or {}
    try:
        return mark(req.app, req.params["cid"], str(body.get("what") or ""),
                    str(body.get("id") or ""), on=body.get("on", True) is not False)
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None


__all__ = ["run", "state", "mark", "check_url", "vet", "provider", "card_extra", "summary_extra"]
