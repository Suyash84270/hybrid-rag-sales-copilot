# store.py
# -----------------------------------------------------------------------------
# PURPOSE: Keep everything in one SQLite database file (sia.db).
# - assets:         one row per asset, DRAFT until a human approves it
# - relationships:  links between assets (IMPLEMENTS, CASE_STUDY_OF, ...)
# - logs:           every AI call with time, tokens and cost
# - edits:          every field a human changed when approving
# - content_gaps:   searches that found nothing (filled later by search.py)
# Also holds the ingestion pipeline: crawl -> tag -> save draft -> (approve).
# Usage:
#   python store.py ingest          -> ingest drafts only
#   python store.py ingest --auto   -> ingest and auto-approve everything
#   python store.py ingest --auto --include-held  -> also the 2 demo assets (for evaluation)
#   python store.py ingest --auto --folder <path>  -> ingest another folder
#   python store.py stats           -> counts and total cost
#   python store.py reset-demo      -> remove the 2 demo assets (demo recording only)
# -----------------------------------------------------------------------------

import hashlib  # make a fingerprint (hash) of each file to spot changes
import json  # store dicts and lists as text in the database
import os  # file paths
import re  # find a year in a folder path
import sqlite3  # the database, built into Python
import sys  # read command line arguments
import time  # measure how long embedding calls take
from datetime import datetime  # timestamps for rows
import numpy as np  # cosine similarity between embeddings
import openai  # embeddings API
from dotenv import load_dotenv  # read API keys from .env
import extract  # crawl the corpus
import tagger  # draft metadata with the AI

# The database file sits next to this script, so it is found from any folder.
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sia.db")

# Embedding model and its price in USD per 1 million input tokens.
# ASSUMPTION: price from OpenAI's price page at time of writing; re-check it.
EMBED_MODEL = "text-embedding-3-small"
EMBED_PRICE = 0.02

# Two decks this similar are treated as regional variants of each other.
# ASSUMPTION: 0.93 is a tuned guess, not measured; adjust after evaluation.
VARIANT_THRESHOLD = 0.93

# Assets left out of "ingest --auto" on purpose, so they can be ingested by
# hand in the demo (showing draft -> human review -> approve -> new links).
# Any source_location containing one of these texts is skipped completely.
HOLD_FOR_DEMO = ["Connected Vehicle Telematics - Pitch Deck v3.pptx",
                 "repos/telematics-pdm-accelerator"]

# Business fields used (with title and text) to build the embedding.
EMBED_FIELDS = ["industry", "solution_area", "persona", "asset_purpose",
                "customer", "business_problem", "outcomes", "technology"]


def now():
    """Return the current time as text, e.g. "2026-12-14T10:30:00".

    Input: none. Output: str.
    """
    return datetime.now().isoformat(timespec="seconds")


def connect():
    """Open the database.

    Input: none. Output: sqlite3 connection whose rows act like dicts.
    """
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # lets us read columns by name: row["status"]
    return conn


def init_db():
    """Create all tables if they do not exist yet. Safe to call many times.

    Input: none. Output: none.
    """
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS assets (
            source_location TEXT PRIMARY KEY,  -- unique key, e.g. drives/EMEA/...
            asset_type TEXT,
            er_number TEXT,
            status TEXT,                       -- DRAFT or APPROVED
            metadata TEXT,                     -- the 3-block record as JSON
            compact_text TEXT,
            embedding TEXT,                    -- list of floats as JSON
            file_hash TEXT,                    -- fingerprint to detect changes
            created_at TEXT,
            approved_at TEXT);
        CREATE TABLE IF NOT EXISTS relationships (
            source TEXT, target TEXT, type TEXT,
            origin TEXT);                      -- "rule" or "human"
        CREATE TABLE IF NOT EXISTS logs (
            time TEXT, step TEXT, provider TEXT, model TEXT, latency REAL,
            input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, details TEXT);
        CREATE TABLE IF NOT EXISTS edits (
            time TEXT, source_location TEXT, field TEXT,
            old_value TEXT, new_value TEXT, user TEXT);
        CREATE TABLE IF NOT EXISTS content_gaps (
            time TEXT, user_id TEXT, query TEXT);
        """)


def file_hash(path):
    """Fingerprint a file, or every file in a folder (for repos).

    Input: path (str) to a file or folder.
    Output: sha256 hex string; changes whenever any content changes.
    """
    h = hashlib.sha256()
    if os.path.isfile(path):
        files = [path]
    else:
        # All files in the folder, sorted so the order is always the same.
        files = sorted(os.path.join(root, name) for root, _, names in os.walk(path) for name in names)
    for f in files:
        # Include the name relative to the asset (so renames inside a repo count
        # as changes), never the full path: moving the project or giving the
        # folder as a relative path must not look like a change.
        h.update(os.path.relpath(f, path).replace("\\", "/").encode())
        with open(f, "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()


def save_draft(asset, draft, hash_value=None):
    """Store (or overwrite) an asset as DRAFT.

    Input: asset dict from extract.py, draft dict from tagger.py, file hash (str).
    Output: none.
    """
    er = draft["common"]["er_number"]["value"]  # copy to its own column for fast lookups
    with connect() as conn:
        # Insert a new row, or replace the old one if the asset changed.
        conn.execute("""
            INSERT INTO assets (source_location, asset_type, er_number, status, metadata,
                                compact_text, embedding, file_hash, created_at, approved_at)
            VALUES (?, ?, ?, 'DRAFT', ?, ?, NULL, ?, ?, NULL)
            ON CONFLICT(source_location) DO UPDATE SET
                asset_type=excluded.asset_type, er_number=excluded.er_number, status='DRAFT',
                metadata=excluded.metadata, compact_text=excluded.compact_text, embedding=NULL,
                file_hash=excluded.file_hash, created_at=excluded.created_at, approved_at=NULL""",
            (asset["source_location"], asset["asset_type"], er, json.dumps(draft),
             asset["compact_text"], hash_value, now()))
        # A draft is not approved, so its old rule-based links no longer hold.
        conn.execute("DELETE FROM relationships WHERE origin='rule' AND (source=? OR target=?)",
                     (asset["source_location"], asset["source_location"]))


def log_step(log, details=""):
    """Save one AI-call log (from tagger.tag_asset or embed_text).

    Input: log dict, details (str) e.g. which asset. Output: none.
    """
    with connect() as conn:
        conn.execute("INSERT INTO logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (now(), log["step"], log["provider"], log["model"], log["latency_s"],
                      log["input_tokens"], log["output_tokens"], log["cost_usd"], details))


def log_edit(source_location, field_name, old_value, new_value, user):
    """Record one field a human changed.

    Input: asset key, field name, old and new values (any, stored as JSON), user.
    Output: none.
    """
    with connect() as conn:
        conn.execute("INSERT INTO edits VALUES (?, ?, ?, ?, ?, ?)",
                     (now(), source_location, field_name,
                      json.dumps(old_value), json.dumps(new_value), user))


def embed_text(text):
    """Turn text into a list of numbers (embedding) so similar texts are close.

    Input: text (str). Output: list of floats. Also logs the call and its cost.
    """
    start = time.time()  # stopwatch for the log
    response = openai.OpenAI().embeddings.create(model=EMBED_MODEL, input=text)
    tokens = response.usage.prompt_tokens  # embeddings only charge input tokens
    log_step({"step": "embed", "provider": "openai", "model": EMBED_MODEL,
              "latency_s": round(time.time() - start, 2), "input_tokens": tokens,
              "output_tokens": 0, "cost_usd": round(tokens * EMBED_PRICE / 1_000_000, 8)})
    return response.data[0].embedding


def cosine(a, b):
    """Cosine similarity of two embeddings: 1.0 = same meaning, 0 = unrelated.

    Input: two lists of floats. Output: float.
    """
    a, b = np.array(a), np.array(b)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def value_of(metadata, block, name):
    """Read a field's value from a metadata record, or None if missing.

    Input: metadata dict, block name, field name. Output: the value.
    """
    f = metadata.get(block, {}).get(name)
    return f.get("value") if isinstance(f, dict) else f  # tolerate bare values


def variant_rank(row, metadata):
    """Decide which of two variant decks is the copy (higher rank = the copy).

    Input: asset row, its metadata. Output: tuple (not_emea, year).
    """
    # ASSUMPTION: EMEA holds master decks; other regions copy them.
    not_emea = value_of(metadata, "common", "region") != "EMEA"
    # SIMPLIFICATION: "newer" = highest year (20xx) found in the folder path;
    # 0 if no year. We have no reliable file dates.
    years = re.findall(r"20\d\d", row["source_location"])
    return (not_emea, max(int(y) for y in years) if years else 0)


def infer_relationships(source_location):
    """Create rule-based links between this APPROVED asset and other APPROVED ones.

    Input: source_location of an approved asset.
    Output: number of links created.
    """
    with connect() as conn:
        rows = conn.execute("SELECT * FROM assets WHERE status='APPROVED'").fetchall()
        # Remove old rule links of this asset first, so re-running never duplicates.
        conn.execute("DELETE FROM relationships WHERE origin='rule' AND (source=? OR target=?)",
                     (source_location, source_location))

        me = next((r for r in rows if r["source_location"] == source_location), None)
        if me is None:
            return 0  # not approved, so no links
        my_meta = json.loads(me["metadata"])
        er = me["er_number"]
        links = []  # (source, target, type) found for this asset

        # Pass 1: two very similar decks are regional variants (needs both embeddings).
        # Done first and saved, because the master deck (pass 2) depends on it.
        if me["asset_type"] == "deck" and me["embedding"]:
            for other in rows:
                if other["source_location"] == source_location or other["asset_type"] != "deck" \
                        or not other["embedding"]:
                    continue
                if cosine(json.loads(me["embedding"]), json.loads(other["embedding"])) > VARIANT_THRESHOLD:
                    # The newer or non-EMEA deck points to the other (the master).
                    if variant_rank(me, my_meta) >= variant_rank(other, json.loads(other["metadata"])):
                        links.append((me["source_location"], other["source_location"], "VARIANT_OF"))
                    else:
                        links.append((other["source_location"], me["source_location"], "VARIANT_OF"))
        for src, tgt, kind in links:
            conn.execute("INSERT INTO relationships VALUES (?, ?, ?, 'rule')", (src, tgt, kind))

        # Pass 2: same engagement rules (only with an ER number).
        er_links = []
        if er:
            same_er = [r for r in rows if r["er_number"] == er and r["source_location"] != source_location]
            master = master_deck(conn, er)
            # IMPLEMENTS: code links only to the MASTER deck of its ER, not to
            # every regional copy (one implementation, one original pitch).
            if me["asset_type"] == "code" and master:
                er_links.append((source_location, master, "IMPLEMENTS"))
            if me["asset_type"] == "deck" and master == source_location:
                codes = [r["source_location"] for r in same_er if r["asset_type"] == "code"]
                for code in codes:
                    # This deck is the new master: move the code's IMPLEMENTS link here.
                    conn.execute("DELETE FROM relationships WHERE origin='rule' AND type='IMPLEMENTS' AND source=?",
                                 (code,))
                    er_links.append((code, source_location, "IMPLEMENTS"))

            for other in same_er:
                other_meta = json.loads(other["metadata"])
                pair = []
                # A case study that shares an ER with a deck documents it.
                for a, b, a_meta in ((me, other, my_meta), (other, me, other_meta)):
                    if value_of(a_meta, "business_context", "asset_purpose") == "Case Study" \
                            and b["asset_type"] == "deck":
                        pair.append((a["source_location"], b["source_location"], "CASE_STUDY_OF"))
                # Same ER but no specific link for this pair: just "same engagement".
                # shortcut: a code link moved away from an old master leaves that
                # pair unlinked until the old master is approved again.
                linked = any({l[0], l[1]} == {source_location, other["source_location"]}
                             for l in links + er_links + pair)
                if not linked:
                    pair.append((source_location, other["source_location"], "SAME_ENGAGEMENT"))
                er_links += pair

        for src, tgt, kind in er_links:
            conn.execute("INSERT INTO relationships VALUES (?, ?, ?, 'rule')", (src, tgt, kind))
    return len(links) + len(er_links)


def master_deck(conn, er_number):
    """Find the master deck of an engagement: an APPROVED deck that is not
    VARIANT_OF another deck.

    ASSUMPTION: if several decks qualify, prefer the one most copied
    (most incoming VARIANT_OF links), then EMEA, then the newest year in its path.
    Input: open connection, ER number. Output: source_location or None.
    """
    decks = conn.execute("""SELECT source_location, metadata FROM assets
                            WHERE status='APPROVED' AND asset_type='deck' AND er_number=?""",
                         (er_number,)).fetchall()
    variants = conn.execute("SELECT source, target FROM relationships WHERE type='VARIANT_OF'").fetchall()
    copies = {v["source"] for v in variants}  # decks that are a copy of another
    masters = [d for d in decks if d["source_location"] not in copies] or decks  # fall back to any deck
    if not masters:
        return None

    def rank(d):
        """Sort key for a candidate master deck. Input: row. Output: tuple."""
        incoming = sum(1 for v in variants if v["target"] == d["source_location"])
        not_emea, year = variant_rank(d, json.loads(d["metadata"]))
        return (incoming, not not_emea, year)  # EMEA ranks higher

    return max(masters, key=rank)["source_location"]


def approve_asset(source_location, final_metadata, user):
    """The COMMITTER: a human (or "auto") confirms the metadata.

    Records changed fields, saves the final metadata, marks APPROVED,
    creates the embedding and links the asset to others.
    Input: asset key, final metadata dict, user name.
    Output: number of relationships created.
    """
    asset = get_asset(source_location)
    old = asset["metadata"]

    # Compare every field, block by block, and log what the human changed.
    for block in ("common", "business_context", "asset_specific"):
        names = set(old.get(block, {})) | set(final_metadata.get(block, {}))
        for name in sorted(names):
            before = value_of(old, block, name)
            after = value_of(final_metadata, block, name)
            if before != after:
                log_edit(source_location, f"{block}.{name}", before, after, user)

    # A repo has no region folder. It belongs to its deal, so it takes the
    # region of that deal's master deck. Done after the edit log, because
    # this is a rule, not a human change.
    # shortcut: only works if the deck is approved before the repo.
    er = value_of(final_metadata, "common", "er_number")
    if asset["asset_type"] == "code" and er:
        with connect() as conn:
            master = master_deck(conn, er)
        if master:
            region = value_of(get_asset(master)["metadata"], "common", "region")
            final_metadata["common"]["region"] = {"value": region, "confidence": 0.8}  # inferred, not read

    # Embedding text: title + business fields + the content itself.
    parts = [str(value_of(final_metadata, "common", "title"))]
    parts += [f"{n}: {value_of(final_metadata, 'business_context', n)}" for n in EMBED_FIELDS]
    vector = embed_text("\n".join(parts) + "\n\n" + asset["compact_text"])

    # Save final metadata, status, embedding; keep er_number column in step.
    with connect() as conn:
        conn.execute("""UPDATE assets SET metadata=?, status='APPROVED', approved_at=?,
                        embedding=?, er_number=? WHERE source_location=?""",
                     (json.dumps(final_metadata), now(), json.dumps(vector),
                      value_of(final_metadata, "common", "er_number"), source_location))

    return infer_relationships(source_location)


def get_asset(source_location):
    """Read one asset.

    Input: source_location. Output: dict (metadata and embedding parsed), or None.
    """
    with connect() as conn:
        row = conn.execute("SELECT * FROM assets WHERE source_location=?", (source_location,)).fetchone()
    if row is None:
        return None
    asset = dict(row)
    asset["metadata"] = json.loads(asset["metadata"])
    asset["embedding"] = json.loads(asset["embedding"]) if asset["embedding"] else None
    return asset


def list_assets(status=None):
    """List assets, optionally only DRAFT or only APPROVED.

    Input: status (None, "DRAFT" or "APPROVED").
    Output: list of dicts (metadata parsed; text and embedding left out to stay light).
    """
    sql = "SELECT source_location, asset_type, er_number, status, metadata FROM assets"
    with connect() as conn:
        if status:
            rows = conn.execute(sql + " WHERE status=?", (status,)).fetchall()
        else:
            rows = conn.execute(sql).fetchall()
    return [dict(r, metadata=json.loads(r["metadata"])) for r in rows]


def get_related(source_location):
    """List every link to or from an asset.

    Input: source_location. Output: list of dicts (source, target, type, origin).
    """
    with connect() as conn:
        rows = conn.execute("SELECT * FROM relationships WHERE source=? OR target=?",
                            (source_location, source_location)).fetchall()
    return [dict(r) for r in rows]


def ingest_folder(corpus_root, auto_approve=False, include_held=False):
    """Incremental ingestion: crawl, skip unchanged assets, tag new/changed ones.

    Input: corpus_root (str), auto_approve (bool) to approve drafts as-is,
           include_held (bool) to also ingest HOLD_FOR_DEMO assets (for evaluation).
    Output: dict with counts of tagged and skipped assets.
    """
    init_db()
    tagged, skipped, held = 0, 0, 0
    # SIMPLIFICATION: extraction runs for every file (it is fast and free);
    # only the paid AI tagging is skipped for unchanged files.
    for asset in extract.crawl(corpus_root):
        loc = asset["source_location"]
        # In auto mode, leave the demo assets alone (see HOLD_FOR_DEMO).
        # include_held is used by evaluation, which needs all 46 assets.
        if auto_approve and not include_held and any(text in loc for text in HOLD_FOR_DEMO):
            held += 1
            continue
        hash_value = file_hash(os.path.join(corpus_root, loc))
        existing = get_asset(loc)
        if existing and existing["file_hash"] == hash_value:
            skipped += 1  # same content as last time: nothing to do
            continue
        draft, log = tagger.tag_asset(asset)  # paid AI call
        log_step(log, details=loc)
        save_draft(asset, draft, hash_value)
        if auto_approve:
            approve_asset(loc, draft, "auto")  # accept the AI draft unchanged
        tagged += 1
        print(f"tagged {loc}")
    return {"tagged": tagged, "skipped": skipped, "held_for_demo": held}


def stats():
    """Print counts of assets and relationships, and total AI cost.

    Input: none. Output: none (prints).
    """
    init_db()
    with connect() as conn:
        for row in conn.execute("SELECT status, asset_type, COUNT(*) n FROM assets GROUP BY 1, 2"):
            print(f"assets  {row['status']:<9} {row['asset_type']:<9} {row['n']}")
        for row in conn.execute("SELECT type, COUNT(*) n FROM relationships GROUP BY 1"):
            print(f"links   {row['type']:<16} {row['n']}")
        cost = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM logs").fetchone()[0]
        print(f"total AI cost: ${cost:.4f}")


def reset_demo():
    """Remove the HOLD_FOR_DEMO assets so they can be ingested live again.

    ONLY for recording the demo: deletes those assets, their relationships,
    edits and logs, and clears all content gaps.
    SIMPLIFICATION: embedding logs carry no asset name, so they are kept.
    Input: none. Output: list of removed source_locations.
    """
    init_db()
    with connect() as conn:
        locations = [r[0] for r in conn.execute("SELECT source_location FROM assets")
                     if any(text in r[0] for text in HOLD_FOR_DEMO)]
        for loc in locations:
            conn.execute("DELETE FROM assets WHERE source_location=?", (loc,))
            conn.execute("DELETE FROM relationships WHERE source=? OR target=?", (loc, loc))
            conn.execute("DELETE FROM edits WHERE source_location=?", (loc,))
            conn.execute("DELETE FROM logs WHERE details=?", (loc,))
        conn.execute("DELETE FROM content_gaps")
    return locations


# Command line: "ingest", "ingest --auto", "stats" or "reset-demo".
if __name__ == "__main__":
    load_dotenv()  # API keys from .env (never printed)
    corpus = os.path.join(os.path.dirname(os.path.abspath(__file__)), "SIA_Starter_Pack", "corpus")
    # Optional "--folder <path>" to ingest another folder (with drives/ and/or repos/ inside).
    if "--folder" in sys.argv:
        corpus = sys.argv[sys.argv.index("--folder") + 1]
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "ingest":
        print(ingest_folder(corpus, auto_approve="--auto" in sys.argv,
                            include_held="--include-held" in sys.argv))
    elif command == "stats":
        stats()
    elif command == "reset-demo":
        print("removed:", reset_demo())
    else:
        print("Usage: python store.py ingest [--auto] [--include-held] [--folder <path>] "
              "| python store.py stats | python store.py reset-demo")
