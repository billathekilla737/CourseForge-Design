"""Local HTTP server: JSON API plus the page.

Binds to 127.0.0.1 only. Long operations run as background jobs that the page
polls. Every area registers its own routes (see areas.py and routing.py); this
file keeps the shell: setup, health, the course list, jobs and settings.

Design works on course content, never on students. The one Canvas client this
server opens is scoped "content", so a request for submissions, grades,
enrollments, users or messages is refused before it is sent
(canvas_policy.check_scope).
"""
from __future__ import annotations

import atexit
import hashlib
import json
import mimetypes
import os
import secrets
import signal
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlparse

from . import (areas, audit, confirm, coursenames, humanize, llm, machine,
               routing, statesync, terms, update)
from .canvas import CanvasClient, CanvasError
from . import config
from .config import Config
from .store import Store

WEB_DIR = Path(__file__).resolve().parent / "web"


class JobStopped(RuntimeError):
    """The person pressed Stop. Not a failure; the message says what was kept."""

STUDIO_COOKIE = "cf-studio-key"

def api_host_allowed(host: str, port: int) -> bool:
    """True when Host is exactly this process's loopback address and port."""
    got = (host or "").strip().lower()
    return got in (f"127.0.0.1:{int(port)}", f"localhost:{int(port)}")


def keys_match(got: str, expected: str) -> bool:
    if not got or not expected:
        return False
    left, right = got.encode("utf-8"), expected.encode("utf-8")
    if len(left) != len(right):
        return False
    return secrets.compare_digest(left, right)


def request_studio_key(headers) -> str:
    """X-Studio-Key, or the HttpOnly cookie set on the index page (for <img>/<video>)."""
    got = (headers.get("X-Studio-Key") or "").strip()
    if got:
        return got
    for part in (headers.get("Cookie") or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == STUDIO_COOKIE:
            return value.strip()
    return ""


def log_server_error(exc: BaseException, data_dir: Path | str | None = None) -> None:
    """Tracebacks stay on this machine. HTTP 500 JSON does not carry them."""
    traceback.print_exception(exc)
    if not data_dir:
        return
    try:
        path = Path(data_dir) / "server-error.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n--- %s %s ---\n" % (
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                type(exc).__name__))
            traceback.print_exception(exc, file=fh)
    except OSError:
        pass


def build_id() -> str:
    """A fingerprint of the front end as it is on disk right now.

    An open tab keeps running the JavaScript it booted with. After an update the
    server answers with new routes while the page is still asking the old
    questions, and the result is a dialog that contradicts itself: one line from
    the new server, the next from the old script. Every API response carries this
    so the page can notice it has gone stale and say so, instead of leaving
    someone to work out which half to believe.
    """
    parts = []
    names = ["index.html", "style.css", "viewer.js"]
    for sub in ("", "js", "css"):
        folder = WEB_DIR / sub if sub else WEB_DIR
        try:
            names += sorted(f"{sub}/{f.name}" if sub else f.name
                            for f in folder.iterdir()
                            if f.suffix in (".js", ".css") and f.is_file())
        except OSError:
            pass
    for name in dict.fromkeys(names):
        try:
            stat = (WEB_DIR / name).stat()
        except OSError:
            continue
        parts.append(f"{name}:{int(stat.st_mtime)}:{stat.st_size}")
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]


# The page's own files. On Windows, Python reads these from the registry too,
# and a machine where some program has claimed .js (Notepad, a code editor,
# an old Windows Script Host association) reports it as text/plain. The
# browser then refuses to run a single script, and the first screen sits on
# "checking Canvas…" forever with nothing in any log: the server served every
# file with a 200. Pin every type the page loads so the registry has no say.
for _ext, _ctype in ((".js", "text/javascript"), (".mjs", "text/javascript"),
                     (".css", "text/css"), (".html", "text/html"),
                     (".json", "application/json"), (".map", "application/json"),
                     (".svg", "image/svg+xml"), (".wasm", "application/wasm"),
                     (".woff", "font/woff"), (".woff2", "font/woff2"),
                     (".ttf", "font/ttf"), (".ico", "image/x-icon"),
                     (".png", "image/png"), (".webp", "image/webp")):
    mimetypes.add_type(_ctype, _ext)


class JobSink:
    """Progress sink handed to a job function.

    Calling it appends a log line and optionally moves the done/total bar, which
    is what every job already did. `item` reports the live status of one unit of
    work (a student, the class summary) and is deliberately *not* logged: it
    updates several times a second while a single Claude turn runs.
    """

    def __init__(self, jobs: "Jobs", job_id: str):
        self._jobs = jobs
        self._id = job_id

    @property
    def job_id(self) -> str:
        return self._id

    @property
    def stopped(self) -> bool:
        """True once Stop was pressed on this job. Only a cancellable job looks."""
        return self._jobs.stop_requested(self._id)

    def __call__(self, message: str, done: int | None = None,
                 total: int | None = None) -> None:
        self._jobs.log(self._id, message, done, total)

    def item(self, key: str, state: str, detail: str = "",
             finished: bool = False) -> None:
        self._jobs.item(self._id, key, state, detail, finished)


MAX_BODY_BYTES = 16 * 1024 * 1024
# Exceptions whose message is already a sentence for the person.
PLAIN_ERRORS = ("Refused", "PushRefused", "HTTPError", "NotOnThisRoster",
                "ConfirmStale", "UsageLimit")
# Finished jobs are kept so a page that closed the dialog can still read the
# result, but not forever: each one holds its plan or draft in memory.
JOB_KEEP_SECONDS = 60 * 60
JOB_KEEP_COUNT = 200


class Jobs:
    """In-memory registry of background jobs."""

    def __init__(self):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()
        # Returns a sentence while new work may not start (an update is being
        # installed and the app is about to restart), else "". Set by the App.
        self.gate = None

    def count_running(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.get("state") == "running")

    def _sweep(self, now: float) -> None:
        """Drop finished jobs that are old, oldest first past the cap. Caller holds the lock."""
        done = [j for j in self._jobs.values() if j.get("state") != "running"]
        done.sort(key=lambda j: j.get("updated", 0))
        stale = {j["id"] for j in done if now - j.get("updated", now) > JOB_KEEP_SECONDS}
        over = len(self._jobs) - len(stale) - JOB_KEEP_COUNT
        for j in done:
            if over <= 0:
                break
            if j["id"] not in stale:
                stale.add(j["id"])
                over -= 1
        for job_id in stale:
            self._jobs.pop(job_id, None)

    def running(self, key: str) -> str | None:
        """The id of the running job started with this key, if there is one."""
        if not key:
            return None
        with self._lock:
            for job in self._jobs.values():
                if job.get("key") == key and job.get("state") == "running":
                    return job["id"]
        return None

    def stop_requested(self, job_id: str) -> bool:
        with self._lock:
            return bool((self._jobs.get(job_id) or {}).get("stopping"))

    def stop(self, job_id: str) -> dict:
        """Ask a running job to stop. Only jobs started as cancellable can be.

        The job ends itself at its next check; its in-flight Claude calls are
        killed now so that check comes in seconds, not at the end of a read.
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return {"ok": False, "error": "no such job"}
            if job.get("state") != "running":
                return {"ok": False, "error": "this job has already finished"}
            if not job.get("cancellable"):
                return {"ok": False, "error": "this job cannot be stopped partway"}
            job["stopping"] = True
            job["message"] = "stopping…"
            job["updated"] = time.time()
        killed = llm.stop_owned(job_id)
        return {"ok": True, "killed": killed}

    def start(self, kind: str, fn, key: str = "", cancellable: bool = False) -> str:
        """Run fn on a thread and return its job id.

        With `key`, a job already running under the same key is returned
        instead of a second one being started: opening an assignment and
        pressing Re-sync in the same minute used to run two syncs of it side
        by side, and the second read files the first was still writing.

        `cancellable` is a promise that fn checks its sink's `stopped` and
        leaves things consistent when it does. Most jobs make no such promise:
        a push stopped halfway would leave Canvas and this machine disagreeing.
        """
        existing = self.running(key)
        if existing:
            return existing
        held = ""
        try:
            held = self.gate() if callable(self.gate) else ""
        except Exception:  # noqa: BLE001
            held = ""
        if held:
            # The restart that follows an update would end this job midway.
            # Refused as a job that has already failed with the reason, so
            # every caller (routes, the area table) shows the sentence the way
            # it shows any failed job, rather than an exception mid-request.
            job_id = uuid.uuid4().hex[:12]
            now = time.time()
            with self._lock:
                self._sweep(now)
                self._jobs[job_id] = {"id": job_id, "kind": kind, "state": "error",
                                      "error": held, "message": held,
                                      "log": [held], "items": {}, "updated": now,
                                      "key": key, "cancellable": False,
                                      "started_at": datetime.now().isoformat(timespec="seconds")}
            return job_id
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._sweep(now)
            self._jobs[job_id] = {"id": job_id, "kind": kind, "state": "running",
                                  "log": [], "items": {}, "updated": now, "key": key,
                                  "cancellable": bool(cancellable),
                                  "started_at": datetime.now().isoformat(timespec="seconds")}
        sink = JobSink(self, job_id)

        def target() -> None:
            try:
                result = fn(sink)
                with self._lock:
                    self._jobs[job_id].update(state="done", result=result or {},
                                              items={}, updated=time.time())
            except JobStopped as exc:
                with self._lock:
                    self._jobs[job_id].update(state="stopped", message=str(exc),
                                              items={}, updated=time.time())
            except llm.NotLoggedIn as exc:
                with self._lock:
                    self._jobs[job_id].update(state="error", error=str(exc),
                                              needs_login=True, items={},
                                              updated=time.time())
            except llm.UsageLimit as exc:
                # Not a failure of the set-up: the page says to wait, not to sign in.
                with self._lock:
                    self._jobs[job_id].update(state="error", error=str(exc),
                                              usage_limit=True, resets=exc.resets,
                                              items={}, updated=time.time())
            except confirm.ConfirmRequired as exc:
                # Not a failure: the job reached Canvas's doorstep and stopped
                # to ask. The token has to survive out of the worker thread, or
                # the page has nothing to confirm with.
                with self._lock:
                    self._jobs[job_id].update(state="error", items={},
                                              updated=time.time(),
                                              **exc.payload())
            except Exception as exc:  # noqa: BLE001
                # A refusal an area wrote for a person to read is shown as
                # written; the class name is for the log, not the page.
                traceback.print_exc()
                plain = type(exc).__name__ in PLAIN_ERRORS or isinstance(exc, PermissionError)
                with self._lock:
                    self._jobs[job_id].update(state="error",
                                              error=str(exc) if plain else routing.error_text(exc),
                                              items={}, updated=time.time())

        threading.Thread(target=target, daemon=True).start()
        return job_id

    def log(self, job_id: str, message: str, done: int | None = None,
            total: int | None = None) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["log"].append(message)
            job["log"] = job["log"][-200:]
            job["message"] = message
            job["updated"] = time.time()
            if total is not None:
                job["done"], job["total"] = done or 0, total

    def item(self, job_id: str, key: str, state: str, detail: str = "",
             finished: bool = False) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            items = job["items"]
            if finished:
                items.pop(key, None)
            else:
                entry = items.setdefault(key, {"key": key, "started": time.time()})
                entry["state"], entry["detail"] = state, detail
                entry["touched"] = time.time()
            job["updated"] = time.time()

    def get(self, job_id: str) -> dict | None:
        """Snapshot of a job, with live items flattened for the page."""
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            out = {k: v for k, v in job.items() if k not in ("log", "items", "trace")}
            out["log"] = list(job["log"])
            now = time.time()
            out["items"] = [
                {"key": e["key"], "state": e.get("state", ""),
                 "detail": e.get("detail", ""),
                 "elapsed_s": round(now - e["started"], 1),
                 "quiet_s": round(now - e.get("touched", e["started"]), 1)}
                for e in sorted(job["items"].values(), key=lambda e: e["started"])
            ]
            out["idle_s"] = round(now - job.get("updated", now), 1)
            return out


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.store = Store(cfg.data)
        self.jobs = Jobs()
        # Per-launch key the browser sends as X-Studio-Key. Not the Canvas token
        # and not the Assistant hook secret; it only proves the request came
        # from the page this process served.
        self.studio_key = secrets.token_hex(16)
        self._client: CanvasClient | None = None
        self._doctor: dict | None = None
        # Every Canvas write passes through here twice: refused once with a
        # summary, then sent when the same change comes back confirmed.
        self.confirm = confirm.ConfirmGate()
        self.machine = machine.machine(config.user_dir())
        self.state_sync = statesync.StateSyncer(
            self, every_s=int(getattr(cfg, "state_sync_s", 45) or 45))
        self.state = self.state_sync
        self.state_sync.start()
        # The model seam follows config.json ("cli" locally, "api" when hosted).
        llm.configure(cfg)
        # The account of what was done. Whose account it was is one Canvas call,
        # so it is handed over as something to call later rather than made now.
        audit.set_actor_source(lambda: self.client.whoami() or {}, self.machine)
        self.audit_sync = audit.Syncer(self, getattr(cfg, "audit_sync_s", 180))
        self.audit_sync.start()
        # The humanizer brief keeps itself current from its GitHub repository,
        # once a day, on its own thread. Off in config.json means the skill
        # never leaves this PC to ask.
        self.humanize_refresh = humanize.Refresher(cfg)
        if humanize.auto_update_enabled(cfg):
            self.humanize_refresh.start()
        # Whether this copy of the app is current, asked of GitHub on a thread
        # and kept here for the page's version line and banner. A monitor that
        # cannot be built is no reason to keep the app from starting.
        try:
            self.updates = update.Monitor(cfg)
            self.updates.busy = self.jobs.count_running
            self.jobs.gate = self.updates.blocks_jobs
        except Exception as exc:  # noqa: BLE001
            log_server_error(exc, getattr(cfg, "data_dir", None))
            self.updates = None
        # The areas hang their state and routes off the App here.
        self.area_status: dict = {}
        areas.install_all(self)

    @property
    def client(self) -> CanvasClient:
        """The one Canvas client, scoped to course content.

        It cannot reach submissions, grades, enrollments, users or messages:
        canvas_policy refuses those before anything is sent. Studio opened a
        second, "grading" client for that; Design has no such path.
        """
        if self._client is None:
            self._client = CanvasClient(self.cfg.base_url, self.cfg.token(),
                                        scope="content", allowed_hosts=self.cfg.canvas_hosts)
        return self._client

    @property
    def content(self) -> CanvasClient:
        """The same content-scoped client, by the name the areas use."""
        return self.client

    def course_dir(self, course_id) -> Path:
        """Where an area keeps its work for one course: data/<course>/<area>/..."""
        return self.store.course_dir(course_id)

    # ------------------------------------------------------------------ API

    def health(self) -> dict:
        from . import tools as _tools
        out = {
            "app": "CourseForge Design",
            "tools": _tools.detect(self.cfg),
            "areas": {k: v.get("ok", False) for k, v in self.area_status.items()},
            "area_errors": {k: v.get("error") for k, v in self.area_status.items() if not v.get("ok")},
            "llm_backend": llm.backend_name(),
            "base_url": self.cfg.base_url,
            "data_dir": str(self.cfg.data),
            "model": self.cfg.model,
            "models": self.cfg.models,
            "allow_canvas_writes": self.cfg.allow_canvas_writes,
            "machine": self.machine,
            "state_sync": (self.state_sync.status()
                           if getattr(self, "state_sync", None) else {}),
            "canvas": {"ok": False},
            "claude": self._doctor or {"logged_in": None, "detail": "not checked yet"},
        }
        if not self.cfg.has_token():
            # Do not call Canvas. A new computer has no token, and guessing
            # "not connected" sent the course list off to wait on nothing.
            out["canvas"] = {
                "ok": False,
                "reason": "no_token",
                "error": "No Canvas API token is saved on this computer.",
            }
            return out
        try:
            # A stuck address lookup ignores the socket timeout on Windows and
            # holds this request forever. The first screen never gets past
            # "local · not connected" while that is happening.
            me = _within(10, lambda: self.client.get(
                "/users/self/profile", attempts=1, timeout=8))
            out["canvas"] = {"ok": True, "name": me.get("name"), "id": me.get("id")}
        except Exception as exc:  # noqa: BLE001
            out["canvas"] = {"ok": False, "error": str(exc).splitlines()[0][:300]}
        return out

    def check_claude(self) -> dict:
        self._doctor = llm.doctor()
        return self._doctor

    # ------------------------------------------------------- this copy's version
    def version(self, refresh: bool = False, full: bool = True) -> dict:
        """The version line, the update banner and "what changed". Never raises,
        never waits on GitHub: a due check starts on a thread and the answer
        shows on the page's next ask."""
        if self.updates is None:
            from . import __version__
            return {"app": update.APP_NAME, "version": __version__,
                    "label": f"Version {__version__}",
                    "check": {"state": "problem", "reason": "check_failed",
                              "title": update.REASONS["check_failed"][0],
                              "todo": update.REASONS["check_failed"][1], "detail": ""},
                    "stale_server": False}
        return self.updates.snapshot(refresh=refresh, full=full)

    def start_update(self) -> dict:
        """The Update button in the page. Refused while work is running, because
        the restart that follows would end it."""
        if self.updates is None:
            return {"ok": False, "message": "Updating is not available in this copy."}
        running = [j for j in list(getattr(self.jobs, "_jobs", {}).values())
                   if j.get("state") == "running"]
        if update.applying():
            return {"ok": False, "started": False,
                    "message": "An update is already being installed. Wait for it to finish."}
        if running:
            return {"ok": False, "started": False,
                    "message": "Something is still running. Let it finish (or stop "
                               "it), then press Update: the app restarts to update."}
        return self.updates.start_update()

    def version_seen(self, body: dict) -> dict:
        if self.updates is None:
            return {"ok": True}
        return self.updates.mark_changed(dismissed=bool((body or {}).get("dismissed")))

    def set_settings(self, changes: dict) -> dict:
        """Change a runtime setting from the page and persist it to config.json.

        Only the model. Do not add update_repo, base_url or canvas_hosts: those
        are not a dropdown.
        """
        applied: dict = {}
        if "model" in changes:
            value = str(changes["model"])
            if value not in self.cfg.models:
                raise ValueError(
                    f"unknown model {value!r}; choose one of {', '.join(self.cfg.models)} "
                    "or add it to \"models\" in config.json")
            applied["model"] = value
        if applied:
            self.cfg.persist(**applied)
        return {"ok": True, "applied": applied, "model": self.cfg.model,
                "models": self.cfg.models}

    def courses(self, refresh: bool = False) -> list[dict]:
        cached = self.store.courses()
        # A cache written by an older version has no term or teacher fields;
        # refetch rather than show a list without them.
        stale = bool(cached) and any("term_label" not in c or "teachers" not in c
                                     for c in cached)
        if cached and not refresh and not stale:
            # Re-evaluate exclusion against the CURRENT config instead of trusting
            # what was cached. Editing excluded_courses should take effect without
            # forcing a refresh from Canvas.
            for c in cached:
                c["excluded"] = self.cfg.is_excluded(
                    {"id": c.get("id"), "name": c.get("name", ""),
                     "course_code": c.get("code", "")})
            return cached
        try:
            raw = _within(25, lambda: self.client.courses(self.cfg.enrollment_types))
        except Exception as exc:  # noqa: BLE001
            # A new computer has no courses.json, so this call is the whole
            # first screen. Say what Canvas did, instead of a bare exception name.
            line = str(exc).splitlines()[0].strip()[:300]
            raise RuntimeError(
                line or "Could not read your courses from Canvas."
            ) from exc
        courses = []
        for c in raw:
            if not c.get("id"):
                continue
            term = terms.term_of(c)
            courses.append({
                "id": c["id"], "name": c.get("name", ""), "code": c.get("course_code", ""),
                # What a person calls it, with the registrar's prefix and the
                # delivery mode off. One parser, on the server, so every screen
                # shortens a name the same way.
                "title": coursenames.course_title(c),
                "term": (c.get("term") or {}).get("name", ""),
                "term_code": term["code"], "term_label": term["label"],
                "term_sort": term["sort"],
                "teachers": [t.get("display_name") or t.get("name") or ""
                             for t in (c.get("teachers") or []) if isinstance(t, dict)],
                "excluded": self.cfg.is_excluded(c),
            })
        courses.sort(key=lambda c: (c["term_sort"], c["name"]), reverse=True)
        self.store.save_courses(courses)
        return courses

    def term_summary(self, refresh: bool = False) -> dict:
        """Terms that actually have courses, newest first, plus the default."""
        return terms.summarize(self.courses(refresh))

    def default_term(self) -> str:
        courses = self.store.courses() or []
        return (terms.summarize(courses).get("default") or "") if courses else ""

    def setup_state(self) -> dict:
        """What setup still needs, without ever revealing the token itself."""
        env = bool((os.environ.get("CANVAS_TOKEN") or "").strip())
        # Saved per user, not inside this copy of the app: a token written next
        # to config.json is lost the next time the folder is re-downloaded, and
        # a second copy on the same machine cannot see it. An explicit
        # token_path in config.json still wins.
        target = (Path(self.cfg.token_path).expanduser() if self.cfg.token_path
                  else config.user_dir() / config.tokenstore.ENC_NAME)
        have = None
        try:
            have = len(self.cfg.token())
        except Exception:  # noqa: BLE001
            have = None
        return {
            "base_url": self.cfg.base_url,
            "token_len": have,                 # a length, never the value
            "token_path": str(target),
            "env_override": env,
            "token_page": self.cfg.base_url.rstrip("/") + "/profile/settings",
            "checked": [str(path) for path in self.cfg.token_candidates()],
        }

    def save_token(self, token: str, base_url: str | None = None,
                   force: bool = False) -> dict:
        """Verify a pasted token against Canvas, then write it to disk.

        Verification comes first on purpose: a mistyped paste must not be able
        to overwrite a token that was working. The token is written, never
        echoed back, and never written to a log.
        """
        token = Config._clean_token(token or "")
        if not token:
            return {"ok": False, "reason": "empty",
                    "error": "Paste the token first."}
        if any(ch.isspace() for ch in token):
            return {"ok": False, "reason": "malformed",
                    "error": "That has a space or a line break inside it, so it "
                             "is not a whole token. Copy it again from Canvas."}
        if len(token) < 20:
            return {"ok": False, "reason": "malformed",
                    "error": f"That is only {len(token)} characters. Canvas "
                             "tokens are much longer, so this looks like a "
                             "partial copy."}

        host = (base_url or self.cfg.base_url or "").strip().rstrip("/")
        if host and not host.startswith(("http://", "https://")):
            host = "https://" + host
        if not host:
            return {"ok": False, "reason": "no_host",
                    "error": "Set your Canvas web address first."}

        # Ask Canvas who this token belongs to before trusting it.
        try:
            who = CanvasClient(host, token).whoami()
        except CanvasError as exc:
            if exc.status in (401, 403):
                return {"ok": False, "reason": "rejected", "status": exc.status,
                        "error": "Canvas rejected that token. Generate a new one "
                                 "under Account -> Settings -> New Access Token, "
                                 "and copy the whole thing."}
            if not force:
                return {"ok": False, "reason": "unreachable", "status": exc.status,
                        "error": f"{host} answered HTTP {exc.status} instead of "
                                 "identifying you. Check the web address. The "
                                 "token itself has not been saved."}
            who = {}
        except Exception:  # noqa: BLE001
            if not force:
                return {"ok": False, "reason": "unreachable",
                        "error": f"Could not reach {host}. Check the web address "
                                 "for a typo, and that you are online. The token "
                                 "itself has not been saved."}
            who = {}

        # Saved per user, not inside this copy of the app: a token written next
        # to config.json is lost the next time the folder is re-downloaded, and
        # a second copy on the same machine cannot see it. An explicit
        # token_path in config.json still wins.
        try:
            if self.cfg.token_path:
                target = Path(self.cfg.token_path).expanduser()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(token + "\n", encoding="utf-8")
            else:
                # Encrypted at rest on Windows (DPAPI, this account only), a
                # 0600 file elsewhere. Never echoed, never logged.
                target = self.cfg.save_token(token)
        except (OSError, config.tokenstore.TokenError) as exc:
            return {"ok": False, "reason": "write_failed",
                    "error": f"Could not save the token: {exc}"}

        if host != self.cfg.base_url:
            self.cfg.persist(base_url=host)
            self.cfg.base_url = host

        # Drop the cached client so the next call uses the new token.
        self._client = None
        self._doctor = None
        return {
            "ok": True,
            "name": who.get("name") or "",
            "user_id": who.get("id"),
            "verified": bool(who),
            "path": str(target),
            "base_url": host,
            "env_override": bool((os.environ.get("CANVAS_TOKEN") or "").strip()),
        }

    def storage(self) -> dict:
        """How much of the designer's Canvas file room is used.

        Saved work lives there (courseforge-design/), so this is the number to
        watch. The ceiling is rounded up to something a person would say out
        loud, and the difference is charged to what is already used: "17 of
        600 MB" is read at a glance; "17.4 of 599.3" is arithmetic.
        """
        raw = self.client.user_quota()
        quota = int(raw.get("quota") or 0)
        used = int(raw.get("quota_used") or 0)
        step = 10_000_000
        shown = ((quota + step - 1) // step) * step if quota else 0
        return {
            "quota": shown or quota,
            "used": used + max(0, shown - quota),
            "real_quota": quota,
            "real_used": used,
            "folder": statesync.FOLDER.split("/")[0],
        }

    def _require_writes(self, what: str) -> None:
        """The hard lock. Off by default; this is only reached when someone has
        deliberately bolted the doors shut in config.json."""
        if not self.cfg.allow_canvas_writes:
            raise PermissionError(
                f'Canvas writes are locked off in config.json, so {what} is '
                'read-only here. Remove "allow_canvas_writes": false to let '
                'this tool make changes -- each one still has to be confirmed.')

    def _gate(self, kind: str, payload, summary: str, token: str | None,
              detail: str = "", what: str = "this") -> None:
        """Both checks, in the order they should fail.

        The hard lock first, because if writes are bolted off there is no point
        asking for a confirmation that can never be spent. Then the
        confirmation itself, which is what actually protects a live course:
        nothing reaches Canvas until this exact change has been shown and
        agreed to.
        """
        self._require_writes(what)
        self.confirm.require(kind, payload, summary, token, detail)


def make_handler(app: App):
    studio_key = getattr(app, "studio_key", None) or secrets.token_hex(16)
    app.studio_key = studio_key

    def cfg_port() -> int:
        return int(app.cfg.port)

    class Handler(SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(WEB_DIR), **kw)

        def _listen_port(self) -> int:
            try:
                return int(self.server.server_address[1])
            except Exception:
                return cfg_port()

        def _studio_key_ok(self) -> bool:
            return keys_match(request_studio_key(self.headers), studio_key)

        def _hook_secret_ok(self, body: dict) -> bool:
            mgr = getattr(app, "assistant", None)
            expected = getattr(mgr, "secret", None) if mgr is not None else None
            got = body.get("secret") if isinstance(body, dict) else None
            if not isinstance(expected, str) or not isinstance(got, str):
                return False
            return keys_match(got, expected)

        def _allow_api(self, method: str, parts: list, body: dict) -> bool:
            """Host + key for /api. GET /api/health is open. The Assistant hook
            may skip the browser key when body.secret is this launch's hook secret."""
            is_health = method == "GET" and parts[1:] == ["health"]
            if is_health:
                return True
            # Which version this server runs: open without the page key, so a
            # launcher can ask a copy that is already running, and a page that
            # is waiting out a restart can see the new copy come up. The Host
            # check below still applies, so no other website can read it.
            is_version = method == "GET" and parts[1:] == ["version"]
            if not api_host_allowed(self.headers.get("Host") or "", self._listen_port()):
                self._json({"error": "This request did not target the CourseForge "
                                     "Design server on this machine, so it was "
                                     "refused."}, 403)
                return False
            if is_version:
                return True
            is_permission = method == "POST" and parts[1:] == ["assistant", "permission"]
            if is_permission and self._hook_secret_ok(body):
                return True
            if not self._studio_key_ok():
                self._json({"error": "CourseForge Design was restarted, so this "
                                     "page is out of date. Reload this browser "
                                     "page, then try again."}, 403)
                return False
            return True

        def _serve_index(self):
            path = WEB_DIR / "index.html"
            try:
                html = path.read_text(encoding="utf-8")
            except OSError:
                return self._json({"error": "not found"}, 404)
            nonce = secrets.token_urlsafe(16)
            if 'name="cf-secret"' not in html:
                html = html.replace(
                    "<head>",
                    f'<head>\n<meta name="cf-secret" content="{studio_key}">',
                    1)
            html = html.replace(
                '<script type="importmap">',
                f'<script type="importmap" nonce="{nonce}">',
                1)
            body = html.encode("utf-8")
            self._csp_nonce = nonce
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Set-Cookie",
                f"{STUDIO_COOKIE}={studio_key}; Path=/; HttpOnly; SameSite=Strict")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        # ---------------------------------------------------------- helpers
        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-App-Build", build_id())
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        # A screen recording is hundreds of megabytes, and a <video> tag asks for
        # it in pieces: it sends Range for the first frames, then again for every
        # scrub of the timeline. Answering the whole file every time would read
        # it all into memory and leave the player unable to seek at all, so serve
        # byte ranges and stream from disk.
        def _send_file(self, path, ctype: str, download: bool = False):
            try:
                size = path.stat().st_size
            except OSError:
                return self._json({"error": "not found"}, 404)

            start, end = 0, size - 1
            partial = False
            header = (self.headers.get("Range") or "").strip()
            if header.startswith("bytes=") and size:
                first, _, last = header[6:].partition("-")
                try:
                    if first:
                        start = int(first)
                        end = int(last) if last else size - 1
                    elif last:                      # bytes=-500: the tail
                        start = max(0, size - int(last))
                    else:
                        raise ValueError
                except ValueError:
                    start, end = 0, size - 1
                else:
                    end = min(end, size - 1)
                    if start > end or start >= size:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    partial = True

            length = (end - start + 1) if size else 0
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if download:
                self.send_header("Content-Disposition",
                                 f'attachment; filename="{path.name}"')
            self.end_headers()
            if self.command == "HEAD" or not length:
                return
            try:
                with open(path, "rb") as fh:
                    fh.seek(start)
                    left = length
                    while left > 0:
                        chunk = fh.read(min(256 * 1024, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass          # the player seeked away mid-send; nothing to do

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            # Nothing the page sends is more than a few hundred kilobytes; a
            # length past this is a mistake or a hostile client, and reading
            # it would pin a thread and the memory it asks for.
            if length <= 0 or length > MAX_BODY_BYTES:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return {}

        def _same_origin(self) -> bool:
            """Reject a POST that a different website sent to this port.

            The server listens on 127.0.0.1, which stops other machines but not
            the browser: any page the user visits can post to localhost, and
            these endpoints write the Canvas token and the Canvas host. Pointing
            the host at an attacker's server would hand them the real token on
            the next request, so the write endpoints need to know the request
            came from this app's own page.

            A browser POST always carries Origin; a mismatch or a missing Origin
            is refused. A plain HTML form cannot set a JSON content type, so
            requiring one blocks that path. The Assistant hook is the one POST
            allowed without Origin, and only when body.secret matches.
            """
            origin = (self.headers.get("Origin") or "").rstrip("/")
            if not origin:
                return False
            port = self._listen_port()
            allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if origin not in allowed:
                return False
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            return ctype == "application/json"

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            nonce = getattr(self, "_csp_nonce", "")
            script = f"'self' 'nonce-{nonce}'" if nonce else "'self'"
            # wasm-unsafe-eval lets the local Word viewer compile its parser.
            # It does not allow eval of script. The viewer draws .docx pages in
            # the browser; the file is not sent anywhere.
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' blob: data:; "
                "media-src 'self' blob:; font-src 'self' data:; "
                "script-src %s 'wasm-unsafe-eval'; "
                "worker-src 'self' blob: data:; style-src 'self' "
                "'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'" % script)
            super().end_headers()

        def log_message(self, fmt, *args):
            pass

        # --------------------------------------------------------------- GET
        def do_GET(self):
            url = urlparse(self.path)
            parts = [p for p in url.path.strip("/").split("/") if p]
            query = parse_qs(url.query)
            refresh = query.get("refresh", ["0"])[0] in ("1", "true")

            if not parts or parts[0] != "api":
                if not parts or parts == ["index.html"]:
                    return self._serve_index()
                return super().do_GET()

            if not self._allow_api("GET", parts, {}):
                return

            if routing.dispatch(app, self, "GET", url, query, {}):
                return

            try:
                # /api/health
                if parts[1:] == ["health"]:
                    return self._json(app.health())
                # /api/version[?refresh=1]
                if parts[1:] == ["version"]:
                    # The full answer, and a forced GitHub check, only for this
                    # app's own page: any website can load this URL as an image.
                    keyed = self._studio_key_ok()
                    return self._json(app.version(refresh and keyed, full=keyed))
                # /api/setup
                if parts[1:] == ["setup"]:
                    return self._json(app.setup_state())
                # /api/claude-check
                if parts[1:] == ["claude-check"]:
                    return self._json(app.check_claude())
                # /api/courses
                if parts[1:] == ["courses"]:
                    return self._json(app.courses(refresh))
                # /api/terms
                if parts[1:] == ["terms"]:
                    return self._json(app.term_summary(refresh))
                # /api/storage   -- the designer's Canvas file room
                if parts[1:] == ["storage"]:
                    return self._json(app.storage())
                # /api/jobs/<id>
                if len(parts) == 3 and parts[1] == "jobs":
                    job = app.jobs.get(parts[2])
                    return self._json(job or {"error": "no such job"}, 200 if job else 404)
                return self._json({"error": "unknown endpoint"}, 404)
            except confirm.ConfirmRequired as exc:
                return self._json(exc.payload(), 409)
            except confirm.ConfirmStale as exc:
                return self._json({"error": str(exc), "confirm_stale": True}, 409)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            except CanvasError as exc:
                return self._json({"error": str(exc), "status": exc.status}, 502)
            except Exception as exc:  # noqa: BLE001
                log_server_error(exc, getattr(app.cfg, "data_dir", None))
                return self._json({"error": _public_error(exc)}, 500)

        # -------------------------------------------------------------- POST
        def do_POST(self):
            url = urlparse(self.path)
            parts = [p for p in url.path.strip("/").split("/") if p]
            body = self._body()

            if len(parts) < 2 or parts[0] != "api":
                return self._json({"error": "unknown endpoint"}, 404)

            if not self._allow_api("POST", parts, body):
                return

            is_permission = parts[1:] == ["assistant", "permission"]
            if not (is_permission and self._hook_secret_ok(body)):
                if not self._same_origin():
                    return self._json(
                        {"error": "CourseForge Design was restarted, so this page is "
                                  "out of date. Reload this browser page, then try again."},
                        403)

            if routing.dispatch(app, self, "POST", url, {}, body):
                return

            try:
                if parts[1:] == ["settings"]:
                    return self._json(app.set_settings(body))
                # /api/version/update   -- the Update button in the banner
                if parts[1:] == ["version", "update"]:
                    out = app.start_update()
                    return self._json(out, 200 if out.get("ok") else 409)
                # /api/version/seen  {dismissed}   -- "what changed" was read
                if parts[1:] == ["version", "seen"]:
                    return self._json(app.version_seen(body))
                # /api/jobs/<id>/stop   -- Stop on the progress chip
                if len(parts) == 4 and parts[1] == "jobs" and parts[3] == "stop":
                    out = app.jobs.stop(parts[2])
                    return self._json(out, 200 if out.get("ok") else 409)

                # /api/setup/token  {token, base_url, force}
                # Write-only: the token never comes back out of this server.
                if parts[1:] == ["setup", "token"]:
                    return self._json(app.save_token(
                        body.get("token") or "",
                        body.get("base_url"),
                        bool(body.get("force"))))

                return self._json({"error": "unknown endpoint"}, 404)
            except confirm.ConfirmRequired as exc:
                # Nothing was sent. The page shows the summary and posts the
                # token back to go through with it.
                return self._json(exc.payload(), 409)
            except confirm.ConfirmStale as exc:
                return self._json({"error": str(exc), "confirm_stale": True}, 409)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            except PermissionError as exc:
                return self._json({"error": str(exc)}, 403)
            except Exception as exc:  # noqa: BLE001
                log_server_error(exc, getattr(app.cfg, "data_dir", None))
                return self._json({"error": _public_error(exc)}, 500)

    return Handler


def _within(seconds: float, fn):
    """Run fn on a daemon thread and stop waiting. A Canvas call whose address
    lookup never returns must not pin the course list."""
    box: dict = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise TimeoutError("Canvas did not answer within %d seconds." % int(seconds))
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _public_error(exc: BaseException) -> str:
    """The one line the page can show. The type name alone hid a Canvas failure."""
    line = str(exc).splitlines()[0].strip()
    name = type(exc).__name__
    if not line or line == name:
        return name
    return line[:300]


class ThreadedServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def build_server(cfg: Config) -> tuple[ThreadedServer, App]:
    """Create the server without starting it, so a GUI can own its lifecycle."""
    app = App(cfg)
    return ThreadedServer(("127.0.0.1", cfg.port), make_handler(app)), app


def serve(cfg: Config) -> None:
    server, _app = build_server(cfg)

    # Ctrl+C or a kill would otherwise leave `claude` subprocesses running in
    # the background, still spending. Reap them on the way out.
    def reap() -> None:
        if getattr(_app, "state_sync", None):
            _app.state_sync.close()
        if getattr(_app, "audit_sync", None):
            _app.audit_sync.close()
        if getattr(_app, "humanize_refresh", None):
            _app.humanize_refresh.close()
        killed = llm.shutdown_all()
        if killed:
            print(f"  cancelled {killed} in-flight Claude call(s)", flush=True)

    atexit.register(reap)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_a: (reap(), sys.exit(0)))
        except (ValueError, OSError, AttributeError):
            pass    # not the main thread, or the platform lacks this signal

    print(f"CourseForge Design  ->  http://127.0.0.1:{cfg.port}")
    print(f"  Canvas : {cfg.base_url}")
    print(f"  Data   : {cfg.data}")
    print(f"  Model  : {cfg.model}   "
          f"canvas_writes={'ON' if cfg.allow_canvas_writes else 'off'}")
    print("Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
