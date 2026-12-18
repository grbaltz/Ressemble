import pymupdf
import re
import json
import hashlib
import shutil
from collections import Counter
from pathlib import Path
from src.pdf_reader import PDFReader
from src.office_import import prepare_emx_source
from src.paths import PAGES_CONFIG_PATH, TEMPLATE_CONFIG_PATH, BASE_DATA_PATH, EMX_PAGES_PATH, BLACKDIAMOND_PAGES_PATH
from rapidfuzz import fuzz

MINIMUM_MATCH_SCORE = 95
IMAGE_MATCH_SCORE = 90   # slightly looser than text match, since avg-hash is coarser
IMAGE_HASH_SIZE = 16     # render to a 16x16 grayscale grid -> 256-bit hash

log_text = ""

STOPWORDS = {
    "the",
    "and",
    "to",
    "of",
    "in",
    "for",
    "is",
    "on",
    "with",
    "a",
    "an"
}

def clear_directory(directory_path):
    for item in Path(directory_path).iterdir():
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()

def invalidate_cached_template():
    """Clears template.json's filename/pages/sources -- the fields the
    cache shortcut at the top of scan_template() trusts to skip a real
    rescan -- while keeping the advisors roster (advisors_source/
    advisor_names/advisor_combos/advisor_roles, see src/advisors.py) and the tear
    sheets roster (tear_sheets_source/tear_sheet_models, see
    src/tear_sheets.py), both of which are independent of the report
    template and shouldn't be invalidated by a template change.
    """
    try:
        with open(TEMPLATE_CONFIG_PATH) as f:
            old_template = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        old_template = {}

    preserved = {
        key: old_template[key]
        for key in (
            "advisors_source",
            "advisor_names",
            "advisor_combos",
            "advisor_roles",
            "tear_sheets_source",
            "tear_sheet_models",
        )
        if key in old_template
    }

    with open(TEMPLATE_CONFIG_PATH, "w") as f:
        json.dump(preserved, f)

def scan_template(pdf, refresh, log, progress, request_label):
    """Fingerprints every page of the report template. This is the only
    part of preparing a report that touches the template PDF itself --
    EMX/BD and the advisors selection are gathered later, independently
    (see finish_sources() and src/advisors.py), so this can finish and
    hand off to Details/Compile without ever needing those.

    A new page no longer blocks the scan waiting on a user-provided label
    -- see the note above request_labels() -- so `request_label` is
    unused here now. It's kept as a parameter (and ScanWorker/ScanScreen
    still wire a real callback through it) purely so that flow can be
    reconnected later without threading a new parameter back through the
    worker/GUI call chain.

    Skipped entirely when the template hasn't changed since the last
    successful scan (same filename, and a cached scan actually on file) --
    otherwise every launch would re-fingerprint every page from scratch
    even though nothing about the template is actually different.
    """
    if not refresh and not is_new_template(pdf):
        try:
            with open(TEMPLATE_CONFIG_PATH) as f:
                cached_pages = json.load(f).get("pages") or []
        except (FileNotFoundError, json.JSONDecodeError):
            cached_pages = []

        if cached_pages:
            log("Template unchanged -- using the cached scan.")
            if progress:
                progress(len(cached_pages), len(cached_pages))
            return [{"id": page["id"]} for page in cached_pages]

    print(f"Report from GUI: {pdf}")

    # About to clear_directory(BASE_DATA_PATH) below, which wipes every
    # split-page directory under it -- not just this template's, but any
    # other template's (and EMX/BD's) too, since they all share that one
    # root. invalidate_cached_template() drops template.json's own
    # filename/pages/sources before that happens, so if this scan is
    # abandoned without ever reaching finish_sources() (which is what
    # rewrites them for real, via save_template()), the cache shortcut
    # above can't later trust a stale "unchanged" filename match and hand
    # back paths this clear_directory() call just deleted.
    invalidate_cached_template()

    doc = PDFReader(pdf)
    clear_directory(BASE_DATA_PATH)
    split_dir = doc.split_pages()

    # match pages in template to existing (basically check if new template)
    matched_pages, new_page_ids = match_pages(pdf, split_dir, log, progress)

    return matched_pages

def finish_sources(pdf, matched_pages, emx_pdf, blackdiamond_pdf, selected_advisors, log, progress=None):
    """Everything that depends on the EMX/BD files and the advisor
    selection -- both only available once the user reaches the Sources
    screen, well after the template itself was already fingerprinted.

    get_emx_order()/get_bd_order() are the slow part of this (splitting
    and, for BD, per-page text extraction over however many pages the
    source PDF has) and used to run silently -- log() only covered
    request_source_files()'s few lines before them, so a large source
    file could sit on the Sources & Advisors screen for a while with
    nothing in the Details log and an indeterminate progress bar,
    indistinguishable from having actually hung. Both now log their own
    progress and, if given, report through `progress` too.
    """
    sources = request_source_files(log, emx_pdf, blackdiamond_pdf)

    log("Saving template…")
    save_template(pdf, matched_pages, sources)

    get_emx_order(log=log, progress=progress)
    get_bd_order(log=log, progress=progress)

    # Saved so assemble_report() can look up the matching pre-designed team
    # page for this exact set of names (see src/advisors.py) -- the
    # advisors PDF the user provided is split one page per combination, not
    # one page per person, so only an exact combination has a real page.
    with open(TEMPLATE_CONFIG_PATH, "r") as t:
        template = json.load(t)

    template["selected_advisors"] = selected_advisors

    with open(TEMPLATE_CONFIG_PATH, "w") as t:
        json.dump(template, t)

    log("Sources ready.")

    return sources

# scan imported template pages, match to existing configs
def match_pages(pdf, match_dir, log=None, progress=None):
    matched_pages = []
    new_page_ids = []

    files = sorted(match_dir.iterdir(), key=lambda x: numeric_key(x.name))
    total = len(files)

    for i, f in enumerate(files):
        if f.is_file():
            print(f"File {f.name}")
        else:
            return

        doc = pymupdf.open(f)
        page = doc[0]
        id, matched = fingerprint_page(page, doc.name)

        if matched:
            log(f"Found file {f.name}")
        else:
            log(f"New file {f.name}")
            new_page_ids.append(id)

        # id will be same as existing id if matched
        matched_pages.append({
            "id": id,
            "filename": f.name,
            "page": page,
        })

        if progress:
            progress(i + 1, total)

    return matched_pages, new_page_ids
        
# Not called from scan_template() anymore -- new pages no longer block
# the scan waiting on a user-typed label (its "id"/"label" fields, see
# fingerprint_page(), are otherwise unused by report assembly, which
# drives entirely off "slot" -- see src/assembler.py). Left in place,
# still fully wired end-to-end (ScanWorker.get_label()/receive_label(),
# ScanScreen.request_label(), gui/dialogs/label_dialog.py), so the label
# prompt can be reconnected later by re-adding the call in
# scan_template() rather than rebuilding this flow from scratch.
def request_labels(
    matched_pages,
    new_page_ids,
    log,
    request_label
):
    # scan_template() already calls invalidate_cached_template() itself
    # before this would run -- redundant here now, but harmless (it's
    # idempotent), and keeps this function correct standalone if it's
    # ever reconnected on its own.
    log("Refreshing")
    invalidate_cached_template()

    with open(PAGES_CONFIG_PATH) as f:
        pages = json.load(f)

    for page_info in matched_pages:
        id = page_info["id"]
        page = page_info["page"]

        if id not in new_page_ids:
            continue

        label = request_label(
            page_info["filename"],
            get_page_pixmap(page)
        )

        pages[id]["label"] = label
        pages[id]["id"] = normalize(label)
        # pages[id]["slot"] = slot

    with open(PAGES_CONFIG_PATH, "w") as f:
        json.dump(pages, f)
        
def request_source_files(log, emx_pdf, blackdiamond_pdf):
    """Resolves the two client-specific source PDFs into the split-page
    directories the assembler reads from.

    Either one may be left out: a meeting with no financial plan update
    has no EMX file, and one with no performance review has no Black
    Diamond file. An omitted source is recorded as None all the way
    through, and assemble_report() drops that whole section of the report
    rather than leaving its placeholder pages behind.
    """
    log("Selecting EMX and BlackDiamond PDFs...")

    if not emx_pdf:
        log("No EMX file provided -- the report will be built without its section.")

    if not blackdiamond_pdf:
        log("No Black Diamond file provided -- the report will be built without its section.")

    if emx_pdf and Path(emx_pdf).suffix.lower() in (".doc", ".docx"):
        log("Converting EMX Word document to PDF and removing bold styling from page 1…")
        emx_pdf = prepare_emx_source(emx_pdf)

    return {
        "emx_pdf": emx_pdf or None,
        "emx_dir": str(EMX_PAGES_PATH) if emx_pdf else None,
        "blackdiamond_pdf": blackdiamond_pdf or None,
        "blackdiamond_dir": str(BLACKDIAMOND_PAGES_PATH) if blackdiamond_pdf else None,
    }
    
def detect_slot(stabilized):
    """Maps a page's stabilized text onto the slot assemble_report() uses
    to decide what that page becomes in the final report. "" means an
    ordinary page that's copied through as-is.

    Kept separate from fingerprint_page() so it can also be re-applied to
    already-fingerprinted pages (see backfill_slots()) -- a page scanned
    before a rule existed has its stored clean_text but no slot, and
    re-running the rules over that text is enough to fill it in without
    forcing a full rescan of the template.
    """
    slot = ""

    # check for specific page criteria
    # cover
    if re.search(r'household presentation for date', stabilized, re.IGNORECASE):
        slot = "cover"

    # advisors
    if re.search(r'your rebalance team', stabilized, re.IGNORECASE):
        slot = "advisors"

    # The section divider introducing the EMX pages -- a title-only slide
    # reading just "Plan 360", which stabilize() turns into "plan
    # <number>". Anchored so it can't also catch the pages that merely
    # mention Plan 360 in a sentence (the Plan 360 disclaimer, the
    # agenda).
    if re.fullmatch(r"plan\s*<number>", stabilized.strip(), re.IGNORECASE):
        slot = "plan360Title"

    # Plan 360's own disclaimer page, distinct from the generic
    # performance-data disclaimer -- both exist in the template, only
    # this one is tied to the "Include Plan 360" checkbox on Details.
    if re.search(r"rebalance plan\s*<number>\s*disclaimer", stabilized, re.IGNORECASE):
        slot = "plan360Disclaimer"

    # The agenda -- kept as its own slot (rather than falling through as
    # an ordinary unslotted page) so assemble_report() can strip its
    # "Plan 360" bullet when that checkbox is unchecked, without dropping
    # the rest of the page.
    if re.search(r"agenda.*plan\s*<number>", stabilized, re.IGNORECASE):
        slot = "agenda"

    # emx automatic
    if re.search(r"EMX financial plan", stabilized, re.IGNORECASE) and re.search(r"Cash Flow Report and Net Worth Statement", stabilized, re.IGNORECASE):
        slot = "emx"

    if re.search(r"insert black diamond performance report", stabilized, re.IGNORECASE):
        slot = "bd"

    # bd automatic

    # portfolio title pages: three template pages share the "Portfolio &
    # Allocation" heading, distinguished by subtitle. assemble_report() keeps
    # either the generic page alone (single account) or both split pages
    # together and drops the generic one (multiple accounts) -- see the
    # portfolioAllAccounts/portfolioIndividualAccount/portfolioGeneric
    # handling in assembler.py.
    if re.search(r"all accounts.*combined", stabilized, re.IGNORECASE):
        slot = "portfolioAllAccounts"

    if re.search(r"by individual account", stabilized, re.IGNORECASE):
        slot = "portfolioIndividualAccount"

    if re.search(r"portfolio\s*&?\s*allocation", stabilized, re.IGNORECASE) and not re.search(r"all accounts|individual account", stabilized, re.IGNORECASE):
        slot = "portfolioGeneric"

    # enroll/enrolled plan360: two variant pages sharing one slot value --
    # assemble_report() tells them apart by template order (1st = pitch,
    # 2nd = enrolled confirmation), not by slot name, so both map here.
    if re.search(r"introducing rebalance 360.s newest service|enrollment required", stabilized, re.IGNORECASE):
        slot = "view360"

    if re.search(r"congratulations on enrolling", stabilized, re.IGNORECASE):
        slot = "view360"

    # bd header page

    #

    return slot


def backfill_slots(pages):
    """Fills in the slot of any already-fingerprinted page that doesn't
    have one, by re-running detect_slot() over its stored clean_text.

    Without this, a page scanned before a slot rule was added keeps its
    empty slot until the template is rescanned from scratch -- and the
    scan is deliberately cached across runs (see scan_template), so that
    might never happen. Only ever fills an empty slot: a slot already on
    file wins, exactly as in fingerprint_page().
    """
    changed = False

    for page in pages.values():
        if page.get("slot"):
            continue

        slot = detect_slot(page.get("clean_text") or "")

        if slot:
            page["slot"] = slot
            changed = True

    return changed


# Scan pages, store them, and compare them to previously scanned
# pages in order to match prior page orders and detect
# new pages/slides
#
# Returns True if matched
def fingerprint_page(page, filename):
    # get normalized and stabilized text
    text = page.get_text()
    normalized = normalize(text)
    stabilized = stabilize(normalized)

    # is image only page: no text
    is_image_page = len(text.strip()) == 0
    
    # get keywords
    keywords = parse_keywords(stabilized)
    
    # get headings
    headings = parse_headings(page)
    
    slot = detect_slot(stabilized)

    image_hash = None

    # score and compare against previous pages
    if is_image_page:
        image_hash = get_image_hash(page)
        score, matching_id = score_page_visual(image_hash, filename)
        match_threshold = IMAGE_MATCH_SCORE
        # get id from image hash, not empty text
        page_hash = hashlib.sha1(image_hash.encode()).hexdigest()[:12]
    else:
        score, matching_id = score_page(page, filename)
        match_threshold = MINIMUM_MATCH_SCORE
        page_hash = hashlib.sha1(normalized.encode()).hexdigest()[:12]
    
    with open(PAGES_CONFIG_PATH) as pages_file:
        pages = json.load(pages_file)      
    
    print(f"Page hash: {page_hash}, matching_id: {matching_id}, match? {page_hash == matching_id}")
    
    # if new, store as new 
    if (score < match_threshold and page_hash != matching_id):            
        fingerprint = {
            "id": "",
            "label": "",
            "clean_text": stabilized,
            "keywords": keywords,
            "headings": headings,
            "slot": slot,
            "page_width": page.rect.width,
            "page_height": page.rect.height,
            "filename": filename,
            "image_hash": image_hash,
        }
        
        pages[page_hash] = fingerprint
        
        with open(PAGES_CONFIG_PATH, "w") as pages_file:
            json.dump(pages, pages_file)
        
        return page_hash, False
    else:
        pages[matching_id]["clean_text"] = stabilized
        pages[matching_id]["keywords"] = keywords
        pages[matching_id]["headings"] = headings
        pages[matching_id]["page_width"] = page.rect.width
        pages[matching_id]["page_height"] = page.rect.height
        pages[matching_id]["filename"] = filename
        pages[matching_id]["image_hash"] = image_hash
        pages[matching_id]["slot"] = slot if not pages[matching_id].get("slot") else pages[matching_id].get("slot")
        
        with open(PAGES_CONFIG_PATH, "w") as pages_file:
            json.dump(pages, pages_file)
        return matching_id, True
                 
# score page against existing pages.json pages
def score_page(page, filename):
    with open(PAGES_CONFIG_PATH) as pages_file:
        pages = json.load(pages_file)
    
    highest_score = 0
    matching_id = ""
    
    for old_page in pages:
        old_text = pages[old_page]["clean_text"]
        new_text = stabilize(normalize(page.get_text())) 
        
        score = fuzz.token_sort_ratio(
            old_text,
            new_text
        )
        if highest_score < score:
            highest_score = score
            matching_id = old_page
    # print(f"old text: {pages[matching_id]["clean_text"]}\n\nnew_text: {stabilize(normalize(page.get_text())) }")
    # print(f"Len of old_text {len(pages[matching_id]["clean_text"])}, of new_text {len(stabilize(normalize(page.get_text())) )}")
    print(f"Highest Score for page {filename}: {highest_score, matching_id}")
    
    return highest_score, matching_id 

# Normalize text for parsing
def normalize(text):
    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    
    # print(f"Normalized text: {text}")
    return text.strip()

# Strip misleading content
def stabilize(text):
    text = re.sub(r"\$[\d,]+\.\d{2}", "<money>", text) # remove money
    text = re.sub(r"\d+", "<number>", text) # remove numbers
    text = re.sub(r"\d{1,2}/\d{1,2}/\d{2,4}", "<date>", text) # remove dates
    
    # print(f"Stabilized text: {text}")
    return text

# Get most common keywords for indentification
def parse_keywords(text):
    words = re.findall("[a-z]{3,}", text)
    
    counts = Counter(
        w for w in words
        if w not in STOPWORDS
    )
    
    keywords = [
        word
        for word, _
        in counts.most_common(20)
    ]
    
    # print(f"Keywords: {keywords}")
    return keywords

# Get headings for powerful bits
def parse_headings(page):
    headings = []
    
    blocks = page.get_text("dict")["blocks"]
    
    for block in blocks:
        if block["type"] != 0:
            continue
        
        for line in block["lines"]:
            for span in line["spans"]:
                if span["size"] > 16:
                    headings.append(span["text"])
                  
    # print(f"Headings: {headings}")  
    return headings

def parse_layout(page):
    spans = []
    blocks = page.get_text("dict")["blocks"]
    for block in blocks:
            if block["type"] != 0:
                continue
            
            for line in block["lines"]:
                for span in line["spans"]:
                    spans.append(span["text"])
                    
    # print(f"Layout: {spans}")
    return spans
        
def numeric_key(filename):
    parts = re.split(r'(\d+)', filename)
    return [int(p) if p.isdigit() else p for p in parts]

def get_image_hash(page, hash_size=IMAGE_HASH_SIZE):
    rect = page.rect
    matrix = pymupdf.Matrix(hash_size / rect.width, hash_size / rect.height)
    pix = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
    pixels = list(pix.samples)
    avg = sum(pixels) / len(pixels)
    return "".join("1" if p > avg else "0" for p in pixels)

def hamming_distance(hash_a, hash_b):
    if len(hash_a) != len(hash_b):
        # mismatched hash sizes (old data from before this change)
        return max(len(hash_a), len(hash_b))
    return sum(a != b for a, b in zip(hash_a, hash_b))

def score_page_visual(image_hash, filename):
    with open(PAGES_CONFIG_PATH) as pages_file:
        pages = json.load(pages_file) 

    highest_score = 0
    matching_id = 0

    for old_id, data in pages.items():
        old_hash = data.get("image_hash")
        if not old_hash:
            continue

        distance = hamming_distance(old_hash, image_hash)
        score = 100 * (1 - distance / len(image_hash))

        if score > highest_score:
            highest_score = score
            matching_id = old_id

    print(f"Highest visual score for page {filename}: {highest_score, matching_id}")
    return highest_score, matching_id

def get_page_pixmap(page):
    # page = pymupdf.open(Path(filename)).load_page(0)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(.5, .5))
    return pix.tobytes("png")

def is_new_template(pdf):
    if not TEMPLATE_CONFIG_PATH.exists():
        return True

    with open(TEMPLATE_CONFIG_PATH) as f:
        template = json.load(f)

    return template.get("filename") != pdf

def save_template(pdf, matched_pages, sources):
    with open(PAGES_CONFIG_PATH) as f:
        pages = json.load(f)

    # The template scan is cached across runs, so a page fingerprinted
    # before a slot rule existed would otherwise keep its empty slot
    # forever. Re-deriving from the stored clean_text costs nothing and
    # keeps template.json correct without forcing a rescan.
    if backfill_slots(pages):
        with open(PAGES_CONFIG_PATH, "w") as f:
            json.dump(pages, f)

    # Merge into whatever's already there rather than replacing the whole
    # file -- the advisors roster (advisors_source/advisor_names, see
    # src/advisors.py) is cached in this same file and is independent of
    # the report template, so it must survive every report generation.
    try:
        with open(TEMPLATE_CONFIG_PATH) as f:
            template = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        template = {}

    template["filename"] = pdf
    template["sources"] = sources
    template["pages"] = []

    for page_info in matched_pages:
        id = page_info["id"]
        
        template["pages"].append({
            "id": id, 
            "label": pages[id].get("label"),  
            "filename": pages[id].get("filename"), 
            "placeholder": pages[id].get("placeholder"), 
            "slot": pages[id].get("slot")
        })
        
    with open(TEMPLATE_CONFIG_PATH, "w") as f:
        json.dump(template, f, indent=2)

def get_emx_order(log=None, progress=None):
    log = log or print

    with open(TEMPLATE_CONFIG_PATH, "r") as t:
        template = json.load(t)

    if not (template.get("sources") or {}).get("emx_pdf"):
        print("No emx file saved")
        return

    doc = PDFReader(template["sources"]["emx_pdf"])
    split_dir = doc.split_pages(log=log, output_dir=template["sources"]["emx_dir"])

    pages = sorted(split_dir.glob("*.pdf"), key=lambda x: numeric_key(x.name))
    total = len(pages)
    for i, page in enumerate(pages):
        shutil.move(page, split_dir / page.name)
        if progress:
            progress(i + 1, total)

    log(f"EMX pages ready ({total} page{'s' if total != 1 else ''}).")

def _holdings_value(page):
    """The last figure in a holdings page's "Value ($)" column -- the
    account's total on its final page -- or None if there isn't one."""
    matches = page.search_for("Value ($)")
    if not matches:
        return None

    header = matches[0]
    column_rect = pymupdf.Rect(header.x0 - 5, header.y1, header.x1 + 5, page.rect.height)
    numbers = re.findall(r'\d[\d,]*', page.get_text("text", clip=column_rect))
    return int(numbers[-1].replace(",", "")) if numbers else None


def _holding_names(page):
    """Holding names down the left column of a holdings page, in order.
    They're printed in capitals, which is what tells them apart from the
    section labels and the footnote."""
    matches = page.search_for("Symbol")
    if not matches:
        return []

    symbol = matches[0]
    column_rect = pymupdf.Rect(0, symbol.y1, symbol.x0 - 5, page.rect.height)
    names = []
    for line in page.get_text("text", clip=column_rect).split("\n"):
        line = line.strip()
        if line and re.search(r"[A-Za-z]", line) and line == line.upper() and not line.startswith("XXXX"):
            names.append(line)
    return names


def _owner_of_chain(chain, candidates):
    """Which unfinished account page a run of continuation pages belongs
    to. Holdings are listed alphabetically within an account, so the run
    picks up after the last name its account page ends on; with nothing to
    go on, the first candidate (source order) is used."""
    first = next((n for n in chain[0]["names"]), None)
    if first:
        fits = [a for a in candidates if a["names"] and a["names"][-1] <= first]
        if fits:
            return max(fits, key=lambda a: a["names"][-1])
    return candidates[0]


def get_bd_order(log=None, progress=None):
    log = log or print

    with open(TEMPLATE_CONFIG_PATH, "r") as t:
        template = json.load(t)

    if not (template.get("sources") or {}).get("blackdiamond_pdf"):
        print("No blackdiamond file saved")
        return

    doc = PDFReader(template["sources"]["blackdiamond_pdf"])
    split_dir = doc.split_pages(log=log, output_dir=template["sources"]["blackdiamond_dir"])

    bd1_dir = split_dir / "bd1"
    bd2_dir = split_dir / "bd2"

    bd1_dir.mkdir(exist_ok=True)
    bd2_dir.mkdir(exist_ok=True)

    pages = sorted(split_dir.glob("*.pdf"), key=lambda x: numeric_key(x.name))
    total = len(pages)
    log(f"Sorting {total} Black Diamond page{'s' if total != 1 else ''} into overview vs. per-account…")

    # Read everything needed from each page, then close it, before any
    # move below touches the same file -- pymupdf.open() keeps the file
    # open/memory-mapped, and moving a file a process still has open fails
    # outright on Windows ("used by another process"), which is likely why
    # this screen has been crashing: every page used to stay open through
    # its own move.
    infos = []
    for i, page_info in enumerate(pages):
        print(f"page_info: {numeric_key(page_info.name)[1]}")
        if progress:
            progress(i + 1, total)

        doc = pymupdf.open(page_info)
        page = doc[0]

        text = page.get_text()
        is_account_page = "Allocation and Return" in text
        # A big account's holdings run onto further pages. Those carry the
        # same table but not the "Allocation and Return - ..." title (nor
        # the account name or model), so they have to be tied back to their
        # account page or they'd be taken for overview pages.
        is_continuation = not is_account_page and "Symbol" in text and "Value ($)" in text

        value = _holdings_value(page) if (is_account_page or is_continuation) else None
        names = _holding_names(page) if value is not None else []
        complete = "100.0%" in text
        doc.close()

        if value is None:
            kind = "overview"
            if is_account_page:
                # Matched "Allocation and Return" and (usually) had a
                # "Value ($)" column, but the value itself didn't parse --
                # treat it as an overview page rather than crashing the
                # whole report on one odd page.
                log(f"Couldn't read a portfolio value on {page_info.name} -- treating it as an overview page.")
        else:
            kind = "account" if is_account_page else "continuation"

        infos.append({"path": page_info, "kind": kind, "value": value, "names": names, "complete": complete})

    accounts = [x for x in infos if x["kind"] == "account"]
    continuations = [x for x in infos if x["kind"] == "continuation"]

    # Group the continuation pages (in source order) into runs, each ending
    # on the page that carries the account's 100.0% total row.
    chains, run = [], []
    for page_info in continuations:
        run.append(page_info)
        if page_info["complete"]:
            chains.append(run)
            run = []
    if run:
        chains.append(run)

    unfinished = [a for a in accounts if not a["complete"]]
    attached = {}   # id(account page) -> [continuation pages]
    taken = set()
    for chain in chains:
        # With a single unfinished account everything belongs to it;
        # otherwise each run goes to a different one.
        candidates = unfinished if len(unfinished) == 1 else [a for a in unfinished if id(a) not in taken]
        if not candidates:
            log(f"Couldn't tell which account {chain[0]['path'].name} continues -- treating it as an overview page.")
            for page_info in chain:
                page_info["kind"] = "overview"
            continue

        owner = _owner_of_chain(chain, candidates)
        taken.add(id(owner))
        attached.setdefault(id(owner), []).extend(chain)

    for page_info in infos:
        if page_info["kind"] == "overview":
            shutil.move(page_info["path"], bd1_dir / page_info["path"].name)

    for account in accounts:
        extra = attached.get(id(account), [])
        target = bd2_dir / account["path"].name
        shutil.move(account["path"], target)
        if not extra:
            continue

        # One file per account, however many pages it runs to: the account
        # page first, then its continuation pages. Everything downstream
        # treats a bd2 file as an account (its model comes from the first
        # page, the account count is the file count), so the whole account
        # moves together with its tear sheet.
        merged = pymupdf.open(target)
        for part in extra:
            piece = pymupdf.open(part["path"])
            merged.insert_pdf(piece)
            piece.close()
        joined = target.with_name(f"joined_{target.name}")
        merged.save(joined)
        merged.close()
        joined.replace(target)
        for part in extra:
            part["path"].unlink()

        # The account's size is the total on its last page.
        account["value"] = extra[-1]["value"]
        log(f"Joined {len(extra)} continuation page{'s' if len(extra) != 1 else ''} to {target.name}.")

    ranked = sorted(
        ((bd2_dir / a["path"].name, a["value"]) for a in accounts),
        key=lambda x: x[1],
        reverse=True,
    )
    pages = [path for path, _ in ranked]

    temps = []

    for i, page in enumerate(pages):
        tmp = page.with_name(f"tmp_{i}.pdf")
        page.rename(tmp)
        temps.append(tmp)

    for i, tmp in enumerate(temps):
        tmp.rename(bd2_dir / f"{i}.pdf")

    log(f"Black Diamond pages ready ({len(accounts)} account{'s' if len(accounts) != 1 else ''}).")
