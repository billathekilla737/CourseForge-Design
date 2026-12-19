"""Is there a newer CourseForge Design, and can this copy fetch it itself.

The tool is installed by cloning a repository, which is fine for the person who
wrote it and a wall for everybody else. An instructor who was handed a folder
has no git, no GitHub account, and no reason to acquire either; told that an
update exists, they cannot get it. So the window has to be able to say "there
is a new version" and then go and get it, with one press and no terminal.

What that has to survive:

  * **Two kinds of install.** A git checkout is updated by git -- fetch, then a
    fast-forward -- so HEAD moves with the files. Laying the zip over a checkout
    left HEAD behind, which made every file read as an uncommitted change and
    every later update refuse until somebody ran git checkout. An unzipped
    folder knows nothing, so the updater stamps it on the way past and reads
    that stamp next time.
  * **A folder somebody is working in.** Overwriting a checkout with
    uncommitted changes destroys work that exists nowhere else, so that case is
    refused with a sentence rather than handled cleverly. "Changed" means the
    content differs from HEAD, not that git status lists it: a file rewritten
    with LF endings over a CRLF checkout is listed but holds nothing to lose.
  * **Being offline, or blocked.** A check that fails must leave the window
    looking exactly as it did, because the point of the app is not updating it.
    Every failure here is reported into the status object and never raised at
    whoever happened to open the laptop.
  * **Not eating the user's own things.** The archive holds tracked files only,
    so `config.json`, `data/` and the token are not in it and cannot be
    clobbered by copying it over the top.

What it deliberately does not do: delete anything, or touch a checkout with
uncommitted work in it. The launcher installs a newer version by itself at
startup, before its server is running, and restarts into it (auto_update in
config.json turns that off and leaves only the Update button). Nothing here
does that on its own initiative: check() only looks, and apply() only runs
when the launcher, or the Update button in the page, calls it. Files that
disappear upstream are left behind rather than removed -- a stale module costs
a few kilobytes, and a delete that goes wrong costs the install.

**Being behind must be impossible to miss.** A laptop at a demo turned out to
be far behind, and nothing on screen had said so: every reason the launch-time
update could be skipped (a slow network, a refused connection, a folder with
changed files, an old server still running) was reported, if at all, as one
grey line in the small launcher window nobody looks at once the browser is
open. So every outcome now carries a `reason` code, explain() turns that code
into one plain sentence and what to do about it, and Monitor keeps the answer
on the server, re-asks GitHub while the app stays open, and hands the page a
snapshot it shows as a banner on every screen. A failed check is still never
raised at anybody: it is a reason, like any other.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__

API = "https://api.github.com"
# The only repository this copy will fetch. A config.json that names anything
# else is refused, not followed: the updater overwrites the install.
ALLOWED_REPO = "billathekilla737/CourseForge-Design"
# Earlier names of this repository, followed to ALLOWED_REPO. Design has had
# only the one name so far.
LEGACY_REPOS: set[str] = set()
# CourseForge Studio, which Design was copied from. A config.json carried over
# from a Studio install names it, and following it would lay the grading app
# over this one. Refused by name, so the message says what happened.
STUDIO_REPOS = {"billathekilla737/courseforge-studio-app",
                "billathekilla737/courseforge-studio"}
# Written into the install directory whenever an update is applied, so a folder
# that was never a git checkout still knows which revision it is running.
STAMP = "installed.json"
# What /api/version and /api/health call this app, so a launcher can tell a
# running copy of it from some other program that happens to hold the port.
APP_NAME = "CourseForge Design"
# Generic on purpose: no person, machine or course is named in any request.
UA = "CourseForge-Design-Updater"
# Per request. The check makes at most two (the branch head, then the compare
# for "how far behind"), and the launcher waits AUTO_UPDATE_CHECK_S for both.
TIMEOUT = 8
# How many change titles "what changed" lists before "and N more".
CHANGES_SHOWN = 10
# Anything bigger than this is not our repository and will not be unpacked.
MAX_ZIP_BYTES = 120 * 1024 * 1024
# Files that must exist in a downloaded archive before it is allowed to
# overwrite a working install.
MUST_CONTAIN = ("courseforge/__init__.py", "courseforge/server.py",
                "courseforge/launcher.py",
                # Studio has every file above too. This one is Design's alone.
                "CourseForge Design.vbs")


@dataclass
class Status:
    """Everything the window needs to draw, including the bad cases."""

    checked: bool = False
    available: bool = False
    current: str = ""            # short revision of this copy, if it knows one
    latest: str = ""             # short revision upstream
    latest_sha: str = ""         # full upstream SHA, used to pin the zipball
    version: str = __version__
    notes: list = field(default_factory=list)     # recent commit subjects
    error: str = ""
    can_apply: bool = True
    why_not: str = ""
    source: str = ""
    # What happened, as one code explain() can put into words. See REASONS.
    reason: str = ""
    detail: str = ""             # technical line, for a screenshot to IT
    current_full: str = ""       # full revision of this copy, when known
    latest_date: str = ""        # when the upstream head was committed
    behind: int | None = None    # commits upstream that this copy lacks
    more: int = 0                # changes beyond the ones listed in notes
    checked_at: str = ""         # when this answer was produced (UTC ISO)
    retry_after: str = ""        # rate limit: when GitHub will answer again
    notes_partial: bool = False  # notes are the oldest of more than GitHub lists

    def headline(self) -> str:
        if self.error:
            return "Could not check for updates"
        if not self.checked:
            return "Checking for updates…"
        return "Update available" if self.available else "Up to date"


# ------------------------------------------------------------- this install
def install_dir() -> Path:
    """The folder the running code lives in (the repository root)."""
    return Path(__file__).resolve().parent.parent


def is_git_checkout(root: Path | None = None) -> bool:
    return (Path(root or install_dir()) / ".git").exists()


def _run_git(root: Path, *args, timeout: int = 15) -> tuple:
    """(returncode, stdout, stderr). -1 when git could not be run at all.

    Never prompts: a credential dialog on a public fetch would hang the update
    thread with nobody watching it.
    """
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                             text=True, timeout=timeout, encoding="utf-8",
                             errors="replace", env=env,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", str(exc)
    return out.returncode, out.stdout, out.stderr


def _git(root: Path, *args) -> str:
    """Raw stdout, deliberately not stripped.

    `git status --porcelain` puts the status in the first two columns and the
    path from the third, so a leading space is data. Stripping the whole output
    shifts the first line by one and hands back a path with its first letter
    missing -- which then reads as a file that does not exist.
    """
    code, out, _err = _run_git(root, *args)
    return out if code == 0 else ""


def dirty_files(root: Path | None = None) -> list:
    """Tracked files whose content differs from HEAD. Empty for a non-checkout.

    `git diff HEAD` rather than `git status`. Status trusts the size it cached
    at checkout, so under core.autocrlf a file rewritten with LF endings is
    listed as modified even though its content is identical; the old zip
    overlay produced exactly that on every file and then refused to update
    again. Diff hashes the file and drops what turns out to be unchanged.
    Staged and unstaged edits both count.
    """
    root = Path(root or install_dir())
    if not is_git_checkout(root):
        return []
    out = _git(root, "diff", "--name-only", "-z", "--no-renames", "HEAD")
    return [p for p in out.split("\0") if p]


def head_sha(root: Path) -> str:
    return _git(root, "rev-parse", "HEAD").strip()


def current_revision(root: Path | None = None) -> str:
    """What this copy is running: git first, then the updater's own stamp."""
    root = Path(root or install_dir())
    if is_git_checkout(root):
        sha = head_sha(root)
        if sha:
            return sha[:7]
    stamp = read_stamp(root)
    return str(stamp.get("revision") or "")[:7]


def identify(root: Path | None = None) -> dict:
    """Which revision this folder holds, and why git could not say, if it could not.

    {"short", "full", "date", "git_issue", "git_detail"}. git_issue is
    "git_missing" when a .git folder is there but git will not run at all (not
    installed, or blocked by policy), "git_unreadable" when git runs and refuses
    the folder -- on a managed laptop most often "detected dubious ownership",
    because the folder was created by another account or synced in by OneDrive.
    Either way the stamp, if any, is the answer. Never raises.
    """
    root = Path(root or install_dir())
    out = {"short": "", "full": "", "date": "", "git_issue": "", "git_detail": ""}
    try:
        if is_git_checkout(root):
            code, sha, err = _run_git(root, "rev-parse", "HEAD")
            sha = sha.strip() if code == 0 else ""
            if sha:
                out.update(short=sha[:7], full=sha)
                _c, when, _e = _run_git(root, "log", "-1", "--format=%cI", "HEAD")
                out["date"] = when.strip() if _c == 0 else ""
                return out
            out["git_issue"] = "git_missing" if code == -1 else "git_unreadable"
            out["git_detail"] = _last_line(err)
        stamp = read_stamp(root)
        rev = str(stamp.get("revision") or "")
        out.update(short=rev[:7], full=rev, date=str(stamp.get("revision_date") or ""))
    except Exception as exc:  # noqa: BLE001
        out["git_detail"] = out["git_detail"] or f"{type(exc).__name__}: {exc}"
    return out


def read_stamp(root: Path | None = None) -> dict:
    path = Path(root or install_dir()) / STAMP
    try:
        body = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def write_stamp(root: Path, revision: str, version: str = __version__,
                revision_date: str = "") -> None:
    path = Path(root) / STAMP
    body = {"revision": revision, "version": version,
            "revision_date": revision_date,
            "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "note": "Written by the in-app updater. Safe to delete; the app will "
                    "then not know which revision it is running."}
    path.write_text(json.dumps(body, indent=1), encoding="utf-8")


# ----------------------------------------------------------------- the check
def _repo(cfg) -> str:
    """The public app repo, or a ValueError if config.json tried to retarget it."""
    got = (getattr(cfg, "update_repo", "") or ALLOWED_REPO).strip("/")
    got = got[:-4] if got.lower().endswith(".git") else got
    if got.lower() in LEGACY_REPOS or got.lower() == ALLOWED_REPO.lower():
        return ALLOWED_REPO
    if got.lower() in STUDIO_REPOS:
        raise ValueError(
            f"This copy names {got}, which is CourseForge Studio. Design only "
            f"updates from {ALLOWED_REPO}: remove update_repo from config.json.")
    raise ValueError(
        f"Updates are pinned to {ALLOWED_REPO}. This copy names {got}, "
        "which will not be fetched.")


def _branch(cfg) -> str:
    return getattr(cfg, "update_branch", "") or "main"


def _token(cfg) -> str:
    """Never read from config.json. The public source needs none."""
    return os.environ.get("GITHUB_TOKEN") or ""


def _get(url: str, token: str = "", accept: str = "application/vnd.github+json"):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    req.add_header("Accept", accept)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def check(cfg, root: Path | None = None) -> Status:
    """Ask GitHub what the branch head is. Never raises.

    Every way this can end is a `reason` on the status, so the page can say
    which one it was instead of "could not check".
    """
    try:
        return _check(cfg, Path(root or install_dir()))
    except Exception as exc:  # noqa: BLE001 -- a bug here must not reach a person
        return Status(error="The update check itself failed.", reason="check_failed",
                      detail=f"{type(exc).__name__}: {exc}"[:300],
                      checked_at=_now_iso())


def _check(cfg, root: Path) -> Status:
    me = identify(root)
    status = Status(current=me["short"], current_full=me["full"],
                    checked_at=_now_iso())
    git_note = (f"git: {me['git_detail']}" if me["git_issue"] else "")
    try:
        repo, branch = _repo(cfg), _branch(cfg)
    except ValueError as exc:
        status.error, status.reason = str(exc), "wrong_repo"
        _guard_local_edits(status, root)
        return status
    status.source = f"{repo}@{branch}"

    # Before the network, not after it. Asked the other way round, a check that
    # fails to reach GitHub returns a status that still says "safe to apply",
    # and the one guard protecting uncommitted work is the one that did not run.
    _guard_local_edits(status, root)

    try:
        with _get(f"{API}/repos/{repo}/commits/{branch}", _token(cfg)) as resp:
            head = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429) and _rate_limited(exc):
            # Unsigned checks are limited per network address, and a campus
            # can share one. Nothing is wrong; the next check asks again.
            status.error = ("GitHub's limit on update checks from this network "
                            "was reached. The next launch will check again.")
            status.reason = "rate_limited"
            status.retry_after = _reset_time(exc)
        elif exc.code == 407:
            status.error = "GitHub said 407: the network wants a proxy sign-in."
            status.reason = "proxy"
        elif exc.code == 403:
            # Not GitHub's limit, and the public repository is never 403: a
            # web filter or proxy answered in GitHub's place.
            status.error = (f"GitHub said 403. The repository {repo} is private "
                            f"or something on the network refused the request.")
            status.reason = "blocked"
        elif exc.code in (401, 404):
            status.error = (f"GitHub said {exc.code}. The repository {repo} is "
                            f"private or does not exist, so this copy cannot "
                            f"see updates.")
            status.reason = "not_found"
        else:
            status.error = f"GitHub said {exc.code}."
            status.reason = "github_error"
        status.detail = _join(f"HTTP {exc.code} {getattr(exc, 'reason', '')}".strip(),
                              git_note)
        return status
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        status.error = f"Could not reach GitHub: {exc}"
        status.reason = _network_reason(exc)
        status.detail = _join(f"{type(exc).__name__}: {exc}", git_note)
        return status
    except ValueError:
        status.error = "GitHub sent something this could not read."
        status.reason, status.detail = "bad_answer", git_note
        return status
    if not isinstance(head, dict):
        status.error = "GitHub sent something this could not read."
        status.reason, status.detail = "bad_answer", git_note
        return status

    status.checked = True
    status.latest_sha = str(head.get("sha") or "")
    status.latest = status.latest_sha[:7]
    status.latest_date = _commit_date(head)
    if not status.latest_sha:
        status.error = "GitHub did not name a version."
        status.reason = "bad_answer"
        return status
    if not status.current:
        # No git answer and no stamp. That used to be reported as "up to date",
        # so a new computer never showed the Update button. Offer the fetch.
        # After it runs, the stamp matches and the offer goes away.
        status.available = True
        status.reason = me["git_issue"] or "unknown_revision"
        status.detail = git_note
        if status.can_apply:
            status.why_not = (
                "This copy does not record which version it is, so it cannot tell "
                "whether it is behind. Update will fetch the current public version."
            )
    else:
        status.available = status.latest != status.current
        if status.available and _uses_git(root) and _contains(root, status.latest_sha):
            # A checkout that already has the upstream head -- typically the
            # machine it is written on, with commits not pushed yet. Behind
            # is news; ahead is not.
            status.available = False
            status.reason = "ahead"
        elif not status.available:
            status.reason = "current"
        elif status.can_apply:
            status.reason = "behind"
        else:
            status.reason = "git_unchecked" if me["git_issue"] else "local_changes"
        status.detail = _join(status.detail, git_note)

    if status.available and status.current:
        got = _compare(repo, status.current_full or status.current,
                       status.latest_sha, _token(cfg))
        status.notes = got.get("notes", [])
        status.more = int(got.get("more") or 0)
        status.behind = got.get("behind")
        status.notes_partial = bool(got.get("partial"))
        # The head commit's own date, not the compare's: past 250 commits the
        # compare holds only the oldest ones, and its last date is not the newest.
        status.latest_date = status.latest_date or got.get("newest_date") or ""
    return status


def _join(*parts) -> str:
    return " · ".join(p for p in parts if p)


def _commit_date(commit: dict) -> str:
    inner = commit.get("commit") if isinstance(commit, dict) else None
    inner = inner if isinstance(inner, dict) else {}
    who = inner.get("committer") or inner.get("author") or {}
    return str(who.get("date") or "") if isinstance(who, dict) else ""


def _network_reason(exc: BaseException) -> str:
    """Which kind of "could not reach GitHub" this was.

    urllib wraps the interesting error in URLError.reason, so look through it.
    A certificate that does not verify is, on a college network, almost always
    a firewall that opens secure connections to inspect them; a connection that
    is reset or refused is a block; a name that does not resolve is offline or
    a DNS filter. They need different sentences, because they need different
    people to fix them.
    """
    inner = getattr(exc, "reason", None)
    inner = inner if isinstance(inner, BaseException) else exc
    text = f"{exc} {inner}".lower()
    if isinstance(inner, (ssl.SSLError, ssl.CertificateError)) or "certificate" in text:
        return "tls"
    if isinstance(inner, (TimeoutError, socket.timeout)) or "timed out" in text:
        return "timeout"
    if isinstance(inner, (ConnectionResetError, ConnectionAbortedError)) \
            or "forcibly closed" in text or "reset by peer" in text:
        return "blocked"
    if "407" in text or "proxy" in text:
        return "proxy"
    return "offline"


def _reset_time(exc) -> str:
    headers = getattr(exc, "headers", None) or {}
    try:
        stamp = int(str(headers.get("x-ratelimit-reset", "")).strip())
    except (TypeError, ValueError):
        return ""
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")


def _rate_limited(exc: urllib.error.HTTPError) -> bool:
    headers = getattr(exc, "headers", None) or {}
    return str(headers.get("x-ratelimit-remaining", "")).strip() == "0" \
        or exc.code == 429


GIT_UNCHECKED = (
    "This folder is a git checkout, but git could not read it, so whether it "
    "holds uncommitted work could not be checked. Nothing is overwritten until "
    "git can read the folder again.")


def _guard_local_edits(status: Status, root: Path) -> bool:
    """Refuse to overwrite a checkout somebody is working in. True if safe.

    A checkout git cannot read is refused too: `git diff` failing returns no
    files, and "no files" would otherwise read as "nothing to lose" and let the
    zip be laid over work nobody could check.
    """
    if is_git_checkout(root) and not head_sha(root):
        status.can_apply = False
        status.why_not = GIT_UNCHECKED
        return False
    bad = dirty_files(root)
    if not bad:
        return True
    shown = ", ".join(bad[:3]) + (f" and {len(bad) - 3} more" if len(bad) > 3 else "")
    status.can_apply = False
    status.why_not = (
        f"This folder is a git checkout with {len(bad)} uncommitted change(s) "
        f"({shown}). Updating would overwrite work that exists nowhere else, so "
        f"it is left alone. Commit or stash, then update again.")
    return False


def _uses_git(root: Path) -> bool:
    """A checkout git can actually read. A folder with .git copied onto a
    machine without git falls back to the zip path and its stamp."""
    return is_git_checkout(root) and bool(head_sha(root))


def _contains(root: Path, sha: str) -> bool:
    """Is `sha` HEAD or behind it. False when the commit is not here at all."""
    if not sha:
        return False
    code, _out, _err = _run_git(root, "merge-base", "--is-ancestor", sha, "HEAD")
    return code == 0


def _fetch_url(repo: str) -> str:
    """Fetched from the pinned repository by URL, never from `origin`, which
    is whatever the person cloned from or later pointed it at."""
    return f"https://github.com/{repo}.git"


def _notes(repo: str, base: str, head: str, token: str) -> list:
    """What changed between the two revisions, as commit subjects."""
    return _compare(repo, base, head, token).get("notes", [])


_EMAIL = re.compile(r"<?[\w.+-]+@[\w-]+(?:\.[\w-]+)+>?")
_TRAILER = re.compile(r"^[A-Za-z][\w-]*(?:-[\w-]+)*:\s")
_SHA_ISH = re.compile(r"^[0-9a-f]{4,40}$", re.I)


def clean_subject(message) -> str:
    """The title line of a commit message, safe to put on screen.

    Only the first line that is not a trailer. "Co-Authored-By: Name <mail>"
    and its kin are dropped, and any email address that survives anywhere is
    removed: the page is shown during visits, and an address is nobody's news.
    """
    for line in str(message or "").splitlines():
        line = line.strip()
        if not line or (_TRAILER.match(line) and "@" in line):
            continue
        line = re.sub(r"\s{2,}", " ", _EMAIL.sub("", line))
        line = re.sub(r"\s+([,;.])", r"\1", line).strip(" ,;-")
        if not line:
            continue
        return line if len(line) <= 140 else line[:139] + "…"
    return ""


def _compare(repo: str, base: str, head: str, token: str) -> dict:
    """How far apart two revisions are, and the titles of what changed.

    {"behind": int|None, "notes": [newest first, at most CHANGES_SHOWN],
    "more": int, "newest_date": str}. {} when GitHub cannot say; that is never
    an error, the banner just says "a newer version" without the count.
    Only revision ids go into the URL, and only ones that look like revision ids.
    """
    if not (base and head and _SHA_ISH.match(base) and _SHA_ISH.match(head)):
        return {}
    try:
        with _get(f"{API}/repos/{repo}/compare/{base}...{head}", token) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if not isinstance(body, dict):
            return {}
        commits = [c for c in (body.get("commits") or []) if isinstance(c, dict)]
        try:
            behind = int(body.get("ahead_by"))
        except (TypeError, ValueError):
            behind = len(commits) or None
        # GitHub lists at most 250 commits, the oldest ones. Past that the
        # titles here are not the newest and the last date is not the newest
        # date: say so (partial) instead of presenting them as the latest.
        partial = bool(behind and behind > len(commits))
        titles = [t for t in (clean_subject((c.get("commit") or {}).get("message"))
                              for c in reversed(commits)) if t]
        total = max(behind or 0, len(titles))
        shown = titles[:CHANGES_SHOWN]
        return {"behind": behind, "notes": shown, "more": max(0, total - len(shown)),
                "partial": partial,
                "newest_date": "" if partial or not commits else _commit_date(commits[-1])}
    except Exception:  # noqa: BLE001 -- the count is a nicety, never a failure
        return {}


# ----------------------------------------------------------------- applying
# One install at a time in this process. The launcher's Update now and the
# page's Update can both be pressed; two at once collide on git's index.lock
# or on each other's .new files.
APPLY_LOCK = threading.Lock()


def applying() -> bool:
    """True while an install is under way in this process."""
    return APPLY_LOCK.locked()


def wait_for_apply(timeout: float) -> bool:
    """Wait for a running install to finish. True if none is running now."""
    if APPLY_LOCK.acquire(timeout=max(0.0, timeout)):
        APPLY_LOCK.release()
        return True
    return False


def apply(cfg, status: Status, root: Path | None = None,
          log=lambda *_a, **_k: None) -> dict:
    """Download the branch archive and lay it over this install.

    Returns {"ok": bool, "message": str, "restart": bool}. The caller decides
    what to do about restarting; nothing here kills the running app.
    """
    if not APPLY_LOCK.acquire(blocking=False):
        return {"ok": False, "restart": False,
                "message": "An update is already being installed. Wait for it to finish."}
    try:
        return _apply_locked(cfg, status, root, log)
    finally:
        APPLY_LOCK.release()


def _apply_locked(cfg, status: Status, root, log) -> dict:
    root = Path(root or install_dir())
    # Checked here too, against the disk, rather than trusting the flag on a
    # status object the caller handed in. A destructive step does not get to
    # rely on somebody else having asked the question earlier.
    fresh = Status()
    if not status.can_apply or not _guard_local_edits(fresh, root):
        return {"ok": False, "restart": False,
                "message": status.why_not or fresh.why_not}

    try:
        repo = _repo(cfg)
    except ValueError as exc:
        return {"ok": False, "restart": False, "message": str(exc)}
    sha = status.latest_sha or status.latest
    if not sha:
        return {"ok": False, "restart": False,
                "message": "No revision to fetch."}
    if _uses_git(root):
        return _apply_git(root, repo, _branch(cfg), sha, log)
    url = f"{API}/repos/{repo}/zipball/{sha}"
    with tempfile.TemporaryDirectory(prefix="cfstudio-update-") as tmp:
        tmpdir = Path(tmp)
        archive = tmpdir / "update.zip"
        log("downloading the new version…")
        try:
            with _get(url, _token(cfg), accept="application/vnd.github+json") as resp:
                size = 0
                with open(archive, "wb") as fh:
                    while True:
                        chunk = resp.read(64 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_ZIP_BYTES:
                            return {"ok": False, "restart": False,
                                    "message": "The download was far larger than "
                                               "this app; it was stopped."}
                        fh.write(chunk)
        except (urllib.error.URLError, urllib.error.HTTPError, OSError,
                TimeoutError) as exc:
            return {"ok": False, "message": f"Download failed: {exc}",
                    "restart": False}

        log("checking what was downloaded…")
        try:
            with zipfile.ZipFile(archive) as zf:
                names = zf.namelist()
                # GitHub wraps everything in one top-level folder.
                tops = {n.split("/")[0] for n in names if "/" in n}
                if len(tops) != 1:
                    return {"ok": False, "restart": False,
                            "message": "The archive was not shaped like this app."}
                top = tops.pop()
                if any(_unsafe(n, top) for n in names):
                    return {"ok": False, "restart": False,
                            "message": "The archive tried to write outside the "
                                       "install folder; nothing was changed."}
                have = {n[len(top) + 1:] for n in names}
                missing = [m for m in MUST_CONTAIN if m not in have]
                if missing:
                    return {"ok": False, "restart": False,
                            "message": f"The archive is missing {missing[0]}, so "
                                       f"it is not CourseForge Design. Nothing "
                                       f"was changed."}
                zf.extractall(tmpdir)
        except (zipfile.BadZipFile, OSError) as exc:
            return {"ok": False, "message": f"The download was not readable: {exc}",
                    "restart": False}

        staged = tmpdir / top
        log("putting the new files in place…")
        try:
            count = _copy_over(staged, root, log)
        except OSError as exc:
            return {"ok": False, "restart": False,
                    "message": f"Could not write the new files: {exc}. The app "
                               f"may be half-updated; re-run the update."}

    write_stamp(root, status.latest or "", revision_date=status.latest_date or "")
    return {"ok": True, "restart": True,
            "message": f"Updated to {status.latest or 'the latest version'}. "
                       f"{count} file(s) written. Restart to run it."}


def _apply_git(root: Path, repo: str, branch: str, sha: str, log) -> dict:
    """Fetch the pinned repository and fast-forward this checkout to `sha`.

    Fast-forward only: a checkout with its own commits is somebody's work, and
    merging into it or resetting it is a decision for them, not for a button.
    The caller has already confirmed nothing differs from HEAD.
    """
    def fail(message: str) -> dict:
        return {"ok": False, "restart": False, "message": message}

    log("fetching the new version with git…")
    code, _out, err = _run_git(root, "fetch", "--no-tags", _fetch_url(repo), branch,
                               timeout=300)
    if code != 0:
        return fail(f"git could not fetch the update: {_last_line(err)}")

    # The revision the check reported, so the window installs what it showed.
    # If the branch was rewound since and that commit is gone, take the head.
    code, full, _err = _run_git(root, "rev-parse", "--verify", "--quiet",
                                f"{sha}^{{commit}}")
    target = full.strip() if code == 0 and full.strip() else "FETCH_HEAD"

    # Files that only differ from HEAD in their cached size -- LF rewritten over
    # a CRLF checkout -- make the merge refuse as if they were edits. Re-adding
    # them records fresh stat data; their content already equals HEAD, so
    # nothing is staged.
    _run_git(root, "add", "-u")

    log("moving this checkout forward…")
    before = head_sha(root)
    code, out, err = _run_git(root, "merge", "--ff-only", "--no-edit", target,
                              timeout=120)
    if code != 0:
        text = f"{out}\n{err}"
        if "untracked working tree files would be overwritten" in text:
            names = [l.strip() for l in text.splitlines()
                     if l.startswith(("\t", "    ")) and l.strip()]
            shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more"
                                            if len(names) > 3 else "")
            return fail(f"Files that git does not track are in the way of the "
                        f"update ({shown}). Move them out of the folder, then "
                        f"update again. Nothing was changed.")
        if "fast-forward" in text.lower() or "diverg" in text.lower():
            return fail("This checkout has commits of its own that are not on "
                        "GitHub, so it cannot simply move forward. Nothing was "
                        "changed; use git pull and settle it there.")
        return fail(f"git could not apply the update: {_last_line(err or out)}")

    after = head_sha(root)
    if after == before:
        return {"ok": True, "restart": False,
                "message": f"Already at {after[:7]}; nothing to update."}
    return {"ok": True, "restart": True,
            "message": f"Updated to {after[:7]} with git. Restart to run it."}


def _last_line(text: str) -> str:
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1] if lines else "no reason given"


def _unsafe(name: str, top: str) -> bool:
    """A zip entry that would escape the install folder."""
    if name.startswith("/") or ".." in Path(name).parts:
        return True
    return not (name == top or name.startswith(top + "/"))


# The updater never touches these, whatever an archive happens to contain.
KEEP = {"config.json", "config.local.json", "secrets.json", STAMP,
        "canvas.token", "canvas.token.enc", "canvas.token.txt"}
KEEP_DIRS = {".git", "data", "__pycache__", ".venv", "venv"}


def _copy_over(src: Path, dst: Path, log) -> int:
    """Copy the staged tree over the install, leaving the user's own files."""
    written = 0
    for path in sorted(src.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(src)
        if set(rel.parts) & KEEP_DIRS or rel.name in KEEP:
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the target and moved into place, so a file is never
        # left half-written if this stops midway.
        tmp = target.with_suffix(target.suffix + ".new")
        shutil.copy2(path, tmp)
        os.replace(tmp, target)
        written += 1
        if written % 40 == 0:
            log(f"{written} files…")
    return written


# ------------------------------------------------------------------- words
# One plain sentence per cause, and what to do about it. The title says what is
# true; `todo` says who can fix it. The technical line goes in `detail`, which
# the page shows smaller, for a screenshot to IT or to whoever maintains this.
IT = "show this message to IT"
REASONS = {
    "offline": (
        "This copy could not reach GitHub, so it does not know whether it is current.",
        "Check that this computer is online. If websites open but this stays, the "
        f"college network may be blocking GitHub: {IT}."),
    "timeout": (
        "GitHub did not answer in time, so this copy does not know whether it is current.",
        "Press Check again. If it keeps happening, the college network may be slowing "
        f"or blocking GitHub: {IT}."),
    "tls": (
        "The network intercepted the secure connection to GitHub, so this copy cannot "
        "check for updates.",
        f"{IT[0].upper() + IT[1:]}: api.github.com and github.com need to be exempt "
        "from connection inspection, or Python must trust the network's certificate."),
    "proxy": (
        "The network wants a proxy sign-in before this copy may reach GitHub, so it "
        "cannot check for updates.",
        f"{IT[0].upper() + IT[1:]}: api.github.com and github.com need to be reachable "
        "without a proxy sign-in."),
    "blocked": (
        "Something on the network refused the connection to GitHub, so this copy cannot "
        "check for updates.",
        f"{IT[0].upper() + IT[1:]}: CourseForge Design needs api.github.com and github.com."),
    "rate_limited": (
        "GitHub's limit on update checks from this network has been reached for now "
        "(everyone at the college shares one address).",
        "Nothing needs doing: it asks again on its own."),
    "not_found": (
        "GitHub says the CourseForge Design repository is not there, so this copy "
        "cannot see updates.",
        "Tell whoever maintains CourseForge Design."),
    "github_error": (
        "GitHub had a problem answering, so this copy does not know whether it is current.",
        "It asks again on its own; press Check again to try now."),
    "bad_answer": (
        "Something other than GitHub answered (often a network sign-in page or a web "
        "filter), so this copy does not know whether it is current.",
        "Open any website in the browser to see whether the network wants a sign-in. "
        f"If it does not, {IT}."),
    "wrong_repo": (
        "This copy's config.json points updates at a different repository, which is "
        "refused, so it cannot update.",
        "Remove update_repo from config.json, then close CourseForge Design and open it again."),
    "check_failed": (
        "The update check itself went wrong, so this copy does not know whether it is current.",
        "Press Check again. If it keeps happening, tell whoever maintains CourseForge Design."),
    "launch_timeout": (
        "GitHub took too long to answer when CourseForge Design opened, so it started "
        "without updating and does not yet know whether it is current.",
        "It keeps asking while it is open. If this stays, the college network may be "
        f"slowing GitHub: {IT}."),
    "checks_off": (
        "Update checks are turned off on this computer, so this copy cannot tell "
        "whether it is current.",
        "Remove check_updates from config.json, then close CourseForge Design and open it again."),
    # Behind, but it does not know by how much: it cannot name its own version.
    "unknown_revision": (
        "This copy does not record which version it is, so it cannot tell whether it is behind.",
        "Press Update to fetch the current version; after that it will know."),
    # A checkout git cannot read is never overwritten: whether it holds
    # uncommitted work could not be checked. So these offer no Update.
    "git_unreadable": (
        "git refused to read this folder, so this copy cannot tell which version it is.",
        "It is not updated until git can read the folder, because uncommitted work in "
        f"it could not be checked: {IT} with the line below."),
    "git_missing": (
        "This folder was set up with git, but git will not run on this computer, so "
        "this copy cannot tell which version it is.",
        "It is not updated until git runs again, because uncommitted work in the folder "
        f"could not be checked: {IT} with the line below."),
}
# Why a copy that is behind was not brought up to date when it opened.
WHY_BEHIND = {
    "local_changes": (
        "It was not updated automatically because files in its folder have been "
        "changed, and updating would overwrite them."),
    "auto_off": "Automatic updates are turned off on this computer (auto_update in config.json).",
    "launch_timeout": (
        "GitHub took too long to answer when the app opened, so it started without updating."),
    "install_failed": (
        "The automatic update was tried when the app opened and did not install."),
    "git_unchecked": (
        "It was not updated because git could not read its folder, so whether the "
        "folder holds uncommitted work could not be checked."),
}
PROBLEM_STATES = set(REASONS) - {"unknown_revision", "git_unreadable", "git_missing"}


def _parse_when(iso: str):
    if not iso:
        return None
    try:
        when = datetime.fromisoformat(str(iso).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone()


def day_words(iso: str, now: datetime | None = None) -> str:
    """'today', 'yesterday', or 'Dec 3' (with the year when it is not this one)."""
    when = _parse_when(iso)
    if when is None:
        return ""
    now = (now or datetime.now(timezone.utc)).astimezone()
    days = (now.date() - when.date()).days
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    text = f"{when.strftime('%b')} {when.day}"
    return text if when.year == now.year else f"{text}, {when.year}"


def describe_behind(behind, newest_iso: str = "", now: datetime | None = None) -> str:
    """'12 updates behind, the newest from today'. '' when the count is unknown."""
    try:
        n = int(behind)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    text = f"{n} update{'s' if n != 1 else ''} behind"
    day = day_words(newest_iso, now)
    if day:
        text +=(", the newest from " if n > 1 else ", from ") + day
    return text


def version_label(version: str, revision_date: str = "", revision: str = "",
                  now: datetime | None = None) -> str:
    """'Version 2.0.0a1, updated Dec 15': something to read out to IT."""
    when = _parse_when(revision_date)
    if when is not None:
        now = (now or datetime.now(timezone.utc)).astimezone()
        day = f"{when.strftime('%b')} {when.day}"
        if when.year != now.year:
            day += f", {when.year}"
        return f"Version {version}, updated {day}"
    return f"Version {version}" + (f" ({revision})" if revision else "")


def explain(status: Status | None, *, auto_update: bool = True,
            check_updates: bool = True, launch: dict | None = None,
            now: datetime | None = None) -> dict:
    """What the page says about this copy: a state, a sentence, what to do.

    state is "current", "behind", "problem", "checking" or "off". Never raises,
    whatever the status holds.
    """
    out = {"state": "checking", "reason": "", "title": "", "why": "", "todo": "",
           "detail": "", "behind_text": "", "can_update": False}
    try:
        return _explain(status, auto_update, check_updates, launch or {}, now, out)
    except Exception as exc:  # noqa: BLE001
        out.update(state="problem", reason="check_failed",
                   title=REASONS["check_failed"][0], todo=REASONS["check_failed"][1],
                   detail=f"{type(exc).__name__}: {exc}"[:200])
        return out


def _explain(status, auto_update, check_updates, launch, now, out) -> dict:
    if not check_updates:
        out.update(state="off", reason="checks_off", title=REASONS["checks_off"][0],
                   todo=REASONS["checks_off"][1])
        return out
    if status is None:
        if launch.get("reason") == "launch_timeout":
            out.update(state="problem", reason="launch_timeout",
                       title=REASONS["launch_timeout"][0],
                       todo=REASONS["launch_timeout"][1],
                       detail=str(launch.get("detail") or ""))
        return out
    tech = _join(status.detail or ("" if status.reason in ("current", "ahead", "behind")
                                   else status.error),
                 f"this copy {status.current}" if status.current else "this copy: unknown revision",
                 f"newest {status.latest}" if status.latest else "")
    out["detail"] = tech
    reason = status.reason or ("behind" if status.available else
                               "offline" if status.error else "current")
    out["reason"] = reason
    if status.available:
        out["state"] = "behind"
        out["can_update"] = bool(status.can_apply)
        if reason in ("unknown_revision", "git_unreadable", "git_missing"):
            out["title"], out["todo"] = REASONS[reason]
            if not status.can_apply and reason == "unknown_revision":
                out["todo"] = WHY_BEHIND["local_changes"]
            if not status.can_apply:
                out["detail"] = _join(status.why_not, tech)
            return out
        words = describe_behind(status.behind, status.latest_date, now)
        out["behind_text"] = words
        out["title"] = (f"This copy of CourseForge Design is {words}." if words
                        else "A newer version of CourseForge Design is available.")
        why = ""
        if not status.can_apply:
            why = WHY_BEHIND["git_unchecked" if reason == "git_unchecked" else "local_changes"]
            out["detail"] = _join(status.why_not, tech)
        elif launch.get("reason") in ("install_failed", "launch_timeout"):
            why = WHY_BEHIND[launch["reason"]]
            out["detail"] = _join(str(launch.get("detail") or ""), tech)
        elif not auto_update:
            why = WHY_BEHIND["auto_off"]
        out["why"] = why
        out["todo"] = ("Press Update: it installs, restarts, and this page reloads by itself."
                       if status.can_apply else
                       f"{IT[0].upper() + IT[1:]} with the line below." if reason == "git_unchecked"
                       else
                       "Show this to whoever looks after CourseForge Design; the changed "
                       "files are named below. A folder synced by OneDrive can change "
                       "files on its own.")
        return out
    if reason in ("current", "ahead", "local_changes", "git_unchecked"):
        out["state"] = "current"
        out["title"] = ("This copy is ahead of GitHub: it has changes that are not "
                        "published yet." if reason == "ahead" else
                        "This copy is up to date.")
        return out
    title, todo = REASONS.get(reason, REASONS["check_failed"])
    if reason == "rate_limited" and status.retry_after:
        when = _parse_when(status.retry_after)
        if when is not None:
            todo = f"Nothing needs doing: it asks again on its own after {when.strftime('%I:%M %p').lstrip('0')}."
    out.update(state="problem", title=title, todo=todo)
    return out


# ----------------------------------------------------------- the monitor
def state_path(cfg, root: Path | None = None) -> Path:
    """Where this install remembers its last answer and what it has shown.

    In the data folder, which the updater never touches and git ignores, so it
    belongs to this install on this machine and is not synced anywhere by git.
    """
    data = getattr(cfg, "data_dir", "") or str(Path(root or install_dir()) / "data")
    return Path(data) / "update-state.json"


def read_state(path: Path) -> dict:
    try:
        body = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def write_state(path: Path, **changes) -> dict:
    """Merge `changes` into the state file. A key set to None is removed."""
    path = Path(path)
    body = read_state(path)
    for key, value in changes.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(body, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass                    # a read-only folder costs the memory, not the app
    return body


def remember_changes(path: Path, status: Status) -> None:
    """Before restarting into an update, keep the titles the check found, so the
    next launch can say what changed without asking GitHub again."""
    if not status or not status.latest_sha:
        return
    write_state(path, changed={
        "from": status.current_full or status.current, "to": status.latest_sha,
        "items": list(status.notes or [])[:CHANGES_SHOWN], "more": int(status.more or 0),
        "partial": bool(status.notes_partial), "shown_in": ""})


def _status_from(body) -> Status | None:
    if not isinstance(body, dict):
        return None
    names = set(Status.__dataclass_fields__)
    try:
        return Status(**{k: v for k, v in body.items() if k in names})
    except TypeError:
        return None


class Monitor:
    """The server's memory of whether this copy is current.

    Holds the last answer, asks GitHub again when the page asks and the answer
    is old (hourly; ten minutes after a failure), never on the request thread,
    and never more than one check at a time. snapshot() is what /api/version
    returns. Everything here is safe to call from any thread and never raises.
    """

    PROBLEM_RETRY_S = 600
    MIN_GAP_S = 60

    def __init__(self, cfg, root: Path | None = None, path: Path | None = None,
                 interval_s: int = 3600):
        self.cfg = cfg
        self.root = Path(root or install_dir())
        self.path = Path(path) if path else state_path(cfg, self.root)
        self.interval_s = max(60, int(interval_s or 3600))
        self.boot = secrets.token_hex(6)
        self.restart_hook = None            # set by the launcher that owns us
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._asked = 0.0                   # monotonic time of the last answer/ask
        self._fresh = False                 # answered in this process
        self._external_until = 0.0
        self.launch: dict = {}
        self.updating = False
        self.update_result: dict | None = None
        self.restart_pending = False        # installed; the restart is coming
        self.busy = None                    # set by the App: running jobs count
        self._log_line = ""
        # What this process is running: read once, now, because the code in
        # memory does not change when the files on disk do.
        self.loaded = identify(self.root)
        self._disk = (time.monotonic(), self.loaded.get("short", ""))
        state = read_state(self.path)
        self._status = _status_from(state.get("last"))
        self._changed = self._pending_changes(state)

    # -------------------------------------------------- settings
    def _checks_on(self) -> bool:
        return bool(getattr(self.cfg, "check_updates", True))

    def _auto_on(self) -> bool:
        return bool(getattr(self.cfg, "auto_update", True))

    # -------------------------------------------------- what changed
    def _pending_changes(self, state: dict) -> dict | None:
        now_rev = self.loaded.get("full") or self.loaded.get("short") or ""
        if not now_rev:
            return None
        seen = str(state.get("seen_revision") or "")
        if not seen:
            write_state(self.path, seen_revision=now_rev, changed=None)
            return None
        if seen[:7] == now_rev[:7]:
            return None
        prev = state.get("changed") if isinstance(state.get("changed"), dict) else {}
        same_to = str(prev.get("to") or "")[:7] == now_rev[:7]
        if same_to and prev.get("shown_in") and prev.get("shown_in") != self.boot:
            # Shown in an earlier run and left there: it has had its once.
            write_state(self.path, seen_revision=now_rev, changed=None)
            return None
        change = {"from": seen, "to": now_rev, "items": None, "more": 0, "shown_in": ""}
        if same_to and isinstance(prev.get("items"), list) and prev["items"]:
            change.update(items=[clean_subject(i) for i in prev["items"] if clean_subject(i)],
                          more=int(prev.get("more") or 0),
                          partial=bool(prev.get("partial")))
        write_state(self.path, changed=change)
        return change

    def changed(self) -> dict | None:
        with self._lock:
            ch = dict(self._changed) if self._changed else None
            status = self._status
        if not ch or (status is not None and status.reason == "ahead"):
            return None
        ch["from_short"], ch["to_short"] = ch["from"][:7], ch["to"][:7]
        return ch

    def mark_changed(self, dismissed: bool = False) -> dict:
        """The page has shown "what changed" (or the person dismissed it)."""
        with self._lock:
            ch = self._changed
            if not ch:
                return {"ok": True}
            if dismissed:
                self._changed = None
                write_state(self.path, seen_revision=ch["to"], changed=None)
            else:
                ch["shown_in"] = self.boot
                write_state(self.path, changed=ch)
        return {"ok": True}

    # The titles are fetched when the page first asks for them, and again a few
    # times if that fails. They used to be fetched only at the end of this
    # monitor's own update check, which does not run for an hour when the
    # launcher has just checked: the page said "Fetching the list of changes"
    # until the app was closed.
    FILL_TRIES = 4
    FILL_RETRY_S = 15

    def _local_changes(self, base: str, head: str) -> dict:
        """The titles from this copy's own git history: no network, no GitHub
        limit. {} when this copy is not a git checkout or git cannot say."""
        if not (base and head and _SHA_ISH.match(base) and _SHA_ISH.match(head)):
            return {}
        try:
            if not (Path(self.root) / ".git").exists():
                return {}
            code, out, _err = _run_git(Path(self.root), "log", "--format=%s", f"{base}..{head}")
        except Exception:  # noqa: BLE001
            return {}
        if code != 0:
            return {}
        titles = [t for t in (clean_subject(line) for line in out.splitlines()) if t]
        if not titles:
            return {}
        shown = titles[:CHANGES_SHOWN]                     # git lists the newest first
        return {"notes": shown, "more": max(0, len(titles) - len(shown)), "partial": False}

    def _fill_changes(self) -> None:
        with self._lock:
            ch = self._changed
            need = bool(ch) and ch.get("items") is None
        if not need:
            return
        got = self._local_changes(ch["from"], ch["to"])
        if not got.get("notes"):
            try:
                repo = _repo(self.cfg)
                got = _compare(repo, ch["from"], ch["to"], _token(self.cfg))
            except Exception:  # noqa: BLE001
                got = {}
        with self._lock:
            if self._changed is not ch:
                return
            self._fill_tries = getattr(self, "_fill_tries", 0) + 1
            if not got.get("notes") and self._fill_tries < self.FILL_TRIES:
                return                      # not known yet: asked again shortly
            ch["items"] = got.get("notes", [])
            ch["more"] = int(got.get("more") or 0)
            ch["partial"] = bool(got.get("partial"))
            write_state(self.path, changed=ch)

    def maybe_fill(self) -> bool:
        """Start fetching the titles if they are still missing. Never blocks."""
        with self._lock:
            ch = self._changed
            if not ch or ch.get("items") is not None:
                return False
            t = getattr(self, "_fill_thread", None)
            if t is not None and t.is_alive():
                return False
            now = time.monotonic()
            if getattr(self, "_fill_tries", 0) and now - getattr(self, "_fill_at", 0.0) < self.FILL_RETRY_S:
                return False
            self._fill_at = now

            def work():
                try:
                    self._fill_changes()
                except Exception:  # noqa: BLE001
                    pass
            self._fill_thread = threading.Thread(target=work, daemon=True, name="update-changes")
            self._fill_thread.start()
        return True

    # -------------------------------------------------- checking
    def record(self, status: Status | None, launch: dict | None = None) -> None:
        """An answer from elsewhere (the launcher's own launch-time check)."""
        with self._lock:
            if status is not None:
                self._status = status
                self._fresh = True
                self._asked = time.monotonic()
                self._external_until = 0.0
            if launch is not None:
                self.launch = dict(launch)
        if status is not None:
            body = asdict(status)
            if status.checked and not status.error:
                write_state(self.path, last=body, last_ok=status.checked_at)
            else:
                write_state(self.path, last=body)

    def expect(self, seconds: float) -> None:
        """Another thread is already asking GitHub; do not ask twice meanwhile."""
        with self._lock:
            self._external_until = time.monotonic() + max(0.0, seconds)

    def due(self) -> bool:
        with self._lock:
            return self._due_locked(time.monotonic())

    def _due_locked(self, now: float) -> bool:
        if self._rate_wait_locked() > 0:
            return False
        if not self._fresh or self._status is None:
            return now >= self._external_until
        st = self._status
        wait = self.PROBLEM_RETRY_S if (st.error or not st.checked) else self.interval_s
        return now - self._asked >= wait

    def _rate_wait_locked(self) -> float:
        """Seconds until GitHub's limit lifts, when the last answer was the limit.

        The limit is shared by everyone on the campus address, so asking
        before it lifts only spends it for somebody else.
        """
        st = self._status
        if st is None or st.reason != "rate_limited" or not st.retry_after:
            return 0.0
        when = _parse_when(st.retry_after)
        if when is None:
            return 0.0
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())

    def maybe_check(self, force: bool = False) -> bool:
        """Start a background check if one is due (or asked for). Never blocks."""
        if not self._checks_on():
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            now = time.monotonic()
            if force:
                if self._rate_wait_locked() > 0:
                    return False
                if self._fresh and now - self._asked < self.MIN_GAP_S:
                    return False
            elif not self._due_locked(now):
                return False
            self._asked = now
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name="update-monitor")
            self._thread.start()
        return True

    def _run(self) -> None:
        try:
            status = check(self.cfg, self.root)
        except Exception as exc:  # noqa: BLE001
            status = Status(error="The update check itself failed.", reason="check_failed",
                            detail=f"{type(exc).__name__}: {exc}"[:300],
                            checked_at=_now_iso())
        self.record(status)
        try:
            self._fill_changes()
        except Exception:  # noqa: BLE001
            pass

    def checking(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    # -------------------------------------------------- the old-server case
    def disk_revision(self) -> str:
        """What is on disk now, re-read at most every 15 seconds."""
        at, rev = self._disk
        if time.monotonic() - at > 15:
            rev = identify(self.root).get("short", "")
            self._disk = (time.monotonic(), rev)
        return rev

    def stale(self) -> bool:
        running, disk = self.loaded.get("short", ""), self.disk_revision()
        return bool(running and disk and running != disk)

    def _busy(self) -> int:
        try:
            return int(self.busy()) if callable(self.busy) else 0
        except Exception:  # noqa: BLE001
            return 0

    def blocks_jobs(self) -> str:
        """Why new work may not start now, or ''. From pressing Update until the
        restart, because the restart would end anything started meanwhile."""
        with self._lock:
            held = self.updating or self.restart_pending
        if held:
            return ("CourseForge Design is installing an update and will restart in a "
                    "moment. Start this again after the page has reloaded.")
        return ""

    # -------------------------------------------------- updating from the page
    def start_update(self) -> dict:
        with self._lock:
            if self.updating:
                return {"ok": True, "started": False, "message": "Already updating."}
            status = self._status
            if status is None or not status.available:
                return {"ok": False, "started": False,
                        "message": "There is no newer version to install right now."}
            if not status.can_apply:
                return {"ok": False, "started": False, "message": status.why_not}
            if applying():
                return {"ok": False, "started": False,
                        "message": "An update is already being installed. Wait for it to finish."}
            self.updating, self.update_result, self._log_line = True, None, ""
        threading.Thread(target=self._apply, args=(status,), daemon=True,
                         name="update-apply").start()
        return {"ok": True, "started": True}

    def _apply(self, status: Status) -> None:
        def log(line, *_a, **_k):
            self._log_line = str(line)[:120]
        try:
            out = apply(self.cfg, status, self.root, log=log)
        except Exception as exc:  # noqa: BLE001
            out = {"ok": False, "restart": False, "message": f"The update failed: {exc}"}
        out = dict(out or {})
        restart = bool(out.get("ok") and out.get("restart"))
        hook = self.restart_hook
        if restart and hook and self._busy():
            # New work is refused while updating; this is the last look, so a
            # job that slipped in is never ended by the restart.
            hook = None
            out["message"] = ("Installed. Something is still running, so the app did not "
                              "restart: when it finishes, close CourseForge Design "
                              "completely and open it again.")
        elif restart and not hook:
            out["message"] = (str(out.get("message") or "Updated.") +
                              " Close CourseForge Design completely and open it again.")
        out["restarting"] = bool(restart and hook)
        if restart:
            remember_changes(self.path, status)
        with self._lock:
            self.updating, self.update_result = False, out
            self.restart_pending = bool(restart and hook)
        if restart and hook:
            try:
                hook(status.latest)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    out["restarting"] = False
                    self.restart_pending = False
                    out["message"] = (f"Installed, but the restart failed ({exc}). Close "
                                      "CourseForge Design completely and open it again.")

    def wait_idle(self, timeout: float) -> bool:
        """Wait for an install started from the page to finish."""
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            with self._lock:
                if not self.updating:
                    break
            time.sleep(0.1)
        return wait_for_apply(max(0.0, deadline - time.monotonic()))

    # -------------------------------------------------- for the page
    def snapshot(self, refresh: bool = False, full: bool = True) -> dict:
        """What /api/version answers. `full` only for the page (with its key):
        a caller without the key -- a launcher asking which copy is running, a
        page waiting out a restart -- needs to know which app and revision this
        is and whether it is busy, not where it is installed."""
        if not full:
            try:
                return self.public()
            except Exception:  # noqa: BLE001
                return {"app": APP_NAME, "version": __version__, "boot": self.boot}
        try:
            self.maybe_check(force=refresh)
            self.maybe_fill()
            return self._snapshot()
        except Exception as exc:  # noqa: BLE001
            return {"version": __version__, "label": f"Version {__version__}",
                    "check": {"state": "problem", "reason": "check_failed",
                              "title": REASONS["check_failed"][0],
                              "todo": REASONS["check_failed"][1],
                              "detail": f"{type(exc).__name__}: {exc}"[:200]},
                    "boot": self.boot, "stale_server": False}

    def public(self) -> dict:
        with self._lock:
            restarting = self.updating or self.restart_pending
        return {"app": APP_NAME, "version": __version__,
                "revision": self.loaded.get("short", ""), "boot": self.boot,
                "stale_server": self.stale() and not restarting,
                "updating": bool(restarting), "busy": self._busy()}

    def _persisted_ok(self, status: Status | None) -> bool:
        """A remembered answer speaks for this copy only if it is about this
        revision (not from before a hand update) and is younger than the check
        interval. Older than that it is history, shown as "last confirmed"."""
        if status is None or status.current != self.loaded.get("short", ""):
            return False
        when = _parse_when(status.checked_at)
        if when is None:
            return False
        return (datetime.now(timezone.utc) - when).total_seconds() < self.interval_s

    def _snapshot(self) -> dict:
        with self._lock:
            status, launch = self._status, dict(self.launch)
            updating, result, line = self.updating, self.update_result, self._log_line
            restart_pending = self.restart_pending
        loaded = self.loaded
        shown = status if (status is not None and (
            self._fresh or self._persisted_ok(status))) else None
        last_ok = str(read_state(self.path).get("last_ok") or "")
        info = explain(shown, auto_update=self._auto_on(),
                       check_updates=self._checks_on(), launch=launch)
        return {
            "version": __version__,
            "label": version_label(__version__, loaded.get("date", ""), loaded.get("short", "")),
            "revision": loaded.get("short", ""),
            "revision_full": loaded.get("full", ""),
            "revision_date": loaded.get("date", ""),
            "git_issue": loaded.get("git_issue", ""),
            "install_dir": str(self.root),
            "auto_update": self._auto_on(),
            "check_updates": self._checks_on(),
            "app": APP_NAME,
            "boot": self.boot,
            "busy": self._busy(),
            "checking": self.checking(),
            "check": {**info,
                      "at": status.checked_at if status else "",
                      "fresh": bool(self._fresh),
                      "latest": status.latest if status else "",
                      "behind": status.behind if status else None,
                      "newest_date": status.latest_date if status else "",
                      "notes": list(status.notes or []) if status else [],
                      "more": int(status.more or 0) if status else 0,
                      "partial": bool(status.notes_partial) if status else False,
                      "last_ok": last_ok},
            # Not while this copy is installing or restarting itself: the page
            # waits for the restart then, rather than saying "close it".
            "stale_server": self.stale() and not (
                updating or restart_pending or bool(result and result.get("restarting"))),
            "disk_revision": self.disk_revision(),
            "changed": self.changed(),
            "updating": updating,
            "update_log": line,
            "update_result": result,
        }


# ------------------------------------------------- a copy already running
def _local_json(port: int, path: str, timeout: float):
    """GET a loopback URL, never through a proxy. (code, dict|None); code 0
    when nothing answered over HTTP at all."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(f"http://127.0.0.1:{int(port)}{path}",
                                 headers={"User-Agent": UA})
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return 200, body if isinstance(body, dict) else None
    except urllib.error.HTTPError as exc:
        return exc.code or 1, None
    except ValueError:
        return 1, None                       # it answered, but not with JSON
    except Exception:  # noqa: BLE001
        return 0, None


def probe_running(port: int, timeout: float = 2.0) -> dict | None:
    """Ask whatever answers on 127.0.0.1:port which app and version it is.

    None: nothing answered over HTTP (nothing listening, or a listener that
    hangs). Otherwise a dict with "app" when it named itself: /api/version
    first, then /api/health, which copies from before /api/version answer too
    (with "app" but no revision). {} when it answered and did not say it is
    CourseForge Design.
    """
    code, body = _local_json(port, "/api/version", timeout)
    if code == 200 and body and body.get("app") == APP_NAME:
        return body
    if code == 0:
        return None
    # Health can wait on Canvas for up to ten seconds in older copies.
    hcode, health = _local_json(port, "/api/health", max(timeout, 12.0))
    if hcode == 200 and health and health.get("app") == APP_NAME:
        return {"app": APP_NAME, "revision": "", "via": "health"}
    return {}


def compare_running(info: dict | None, disk: str, port_free: bool = False) -> dict:
    """Is the copy already running the one on disk?

    {"state": "same"|"older"|"none"|"unknown"|"foreign", "running": rev,
    "busy": int|None}. "none" only when the port is actually free. A listener
    that will not answer is "unknown", and something that answers without
    calling itself CourseForge Design is "foreign": neither may be stopped,
    because it may be another program. A copy of this app that names itself
    without a revision predates /api/version, so it is older.
    """
    if info is None:
        state = "none" if port_free else "unknown"
        return {"state": state, "running": "", "busy": None}
    if not isinstance(info, dict) or info.get("app") != APP_NAME:
        return {"state": "foreign", "running": "", "busy": None}
    rev = str(info.get("revision") or "")[:7]
    busy = info.get("busy")
    busy = busy if isinstance(busy, int) and not isinstance(busy, bool) else None
    if not rev or info.get("stale_server") or (disk and rev != disk[:7]):
        return {"state": "older", "running": rev, "busy": busy}
    return {"state": "same", "running": rev, "busy": busy}
