# search.py
# -----------------------------------------------------------------------------
# PURPOSE: The Discovery Agent: find the best assets for a seller's question.
# Steps, each logged (time and cost) through store.log_step:
#   1. load the user and their access groups (reference/users.csv)
#   2. decompose the question with the AI into an intent + filters
#   3. hybrid retrieval: embedding similarity + metadata bonuses
#      + a bonus for assets linked to the best hits
#   4. rerank for variety (no near-duplicates, mix of asset types)
#   5. "no match" check: if nothing is close enough, say so honestly
#      and save the question as a content gap.
# Permissions are checked FIRST, so a forbidden asset never shows up.
# Usage:
#   python search.py "query text" --user U02
#   python search.py --file queries.txt --user U02   (one query per line)
# -----------------------------------------------------------------------------

import argparse  # read command line options
import csv  # read users.csv
import json  # metadata and embeddings are stored as JSON text
import os  # file paths
import re  # find ER numbers in the question
import time  # measure how long each step takes
from dotenv import load_dotenv  # API keys from .env
import store  # database, embeddings, logging
import tagger  # call_llm, parse_json, prices

USERS_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "SIA_Starter_Pack", "reference", "users.csv")

# ---- Scoring weights (added on top of cosine similarity, which is ~0.1-0.7) --
INDUSTRY_BONUS = 0.10  # industry filter matches
PERSONA_BONUS = 0.05  # persona filter matches
REGION_BONUS = 0.05  # region filter matches
SOLUTION_BONUS = 0.08  # solution area filter matches
TYPE_BONUS = 0.05  # asset type filter matches (deck / document / code)
RELATION_BONUS = 0.05  # asset is linked to one of the top vector hits
RELATION_TOP_HITS = 5  # how many top vector hits we follow links from
ER_BONUS = 0.5  # asset has the exact ER number typed in the query (strong: exact lookup)

# ---- Reranking -------------------------------------------------------------
DUPLICATE_THRESHOLD = 0.93  # cosine above this = near-duplicate (same guess as store.py)
TYPE_PENALTY = 0.05  # asset type already in the picked results
PURPOSE_PENALTY = 0.05  # asset purpose (Pitch, Case Study...) already picked

# ---- No match --------------------------------------------------------------
# If the best raw cosine similarity is below this, nothing really answers
# the question. Chosen on the 25 gold queries; only one true no-match
# query, so this is fragile.
NO_MATCH_THRESHOLD = 0.325

# Access levels everyone may see. Anything else needs a matching group.
OPEN_LEVELS = ["public", "internal"]

# Prompt for the decomposition step. <<QUERY>> is replaced with the question.
DECOMPOSE_PROMPT = """You turn a salesperson's question into a search request for a sales asset library.

Question: <<QUERY>>

Return ONLY a JSON object like:
{"intent": "...", "filters": {"industry": [], "persona": [], "region": [], "asset_type": [], "solution_area": []}}

Rules:
- intent: a short phrase with the core topic, e.g. "predictive maintenance for connected vehicles".
- industry: paths from broad to specific joined by " > ", e.g. "car maker" -> "Manufacturing > Automotive".
- persona: job titles mentioned, e.g. "CIO", "CFO", "Head of Operations".
- region: only these values: AMER, EMEA, APAC, INDIA. "European" or "Europe" -> EMEA, "US" or "American" -> AMER, "Asian" -> APAC, "Indian" -> INDIA.
- asset_type: only these values: deck, document, code. Only if the question asks for that kind of asset.
- solution_area: e.g. "Predictive Maintenance", "Generative AI", "Claims Automation".
- Leave a list empty if the question does not mention it. Do not guess.
"""


def log(step, start, details="", provider="local", model="-", tokens_in=0, tokens_out=0, cost=0.0):
    """Save one step in the logs table (time taken, tokens, cost).

    Input: step name, start time (from time.time()), optional details and AI usage.
    Output: none.
    """
    store.log_step({"step": step, "provider": provider, "model": model,
                    "latency_s": round(time.time() - start, 3),
                    "input_tokens": tokens_in, "output_tokens": tokens_out,
                    "cost_usd": round(cost, 8)}, details=details)


def load_users():
    """Read every user from users.csv.

    Input: none. Output: list of dicts (user_id, name, region, role, groups list).
    """
    with open(USERS_CSV, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["groups"] = row["groups"].split(";")  # "a;b" -> ["a", "b"]
    return rows


def load_user(user_id):
    """Find one user.

    Input: user_id like "U02". Output: user dict. Raises ValueError if unknown.
    """
    for user in load_users():
        if user["user_id"] == user_id:
            return user
    raise ValueError(f"Unknown user {user_id}")


def can_see(user, metadata):
    """Permission check (rules from reference/access_rules.txt).

    MOST IMPORTANT SAFETY RULE: this runs before any scoring, so an asset
    the user may not see can never appear in results or in linked assets.
    Input: user dict, asset metadata dict. Output: True if visible.
    """
    level = store.value_of(metadata, "common", "access_level")
    # public and internal: every employee may see it.
    if level in OPEN_LEVELS:
        return True
    # content-admins see everything.
    if "content-admins" in user["groups"]:
        return True
    # Anything else (client_confidential, or an unknown/missing level, to be
    # safe) needs one of the user's groups in allowed_groups.
    allowed = store.value_of(metadata, "common", "allowed_groups") or []
    return any(group in allowed for group in user["groups"])


def decompose_query(query, user):
    """Ask the AI to split the question into an intent and filters.

    Input: query (str), user dict (kept for logging).
    Output: dict {"intent": str, "filters": {name: list}}.
    """
    start = time.time()
    # temperature 0: the same question is always decomposed the same way.
    text, tokens_in, tokens_out = tagger.call_llm(DECOMPOSE_PROMPT.replace("<<QUERY>>", query), temperature=0)
    price_in, price_out = tagger.PRICES.get(tagger.current_model(), (0.0, 0.0))
    log("decompose", start, details=f"{user['user_id']}: {query}", provider=tagger.PROVIDER,
        model=tagger.current_model(), tokens_in=tokens_in, tokens_out=tokens_out,
        cost=(tokens_in * price_in + tokens_out * price_out) / 1_000_000)

    # If the AI answer is broken, fall back to the raw question with no filters.
    try:
        answer = tagger.parse_json(text)
    except ValueError:
        answer = {}
    filters = answer.get("filters") or {}
    # Make sure every filter exists and is a list, whatever the AI returned.
    clean = {}
    for name in ["industry", "persona", "region", "asset_type", "solution_area"]:
        value = filters.get(name) or []
        clean[name] = value if isinstance(value, list) else [value]
    return {"intent": answer.get("intent") or query, "filters": clean}


def contains_match(wanted, have):
    """True if any wanted text and any asset text contain each other (ignoring case).

    Input: wanted (list of str), have (list of str). Output: matched text or None.
    """
    for w in wanted:
        for h in have:
            if w and h and (w.lower() in h.lower() or h.lower() in w.lower()):
                return h
    return None


def as_list(value):
    """Turn a value into a list of strings (None -> [], "x" -> ["x"]).

    Input: any. Output: list of str.
    """
    if value is None:
        return []
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]


def visible_assets(user):
    """All APPROVED assets this user may see, with metadata and embedding parsed.

    Input: user dict. Output: list of dicts.
    """
    with store.connect() as conn:
        rows = conn.execute("""SELECT source_location, asset_type, metadata, embedding
                               FROM assets WHERE status='APPROVED'""").fetchall()
    assets = []
    for row in rows:
        metadata = json.loads(row["metadata"])
        if not can_see(user, metadata):  # permission filter comes first
            continue
        assets.append({"source_location": row["source_location"], "asset_type": row["asset_type"],
                       "metadata": metadata,
                       "embedding": json.loads(row["embedding"]) if row["embedding"] else None})
    return assets


def hybrid_retrieve(intent, filters, user, k=25, query=""):
    """Score every visible asset: similarity + metadata bonuses + link bonus.

    Filters are SOFT (a bonus, never an exclusion) because the AI tags can be
    wrong; a hard filter would hide a good asset over one bad tag.
    Input: intent (str), filters dict, user dict, k (how many to return),
           query (the original question, to spot ER numbers).
    Output: (top k candidates sorted by score, best raw cosine over all assets).
    """
    query_vector = store.embed_text(intent)  # embed_text logs its own cost
    # Also embed the ORIGINAL question and keep the higher similarity of the
    # two, so a badly rewritten intent cannot hide a real match.
    original_vector = store.embed_text(query) if query and query.strip() != intent.strip() else None
    start = time.time()
    # ER numbers typed in the question, e.g. "ER-2041" (exact lookup, not meaning).
    wanted_ers = set(re.findall(r"ER-\d{4}", query.upper()))
    candidates = []
    for asset in visible_assets(user):
        if asset["embedding"] is None:
            continue  # cannot compare without an embedding
        m = asset["metadata"]
        similarity = store.cosine(query_vector, asset["embedding"])
        reasons = [f"Semantic similarity {similarity:.2f} to '{intent}'"]
        if original_vector is not None:
            original_similarity = store.cosine(original_vector, asset["embedding"])
            if original_similarity > similarity:  # the original wording matches better
                similarity = original_similarity
                reasons = [f"Semantic similarity {similarity:.2f} to the original question"]
        score = similarity

        # Industry: one path is a prefix of the other, e.g. "Manufacturing > Automotive".
        for want in filters["industry"]:
            hit = next((h for h in as_list(value_of(m, "business_context", "industry"))
                        if h.lower().startswith(want.lower()) or want.lower().startswith(h.lower())), None)
            if hit:
                score += INDUSTRY_BONUS
                reasons.append(f"Industry: {hit}")
                break  # one industry bonus per asset is enough

        # Persona, region, solution area: contains-match ignoring case.
        for name, block, field, bonus in [("persona", "business_context", "persona", PERSONA_BONUS),
                                          ("region", "common", "region", REGION_BONUS),
                                          ("solution_area", "business_context", "solution_area", SOLUTION_BONUS)]:
            hit = contains_match(filters[name], as_list(value_of(m, block, field)))
            if hit:
                score += bonus
                reasons.append(f"{name.replace('_', ' ').capitalize()}: {hit}")

        # Asset type must match exactly (deck / document / code).
        if asset["asset_type"] in [t.lower() for t in filters["asset_type"]]:
            score += TYPE_BONUS
            reasons.append(f"Asset type: {asset['asset_type']}")

        # Exact ER number match: a strong bonus so every asset of that deal ranks high.
        er = value_of(m, "common", "er_number")
        if er and er in wanted_ers:
            score += ER_BONUS
            reasons.append(f"Exact engagement match: {er}")

        candidates.append(dict(asset, similarity=similarity, score=score, reasons=reasons))

    # Relationship-aware bonus: assets linked to the best vector hits get a nudge,
    # e.g. the case study or code behind a strongly matching deck.
    by_location = {c["source_location"]: c for c in candidates}
    top_hits = sorted(candidates, key=lambda c: c["similarity"], reverse=True)[:RELATION_TOP_HITS]
    for hit in top_hits:
        hit_title = value_of(hit["metadata"], "common", "title")
        for link in store.get_related(hit["source_location"]):
            other = link["target"] if link["source"] == hit["source_location"] else link["source"]
            # Only assets already in candidates, i.e. visible to this user.
            if other in by_location and not by_location[other].get("linked_bonus"):
                by_location[other]["score"] += RELATION_BONUS
                by_location[other]["linked_bonus"] = True  # one bonus per asset
                by_location[other]["reasons"].append(f"Linked ({link['type']}) to top hit '{hit_title}'")

    best_similarity = max((c["similarity"] for c in candidates), default=0.0)
    candidates.sort(key=lambda c: c["score"], reverse=True)
    log("retrieve", start, details=f"{len(candidates)} visible assets scored")
    return candidates[:k], best_similarity


def value_of(metadata, block, name):
    """Shortcut to store.value_of (read one field's value).

    Input: metadata dict, block, field name. Output: the value.
    """
    return store.value_of(metadata, block, name)


def rerank(candidates, n=5, keep_same_deal=False):
    """Pick n results greedily for variety.

    At each step take the best remaining candidate after penalties:
    - skip near-duplicates of an already picked asset (VARIANT_OF link or
      cosine > DUPLICATE_THRESHOLD), so 3 regional copies of one deck
      do not fill the list;
    - penalise an asset type or purpose already picked, so results mix
      decks, case studies and code.
    Input: candidates (from hybrid_retrieve), n, keep_same_deal (True = do not
           apply the "one deal, one deck" rule). Output: list of picked candidates.
    """
    start = time.time()
    # All VARIANT_OF pairs, both directions, for a quick lookup.
    with store.connect() as conn:
        pairs = conn.execute("SELECT source, target FROM relationships WHERE type='VARIANT_OF'").fetchall()
    variants = {(p["source"], p["target"]) for p in pairs} | {(p["target"], p["source"]) for p in pairs}
    # Parent of each variant (the deck it is a copy of), to spot "siblings".
    parents = {}
    for p in pairs:
        parents.setdefault(p["source"], set()).add(p["target"])

    def near_duplicate(a, b):
        """True if a and b are near-duplicates. Input: two candidates. Output: bool."""
        la, lb = a["source_location"], b["source_location"]
        # Directly linked as variants.
        if (la, lb) in variants:
            return True
        # Siblings: both are variants of the same parent deck.
        if parents.get(la, set()) & parents.get(lb, set()):
            return True
        # Same deal and same kind of asset: one deal, one deck in the top 5.
        er = value_of(a["metadata"], "common", "er_number")
        if not keep_same_deal and er and er == value_of(b["metadata"], "common", "er_number") \
                and a["asset_type"] == b["asset_type"]:
            return True
        # Almost identical content.
        return store.cosine(a["embedding"], b["embedding"]) > DUPLICATE_THRESHOLD

    picked, remaining = [], list(candidates)
    while remaining and len(picked) < n:
        best, best_score = None, None
        for c in list(remaining):
            # Near-duplicate of something already picked: drop it for good.
            # The one picked earlier (higher score after penalties) is the one kept.
            if any(near_duplicate(c, p) for p in picked):
                remaining.remove(c)
                continue
            # Variety penalties.
            score = c["score"]
            if c["asset_type"] in {p["asset_type"] for p in picked}:
                score -= TYPE_PENALTY
            purpose = value_of(c["metadata"], "business_context", "asset_purpose")
            if purpose in {value_of(p["metadata"], "business_context", "asset_purpose") for p in picked}:
                score -= PURPOSE_PENALTY
            if best_score is None or score > best_score:
                best, best_score = c, score
        if best is None:
            break  # everything left was a duplicate
        best["final_score"] = best_score
        picked.append(best)
        remaining.remove(best)
    log("rerank", start, details=f"{len(picked)} picked from {len(candidates)}")
    return picked


def search(query, user_id):
    """Run the whole Discovery pipeline for one question.

    Input: query (str), user_id (str).
    Output: dict with decomposition, results (list), no_match (bool), best_similarity.
    """
    user = load_user(user_id)
    decomposition = decompose_query(query, user)
    candidates, best_similarity = hybrid_retrieve(decomposition["intent"], decomposition["filters"], user,
                                                  query=query)
    # A question naming an ER number asks for everything in that deal, so the
    # "one deal, one deck" duplicate rule would hide exactly what was asked for.
    picked = rerank(candidates, keep_same_deal=bool(re.search(r"ER-\d{4}", query.upper())))

    # Honest "no match": nothing is semantically close enough.
    no_match = best_similarity < NO_MATCH_THRESHOLD
    if no_match:
        # Save the question so content teams see what sellers miss.
        with store.connect() as conn:
            conn.execute("INSERT INTO content_gaps VALUES (?, ?, ?)", (store.now(), user_id, query))

    results = []
    for c in picked:
        m = c["metadata"]
        # Linked assets, but only APPROVED ones this user may see (safety rule).
        related = []
        for link in store.get_related(c["source_location"]):
            other = link["target"] if link["source"] == c["source_location"] else link["source"]
            other_asset = store.get_asset(other)
            if other_asset and other_asset["status"] == "APPROVED" and can_see(user, other_asset["metadata"]):
                related.append({"type": link["type"],
                                "direction": "out" if link["source"] == c["source_location"] else "in",
                                "title": value_of(other_asset["metadata"], "common", "title"),
                                "source_location": other})
        results.append({"title": value_of(m, "common", "title"),
                        "source_location": c["source_location"],
                        "type": c["asset_type"],
                        "purpose": value_of(m, "business_context", "asset_purpose"),
                        "region": value_of(m, "common", "region"),
                        "score": round(c["final_score"], 3),
                        "reasons": c["reasons"],
                        "related": related,
                        "label": "Partial match" if no_match else "Match"})
    return {"decomposition": decomposition, "results": results,
            "no_match": no_match, "best_similarity": round(best_similarity, 3)}


def print_result(query, user_id, out):
    """Print one search result in a readable way.

    Input: query, user_id, output of search(). Output: none (prints).
    """
    print(f"\nQUERY ({user_id}): {query}")
    print(f"INTENT: {out['decomposition']['intent']}")
    print(f"FILTERS: { {k: v for k, v in out['decomposition']['filters'].items() if v} }")
    print(f"BEST SIMILARITY: {out['best_similarity']}")
    if out["no_match"]:
        print("NO MATCH: nothing directly answers this (saved as content gap). Closest partial matches:")
    for i, r in enumerate(out["results"], start=1):
        print(f"\n {i}. [{r['label']}] {r['title']}  ({r['type']}, {r['purpose']}, {r['region']})  score {r['score']}")
        print(f"    {r['source_location']}")
        for reason in r["reasons"]:
            print(f"    - {reason}")
        for link in r["related"]:
            arrow = "->" if link["direction"] == "out" else "<-"
            print(f"    linked: {link['type']} {arrow} {link['title']}")


# Command line: one query, or a file with one query per line.
if __name__ == "__main__":
    load_dotenv()  # API keys from .env (never printed)
    parser = argparse.ArgumentParser()
    parser.add_argument("query", nargs="?", help="the question")
    parser.add_argument("--file", help="text file with one query per line")
    parser.add_argument("--user", default="U01", help="user id from users.csv")
    args = parser.parse_args()

    if args.file:
        with open(args.file, encoding="utf-8") as f:
            queries = [line.strip() for line in f if line.strip()]
    else:
        queries = [args.query] if args.query else []
    if not queries:
        parser.error("give a query or --file")
    for q in queries:
        print_result(q, args.user, search(q, args.user))
