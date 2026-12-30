"""HTML -> PDF using the Edge or Chrome already installed on the machine.

Runs the browser headless with ``--print-to-pdf``. For local files we print a
temporary wrapper copy that adds ``<base href>`` (so relative images/CSS still
resolve) plus the chosen paper size and background-printing CSS. The original
file is never modified.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from .ops import PdfError, Progress, _report, unique_path

_CANDIDATES = [
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
]

PAPER_CSS = {"a4": "A4", "letter": "letter", "legal": "legal", "a3": "A3"}

TIMEOUT_SECONDS = 90


def find_browser() -> str | None:
    """Path to a Chromium-based browser, or None if none is installed."""
    for candidate in _CANDIDATES:
        path = os.path.expandvars(candidate)
        if "%" not in path and Path(path).is_file():
            return path
    for name in ("msedge", "chrome", "chromium", "google-chrome", "brave"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _wrapper_html(source: Path, paper: str, backgrounds: bool, landscape: bool) -> bytes:
    raw = source.read_bytes()
    base = source.parent.resolve().as_uri() + "/"
    css = f"@page {{ size: {PAPER_CSS.get(paper, 'A4')}{' landscape' if landscape else ''}; }}"
    if backgrounds:
        css += " * { -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }"
    # Injected first so the document's own @page rules (if any) still win.
    inject = f'<base href="{base}"><style>{css}</style>'.encode("ascii")
    m = re.search(rb"<head[^>]*>", raw, re.IGNORECASE)
    if m:
        return raw[: m.end()] + inject + raw[m.end():]
    m = re.search(rb"<html[^>]*>", raw, re.IGNORECASE)
    if m:
        return raw[: m.end()] + b"<head>" + inject + b"</head>" + raw[m.end():]
    return b"<head>" + inject + b"</head>" + raw


def _print(browser: str, url: str, output: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="pdftoolkit-browser-") as profile:
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            f"--user-data-dir={profile}",  # separate profile so an open browser window doesn't interfere
            "--no-pdf-header-footer",
            "--print-to-pdf-no-header",
            "--virtual-time-budget=5000",  # let scripts/fonts settle before printing
            f"--print-to-pdf={output}",
            url,
        ]
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            result = subprocess.run(
                cmd, capture_output=True, timeout=TIMEOUT_SECONDS, creationflags=flags
            )
        except subprocess.TimeoutExpired as exc:
            raise PdfError(f"The browser took longer than {TIMEOUT_SECONDS}s to print {url}.") from exc
    if not output.is_file() or output.stat().st_size == 0:
        detail = result.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
        raise PdfError(f"Printing {url} failed: {detail[0]}")


def html_to_pdf(
    inputs: Sequence[str | Path],
    out_dir: str | Path,
    paper: str = "a4",
    landscape: bool = False,
    backgrounds: bool = True,
    progress: Progress = None,
) -> list[Path]:
    """Convert local HTML files and/or http(s) URLs to PDFs in ``out_dir``.

    Paper size and orientation apply to local files only; URLs are printed
    with the page's own print settings.
    """
    browser = find_browser()
    if not browser:
        raise PdfError("HTML to PDF needs Microsoft Edge or Google Chrome, and neither was found.")
    if not inputs:
        raise PdfError("Add at least one HTML file or URL.")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for i, item in enumerate(inputs):
        item = str(item).strip()
        if re.match(r"https?://", item, re.IGNORECASE):
            name = re.sub(r"[^\w.-]+", "_", re.sub(r"^https?://", "", item, flags=re.I)).strip("_")[:80]
            target = unique_path(out_dir / f"{name or 'page'}.pdf")
            _print(browser, item, target)
        else:
            source = Path(item)
            if not source.is_file():
                raise PdfError(f"File not found: {source}")
            target = unique_path(out_dir / f"{source.stem}.pdf")
            with tempfile.TemporaryDirectory(prefix="pdftoolkit-html-") as tmp:
                wrapper = Path(tmp) / "page.html"
                wrapper.write_bytes(_wrapper_html(source, paper, backgrounds, landscape))
                _print(browser, wrapper.as_uri(), target)
        written.append(target)
        _report(progress, i + 1, len(inputs))
    return written
