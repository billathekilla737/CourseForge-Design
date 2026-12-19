"""Canvas file downloads follow the real redirect chain, and stop at a login."""
from __future__ import annotations

import io
import unittest
import urllib.error
from email.message import Message

from courseforge import canvas_policy
from courseforge.canvas import CanvasClient


CANVAS = "https://school.instructure.com"
INST = "https://inst-fs-iad-prod.inscloudgate.net/files/abc?token=1"
S3 = "https://instructure-uploads.s3.amazonaws.com/x"
REGIONAL = "https://instructure-uploads.s3.us-east-1.amazonaws.com/x?sig=1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _redirect(url, location, code=302):
    headers = Message()
    headers["Location"] = location
    return urllib.error.HTTPError(url, code, "Found", headers, io.BytesIO(b""))


class _Resp:
    def __init__(self, data, content_type="image/png"):
        self._data = data
        self.headers = {"Content-Type": content_type}
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n=-1):
        if n is None or n < 0:
            out, self._data = self._data, b""
            return out
        out, self._data = self._data[:n], self._data[n:]
        return out


class RedirectChain(unittest.TestCase):
    def test_regional_s3_is_a_canvas_file_host(self):
        self.assertTrue(canvas_policy.file_url_allowed(REGIONAL, CANVAS))
        self.assertTrue(canvas_policy.file_url_allowed(
            "https://s3.amazonaws.com/instructure-uploads/x", CANVAS))

    def test_three_redirects_land_on_the_file_without_the_token(self):
        client = CanvasClient(CANVAS, "token", scope="grading")
        seen = []

        def open_url(url, use_token, timeout, cookies=None):
            seen.append((url, use_token))
            if url.startswith(CANVAS):
                return _raise(_redirect(url, INST))
            if url == INST:
                return _raise(_redirect(url, S3))
            if url == S3:
                return _raise(_redirect(url, REGIONAL))
            if url == REGIONAL:
                return _Resp(PNG)
            raise AssertionError(url)

        client._open_url = open_url
        data = client._fetch_bytes(CANVAS + "/files/55/download?verifier=abc", timeout=5)
        self.assertEqual(data, PNG)
        self.assertTrue(seen[0][1], "the Canvas hop should carry the token")
        self.assertTrue(all(not token for _url, token in seen[1:]),
                        "the token must not leave the Canvas host")

    def test_a_login_redirect_is_not_saved_as_the_file(self):
        client = CanvasClient(CANVAS, "token", scope="grading")

        def open_url(url, use_token, timeout, cookies=None):
            return _raise(_redirect(url, CANVAS + "/login/canvas"))

        client._open_url = open_url
        with self.assertRaises(RuntimeError) as caught:
            client._fetch_bytes(CANVAS + "/files/55/download", timeout=5)
        self.assertIn("login", str(caught.exception))


PDF = b"%PDF-1.7\n" + b"x" * 64


class ACourseFileOnAnotherPartOfCanvas(unittest.TestCase):
    """download_file, which the PDF, Word and PowerPoint areas use.

    A file that lives on another part of Canvas (its id reads 1613~113236383)
    takes one more redirect than usual, and that extra stop is ON Canvas, so it
    needs the token again. Following one hop only reported it as "Not allowed:
    HTTP 302 from /files/1613~113236383/download"."""
    FIRST = CANVAS + "/files/113236383/download?download_frd=1&verifier=abc"
    SHARD = CANVAS + "/files/1613~113236383/download?download_frd=1&verifier=abc"

    def setUp(self):
        import shutil
        import tempfile
        from pathlib import Path
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-shard-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.client = CanvasClient(CANVAS, "token", scope="content")
        self.seen = []

    def chain(self, steps):
        """steps: {url: next url, bytes, or an exception}."""
        def open_url(url, use_token, timeout, cookies=None):
            self.seen.append((url, use_token))
            nxt = steps[url]
            if isinstance(nxt, BaseException):
                raise nxt
            if isinstance(nxt, bytes):
                return _Resp(nxt, "application/pdf")
            return _raise(_redirect(url, nxt))
        self.client._open_url = open_url

    def test_the_extra_stop_on_canvas_is_followed_with_the_token(self):
        self.chain({self.FIRST: self.SHARD, self.SHARD: INST, INST: S3, S3: REGIONAL, REGIONAL: PDF})
        dest = self.client.download_file(self.FIRST, self.tmp / "original.pdf", len(PDF))
        self.assertEqual(dest.read_bytes(), PDF)
        self.assertEqual([u for u, _t in self.seen], [self.FIRST, self.SHARD, INST, S3, REGIONAL])
        self.assertEqual([t for _u, t in self.seen], [True, True, False, False, False],
                         "the token goes on the Canvas stops and nowhere else")

    def test_the_usual_one_redirect_still_works(self):
        self.chain({self.FIRST: INST, INST: PDF})
        dest = self.client.download_file(self.FIRST, self.tmp / "original.pdf", len(PDF))
        self.assertEqual(dest.read_bytes(), PDF)
        self.assertEqual(self.seen, [(self.FIRST, True), (INST, False)])

    def test_a_redirect_to_somewhere_that_is_not_a_canvas_file_host_is_refused(self):
        from courseforge.canvas_files import DownloadError
        self.chain({self.FIRST: "https://files.elsewhere.example/x"})
        with self.assertRaises(DownloadError) as cm:
            self.client.download_file(self.FIRST, self.tmp / "original.pdf")
        self.assertEqual((cm.exception.cls, cm.exception.reason), ("denied", "redirect"))
        self.assertTrue(all(u == self.FIRST for u, _t in self.seen), "nothing was sent to the other host")
        self.assertFalse((self.tmp / "original.pdf").exists())

    def test_a_redirect_to_the_sign_in_page_says_so(self):
        from courseforge.canvas_files import DownloadError, classify_failure
        self.chain({self.FIRST: CANVAS + "/login/canvas"})
        with self.assertRaises(DownloadError) as cm:
            self.client.download_file(self.FIRST, self.tmp / "original.pdf")
        self.assertEqual((cm.exception.cls, cm.exception.reason), ("denied", "login"))
        self.assertIn("sign in", classify_failure(cm.exception, "file", ".pdf")["sentence"])
        self.assertFalse(any("/login" in u for u, _t in self.seen), "the sign-in page was never asked for")

    def test_a_redirect_on_canvas_still_has_to_pass_the_content_policy(self):
        from courseforge.canvas_files import DownloadError
        self.chain({self.FIRST: CANVAS + "/api/v1/courses/1/users"})
        with self.assertRaises(DownloadError) as cm:
            self.client.download_file(self.FIRST, self.tmp / "original.pdf")
        self.assertEqual(cm.exception.cls, "denied")
        self.assertTrue(all(u == self.FIRST for u, _t in self.seen), "the token never went to a people endpoint")

    def test_a_circle_and_an_endless_chain_both_stop(self):
        from courseforge.canvas_files import DownloadError
        self.chain({self.FIRST: self.SHARD, self.SHARD: self.FIRST})
        with self.assertRaises(DownloadError) as cm:
            self.client.download_file(self.FIRST, self.tmp / "original.pdf")
        self.assertEqual(cm.exception.reason, "redirect_loop")
        steps = {self.FIRST: INST + "&n=0"}
        for n in range(12):
            steps[INST + "&n=%d" % n] = INST + "&n=%d" % (n + 1)
        self.seen.clear()
        self.chain(steps)
        with self.assertRaises(DownloadError):
            self.client.download_file(self.FIRST, self.tmp / "original.pdf")
        self.assertLessEqual(len(self.seen), 2 * (self.client.MAX_HOPS + 1))     # both tries, bounded

    def test_a_redirect_nobody_could_follow_no_longer_reads_as_locked_or_hidden(self):
        from courseforge.canvas_files import _sentence
        said = _sentence("denied", "redirect", "file", ".pdf")
        self.assertNotIn("locked", said)
        self.assertIn("never arrived", said)


def _raise(exc):
    raise exc


if __name__ == "__main__":
    unittest.main()
