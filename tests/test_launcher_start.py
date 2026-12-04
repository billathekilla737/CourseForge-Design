"""The launcher always reaches a state someone can act on.

It used to sit on "Checking what this machine has" with Open disabled for
good: the first-run offer ran its probes on the UI thread and then waited on a
modal window, and after it the server start called two App methods that the
grading cut had removed. The AttributeError went to a console pythonw does not
have, so nothing on screen changed. These tests hold the launch to: the
server first, the offer beside it, and any failure said in the window.
"""
import gc
import json
import re
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from courseforge import server, tools
from courseforge.config import Config

REPO = Path(__file__).resolve().parent.parent


class LauncherCallsOnlyWhatExists(unittest.TestCase):
    """No Tk needed: every App method the launcher calls must still exist."""

    def test_every_app_method_it_calls_is_there(self):
        src = (REPO / "courseforge" / "launcher.py").read_text(encoding="utf-8")
        called = set(re.findall(r"\b_?app\.(\w+)\s*\(", src))
        missing = sorted(n for n in called if not hasattr(server.App, n))
        self.assertEqual(missing, [], f"launcher calls App methods that are gone: {missing}")

    def test_the_offer_is_not_modal(self):
        src = (REPO / "courseforge" / "setup_window.py").read_text(encoding="utf-8")
        for call in ("grab_set(", "wait_window("):
            self.assertNotIn(call, src, f"the setup window uses {call}): it must not "
                                        "hold the launcher")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LauncherReachesRunning(unittest.TestCase):
    def setUp(self):
        # Registered first, so it runs last: whatever Tk this test made is
        # collected here, on the main thread, and not by some later test's
        # worker thread, which aborts the run with "Tcl_AsyncDelete".
        self.addCleanup(gc.collect)
        tk = __import__("tkinter")
        try:
            probe = tk.Tk()
            probe.destroy()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"no display: {exc}")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        cfg_path = self.tmp / "config.json"
        cfg_path.write_text(json.dumps({
            "data_dir": str(self.tmp / "data"), "port": _free_port(),
            "check_updates": False, "state_to_canvas": False,
            "audit_to_canvas": False, "humanize_auto_update": False}), encoding="utf-8")
        self.cfg = Config.load(cfg_path)
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        p = mock.patch.object(tools, "_setup_path", lambda: self.tmp / "tools-setup.json")
        p.start()
        self.addCleanup(p.stop)

    def _launch_and_wait(self, until, seconds=8.0):
        """Run the real launcher's mainloop until `until(l)` holds or time runs out."""
        from courseforge import launcher
        # The Canvas and Claude checks run on a worker thread that holds the
        # launcher; off for the whole run, since _start_server starts them later.
        checks = mock.patch.object(launcher.Launcher, "_checks", lambda self: None)
        checks.start()
        self.addCleanup(checks.stop)
        win = launcher.Launcher(self.cfg)
        start = time.monotonic()
        seen = {}

        def poll():
            if until(win) or time.monotonic() - start > seconds:
                seen["status"] = win.status.cget("text")
                seen["open"] = str(win.open_btn.cget("state"))
                seen["note"] = win.canvas_lbl.cget("text")
                seen["after"] = time.monotonic() - start
                win.quitting = True
                if win.server is not None:
                    threading.Thread(target=win.server.shutdown, daemon=True).start()
                win.root.after(50, win.root.destroy)
                return
            win.root.after(50, poll)

        win.root.after(50, poll)
        win.root.mainloop()
        if win.server is not None:
            win.server.server_close()
        # Tk must be torn down on this thread. Left to the garbage collector,
        # a worker thread that happens to trigger collection deletes the Tcl
        # interpreter and aborts the whole run ("Tcl_AsyncDelete").
        self.release.set()
        for t in threading.enumerate():
            if t.name == "setup-probe":
                t.join(5)
        del win
        gc.collect()
        return seen

    def test_a_hung_tool_probe_does_not_hold_the_open_button(self):
        def stuck(cfg=None):
            self.release.wait(30)     # a probe that does not come back in time
            return None

        with mock.patch.object(tools, "should_offer_setup", stuck):
            seen = self._launch_and_wait(
                lambda w: str(w.open_btn.cget("state")) == "normal")
        self.assertEqual(seen["open"], "normal", f"Open never enabled: {seen}")
        self.assertEqual(seen["status"], "Running")
        self.assertLess(seen["after"], 5, f"took {seen['after']:.1f}s")

    def test_the_offer_opens_beside_a_running_launcher(self):
        plan = {"winget": True, "found": {}, "rows": [
            {"tool": "tesseract", "label": "Tesseract OCR", "how": "winget",
             "package": "X", "command": "c"}]}
        shown = []
        from courseforge import setup_window
        real_show = setup_window.show

        def spy(cfg, plan_, parent, on_done=None):
            win = real_show(cfg, plan_, parent, on_done=on_done)
            shown.append(win)
            return win

        with mock.patch.object(tools, "should_offer_setup", lambda cfg=None: plan), \
                mock.patch.object(setup_window, "show", spy):
            seen = self._launch_and_wait(lambda w: bool(shown))
        self.assertTrue(shown and shown[0] is not None, "the offer never opened")
        self.assertEqual(seen["open"], "normal", "Open was held while the offer was up")

    def test_a_server_that_will_not_start_says_so(self):
        from courseforge import launcher

        def boom(cfg):
            raise RuntimeError("the server broke")

        with mock.patch.object(launcher, "build_server", boom):
            seen = self._launch_and_wait(
                lambda w: w.status.cget("text") == "Could not start")
        self.assertEqual(seen["status"], "Could not start")
        self.assertIn("the server broke", seen["note"])


class OfferReportsItsAnswer(unittest.TestCase):
    def setUp(self):
        # Registered first, so it runs last: whatever Tk this test made is
        # collected here, on the main thread, and not by some later test's
        # worker thread, which aborts the run with "Tcl_AsyncDelete".
        self.addCleanup(gc.collect)
        self.tk = __import__("tkinter")
        try:
            probe = self.tk.Tk()
            probe.destroy()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"no display: {exc}")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cfg = Config.load(REPO / "config.example.json")
        p = mock.patch.object(tools, "_setup_path", lambda: self.tmp / "tools-setup.json")
        p.start()
        self.addCleanup(p.stop)
        self.plan = {"winget": True, "found": {"tesseract": {"enables": "OCR"}}, "rows": [
            {"tool": "tesseract", "label": "Tesseract OCR", "how": "winget",
             "package": "X", "command": "c"}]}

    def test_show_returns_at_once_and_calls_back_with_the_answer(self):
        from courseforge import setup_window
        root = self.tk.Tk()
        self.addCleanup(root.destroy)
        got = []
        win = setup_window.show(self.cfg, self.plan, root, on_done=got.append)
        self.assertIsNotNone(win)
        win.root.update()
        win._skip()
        self.assertEqual(got, ["skip"])

    def test_it_reuses_what_the_probe_found(self):
        from courseforge import setup_window
        root = self.tk.Tk()
        self.addCleanup(root.destroy)
        with mock.patch.object(tools, "detect", side_effect=AssertionError("probed twice")):
            win = setup_window.show(self.cfg, self.plan, root)
        self.assertIsNotNone(win, "the window probed again instead of using the plan")
        win.root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
