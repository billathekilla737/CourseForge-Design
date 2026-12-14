"""Host allow-list, per-launch API key, and student-file MIME rules."""
from __future__ import annotations

import http.client
import inspect
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from courseforge import server
from courseforge.assistant import routes as _assistant_routes  # noqa: F401
from courseforge.routing import _error_payload
from courseforge.store import Store


class HostAndKeyHelpers(unittest.TestCase):
    def test_only_loopback_with_this_port(self):
        self.assertTrue(server.api_host_allowed("127.0.0.1:8900", 8900))
        self.assertTrue(server.api_host_allowed("localhost:8900", 8900))
        self.assertFalse(server.api_host_allowed("evil.example", 8900))
        self.assertFalse(server.api_host_allowed("127.0.0.1:8901", 8900))
        self.assertFalse(server.api_host_allowed("127.0.0.1", 8900))

    def test_set_settings_allow_list_stays_narrow(self):
        """The page may change the model and nothing else: not the Canvas
        address, not the update repo, not the write lock."""
        src = inspect.getsource(server.App.set_settings)
        self.assertIn('if "model" in changes:', src)
        for other in ("base_url", "update_repo", "allow_canvas_writes", "canvas_hosts"):
            self.assertNotIn(f'"{other}" in changes', src)


class _FakeApp:
    def __init__(self, root: Path, key: str, hook: str):
        self.cfg = SimpleNamespace(port=0, data_dir=str(root), data=Path(root),
                                   base_url="https://x.instructure.com")
        self.studio_key = key
        self.store = Store(root)
        self.jobs = server.Jobs()
        self.area_status = {}
        self.assistant = SimpleNamespace(
            secret=hook,
            permission_request=lambda body: {"decision": "deny", "reason": "test"},
        )

    def health(self):
        return {"app": "CourseForge Design"}

    def courses(self, refresh=False):
        return [{"id": 1, "name": "Demo"}]


class LiveApiGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.key = "a" * 32
        self.hook = "b" * 32
        self.app = _FakeApp(self.tmp, self.key, self.hook)
        self.httpd = server.ThreadedServer(("127.0.0.1", 0), server.make_handler(self.app))
        self.port = self.httpd.server_address[1]
        self.app.cfg.port = self.port
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        # LIFO: shutdown the loop first, then close the socket.
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def _call(self, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        got_headers = {k.lower(): v for k, v in resp.getheaders()}
        status = resp.status
        conn.close()
        return status, got_headers, raw

    def test_courses_without_key_is_403(self):
        status, _, raw = self._call("GET", "/api/courses")
        self.assertEqual(status, 403)
        self.assertNotIn(b"Demo", raw)

    def test_evil_host_is_403_even_with_the_key(self):
        status, _, _ = self._call("GET", "/api/courses", {
            "Host": "evil.example",
            "X-Studio-Key": self.key,
        })
        self.assertEqual(status, 403)

    def test_courses_with_the_key_is_200(self):
        status, _, raw = self._call("GET", "/api/courses", {
            "X-Studio-Key": self.key,
        })
        self.assertEqual(status, 200)
        self.assertIn(b"Demo", raw)

    def test_health_is_open(self):
        status, headers, raw = self._call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertIn(b"CourseForge Design", raw)
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        policy = headers.get("content-security-policy", "")
        self.assertIn("default-src 'self'", policy)
        # The Word viewer compiles a parser in the page. That is not permission
        # to eval script, and the worker that parses the file stays local.
        self.assertIn("'wasm-unsafe-eval'", policy)
        self.assertIn("worker-src 'self' blob: data:", policy)
        self.assertNotIn("unsafe-eval", policy.replace("'wasm-unsafe-eval'", ""))

    def test_permission_with_hook_secret_skips_the_browser_key(self):
        status, _, raw = self._call("POST", "/api/assistant/permission", body={
            "secret": self.hook,
        })
        self.assertNotEqual(status, 403, raw)
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data.get("decision"), "deny")

    def test_permission_without_secret_or_key_is_403(self):
        status, _, _ = self._call("POST", "/api/assistant/permission", body={
            "secret": "wrong",
        })
        self.assertEqual(status, 403)

    def _post_as_page(self, path, body):
        """A POST the way the Studio page sends one: its key, its origin, JSON."""
        return self._call("POST", path, {
            "X-Studio-Key": self.key,
            "Origin": f"http://127.0.0.1:{self.port}",
        }, body=body)

    def test_index_carries_the_secret(self):
        status, headers, raw = self._call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'name="cf-secret"', raw)
        self.assertIn(self.key.encode(), raw)
        self.assertIn(server.STUDIO_COOKIE, headers.get("set-cookie", ""))

    def _run(self, exc):
        jobs = server.Jobs()

        def boom(_log):
            raise exc

        job_id = jobs.start("boom", boom)
        snap = None
        for _ in range(100):
            snap = jobs.get(job_id)
            if snap and snap.get("state") != "running":
                break
            time.sleep(0.02)
        self.assertIsNotNone(snap)
        self.assertEqual(snap["state"], "error")
        return snap

    def test_job_error_has_no_trace(self):
        """A failed job never carries a stack trace to the page."""
        snap = self._run(RuntimeError("Canvas reported the export failed"))
        self.assertNotIn("trace", snap)
        self.assertNotIn("Traceback", json.dumps(snap))
        self.assertNotIn("File \"", json.dumps(snap))

    def test_job_error_reads_as_the_sentence_that_was_raised(self):
        """Every area raises failures as sentences for the person ("Canvas
        reported the export failed"). The page used to be handed only the
        class name, "RuntimeError", which tells a designer nothing."""
        snap = self._run(RuntimeError("Canvas reported the export failed"))
        self.assertEqual(snap["error"], "Canvas reported the export failed")

    def test_a_bug_is_framed_as_one_and_kept_short(self):
        """A programming error is not a sentence anybody wrote for a person:
        it is named as the program's fault, and its text is cut short."""
        snap = self._run(AttributeError("'list' object has no attribute 'get'" + " x" * 400))
        self.assertIn("Something went wrong inside CourseForge Design", snap["error"])
        self.assertIn("AttributeError", snap["error"])
        self.assertLess(len(snap["error"]), 420)
        self.assertEqual(self._run(RuntimeError())["error"].count("RuntimeError"), 1)

    def test_a_stale_confirmation_in_a_job_reads_as_its_sentence(self):
        """A Yes left open past the ten minutes is refused inside the job. The
        gate's refusal is written for the person; a bare class name is not."""
        from courseforge import confirm
        jobs = server.Jobs()
        gate = confirm.ConfirmGate()

        def spend(_log):
            gate.require("push", {"a": 1}, "write it", token="deadbeef")

        job_id = jobs.start("push", spend)
        snap = None
        for _ in range(100):
            snap = jobs.get(job_id)
            if snap and snap.get("state") != "running":
                break
            time.sleep(0.02)
        self.assertEqual(snap["state"], "error")
        self.assertIn("no longer valid", snap["error"])
        self.assertIn("Nothing was sent to Canvas", snap["error"])


class RoutingFiveHundred(unittest.TestCase):
    def test_unexpected_error_carries_its_sentence_and_no_trace(self):
        out = _error_payload(RuntimeError("Canvas did not return the new quiz"))
        self.assertEqual(out["error"], "Canvas did not return the new quiz")
        self.assertEqual(out["_status"], 500)
        self.assertNotIn("trace", out)
        self.assertNotIn("Traceback", json.dumps(out))

    def test_a_bug_is_framed_not_dumped(self):
        out = _error_payload(TypeError("unsupported operand" + " y" * 400))
        self.assertIn("Something went wrong inside CourseForge Design (TypeError", out["error"])
        self.assertLess(len(out["error"]), 420)


if __name__ == "__main__":
    unittest.main()
