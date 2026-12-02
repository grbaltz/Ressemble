#!/usr/bin/env python3
"""
Turns a Plan 360 "sheets for update" report (a flat PDF) into a copy with
form fields: every line item gets an "Updated value" box and a "Comments" box, so
the reviewer can fill in what should change.

    python make_fillable.py "Client report.pdf"
    python make_fillable.py "Client report.pdf" -o "Client report - to fill in.pdf"

The report's own look is kept: each row is cut out of the original page and
placed, unchanged, onto a new page. Only the arrangement changes -- one
column per page (side-by-side tables are stacked, three-across detail cards
become one entry per row) so there's room for the boxes next to each entry.

Which rows get boxes:
  * a line item with a dollar amount: "Updated value" and "Comments"
  * any other line item (a date, an owner, a rate...): "Comments" only
  * each cell of a three-across "Label: value" card counts as a line item
  * section headings, sub-headings, column headers and totals: none (totals
    are calculated, so there's nothing to type over)
  * "No ... has been defined" placeholders: none, there's nothing to update

Needs only PyMuPDF. Runs on its own from the command line, and Ressemble's
Tools menu uses convert() from here.
"""
import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

# --- output page geometry (points) ---

LEFT = 36.0
RIGHT = 750.0              # where the report's own rules end
TOP = 36.0                 # first line on a page with no title
BODY_BOTTOM_GAP = 5.0      # space kept above the footer text
HEADER_GAP = 8.0           # between the title block and the first row

CAPTION_H = 11.0           # the "Updated value / Comments" labels above the boxes
MIN_ROW_H = 28.0           # a row with boxes is never shorter than this
FIELD_H = 22.0
FIELD_FONT_SIZE = 11.0     # what people type in the boxes (the report itself is 9)
FIELD_GAP = 12.0           # between the entry and the first box
NEW_W = 124.0
BOX_GAP = 8.0
INLINE_MAX = 380.0         # wider entries put their boxes underneath instead
WIDE_NEW_W = 150.0

# How the report draws things, used to tell rows apart.
DARK_RULE_LUMA = 0.4       # a dark rule sits under a section heading
CELL_GAP = 7.0             # words further apart than this are separate cells
SAME_COLUMN_GAP = 20.0     # a gap this wide splits a page into columns
MAX_GAP_ABOVE = 26.0       # spacing carried over from the original
RULE_CLEARANCE = 0.8       # how far a cut-out stays from the separators around it

FIELD_FILL = (0.97, 0.98, 1.0)
FIELD_BORDER = (0.55, 0.64, 0.75)
CAPTION_COLOR = (0.40, 0.45, 0.50)

PAGE_NUMBER = re.compile(r"Page\s+\d+\s+of\s+\d+")
MONEY = re.compile(r"\$\s?\d")
EMPTY_NOTICE = re.compile(r"^no\b.*\b(has|have)\s+(not\s+)?been\s+\w+\.?$", re.IGNORECASE)


# --- reading the source page ---

@dataclass
class Span:
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    font: str
    bold: bool
    italic: bool
    text: str
    origin: tuple

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2


@dataclass
class Rule:
    y: float
    x0: float
    x1: float
    color: tuple
    width: float

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    @property
    def dark(self):
        return luma(self.color) < DARK_RULE_LUMA


def luma(color):
    r, g, b = color
    return 0.299 * r + 0.587 * g + 0.114 * b


def read_spans(page):
    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for s in line["spans"]:
                if not s["text"].strip():
                    continue
                font = s["font"]
                spans.append(Span(
                    *s["bbox"], s["size"], font,
                    bool(s["flags"] & 16) or "bold" in font.lower(),
                    bool(s["flags"] & 2) or "italic" in font.lower(),
                    s["text"].strip(), s["origin"],
                ))
    return spans


def read_rules_and_fills(page):
    """Horizontal rules (stroked lines or very thin fills) and filled boxes."""
    rules, fills = [], []
    for d in page.get_drawings():
        r = d["rect"]
        if r.width >= 40 and r.height <= 2.5:
            color = d["color"] or d["fill"]
            if color:
                rules.append(Rule((r.y0 + r.y1) / 2, r.x0, r.x1, tuple(color), d["width"] or r.height or 1.0))
        elif d["fill"] and r.height > 2.5 and r.width > 5 and min(d["fill"]) < 0.99:
            fills.append(r)
    return rules, fills


def merge_intervals(intervals, gap):
    merged = []
    for x0, x1 in sorted(intervals):
        if merged and x0 - merged[-1][1] <= gap:
            merged[-1][1] = max(merged[-1][1], x1)
        else:
            merged.append([x0, x1])
    return [tuple(m) for m in merged]


# --- page furniture: title block and footer ---

@dataclass
class Furniture:
    header_bottom: float | None    # None: the page has no title block
    footer_top: float | None       # None: the page has no footer
    page_number: Span | None


def find_furniture(page, spans, rules):
    width, height = page.rect.width, page.rect.height

    titles = [s for s in spans if "georgia" in s.font.lower() and s.y0 < 140]
    header_bottom = None
    if titles:
        header_bottom = max(s.y1 for s in titles)
        logos = [i["bbox"][3] for i in page.get_image_info() if i["bbox"][1] < 100]
        header_bottom = max([header_bottom] + logos)

    footer_rule = None
    for r in rules:
        if r.y > 0.85 * height and r.x1 - r.x0 > 0.8 * width and r.dark:
            footer_rule = r
    footer_top = None
    page_number = None
    if footer_rule:
        # The small grey disclaimer sits directly above the rule: walk up
        # through its lines until the spacing opens up (that's the body).
        top = footer_rule.y
        lines = sorted((s for s in spans if s.size <= 8.5 and s.y1 <= footer_rule.y + 2),
                       key=lambda s: -s.y1)
        for s in lines:
            if top - s.y1 > 4:
                break
            top = min(top, s.y0)
        footer_top = top - 3
        page_number = next((s for s in spans if s.y0 > footer_rule.y and PAGE_NUMBER.fullmatch(s.text)), None)

    return Furniture(header_bottom, footer_top, page_number)


# --- cutting the body into rows ---

@dataclass
class Strip:
    page: int                  # source page
    clip: pymupdf.Rect         # region of the source page
    kind: str                  # heading | label | total | row
    text: str
    rule: Rule | None          # separator to redraw under it
    gap: float                 # blank space above it in the source
    context: str = ""
    keep_next: bool = False    # stays on the same page as what follows
    fields: bool = False       # gets boxes (always "Comments")
    money: bool = False        # ...and "Updated value" too: it holds a dollar amount
    column: int = 0            # which column of its source page it came from

    @property
    def wide(self):
        return self.fields and self.clip.width > INLINE_MAX


@dataclass
class Band:
    spans: list
    fills: list
    rule: Rule | None
    prev_rule: Rule | None
    column: tuple


def column_bands(column, body_top, body_bottom, spans, rules, fills):
    """The rows of one column: whatever sits between one separator and the next."""
    lo, hi = column[0] - 3, column[1] + 3
    col_rules = sorted((r for r in rules if lo <= r.cx <= hi), key=lambda r: r.y)
    deduped = []
    for r in col_rules:
        if deduped and abs(r.y - deduped[-1].y) < 1.0:
            if r.x1 - r.x0 > deduped[-1].x1 - deduped[-1].x0:
                deduped[-1] = r
            continue
        deduped.append(r)

    col_spans = [s for s in spans if lo <= s.cx <= hi]
    col_fills = [f for f in fills if lo <= (f.x0 + f.x1) / 2 <= hi]

    bands = []
    prev_y, prev_rule = body_top, None
    for rule in deduped + [None]:
        limit = rule.y if rule else body_bottom
        in_band_spans = [s for s in col_spans if prev_y < s.cy <= limit]
        in_band_fills = [f for f in col_fills if prev_y < (f.y0 + f.y1) / 2 <= limit]
        if in_band_spans or in_band_fills:
            bands.append(Band(in_band_spans, in_band_fills, rule, prev_rule, column))
        if rule:
            prev_y, prev_rule = rule.y, rule
    return bands


def split_cells(spans):
    """Words that sit close together belong to one cell of a row."""
    cells = merge_intervals([(s.x0, s.x1) for s in spans], CELL_GAP)
    return [(x0, x1, [s for s in spans if x0 - 0.5 <= s.cx <= x1 + 0.5]) for x0, x1 in cells]


def holds_money(text, cells):
    """A dollar amount, or a table row whose figures are dashed out (a $0
    account is still an amount someone may fill in)."""
    if MONEY.search(text):
        return True
    return len(cells) >= 2 and cells[-1][2][-1].text == "\u2014"


def is_labelled_card_row(spans):
    """A row of "Label: value" cells (bold label ending in a colon)."""
    return any(s.bold and s.text.endswith(":") for s in spans)


def band_strips(band, page_index, state):
    """Cuts one band into strips: usually one, or one per cell for a card row."""
    spans, fills, rule = band.spans, band.fills, band.rule
    col_x0 = band.column[0]

    ink_y0 = min([s.y0 for s in spans] + [f.y0 for f in fills])
    ink_y1 = max([s.y1 for s in spans] + [f.y1 for f in fills])
    # Kept clear of the neighbouring rules (a sliver of one would show as a
    # stray line) -- except next to a filled box, which sits flush against them.
    clear = 0.2 if fills else RULE_CLEARANCE
    floor = band.prev_rule.y + band.prev_rule.width / 2 + clear if band.prev_rule else -1e9
    top = max(ink_y0 - 4, floor)
    bottom = rule.y - rule.width / 2 - clear if rule else ink_y1 + 4

    text = " ".join(s.text for s in sorted(spans, key=lambda s: (round(s.y0), s.x0)))
    regular = [s for s in spans if not s.bold and not s.italic]

    if rule and rule.dark:
        kind = "heading"
    elif fills or text.lower().startswith("total"):
        kind = "total"
    elif regular:
        kind = "row"
    else:
        kind = "label"

    if kind == "heading":
        state["heading"], state["label"] = text, ""
    elif kind == "label":
        state["label"] = text
    context = " > ".join(p for p in (state["heading"], state["label"]) if p and p != text)

    # Blank space above, as the original had it (the clip's own padding counts).
    prev_bottom = state["prev_bottom"]
    gap = 6.0 if prev_bottom is None else max(0.0, min(MAX_GAP_ABOVE, top - prev_bottom))
    if kind == "heading":
        gap = max(gap, 12.0)
    state["prev_bottom"] = rule.y + rule.width / 2 if rule else bottom

    if kind == "row" and is_labelled_card_row(spans):
        strips = []
        for x0, x1, cell_spans in split_cells(spans):
            cell_top = max(min(s.y0 for s in cell_spans) - 3.5, top)
            cell_bottom = min(max(s.y1 for s in cell_spans) + 3.5, bottom)
            cell_text = " ".join(s.text for s in cell_spans)
            strips.append(Strip(
                page_index, pymupdf.Rect(x0 - 4, cell_top, x1 + 4, cell_bottom), "row",
                cell_text, rule, gap if not strips else 0.0, context, False,
                fields=not EMPTY_NOTICE.match(cell_text), money=bool(MONEY.search(cell_text)),
            ))
        return strips

    right = max([s.x1 for s in spans] + [f.x1 for f in fills]) + 4
    clip = pymupdf.Rect(col_x0, top, right, bottom)
    return [Strip(
        page_index, clip, kind, text, rule, gap, context,
        keep_next=kind in ("heading", "label"),
        fields=kind == "row" and not EMPTY_NOTICE.match(text),
        money=kind == "row" and holds_money(text, split_cells(spans)),
    )]


@dataclass
class SourcePage:
    index: int
    passthrough: bool
    furniture: Furniture
    width: float
    columns: list = field(default_factory=list)
    strips: list = field(default_factory=list)


def analyze_page(page, index):
    spans = read_spans(page)
    rules, fills = read_rules_and_fills(page)
    furniture = find_furniture(page, spans, rules)

    height = page.rect.height
    body_top = furniture.header_bottom if furniture.header_bottom is not None else 0.0
    body_bottom = furniture.footer_top if furniture.footer_top is not None else height
    body_spans = [s for s in spans if s.y0 >= body_top - 0.5 and s.y1 <= body_bottom + 0.5]
    body_rules = [r for r in rules if body_top <= r.y < body_bottom]
    body_fills = [f for f in fills if body_top - 1 <= f.y0 and f.y1 <= body_bottom + 1]

    result = SourcePage(index, False, furniture, page.rect.width)
    if not body_rules:
        # A cover or other page with no rows in it: kept exactly as it is.
        result.passthrough = True
        return result

    intervals = ([(r.x0, r.x1) for r in body_rules] + [(s.x0, s.x1) for s in body_spans]
                 + [(f.x0, f.x1) for f in body_fills])
    columns = merge_intervals(intervals, SAME_COLUMN_GAP)

    state = {"heading": "", "label": "", "prev_bottom": None}
    result.columns = columns
    for number, column in enumerate(columns):
        state["prev_bottom"] = None
        for band in column_bands(column, body_top, body_bottom, body_spans, body_rules, body_fills):
            for strip in band_strips(band, index, state):
                strip.column = number
                result.strips.append(strip)
    return result


# --- laying the strips out on new pages ---

@dataclass
class Placed:
    strip: Strip
    y: float                   # top of the row (after its gap)
    height: float


@dataclass
class OutPage:
    source: int                # the source page its footer comes from
    header: tuple | None = None            # (source page, clip)
    placed: list = field(default_factory=list)
    passthrough: bool = False
    body_top: float = TOP
    bottom: float = 0.0


def row_height(strip):
    h = strip.clip.height
    if not strip.fields:
        return h
    if strip.wide:
        return h + 3 + CAPTION_H + FIELD_H + 4
    return max(h, MIN_ROW_H)


def groups_of(strips):
    """Runs of headings/labels together with the row they introduce."""
    group = []
    for s in strips:
        group.append(s)
        if not s.keep_next:
            yield group
            group = []
    if group:
        yield group


def reading_order(group):
    """The strips of a titled page and the untitled pages that continue it,
    in the order to read them. A page with two columns (say assets on the
    left and liabilities on the right) is read column by column, and a
    continuation page's rows rejoin the column they continue -- so assets
    carry on from assets, not from the liabilities that happened to share
    the page before. Anything wider than a column (a grand-total bar) goes
    last."""
    first = group[0]
    lanes = [[] for _ in first.columns]
    spanning = []
    for strip in first.strips:
        lanes[strip.column].append(strip)
    for page in group[1:]:
        for strip in page.strips:
            lane = next((i for i, (x0, x1) in enumerate(first.columns)
                         if strip.clip.x0 >= x0 - 3 and strip.clip.x1 <= x1 + 12), None)
            (spanning if lane is None else lanes[lane]).append(strip)
    ordered = [strip for lane in lanes for strip in lane] + spanning

    # A total never starts a page on its own: it stays with the row above it.
    for above, strip in zip(ordered, ordered[1:]):
        if strip.kind == "total":
            above.keep_next = True
    return ordered


def page_groups(pages):
    """Titled pages with the untitled ones that continue them; pages that
    are kept as they are (the cover) stand alone."""
    group = []
    for page in pages:
        if page.passthrough:
            if group:
                yield group
                group = []
            yield [page]
        elif page.furniture.header_bottom is not None and group:
            yield group
            group = [page]
        else:
            group.append(page)
    if group:
        yield group


def layout(pages, page_height):
    out = []
    current = None
    y = 0.0

    footer_page = next((p for p in pages if not p.passthrough and p.furniture.footer_top is not None), None)
    footer_top = footer_page.furniture.footer_top if footer_page else None

    def start_page(source, header=None, header_bottom=0.0):
        nonlocal current, y
        current = OutPage(source, header)
        current.bottom = (footer_top if footer_top is not None else page_height) - BODY_BOTTOM_GAP
        top = header_bottom + HEADER_GAP if header else TOP
        current.body_top = top
        y = top + CAPTION_H
        out.append(current)

    for group in page_groups(pages):
        lead = group[0]
        if lead.passthrough:
            out.append(OutPage(lead.index, passthrough=True))
            continue

        f = lead.furniture
        if f.header_bottom is not None:
            clip = pymupdf.Rect(0, 0, lead.width, f.header_bottom + 4)
            start_page(lead.index, (lead.index, clip), f.header_bottom + 4)
        else:
            start_page(lead.index)

        def height_of(g, first_on_page):
            return sum(row_height(s) + (0 if (first_on_page and i == 0) else s.gap) for i, s in enumerate(g))

        context = {"heading": None, "label": None}

        def place(strip, gap):
            nonlocal y
            y += gap
            h = row_height(strip)
            current.placed.append(Placed(strip, y, h))
            y += h
            if strip.kind == "heading":
                context["heading"], context["label"] = strip, None
            elif strip.kind == "label":
                context["label"] = strip

        def continue_on_new_page(strip):
            """A new page in the middle of a section: a row that lost its
            heading and item title is repeated under them, as in the original."""
            start_page(lead.index)
            if strip.kind != "row":
                return 0.0
            repeated = [context[k] for k in ("heading", "label") if context[k]]
            for i, title in enumerate(repeated):
                place(title, 0.0 if i == 0 else 6.0)
            return strip.gap if repeated else 0.0

        batches = list(groups_of(reading_order(group)))
        hard_bottom = (footer_top if footer_top is not None else page_height) - 2.0
        for number, strips in enumerate(batches):
            first = not current.placed
            # The very last strips of a section (a grand-total bar, say) are
            # squeezed in rather than stranded alone on a page of their own.
            squeeze = number == len(batches) - 1 and not any(s.fields for s in strips)
            limit = hard_bottom if squeeze else current.bottom
            tight = 4.0 if squeeze else None

            def gap_of(i, s, on_first):
                if on_first and i == 0:
                    return 0.0
                return min(s.gap, tight) if tight is not None else s.gap

            needed = sum(row_height(s) + gap_of(i, s, first) for i, s in enumerate(strips))
            if not first and y + needed > limit:
                carried = continue_on_new_page(strips[0])
                first = not carried and not current.placed
                start_gap = carried
            else:
                start_gap = None

            for i, s in enumerate(strips):
                gap = start_gap if (i == 0 and start_gap is not None) else gap_of(i, s, first)
                if current.placed and y + gap + row_height(s) > limit:
                    gap = continue_on_new_page(s)
                place(s, gap)
    return out


# --- drawing the new document ---

def slug(text, limit=24):
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")[:limit]


def field_columns(inline_width):
    """x positions of the "Updated value" and "Comments" boxes beside an entry."""
    x_new = LEFT + inline_width + FIELD_GAP
    x_notes = x_new + NEW_W + BOX_GAP
    return x_new, x_notes


def add_field(page, rect, name, tooltip, multiline=False):
    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.field_name = name
    w.field_label = tooltip
    w.rect = rect
    w.text_font = "Helv"
    w.text_fontsize = FIELD_FONT_SIZE
    w.text_color = (0, 0, 0)
    w.fill_color = FIELD_FILL
    w.border_color = FIELD_BORDER
    w.border_width = 0.75
    if multiline:
        w.field_flags = pymupdf.PDF_TX_FIELD_IS_MULTILINE
    page.add_widget(w)


def caption(page, x, y, text):
    page.insert_text((x, y), text, fontname="hebo", fontsize=7, color=CAPTION_COLOR)


def draw_page_number(page, number_span, text):
    if number_span is None:
        return
    box = pymupdf.Rect(number_span.x0 - 3, number_span.y0 - 1, number_span.x1 + 6, number_span.y1 + 1)
    page.draw_rect(box, color=None, fill=(1, 1, 1))
    width = pymupdf.get_text_length(text, fontname="helv", fontsize=number_span.size)
    page.insert_text(
        (number_span.x1 - width, number_span.origin[1]), text,
        fontname="helv", fontsize=number_span.size, color=(0.306, 0.341, 0.4),
    )


def render(src, infos, out_pages, inline_width):
    out = pymupdf.open()
    width, height = src[0].rect.width, src[0].rect.height
    x_new, x_notes = field_columns(inline_width)
    notes_w = RIGHT - x_notes
    total = len(out_pages)
    field_count = 0
    money_count = 0

    footer_source = next((i for i in infos if i.furniture.footer_top is not None and not i.passthrough), None)

    for number, op in enumerate(out_pages, start=1):
        info = infos[op.source]
        if op.passthrough:
            out.insert_pdf(src, from_page=op.source, to_page=op.source)
            page = out[-1]
            draw_page_number(page, info.furniture.page_number, f"Page {number} of {total}")
            continue

        page = out.new_page(width=width, height=height)
        if op.header:
            pno, clip = op.header
            page.show_pdf_page(clip, src, pno, clip=clip, keep_proportion=False)

        footer = footer_source or info
        if footer.furniture.footer_top is not None:
            clip = pymupdf.Rect(0, footer.furniture.footer_top, width, height)
            page.show_pdf_page(clip, src, footer.index, clip=clip, keep_proportion=False)
            draw_page_number(page, footer.furniture.page_number, f"Page {number} of {total}")

        if any(p.strip.money for p in op.placed):
            caption(page, x_new + 2, op.body_top + 8, "UPDATED VALUE")
        if any(p.strip.fields for p in op.placed):
            caption(page, x_notes + 2, op.body_top + 8, "COMMENTS")

        for placed in op.placed:
            s, y, h = placed.strip, placed.y, placed.height
            strip_h = s.clip.height
            offset = (h - strip_h) / 2 if (s.fields and not s.wide) else 0.0
            dest = pymupdf.Rect(LEFT, y + offset, LEFT + s.clip.width, y + offset + strip_h)
            page.show_pdf_page(dest, src, s.page, clip=s.clip, keep_proportion=False)

            if s.rule:
                page.draw_line((LEFT, y + h), (RIGHT, y + h), color=s.rule.color, width=s.rule.width)

            if not s.fields:
                continue
            field_count += 1
            tag = f"r{field_count:03d}_{slug(s.text)}"
            tip = f"{s.context} > {s.text}" if s.context else s.text
            if s.wide:
                cap_y = y + strip_h + 3
                box_y = cap_y + CAPTION_H
                new_x, new_w = LEFT + 4, WIDE_NEW_W
                notes_x = new_x + new_w + BOX_GAP
                if not s.money:
                    notes_x = new_x
                if s.money:
                    caption(page, new_x + 2, cap_y + 8, "UPDATED VALUE")
                caption(page, notes_x + 2, cap_y + 8, "COMMENTS")
                new_rect = pymupdf.Rect(new_x, box_y, new_x + new_w, box_y + FIELD_H)
                notes_rect = pymupdf.Rect(notes_x, box_y, RIGHT, box_y + FIELD_H)
            else:
                box_y = y + (h - FIELD_H) / 2
                new_rect = pymupdf.Rect(x_new, box_y, x_new + NEW_W, box_y + FIELD_H)
                notes_rect = pymupdf.Rect(x_notes, box_y, x_notes + notes_w, box_y + FIELD_H)
            if s.money:
                add_field(page, new_rect, f"{tag}_updated", f"Updated value: {tip}")
                money_count += 1
            add_field(page, notes_rect, f"{tag}_comments", f"Comments: {tip}", multiline=True)

    return out, field_count, money_count


def convert(input_path, output_path):
    """Writes the fillable copy and returns (pages in, pages out, line items
    with a Comments box, of those how many also have an Updated value box).
    Raises ValueError, with a message fit to show a person, when the file
    can't be converted."""
    try:
        src = pymupdf.open(input_path)
    except Exception as exc:
        raise ValueError("Couldn't read that PDF.") from exc
    if src.needs_pass:
        raise ValueError("That PDF is password protected.")
    if len(src) == 0:
        raise ValueError("That PDF has no pages.")

    infos = [analyze_page(page, index) for index, page in enumerate(src)]

    inline = [s.clip.width for i in infos for s in i.strips if s.fields and not s.wide]
    inline_width = max(inline, default=300.0)

    out_pages = layout(infos, src[0].rect.height)
    out, field_count, money_count = render(src, infos, out_pages, inline_width)
    if field_count == 0:
        raise ValueError("No line items found. Is this a Plan 360 report?")

    out.set_metadata({k: v for k, v in src.metadata.items() if k not in ("producer", "creator")})
    out.save(output_path, garbage=3, deflate=True)
    return len(src), len(out), field_count, money_count


def main():
    parser = argparse.ArgumentParser(description="Add 'Updated value' and 'Comments' form fields to every line item of a Plan 360 report PDF.")
    parser.add_argument("pdf", help="the report to convert")
    parser.add_argument("-o", "--output", help="where to write the result (default: next to the input, with '- fillable' added)")
    args = parser.parse_args()

    source = Path(args.pdf)
    if not source.is_file():
        sys.exit(f"Can't find {source}")
    output = Path(args.output) if args.output else source.with_name(f"{source.stem} - fillable.pdf")
    if output.resolve() == source.resolve():
        sys.exit("The output would overwrite the original; choose a different -o name.")

    try:
        pages_in, pages_out, items, amounts = convert(str(source), str(output))
    except ValueError as exc:
        sys.exit(str(exc))
    print(f"{source.name}: {pages_in} pages -> {pages_out} pages")
    print(f"{items} line items with a Comments box, {amounts} of them (dollar amounts) also with Updated value")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
