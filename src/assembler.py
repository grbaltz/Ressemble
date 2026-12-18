# import pandas as pd
from os import path
from pathlib import Path
from glob import glob
import shutil
import json
import re
import sys
import itertools
import tempfile
import traceback
import pymupdf
from datetime import date, timedelta
from src.paths import (
    PAGES_CONFIG_PATH,
    TEMPLATE_CONFIG_PATH,
    BASE_DATA_PATH,
    TEAR_SHEETS_PATH,
    EXPORT_PATH,
    FONTS_DIR,
)
from src.advisors import advisor_combo_file

AVENIR_BLACK_FONT_FILE = str(FONTS_DIR / "Avenir Black.ttf")

# Windows and macOS both ship the genuine, fully-glyphed Microsoft Times
# New Roman that a real Word/Office-produced report template was actually
# set in. The bundled copy (src/fonts/Times New Roman.ttf) is a
# metric-compatible substitute -- it exists so a system with no real Times
# New Roman (Linux, mainly) still has something to render the cover date
# with, but its letterforms don't actually match: verified by comparing a
# generated cover date against the same text in a real report side by
# side, same size/position -- the digits and comma are visibly different
# shapes despite both fonts reporting identical name/metrics. Preferring
# the genuine system font when it's present avoids that mismatch entirely.
_SYSTEM_TIMES_NEW_ROMAN_CANDIDATES = {
    "win32": [r"C:\Windows\Fonts\times.ttf"],
    "darwin": [
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
        "/Library/Fonts/Times New Roman.ttf",
    ],
}.get(sys.platform, [])


def _resolve_times_new_roman():
    for candidate in _SYSTEM_TIMES_NEW_ROMAN_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return str(FONTS_DIR / "Times New Roman.ttf")


TIMES_NEW_ROMAN_FONT_FILE = _resolve_times_new_roman()

# Same reasoning as Times New Roman above -- prefer the genuine system
# Arial a real report's page numbers were actually set in, falling back to
# the bundled Arial-metric-compatible substitute only where no genuine
# copy exists.
_SYSTEM_ARIAL_CANDIDATES = {
    "win32": [r"C:\Windows\Fonts\arial.ttf"],
    "darwin": [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
    ],
}.get(sys.platform, [])


def _resolve_arial():
    for candidate in _SYSTEM_ARIAL_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return str(FONTS_DIR / "LiberationSans-Regular.ttf")


MODEL_PATTERN = re.compile(r"Model:\s*(.+)")
# "Income Ladder (5-Year Treasury)" / "Laddered Income (3-Year Corporate)"
LADDER_MODEL_PATTERN = re.compile(
    r"^(?:Income Ladder|Laddered Income)\s*\(\s*(\d+)[- ]Year\s+(Corporate|Treasury)\s*\)$",
    re.IGNORECASE,
)

# Which template slots belong to each optional section of the report.
# Neither source is required: a meeting with no financial plan update has
# no EMX file, one with no performance review has no Black Diamond file,
# and a report can be run without either.
#
# A section is more than its substitution placeholders -- it also owns the
# title/divider pages that announce it ("Plan 360" ahead of the EMX pages,
# the three "Portfolio & Allocation" pages ahead of the BD ones). Dropping
# the placeholder but keeping those would leave the report announcing a
# section that never arrives, so an absent source drops every slot listed
# here and the report reads as a complete one without it.
SECTION_SLOTS = {
    "emx": {"emx", "plan360Title"},
    "bd": {"bd", "portfolioAllAccounts", "portfolioIndividualAccount", "portfolioGeneric"},
}

# Page-number footer style verified against a real report (Arial, 8pt,
# solid black) -- rather than the muted-gray Times New Roman previously
# used here, which didn't match.
PAGE_NUMBER_FONT_FILE = _resolve_arial()
PAGE_NUMBER_COLOR = 0
PAGE_NUMBER_SIZE = 8
# Right margin is tighter than the bottom one so the number sits clear of
# template content near the bottom-right corner.
PAGE_NUMBER_MARGIN_X = 12
PAGE_NUMBER_MARGIN_Y = 12

def assemble_report(log, progress, advisors_filename, client_name, enrolled, target_date=None, include_page_numbers=True, include_plan_360=True):
    print("assemble")

    # Set by whichever portfolio-title slot was just processed, consumed
    # by the very next "bd" placeholder -- see the case "bd" handler
    # below for why a raw incrementing slot counter isn't enough here.
    bd_pending_dirs = []
    view360_slot = 1

    # assemble array of files in order, then combine them
    report_pages = []
    temp_files = []
    
    ###
    # loop across all files in template.pages
    # check if page is placeholder
    #   if yes -> check if emx/bd -> insert emx/bd1/bd2
    #   if no -> insert page
    ###
    
    with open(TEMPLATE_CONFIG_PATH, "r") as t:
        template = json.load(t)

    sources = template.get("sources") or {}
    emx_dir = sources.get("emx_dir")
    blackdiamond_dir = sources.get("blackdiamond_dir")

    # A source counts as present only if it actually split into pages --
    # a path recorded for a file that produced nothing would otherwise
    # leave the section's placeholders in the report with no content to
    # replace them.
    emx_pages = sorted_pdfs(emx_dir)
    has_emx = bool(emx_pages)
    has_bd = bool(blackdiamond_dir) and any(
        sorted_pdfs(Path(blackdiamond_dir) / f"bd{slot}") for slot in (1, 2)
    )

    omitted_slots = set()
    if not has_emx:
        log("No EMX pages provided -- omitting the EMX section.")
        omitted_slots |= SECTION_SLOTS["emx"]
    if not has_bd:
        log("No Black Diamond pages provided -- omitting the Black Diamond section.")
        omitted_slots |= SECTION_SLOTS["bd"]
    if not include_plan_360:
        # Independent of (and on top of) the EMX-driven omission above --
        # plan360Title is already dropped whenever there's no EMX source;
        # this drops it (and the Plan 360 disclaimer, which isn't tied to
        # EMX at all) even when EMX pages ARE present, per this checkbox.
        # The agenda's "Plan 360" bullet is a partial edit to a page kept
        # in the report either way, so it's handled in case "agenda"
        # below rather than here.
        log("Plan 360 excluded -- omitting its title and disclaimer pages.")
        omitted_slots |= {"plan360Title", "plan360Disclaimer"}

    # Number of accounts is however many pages ended up in bd2 -- the same
    # sorted, one-page-per-account set the tear-sheet model lookup reads.
    bd_account_count = len(sorted_pdfs(Path(blackdiamond_dir) / "bd2")) if has_bd else 0

    total_pages = len(template["pages"])

    for i, page in enumerate(template["pages"]):
        print(f"page: {page}")

        if progress:
            progress(i + 1, total_pages)

        # Every page of an omitted section goes -- its placeholders and
        # the title pages that label it alike.
        if page.get("slot") in omitted_slots:
            print(f"skipping {page['slot']} page (section omitted)")
            continue

        # check if placeholder
        if not page.get("placeholder") and not page.get("slot"):
            report_pages.append(page["filename"])
            continue
        
        match page["slot"]:
            case "cover":
                print("Cover slot")

                # Work on a throwaway copy so the source template page
                # (page["filename"]) stays pristine and reusable next run.
                cover_page = make_working_copy(page["filename"])
                temp_files.append(cover_page)

                old_text = "The ### Household"
                new_text = "The " + client_name + " Household"
                replace_cover_name(cover_page, old_text, new_text, AVENIR_BLACK_FONT_FILE)

                date_text = format_report_date(target_date or next_monday())
                replace_text_with_formatting(cover_page, "Date, Year", date_text, TIMES_NEW_ROMAN_FONT_FILE)

                report_pages.append(cover_page)
            case "agenda":
                print("Agenda slot")

                if include_plan_360:
                    report_pages.append(page["filename"])
                else:
                    # Same working-copy pattern as the cover page above --
                    # the source split-page file stays untouched/reusable.
                    agenda_page = make_working_copy(page["filename"])
                    temp_files.append(agenda_page)
                    remove_agenda_plan360_line(agenda_page)
                    report_pages.append(agenda_page)
            case "portfolioAllAccounts" | "portfolioIndividualAccount":
                print(f"{page['slot']} slot")

                # These two only appear when there's more than one BD
                # account -- a single account uses the generic title page
                # instead (portfolioGeneric case below). Each pairs with
                # its own bd-folder (bd1 for the combined view, bd2 for
                # individual accounts) via bd_pending_dirs -- see the
                # comment on case "bd" below for why that pairing has to
                # happen here rather than by position.
                if bd_account_count == 1:
                    print(f"skipping {page['slot']} title page (single account)")
                    bd_pending_dirs = []
                else:
                    report_pages.append(page["filename"])
                    bd_folder = "bd1" if page["slot"] == "portfolioAllAccounts" else "bd2"
                    bd_pending_dirs = [Path(blackdiamond_dir) / bd_folder]
            case "portfolioGeneric":
                print("portfolioGeneric slot")

                # The single-account alternative to the two titles above.
                # With both of those skipped, this is the only title left
                # in the section, so it carries the overview (bd1) pages as
                # well as the account (bd2) page -- in the same order the
                # multi-account layout shows them. Pairing it with bd2
                # alone used to drop every overview page from
                # single-account reports.
                if bd_account_count == 1:
                    report_pages.append(page["filename"])
                    bd_pending_dirs = [Path(blackdiamond_dir) / "bd1", Path(blackdiamond_dir) / "bd2"]
                else:
                    print("skipping portfolioGeneric title page (multiple accounts)")
                    bd_pending_dirs = []
            case "advisors":
                print("Advisors slot")

                # The user-provided advisors PDF (see src/advisors.py) is
                # split one page per pre-designed team combination, not one
                # page per person -- so only an exact combination match has
                # a real page to insert here.
                selected_advisors = template.get("selected_advisors") or []
                advisor_pdf = advisor_combo_file(selected_advisors)

                if not advisor_pdf:
                    print(f"no advisors page found for combination {selected_advisors}")
                    report_pages.append(page["filename"])
                    continue

                report_pages.append(str(advisor_pdf))
            case "emx":
                print("EMX slot")
                # The no-source case never reaches here -- the whole EMX
                # section is dropped up front when there's nothing to
                # substitute in (see omitted_slots).
                for p in emx_pages:
                    print(f"page {str(p)}")
                    report_pages.append(str(p))
            case "bd":
                print("Black Diamond slot")
                # As with EMX above, a missing source has already dropped
                # this page along with the rest of its section as a whole.
                #
                # Within the section, though, this placeholder isn't tied
                # to a fixed bd-folder number -- the template repeats it
                # once after portfolioAllAccounts, once after
                # portfolioIndividualAccount, and once after
                # portfolioGeneric (the latter two are the *same*
                # placeholder page, reused, since only one of that pair is
                # ever shown). Whichever of those title cases ran just
                # before this one decided whether it belongs in the
                # report at all, and which bd-folders it pairs with, via
                # bd_pending_dirs -- so a skipped title's own placeholder
                # correctly contributes nothing here, instead of falling
                # back to inserting the wrong (or a nonexistent) folder.
                pending_dirs = bd_pending_dirs
                bd_pending_dirs = []

                if not pending_dirs:
                    print("skipping bd placeholder (preceding title page was omitted)")
                    continue

                for pages in pending_dirs:
                    report_pages.extend(bd_folder_pages(pages))
            case "view360":
                print("View360 slot")

                # Two variant pages, in template order: 1st = not enrolled
                # pitch, 2nd = enrolled confirmation. Only the one matching
                # the client's actual enrollment status gets included.
                is_enrolled_page = view360_slot == 2

                if is_enrolled_page == bool(enrolled):
                    report_pages.append(page["filename"])
                else:
                    print(f"skipping view360 page {view360_slot} (enrolled={enrolled})")

                view360_slot += 1
            case _:
                print("no slot saved")
                report_pages.append(page["filename"])
                continue

    print(f"Report pages: {report_pages}")
    try:
        log(f"Merging {len(report_pages)} pages into the final report…")
        report_path = merge_pdfs(report_pages, f"{EXPORT_PATH}/report_{date.today()}.pdf")
        if include_page_numbers:
            log("Adding page numbers…")
            add_page_numbers(report_path, skip_pages=1)
        log(f"Saved report to {report_path}")
    finally:
        for temp_file in temp_files:
            Path(temp_file).unlink(missing_ok=True)
    print(f"report_page: {report_path}")
    return report_path


class _QueueWriter:
    """File-like stand-in for stdout/stderr in the assembly subprocess, so
    this module's print() diagnostics land in the GUI's Details log too."""

    def __init__(self, queue):
        self._queue = queue
        self._buffer = ""

    def write(self, text):
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._queue.put(("log", line))
        return len(text)

    def flush(self):
        if self._buffer:
            self._queue.put(("log", self._buffer))
            self._buffer = ""


def assemble_report_in_subprocess(queue, kwargs):
    """Entry point for running assemble_report() in its own process.

    PyMuPDF holds the GIL through long calls like the final merge/save, so
    run on a thread it froze the whole GUI (stuck at "page N of N", Details
    unclickable) and couldn't be interrupted. A separate process keeps the
    GUI responsive and can be terminated. Everything is reported back over
    `queue` as ("log", text), ("progress", current, total), then exactly
    one of ("done", report_path) or ("error", traceback_text).
    """
    sys.stdout = sys.stderr = _QueueWriter(queue)
    try:
        report_path = assemble_report(
            log=lambda message: queue.put(("log", message)),
            progress=lambda current, total: queue.put(("progress", current, total)),
            **kwargs,
        )
        sys.stdout.flush()
        queue.put(("done", report_path))
    except Exception:
        sys.stdout.flush()
        queue.put(("error", traceback.format_exc()))

def bd_folder_pages(pages):
    """The report pages for one Black Diamond folder -- bd1 (overview)
    pages as-is, or bd2 (per-account) pages with their tear sheets."""
    print(f"pages: {pages}")
    sorted_pages = sorted_pdfs(pages)
    result = []

    if pages.name != "bd2":
        for p in sorted_pages:
            print(f"page {str(p)}")
            result.append(str(p))
        return result

    # One tear sheet per distinct model, inserted right before that
    # model's first account page here -- not one per account. Accounts are
    # sorted by portfolio value (see get_bd_order() in scanner.py), not by
    # model, so a repeat of the same model is rarely adjacent to its first
    # occurrence; it still only gets a tear sheet that first time, however
    # many accounts later the repeat turns up.
    #
    # Accounts with no tear sheet (no model found, or a model like Aperio
    # or Custom with no tear sheet file) all go first -- straight after the
    # "By Individual Account" title page -- so they aren't wedged in among
    # the tear-sheet pie charts; each group keeps the sorted order.
    tear_sheets = {}
    without_sheet, with_sheet = [], []
    for p in sorted_pages:
        model = extract_account_model(p)

        if not model:
            print(f"no model found on {p}")
        elif model not in tear_sheets:
            tear_sheets[model] = find_tear_sheet_for_model(model)

        if model and tear_sheets[model]:
            with_sheet.append((p, model))
        else:
            without_sheet.append(p)

    for p in without_sheet:
        print(f"page {str(p)}")
        result.append(str(p))

    seen_models = set()
    for p, model in with_sheet:
        if model not in seen_models:
            seen_models.add(model)
            result.append(str(tear_sheets[model]))

        print(f"page {str(p)}")
        result.append(str(p))

    return result

# Marks content as a footer in the PDF sense: page furniture, not part of
# the document's own text. This is the standard (ISO 32000) way to flag
# running footers, which is what Acrobat itself does for the ones it adds.
# It does not hook the numbers up to Acrobat's Header & Footer dialog --
# that keeps its own settings in an undocumented Adobe-only structure no
# open library can write -- but it does tell readers and printers what
# they are, and screen readers skip them.
FOOTER_MARKER_START = b"/Artifact <</Type /Pagination /Subtype /Footer /Attached [/Bottom]>> BDC\n"
FOOTER_MARKER_END = b"\nEMC\n"


def mark_as_footer(doc, page, existing_content_xrefs):
    """Wraps whatever content `page` gained since `existing_content_xrefs`
    was taken (the page number just inserted) in a footer artifact."""
    for xref in page.get_contents():
        if xref in existing_content_xrefs:
            continue
        doc.update_stream(xref, FOOTER_MARKER_START + doc.xref_stream(xref) + FOOTER_MARKER_END)


def add_page_numbers(pdf_path, skip_pages=1):
    doc = pymupdf.open(pdf_path)

    fontname = Path(PAGE_NUMBER_FONT_FILE).stem.replace(" ", "-")
    color = int_to_rgb(PAGE_NUMBER_COLOR)
    font = pymupdf.Font(fontfile=PAGE_NUMBER_FONT_FILE)

    for page_num in range(skip_pages, len(doc)):
        page = doc[page_num]
        page.insert_font(fontname=fontname, fontfile=PAGE_NUMBER_FONT_FILE)

        # The cover (page_num 0) counts as page "1" even though it's
        # unlabeled, so labels are just the 1-indexed page number.
        label = str(page_num + 1)
        text_width = font.text_length(label, fontsize=PAGE_NUMBER_SIZE)

        x = page.rect.width - PAGE_NUMBER_MARGIN_X - text_width
        y = page.rect.height - PAGE_NUMBER_MARGIN_Y

        existing = set(page.get_contents())
        page.insert_text((x, y), label, fontname=fontname, fontsize=PAGE_NUMBER_SIZE, color=color)
        mark_as_footer(doc, page, existing)

    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()

def make_working_copy(source_path):
    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", prefix="cover_", delete=False)
    tmp.close()
    shutil.copy2(source_path, tmp.name)
    return tmp.name

def next_monday(today=None):
    today = today or date.today()
    days_ahead = (7 - today.weekday()) % 7
    return today + timedelta(days=days_ahead)

def format_report_date(d):
    return f"{d.strftime('%B')} {d.day}, {d.year}"

def sorted_pdfs(directory):
    """The PDFs directly in `directory`, in the page order their numeric
    filenames imply. Empty for a missing directory or a None path, so it
    doubles as the "is this source actually here?" test."""
    if not directory:
        return []

    directory = Path(directory)

    if not directory.is_dir():
        return []

    return sorted(directory.glob("*.pdf"), key=lambda x: numeric_key(x.name))

def numeric_key(filename):
    parts = re.split(r'(\d+)', filename)
    return [int(p) if p.isdigit() else p for p in parts]

def extract_account_model(pdf_path):
    doc = pymupdf.open(pdf_path)
    text = doc[0].get_text()
    doc.close()

    match = MODEL_PATTERN.search(text)
    return match.group(1).strip() if match else None

def tear_sheet_slug_for_model(model):
    """The file slug a model's tear sheet is stored under.

    Most models are named identically on the account page and the tear
    sheet ("Balanced Income" -> balanced_income). The laddered-income
    models are the exception: the account page calls them "Income Ladder
    (5-Year Treasury)" while the tear sheet is titled "Laddered Income /
    5-Year Treasury" and filed as laddered_income_5y_treasury (see
    src/tear_sheets.py), so those names have to be translated."""
    ladder = LADDER_MODEL_PATTERN.match(model.strip())
    if ladder:
        years, kind = ladder.groups()
        return f"laddered_income_{years}y_{kind.lower()}"

    return model.lower().replace(" ", "_")


def find_tear_sheet_for_model(model):
    slug = tear_sheet_slug_for_model(model)
    tear_sheet = TEAR_SHEETS_PATH / f"{slug}.pdf"

    if not tear_sheet.exists():
        print(f"no tear sheet found for model '{model}' (expected {tear_sheet})")
        return None

    return tear_sheet

def merge_pdfs(pdf_list, output_path):
    merged_pdf = pymupdf.open()

    for pdf_path in pdf_list:
        pdf_document = pymupdf.open(pdf_path)
        merged_pdf.insert_pdf(pdf_document)
        pdf_document.close()    

    # saved_path = merged_pdf.name

    merged_pdf.save(output_path)
    merged_pdf.close()

    return output_path

def int_to_rgb(color_int):
    r = ((color_int >> 16) & 0xFF) / 255
    g = ((color_int >> 8) & 0xFF) / 255
    b = (color_int & 0xFF) / 255
    return (r, g, b)


def remove_agenda_plan360_line(pdf_path):
    """Removes the "» Plan 360" bullet from the Agenda page's list and
    shifts every bullet below it up to close the gap -- used when the
    "Include Plan 360" checkbox on Details is unchecked.

    The list is a vertical stack of (chevron, label) span pairs, each pair
    sharing a y-origin -- found by grouping spans into rows keyed on that
    origin, rather than hardcoding positions, so this still works if the
    agenda's wording/count of other bullets changes. The one assumption
    that IS hardcoded-by-omission: row-to-row spacing is uniform, which
    holds for this template's list -- the shift used to close the gap is
    measured off the row immediately below the removed one and applied to
    every row below that, rather than measured independently per row.
    """
    doc = pymupdf.open(pdf_path)
    page = doc[0]

    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                spans.append(span)

    rows = []
    for span in spans:
        y = round(span["origin"][1], 1)
        if rows and rows[-1]["y"] == y:
            rows[-1]["spans"].append(span)
        else:
            rows.append({"y": y, "spans": [span]})

    # A bullet row is one with a "»" chevron in it -- distinguishes the
    # list from the "Agenda" heading itself, which has no chevron.
    bullet_rows = [r for r in rows if any(s["text"].strip() == "»" for s in r["spans"])]

    target_index = next(
        (
            i for i, r in enumerate(bullet_rows)
            if "plan 360" in "".join(s["text"] for s in r["spans"]).lower()
        ),
        None,
    )

    if target_index is None:
        print(f"no 'Plan 360' bullet found on {pdf_path} -- leaving agenda unchanged")
        doc.close()
        return

    target_row = bullet_rows[target_index]
    rows_below = bullet_rows[target_index + 1:]
    shift = (rows_below[0]["y"] - target_row["y"]) if rows_below else 0

    def span_rect(span):
        # Same generic type-body envelope as replace_text_with_formatting()
        # below -- a rect built from full font-metrics bbox can bleed into
        # the row above/below it (see that function's own comment on this).
        size = span["size"]
        origin = span["origin"]
        return pymupdf.Rect(span["bbox"][0], origin[1] - size * 0.75, span["bbox"][2], origin[1] + size * 0.25)

    # The rows below are moved by stamping the matching region of an
    # untouched copy of this page back on, shifted up -- NOT by re-typing
    # their text with insert_text(). The template's fonts are subsetted
    # CFF programs with no unicode cmap, so re-inserting text with them
    # renders every character as a .notdef box. Reusing the original
    # content keeps the exact glyphs/fonts/colors.
    pristine = pymupdf.open("pdf", doc.tobytes())

    for row in [target_row] + rows_below:
        for span in row["spans"]:
            page.add_redact_annot(span_rect(span))

    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)

    if rows_below:
        clip = pymupdf.Rect()
        for row in rows_below:
            for span in row["spans"]:
                clip |= span_rect(span)
        page.show_pdf_page(clip - (0, shift, 0, shift), pristine, 0, clip=clip)

    pristine.close()

    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


# The household name on the cover is set in one line of large type. A long
# name (two surnames, a hyphenated one) runs off the page, so it wraps onto
# up to this many lines at the template's own size, with the "Annual Review"
# line pushed down to make room. Only a name that still doesn't fit gets
# smaller, never below the minimum.
COVER_TEXT_MARGIN = 36  # the template's own left margin, mirrored on the right
COVER_NAME_MAX_LINES = 3
COVER_NAME_MIN_SIZE = 28
COVER_NAME_LEADING = 1.1
COVER_SUBTITLE_TEXT = "Annual Review"


def _best_split(words, measure, line_count):
    """The (widest line, lines) split of `words` into `line_count` lines
    that makes the widest line as narrow as possible -- balanced lines
    rather than a long one followed by a lone word."""
    best = None
    for cuts in itertools.combinations(range(1, len(words)), line_count - 1):
        bounds = (0, *cuts, len(words))
        lines = [" ".join(words[a:b]) for a, b in zip(bounds, bounds[1:])]
        widest = max(measure(line) for line in lines)
        if best is None or widest < best[0]:
            best = (widest, lines)
    return best


def layout_cover_name(text, measure_at_size, size, max_width, max_lines=COVER_NAME_MAX_LINES, min_size=COVER_NAME_MIN_SIZE):
    """Lays `text` out in as few lines as fit within `max_width`, shrinking
    the type only once the maximum number of lines isn't enough. Returns
    (lines, size). `measure_at_size(size)` gives a text -> width function."""
    words = text.split()
    max_lines = max(1, min(max_lines, len(words)))

    while True:
        measure = measure_at_size(size)
        for line_count in range(1, max_lines + 1):
            widest, lines = _best_split(words, measure, line_count)
            if widest <= max_width:
                return lines, size

        if size <= min_size:
            # Won't fit even at the smallest size: the most balanced
            # split at the maximum line count is the best that's left.
            return _best_split(words, measure, max_lines)[1], size
        size = max(min_size, size - 1)


def _find_span(page, text):
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if text in span["text"]:
                    return span
    return None


def _embedded_font_buffer(doc, page, span_font):
    """The font file embedded in `page` for a span's font, or None. A span
    reports a truncated name ("AGaramondPro-SemiboldIta") for a font the
    page lists in full, behind a subset prefix ("ATCRIH+...Italic")."""
    for font in page.get_fonts(full=True):
        name = font[3].split("+")[-1]
        if name.startswith(span_font) or span_font.startswith(name):
            try:
                return doc.extract_font(font[0])[3]
            except Exception:
                return None
    return None


def replace_cover_name(pdf_path, search_text, name_text, font_file):
    """Puts `name_text` where the cover's household-name placeholder is. A
    name that fits stays on one line exactly as before; a longer one wraps,
    and the "Annual Review" line below moves down by the extra height."""
    doc = pymupdf.open(pdf_path)
    page = doc[0]

    span = _find_span(page, search_text)
    font = pymupdf.Font(fontfile=font_file)
    max_width = page.rect.width - 2 * COVER_TEXT_MARGIN

    if span is None:
        doc.close()
        replace_text_with_formatting(pdf_path, search_text, name_text, font_file)
        return

    lines, size = layout_cover_name(
        name_text,
        lambda point_size: (lambda text: font.text_length(text, fontsize=point_size)),
        span["size"],
        max_width,
    )

    subtitle = _find_span(page, COVER_SUBTITLE_TEXT)
    subtitle_font = _embedded_font_buffer(doc, page, subtitle["font"]) if subtitle else None
    doc.close()

    if len(lines) == 1 and size == span["size"]:
        replace_text_with_formatting(pdf_path, search_text, name_text, font_file)
        return

    if len(lines) > 1 and subtitle_font is None:
        # Nowhere to move "Annual Review" to without its font: keep it on one
        # line, shrunk to fit, rather than letting the name run into it.
        lines, size = layout_cover_name(
            name_text,
            lambda point_size: (lambda text: font.text_length(text, fontsize=point_size)),
            span["size"],
            max_width,
            max_lines=1,
        )

    doc = pymupdf.open(pdf_path)
    page = doc[0]
    leading = size * COVER_NAME_LEADING
    shift = (len(lines) - 1) * leading

    def envelope(sp):
        # Same generic type-body envelope as replace_text_with_formatting():
        # the span's own bbox can bleed into neighboring lines.
        origin, sp_size, bbox = sp["origin"], sp["size"], sp["bbox"]
        return pymupdf.Rect(bbox[0], origin[1] - sp_size * 0.75, bbox[2], origin[1] + sp_size * 0.25)

    page.add_redact_annot(envelope(span))
    if shift and subtitle:
        page.add_redact_annot(envelope(subtitle))
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)

    fontname = Path(font_file).stem.replace(" ", "-")
    page.insert_font(fontname=fontname, fontfile=font_file)
    origin = span["origin"]
    for index, line in enumerate(lines):
        page.insert_text(
            (origin[0], origin[1] + index * leading),
            line,
            fontname=fontname,
            fontsize=size,
            color=int_to_rgb(span["color"]),
        )

    if shift and subtitle:
        subtitle_name = "CoverSubtitle"
        page.insert_font(fontname=subtitle_name, fontbuffer=subtitle_font)
        page.insert_text(
            (subtitle["origin"][0], subtitle["origin"][1] + shift),
            subtitle["text"],
            fontname=subtitle_name,
            fontsize=subtitle["size"],
            color=int_to_rgb(subtitle["color"]),
        )

    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()


def replace_text_with_formatting(pdf_path, search_text, replace_text, font_file=None):
    doc = pymupdf.open(pdf_path)

    for page_num in range(len(doc)):
        page = doc[page_num]
        blocks = page.get_text("dict")

        for block in blocks["blocks"]:
            if "lines" in block:
                for line in block["lines"]:
                    for span in line["spans"]:
                        if search_text in span["text"]:

                            print(
                                span["text"],
                                span["font"],
                                span["size"],
                                span["color"],
                            )

                            size = span["size"]
                            color = int_to_rgb(span["color"])
                            bbox = span["bbox"]
                            origin = span["origin"]

                            # Some fonts (e.g. Avenir-Black here) declare an
                            # ascender/descender far taller than any glyph
                            # actually needs, so span["bbox"] can bleed into
                            # neighboring lines. Redact a generic type-body
                            # envelope around the baseline instead of the
                            # full font-metrics bbox.
                            ascent = size * 0.75
                            descent = size * 0.25
                            redact_rect = pymupdf.Rect(bbox[0], origin[1] - ascent, bbox[2], origin[1] + descent)

                            page.add_redact_annot(redact_rect)
                            # images=0 (PDF_REDACT_IMAGE_NONE): leave every
                            # image untouched, regardless of overlap -- we
                            # only ever intend to redact text here. The
                            # default instead blanks out overlapping image
                            # *pixels*, which requires MuPDF to decode/mask/
                            # re-encode the image and can end up blanking the
                            # whole thing (e.g. the cover page's background
                            # art near the household name/date text).
                            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)

                            if font_file:
                                fontname = Path(font_file).stem.replace(" ", "-")
                                page.insert_font(fontname=fontname, fontfile=font_file)
                            else:
                                fontname = span["font"]

                            page.insert_text(
                                origin,
                                replace_text,
                                fontname=fontname,
                                fontsize=size,
                                color=color
                            )

    doc.save(pdf_path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
    doc.close()