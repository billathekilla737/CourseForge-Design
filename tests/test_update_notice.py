"""Being behind is impossible to miss.

A laptop at a demo was far behind and nothing on screen had said so. Every
way the launch-time update can be skipped or fail now ends in its own reason
code and its own plain sentence, the page is told how far behind it is, "what
changed" is shown once after an update, and a server left running from before
an update is noticed. GitHub and git are faked throughout: nothing here touches
the network.
"""
import io
import json
import os
import shutil
import socket
import ssl
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from courseforge import update

SHA_NEW = "9999999bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
SHA_OLD = "c4925f6aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


class Cfg:
    update_repo = "billathekilla737/CourseForge-Design"
    update_branch = "main"
    check_updates = True
    auto_update = True
    data_dir = ""


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.close()
        return False


def iso(days_ago=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")


def commit(message, days_ago=0):
    return {"commit": {"message": message, "committer": {"date": iso(days_ago)}}}


def github(head=SHA_NEW, compare=None, head_date=None):
    """A stand-in for the two GitHub calls the check makes."""
    def fake(url, token="", accept=""):
        if "/compare/" in url:
            return FakeResponse(json.dumps(compare or {}).encode())
        return FakeResponse(json.dumps({
            "sha": head, "commit": {"committer": {"date": head_date or iso()}}}).encode())
    return fake


def raising(exc):
    def fake(url, token="", accept=""):
        raise exc
    return fake


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cfg = Cfg()
        self.cfg.data_dir = str(self.tmp / "data")
        self.addCleanup(setattr, update, "_get", update._get)
        old = os.environ.pop("GITHUB_TOKEN", None)
        if old is not None:
            self.addCleanup(os.environ.__setitem__, "GITHUB_TOKEN", old)

    def serve(self, fake):
        update._get = fake

    def stamped(self, rev=SHA_OLD[:7]):
        update.write_stamp(self.tmp, rev, revision_date=iso(3))

    def run_check(self):
        return update.check(self.cfg, root=self.tmp)


# ------------------------------------------------------------- every cause
class EachCauseHasItsOwnSentence(Base):
    """Part 1: each way the update can be skipped or fail says which it was."""

    def network_case(self, exc):
        self.stamped()
        self.serve(raising(exc))
        status = self.run_check()
        self.assertFalse(status.checked)
        return status, update.explain(status)

    def test_offline(self):
        status, words = self.network_case(urllib.error.URLError(
            socket.gaierror(11001, "getaddrinfo failed")))
        self.assertEqual(status.reason, "offline")
        self.assertEqual(words["state"], "problem")
        self.assertIn("could not reach GitHub", words["title"])
        self.assertIn("IT", words["todo"])
        self.assertIn("getaddrinfo", words["detail"])

    def test_a_timeout(self):
        status, words = self.network_case(urllib.error.URLError(socket.timeout("timed out")))
        self.assertEqual(status.reason, "timeout")
        self.assertIn("did not answer in time", words["title"])
        status, _ = self.network_case(TimeoutError("The read operation timed out"))
        self.assertEqual(status.reason, "timeout")

    def test_a_network_that_inspects_secure_connections(self):
        status, words = self.network_case(urllib.error.URLError(
            ssl.SSLCertVerificationError(1, "certificate verify failed: self signed")))
        self.assertEqual(status.reason, "tls")
        self.assertIn("intercepted", words["title"])

    def test_a_connection_reset_by_a_filter(self):
        status, words = self.network_case(urllib.error.URLError(
            ConnectionResetError(10054, "An existing connection was forcibly closed")))
        self.assertEqual(status.reason, "blocked")
        self.assertIn("refused the connection", words["title"])

    def http(self, code, headers=None):
        self.stamped()
        self.serve(raising(urllib.error.HTTPError(
            "u", code, "x", headers or {}, io.BytesIO(b""))))
        status = self.run_check()
        return status, update.explain(status)

    def test_a_proxy_that_wants_a_sign_in(self):
        status, words = self.http(407)
        self.assertEqual(status.reason, "proxy")
        self.assertIn("proxy", words["title"])

    def test_a_403_that_is_not_the_rate_limit(self):
        status, _ = self.http(403)
        self.assertEqual(status.reason, "blocked")

    def test_the_rate_limit_says_when(self):
        reset = int(time.time()) + 1800
        status, words = self.http(403, {"x-ratelimit-remaining": "0",
                                        "x-ratelimit-reset": str(reset)})
        self.assertEqual(status.reason, "rate_limited")
        self.assertIn("limit", words["title"])
        self.assertIn("after", words["todo"])

    def test_a_github_error(self):
        status, words = self.http(502)
        self.assertEqual(status.reason, "github_error")
        self.assertIn("HTTP 502", words["detail"])

    def test_a_missing_repository(self):
        status, _ = self.http(404)
        self.assertEqual(status.reason, "not_found")

    def test_a_sign_in_page_answering_for_github(self):
        self.stamped()
        self.serve(lambda url, token="", accept="": FakeResponse(b"<html>Sign in</html>"))
        status = self.run_check()
        self.assertEqual(status.reason, "bad_answer")
        self.assertIn("sign-in page", update.explain(status)["title"])

    def test_json_that_is_not_an_object(self):
        self.stamped()
        self.serve(lambda url, token="", accept="": FakeResponse(b"[1, 2]"))
        self.assertEqual(self.run_check().reason, "bad_answer")

    def test_a_retargeted_repository(self):
        self.cfg.update_repo = "someone/else"
        self.serve(raising(AssertionError("must not be fetched")))
        status = self.run_check()
        self.assertEqual(status.reason, "wrong_repo")
        self.assertIn("update_repo", update.explain(status)["todo"])

    def test_checks_turned_off(self):
        words = update.explain(None, check_updates=False)
        self.assertEqual((words["state"], words["reason"]), ("off", "checks_off"))
        self.assertIn("check_updates", words["todo"])

    def test_automatic_updates_turned_off(self):
        self.stamped()
        self.serve(github())
        words = update.explain(self.run_check(), auto_update=False)
        self.assertEqual(words["state"], "behind")
        self.assertIn("turned off", words["why"])
        self.assertTrue(words["can_update"])

    def test_no_git_and_no_stamp(self):
        self.serve(github())
        status = self.run_check()
        self.assertEqual(status.reason, "unknown_revision")
        words = update.explain(status)
        self.assertEqual(words["state"], "behind")
        self.assertIn("does not record which version", words["title"])
        self.assertTrue(words["can_update"])

    def fake_git(self, code, err):
        (self.tmp / ".git").mkdir()
        p = mock.patch.object(update, "_run_git", lambda root, *a, **k: (code, "", err))
        p.start()
        self.addCleanup(p.stop)

    def test_git_that_will_not_run(self):
        self.fake_git(-1, "[WinError 2] The system cannot find the file specified")
        self.serve(github())
        status = self.run_check()
        self.assertEqual(status.reason, "git_missing")
        words = update.explain(status)
        self.assertIn("git will not run", words["title"])
        self.assertFalse(words["can_update"], "no zip overlay onto an unchecked checkout")

    def test_git_that_refuses_the_folder(self):
        self.fake_git(128, "fatal: detected dubious ownership in repository at 'C:/x'")
        self.serve(github())
        status = self.run_check()
        self.assertEqual(status.reason, "git_unreadable")
        words = update.explain(status)
        self.assertIn("refused to read this folder", words["title"])
        self.assertFalse(words["can_update"])
        self.assertNotIn("Press Update", words["todo"])
        self.assertIn("dubious ownership", words["detail"])

    def test_a_git_problem_with_a_stamp_still_knows_its_version(self):
        """Finding 7: it knows its version, but is never overwritten, because
        uncommitted work in the checkout could not be checked."""
        self.fake_git(128, "fatal: detected dubious ownership")
        self.stamped()
        self.serve(github())
        status = self.run_check()
        self.assertEqual(status.current, SHA_OLD[:7])
        self.assertEqual(status.reason, "git_unchecked")
        self.assertFalse(status.can_apply)
        words = update.explain(status)
        self.assertEqual(words["state"], "behind")
        self.assertFalse(words["can_update"])
        self.assertIn("git could not read", words["why"])

    def test_an_unreadable_checkout_is_never_overlaid(self):
        """Finding 7: apply refuses a checkout git cannot read, before any download."""
        self.fake_git(128, "fatal: detected dubious ownership")
        self.serve(raising(AssertionError("downloaded over an unchecked checkout")))
        out = update.apply(self.cfg, update.Status(
            checked=True, available=True, latest="bbbbbbb", latest_sha=SHA_NEW), root=self.tmp)
        self.assertFalse(out["ok"])
        self.assertIn("could not be checked", out["message"])
        status = update.Status()
        self.assertFalse(update._guard_local_edits(status, self.tmp))

    def test_a_folder_with_changed_files(self):
        self.stamped()
        self.serve(github())
        with mock.patch.object(update, "dirty_files",
                               lambda root=None: ["courseforge/server.py", "README.md"]):
            status = self.run_check()
        self.assertEqual(status.reason, "local_changes")
        words = update.explain(status)
        self.assertEqual(words["state"], "behind")
        self.assertFalse(words["can_update"])
        self.assertIn("files in its folder have been changed", words["why"])
        self.assertIn("courseforge/server.py", words["detail"])

    def test_changed_files_on_a_current_copy_are_not_news(self):
        self.stamped(SHA_NEW[:7])
        self.serve(github())
        with mock.patch.object(update, "dirty_files", lambda root=None: ["x.py"]):
            status = self.run_check()
        self.assertEqual(update.explain(status)["state"], "current")

    def test_the_launch_ran_out_of_time(self):
        words = update.explain(None, launch={"reason": "launch_timeout", "detail": "20 s"})
        self.assertEqual((words["state"], words["reason"]), ("problem", "launch_timeout"))
        self.stamped()
        self.serve(github())
        words = update.explain(self.run_check(), launch={"reason": "launch_timeout"})
        self.assertEqual(words["state"], "behind")
        self.assertIn("took too long", words["why"])

    def test_the_install_at_launch_failed(self):
        self.stamped()
        self.serve(github())
        words = update.explain(self.run_check(),
                               launch={"reason": "install_failed", "detail": "disk full"})
        self.assertIn("did not install", words["why"])
        self.assertIn("disk full", words["detail"])

    def test_up_to_date_says_nothing_alarming(self):
        self.stamped(SHA_NEW[:7])
        self.serve(github())
        status = self.run_check()
        self.assertEqual(status.reason, "current")
        self.assertEqual(update.explain(status)["state"], "current")

    def test_every_sentence_is_distinct_and_one_line(self):
        titles = [t for t, _todo in update.REASONS.values()]
        self.assertEqual(len(titles), len(set(titles)))
        for code, (title, todo) in update.REASONS.items():
            self.assertTrue(title.endswith("."), code)
            self.assertNotIn("\n", title + todo, code)
        for why in update.WHY_BEHIND.values():
            self.assertTrue(why.endswith("."))


# ------------------------------------------------------------ how far behind
class HowFarBehind(Base):
    def test_counted_and_worded(self):
        self.stamped()
        commits = [commit(f"Change {i}", days_ago=0) for i in range(12)]
        self.serve(github(compare={"ahead_by": 12, "commits": commits}))
        status = self.run_check()
        self.assertEqual(status.behind, 12)
        words = update.explain(status)
        self.assertEqual(words["behind_text"], "12 updates behind, the newest from today")
        self.assertEqual(words["title"],
                         "This copy of CourseForge Design is 12 updates behind, the newest from today.")

    def test_the_words(self):
        self.assertEqual(update.describe_behind(1, iso(1)), "1 update behind, from yesterday")
        self.assertEqual(update.describe_behind(3, ""), "3 updates behind")
        self.assertEqual(update.describe_behind(None, iso()), "")
        self.assertEqual(update.describe_behind("x", iso()), "")
        now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.assertEqual(update.day_words("2026-12-03T15:00:00Z", now), "Dec 3")
        self.assertEqual(update.day_words("2025-06-01T15:00:00Z", now), "Jun 1, 2025")

    def test_a_compare_that_fails_still_says_newer(self):
        self.stamped()

        def fake(url, token="", accept=""):
            if "/compare/" in url:
                raise urllib.error.URLError("down")
            return github()(url)
        self.serve(fake)
        status = self.run_check()
        self.assertTrue(status.available)
        self.assertIsNone(status.behind)
        self.assertEqual(update.explain(status)["title"],
                         "A newer version of CourseForge Design is available.")

    def test_the_version_line(self):
        now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.assertEqual(update.version_label("1.4", "2026-12-18T15:00:00Z", "abc1234", now),
                         "Version 1.4, updated Dec 18")
        self.assertEqual(update.version_label("1.4", "", "abc1234", now),
                         "Version 1.4 (abc1234)")


# -------------------------------------------------------------- what changed
class WhatChanged(Base):
    def test_titles_newest_first_without_trailers_or_addresses(self):
        commits = [commit(f"Change {i}\n\nbody text\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
                   for i in range(15)]
        commits.append(commit("Fix the thing for jane.doe@example.edu today"))
        commits.append(commit("Co-Authored-By: Someone <x@y.org>\nReal title"))

        def fake(url, token="", accept=""):
            return FakeResponse(json.dumps({"ahead_by": 17, "commits": commits}).encode())
        update._get = fake
        got = update._compare(update.ALLOWED_REPO, SHA_OLD, SHA_NEW, "")
        self.assertEqual(len(got["notes"]), update.CHANGES_SHOWN)
        self.assertEqual(got["notes"][0], "Real title")
        self.assertEqual(got["notes"][1], "Fix the thing for today")
        self.assertEqual(got["notes"][2], "Change 14")
        self.assertEqual(got["more"], 7)
        blob = json.dumps(got)
        self.assertNotIn("@", blob)
        self.assertNotIn("Co-Authored", blob)

    def test_clean_subject(self):
        self.assertEqual(update.clean_subject("Title\n\nSigned-off-by: A <a@b.c>"), "Title")
        self.assertEqual(update.clean_subject("Reported by <a@b.co>, fixed"), "Reported by, fixed")
        self.assertEqual(update.clean_subject(""), "")
        self.assertEqual(update.clean_subject(None), "")
        self.assertLessEqual(len(update.clean_subject("x" * 500)), 140)

    def test_only_revision_ids_go_into_the_url(self):
        update._get = raising(AssertionError("fetched"))
        self.assertEqual(update._compare(update.ALLOWED_REPO, "main?x=1", SHA_NEW, ""), {})

    def monitor(self, rev, **kw):
        info = {"short": rev[:7], "full": rev, "date": iso(), "git_issue": "", "git_detail": ""}
        with mock.patch.object(update, "identify", lambda root=None: info):
            return update.Monitor(self.cfg, root=self.tmp, **kw)

    def test_shown_once_after_an_update(self):
        first = self.monitor(SHA_OLD)
        self.assertIsNone(first.changed(), "a first run has nothing to compare with")
        # The launcher installs SHA_NEW and keeps the titles the check found.
        update.remember_changes(update.state_path(self.cfg), update.Status(
            current=SHA_OLD[:7], current_full=SHA_OLD, latest=SHA_NEW[:7],
            latest_sha=SHA_NEW, notes=["Search no longer crashes"], more=2))
        after = self.monitor(SHA_NEW)
        ch = after.changed()
        self.assertEqual(ch["items"], ["Search no longer crashes"])
        self.assertEqual(ch["more"], 2)
        self.assertEqual((ch["from_short"], ch["to_short"]), (SHA_OLD[:7], SHA_NEW[:7]))
        after.mark_changed(dismissed=False)          # the page showed it
        self.assertIsNotNone(after.changed(), "it stays for the rest of this run")
        again = self.monitor(SHA_NEW)
        self.assertIsNone(again.changed(), "shown in an earlier run: not again")

    def test_dismissed_is_gone(self):
        self.monitor(SHA_OLD)
        m = self.monitor(SHA_NEW)
        self.assertIsNotNone(m.changed(), "a hand update counts too")
        self.assertIsNone(m.changed()["items"], "titles are fetched in the background")
        m.mark_changed(dismissed=True)
        self.assertIsNone(m.changed())
        self.assertIsNone(self.monitor(SHA_NEW).changed())

    def test_titles_for_a_hand_update_are_fetched(self):
        self.monitor(SHA_OLD)
        m = self.monitor(SHA_NEW)
        update._get = github(compare={"ahead_by": 1, "commits": [commit("New report")]})
        m._fill_changes()
        self.assertEqual(m.changed()["items"], ["New report"])

    def test_the_page_asking_is_what_fetches_them_even_right_after_the_launchers_check(self):
        """The list sat on 'Fetching the list of changes' for good: it was only
        fetched after this monitor's own check, which the launcher's check at
        start-up puts off for an hour."""
        self.monitor(SHA_OLD)
        m = self.monitor(SHA_NEW)
        m.record(update.Status(checked=True, current=SHA_NEW[:7], latest=SHA_NEW[:7],
                               checked_at=update._now_iso()))          # the launcher just checked
        self.assertFalse(m.due(), "so the monitor's own check is not due")
        update._get = github(compare={"ahead_by": 1, "commits": [commit("New report")]})
        self.cfg.check_updates = False
        snap = m.snapshot()                                             # the page asks
        self.assertIsNotNone(snap["changed"])
        m._fill_thread.join(10)
        self.assertEqual(m.snapshot()["changed"]["items"], ["New report"])

    def test_this_copys_own_history_is_read_first_with_no_network(self):
        self.monitor(SHA_OLD)
        m = self.monitor(SHA_NEW)
        (self.tmp / ".git").mkdir(exist_ok=True)
        asked = []

        def run_git(root, *args, **kw):
            asked.append(args)
            return 0, "Fix the download\n\nView-only check asks by name\nCo-Authored-By: A <a@b.c>\n", ""

        def no_network(*a, **k):
            raise AssertionError("GitHub was asked although git could answer")
        update._get = no_network
        with mock.patch.object(update, "_run_git", run_git):
            m._fill_changes()
        self.assertEqual(asked, [("log", "--format=%s", f"{SHA_OLD}..{SHA_NEW}")])
        ch = m.changed()
        self.assertEqual(ch["items"], ["Fix the download", "View-only check asks by name"])
        self.assertEqual(ch["more"], 0)

    def test_when_neither_can_say_it_is_asked_again_and_then_says_so(self):
        self.monitor(SHA_OLD)
        m = self.monitor(SHA_NEW)
        update._get = github(compare=None) if False else (lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
        for n in range(update.Monitor.FILL_TRIES - 1):
            m._fill_changes()
            self.assertIsNone(m.changed()["items"], "try %d: still being fetched, not given up" % (n + 1))
        m._fill_changes()
        self.assertEqual(m.changed()["items"], [])                     # the page says it could not be fetched

    def test_it_is_not_started_twice_and_waits_between_tries(self):
        self.monitor(SHA_OLD)
        m = self.monitor(SHA_NEW)
        update._get = lambda *a, **k: (_ for _ in ()).throw(OSError("offline"))
        self.assertTrue(m.maybe_fill())
        m._fill_thread.join(10)
        self.assertFalse(m.maybe_fill(), "a failed try is not repeated at once")
        m._fill_at -= update.Monitor.FILL_RETRY_S + 1
        self.assertTrue(m.maybe_fill())
        m._fill_thread.join(10)
        m.mark_changed(dismissed=True)
        self.assertFalse(m.maybe_fill(), "nothing to fetch once it is dismissed")

    def test_the_page_looks_again_until_the_list_arrives(self):
        js = (Path(__file__).resolve().parent.parent / "courseforge/web/js/core.js").read_text(encoding="utf-8")
        self.assertIn("info.changed.items == null", js)
        self.assertIn("VER.listTries", js)
        self.assertIn("< 12", js)                                       # bounded


# ------------------------------------------------------ an old server running
class AStaleServer(Base):
    def test_the_running_code_older_than_the_disk(self):
        info = {"short": "aaaaaaa", "full": "a" * 40, "date": "", "git_issue": "", "git_detail": ""}
        with mock.patch.object(update, "identify", lambda root=None: dict(info)):
            m = update.Monitor(self.cfg, root=self.tmp)
        self.assertFalse(m.stale())
        info["short"] = "bbbbbbb"
        m._disk = (0.0, "")               # past the cache
        with mock.patch.object(update, "identify", lambda root=None: dict(info)):
            self.assertTrue(m.stale())
            self.cfg.check_updates = False   # no thread in this test
            snap = m.snapshot()
        self.assertTrue(snap["stale_server"])
        self.assertEqual((snap["revision"], snap["disk_revision"]), ("aaaaaaa", "bbbbbbb"))

    def test_the_launcher_verdict(self):
        cmp = update.compare_running
        app = update.APP_NAME
        # Finding 2: "none" only when the port is free.
        self.assertEqual(cmp(None, "bbbbbbb", port_free=True)["state"], "none")
        self.assertEqual(cmp(None, "bbbbbbb", port_free=False)["state"], "unknown")
        # Finding 5: only something that names itself CourseForge Design.
        self.assertEqual(cmp({}, "bbbbbbb")["state"], "foreign")
        self.assertEqual(cmp({"revision": "aaaaaaa"}, "bbbbbbb")["state"], "foreign")
        self.assertEqual(cmp({"app": app, "revision": ""}, "bbbbbbb")["state"], "older",
                         "a copy found through /api/health predates /api/version")
        self.assertEqual(cmp({"app": app, "revision": "aaaaaaa", "busy": 2}, "bbbbbbb"),
                         {"state": "older", "running": "aaaaaaa", "busy": 2})
        self.assertEqual(cmp({"app": app, "revision": "bbbbbbb"}, "bbbbbbb")["state"], "same")
        self.assertEqual(cmp({"app": app, "revision": "bbbbbbb", "stale_server": True},
                             "bbbbbbb")["state"], "older")

    def test_finding_the_old_process(self):
        from courseforge import launcher
        text = ("  Proto  Local Address          Foreign Address        State           PID\n"
                "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       1000\n"
                "  TCP    127.0.0.1:8765         0.0.0.0:0              ABH\u00d6REN         4242\n"
                "  TCP    127.0.0.1:8765         127.0.0.1:50000        ESTABLISHED     4242\n"
                "  TCP    127.0.0.1:50000        127.0.0.1:8765         ESTABLISHED     77\n")
        self.assertEqual(launcher.parse_netstat_pid(text, 8765), 4242)
        self.assertIsNone(launcher.parse_netstat_pid(text, 9999))
        self.assertEqual(launcher.parse_tasklist_image(
            '"pythonw.exe","4242","Console","1","80,000 K"\n'), "pythonw.exe")
        self.assertEqual(launcher.parse_tasklist_image(
            "INFO: No tasks are running which match the specified criteria."), "")

    def test_the_launcher_waits_then_replaces_rather_than_attaching(self):
        src = (Path(update.__file__).parent / "launcher.py").read_text(encoding="utf-8")
        first = src[src.index("def _first_run("):src.index("def _auto_update_wanted(")]
        self.assertIn("self.just_updated", first)
        self.assertIn("self._attach_or_replace()", first)
        start = src[src.index("def _start_server("):src.index("def _monitor(")]
        self.assertIn("self._attach_or_replace()", start)
        worker = src[src.index("def _replace_worker("):src.index("def _on_replaced(")]
        self.assertLess(worker.index("replace_decision("), worker.index("os.kill("),
                        "only a checked process may be stopped")


# ---------------------------------------------------------------- privacy
class WhatIsSent(Base):
    def test_only_the_repository_path_and_a_generic_agent(self):
        self.stamped()
        seen = []

        def urlopen(req, timeout=None):
            seen.append(req)
            if "/compare/" in req.full_url:
                return FakeResponse(json.dumps({"ahead_by": 1, "commits": [commit("x")]}).encode())
            return FakeResponse(json.dumps({"sha": SHA_NEW}).encode())

        with mock.patch.object(update.urllib.request, "urlopen", urlopen):
            status = self.run_check()
        self.assertTrue(status.available)
        self.assertEqual(len(seen), 2)
        prefix = f"https://api.github.com/repos/{update.ALLOWED_REPO}/"
        for req in seen:
            self.assertTrue(req.full_url.startswith(prefix), req.full_url)
            rest = req.full_url[len(prefix):]
            self.assertRegex(rest, r"^(commits/main|compare/[0-9a-f]+\.\.\.[0-9a-f]+)$")
            self.assertIsNone(req.data)
            self.assertEqual({k.lower() for k in req.headers}, {"user-agent", "accept"})
            self.assertEqual(req.get_header("User-agent"), "CourseForge-Design-Updater")


# ------------------------------------------------------------- never raises
class NeverRaises(Base):
    def test_a_bug_in_the_check_is_a_status(self):
        with mock.patch.object(update, "identify", side_effect=RuntimeError("boom")):
            status = self.run_check()
        self.assertEqual(status.reason, "check_failed")
        self.assertIn("boom", status.detail)

    def test_an_unexpected_exception_from_the_network(self):
        self.stamped()
        self.serve(raising(KeyError("weird")))
        self.assertEqual(self.run_check().reason, "check_failed")

    def test_explain_with_nonsense(self):
        st = update.Status(available=True, behind="lots", latest_date="not a date",
                           reason="no-such-reason")
        self.assertIn(update.explain(st)["state"], ("behind", "problem"))
        self.assertEqual(update.explain(update.Status(error="x", reason="nope"))["state"],
                         "problem")

    def test_the_page_never_waits_for_github(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(cfg, root=None):
            release.wait(10)
            return update.Status(checked=True, reason="current")

        m = update.Monitor(self.cfg, root=self.tmp)
        with mock.patch.object(update, "check", slow):
            t0 = time.monotonic()
            snap = m.snapshot()
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertTrue(snap["checking"])
            self.assertEqual(snap["check"]["state"], "checking")
            self.assertFalse(m.maybe_check(force=True), "never two checks at once")
            release.set()
            m._thread.join(5)
        self.assertEqual(m.snapshot()["check"]["state"], "current")

    def test_a_check_that_raises_inside_the_monitor(self):
        m = update.Monitor(self.cfg, root=self.tmp)
        with mock.patch.object(update, "check", side_effect=RuntimeError("bad")):
            m.maybe_check(force=True)
            m._thread.join(5)
        self.assertEqual(m.snapshot()["check"]["reason"], "check_failed")


class WhenItAsksAgain(Base):
    def test_hourly_and_sooner_after_a_failure(self):
        m = update.Monitor(self.cfg, root=self.tmp, interval_s=3600)
        self.assertTrue(m.due(), "nothing answered in this run yet")
        m.record(update.Status(checked=True, reason="current"))
        self.assertFalse(m.due())
        m._asked -= 3601
        self.assertTrue(m.due())
        m.record(update.Status(error="x", reason="offline"))
        m._asked -= update.Monitor.PROBLEM_RETRY_S + 1
        self.assertTrue(m.due())

    def test_another_check_under_way_is_not_doubled(self):
        m = update.Monitor(self.cfg, root=self.tmp)
        m.expect(30)
        self.assertFalse(m.due())

    def test_checks_off_never_asks(self):
        self.cfg.check_updates = False
        m = update.Monitor(self.cfg, root=self.tmp)
        self.assertFalse(m.maybe_check(force=True))
        self.assertEqual(m.snapshot()["check"]["state"], "off")

    def test_the_last_answer_survives_a_restart_for_the_about_box(self):
        self.stamped()
        m = update.Monitor(self.cfg, root=self.tmp)
        m.record(update.Status(checked=True, reason="current", current=SHA_OLD[:7],
                               checked_at="2026-12-18T10:00:00+00:00"))
        again = update.Monitor(self.cfg, root=self.tmp)
        with mock.patch.object(again, "maybe_check", lambda force=False: False):
            snap = again.snapshot()
        self.assertEqual(snap["check"]["at"], "2026-12-18T10:00:00+00:00")


class TheUpdateButton(Base):
    def test_refused_while_work_is_running(self):
        from courseforge import server

        class Jobs:
            _jobs = {"1": {"state": "running"}}

        class Fake:
            jobs = Jobs()
            updates = mock.Mock()
        out = server.App.start_update(Fake())
        self.assertFalse(out["ok"])
        Fake.updates.start_update.assert_not_called()

    def test_installs_and_asks_the_launcher_to_restart(self):
        self.stamped()
        m = update.Monitor(self.cfg, root=self.tmp)
        st = update.Status(checked=True, available=True, current=SHA_OLD[:7],
                           latest=SHA_NEW[:7], latest_sha=SHA_NEW, reason="behind",
                           notes=["A"])
        m.record(st)
        asked = []
        m.restart_hook = asked.append
        with mock.patch.object(update, "apply",
                               lambda cfg, status, root=None, log=None: {
                                   "ok": True, "restart": True, "message": "Updated."}):
            self.assertTrue(m.start_update()["started"])
            for t in threading.enumerate():
                if t.name == "update-apply":
                    t.join(5)
        self.assertEqual(asked, [SHA_NEW[:7]])
        self.assertTrue(m.update_result["restarting"])
        state = update.read_state(update.state_path(self.cfg))
        self.assertEqual(state["changed"]["items"], ["A"])

    def test_nothing_to_install(self):
        m = update.Monitor(self.cfg, root=self.tmp)
        self.assertFalse(m.start_update()["ok"])


class ReviewFindings(Base):
    """Regression tests for the twelve findings of the independent review."""

    def monitor(self, rev=SHA_OLD, **kw):
        info = {"short": rev[:7], "full": rev, "date": iso(), "git_issue": "", "git_detail": ""}
        with mock.patch.object(update, "identify", lambda root=None: dict(info)):
            return update.Monitor(self.cfg, root=self.tmp, **kw)

    def behind(self):
        return update.Status(checked=True, available=True, current=SHA_OLD[:7],
                             latest=SHA_NEW[:7], latest_sha=SHA_NEW, reason="behind",
                             checked_at=update._now_iso())

    def run_apply(self, m, result):
        with mock.patch.object(update, "apply", lambda cfg, status, root=None, log=None: result):
            self.assertTrue(m.start_update()["started"])
            for t in threading.enumerate():
                if t.name == "update-apply":
                    t.join(5)

    # 1 ------------------------------------------------------------------
    def test_1_a_restart_in_progress_is_not_called_stale(self):
        m = self.monitor()
        m.record(self.behind())
        m.restart_hook = lambda rev: None
        self.run_apply(m, {"ok": True, "restart": True, "message": "Updated."})
        m._disk = (time.monotonic(), SHA_NEW[:7])     # the new files are on disk
        self.assertTrue(m.stale())
        self.cfg.check_updates = False
        snap = m.snapshot()
        self.assertTrue(snap["update_result"]["restarting"])
        self.assertFalse(snap["stale_server"], "the page must wait for the restart")
        self.assertFalse(m.public()["stale_server"])

    def test_1_the_page_tests_restarting_before_stale(self):
        src = (Path(update.__file__).parent / "web" / "js" / "core.js").read_text(encoding="utf-8")
        body = src[src.index("function renderUpdateBanner("):src.index("function wireVersionButtons(")]
        self.assertLess(body.index("info.updating || VER.pending"), body.index("info.stale_server)"))
        self.assertLess(body.index("info.update_result.restarting"), body.index("info.stale_server)"))

    # 2 ------------------------------------------------------------------
    def test_2_a_listener_that_never_answers_is_not_none(self):
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(5)                       # accepts TCP, never speaks HTTP
            port = srv.getsockname()[1]
            info = update.probe_running(port, timeout=0.5)
            self.assertIsNone(info)
            from courseforge import launcher
            self.assertTrue(launcher.port_in_use(port))
            self.assertEqual(update.compare_running(info, "bbbbbbb", port_free=False)["state"],
                             "unknown")

    def test_2_the_launch_loop_is_bounded(self):
        from courseforge import launcher
        fake = mock.MagicMock()
        fake._probe_rounds = 0
        fake.cfg.port = 8765
        for _ in range(launcher.MAX_PROBE_ROUNDS + 2):
            launcher.Launcher._on_running(fake, {"state": "none"})
        self.assertEqual(fake._first_run.call_count, launcher.MAX_PROBE_ROUNDS)
        fake.open_btn.config.assert_called_with(state="disabled")
        fake.replace_btn.pack.assert_not_called()

    def test_2_an_unknown_listener_is_never_offered_a_stop(self):
        from courseforge import launcher
        fake = mock.MagicMock()
        fake.cfg.port = 8765
        launcher.Launcher._on_running(fake, {"state": "unknown"})
        launcher.Launcher._on_running(fake, {"state": "foreign"})
        fake.replace_btn.pack.assert_not_called()
        fake._first_run.assert_not_called()

    # 3 ------------------------------------------------------------------
    def test_3_quitting_during_a_page_update_asks(self):
        from courseforge import launcher
        fake = mock.MagicMock()
        fake.quitting = False
        fake._applying = False
        mon = mock.Mock(updating=True)
        fake._monitor.return_value = mon
        self.assertTrue(launcher.Launcher._install_under_way(fake))
        fake._install_under_way.return_value = True
        with mock.patch.object(launcher.messagebox, "askokcancel", return_value=False) as ask:
            launcher.Launcher.on_close(fake)
        ask.assert_called_once()
        self.assertFalse(fake.quitting, "it stays open while the install runs")

    def test_3_quitting_waits_for_the_install(self):
        src = (Path(update.__file__).parent / "launcher.py").read_text(encoding="utf-8")
        body = src[src.index("def on_close("):src.index("def _install_under_way(")]
        self.assertLess(body.index("self._wait_for_install("), body.index("self.server.shutdown()"))

    def test_3_wait_idle_waits_for_the_lock(self):
        m = self.monitor()
        update.APPLY_LOCK.acquire()
        threading.Timer(0.3, update.APPLY_LOCK.release).start()
        t0 = time.monotonic()
        self.assertTrue(m.wait_idle(5))
        self.assertGreater(time.monotonic() - t0, 0.2)

    # 4 ------------------------------------------------------------------
    def test_4_what_close_the_old_copy_may_do(self):
        from courseforge import launcher
        decide = launcher.replace_decision
        self.assertEqual(decide(42, None, True, False), ("start", None),
                         "the old window was quit: just start")
        self.assertEqual(decide(42, 99, False, True), ("refuse", None),
                         "the pid now holding the port is not the one identified")
        self.assertEqual(decide(42, 42, False, False), ("refuse", None), "not Python")
        self.assertEqual(decide(None, None, False, False), ("refuse", None))
        self.assertEqual(decide(42, 42, False, True), ("kill", 42))
        self.assertEqual(decide(None, 42, False, True), ("kill", 42))
        self.assertEqual(decide(None, os.getpid(), False, True), ("refuse", None))

    # 5 ------------------------------------------------------------------
    def test_5_a_plain_python_web_server_is_not_this_app(self):
        import http.server
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(
            *a, directory=str(self.tmp), **k)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        srv.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        info = update.probe_running(srv.server_address[1], timeout=2)
        self.assertEqual(info, {})
        self.assertEqual(update.compare_running(info, "bbbbbbb")["state"], "foreign")

    def test_5_stopping_a_busy_copy_asks_first(self):
        from courseforge import launcher
        fake = mock.MagicMock()
        fake._old_copy = {"state": "older", "busy": 2}
        with mock.patch.object(launcher, "port_in_use", return_value=True), \
                mock.patch.object(launcher.messagebox, "askokcancel", return_value=False) as ask:
            launcher.Launcher.replace_old_copy(fake)
        self.assertIn("2 jobs", ask.call_args[0][1])
        fake.replace_btn.config.assert_not_called()

    def test_5_the_version_answer_names_the_app_and_says_busy(self):
        m = self.monitor()
        m.busy = lambda: 3
        self.assertEqual(m.public()["app"], update.APP_NAME)
        self.assertEqual(m.public()["busy"], 3)

    # 6 ------------------------------------------------------------------
    def test_6_no_new_work_while_updating(self):
        from courseforge import server
        jobs = server.Jobs()
        m = self.monitor()
        jobs.gate = m.blocks_jobs
        self.assertEqual(m.blocks_jobs(), "")
        ran = []
        m.updating = True
        job = jobs.start("x", lambda sink: ran.append(1) or {})
        self.assertEqual(jobs.get(job)["state"], "error")
        self.assertIn("installing an update", jobs.get(job)["error"])
        m.updating = False
        m.restart_pending = True
        self.assertEqual(jobs.get(jobs.start("y", lambda sink: ran.append(1) or {}))["state"],
                         "error")
        self.assertEqual(ran, [], "refused work never runs")
        self.assertEqual(jobs.count_running(), 0)

    def test_6_a_job_running_at_restart_time_stops_the_restart(self):
        m = self.monitor()
        m.record(self.behind())
        asked = []
        m.restart_hook = asked.append
        m.busy = lambda: 1
        self.run_apply(m, {"ok": True, "restart": True, "message": "Updated."})
        self.assertEqual(asked, [])
        self.assertFalse(m.update_result["restarting"])
        self.assertIn("still running", m.update_result["message"])
        self.assertEqual(m.blocks_jobs(), "", "work may start again")

    # 8 ------------------------------------------------------------------
    def test_8_one_install_at_a_time(self):
        from courseforge import server
        update.APPLY_LOCK.acquire()
        try:
            out = update.apply(self.cfg, self.behind(), root=self.tmp)
            self.assertFalse(out["ok"])
            self.assertIn("already being installed", out["message"])
            m = self.monitor()
            m.record(self.behind())
            self.assertFalse(m.start_update()["ok"])

            class Fake:
                jobs = server.Jobs()
                updates = mock.Mock()
            self.assertFalse(server.App.start_update(Fake())["ok"])
            Fake.updates.start_update.assert_not_called()
        finally:
            update.APPLY_LOCK.release()
        self.assertFalse(update.applying())

    # 9 ------------------------------------------------------------------
    def test_9_an_old_remembered_answer_is_not_presented_as_current(self):
        m = self.monitor()
        old = update.Status(checked=True, reason="current", current=SHA_OLD[:7],
                            checked_at=iso(days_ago=2))
        m.record(old)
        again = self.monitor()
        with mock.patch.object(again, "maybe_check", lambda force=False: False):
            snap = again.snapshot()
        self.assertNotEqual(snap["check"]["state"], "current")
        self.assertEqual(snap["check"]["last_ok"], old.checked_at)
        again.record(None, launch={"reason": "launch_timeout"})
        with mock.patch.object(again, "maybe_check", lambda force=False: False):
            snap = again.snapshot()
        self.assertEqual(snap["check"]["state"], "problem")

    def test_9_a_recent_remembered_answer_still_counts(self):
        m = self.monitor()
        m.record(update.Status(checked=True, reason="current", current=SHA_OLD[:7],
                               checked_at=update._now_iso()))
        again = self.monitor()
        with mock.patch.object(again, "maybe_check", lambda force=False: False):
            self.assertEqual(again.snapshot()["check"]["state"], "current")

    # 10 -----------------------------------------------------------------
    def test_10_the_rate_limit_is_waited_out(self):
        m = self.monitor()
        later = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
        m.record(update.Status(error="limit", reason="rate_limited", retry_after=later))
        m._asked -= update.Monitor.PROBLEM_RETRY_S + 5
        self.assertFalse(m.due(), "not before GitHub's limit lifts")
        self.assertFalse(m.maybe_check(force=True))
        earlier = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        m.record(update.Status(error="limit", reason="rate_limited", retry_after=earlier))
        m._asked -= update.Monitor.PROBLEM_RETRY_S + 5
        self.assertTrue(m.due())

    # 12 -----------------------------------------------------------------
    def test_12_past_250_commits_the_list_is_labelled_and_the_date_is_the_heads(self):
        self.stamped()
        old = [commit(f"Old change {i}", days_ago=60) for i in range(250)]
        head_date = iso()
        self.serve(github(compare={"ahead_by": 300, "commits": old}, head_date=head_date))
        status = self.run_check()
        self.assertEqual(status.behind, 300)
        self.assertTrue(status.notes_partial)
        self.assertEqual(status.latest_date, head_date)
        self.assertIn("the newest from today", update.explain(status)["behind_text"])
        got = update._compare(update.ALLOWED_REPO, SHA_OLD, SHA_NEW, "")
        self.assertTrue(got["partial"])
        self.assertEqual(got["newest_date"], "")
        update.remember_changes(update.state_path(self.cfg), status)
        self.assertTrue(update.read_state(update.state_path(self.cfg))["changed"]["partial"])

    def test_12_the_page_labels_a_partial_list(self):
        src = (Path(update.__file__).parent / "web" / "js" / "core.js").read_text(encoding="utf-8")
        self.assertIn("ch.partial", src)


class TheVersionRoute(unittest.TestCase):
    """GET /api/version answers without the page key (a launcher asks it, and a
    page waiting out a restart asks it), but only on this machine's address."""

    def setUp(self):
        from courseforge.config import Config
        from courseforge import server
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        path = self.tmp / "config.json"
        path.write_text(json.dumps({
            "data_dir": str(self.tmp / "data"), "port": self.port,
            "check_updates": False, "state_to_canvas": False,
            "audit_to_canvas": False, "humanize_auto_update": False}), encoding="utf-8")
        self.srv, self.app = server.build_server(Config.load(path))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        for name in ("state_sync", "audit_sync"):
            obj = getattr(self.app, name, None)
            if obj is not None and hasattr(obj, "close"):
                self.addCleanup(obj.close)

    def get(self, path, host=None, method="GET", key=False):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if key:
            headers["X-Studio-Key"] = self.app.studio_key
        if method == "POST":
            headers.update({"Content-Type": "application/json",
                            "Origin": f"http://127.0.0.1:{self.port}"})
        conn.request(method, path, body=b"{}" if method == "POST" else None,
                     headers=headers)
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, json.loads(body.decode("utf-8") or "{}")

    def test_open_on_this_machine(self):
        code, body = self.get("/api/version")
        self.assertEqual(code, 200)
        self.assertEqual(body["app"], update.APP_NAME)
        self.assertIn("boot", body)
        self.assertIn("revision", body)
        self.assertEqual(update.probe_running(self.port)["boot"], body["boot"])

    def test_a_caller_without_the_key_gets_only_what_it_needs(self):
        """No install folder, no pid, no check detail without the page key."""
        _code, body = self.get("/api/version")
        self.assertEqual(set(body), {"app", "version", "revision", "boot",
                                     "stale_server", "updating", "busy"})

    def test_the_page_gets_the_full_answer(self):
        code, body = self.get("/api/version", key=True)
        self.assertEqual(code, 200)
        self.assertTrue(body["label"].startswith("Version "))
        self.assertEqual(body["check"]["state"], "off")
        self.assertIn("install_dir", body)
        self.assertNotIn("pid", body)

    def test_refresh_without_the_key_is_ignored(self):
        """Finding 11: a website cannot force a GitHub check through an <img>."""
        seen = []
        self.app.updates.cfg.check_updates = True
        with mock.patch.object(self.app.updates, "maybe_check",
                               lambda force=False: seen.append(force) or False):
            self.get("/api/version?refresh=1")
            self.assertEqual(seen, [], "a keyless call does not check at all")
            self.get("/api/version?refresh=1", key=True)
        self.assertEqual(seen, [True])

    def test_health_names_the_app_for_older_launchers(self):
        code, body = self.get("/api/health")
        self.assertEqual(body.get("app"), update.APP_NAME)

    def test_not_for_another_website(self):
        code, _ = self.get("/api/version", host="evil.example:80")
        self.assertEqual(code, 403)

    def test_updating_still_needs_the_page_key(self):
        code, _ = self.get("/api/version/update", method="POST")
        self.assertEqual(code, 403)


if __name__ == "__main__":
    unittest.main()
