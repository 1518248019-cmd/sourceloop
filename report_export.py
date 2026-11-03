"""Readable downloads for completed SourceLoop checks."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def _text(value) -> str:
    return str(value or "").replace("\r", "").strip()


def _assessment(review: dict, claim_id: str) -> dict:
    return next((item for item in review.get("assessments", []) if item.get("claim_id") == claim_id), {})


def _cjk_font() -> str:
    name = "SourceLoopCJK"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    for path in (Path("C:/Windows/Fonts/simhei.ttf"),
                 Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"),
                 Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttf")):
        if path.is_file():
            try:
                pdfmetrics.registerFont(TTFont(name, str(path)))
                return name
            except Exception:
                continue
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _pdf_markup(value: str, cjk_font: str) -> str:
    """Use clean Latin glyphs and switch to a CID font for non-ASCII text."""
    parts = []
    group = ""
    non_ascii = False
    for char in value:
        current = ord(char) > 127
        if group and current != non_ascii:
            escaped = escape(group)
            parts.append(f'<font name="{cjk_font}">{escaped}</font>' if non_ascii else escaped)
            group = ""
        group += char
        non_ascii = current
    if group:
        escaped = escape(group)
        parts.append(f'<font name="{cjk_font}">{escaped}</font>' if non_ascii else escaped)
    return "".join(parts)


def report_to_markdown(result: dict) -> str:
    lines = ["# SourceLoop report", "", f"Date: {_text(result.get('created_at'))}",
             f"Search: {'On' if result.get('search_enabled') else 'Off'}", "",
             "## Original input", "", _text(result.get("input")), "", "## Final results", "",
             _text(result.get("final", {}).get("summary")), ""]
    sources = {source.get("id"): source for source in result.get("sources", [])}
    for claim in result.get("claims", []):
        claim_id = claim.get("id", "")
        decision = _assessment(result.get("final", {}), claim_id)
        lines += [f"### {claim_id}: {_text(claim.get('text'))}", "",
                  f"Verdict: {_text(decision.get('verdict') or 'unresolved')}",
                  f"Selected reviewer: {_text(decision.get('selected_role') or 'none')}", "",
                  _text(decision.get("reason")), ""]
        if decision.get("evidence"):
            lines += ["Evidence:", ""]
            lines += [f"- {item.get('source_id', '?')}: “{_text(item.get('quote'))}”"
                      for item in decision["evidence"]]
            lines.append("")
        if decision.get("evidence_chain"):
            lines += ["Evidence chain:", ""]
            lines += [f"{i}. {_text(step)}" for i, step in enumerate(decision["evidence_chain"], 1)]
            lines.append("")
        if decision.get("limitations"):
            lines += ["Limitations:", ""]
            lines += [f"- {_text(item)}" for item in decision["limitations"]]
            lines.append("")
        for role in "ABC":
            initial = _assessment(result.get("initial_reviews", {}).get(role, {}), claim_id)
            revised = _assessment(result.get("revisions", {}).get(role, {}), claim_id)
            if initial:
                lines += [f"Reviewer {role} initial: {_text(initial.get('verdict'))} — {_text(initial.get('reason'))}"]
            if revised:
                lines += [f"Reviewer {role} after cross-review: {_text(revised.get('verdict'))} — {_text(revised.get('reason'))}"]
        lines.append("")
        scores = [score for score in result.get("peer_scores", []) if score.get("claim_id") == claim_id]
        if scores:
            lines += ["Peer scores:", ""]
            lines += [f"- Reviewer {score.get('reviewer')} scored {score.get('candidate')}: "
                      f"{score.get('total')}/16 — {_text(score.get('reason'))}" for score in scores]
            lines.append("")
        for source_id in claim.get("source_ids", []):
            source = sources.get(source_id)
            if source:
                lines += [f"Source {source_id}: {_text(source.get('title'))}",
                          f"{_text(source.get('url'))} ({_text(source.get('via') or 'live')})", ""]
    if result.get("warnings"):
        lines += ["## Notes", ""] + [f"- {_text(note)}" for note in result["warnings"]] + [""]
    lines += ["---", "SourceLoop compares evidence chains; important claims still need human review.", ""]
    return "\n".join(lines)


def report_to_pdf(result: dict) -> bytes:
    cjk_font = _cjk_font()
    body = ParagraphStyle("Body", fontName="Helvetica", fontSize=10.5, leading=15.5,
                          textColor=colors.HexColor("#263330"), alignment=TA_LEFT,
                          spaceAfter=5, splitLongWords=1)
    title = ParagraphStyle("Title", parent=body, fontName="Helvetica-Bold", fontSize=21, leading=26,
                           textColor=colors.HexColor("#155e4b"), spaceAfter=12)
    section = ParagraphStyle("Section", parent=body, fontName="Helvetica-Bold", fontSize=14, leading=19,
                             textColor=colors.HexColor("#155e4b"), spaceBefore=13, spaceAfter=7)
    claim_style = ParagraphStyle("Claim", parent=body, fontName="Helvetica-Bold", fontSize=12, leading=18,
                                 textColor=colors.HexColor("#141a19"), spaceBefore=10, spaceAfter=7)
    note = ParagraphStyle("Note", parent=body, fontSize=9.5, leading=13,
                          textColor=colors.HexColor("#61716d"))
    story = []
    for line in report_to_markdown(result).splitlines():
        if not line:
            story.append(Spacer(1, 3 * mm))
            continue
        if line == "---":
            continue
        style = body
        if line.startswith("# "):
            style, line = title, line[2:]
        elif line.startswith("## "):
            style, line = section, line[3:]
        elif line.startswith("### "):
            style, line = claim_style, line[4:]
        elif line.startswith("- "):
            line = "- " + line[2:]
        elif line[0].isdigit() and ". " in line[:4]:
            line = "  " + line
        if line.startswith("SourceLoop compares"):
            style = note
        story.append(Paragraph(_pdf_markup(line, cjk_font), style))
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18*mm, rightMargin=18*mm,
                                 topMargin=18*mm, bottomMargin=18*mm,
                                 title="SourceLoop report", author="SourceLoop")
    document.build(story)
    return buffer.getvalue()
