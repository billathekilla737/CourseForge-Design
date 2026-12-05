"""Turn an old binary .ppt or .doc into .pptx or .docx, on this computer.

Ally marks the old formats down and nothing here can read them, so a course
full of .ppt files stays stuck. The conversion is done by Office itself when
it is installed (PowerPoint or Word, driven in the background through COM),
which is the same converter as File > Save As and keeps slides, notes,
layouts and pictures. Without Office, LibreOffice is used if it is there.
Without either, the file is left alone and the page says what is needed.

Nothing here touches Canvas. The converted copy sits next to the downloaded
original and goes through the same scan, fixes and checks as any .pptx; it
only reaches Canvas through Upload, which asks first.

Safety:
  * Paths reach the PowerShell script through environment variables, never
    through the script text, so a file name cannot change what runs.
  * Office is opened read-only on the original, with alerts off, and is only
    quit if this script started it and nothing else is open in it: someone's
    own PowerPoint or Word, with unsaved work in it, is never closed.
  * Every run has a timeout; a file that makes Office hang is reported, not
    waited on forever.
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TIMEOUT_S = 240
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

TARGET = {".ppt": ".pptx", ".doc": ".docx"}
APP = {".ppt": "PowerPoint", ".doc": "Word"}

# ppSaveAsOpenXMLPresentation = 24; msoTrue = -1, msoFalse = 0.
_POWERPOINT = r"""
$ErrorActionPreference = 'Stop'
$src = $env:CF_SRC; $dst = $env:CF_DST
$wasRunning = @(Get-Process POWERPNT -ErrorAction SilentlyContinue).Count -gt 0
$app = New-Object -ComObject PowerPoint.Application
try {
  $app.DisplayAlerts = 1
  $p = $app.Presentations.Open($src, -1, 0, 0)
  try { $p.SaveAs($dst, 24) } finally { $p.Close() }
} finally {
  if (-not $wasRunning -and $app.Presentations.Count -eq 0) { $app.Quit() }
  [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($app)
}
"""

# wdFormatDocumentDefault = 16; Close(0) = do not save the read-only original.
_WORD = r"""
$ErrorActionPreference = 'Stop'
$src = $env:CF_SRC; $dst = $env:CF_DST
$app = New-Object -ComObject Word.Application
try {
  $app.Visible = $false
  $app.DisplayAlerts = 0
  $d = $app.Documents.Open($src, $false, $true, $false)
  try { $d.SaveAs2($dst, 16) } finally { $d.Close(0) }
} finally {
  if ($app.Documents.Count -eq 0) { $app.Quit() }
  [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($app)
}
"""


def _has_progid(progid: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + r"\CLSID"):
            return True
    except OSError:
        return False


def _soffice() -> str:
    found = shutil.which("soffice") or shutil.which("soffice.exe")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        cand = Path(base) / "LibreOffice" / "program" / "soffice.exe"
        if base and cand.is_file():
            return str(cand)
    return ""


def engine_for(ext: str) -> str:
    """'office', 'libreoffice', or '' when nothing here can convert it."""
    ext = ext.lower()
    if ext not in TARGET:
        return ""
    if _has_progid(f"{APP[ext]}.Application"):
        return "office"
    if _soffice():
        return "libreoffice"
    return ""


def what_is_needed(ext: str) -> str:
    app = APP.get(ext.lower(), "Office")
    return (f"Converting needs Microsoft {app} or LibreOffice on this computer. "
            f"Neither was found, so open the file in {app}, save it as "
            f"{TARGET.get(ext.lower(), '')} and upload that copy to Canvas.")


def convert(src: Path, dst: Path, timeout: int = TIMEOUT_S) -> dict:
    """Write dst from src. Returns {ok, engine, error}. Never raises."""
    src, dst = Path(src).resolve(), Path(dst).resolve()
    ext = src.suffix.lower()
    eng = engine_for(ext)
    if not eng:
        return {"ok": False, "engine": "", "error": what_is_needed(ext)}
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        if eng == "office":
            err = _run_office(ext, src, dst, timeout)
        else:
            err = _run_soffice(src, dst, timeout)
    except subprocess.TimeoutExpired:
        err = f"{APP.get(ext, 'Office')} did not finish within {timeout} seconds"
    except OSError as exc:
        err = f"{type(exc).__name__}: {exc}"
    if not err and not (dst.is_file() and dst.stat().st_size > 0):
        err = "the converter finished but wrote no file"
    if err:
        dst.unlink(missing_ok=True)
        return {"ok": False, "engine": eng, "error": err}
    return {"ok": True, "engine": eng, "error": ""}


def _run_office(ext: str, src: Path, dst: Path, timeout: int) -> str:
    script = _POWERPOINT if ext == ".ppt" else _WORD
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    env = dict(os.environ, CF_SRC=str(src), CF_DST=str(dst))
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, timeout=timeout, env=env,
        creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    if out.returncode != 0:
        lines = [l.strip() for l in (out.stderr or out.stdout or "").splitlines() if l.strip()]
        return lines[0][:300] if lines else f"{APP.get(ext)} exited with {out.returncode}"
    return ""


def _run_soffice(src: Path, dst: Path, timeout: int) -> str:
    with tempfile.TemporaryDirectory(prefix="cf-convert-") as tmp:
        out = subprocess.run(
            [_soffice(), "--headless", "--norestore", "--convert-to", dst.suffix.lstrip("."),
             "--outdir", tmp, str(src)],
            capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
            encoding="utf-8", errors="replace")
        made = Path(tmp) / (src.stem + dst.suffix)
        if out.returncode != 0 or not made.is_file():
            return (out.stderr or out.stdout or "LibreOffice could not convert it").strip()[:300]
        shutil.move(str(made), str(dst))
    return ""
