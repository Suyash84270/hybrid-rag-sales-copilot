# extract.py
# -----------------------------------------------------------------------------
# PURPOSE: Turn every source file in the corpus into SHORT plain text.
# - Decks (.pptx): slide titles, body text and speaker notes.
# - Documents (.pdf): the text of each page.
# - Code repos (folders): file tree, README, dependency files, start of each code file.
# The short text ("compact_text", max about 6000 characters) is what we will
# later send to an AI to tag each asset. We also keep a few facts we can read
# directly from the file (slide count, page count, languages, ...).
# Run "python extract.py" to crawl the corpus and print a summary.
# -----------------------------------------------------------------------------

import os  # walk folders and build file paths
from pptx import Presentation  # read PowerPoint files
from pypdf import PdfReader  # read PDF files

# Max length of compact_text, to keep the AI prompt small and cheap.
MAX_CHARS = 6000

# If a whole PDF has fewer letters than this, we treat it as a scanned image.
# ASSUMPTION: 200 characters is a guess; real text PDFs have far more.
SCANNED_THRESHOLD = 200

# Files that tell us what a repo depends on (libraries, services).
# NOTE: pyproject.toml and pubspec.yaml are added on top of the requested list,
# because two of our repos (Python and Flutter) keep their dependencies there.
DEPENDENCY_FILES = ["package.json", "requirements.txt", "docker-compose.yml",
                    "Dockerfile", "pyproject.toml", "pubspec.yaml"]

# Map a code file extension to its language name.
# SIMPLIFICATION: only common languages; unknown extensions are ignored.
LANGUAGES = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
             ".ts": "TypeScript", ".tsx": "TypeScript", ".dart": "Dart",
             ".java": "Java", ".go": "Go", ".cs": "C#", ".sql": "SQL"}

# Folders inside a repo we never want to read (generated or huge).
SKIP_FOLDERS = {".git", "node_modules", "__pycache__", "venv", ".venv", "build", "dist"}

# How many lines from the top of each code file we keep.
CODE_HEAD_LINES = 40


def shorten(text):
    """Cut text to MAX_CHARS so it stays small enough for the AI.

    Input: text (str). Output: the same text, cut at MAX_CHARS if longer.
    """
    # SIMPLIFICATION: a hard cut; anything after MAX_CHARS is simply lost.
    return text[:MAX_CHARS]


def read_text_file(path):
    """Read a text file safely.

    Input: path (str). Output: the file content as a string.
    """
    # errors="ignore" skips odd bytes instead of crashing on them.
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def extract_pptx(path):
    """Read a PowerPoint deck: title, body text and speaker notes of each slide.

    Input: path (str) to a .pptx file.
    Output: dict with compact_text, slide_count, has_speaker_notes.
    """
    deck = Presentation(path)  # open the deck
    parts = []  # one text block per slide
    has_notes = False  # becomes True if any slide has speaker notes

    # Go through the slides in order, numbering them from 1.
    for number, slide in enumerate(deck.slides, start=1):
        # The title placeholder, if the slide has one.
        title_shape = slide.shapes.title
        title = title_shape.text.strip() if title_shape is not None else ""

        # Collect the text of every other shape (text boxes and tables).
        # SIMPLIFICATION: text inside grouped shapes and charts is skipped.
        body = []
        for shape in slide.shapes:
            if shape == title_shape:  # title is already stored above
                continue
            if shape.has_text_frame and shape.text_frame.text.strip():
                body.append(shape.text_frame.text.strip())  # plain text box
            if shape.has_table:  # tables often hold key facts, so keep their cells
                for row in shape.table.rows:
                    body.append(" | ".join(cell.text.strip() for cell in row.cells))

        # Speaker notes live on a separate "notes slide".
        notes = ""
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
        if notes:
            has_notes = True

        # Build this slide's block of text.
        block = f"[Slide {number}] {title}\n" + "\n".join(body)
        if notes:
            block += f"\nNotes: {notes}"
        parts.append(block)

    # Return the short text plus the facts we can read directly.
    return {"compact_text": shorten("\n\n".join(parts)),
            "slide_count": len(deck.slides),
            "has_speaker_notes": has_notes}


def extract_pdf(path):
    """Read a PDF: the text of every page.

    Input: path (str) to a .pdf file.
    Output: dict with compact_text, page_count, is_scanned.
    """
    reader = PdfReader(path)  # open the PDF
    parts = []  # one text block per page

    # Pull the text out of each page; a page with no text gives "".
    for number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        parts.append(f"[Page {number}]\n{text}")

    full_text = "\n\n".join(parts)  # all pages together

    # Count real letters (no labels, no spaces) to judge if it is a scan.
    letters = sum(len("".join(p.split("\n", 1)[1:]).strip()) for p in parts)
    # KNOWN LIMITATION: we do NOT run OCR. A scanned PDF is only flagged
    # with is_scanned=True; its content stays unknown (text will be empty).
    is_scanned = letters < SCANNED_THRESHOLD

    return {"compact_text": shorten(full_text),
            "page_count": len(reader.pages),
            "is_scanned": is_scanned}


def extract_repo(folder):
    """Read a code repository: file tree, README, dependency files, start of each code file.

    Input: folder (str), the repo's root folder.
    Output: dict with compact_text, languages (sorted list), file_count.
    """
    tree = []  # every file path, relative to the repo root
    readme = ""  # README content, if any
    deps = []  # content of dependency files
    code = []  # first lines of each code file
    languages = set()  # languages found, no duplicates

    # Walk every folder and file in the repo.
    for root, dirs, files in os.walk(folder):
        # Remove folders we skip; changing dirs in place stops os.walk going in.
        dirs[:] = sorted(d for d in dirs if d not in SKIP_FOLDERS)
        for name in sorted(files):
            full = os.path.join(root, name)  # full path on disk
            rel = os.path.relpath(full, folder).replace("\\", "/")  # path inside the repo
            tree.append(rel)

            # README at the repo root gives the best summary of the project.
            if rel.lower() == "readme.md":
                readme = read_text_file(full)
            # Dependency files tell us libraries and services used.
            elif name in DEPENDENCY_FILES:
                deps.append(f"--- {rel} ---\n{read_text_file(full)}")

            # If the extension is a known language, keep the top of the file.
            ext = os.path.splitext(name)[1].lower()
            if ext in LANGUAGES:
                languages.add(LANGUAGES[ext])
                head = read_text_file(full).splitlines()[:CODE_HEAD_LINES]
                code.append(f"--- {rel} ---\n" + "\n".join(head))

    # Order matters: the most useful parts come first, so the cut at
    # MAX_CHARS only drops the least useful part (the code at the end).
    text = ("FILE TREE:\n" + "\n".join(tree)
            + "\n\nREADME:\n" + readme
            + "\n\nDEPENDENCIES:\n" + "\n".join(deps)
            + "\n\nCODE:\n" + "\n".join(code))

    return {"compact_text": shorten(text),
            "languages": sorted(languages),
            "file_count": len(tree)}


def crawl(corpus_root):
    """Find every asset in the corpus and extract it.

    Input: corpus_root (str), e.g. "SIA_Starter_Pack/corpus".
    Output: list of dicts, one per asset, with source_location, asset_type,
            file_name, folder_path, compact_text and the extra attributes.
    """
    assets = []  # the result list

    # 1) Drives: every .pptx is a deck, every .pdf is a document.
    drives = os.path.join(corpus_root, "drives")
    for root, dirs, files in os.walk(drives):
        dirs.sort()  # sort so the output order is always the same
        for name in sorted(files):
            full = os.path.join(root, name)  # full path on disk
            ext = os.path.splitext(name)[1].lower()
            if ext == ".pptx":
                asset_type, extractor = "deck", extract_pptx
            elif ext == ".pdf":
                asset_type, extractor = "document", extract_pdf
            else:
                continue  # not a file type we handle
            assets.append(make_asset(corpus_root, full, asset_type, extractor))

    # 2) Repos: each folder directly inside repos/ is one repository.
    repos = os.path.join(corpus_root, "repos")
    # A folder given with --folder may have only drives/, so repos/ is optional.
    for name in sorted(os.listdir(repos)) if os.path.isdir(repos) else []:
        full = os.path.join(repos, name)
        if os.path.isdir(full):
            assets.append(make_asset(corpus_root, full, "code", extract_repo))

    return assets


def make_asset(corpus_root, full, asset_type, extractor):
    """Build one asset dict: location facts plus whatever the extractor returns.

    Input: corpus_root (str), full path of the asset (str), asset_type (str),
           extractor (the function that reads this kind of asset).
    Output: dict for one asset.
    """
    # Path relative to the corpus, with "/" even on Windows, e.g. "drives/EMEA/...".
    rel = os.path.relpath(full, corpus_root).replace("\\", "/")
    asset = {"source_location": rel,
             "asset_type": asset_type,
             "file_name": os.path.basename(full),
             "folder_path": os.path.dirname(rel)}
    # A broken file should not stop the whole crawl, so catch errors per asset.
    try:
        asset.update(extractor(full))
    except Exception as e:
        asset["compact_text"] = ""
        asset["error"] = str(e)  # keep the reason so we can see it later
    return asset


# Runs only with "python extract.py", not when another file imports this one.
if __name__ == "__main__":
    # Corpus path is relative to this file, so it works from any working folder.
    corpus = os.path.join(os.path.dirname(os.path.abspath(__file__)), "SIA_Starter_Pack", "corpus")
    results = crawl(corpus)
    # One line per asset: type, size of compact_text, file name (+ error if any).
    for a in results:
        flag = " [SCANNED]" if a.get("is_scanned") else ""
        error = f" [ERROR: {a['error']}]" if "error" in a else ""
        print(f"{a['asset_type']:<9} {len(a['compact_text']):>5}  {a['file_name']}{flag}{error}")
    # Total count; the starter pack README says 46.
    print(f"\nTotal assets: {len(results)}")
