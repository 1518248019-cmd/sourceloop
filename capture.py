"""Read an AI answer from the clipboard or the screen for the desktop widget.

Nothing here talks to a chat app's API: the clipboard is read as the OS exposes it, and the
screen path OCRs a region the user drags out. Only the macOS paths use native frameworks.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from bs4 import BeautifulSoup

from app import extract_urls

MAX_CHARS = 12000
BLOCK_TAGS = ["p", "div", "li", "tr", "pre", "blockquote", "section", "article", "table", "ul", "ol",
              "h1", "h2", "h3", "h4", "h5", "h6"]
SCREEN_PERMISSION = ("macOS needs Screen Recording permission for the app that started SourceLoop (usually Terminal). "
                     "Allow it in System Settings → Privacy & Security → Screen & System Audio Recording, then restart the widget.")


def html_to_text(html: str) -> str:
    """Plain text from copied HTML, keeping each hidden link target as '(url)' after its label."""
    soup = BeautifulSoup(html, "html.parser")
    for element in soup(["script", "style", "noscript", "svg", "button"]):
        element.decompose()
    for link in soup.find_all("a", href=True):
        href = link["href"].strip()
        if href.startswith(("http://", "https://")) and href not in link.get_text(" ", strip=True):
            link.append(f" ({href})")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for element in soup.find_all(BLOCK_TAGS):
        element.insert_before("\n")
        element.insert_after("\n")
    lines = [" ".join(line.split()) for line in soup.get_text().splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def payload(text: str, how: str, warning: str = "") -> dict:
    text = text.strip()
    links = len(extract_urls(text[:MAX_CHARS]))
    return {"text": text[:MAX_CHARS], "truncated": len(text) > MAX_CHARS, "links": links, "how": how,
            "warning": warning, "looks_like_answer": len(text) >= 10 and (links > 0 or len(text) >= 200)}


def clipboard_payload(plain: str, html: str) -> dict:
    """Prefer the HTML flavour only when it exposes more source links than the plain text."""
    plain = plain or ""
    from_html = html_to_text(html) if html else ""
    if from_html and len(extract_urls(from_html)) > len(extract_urls(plain)):
        return payload(from_html, "clipboard")
    return payload(plain or from_html, "clipboard")


class Clipboard:
    """marker() changes whenever the clipboard does; read() returns (plain, html)."""

    def __init__(self):
        self._board = None
        if sys.platform == "darwin":
            from AppKit import NSPasteboard
            self._board = NSPasteboard.generalPasteboard()

    def marker(self):
        if self._board is not None:
            return self._board.changeCount()
        return hashlib.sha256("\0".join(self.read()).encode()).hexdigest()

    def read(self) -> tuple[str, str]:
        if self._board is not None:
            from AppKit import NSPasteboardTypeHTML, NSPasteboardTypeString
            return (str(self._board.stringForType_(NSPasteboardTypeString) or ""),
                    str(self._board.stringForType_(NSPasteboardTypeHTML) or ""))
        commands = ([["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"]] if sys.platform == "win32"
                    else [["wl-paste", "--no-newline"], ["xclip", "-o", "-selection", "clipboard"]])
        for command in commands:
            try:
                return subprocess.run(command, capture_output=True, text=True, timeout=5).stdout, ""
            except (OSError, subprocess.SubprocessError):
                continue
        return "", ""


def ocr_available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import Vision  # noqa: F401
        return True
    except ImportError:
        return False


def lines_to_text(lines: list[tuple[str, float, float, float]]) -> str:
    """Rebuild reading order from OCR lines given as (text, left, top, height), coordinates top-down."""
    lines = sorted(lines, key=lambda line: (round(line[2], 3), line[1]))
    out, prev = [], None
    for text, left, top, height in lines:
        if prev is None:
            out.append(text)
        elif abs(top - prev[2]) < prev[3] * 0.5:
            out[-1] += " " + text  # same row
        else:
            gap = top - (prev[2] + prev[3])
            out.append(("\n" if gap > max(height, prev[3]) * 0.9 else "") + text)
        prev = (text, left, top, height)
    return "\n".join(out)


def ocr_image(path: str) -> str:
    import Vision
    from Foundation import NSURL
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(path), {})
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    # Language correction "fixes" URLs and source names into dictionary words.
    request.setUsesLanguageCorrection_(False)
    ok, _ = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError("Text recognition failed.")
    lines = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if candidates:
            box = observation.boundingBox()  # normalized, origin bottom-left
            lines.append((str(candidates[0].string()), box.origin.x, 1 - box.origin.y - box.size.height, box.size.height))
    return lines_to_text(lines)


def capture_region(hide, show) -> dict:
    """Let the user drag around an answer on screen (Space picks a whole window), then OCR it."""
    if not ocr_available():
        return {"error": "Screen capture is only available on macOS in this version."}
    import Quartz
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()
        return {"error": SCREEN_PERMISSION}
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "capture.png")
        hide()
        time.sleep(0.3)
        try:
            subprocess.run(["screencapture", "-i", "-x", "-o", path], timeout=120)
        except subprocess.SubprocessError:
            pass
        finally:
            show()
        if not Path(path).exists():
            return {"cancelled": True}
        text = ocr_image(path)
    if len(text.strip()) < 10:
        return {"error": "No readable text was found in the captured area."}
    result = payload(text, "screen")
    if not result["links"]:
        result["warning"] = ("No source links are visible in the capture. Links hidden behind citation buttons cannot be read "
                             "from the screen; use the answer's Copy button and “Paste copied answer” instead.")
    return result
