"""
Reusable ReportLab building blocks for the DataPulse analytics report.

Contents
--------
* text helpers      – ``latin`` / ``esc`` keep user data safe for the PDF base fonts
* palette & styles  – the DataPulse brand (dark blue · purple · white · grey)
* vector icons      – drawn with canvas primitives (no image / font dependencies)
* flowables         – SectionTitle, KpiCard, HealthBadge and table / chart helpers
* page furniture    – cover page, header, footer and the diagonal watermark
* ReportDoc         – BaseDocTemplate with automatic TOC, bookmarks and "Page X of N"
"""
from __future__ import annotations

import math
import unicodedata
from html import escape

from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, Image, PageTemplate, Paragraph, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

from . import theme as T

# ═══════════════════════════════════════════════════════════════════════════
# GEOMETRY & PALETTE
# ═══════════════════════════════════════════════════════════════════════════
PAGE_W, PAGE_H = A4
MARGIN_X = 18 * mm
MARGIN_TOP = 25 * mm
MARGIN_BOTTOM = 21 * mm
CONTENT_W = PAGE_W - 2 * MARGIN_X

NAVY_900, NAVY_800, NAVY_700, NAVY_600 = (HexColor(c) for c in (T.NAVY_900, T.NAVY_800, T.NAVY_700, T.NAVY_600))
PURPLE, PURPLE_LIGHT = HexColor(T.PURPLE), HexColor(T.PURPLE_LIGHT)
CYAN, GREEN, AMBER, RED = HexColor(T.CYAN), HexColor("#10B981"), HexColor("#F59E0B"), HexColor("#EF4444")
INK = HexColor("#1F2937")
GREY_700, GREY_500, GREY_300 = HexColor(T.GREY_700), HexColor(T.GREY_500), HexColor(T.GREY_300)
LINE = HexColor("#E3E6F0")
ROW_ALT = HexColor("#F6F7FC")
LAVENDER = HexColor("#F3F0FF")
MUTED_ON_DARK = HexColor("#9AA5CE")

TONES = {"purple": PURPLE, "blue": HexColor(T.BLUE), "cyan": HexColor("#0EA5E9"), "green": GREEN,
         "amber": AMBER, "pink": HexColor("#EC4899"), "red": RED, "grey": GREY_500}


# ═══════════════════════════════════════════════════════════════════════════
# TEXT HELPERS – the standard PDF fonts only cover Windows-1252
# ═══════════════════════════════════════════════════════════════════════════
def latin(text) -> str:
    """Replace characters the base-14 fonts cannot render (they would show as black boxes)."""
    text = unicodedata.normalize("NFKC", str(text))
    out = []
    for ch in text:
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            folded = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()
            out.append(folded or "?")
    return "".join(out)


def esc(text) -> str:
    """Escape *untrusted* text (dataset values) for use inside a Paragraph."""
    return escape(latin(text), quote=False)


def rich(text) -> str:
    """Sanitise already-escaped narrative markup (contains <b> tags) for a Paragraph."""
    return latin(text)


def fit_text(text: str, font: str, size: float, max_width: float) -> str:
    """Truncate with an ellipsis so that the string fits ``max_width`` (canvas drawing)."""
    text = latin(text)
    if stringWidth(text, font, size) <= max_width:
        return text
    while text and stringWidth(text + "...", font, size) > max_width:
        text = text[:-1]
    return text.rstrip() + "..."


# ═══════════════════════════════════════════════════════════════════════════
# PARAGRAPH STYLES
# ═══════════════════════════════════════════════════════════════════════════
def build_styles() -> dict[str, ParagraphStyle]:
    def ps(name, **kw):
        kw.setdefault("fontName", "Helvetica")
        kw.setdefault("textColor", INK)
        return ParagraphStyle(name, **kw)

    return {
        "body": ps("body", fontSize=9.4, leading=14.4, spaceAfter=6),
        "lead": ps("lead", fontSize=10.6, leading=16.2, spaceAfter=8, textColor=GREY_700),
        "h2": ps("h2", fontName="Helvetica-Bold", fontSize=11.6, leading=15, textColor=NAVY_800, spaceBefore=11,
                 spaceAfter=5, keepWithNext=1),
        "h3": ps("h3", fontName="Helvetica-Bold", fontSize=9.6, leading=13, textColor=PURPLE, spaceBefore=6,
                 spaceAfter=3, keepWithNext=1),
        "h2_free": ps("h2_free", fontName="Helvetica-Bold", fontSize=11.6, leading=15, textColor=NAVY_800, spaceBefore=11,
                      spaceAfter=5, keepWithNext=0),
        "caption": ps("caption", fontSize=7.6, leading=10.4, textColor=GREY_500),
        "chart_title": ps("chart_title", fontName="Helvetica-Bold", fontSize=9.4, leading=12, textColor=NAVY_800),
        "small": ps("small", fontSize=7.8, leading=10.8, textColor=GREY_700),
        "note": ps("note", fontSize=8, leading=11.4, textColor=GREY_700, spaceAfter=4),
        "cell": ps("cell", fontSize=7.9, leading=10.2),
        "cell_s": ps("cell_s", fontSize=6.5, leading=8.2),
        "cell_b": ps("cell_b", fontName="Helvetica-Bold", fontSize=7.9, leading=10.2),
        "cell_r": ps("cell_r", fontSize=7.9, leading=10.2, alignment=TA_RIGHT),
        "th": ps("th", fontName="Helvetica-Bold", fontSize=7.6, leading=9.6, textColor=white),
        "th_r": ps("th_r", fontName="Helvetica-Bold", fontSize=7.6, leading=9.6, textColor=white, alignment=TA_RIGHT),
        "th_s": ps("th_s", fontName="Helvetica-Bold", fontSize=6.4, leading=8, textColor=white),
        "bullet": ps("bullet", fontSize=9.2, leading=13.6, leftIndent=13, bulletIndent=2, spaceAfter=3.5),
        "card_title": ps("card_title", fontSize=7.8, leading=10, textColor=GREY_500),
        "card_value": ps("card_value", fontName="Helvetica-Bold", fontSize=11.4, leading=14, textColor=NAVY_800),
        "card_detail": ps("card_detail", fontSize=7.8, leading=10.4, textColor=GREY_700),
        "toc_title": ps("toc_title", fontName="Helvetica-Bold", fontSize=22, leading=28, textColor=NAVY_800, spaceAfter=4),
        "center": ps("center", fontSize=8, alignment=TA_CENTER, textColor=GREY_500),
        "legend_name": ps("legend_name", fontName="Helvetica-Bold", fontSize=8.2, leading=10.6, textColor=NAVY_800),
    }


# ═══════════════════════════════════════════════════════════════════════════
# VECTOR ICONS
# ═══════════════════════════════════════════════════════════════════════════
def _poly(c, pts, fill=1, stroke=0, close=True):
    p = c.beginPath()
    p.moveTo(*pts[0])
    for pt in pts[1:]:
        p.lineTo(*pt)
    if close:
        p.close()
    c.drawPath(p, fill=fill, stroke=stroke)


def draw_glyph(c, kind: str, x: float, y: float, s: float, color) -> None:
    """Draw a simple monochrome pictogram inside the square (x, y, s, s)."""
    c.saveState()
    c.setStrokeColor(color)
    c.setFillColor(color)
    c.setLineWidth(max(s * 0.075, 0.5))
    c.setLineCap(1)
    c.setLineJoin(1)
    X = lambda v: x + v * s  # noqa: E731
    Y = lambda v: y + v * s  # noqa: E731

    if kind == "chart":
        for i, h in enumerate((0.38, 0.62, 0.88)):
            c.roundRect(X(0.14 + i * 0.3), Y(0.1), s * 0.2, s * h * 0.85, s * 0.03, stroke=0, fill=1)
    elif kind == "trend":
        pts = [(0.08, 0.25), (0.36, 0.52), (0.55, 0.38), (0.86, 0.76)]
        p = c.beginPath()
        p.moveTo(X(pts[0][0]), Y(pts[0][1]))
        for px, py in pts[1:]:
            p.lineTo(X(px), Y(py))
        c.drawPath(p, stroke=1, fill=0)
        _poly(c, [(X(0.94), Y(0.86)), (X(0.7), Y(0.84)), (X(0.9), Y(0.62))])
    elif kind == "revenue":
        c.circle(X(0.5), Y(0.5), s * 0.4, stroke=1, fill=0)
        c.circle(X(0.5), Y(0.5), s * 0.17, stroke=0, fill=1)
    elif kind == "people":
        c.circle(X(0.5), Y(0.68), s * 0.17, stroke=0, fill=1)
        c.roundRect(X(0.2), Y(0.1), s * 0.6, s * 0.38, s * 0.19, stroke=0, fill=1)
    elif kind == "receipt":
        c.roundRect(X(0.22), Y(0.08), s * 0.56, s * 0.84, s * 0.06, stroke=1, fill=0)
        for yy in (0.68, 0.5, 0.32):
            c.line(X(0.34), Y(yy), X(0.66), Y(yy))
    elif kind == "box":
        c.rect(X(0.16), Y(0.14), s * 0.68, s * 0.54, stroke=1, fill=0)
        _poly(c, [(X(0.1), Y(0.68)), (X(0.9), Y(0.68)), (X(0.8), Y(0.88)), (X(0.2), Y(0.88))], fill=1, stroke=0)
    elif kind == "units":
        for i in range(2):
            for j in range(2):
                c.roundRect(X(0.14 + i * 0.38), Y(0.14 + j * 0.38), s * 0.34, s * 0.34, s * 0.04, stroke=0, fill=1)
    elif kind == "star":
        pts = []
        for i in range(10):
            r = 0.42 if i % 2 == 0 else 0.18
            a = math.pi / 2 + i * math.pi / 5
            pts.append((X(0.5 + r * math.cos(a)), Y(0.5 + r * math.sin(a))))
        _poly(c, pts)
    elif kind == "loop":
        c.arc(X(0.18), Y(0.18), X(0.82), Y(0.82), 40, 280)
        a = math.radians(320)
        px, py = 0.5 + 0.32 * math.cos(a), 0.5 + 0.32 * math.sin(a)
        tx, ty = -math.sin(a), math.cos(a)
        nx, ny = math.cos(a), math.sin(a)
        _poly(c, [(X(px + tx * 0.16), Y(py + ty * 0.16)), (X(px + nx * 0.13), Y(py + ny * 0.13)),
                  (X(px - nx * 0.13), Y(py - ny * 0.13))])
    elif kind == "wallet":
        c.roundRect(X(0.1), Y(0.2), s * 0.8, s * 0.58, s * 0.08, stroke=1, fill=0)
        c.circle(X(0.7), Y(0.49), s * 0.075, stroke=0, fill=1)
    elif kind == "globe":
        c.circle(X(0.5), Y(0.5), s * 0.4, stroke=1, fill=0)
        c.ellipse(X(0.3), Y(0.1), X(0.7), Y(0.9), stroke=1, fill=0)
        c.line(X(0.1), Y(0.5), X(0.9), Y(0.5))
    elif kind == "cluster":
        for cx, cy, r in ((0.3, 0.3, 0.15), (0.72, 0.36, 0.17), (0.5, 0.74, 0.15)):
            c.circle(X(cx), Y(cy), s * r, stroke=0, fill=1)
    elif kind == "table":
        c.rect(X(0.12), Y(0.16), s * 0.76, s * 0.68, stroke=1, fill=0)
        c.line(X(0.12), Y(0.6), X(0.88), Y(0.6))
        c.line(X(0.12), Y(0.38), X(0.88), Y(0.38))
        c.line(X(0.42), Y(0.16), X(0.42), Y(0.84))
    elif kind == "doc":
        c.roundRect(X(0.2), Y(0.08), s * 0.6, s * 0.84, s * 0.06, stroke=1, fill=0)
        for yy, w in ((0.7, 0.3), (0.52, 0.3), (0.34, 0.18)):
            c.line(X(0.33), Y(yy), X(0.33 + w), Y(yy))
    elif kind == "spark":
        _poly(c, [(X(0.5), Y(0.94)), (X(0.6), Y(0.6)), (X(0.94), Y(0.5)), (X(0.6), Y(0.4)), (X(0.5), Y(0.06)),
                  (X(0.4), Y(0.4)), (X(0.06), Y(0.5)), (X(0.4), Y(0.6))])
    elif kind == "flag":
        c.line(X(0.28), Y(0.1), X(0.28), Y(0.92))
        _poly(c, [(X(0.28), Y(0.9)), (X(0.84), Y(0.74)), (X(0.28), Y(0.54))])
    else:  # "info"
        c.circle(X(0.5), Y(0.5), s * 0.4, stroke=1, fill=0)
        c.circle(X(0.5), Y(0.7), s * 0.05, stroke=0, fill=1)
        c.line(X(0.5), Y(0.54), X(0.5), Y(0.28))
    c.restoreState()


def draw_icon_tile(c, kind: str, x: float, y: float, size: float, bg=PURPLE, fg=white) -> None:
    c.saveState()
    c.setFillColor(bg)
    c.roundRect(x, y, size, size, size * 0.24, stroke=0, fill=1)
    pad = size * 0.2
    draw_glyph(c, kind, x + pad, y + pad, size - 2 * pad, fg)
    c.restoreState()


def draw_pulse_mark(c, x: float, y: float, size: float) -> None:
    """The DataPulse logo mark: a purple rounded square with a heartbeat line."""
    c.saveState()
    c.setFillColor(PURPLE)
    c.roundRect(x, y, size, size, size * 0.26, stroke=0, fill=1)
    c.setStrokeColor(white)
    c.setLineWidth(size * 0.07)
    c.setLineCap(1)
    c.setLineJoin(1)
    pts = [(0.14, 0.5), (0.33, 0.5), (0.43, 0.74), (0.56, 0.22), (0.66, 0.5), (0.86, 0.5)]
    p = c.beginPath()
    p.moveTo(x + pts[0][0] * size, y + pts[0][1] * size)
    for px, py in pts[1:]:
        p.lineTo(x + px * size, y + py * size)
    c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


# ═══════════════════════════════════════════════════════════════════════════
# FLOWABLES
# ═══════════════════════════════════════════════════════════════════════════
class SectionTitle(Flowable):
    """Numbered section heading with an icon; also feeds the table of contents and the PDF outline."""

    def __init__(self, number: int, title: str, icon: str):
        super().__init__()
        self.number, self.title, self.icon = number, title, icon
        self.key = f"section-{number}"
        self.toc_text = f"{number}\u00a0\u00a0\u00a0\u00a0{title}"
        self.keepWithNext = 1

    def wrap(self, aw, ah):
        self.width = aw
        return aw, 19 * mm

    def getSpaceBefore(self):                       # breathing room when a section starts part-way down a page
        return 7 * mm

    def draw(self):
        c = self.canv
        draw_icon_tile(c, self.icon, 0, 7.1 * mm, 10.5 * mm)
        num = f"{self.number}"
        c.setFont("Helvetica-Bold", 19)
        c.setFillColor(PURPLE)
        c.drawString(14 * mm, 9.7 * mm, num)
        c.setFillColor(NAVY_800)
        c.drawString(14 * mm + stringWidth(num, "Helvetica-Bold", 19) + 3.2 * mm, 9.7 * mm, latin(self.title))
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.line(0, 4.7 * mm, self.width, 4.7 * mm)
        c.setStrokeColor(PURPLE)
        c.setLineWidth(1.6)
        c.line(0, 4.7 * mm, 26 * mm, 4.7 * mm)


class KpiCard(Flowable):
    """Dark gradient KPI card (mirrors the dashboard cards)."""

    def __init__(self, label: str, value: str, sub: str, icon: str, width: float, height: float = 25 * mm):
        super().__init__()
        self.label, self.value, self.sub, self.icon = latin(label), latin(value), latin(sub), icon
        self.width, self.height = width, height

    def wrap(self, aw, ah):
        return self.width, self.height

    def draw(self):
        c, w, h = self.canv, self.width, self.height
        c.saveState()
        p = c.beginPath()
        p.roundRect(0, 0, w, h, 3.2 * mm)
        c.clipPath(p, stroke=0, fill=0)
        c.linearGradient(0, h, w, 0, (NAVY_800, NAVY_600))
        c.setFillColor(Color(0.486, 0.227, 0.929, alpha=0.22))
        c.circle(w - 4 * mm, h + 2 * mm, 15 * mm, stroke=0, fill=1)
        c.restoreState()
        draw_icon_tile(c, self.icon, 4 * mm, h - 11.5 * mm, 7.6 * mm)
        c.setFillColor(MUTED_ON_DARK)
        c.setFont("Helvetica", 7.6)
        c.drawString(13.6 * mm, h - 8.4 * mm, fit_text(self.label, "Helvetica", 7.6, w - 16 * mm))
        size = 17.5
        while stringWidth(self.value, "Helvetica-Bold", size) > w - 8 * mm and size > 9:
            size -= 0.5
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", size)
        c.drawString(4 * mm, 6.6 * mm + (4 if self.sub else 3), self.value)
        if self.sub:
            c.setFillColor(MUTED_ON_DARK)
            c.setFont("Helvetica", 6.9)
            c.drawString(4 * mm, 3.4 * mm, fit_text(self.sub, "Helvetica", 6.9, w - 8 * mm))


class HealthBadge(Flowable):
    """Coloured pill that summarises overall business health."""

    COLORS = {"Strong": GREEN, "Stable": HexColor("#3B82F6"), "Needs Attention": AMBER}

    def __init__(self, label: str, reason: str, width: float):
        super().__init__()
        self.label, self.reason, self.width, self.height = label, latin(reason), width, 13 * mm

    def wrap(self, aw, ah):
        return self.width, self.height

    def draw(self):
        c, w, h = self.canv, self.width, self.height
        col = self.COLORS.get(self.label, PURPLE)
        c.setFillColor(LAVENDER)
        c.setStrokeColor(LINE)
        c.roundRect(0, 0, w, h, 3 * mm, stroke=1, fill=1)
        c.setFillColor(col)
        c.roundRect(3 * mm, 3 * mm, 3.2 * mm, h - 6 * mm, 1.6 * mm, stroke=0, fill=1)
        c.setFillColor(GREY_500)
        c.setFont("Helvetica", 7.6)
        c.drawString(9 * mm, h - 5.2 * mm, "Overall business health")
        c.setFillColor(NAVY_800)
        c.setFont("Helvetica-Bold", 12)
        c.drawString(9 * mm, 3.4 * mm, latin(self.label))
        lx = 9 * mm + stringWidth(latin(self.label), "Helvetica-Bold", 12) + 4 * mm
        c.setFillColor(GREY_700)
        c.setFont("Helvetica", 7.8)
        c.drawString(lx, 3.7 * mm, fit_text(self.reason, "Helvetica", 7.8, w - lx - 4 * mm))


# ═══════════════════════════════════════════════════════════════════════════
# TABLE / CARD / CHART HELPERS
# ═══════════════════════════════════════════════════════════════════════════
def data_table(header: list[str], rows: list[list], col_widths: list[float], styles: dict, right_cols: tuple = (),
               small: bool = False, repeat_header: bool = True, bold_first_col: bool = False) -> Table:
    """Branded data table.  ``rows`` may contain plain (untrusted) strings or ready Paragraphs."""
    cell = styles["cell_s" if small else "cell"]
    cell_r = ParagraphStyle("cr", parent=cell, alignment=TA_RIGHT)
    cell_b = ParagraphStyle("cb", parent=cell, fontName="Helvetica-Bold")
    th = styles["th_s" if small else "th"]
    th_r = ParagraphStyle("thr", parent=th, alignment=TA_RIGHT)

    def wrap(value, col, header_row=False):
        if isinstance(value, Flowable):
            return value
        if header_row:
            return Paragraph(esc(value), th_r if col in right_cols else th)
        style = cell_r if col in right_cols else (cell_b if (bold_first_col and col == 0) else cell)
        return Paragraph(esc(value), style)

    body = [[wrap(v, i) for i, v in enumerate(r)] for r in rows]
    table = Table([[wrap(h, i, True) for i, h in enumerate(header)]] + body, colWidths=col_widths,
                  repeatRows=1 if repeat_header else 0)
    pad = 3 if small else 4.2
    st = [("BACKGROUND", (0, 0), (-1, 0), NAVY_800), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("TOPPADDING", (0, 0), (-1, -1), pad), ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
          ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
          ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE), ("BOX", (0, 0), (-1, -1), 0.5, LINE)]
    for r in range(2, len(rows) + 1, 2):
        st.append(("BACKGROUND", (0, r), (-1, r), ROW_ALT))
    table.setStyle(TableStyle(st))
    return table


def kv_table(pairs: list[tuple[str, str]], styles: dict, widths: tuple[float, float] | None = None) -> Table:
    """Two-column key/value table (label column in grey)."""
    w1, w2 = widths or (CONTENT_W * 0.36, CONTENT_W * 0.64)
    label = ParagraphStyle("kvl", parent=styles["cell"], textColor=GREY_700)
    value = ParagraphStyle("kvv", parent=styles["cell_b"])
    t = Table([[Paragraph(esc(k), label), Paragraph(esc(v), value)] for k, v in pairs], colWidths=[w1, w2])
    st = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 4.6),
          ("BOTTOMPADDING", (0, 0), (-1, -1), 4.6), ("LEFTPADDING", (0, 0), (-1, -1), 7),
          ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
          ("BACKGROUND", (0, 0), (0, -1), ROW_ALT), ("LINEBEFORE", (0, 0), (0, -1), 2.2, PURPLE)]
    t.setStyle(TableStyle(st))
    return t


def insight_card(title: str, value: str, detail: str, tone: str, width: float, styles: dict) -> Table:
    """Light card with a coloured accent bar (one insight)."""
    color = TONES.get(tone, PURPLE)
    t = Table([[Paragraph(esc(title), styles["card_title"])], [Paragraph(esc(value), styles["card_value"])],
               [Paragraph(esc(detail), styles["card_detail"])]], colWidths=[width])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), HexColor("#FAFAFF")), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                           ("LINEBEFORE", (0, 0), (0, -1), 3, color), ("LEFTPADDING", (0, 0), (-1, -1), 9),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, 0), 6),
                           ("BOTTOMPADDING", (0, 0), (-1, 0), 1), ("TOPPADDING", (0, 1), (-1, -1), 1),
                           ("BOTTOMPADDING", (0, -1), (-1, -1), 7)]))
    return t


def card_grid(cards: list, cols: int, gap: float = 4 * mm, width: float = CONTENT_W) -> Table:
    """Lay out equal-width cards in a grid (cards must already have the column width)."""
    cw = (width - gap * (cols - 1)) / cols
    rows, widths = [], []
    for i in range(cols):
        widths += [cw] + ([gap] if i < cols - 1 else [])
    for start in range(0, len(cards), cols):
        chunk = cards[start:start + cols]
        row = []
        for i in range(cols):
            row += [chunk[i] if i < len(chunk) else "", ""] if i < cols - 1 else [chunk[i] if i < len(chunk) else ""]
        rows.append(row)
    t = Table(rows, colWidths=widths)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4 * mm)]))
    return t


def card_width(cols: int, gap: float = 4 * mm, width: float = CONTENT_W) -> float:
    return (width - gap * (cols - 1)) / cols


def chart_card(img_path: str, px_w: int, px_h: int, width: float, title: str, caption: str, styles: dict) -> Table:
    """Framed chart: title strip, high-resolution image and a one-line caption."""
    inner = width - 10
    img = Image(img_path, width=inner, height=inner * px_h / px_w)
    t = Table([[Paragraph(esc(title), styles["chart_title"])], [img], [Paragraph(esc(caption), styles["caption"])]],
              colWidths=[width])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("BACKGROUND", (0, 0), (-1, 0), LAVENDER),
                           ("LINEBELOW", (0, 0), (-1, 0), 0.6, LINE), ("LEFTPADDING", (0, 0), (-1, -1), 5),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, 0), 5),
                           ("BOTTOMPADDING", (0, 0), (-1, 0), 5), ("TOPPADDING", (0, 1), (-1, 1), 5),
                           ("BOTTOMPADDING", (0, 1), (-1, 1), 2), ("TOPPADDING", (0, 2), (-1, 2), 1),
                           ("BOTTOMPADDING", (0, 2), (-1, 2), 6)]))
    return t


# ═══════════════════════════════════════════════════════════════════════════
# PAGE FURNITURE: cover, header, footer, watermark
# ═══════════════════════════════════════════════════════════════════════════
def draw_watermark(c, dark: bool) -> None:
    """Centered 45° "DataPulse" watermark: large, light grey, ~7% opacity (drawn over the page, never blocks reading)."""
    c.saveState()
    c.setFillColor(white if dark else HexColor("#7C8499"))
    c.setFillAlpha(0.06 if dark else 0.075)
    c.translate(PAGE_W / 2, PAGE_H / 2)
    c.rotate(45)
    c.setFont("Helvetica-Bold", 120)
    c.drawCentredString(0, -42, T.BRAND_NAME)
    c.restoreState()


def _pulse_line(c, x0: float, x1: float, y: float, amp: float) -> None:
    """Decorative heartbeat line across the cover."""
    span = x1 - x0
    pts = [(0, 0), (0.30, 0), (0.34, 0.18 * amp), (0.38, -0.2 * amp), (0.43, 1.0 * amp), (0.49, -0.75 * amp),
           (0.54, 0.0), (0.60, 0.0), (0.64, 0.25 * amp), (0.68, 0), (1.0, 0)]
    for width, alpha, color in ((9, 0.10, PURPLE), (4.5, 0.22, PURPLE), (1.6, 1.0, PURPLE_LIGHT)):
        c.saveState()
        c.setStrokeColor(Color(color.red, color.green, color.blue, alpha=alpha))
        c.setLineWidth(width)
        c.setLineJoin(1)
        c.setLineCap(1)
        p = c.beginPath()
        p.moveTo(x0, y)
        for fx, fy in pts[1:]:
            p.lineTo(x0 + fx * span, y + fy)
        c.drawPath(p, stroke=1, fill=0)
        c.restoreState()


def draw_cover(c, ctx: dict) -> None:
    W, H = PAGE_W, PAGE_H
    c.saveState()
    c.linearGradient(0, H, W, 0, (NAVY_900, NAVY_700))
    c.setFillColor(Color(0.486, 0.227, 0.929, alpha=0.20))
    c.circle(W - 40, H - 60, 210, stroke=0, fill=1)
    c.setFillColor(Color(0.231, 0.510, 0.965, alpha=0.10))
    c.circle(40, 120, 190, stroke=0, fill=1)
    c.restoreState()

    left = 52
    draw_pulse_mark(c, left, H - 214, 76)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 62)
    c.drawString(left - 2, H - 282, T.BRAND_NAME)
    c.setFillColor(HexColor("#C7CEF0"))
    c.setFont("Helvetica", 14.5)
    c.drawString(left, H - 309, T.SUBTITLE)
    c.setFillColor(PURPLE_LIGHT)
    c.setFont("Helvetica-Oblique", 11)
    c.drawString(left, H - 331, T.TAGLINE)

    c.setStrokeColor(PURPLE)
    c.setLineWidth(2.4)
    c.line(left, H - 354, left + 70, H - 354)
    title = "Business Intelligence Analytics Report"
    size = 25
    while stringWidth(title, "Helvetica-Bold", size) > W - 2 * left and size > 14:
        size -= 0.5
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", size)
    c.drawString(left, H - 388, title)

    _pulse_line(c, left, W - left, H - 452, 26)

    # ── dataset facts panel ─────────────────────────────────────────────
    px, pw, ph, py = left, W - 2 * left, 142, 204
    c.saveState()
    c.setFillColor(Color(1, 1, 1, alpha=0.07))
    c.setStrokeColor(Color(1, 1, 1, alpha=0.18))
    c.setLineWidth(0.8)
    c.roundRect(px, py, pw, ph, 12, stroke=1, fill=1)
    c.restoreState()
    facts = ctx["cover_facts"]                                   # list of (label, value) – 8 items
    col_w = pw / 2
    for i, (label, value) in enumerate(facts):
        cx = px + 20 + (i % 2) * col_w
        cy = py + ph - 28 - (i // 2) * 31
        c.setFillColor(MUTED_ON_DARK)
        c.setFont("Helvetica", 7.8)
        c.drawString(cx, cy + 11, latin(label))
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(cx, cy - 2, fit_text(value, "Helvetica-Bold", 11, col_w - 34))

    # ── prepared using ──────────────────────────────────────────────────
    c.setFillColor(MUTED_ON_DARK)
    c.setFont("Helvetica", 8)
    c.drawString(left, 160, "Prepared using")
    x = left
    for name in ctx["stack"]:
        w = stringWidth(name, "Helvetica-Bold", 9.2) + 22
        c.setFillColor(Color(1, 1, 1, alpha=0.08))
        c.setStrokeColor(Color(0.655, 0.545, 0.98, alpha=0.7))
        c.setLineWidth(0.8)
        c.roundRect(x, 124, w, 24, 12, stroke=1, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 9.2)
        c.drawString(x + 11, 132.5, name)
        x += w + 8


def draw_header(c, doc, ctx: dict, dark: bool = False) -> None:
    y = PAGE_H - 13 * mm
    fg = white if dark else NAVY_800
    sub = HexColor("#C7CEF0") if dark else GREY_500
    draw_pulse_mark(c, MARGIN_X, y - 1.6 * mm, 6.2 * mm)
    c.setFillColor(fg)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(MARGIN_X + 8.4 * mm, y + 0.6 * mm, T.BRAND_NAME)
    c.setFillColor(sub)
    c.setFont("Helvetica", 7.6)
    c.drawRightString(PAGE_W - MARGIN_X, y + 0.7 * mm, T.SUBTITLE)
    c.setStrokeColor(Color(1, 1, 1, alpha=0.22) if dark else LINE)
    c.setLineWidth(0.6)
    c.line(MARGIN_X, y - 3.6 * mm, PAGE_W - MARGIN_X, y - 3.6 * mm)
    if not dark:
        c.setStrokeColor(PURPLE)
        c.setLineWidth(1.4)
        c.line(MARGIN_X, y - 3.6 * mm, MARGIN_X + 22 * mm, y - 3.6 * mm)


def draw_footer(c, doc, ctx: dict, dark: bool = False) -> None:
    y = 11 * mm
    fg = HexColor("#C7CEF0") if dark else GREY_500
    c.setStrokeColor(Color(1, 1, 1, alpha=0.22) if dark else LINE)
    c.setLineWidth(0.6)
    c.line(MARGIN_X, y + 4.2 * mm, PAGE_W - MARGIN_X, y + 4.2 * mm)
    c.setFillColor(fg)
    c.setFont("Helvetica", 7.2)
    c.drawString(MARGIN_X, y, f"{ctx['copyright']}   |   Business Intelligence Report")
    c.drawCentredString(PAGE_W / 2 + 14 * mm, y, f"Generated {ctx['generated_stamp']}")
    total = getattr(doc, "total_pages", 0)
    label = f"Page {doc.page} of {total}" if total else f"Page {doc.page}"
    c.setFont("Helvetica-Bold", 7.4)
    c.drawRightString(PAGE_W - MARGIN_X, y, label)


# ═══════════════════════════════════════════════════════════════════════════
# DOCUMENT TEMPLATE
# ═══════════════════════════════════════════════════════════════════════════
class ReportDoc(BaseDocTemplate):
    """A4 report with a cover template, a body template, automatic TOC, outline and page totals."""

    def __init__(self, filename: str, ctx: dict, **kw):
        super().__init__(filename, pagesize=A4, leftMargin=MARGIN_X, rightMargin=MARGIN_X, topMargin=MARGIN_TOP,
                         bottomMargin=MARGIN_BOTTOM, title=ctx["pdf_title"], author=T.BRAND_NAME,
                         subject=ctx["pdf_subject"], creator=f"{T.BRAND_NAME} {ctx['version']}",
                         keywords="DataPulse, analytics, e-commerce, RFM, recommendations", **kw)
        self.ctx = ctx
        self.total_pages = 0
        self._seen_pages = 0
        body = Frame(MARGIN_X, MARGIN_BOTTOM, CONTENT_W, PAGE_H - MARGIN_TOP - MARGIN_BOTTOM, id="body",
                     leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        cover = Frame(MARGIN_X, MARGIN_BOTTOM, CONTENT_W, 10, id="cover", leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0)
        self.addPageTemplates([
            PageTemplate("Cover", [cover], onPage=self._on_cover, onPageEnd=lambda c, d: draw_watermark(c, True)),
            PageTemplate("Body", [body], onPage=self._on_body, onPageEnd=lambda c, d: draw_watermark(c, False)),
        ])

    def beforeDocument(self):
        self.total_pages = self._seen_pages or self.total_pages   # page count of the previous pass
        self._seen_pages = 0

    def afterPage(self):
        self._seen_pages = max(self._seen_pages, self.page)

    def _on_cover(self, c, doc):
        draw_cover(c, self.ctx)
        draw_header(c, self, self.ctx, dark=True)
        draw_footer(c, self, self.ctx, dark=True)

    def _on_body(self, c, doc):
        draw_header(c, self, self.ctx)
        draw_footer(c, self, self.ctx)

    def afterFlowable(self, flowable):
        if isinstance(flowable, SectionTitle):                    # TOC entry + clickable PDF outline
            self.canv.bookmarkPage(flowable.key)
            self.canv.addOutlineEntry(flowable.toc_text, flowable.key, 0, 0)
            self.notify("TOCEntry", (0, flowable.toc_text, self.page, flowable.key))


def make_toc(styles: dict) -> TableOfContents:
    toc = TableOfContents()
    toc.dotsMinLevel = 0
    toc.rightColumnWidth = 28
    toc.levelStyles = [ParagraphStyle("toc0", fontName="Helvetica", fontSize=11.4, leading=26, textColor=NAVY_800,
                                      leftIndent=2, firstLineIndent=0, alignment=TA_LEFT)]
    return toc
