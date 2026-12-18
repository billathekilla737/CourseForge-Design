"""Fetch and scan says WHY a file did not come down, keeps what did, and retries the rest.

Run:  python -m unittest tests.test_fetch_errors

Seen live: "Fetch and scan" could not pull a course's PowerPoints and PDFs and
the screen did not say why. It was either the room's Wi-Fi or a Canvas
permission change. Every failure now lands in one of four classes, each with a
sentence an instructor can read and a detail line for IT:

  denied   401/403, a locked or hidden file, Canvas's sign-in page instead of the file
  network  timeout, DNS, refused, reset, TLS, proxy
  file     gone since listed, empty, cut short, not what its name says, too big
  busy     429, 5xx, Canvas's rate limit

Nothing here touches a network: Canvas is a fake, and the one test of the real
download code stands in for the socket.
"""
import io
import os
import shutil
import socket
import ssl
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from courseforge import canvas_files  # noqa: E402
from courseforge.canvas import CanvasError, CanvasUnreachable  # noqa: E402
from courseforge.canvas_files import DownloadError, classify_failure  # noqa: E402

PDF_BYTES = b"%PDF-1.4\n" + b"x" * 40


def http_error(code, url="https://canvas.example.edu/files/9/download?verifier=SECRET"):
    return urllib.error.HTTPError(url, code, "nope", Message(), io.BytesIO(b""))


# ------------------------------------------------------------- the fakes

class FakeStore:
    def courses(self):
        return [{"id": "101", "name": "BIO 1134 Biology I"}]


class FakeContent:
    """Files keyed by url. `fail` maps a url to the exception its download
    raises; `list_error` makes the course file list itself fail."""

    def __init__(self, files, payload=PDF_BYTES):
        self.files = files
        self.payload = payload
        self.fail = {}
        self.list_error = None
        self.downloads = []

    def course_files(self, cid):
        if self.list_error is not None:
            raise self.list_error
        return [dict(f) for f in self.files]

    def course_folders(self, cid):
        return [{"id": 7, "full_name": "course files"}]

    def download_file(self, url, dest, expect_size=None):
        self.downloads.append(url)
        if url in self.fail:
            raise self.fail[url]
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = self.payload(url) if callable(self.payload) else self.payload
        dest.write_bytes(data)
        return dest


class FakeCfg:
    base_url = "https://canvas.example.edu"
    pdf_jobs = 1
    tesseract_path = verapdf_path = java_path = ""
    canvas_hosts = None


class FakeApp:
    def __init__(self, root, content):
        self.root = Path(root)
        self.content = content
        self.store = FakeStore()
        self.cfg = FakeCfg()

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p


def canvas_file(fid, name, size=len(PDF_BYTES), **extra):
    return {"id": fid, "display_name": name, "folder_id": 7, "size": size,
            "url": f"https://files.example.edu/{fid}?verifier=SECRET",
            "content-type": "", **extra}


def no_jargon(test, sentence):
    """A sentence an instructor reads: no exception names, no traces, no secrets."""
    for word in ("Error", "Exception", "Traceback", "HTTP", "verifier", "SECRET", "errno"):
        test.assertNotIn(word, sentence)


# ---------------------------------------------------------- classification

class EachClassHasItsSentence(unittest.TestCase):
    def test_not_allowed_on_the_list_names_the_files_area(self):
        f = classify_failure(CanvasError(403, "https://canvas.example.edu/api/v1/courses/12/files"), "list")
        self.assertEqual(f["cls"], "denied")
        self.assertIn("Files area", f["sentence"])
        self.assertEqual(f["detail"], "HTTP 403 from /api/v1/courses/12/files")
        no_jargon(self, f["sentence"])

    def test_not_allowed_on_one_file_names_the_file(self):
        # (A CanvasError 401 is the app's token, not the file: see test_2 below.)
        for exc in (http_error(403), http_error(401), CanvasError(403, "https://canvas.example.edu/files/9")):
            f = classify_failure(exc, "file")
            self.assertEqual(f["cls"], "denied", exc)
            self.assertIn("download this file", f["sentence"])
            self.assertIn("locked", f["sentence"])
            no_jargon(self, f["sentence"])

    def test_the_detail_never_carries_the_download_verifier(self):
        f = classify_failure(http_error(403), "file")
        self.assertEqual(f["detail"], "HTTP 403 from /files/9/download")

    def test_the_network_says_the_course_is_fine(self):
        for exc in (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")),
                    urllib.error.URLError(ConnectionRefusedError(10061, "refused")),
                    urllib.error.URLError(ssl.SSLError("bad handshake")),
                    urllib.error.URLError(OSError("Tunnel connection failed: 407")),
                    TimeoutError("timed out"), ConnectionResetError(10054, "reset"),
                    CanvasUnreachable("https://canvas.example.edu/api/v1/courses/1/files",
                                      urllib.error.URLError(TimeoutError()))):
            f = classify_failure(exc, "list")
            self.assertEqual(f["cls"], "network", exc)
            self.assertIn("could not reach Canvas", f["sentence"])
            self.assertIn("nothing is wrong with the course", f["sentence"])
            no_jargon(self, f["sentence"])
        dns = classify_failure(urllib.error.URLError(socket.gaierror(11001, "x")), "file",
                               url="https://canvas.example.edu/files/1")
        self.assertIn("DNS", dns["detail"])
        self.assertIn("canvas.example.edu", dns["detail"])

    def test_canvas_busy_says_try_again_in_a_minute(self):
        for exc in (CanvasError(429, "u"), CanvasError(503, "u"), http_error(500),
                    CanvasError(403, "u", "403 Forbidden (Rate Limit Exceeded)")):
            f = classify_failure(exc, "file")
            self.assertEqual(f["cls"], "busy", exc)
            self.assertIn("Try again in a minute", f["sentence"])

    def test_the_file_reasons(self):
        cases = {
            http_error(404): "no longer in Canvas",
            DownloadError("file", "empty", "Canvas sent 0 bytes"): "empty file",
            DownloadError("file", "short", "got 3 bytes, expected 9"): "stopped before",
            DownloadError("file", "not_type", "not a zip"): "not really a PowerPoint file",
            DownloadError("file", "too_large", "big"): "too large",
            ValueError("File is not a zip file"): "could not be opened",
        }
        for exc, words in cases.items():
            f = classify_failure(exc, "file", ".pptx")
            self.assertEqual(f["cls"], "file", exc)
            self.assertIn(words, f["sentence"])
            no_jargon(self, f["sentence"])

    def test_an_odd_exception_is_never_the_sentence(self):
        f = classify_failure(KeyError("url"), "file", ".pdf")
        self.assertEqual(f["cls"], "file")
        no_jargon(self, f["sentence"])
        self.assertIn("KeyError", f["detail"], "the technical line keeps it for IT")


# ---------------------------------------------- the real download, no socket

class _Resp:
    def __init__(self, data, length=None):
        self._b = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def read(self, n=-1):
        return self._b.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class StubFiles(canvas_files.FilesOps):
    base = "https://canvas.example.edu"
    scope = "content"
    timeout = 5

    def __init__(self, answer):
        self.answer = answer
        self.opened = 0

    def _open_url(self, url, use_token, timeout, cookies=None):
        self.opened += 1
        if isinstance(self.answer, BaseException):
            raise self.answer
        return _Resp(*self.answer) if isinstance(self.answer, tuple) else _Resp(self.answer)


class RealDownloadSaysWhy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-dl-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.url = "https://files.example.edu/1?verifier=SECRET"

    def fail(self, answer, name="original.pdf", size=None):
        dest = self.tmp / name
        with self.assertRaises(DownloadError) as cm:
            StubFiles(answer).download_file(self.url, dest, expect_size=size)
        self.assertFalse(dest.exists(), "a failed download left a file behind")
        self.assertFalse(dest.with_name(dest.name + ".part").exists())
        return cm.exception

    def test_a_good_pdf_comes_down(self):
        dest = StubFiles(PDF_BYTES).download_file(self.url, self.tmp / "original.pdf", len(PDF_BYTES))
        self.assertEqual(dest.read_bytes(), PDF_BYTES)

    def test_canvas_sign_in_page_is_a_permission_problem(self):
        e = self.fail(b"<!DOCTYPE html><html><title>Log In to Canvas</title></html>")
        self.assertEqual((e.cls, e.reason), ("denied", "login_page"))

    def test_not_really_a_pdf_or_a_pptx(self):
        self.assertEqual(self.fail(b"PK\x03\x04 a zip").reason, "not_type")
        self.assertEqual(self.fail(b"%PDF-1.4 not a zip", name="original.pptx").reason, "not_type")

    def test_empty_and_cut_short(self):
        self.assertEqual(self.fail(b"").reason, "empty")
        self.assertEqual(self.fail(PDF_BYTES, size=len(PDF_BYTES) + 100).reason, "short")

    def test_too_large_is_refused_before_downloading(self):
        stub = StubFiles(PDF_BYTES)
        with self.assertRaises(DownloadError) as cm:
            stub.download_file(self.url, self.tmp / "original.pdf", canvas_files.FILE_LIMIT + 1)
        self.assertEqual(cm.exception.reason, "too_large")
        self.assertEqual(stub.opened, 0)

    def test_network_and_http(self):
        self.assertEqual(self.fail(urllib.error.URLError(TimeoutError())).cls, "network")
        self.assertEqual(self.fail(http_error(403, self.url)).cls, "denied")
        self.assertNotIn("SECRET", self.fail(http_error(403, self.url)).detail)

    def test_no_link_means_locked_or_hidden(self):
        with self.assertRaises(DownloadError) as cm:
            StubFiles(PDF_BYTES).download_file("", self.tmp / "original.pdf")
        self.assertEqual(cm.exception.cls, "denied")


# ------------------------------------------------------------------ PDFs

class PdfFetch(unittest.TestCase):
    def setUp(self):
        try:
            from courseforge.pdf import course_pdfs
        except ImportError as exc:  # pragma: no cover - the PDF engine is not installed
            self.skipTest(f"PDF engine not installed: {exc}")
        self.core = course_pdfs
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-fetch-pdf-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.files = [canvas_file(1, "Syllabus.pdf"), canvas_file(2, "Week 1.pdf"),
                      canvas_file(3, "Week 2.pdf"), canvas_file(4, "Locked quiz key.pdf", locked=True)]
        self.canvas = FakeContent(self.files)
        self.app = FakeApp(self.tmp, self.canvas)
        self.url = {f["id"]: f["url"] for f in self.files}

    def orig(self, fid):
        return self.core.workdir(self.app, "101") / str(fid) / "original.pdf"

    def test_one_bad_file_does_not_stop_the_others(self):
        self.canvas.fail[self.url[4]] = http_error(403, self.url[4])
        out = self.core.fetch(self.app, "101")
        self.assertEqual(out["downloaded"], 3)
        for fid in (1, 2, 3):
            self.assertTrue(self.orig(fid).is_file(), f"good file {fid} was not kept")
        self.assertFalse(self.orig(4).exists())
        [f] = out["failures"]
        self.assertEqual((f["id"], f["name"], f["cls"]), ("4", "Locked quiz key.pdf", "denied"))
        self.assertIn("download this file", f["sentence"])
        self.assertIn("locked", f["detail"])
        o = out["outcome"]
        self.assertEqual(o["headline"], "3 files downloaded, 1 could not be.")
        self.assertEqual(o["retry_ids"], ["4"])
        self.assertEqual([g["cls"] for g in o["groups"]], ["denied"])
        st = self.core.state(self.app, "101")
        self.assertEqual(st["last_fetch"]["retry_ids"], ["4"], "the page reads the outcome from state")

    def test_the_list_failing_is_said_plainly(self):
        self.canvas.list_error = CanvasError(403, "https://canvas.example.edu/api/v1/courses/101/files")
        out = self.core.fetch(self.app, "101")           # no exception
        self.assertEqual(out["list_failed"]["cls"], "denied")
        self.assertIn("Files area", out["list_failed"]["sentence"])
        self.assertIn("file list could not be read", out["outcome"]["headline"])
        self.assertEqual(self.canvas.downloads, [])
        self.canvas.list_error = CanvasUnreachable("https://canvas.example.edu/api/v1/courses/101/files",
                                                   urllib.error.URLError(socket.gaierror(11001, "x")))
        out = self.core.fetch(self.app, "101")
        self.assertEqual(out["list_failed"]["cls"], "network")
        self.assertEqual(self.core.state(self.app, "101")["last_fetch"]["list_failed"]["cls"], "network")

    def test_a_list_failure_keeps_what_is_backed_up_and_fix_can_still_use_it(self):
        self.core.fetch(self.app, "101")
        self.canvas.list_error = TimeoutError("timed out")
        out = self.core.fetch(self.app, "101")
        self.assertEqual((out["have"], out["outcome"]["kept"]), (4, 4))
        self.assertIn("4 files already on this computer are still here", out["outcome"]["headline"])

    def test_retry_fetches_only_the_failed_ones(self):
        self.canvas.fail[self.url[2]] = CanvasError(503, "u")
        self.canvas.fail[self.url[4]] = http_error(404, self.url[4])
        first = self.core.fetch(self.app, "101")
        self.assertEqual(sorted(first["outcome"]["retry_ids"]), ["2", "4"])
        self.assertEqual({g["cls"] for g in first["outcome"]["groups"]}, {"busy", "file"})
        self.canvas.fail.clear()
        self.canvas.downloads.clear()
        again = self.core.fetch(self.app, "101", file_ids=first["outcome"]["retry_ids"])
        self.assertEqual(sorted(self.canvas.downloads), sorted([self.url[2], self.url[4]]))
        self.assertTrue(again["outcome"]["ok"])
        self.assertTrue(all(self.orig(fid).is_file() for fid in (1, 2, 3, 4)))

    def test_a_second_run_does_not_download_again(self):
        self.core.fetch(self.app, "101")
        self.canvas.downloads.clear()
        out = self.core.fetch(self.app, "101")
        self.assertEqual(self.canvas.downloads, [])
        self.assertEqual((out["downloaded"], out["kept"]), (0, 4))

    def test_every_file_failing_on_the_network_is_said_once(self):
        for f in self.files:
            self.canvas.fail[f["url"]] = DownloadError("network", "unreachable", "timed out reaching files.example.edu")
        o = self.core.fetch(self.app, "101")["outcome"]
        self.assertTrue(o["all_network"])
        self.assertEqual(len(o["groups"]), 1)
        self.assertIn("could not reach Canvas", o["network_sentence"])
        self.assertEqual(o["headline"], "0 files downloaded, 4 could not be.")


# ---------------------------------------------------- Word and PowerPoint

def pptx_bytes(title="Week 3"):
    try:
        from pptx import Presentation
    except ImportError:
        return None
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = title
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


class OfficeFetch(unittest.TestCase):
    def setUp(self):
        good = pptx_bytes()
        if good is None:
            self.skipTest("python-pptx not installed")
        from courseforge.docs import gateway
        self.gw = gateway
        self.kind = gateway.KINDS["pptx"]
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-fetch-docs-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.files = [canvas_file(11, "Week 1.pptx", len(good)), canvas_file(12, "Week 2.pptx", len(good)),
                      canvas_file(13, "Week 3.pptx", len(good))]
        self.url = {f["id"]: f["url"] for f in self.files}
        self.junk = set()
        self.canvas = FakeContent(self.files, payload=lambda u: b"not a deck" if u in self.junk else good)
        self.app = FakeApp(self.tmp, self.canvas)

    def item(self, fid):
        return next(it for it in self.gw.items(self.app, "101", self.kind) if it.id == str(fid))

    def test_one_bad_file_among_good_ones(self):
        self.canvas.fail[self.url[12]] = urllib.error.URLError(ConnectionResetError(10054, "reset"))
        out = self.gw.fetch(self.app, "101", self.kind)
        self.assertEqual((out["fetched"], out["scanned"]), (2, 2))
        self.assertTrue(self.item(11).report and self.item(13).report, "the good ones were scanned")
        [f] = out["failures"]
        self.assertEqual((f["name"], f["cls"]), ("Week 2.pptx", "network"))
        self.assertEqual(f["error"], f["sentence"], "the old key carries the sentence, not a class name")
        st = self.gw.state(self.app, "101", self.kind)
        self.assertEqual(st["last_fetch"]["retry_ids"], ["12"])
        self.assertEqual(st["last_fetch"]["headline"], "2 files downloaded, 1 could not be.")

    def test_a_file_that_is_not_what_it_says_is_kept_and_rescanned_not_redownloaded(self):
        self.junk.add(self.url[13])
        out = self.gw.fetch(self.app, "101", self.kind)
        [f] = out["failures"]
        self.assertEqual((f["id"], f["cls"]), ("13", "file"))
        no_jargon(self, f["sentence"])
        self.canvas.downloads.clear()
        self.gw.fetch(self.app, "101", self.kind, file_ids=["13"])
        self.assertEqual(self.canvas.downloads, [], "what came down is not downloaded again")

    def test_the_list_failing(self):
        self.canvas.list_error = CanvasError(401, "https://canvas.example.edu/api/v1/courses/101/files")
        out = self.gw.fetch(self.app, "101", self.kind)
        self.assertEqual(out["list_failed"]["cls"], "denied")
        self.assertEqual(self.canvas.downloads, [])
        self.assertTrue(self.gw.state(self.app, "101", self.kind)["last_fetch"]["list_failed"])
        self.canvas.list_error = None
        self.gw.list_files(self.app, "101", self.kind)
        self.assertIsNone(self.gw.state(self.app, "101", self.kind)["last_fetch"],
                          "a list that reads again clears the note that it could not")

    def test_retry_fetches_only_the_failed_and_a_second_run_none(self):
        self.canvas.fail[self.url[11]] = http_error(403, self.url[11])
        self.canvas.fail[self.url[13]] = CanvasError(429, "u")
        first = self.gw.fetch(self.app, "101", self.kind)
        self.assertEqual(sorted(first["outcome"]["retry_ids"]), ["11", "13"])
        self.canvas.fail.clear()
        self.canvas.downloads.clear()
        again = self.gw.fetch(self.app, "101", self.kind, file_ids=first["outcome"]["retry_ids"])
        self.assertEqual(sorted(self.canvas.downloads), sorted([self.url[11], self.url[13]]))
        self.assertTrue(again["outcome"]["ok"])
        self.canvas.downloads.clear()
        self.gw.fetch(self.app, "101", self.kind)
        self.assertEqual(self.canvas.downloads, [])


# ------------------------------------------------ review findings, one test each

class ReviewFindings(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-review-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.url = "https://files.example.edu/1?verifier=SECRET"

    def test_1_sign_in_page_is_caught_even_with_the_real_expected_size(self):
        """Both real callers pass expect_size; the page is always shorter."""
        page = b"<!DOCTYPE html><html><title>Log In to Canvas</title></html>"
        dest = self.tmp / "original.pdf"
        with self.assertRaises(DownloadError) as cm:
            StubFiles(page).download_file(self.url, dest, expect_size=300000)
        self.assertEqual((cm.exception.cls, cm.exception.reason), ("denied", "login_page"))
        self.assertFalse(dest.exists())
        # A genuinely short PDF is still "cut short".
        with self.assertRaises(DownloadError) as cm:
            StubFiles(PDF_BYTES).download_file(self.url, dest, expect_size=300000)
        self.assertEqual(cm.exception.reason, "short")

    def test_2_a_401_says_set_the_canvas_token_again(self):
        f = classify_failure(CanvasError(401, "https://canvas.example.edu/api/v1/courses/1/files",
                                         '{"errors":[{"message":"Invalid access token."}]}'), "list")
        self.assertEqual((f["cls"], f["reason"]), ("denied", "token"))
        self.assertIn("Canvas token", f["sentence"])
        self.assertNotIn("Canvas admin", f["sentence"])
        no_jargon(self, f["sentence"])
        self.assertIn("Files area", classify_failure(CanvasError(403, "u"), "list")["sentence"])

    def test_4_a_password_protected_office_file_says_so(self):
        dest = self.tmp / "original.docx"
        with self.assertRaises(DownloadError) as cm:
            StubFiles(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 60).download_file(self.url, dest)
        self.assertEqual((cm.exception.cls, cm.exception.reason), ("file", "password"))
        f = classify_failure(cm.exception, "file", ".docx")
        self.assertIn("password-protected", f["sentence"])
        self.assertNotIn("not really", f["sentence"])


class ReviewFindingsPdf(PdfFetch):
    def test_3_retrying_files_gone_from_the_course_says_so(self):
        self.canvas.fail[self.url[4]] = http_error(403, self.url[4])
        self.core.fetch(self.app, "101")
        self.files[:] = [f for f in self.files if f["id"] != 4]      # deleted in Canvas since
        self.canvas.fail.clear()
        out = self.core.fetch(self.app, "101", file_ids=["4"])
        o = out["outcome"]
        self.assertFalse(o["ok"], "a retry that ran nothing was reported as all well")
        [f] = o["failures"]
        self.assertEqual((f["id"], f["cls"], f["reason"]), ("4", "file", "gone_from_course"))
        self.assertEqual(f["name"], "Locked quiz key.pdf")
        self.assertEqual(o["retry_ids"], [], "nothing to try again for a file that is gone")

    def test_3_a_partial_run_keeps_the_other_failures(self):
        self.canvas.fail[self.url[2]] = CanvasError(503, "u")
        self.canvas.fail[self.url[4]] = http_error(403, self.url[4])
        self.core.fetch(self.app, "101")
        del self.canvas.fail[self.url[2]]
        o = self.core.fetch(self.app, "101", file_ids=["2"])["outcome"]
        self.assertEqual(o["retry_ids"], ["4"], "fetching one file wiped the record of the other")
        self.assertEqual(self.core.state(self.app, "101")["last_fetch"]["retry_ids"], ["4"])


class ReviewFindingsOffice(OfficeFetch):
    def test_5_a_scan_failure_is_not_a_download_failure(self):
        from unittest import mock
        self.gw.fetch(self.app, "101", self.kind)                  # all three come down
        with mock.patch.object(self.gw, "scan_item",
                               side_effect=PermissionError(13, "Permission denied")):
            out = self.gw.fetch(self.app, "101", self.kind, file_ids=["12"])
        [f] = out["failures"]
        self.assertEqual((f["stage"], f["reason"]), ("scan", "scan_in_use"))
        self.assertIn("downloaded, but could not be read on this computer", f["sentence"])
        self.assertIn("Close it in Word or PowerPoint", f["sentence"])
        self.assertNotIn("disk", f["sentence"])
        h = out["outcome"]["headline"]
        self.assertNotIn("could not be.", h, h)
        self.assertIn("came down but could not be read", h)

    def test_3_retrying_a_deck_gone_from_the_course(self):
        self.canvas.fail[self.url[13]] = CanvasError(429, "u")
        self.gw.fetch(self.app, "101", self.kind)
        self.files[:] = [f for f in self.files if f["id"] != 13]
        self.canvas.fail.clear()
        o = self.gw.fetch(self.app, "101", self.kind, file_ids=["13"])["outcome"]
        self.assertEqual([f["reason"] for f in o["failures"]], ["gone_from_course"])
        self.assertFalse(o["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
