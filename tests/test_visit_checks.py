"""More checks: unused files, videos, links, out-of-date text.

No network: the link fetcher is stubbed, and the real one is only ever handed
addresses it must refuse before it connects.
"""
import re
import shutil
import socket
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from courseforge.config import Config
from courseforge.visit import checks, core

REPO = Path(__file__).resolve().parent.parent
PUBLIC = "93.184.216.34"

PAGES = [
    {"kind": "page", "id": "start", "key": "page_start", "title": "Start Here",
     "url": "https://canvas.test/courses/101/pages/start",
     "body": ('<p>Welcome to Fall 2026. Last year this was Fall 2023.</p>'
              '<p>Read <a href="/courses/101/files/11/download">the syllabus PDF</a>.</p>'
              '<p>Old link: <a href="/courses/101/files/99">old notes</a></p>'
              '<p><a href="https://good.example.org/a">A good site</a> and '
              '<a href="https://gone.example.org/b">A gone site</a> and '
              '<a href="https://shy.example.org/c">A shy site</a></p>'
              '<p><a href="http://127.0.0.1/admin">Local</a></p>'
              '<p><a href="mailto:x@y.edu">mail</a> <a href="#top">top</a></p>')},
    {"kind": "page", "id": "week-1", "key": "page_week-1", "title": "Week 1",
     "url": "https://canvas.test/courses/101/pages/week-1",
     "body": ('<iframe title="Lecture 1" src="https://www.youtube.com/embed/abc"></iframe>'
              '<p><a href="https://youtu.be/xyz">Short clip</a></p>'
              '<iframe src="https://player.vimeo.com/video/1"></iframe>'
              '<iframe src="/courses/101/external_tools/retrieve?url=https%3A%2F%2Fx.kaltura.com%2Fbrowseandembed"></iframe>'
              '<iframe src="https://school.hosted.panopto.com/Panopto/Pages/Embed.aspx?id=1"></iframe>'
              '<a class="instructure_inline_media_comment video_comment" id="media_comment_0_a" '
              'href="/media_objects/0_a">media</a>'
              '<iframe src="/media_attachments_iframe/12?type=video"></iframe>'
              '<video src="https://cdn.example.org/v1.mp4"><track kind="captions" src="v1.vtt"></video>'
              '<video src="https://cdn.example.org/v2.mp4"></video>'
              '<p><a href="https://files.example.org/talk.mov?x=1">Talk</a></p>'
              '<p><a href="https://example.org/notes.pdf">Notes</a></p>')},
    {"kind": "syllabus", "id": "101", "key": "syllabus", "title": "Syllabus",
     "url": "https://canvas.test/courses/101/assignments/syllabus",
     "body": ('<h2>Contact</h2><p>Email: prof.rivers@college.edu</p>'
              '<p>Office hours: Tuesdays 2 to 4 in room 210.</p>'
              '<p>Midterm on October 3, 2024 in class.</p>'
              '<p>Retrieved March 3, 2019, from the handbook.</p>'
              '<p>Spring 2027 registration opens in November.</p>'
              '<p>Final exam December 10, 2026.</p>'
              '<p>Write to someone@example.com for help.</p>')},
]

FILES = [
    {"id": 11, "display_name": "Syllabus.pdf", "folder_id": 1, "size": 1000, "content-type": "application/pdf"},
    {"id": 12, "display_name": "intro.mp4", "folder_id": 1, "size": 5000, "content-type": "video/mp4"},
    {"id": 13, "display_name": "Week 2 slides.pptx", "folder_id": 2, "size": 3000,
     "content-type": "application/vnd.openxmlformats-officedocument.presentationml.presentation"},
    {"id": 14, "display_name": "Old lecture.ppt", "folder_id": 2, "size": 9000,
     "content-type": "application/vnd.ms-powerpoint"},
    {"id": 15, "display_name": "Unused.pdf", "folder_id": 2, "size": 2000, "content-type": "application/pdf"},
    {"id": 16, "display_name": "logo.png", "folder_id": 1, "size": 100, "content-type": "image/png"},
]

WRITE_WORDS = ("update", "create", "delete", "upload", "write", "add_", "set_", "put", "post",
               "push", "remove", "publish", "move", "copy", "import")


class ReadOnlyCanvas:
    """Answers the four reads; any write-like call fails the test."""

    def __init__(self, test):
        self.test = test
        self.base = "https://canvas.test"
        self.calls = []

    def iter_content_bodies(self, cid):
        self.calls.append("iter_content_bodies")
        yield from (dict(p) for p in PAGES)

    def modules(self, cid, include_items=False):
        self.calls.append("modules")
        return [{"id": 1, "name": "Week 2", "items": [
            {"id": 5, "type": "File", "content_id": 13, "title": "Week 2 slides"},
            {"id": 6, "type": "Page", "page_url": "week-1"}]}]

    def course_files(self, cid):
        self.calls.append("course_files")
        return [dict(f) for f in FILES]

    def course_folders(self, cid):
        self.calls.append("course_folders")
        return [{"id": 1, "full_name": "course files"}, {"id": 2, "full_name": "course files/Week 2"}]

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if any(w in name.lower() for w in WRITE_WORDS):
            def refuse(*a, **k):
                self.test.fail(f"the checks called {name} on Canvas")
            return refuse
        raise AttributeError(name)


class FakeApp:
    def __init__(self, root, content, term_label="Fall 2026"):
        self.root, self.content = Path(root), content
        self.cfg = Config.load(REPO / "config.example.json")
        self.cfg.base_url = "https://canvas.test"
        self.term_label = term_label

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def courses(self):
        return [{"id": 101, "name": "CPT 1113", "term_label": self.term_label}]


def stub_fetch(seen=None):
    answers = {"good.example.org": 200, "gone.example.org": 404, "shy.example.org": 403}

    def fetch(method, url, ip):
        if seen is not None:
            seen.append((method, url, ip))
        host = re.match(r"https?://([^/]+)", url).group(1)
        return answers.get(host, 200), ""
    return fetch


def public(host, port):
    return [PUBLIC]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-checks-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = ReadOnlyCanvas(self)
        self.app = FakeApp(self.tmp / "data", self.canvas)
        p = mock.patch.object(checks, "_resolve", public)
        p.start()
        self.addCleanup(p.stop)

    def run_checks(self, seen=None):
        return checks.run(self.app, "101", fetch=stub_fetch(seen), today=date(2026, 12, 14))


class UnusedFiles(Base):
    def test_linked_from_a_page_or_a_module_is_used_and_the_rest_is_grouped(self):
        st = self.run_checks()
        groups = {g["id"]: [f["name"] for f in g["files"]] for g in st["unused"]["groups"]}
        names = [n for v in groups.values() for n in v]
        self.assertNotIn("Syllabus.pdf", names)            # linked from a page
        self.assertNotIn("Week 2 slides.pptx", names)      # in a module
        self.assertNotIn("intro.mp4", names)               # a media_attachments embed
        self.assertEqual(groups["old"], ["Old lecture.ppt"])
        self.assertEqual(groups["pdf"], ["Unused.pdf"])
        self.assertEqual(groups["other"], ["logo.png"])
        self.assertEqual([g["id"] for g in st["unused"]["groups"]], ["old", "pdf", "other"])
        old = st["unused"]["groups"][0]
        self.assertEqual(old["files"][0]["folder"], "Week 2")
        self.assertEqual(st["counts"]["unused"], 3)
        self.assertEqual(st["counts"]["unused_bytes"], 11100)

    def test_set_aside_takes_a_file_off_the_count_here_only(self):
        self.run_checks()
        st = checks.mark(self.app, "101", "file", "14", True)
        self.assertEqual(st["counts"]["unused"], 2)
        self.assertTrue(st["unused"]["groups"][0]["files"][0]["set_aside"])
        st = checks.mark(self.app, "101", "file", "14", False)
        self.assertEqual(st["counts"]["unused"], 3)
        with self.assertRaises(ValueError):
            checks.mark(self.app, "101", "file", "11", True)   # it is used; not on the list


class Videos(Base):
    def test_each_provider_is_found_with_its_page(self):
        st = self.run_checks()
        kinds = sorted(v["provider"] for v in st["videos"])
        self.assertEqual(kinds, sorted([
            "YouTube", "YouTube", "Vimeo", "Kaltura", "Panopto", "Canvas media", "Canvas media",
            "Video in the page", "Video in the page", "Video file"]))
        yt = next(v for v in st["videos"] if v["video_url"].startswith("https://www.youtube.com"))
        self.assertEqual(yt["title"], "Week 1")
        self.assertEqual(yt["page_url"], "https://canvas.test/courses/101/pages/week-1")
        self.assertEqual(yt["text"], "Lecture 1")
        self.assertFalse(any(v["provider"] == "Video file" and "notes.pdf" in v["video_url"]
                             for v in st["videos"]))

    def test_only_a_captions_track_counts_as_captions(self):
        st = self.run_checks()
        tags = [v for v in st["videos"] if v["provider"] == "Video in the page"]
        self.assertEqual(sorted(v["captions_track"] for v in tags), [False, True])
        self.assertEqual(st["counts"]["videos"], len(st["videos"]) - 1)
        vid = next(v for v in st["videos"] if not v["captions_track"])
        st = checks.mark(self.app, "101", "video", vid["id"], True)
        self.assertEqual(st["counts"]["videos"], len(st["videos"]) - 2)
        self.assertTrue(next(v for v in st["videos"] if v["id"] == vid["id"])["confirmed"])

    def test_provider_names(self):
        self.assertEqual(checks.provider("https://youtu.be/x"), "YouTube")
        self.assertEqual(checks.provider("//www.youtube-nocookie.com/embed/x"), "YouTube")
        self.assertEqual(checks.provider("https://vimeo.com/1"), "Vimeo")
        self.assertEqual(checks.provider("https://cdn.example.org/a.webm?x=1"), "Video file")
        self.assertEqual(checks.provider("https://notyoutube.com/x"), "")
        self.assertEqual(checks.provider("https://example.org/page"), "")


class Links(Base):
    def test_results_are_grouped_by_page_with_the_link_text(self):
        seen = []
        st = self.run_checks(seen)
        lc = st["links"]["counts"]
        self.assertEqual(lc["broken"], 1)
        self.assertEqual(lc["gone"], 1)
        start = next(p for p in st["links"]["pages"] if p["key"] == "page_start")
        by = {l["text"]: l for l in start["links"]}
        self.assertEqual(by["A gone site"]["status"], "broken")
        self.assertEqual(by["A shy site"]["status"], "unchecked")
        self.assertIn("by hand", by["A shy site"]["reason"])
        self.assertEqual(by["old notes"]["status"], "gone")
        self.assertTrue(by["Local"]["blocked"])
        self.assertNotIn("A good site", by)
        self.assertNotIn("the syllabus PDF", by)
        tried = {u for _m, u, _ip in seen}
        self.assertFalse(any("127.0.0.1" in u or "canvas.test" in u or u.startswith("/")
                             for u in tried), tried)
        self.assertTrue(all(ip == PUBLIC for _m, _u, ip in seen))

    def test_classification(self):
        cases = {200: "works", 204: "works", 404: "broken", 410: "broken", 500: "broken",
                 503: "broken", 401: "unchecked", 403: "unchecked", 405: "unchecked", 429: "unchecked"}
        for code, want in cases.items():
            got = checks.check_url("https://site.example.org/", fetch=lambda m, u, ip, c=code: (c, ""))
            self.assertEqual(got["status"], want, code)

    def test_head_refused_falls_back_to_get(self):
        calls = []

        def fetch(method, url, ip):
            calls.append(method)
            return (405, "") if method == "HEAD" else (200, "")
        self.assertEqual(checks.check_url("https://a.example.org/", fetch)["status"], "works")
        self.assertEqual(calls, ["HEAD", "GET"])

    def test_network_failures(self):
        def boom(exc):
            def fetch(method, url, ip):
                raise exc
            return fetch
        self.assertEqual(checks.check_url("https://a.example.org/", boom(ConnectionRefusedError()))["status"],
                         "broken")
        self.assertEqual(checks.check_url("https://a.example.org/", boom(TimeoutError()))["status"],
                         "unchecked")
        with mock.patch.object(checks, "_resolve", side_effect=socket.gaierror("no such name")):
            self.assertEqual(checks.check_url("https://nowhere.example.org/", boom(AssertionError()))["status"],
                             "broken")

    def test_local_and_private_addresses_are_never_requested(self):
        def never(method, url, ip):
            self.fail(f"requested {url}")
        for url in ("http://127.0.0.1/", "http://localhost:8000/", "http://10.1.2.3/",
                    "http://192.168.0.1/", "http://169.254.169.254/latest/meta-data",
                    "http://[::1]/", "http://0.0.0.0/", "http://printer.localhost/"):
            got = checks.check_url(url, never)
            self.assertEqual(got["status"], "unchecked", url)
            self.assertTrue(got.get("blocked"), url)
        with mock.patch.object(checks, "_resolve", lambda h, p: ["172.16.5.5"]):
            self.assertTrue(checks.check_url("https://intranet.example.org/", never).get("blocked"))

    def test_a_redirect_to_a_private_address_is_refused(self):
        def fetch(method, url, ip):
            if "public" in url:
                return 302, "http://10.0.0.8/inside"
            self.fail(f"followed the redirect to {url}")
        self.assertTrue(checks.check_url("https://public.example.org/", fetch).get("blocked"))

    def test_other_schemes_are_not_followed(self):
        def fetch(method, url, ip):
            return 301, "ftp://files.example.org/x"
        got = checks.check_url("https://a.example.org/", fetch)
        self.assertEqual(got["status"], "unchecked")

    def test_only_a_plain_user_agent_goes_out(self):
        sent = {}

        class Conn:
            def __init__(self, host, port, ip, timeout):
                sent.update(host=host, ip=ip, timeout=timeout)

            def request(self, method, path, headers=None):
                sent.update(method=method, path=path, headers=headers)

            def getresponse(self):
                class R:
                    status = 200

                    def getheader(self, name):
                        return None
                return R()

            def close(self):
                pass
        with mock.patch.object(checks, "_PinnedHTTPS", Conn):
            self.assertEqual(checks._fetch("HEAD", "https://a.example.org/x y?q=1", PUBLIC), (200, ""))
        self.assertEqual(sent["headers"], {"User-Agent": "CourseForge-Design link check", "Accept": "*/*"})
        self.assertEqual(sent["ip"], PUBLIC)
        self.assertEqual(sent["timeout"], 8)
        self.assertEqual(sent["path"], "/x%20y?q=1")
        src = (REPO / "courseforge" / "visit" / "checks.py").read_text(encoding="utf-8")
        for word in ("Authorization", "Cookie", "urlopen", "app.content.get", "_open_url"):
            self.assertNotIn(word, src, word)

    def test_stop_keeps_what_was_checked(self):
        class Log:
            stopped = False

            def __call__(self, *a, **k):
                pass

            def item(self, *a, **k):
                pass
        log = Log()

        def fetch(method, url, ip):
            log.stopped = True
            return 200, ""
        st = checks.run(self.app, "101", log=log, fetch=fetch, today=date(2026, 12, 14))
        self.assertTrue(st["stopped"])
        self.assertGreater(st["links"]["counts"]["not_tried"] + st["links"]["counts"]["works"], 0)


class OutOfDate(Base):
    def test_earlier_terms_and_dates_are_flagged_and_the_current_term_is_not(self):
        st = self.run_checks()
        found = [(d["kind"], d["match"]) for d in st["dated"]]
        self.assertIn(("term", "Fall 2023"), found)
        self.assertNotIn(("term", "Fall 2026"), found)
        self.assertNotIn(("term", "Spring 2027"), found)
        self.assertIn(("date", "October 3, 2024"), found)
        self.assertNotIn(("date", "March 3, 2019"), found)     # a citation
        self.assertNotIn(("date", "December 10, 2026"), found)
        self.assertIn(("email", "prof.rivers@college.edu"), found)
        self.assertNotIn(("email", "someone@example.com"), found)
        self.assertIn(("office", "Office hours"), found)
        term = next(d for d in st["dated"] if d["match"] == "Fall 2023")
        self.assertEqual(term["title"], "Start Here")
        self.assertIn("Last year this was", term["before"])
        self.assertEqual(st["term"], "Fall 2026")

    def test_the_course_term_decides_what_is_current(self):
        self.app.term_label = "Fall 2023"
        st = self.run_checks()
        self.assertNotIn("Fall 2023", [d["match"] for d in st["dated"]])

    def test_this_is_fine_takes_it_off_the_list(self):
        st = self.run_checks()
        n = st["counts"]["dated"]
        st = checks.mark(self.app, "101", "dated", st["dated"][0]["id"], True)
        self.assertEqual(st["counts"]["dated"], n - 1)
        self.assertTrue(st["dated"][0]["dismissed"])

    def test_a_plain_year_or_a_season_word_alone_is_not_flagged(self):
        item = {"key": "k", "title": "T", "url": ""}
        lines = ["Founded in 2019, the lab grew.", "Leaves fall in autumn.", "See chapter 2023."]
        self.assertEqual(checks.find_dated(item, lines, (2026, 3, "Fall 2026"), date(2026, 12, 1)), [])


class ReportCardAndSummary(Base):
    def test_nothing_is_added_before_the_checks_run(self):
        self.assertEqual(checks.card_extra(self.app, "101"), {})
        self.assertIsNone(checks.summary_extra(self.app, "101", {}))

    def test_start_here_lines_and_also_found(self):
        self.run_checks()
        got = checks.card_extra(self.app, "101")
        texts = [f["text"] for f in got["first"]]
        self.assertIn("2 links do not work", texts)
        self.assertIn("3 files nothing links to", texts)
        self.assertTrue(any(t.endswith("videos to check for captions") for t in texts))
        self.assertTrue(all(f["href"] == "#/c/101/visit/checks" for f in got["first"]))
        self.assertEqual(got["checks"]["broken"], 2)
        s = checks.summary_extra(self.app, "101", {})
        self.assertEqual(s["title"], "Also found")
        self.assertTrue(any(l.startswith("3 files nothing links to (") for l in s["lines"]))
        self.assertTrue(any("by hand" in l for l in s["lines"]))

    def test_the_hooks_are_plugged_in_and_never_call_canvas(self):
        self.assertIn(checks.card_extra, core.CARD_EXTRAS)
        self.assertIn(checks.summary_extra, core.SUMMARY_EXTRAS)
        self.run_checks()
        self.canvas.calls.clear()
        checks.card_extra(self.app, "101")
        checks.summary_extra(self.app, "101", {})
        self.assertEqual(self.canvas.calls, [])


class NothingWritesToCanvas(Base):
    def test_a_full_run_only_reads(self):
        self.run_checks()
        self.assertEqual(sorted(set(self.canvas.calls)),
                         ["course_files", "course_folders", "iter_content_bodies", "modules"])

    def test_the_source_has_no_write_or_gate(self):
        src = (REPO / "courseforge" / "visit" / "checks.py").read_text(encoding="utf-8")
        for call in ("upload_course_file", "write_content_body", "update_page", "_gate(",
                     "add_module_item", "set_file_hidden", "delete_", "ledger.record"):
            self.assertNotIn(call, src, call)


class TheScreenIsWiredIn(unittest.TestCase):
    def setUp(self):
        self.js = (REPO / "courseforge" / "web" / "js" / "visit_checks.js").read_text(encoding="utf-8")

    def test_the_tab_and_its_routes(self):
        from courseforge import routing
        from courseforge.visit import routes  # noqa: F401  (registers them)
        self.assertIn("id: 'checks', label: 'More checks'", self.js)
        have = {(r.method, r.pattern) for r in routing.ROUTER.routes}
        self.assertIn(("GET", "/api/visit/{cid}/checks"), have)
        for tail in re.findall(r"base\(cid\) \+ '(/[a-z/]+)", self.js):
            self.assertIn(("POST", "/api/visit/{cid}/checks" + tail), have, tail)

    def test_new_tabs_open_safely(self):
        for m in re.finditer(r'target="_blank"[^>]*', self.js):
            self.assertIn('rel="noopener', m.group(0))
        self.assertNotIn("innerHTML = st.", self.js)


if __name__ == "__main__":
    unittest.main(verbosity=2)
