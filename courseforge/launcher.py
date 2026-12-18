"""Tiny desktop launcher for CourseForge Design.

Double-click, get a small window that installs a newer version if there is
one, says the server is running and offers a button to open it. Close the
window and everything stops: the HTTP server, its worker threads, and any
Claude calls still running.

Run with pythonw.exe (or the bundled .vbs) so no console appears.
"""
from __future__ import annotations

import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox

from . import __version__, llm, update
from .canvas import CanvasClient
from .config import APP_DIR, Config
from .server import build_server

BG = "#1c2026"
CARD = "#232830"
INK = "#e7eaee"
MUTED = "#98a2b1"
OK = "#6fbf95"
WARN = "#d9a441"
BAD = "#e08078"
NEW = "#6f9fd8"        # "there is a newer version", which is news, not a fault

# How long the launch waits for GitHub to say whether there is a newer version.
# Past this it starts as it is: a slow network is no reason to keep someone out.
# An install that has already begun is waited for, since stopping it halfway
# would leave the folder half old and half new. Two GitHub requests of
# update.TIMEOUT each, plus git reading the folder, fit inside it.
AUTO_UPDATE_CHECK_S = 20
# After restarting into an update, how long to wait for the copy that started
# us to let go of the port. Without the wait the new launcher found the old
# server still listening and attached to it: the update was on disk and the
# window showed the old version.
PORT_RELEASE_S = 15
# How long closing the window waits for an install under way to finish.
INSTALL_WAIT_S = 300


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def parse_netstat_pid(text: str, port: int) -> int | None:
    """The process listening on 127.0.0.1:port, from `netstat -ano -p tcp`.

    Matched on the addresses rather than the word LISTENING, which Windows
    translates. Only loopback or all-interfaces listeners count.
    """
    for line in str(text or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP":
            continue
        local, remote = parts[1], parts[2]
        host, _, got = local.rpartition(":")
        if got != str(int(port)) or host not in ("127.0.0.1", "0.0.0.0", "[::]", "[::1]"):
            continue
        if remote not in ("0.0.0.0:0", "[::]:0", "*:*"):
            continue
        try:
            return int(parts[-1])
        except ValueError:
            continue
    return None


def parse_tasklist_image(text: str) -> str:
    """'pythonw.exe' from `tasklist /FI "PID eq N" /FO CSV /NH`, else ''."""
    line = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    if not line.startswith('"'):
        return ""
    return line.split('","', 1)[0].strip('"').strip()


def _quiet_run(args: list, timeout: int = 8) -> str:
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                             errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout or ""


# How many times "the other copy went away" may restart the launch before the
# window stops and says so, rather than probing a flapping port for ever.
MAX_PROBE_ROUNDS = 3


def replace_decision(probed_pid, owner, port_free: bool, owner_is_python: bool):
    """What "Close the old copy" may do: ("start", None), ("kill", pid) or
    ("refuse", None).

    Start when the port is already free (the old window was quit). Stop only
    the process that holds the port now, only if it is Python, and only if it
    is the same process found when the old copy was identified: a pid that
    has since been reused by something else is never stopped.
    """
    if port_free:
        return "start", None
    if not owner or owner == os.getpid() or not owner_is_python:
        return "refuse", None
    if probed_pid and probed_pid != owner:
        return "refuse", None
    return "kill", owner


def port_owner(port: int) -> int | None:
    if os.name != "nt":
        return None
    return parse_netstat_pid(_quiet_run(["netstat", "-ano", "-p", "tcp"]), port)


def is_python_process(pid: int) -> bool:
    """Only a Python process is ever stopped: the port might belong to anything."""
    if os.name != "nt":
        return False
    image = parse_tasklist_image(_quiet_run(
        ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"])).lower()
    return image.startswith(("python", "pyw", "py.exe"))


class Launcher:
    def __init__(self, cfg: Config, just_updated: str = ""):
        self.cfg = cfg
        self.server = None
        self.thread: threading.Thread | None = None
        self.events: queue.Queue = queue.Queue()
        self.quitting = False
        self.update_status = update.Status()
        # Set when this process was started by an automatic update. It skips
        # the automatic install for this one run, so an update that somehow
        # does not stick can never turn into a restart loop.
        self.just_updated = just_updated
        self._launched = False
        self._update_checked = False
        self._applying = False
        self._update_lock = threading.Lock()
        self._update_cancel = threading.Event()
        # The App inside our server, once it is running, and what the launch
        # found out about updating, handed to its monitor for the page.
        self.app = None
        self._launch_note: dict = {}
        self._port_wait_until = 0.0
        self._old_copy: dict = {}
        self._probe_rounds = 0

        self.root = tk.Tk()
        self.root.title("CourseForge Design")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._center(460, 350)

        self.f_title = tkfont.Font(family="Segoe UI", size=15, weight="bold")
        self.f_body = tkfont.Font(family="Segoe UI", size=9)
        self.f_mono = tkfont.Font(family="Consolas", size=9)
        self.f_btn = tkfont.Font(family="Segoe UI", size=10, weight="bold")

        self._build()
        # A newer version, if there is one, is installed before the server
        # starts. Then the server, and the first-run offer, if any, beside it.
        self.root.after(40, self._first_run)
        self.root.after(120, self._drain)

    # ------------------------------------------------------------------ ui
    def _center(self, w: int, h: int) -> None:
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 3
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _build(self) -> None:
        pad = {"padx": 22}

        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", anchor="w", pady=(18, 0), **pad)
        tk.Label(head, text="CourseForge Design", font=self.f_title,
                 bg=BG, fg=INK).pack(side="left")

        # Hidden until there is something to say. A badge that is always there
        # saying "up to date" trains people to stop reading it.
        self.update_btn = tk.Button(
            head, text="\u2b07 Update", font=self.f_body, command=self.open_update,
            bg=CARD, fg=NEW, activebackground="#333a44", activeforeground=NEW,
            relief="flat", cursor="hand2", padx=9, pady=3, borderwidth=0)

        self.version_lbl = tk.Label(self.root, text=f"version {__version__}",
                                    font=self.f_body, bg=BG, fg=MUTED)
        self.version_lbl.pack(anchor="w", **pad)

        row = tk.Frame(self.root, bg=BG)
        row.pack(anchor="w", pady=(6, 0), **pad)
        self.dot = tk.Canvas(row, width=11, height=11, bg=BG, highlightthickness=0)
        self.dot.pack(side="left", pady=(1, 0))
        self.dot_id = self.dot.create_oval(1, 1, 10, 10, fill=WARN, outline="")
        self.status = tk.Label(row, text="Starting…", font=self.f_body, bg=BG, fg=MUTED)
        self.status.pack(side="left", padx=(8, 0))

        self.url = tk.Label(self.root, text=f"http://127.0.0.1:{self.cfg.port}",
                            font=self.f_mono, bg=BG, fg=MUTED)
        self.url.pack(anchor="w", pady=(2, 0), **pad)

        # Which copy of the code this window is actually running. Worth the two
        # lines: a second folder somewhere (a re-download, a copy on a stick)
        # runs its own code and looks for its own token, and every symptom of
        # that looks like a bug in the app instead of a wrong shortcut.
        self.where = tk.Label(self.root, text=f"from {APP_DIR}", font=self.f_mono,
                              bg=BG, fg=MUTED, anchor="w", justify="left",
                              wraplength=380)
        self.where.pack(anchor="w", pady=(1, 0), **pad)

        self.open_btn = tk.Button(
            self.root, text="Open CourseForge Design", font=self.f_btn, command=self.open_browser,
            bg="#2f6f4f", fg="white", activebackground="#3d8a63", activeforeground="white",
            relief="flat", cursor="hand2", padx=14, pady=9, state="disabled",
            disabledforeground="#8fa39a",
        )
        self.open_btn.pack(fill="x", pady=(16, 0), **pad)

        card = tk.Frame(self.root, bg=CARD, highlightthickness=0)
        card.pack(fill="x", pady=(16, 0), **pad)
        self.canvas_lbl = tk.Label(card, text="Canvas   checking…", font=self.f_body,
                                   bg=CARD, fg=MUTED, anchor="w", justify="left",
                                   wraplength=350)
        self.canvas_lbl.pack(anchor="w", padx=12, pady=(9, 1))
        self.claude_lbl = tk.Label(card, text="Claude   checking…", font=self.f_body,
                                   bg=CARD, fg=MUTED, anchor="w", justify="left",
                                   wraplength=350)
        self.claude_lbl.pack(anchor="w", padx=12, pady=(1, 9))
        # Shown only when an older copy is still running in the background.
        self.replace_btn = tk.Button(
            card, text="Close the old copy and start this one", font=self.f_body,
            command=self.replace_old_copy, bg="#333a44", fg=INK,
            activebackground="#3d4652", activeforeground=INK, relief="flat",
            cursor="hand2", padx=10, pady=4, borderwidth=0)

        foot = tk.Frame(self.root, bg=BG)
        foot.pack(fill="x", side="bottom", pady=(0, 14), **pad)
        tk.Label(foot, text="Closing this window stops the server.",
                 font=self.f_body, bg=BG, fg=MUTED).pack(side="left")
        tk.Button(foot, text="Quit", font=self.f_body, command=self.on_close,
                  bg=CARD, fg=INK, activebackground="#333a44", activeforeground=INK,
                  relief="flat", cursor="hand2", padx=14, pady=5).pack(side="right")

    def _set_state(self, colour: str, text: str) -> None:
        self.dot.itemconfig(self.dot_id, fill=colour)
        self.status.config(text=text, fg=INK if colour == OK else MUTED)

    # ----------------------------------------------------------- first run
    def _first_run(self) -> None:
        """Take a newer version if there is one, then launch."""
        if port_in_use(self.cfg.port):
            if self.just_updated:
                # Restarted by an update: the copy that started us is still
                # letting go of the port. Wait for it rather than attach to it.
                if not self._port_wait_until:
                    self._port_wait_until = time.monotonic() + PORT_RELEASE_S
                if time.monotonic() < self._port_wait_until:
                    self._set_state(WARN, "Waiting for the previous copy to close…")
                    self.root.after(250, self._first_run)
                    return
            # Something is already serving. Installing under it would change
            # the files a running server reads, so find out what it is first.
            self._launched = True
            self._attach_or_replace()
            return
        if not self._auto_update_wanted():
            self._launch()
            return
        self._set_state(WARN, "Checking for updates…")
        self._update_checked = True
        threading.Thread(target=self._auto_update, daemon=True,
                         name="auto-update").start()
        self.root.after(AUTO_UPDATE_CHECK_S * 1000, self._auto_update_overdue)

    def _auto_update_wanted(self) -> bool:
        return (bool(getattr(self.cfg, "check_updates", True))
                and bool(getattr(self.cfg, "auto_update", True))
                and not self.just_updated)

    # ------------------------------------------------------- auto-update
    # Before the server, because that is the one moment nothing is serving and
    # nothing is open: no half-written draft, no browser tab on the old front
    # end. Designers then report problems from the current version without
    # having to notice a button, which is the point of doing it at all.
    def _auto_update(self) -> None:
        """Worker thread: check, and install if there is something to install."""
        try:
            status = update.check(self.cfg)
        except Exception as exc:  # noqa: BLE001
            status = update.Status(error=str(exc)[:160])
        self.events.put(("update", "", status))
        if not (status.available and status.can_apply and not status.error):
            self.events.put(("auto", "launch", None))
            return
        with self._update_lock:
            if self._update_cancel.is_set():
                return                  # too late: the app already started
            self._applying = True
        try:
            out = update.apply(self.cfg, status,
                               log=lambda line, *_a, **_k: self.events.put(
                                   ("auto", "say", str(line))))
        except Exception as exc:  # noqa: BLE001
            out = {"ok": False, "restart": False,
                   "message": f"{type(exc).__name__}: {exc}"}
        self.events.put(("auto", "done", out))

    def _auto_update_overdue(self) -> None:
        """GitHub has not answered in time: start as this copy is."""
        with self._update_lock:
            if self._applying:
                return          # an install under way is waited for
            self._update_cancel.set()
        if not self.update_status.checked and not self.update_status.error:
            # No answer at all yet. Said in the page, not only here.
            self._launch_note = {
                "reason": "launch_timeout",
                "detail": f"no answer from GitHub within {AUTO_UPDATE_CHECK_S} s of opening"}
        self._launch()

    def _on_auto(self, what: str, payload) -> None:
        if what == "launch":
            self._launch()
        elif what == "say":
            self._set_state(WARN, f"Updating: {payload}"[:60])
        elif what == "restart":
            # The Update button in the page installed a version; restart into
            # it. A moment's pause lets the page read that it is coming.
            self._set_state(WARN, "Updated. Restarting…")
            rev = str(payload or "yes")
            self.root.after(1500, lambda: self.restart(just_updated=rev))
        elif what == "done":
            self._applying = False
            if payload.get("ok") and payload.get("restart"):
                self._set_state(WARN, "Updated. Restarting…")
                rev = self.update_status.latest or "yes"
                self._remember_changes(self.update_status)
                self.root.after(400, lambda: self.restart(just_updated=rev))
                return
            if not payload.get("ok"):
                # The Update button stays, so it can be tried again by hand,
                # and the page says the same thing in its banner.
                self._launch_note = {"reason": "install_failed",
                                     "detail": str(payload.get("message", ""))[:300]}
                self.version_lbl.config(
                    text=f"version {__version__} \u00b7 the automatic update "
                         f"did not install", fg=BAD)
                self.claude_lbl.config(text=str(payload.get("message", ""))[:240],
                                       fg=MUTED)
            self._launch()

    def _remember_changes(self, status) -> None:
        try:
            update.remember_changes(update.state_path(self.cfg), status)
        except Exception:  # noqa: BLE001
            pass

    def _launch(self) -> None:
        """Start the server, then offer the optional tools beside it.

        The offer used to come first and hold the launcher until it was
        answered, which made the launcher only as reliable as everything in
        that path: tool probes that can each take 20 seconds on the UI thread,
        a modal window that Windows may open behind the launcher, and a server
        start that, when it raised, left the window on "Checking what this
        machine has" with Open disabled and no error anywhere. Now nothing
        stands between the launch and the Open button. The probes run on a
        worker thread, and the offer, if there is one, opens as a plain window
        that can be answered whenever. /api/health detects the tools live, so
        an answer that comes after the server starts loses nothing.
        """
        if self._launched:
            return
        self._launched = True
        self._set_state(WARN, "Starting…")
        try:
            self._start_server()
        except Exception as exc:  # noqa: BLE001
            self._could_not_start(exc)
            return
        threading.Thread(target=self._probe_setup, daemon=True,
                         name="setup-probe").start()

    def _could_not_start(self, exc: BaseException) -> None:
        """Say what broke, in the window, rather than freeze on the last state."""
        if self.server is not None:
            try:
                self.server.server_close()
            except Exception:  # noqa: BLE001
                pass
            self.server = None
        self._set_state(BAD, "Could not start")
        self.canvas_lbl.config(text=f"{type(exc).__name__}: {exc}"[:300], fg=BAD)
        self.claude_lbl.config(text="Close this window and open CourseForge Design "
                                    "again. If it keeps happening, run\n"
                                    "python -m courseforge serve in a terminal "
                                    "to see the full error.", fg=MUTED)

    def _probe_setup(self) -> None:
        """Worker thread: decide whether there is an offer. Touches no Tk."""
        try:
            from . import tools
            plan = tools.should_offer_setup(self.cfg)
        except Exception:  # noqa: BLE001
            return          # an offer that cannot be worked out is no offer
        if plan:
            self.events.put(("setup", None, plan))

    def _show_setup(self, plan: dict) -> None:
        from . import setup_window

        def answered(answer: str) -> None:
            if answer == "installed":
                # winget puts a new tool on the PATH of programs started after
                # it, so this process still cannot see it. Say so rather than
                # reporting it missing and letting them think it failed.
                self.canvas_lbl.config(
                    text="A tool was just installed. Restart this window for it "
                         "to be found.", fg=WARN)

        setup_window.show(self.cfg, plan, self.root, on_done=answered)

    # -------------------------------------------------------------- server
    def _start_server(self) -> None:
        if port_in_use(self.cfg.port):
            self._attach_or_replace()
            return
        try:
            self.server, _app = build_server(self.cfg)
        except OSError as exc:
            self._set_state(BAD, "Could not start")
            self.canvas_lbl.config(text=f"Port {self.cfg.port} is unavailable: {exc}", fg=BAD)
            self.claude_lbl.config(text='Change "port" in config.json and try again.', fg=MUTED)
            return
        self.app = _app
        self._hand_to_monitor()

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self._set_state(OK, "Running")
        self.open_btn.config(state="normal")
        threading.Thread(target=self._checks, daemon=True).start()
        if getattr(self.cfg, "check_updates", True) and not self._update_checked:
            mon = self._monitor()
            if mon is not None:
                mon.expect(update.TIMEOUT * 2 + 10)
            threading.Thread(target=self._check_update, daemon=True).start()

    def _monitor(self):
        """The server's update monitor, which the page reads, or None."""
        return getattr(self.app, "updates", None) if self.app is not None else None

    def _hand_to_monitor(self) -> None:
        """Tell the page what the launch found: the answer, if there was one,
        and why it did not install, if it did not. And let the page's Update
        button restart this window into what it installs."""
        mon = self._monitor()
        if mon is None:
            return
        try:
            mon.restart_hook = lambda rev: self.events.put(("auto", "restart", rev))
            answered = self.update_status.checked or bool(self.update_status.error)
            mon.record(self.update_status if answered else None,
                       launch=dict(self._launch_note))
            if self._update_checked and not answered:
                # The launch-time check is still out; its answer arrives later.
                mon.expect(update.TIMEOUT * 2 + 10)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------- a copy already running
    def _attach_or_replace(self) -> None:
        """Another server holds the port. Open it only if it is this version."""
        self._set_state(WARN, f"Already running on port {self.cfg.port}")
        self.open_btn.config(state="normal")
        self.canvas_lbl.config(text="Another copy of CourseForge Design is already running.\n"
                                    "Checking which version it is…", fg=WARN)
        self.claude_lbl.config(text="Quit the other window to shut the server down.", fg=MUTED)
        threading.Thread(target=self._probe_running, daemon=True,
                         name="probe-running").start()

    def _probe_running(self) -> None:
        """Worker thread: is the running copy the one on disk? Touches no Tk."""
        try:
            info = update.probe_running(self.cfg.port)
            disk = update.identify().get("short", "")
            verdict = update.compare_running(info, disk,
                                             port_free=not port_in_use(self.cfg.port))
            verdict["disk"] = disk
            if verdict["state"] == "older":
                # Which process holds the port now; it must still be the one
                # holding it at the moment anything is stopped.
                verdict["pid"] = port_owner(self.cfg.port)
        except Exception:  # noqa: BLE001
            verdict = {"state": "unknown", "running": "", "pid": None}
        self.events.put(("running", "", verdict))

    def _on_running(self, verdict: dict) -> None:
        self._old_copy = verdict
        state = verdict.get("state")
        if state == "none":
            # It went away while we looked: start our own after all. Bounded,
            # so a port that keeps flapping cannot spin this window for ever.
            self._probe_rounds += 1
            if self._probe_rounds <= MAX_PROBE_ROUNDS:
                self._launched = False
                self._first_run()
                return
            state = "unknown"
        if state == "same":
            self.canvas_lbl.config(text="Another copy of CourseForge Design is already running.\n"
                                        "This window will just open it.", fg=WARN)
            return
        if state in ("unknown", "foreign"):
            # Not positively CourseForge Design, so never stopped from here.
            self._set_state(BAD, f"Port {self.cfg.port} is taken")
            self.open_btn.config(state="disabled")
            self.canvas_lbl.config(
                text=(f"Something on port {self.cfg.port} is not answering."
                      if state == "unknown" else
                      f"Another program is using port {self.cfg.port}."), fg=BAD)
            self.claude_lbl.config(
                text="If CourseForge Design was open before, restart the computer. "
                     'Otherwise change "port" in config.json, then open it again.',
                fg=MUTED)
            return
        rev = verdict.get("running") or "an unknown version"
        self._set_state(BAD, "An older copy is running")
        self.version_lbl.config(
            text=f"version {__version__} ({verdict.get('disk') or '?'}) \u00b7 "
                 f"an older copy ({rev}) is still running", fg=BAD)
        self.canvas_lbl.config(
            text="An older copy of CourseForge Design is still running in the "
                 "background, so Open would show the old version.", fg=BAD)
        self.claude_lbl.config(
            text="If another CourseForge Design window is open, press Quit in it. "
                 "Otherwise press the button below.", fg=MUTED)
        self.replace_btn.config(state="normal")
        self.replace_btn.pack(anchor="w", padx=12, pady=(0, 10))

    def replace_old_copy(self) -> None:
        """Stop the old background copy (a Python process only), then start."""
        if port_in_use(self.cfg.port):
            busy = self._old_copy.get("busy")
            work = (f"It is in the middle of {busy} job{'s' if busy != 1 else ''}; "
                    "stopping it ends them." if busy else
                    "Anything it was in the middle of stops."
                    if busy is None else "It is not running anything.")
            if not messagebox.askokcancel(
                    "Close the old copy?",
                    f"This stops the older CourseForge Design running in the "
                    f"background. {work}\n\nClose it and start this one?"):
                return
        self.replace_btn.config(state="disabled")
        self._set_state(WARN, "Closing the old copy…")
        threading.Thread(target=self._replace_worker, daemon=True,
                         name="replace-old").start()

    def _replace_worker(self) -> None:
        port = self.cfg.port
        free = not port_in_use(port)
        owner = None if free else port_owner(port)
        what, pid = replace_decision(self._old_copy.get("pid"), owner, free,
                                     is_python_process(owner) if owner else False)
        if what == "start":
            # Already gone (Quit was pressed in the old window): just start.
            self.events.put(("replaced", "", {"ok": True, "message": ""}))
            return
        if what == "refuse":
            self.events.put(("replaced", "", {
                "ok": False, "message": "The old copy could not be identified safely, so "
                                        "nothing was stopped. Restart the computer, then "
                                        "open CourseForge Design again."}))
            return
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError as exc:
            self.events.put(("replaced", "", {
                "ok": False, "message": f"The old copy would not close ({exc}). Restart "
                                        "the computer, then open CourseForge Design again."}))
            return
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and port_in_use(port):
            time.sleep(0.25)
        self.events.put(("replaced", "", {"ok": not port_in_use(port), "message":
                         "The old copy did not let go in time. Restart the computer, "
                         "then open CourseForge Design again."}))

    def _on_replaced(self, result: dict) -> None:
        if not result.get("ok"):
            self._set_state(BAD, "The old copy is still running")
            self.claude_lbl.config(text=str(result.get("message", ""))[:240], fg=BAD)
            self.replace_btn.config(state="normal")
            return
        self.replace_btn.pack_forget()
        self.canvas_lbl.config(text="Canvas   checking…", fg=MUTED)
        self.claude_lbl.config(text="Claude   checking…", fg=MUTED)
        self._probe_rounds = 0
        self._launched = False
        self._first_run()

    def _checks(self) -> None:
        try:
            me = CanvasClient(self.cfg.base_url, self.cfg.token()).whoami()
            self.events.put(("canvas", OK, f"Canvas   {me.get('name')}"))
        except Exception as exc:  # noqa: BLE001
            # A missing token is not a failure to explain here: the setup screen
            # in the browser takes it and writes the file itself. Say that,
            # rather than repeating the whole list of paths it looked in.
            note = str(exc)
            if "token" in note.lower():
                note = ("no token yet — click Open CourseForge Design and paste "
                        "one on the setup screen")
            self.events.put(("canvas", BAD, f"Canvas   {note}"))

        info = llm.doctor()
        if info.get("logged_in"):
            self.events.put(("claude", OK, f"Claude   logged in · model {self.cfg.model}"))
        else:
            self.events.put(("claude", BAD,
                             "Claude   not logged in — the AI features are off.\n"
                             "Run  claude  then  /login  in a terminal, then reopen this."))

    def _check_update(self) -> None:
        """Ask GitHub, on a thread, and never let the answer break the window."""
        try:
            status = update.check(self.cfg)
        except Exception as exc:  # noqa: BLE001
            status = update.Status(error=str(exc)[:160])
        self.events.put(("update", "", status))

    def _show_update_badge(self, status) -> None:
        self.update_status = status
        # The page shows the same answer, with the reason in words, as a banner
        # on every screen. This window is not where anybody is looking.
        mon = self._monitor()
        if mon is not None:
            try:
                mon.record(status)
            except Exception:  # noqa: BLE001
                pass
        # The revision is shown in every case, failures included: it is what
        # says which build someone is on when they report a problem.
        rev = f" ({status.current})" if status.current else ""
        if status.error:
            # Offline, blocked or refused. Said here in a colour that reads as
            # "look at this", and in the page with the reason in words.
            self.version_lbl.config(text=f"version {__version__}{rev} \u00b7 "
                                        f"update check failed", fg=WARN)
            return
        if self.just_updated and not status.available:
            self.version_lbl.config(
                text=f"version {__version__}{rev} \u00b7 updated just now", fg=OK)
            return
        if status.available:
            self.update_btn.pack(side="left", padx=(10, 0))
            self.version_lbl.config(
                text=f"version {__version__}{rev} \u00b7 a newer version is available",
                fg=NEW)
        else:
            self.version_lbl.config(text=f"version {__version__}{rev} \u00b7 up to date",
                                    fg=MUTED)

    def _drain(self) -> None:
        try:
            while True:
                which, colour, text = self.events.get_nowait()
                if which == "update":
                    self._show_update_badge(text)
                    continue
                if which == "auto":
                    self._on_auto(colour, text)
                    continue
                if which == "running":
                    self._on_running(text)
                    continue
                if which == "replaced":
                    self._on_replaced(text)
                    continue
                if which == "setup":
                    try:
                        self._show_setup(text)
                    except Exception:  # noqa: BLE001
                        pass  # an offer that will not draw is no reason to stop
                    continue
                label = self.canvas_lbl if which == "canvas" else self.claude_lbl
                label.config(text=text, fg=colour)
        except queue.Empty:
            pass
        if not self.quitting:
            self.root.after(200, self._drain)

    # --------------------------------------------------------------- actions
    def open_browser(self) -> None:
        webbrowser.open(f"http://127.0.0.1:{self.cfg.port}")

    # --------------------------------------------------------------- updating
    def open_update(self) -> None:
        """What is new, and one button to take it.

        A window rather than a message box because the interesting part is the
        list of what changed, and because the same window has to be able to
        turn into a progress log without a second dialog appearing on top.
        """
        status = self.update_status
        win = tk.Toplevel(self.root)
        win.title("Update CourseForge Design")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()
        w, h = 480, 430
        x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
        y = self.root.winfo_rooty() + 40
        win.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

        pad = {"padx": 20}
        tk.Label(win, text="A newer version is available", font=self.f_title,
                 bg=BG, fg=INK).pack(anchor="w", pady=(18, 2), **pad)
        tk.Label(win, text=f"You have {status.current or 'an unknown version'} \u00b7 "
                           f"newest is {status.latest}", font=self.f_body,
                 bg=BG, fg=MUTED).pack(anchor="w", **pad)

        card = tk.Frame(win, bg=CARD)
        card.pack(fill="both", expand=True, pady=(12, 0), **pad)
        notes = "\n".join("\u2022 " + n for n in status.notes) or \
            "No description of the changes was available."
        log = tk.Text(card, bg=CARD, fg=INK, font=self.f_body, relief="flat",
                      wrap="word", height=11, borderwidth=0,
                      highlightthickness=0, padx=12, pady=10)
        log.insert("1.0", notes)
        log.config(state="disabled")
        log.pack(fill="both", expand=True)

        note = tk.Label(win, text="", font=self.f_body, bg=BG, fg=MUTED,
                        wraplength=430, justify="left", anchor="w")
        note.pack(fill="x", anchor="w", pady=(10, 0), **pad)

        foot = tk.Frame(win, bg=BG)
        foot.pack(fill="x", side="bottom", pady=(0, 16), **pad)
        close = tk.Button(foot, text="Not now", font=self.f_body, command=win.destroy,
                          bg=CARD, fg=INK, activebackground="#333a44",
                          activeforeground=INK, relief="flat", cursor="hand2",
                          padx=14, pady=6)
        close.pack(side="right")
        go = tk.Button(foot, text="Update now", font=self.f_btn,
                       bg="#2f6f4f", fg="white", activebackground="#3d8a63",
                       activeforeground="white", relief="flat", cursor="hand2",
                       padx=14, pady=7, disabledforeground="#8fa39a")
        go.pack(side="right", padx=(0, 8))

        if not status.can_apply:
            # A checkout with uncommitted work. Say why, and do not offer it.
            go.config(state="disabled")
            note.config(text=status.why_not, fg=WARN)
            return
        if status.why_not:
            note.config(text=status.why_not, fg=MUTED)

        def say(line: str, *_a, **_k) -> None:
            self.root.after(0, lambda: note.config(text=line, fg=MUTED))

        def finish(result: dict) -> None:
            go.config(state="normal", text="Update now")
            close.config(text="Close")
            if not result.get("ok"):
                note.config(text=result.get("message") or "The update failed.", fg=BAD)
                return
            note.config(text=result["message"], fg=OK)
            self._remember_changes(status)
            go.config(text="Restart now", command=self.restart,
                      bg="#2f6f4f", state="normal")

        def start() -> None:
            go.config(state="disabled", text="Updating\u2026")
            close.config(state="disabled")

            def work() -> None:
                try:
                    out = update.apply(self.cfg, status, log=say)
                except Exception as exc:  # noqa: BLE001
                    out = {"ok": False, "message": f"The update failed: {exc}"}
                self.root.after(0, lambda: (close.config(state="normal"), finish(out)))
            threading.Thread(target=work, daemon=True).start()

        go.config(command=start)

    def restart(self, just_updated: str = "") -> None:
        """Start a fresh copy of the launcher, then close this one.

        The new files are already on disk; this process is still running the
        old ones because Python read them at import. Only a new process picks
        the update up, so the button that says restart has to actually do it.
        """
        import subprocess
        try:
            exe = sys.executable
            # pythonw keeps the console away, matching how the .vbs starts it.
            quiet = Path(exe).with_name("pythonw.exe")
            if quiet.exists():
                exe = str(quiet)
            args = [exe, "-m", "courseforge.launcher"]
            if just_updated:
                args += ["--just-updated", just_updated]
            subprocess.Popen(args, cwd=str(update.install_dir()), close_fds=True)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(
                "CourseForge Design",
                f"Could not start the new copy automatically:\n\n{exc}\n\n"
                f"Close this window and open CourseForge Design again.")
            return
        self.on_close()

    def on_close(self) -> None:
        if self.quitting:
            return
        installing = self._install_under_way()
        if installing and not messagebox.askokcancel(
            "Update in progress",
            "A new version is being installed. Closing now could leave it half "
            "installed.\n\nClose as soon as it has finished?",
        ):
            return
        killed = 0
        try:
            killed = llm.shutdown_all()
        except Exception:  # noqa: BLE001
            pass
        if killed and not messagebox.askokcancel(
            "Work in progress",
            f"{killed} Claude call{'s' if killed != 1 else ''} still running.\n\n"
            "Quit anyway? Work already saved is kept; the rest can be re-run.",
        ):
            return

        self.quitting = True
        self._set_state(WARN, "Shutting down…")
        self.status.update_idletasks()

        def stop() -> None:
            if installing:
                # The install runs on a daemon thread that would die with this
                # process mid-copy or mid-merge (half-old files, a stale
                # index.lock). Let it finish first.
                self._wait_for_install(INSTALL_WAIT_S)
            if self.server is not None:
                try:
                    self.server.shutdown()
                    self.server.server_close()
                except Exception:  # noqa: BLE001
                    pass
            if self.thread is not None:
                self.thread.join(timeout=5)
            for mod in (llm,):
                try:
                    mod.shutdown_all()
                except Exception:  # noqa: BLE001
                    pass
            self.root.after(0, self.root.destroy)

        threading.Thread(target=stop, daemon=True).start()

    def _install_under_way(self) -> bool:
        """The launch-time install, the Update now dialog, or the page's Update."""
        mon = self._monitor()
        return bool(self._applying or update.applying()
                    or (mon is not None and getattr(mon, "updating", False)))

    def _wait_for_install(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        mon = self._monitor()
        if mon is not None and hasattr(mon, "wait_idle"):
            mon.wait_idle(seconds)
        while time.monotonic() < deadline and (self._applying or update.applying()):
            time.sleep(0.1)

    def run(self) -> None:
        self.root.mainloop()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    just_updated = ""
    if "--just-updated" in argv:
        at = argv.index("--just-updated")
        just_updated = argv[at + 1] if at + 1 < len(argv) else "yes"
    try:
        cfg = Config.load()
    except Exception as exc:  # noqa: BLE001
        root = tk.Tk(); root.withdraw()
        messagebox.showerror("CourseForge Design", f"Could not load configuration:\n\n{exc}")
        return 1
    Launcher(cfg, just_updated=just_updated).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
