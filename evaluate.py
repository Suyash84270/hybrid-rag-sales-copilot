# evaluate.py
# -----------------------------------------------------------------------------
# PURPOSE: Measure how good the pipeline is, against the gold answer key.
# This is the ONLY file allowed to read SIA_Starter_Pack/gold/.
#   Part 1 - tagging accuracy: our auto-approved metadata vs gold metadata
#   Part 2 - retrieval: run every gold query as its user; Recall@5, nDCG@5,
#            permission leaks, no-match accuracy, variety, near-duplicates
#   Part 3 - lineage: our relationships vs gold relationships
# Prints a summary and writes everything to eval_results.md.
# Needs all 46 assets first:  python store.py ingest --auto --include-held
# Run:  python evaluate.py
# -----------------------------------------------------------------------------

import csv  # read manifest.csv and relationships.csv
import json  # read gold metadata and queries
import math  # log2 for nDCG
import os  # file paths
import re  # normalising text
from dotenv import load_dotenv  # API keys (search calls the AI)
import search  # the Discovery Agent we are testing
import store  # our database

ROOT = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(ROOT, "SIA_Starter_Pack", "gold")
OUT_FILE = os.path.join(ROOT, "eval_results.md")

# Fields compared in Part 1: (block, field). Order = how bad a mistake is,
# worst first (a wrong access level can leak data; a wrong persona cannot).
FIELDS = [("common", "access_level"), ("common", "er_number"), ("common", "region"),
          ("business_context", "asset_purpose"), ("business_context", "industry"),
          ("business_context", "solution_area"), ("business_context", "persona")]
LIST_FIELDS = ["solution_area", "persona"]  # compared by overlap

K = 5  # we evaluate the top 5 results


# ---- Small helpers -----------------------------------------------------------

def pick(row, *names):
    """Return the first of several possible keys present in a dict.

    The gold files' exact column names are not documented, so we accept
    a few likely spellings. Input: dict, candidate names. Output: value or None.
    """
    for name in names:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return None


def unwrap(value):
    """Gold or our fields may be {"value": x, ...} or just x. Return x.

    Input: any. Output: the bare value.
    """
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def norm(text):
    """Normalise for comparison: lowercase and remove all spaces.

    Input: any. Output: str ("" for None).
    """
    return re.sub(r"\s+", "", str(text).lower()) if text is not None else ""


def as_list(value):
    """Turn a value into a list (None -> [], "x" -> ["x"]).

    Input: any. Output: list.
    """
    if value in (None, ""):
        return []
    return value if isinstance(value, list) else [value]


def norm_path(path):
    """Normalise a file path or URL so ours and gold's can be compared.

    Input: str. Output: lowercase path with "/" and no leading "corpus/".
    """
    p = str(path).replace("\\", "/").lower().strip("/")
    return p.split("corpus/", 1)[-1]  # drop everything up to "corpus/"


def md_table(headers, rows):
    """Build a markdown table.

    Input: list of headers, list of rows (lists). Output: str.
    """
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for row in rows:
        lines.append("| " + " | ".join(str(c).replace("|", "/") for c in row) + " |")
    return "\n".join(lines)


def pct(x):
    """Format a share (0-1) as a percentage. Input: float or None. Output: str."""
    return "-" if x is None else f"{x * 100:.0f}%"


def mean(values):
    """Average of a list, ignoring None. Input: list. Output: float or None."""
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


# ---- Loading gold --------------------------------------------------------------

def load_manifest():
    """Read gold/manifest.csv and map OUR source_location -> gold asset ID.

    Input: none. Output: (dict our_location -> gold_id, list of unmatched gold IDs).
    """
    with open(os.path.join(GOLD, "manifest.csv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    ours = [a["source_location"] for a in store.list_assets()]
    mapping, unmatched = {}, []
    for row in rows:
        gold_id = pick(row, "asset_id", "id", "Asset ID")
        # Every path-like column of the row (source_location, local path...).
        paths = [norm_path(v) for k, v in row.items() if v and ("path" in k.lower() or "location" in k.lower())]
        # 1st try: a gold path ends with our path (e.g. ".../corpus/drives/EMEA/x.pdf").
        hit = next((o for o in ours if any(p.endswith(norm_path(o)) for p in paths)), None)
        # 2nd try: same last path part (file or repo name), only if that is unique.
        if hit is None:
            names = {p.rsplit("/", 1)[-1] for p in paths}
            same = [o for o in ours if norm_path(o).rsplit("/", 1)[-1] in names]
            hit = same[0] if len(same) == 1 else None
        if hit:
            mapping[hit] = gold_id
        else:
            unmatched.append(gold_id)
    return mapping, unmatched


def load_gold_metadata(gold_id):
    """Read gold/metadata/<id>.json. Input: gold ID. Output: dict ({} if missing)."""
    path = os.path.join(GOLD, "metadata", f"{gold_id}.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_gold_relationships():
    """Read gold/relationships.csv. Input: none. Output: list of (source, target, TYPE)."""
    with open(os.path.join(GOLD, "relationships.csv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    edges = []
    for row in rows:
        src = pick(row, "source", "source_id", "source_asset_id", "from", "src")
        tgt = pick(row, "target", "target_id", "target_asset_id", "to", "dst")
        kind = pick(row, "type", "relationship", "relation", "relationship_type")
        edges.append((src, tgt, str(kind).upper()))
    return edges


def relevant_grades(query):
    """Read a gold query's graded relevance in whatever shape it has.

    Input: gold query dict. Output: dict gold_id -> grade (only grade > 0).
    """
    rel = query.get("relevant") or {}
    grades = {}
    if isinstance(rel, dict):  # {"A01": 3, ...}
        grades = {k: int(v) for k, v in rel.items()}
    else:
        for item in rel:
            if isinstance(item, dict):  # [{"asset_id": "A01", "grade": 3}, ...]
                grades[pick(item, "asset_id", "id")] = int(pick(item, "grade", "relevance", "score") or 1)
            elif isinstance(item, (list, tuple)):  # [["A01", 3], ...]
                grades[item[0]] = int(item[1])
            else:  # ["A01", ...] without grades
                grades[item] = 1
    return {k: v for k, v in grades.items() if v > 0}


# ---- Part 1: tagging accuracy -----------------------------------------------------

def industry_match(ours, gold):
    """Compare industry lists.

    Rule: lenient = some pair agrees on the first 2 levels
    ("Manufacturing > Automotive"); exact = some pair is identical.
    Input: two values (list or str). Output: (lenient bool, exact bool).
    """
    ours_levels = [[norm(x) for x in str(i).split(">")] for i in as_list(ours)]
    gold_levels = [[norm(x) for x in str(i).split(">")] for i in as_list(gold)]
    if not ours_levels and not gold_levels:
        return True, True  # both empty: nothing to disagree on
    lenient = any(o[:2] == g[:2] for o in ours_levels for g in gold_levels)
    exact = any(o == g for o in ours_levels for g in gold_levels)
    return lenient, exact


def field_correct(name, ours, gold):
    """Is our value right? Rules (also written in the report):
    - list fields: correct if at least one item overlaps after normalising
      (both empty also counts as correct);
    - single fields: equal after normalising (lowercase, no spaces).
    Input: field name, our value, gold value. Output: bool.
    """
    if name in LIST_FIELDS:
        o, g = {norm(x) for x in as_list(ours)}, {norm(x) for x in as_list(gold)}
        return (not o and not g) or bool(o & g)
    return norm(unwrap(ours)) == norm(unwrap(gold))


def part1(mapping):
    """Tagging accuracy per field. Input: our_location -> gold_id.
    Output: (markdown text, summary dict).
    """
    # SIMPLIFICATION: we compare the CURRENT metadata. For assets approved by
    # "auto" this is exactly the raw AI draft; human-approved ones are skipped.
    approved = [a for a in store.list_assets("APPROVED") if a["source_location"] in mapping]
    with store.connect() as conn:
        edited = {r[0] for r in conn.execute("SELECT DISTINCT source_location FROM edits WHERE user != 'auto'")}
    assets = [a for a in approved if a["source_location"] not in edited]

    correct = {f"{b}.{n}": 0 for b, n in FIELDS}
    exact_industry = 0
    mistakes = []  # (severity rank, asset, field, ours, gold)
    for a in assets:
        gold = load_gold_metadata(mapping[a["source_location"]])
        for rank, (block, name) in enumerate(FIELDS):
            ours = unwrap(a["metadata"].get(block, {}).get(name))
            theirs = unwrap(gold.get(block, {}).get(name))
            if name == "industry":
                ok, exact = industry_match(ours, theirs)
                exact_industry += exact
            else:
                ok = field_correct(name, ours, theirs)
            correct[f"{block}.{name}"] += ok
            if not ok:
                mistakes.append((rank, a["source_location"], name, ours, theirs))

    n = len(assets)
    rows = [[key, f"{c}/{n}", pct(c / n if n else None)] for key, c in correct.items()]
    rows.append(["business_context.industry (exact)", f"{exact_industry}/{n}", pct(exact_industry / n if n else None)])
    total_checks = n * len(FIELDS)
    edit_share = 1 - sum(correct.values()) / total_checks if total_checks else None

    # 10 worst mistakes: most harmful fields first (see FIELDS order).
    mistakes.sort(key=lambda m: m[0])
    worst = [[m[1].rsplit("/", 1)[-1], m[2], m[3], m[4]] for m in mistakes[:10]]

    text = "\n\n".join([
        "## Part 1 - Tagging accuracy",
        f"Compared {n} auto-approved assets (raw AI drafts) with gold metadata.",
        "**Matching rules.** Normalise = lowercase + remove spaces. "
        "Single fields: equal after normalising. List fields (solution_area, persona): correct if at "
        "least one item overlaps. Industry: correct if some pair of paths agrees on the first 2 levels "
        "(e.g. `Manufacturing > Automotive`); exact-match accuracy shown separately.",
        md_table(["Field", "Correct", "Accuracy"], rows),
        f"**Share of fields a reviewer would need to edit: {pct(edit_share)}**",
        "### 10 worst mistakes (most harmful fields first)",
        md_table(["Asset", "Field", "Ours", "Gold"], worst)])
    return text, {"assets": n, "edit_share": edit_share,
                  "accuracy": {k: c / n if n else None for k, c in correct.items()}}


# ---- Part 2: retrieval --------------------------------------------------------------

def ndcg(ranked_ids, grades, k=K):
    """nDCG@k with graded relevance, gain = 2^grade - 1.

    Input: our ranked gold IDs, dict id -> grade. Output: float.
    """
    dcg = sum((2 ** grades.get(i, 0) - 1) / math.log2(pos + 2) for pos, i in enumerate(ranked_ids[:k]))
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum((2 ** g - 1) / math.log2(pos + 2) for pos, g in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


def best_threshold(points):
    """Find the NO_MATCH_THRESHOLD that best separates the queries.

    Input: list of (best_similarity, gold_no_match). Output: (threshold, accuracy).
    """
    sims = sorted({s for s, _ in points})
    # Try midpoints between neighbouring similarities (and both ends).
    options = [sims[0] - 0.01] + [(a + b) / 2 for a, b in zip(sims, sims[1:])] + [sims[-1] + 0.01]
    best = max(options, key=lambda t: sum((s < t) == g for s, g in points))
    return round(best, 3), sum((s < best) == g for s, g in points) / len(points)


def part2(mapping):
    """Run every gold query as its user and score the results.

    Input: our_location -> gold_id. Output: (markdown text, summary dict).
    """
    with open(os.path.join(GOLD, "queries.json"), encoding="utf-8") as f:
        queries = json.load(f)
    if isinstance(queries, dict):  # tolerate {"queries": [...]}
        queries = queries.get("queries", list(queries.values()))

    # Gold near-duplicate pairs: VARIANT_OF edges + duplicate_of fields.
    dup_pairs = {frozenset((s, t)) for s, t, kind in load_gold_relationships() if kind == "VARIANT_OF"}
    for gold_id in set(mapping.values()):
        for d in as_list(unwrap(load_gold_metadata(gold_id).get("common", {}).get("duplicate_of"))):
            dup_pairs.add(frozenset((gold_id, d)))

    rows, points = [], []
    recalls, ndcgs, leaks_total, nm_correct, variety, dups_total = [], [], 0, 0, [], 0
    for q in queries:
        out = search.search(q["query"], q["user_id"])
        ids = [mapping.get(r["source_location"]) for r in out["results"]]
        linked = [mapping.get(l["source_location"]) for r in out["results"] for l in r["related"]]
        grades = relevant_grades(q)
        forbidden = set(as_list(q.get("must_not_return")))
        gold_nm = bool(q.get("no_match"))

        # Recall@5 and nDCG@5 only make sense when the query has relevant assets.
        recall = len(set(ids[:K]) & set(grades)) / len(grades) if grades else None
        score = ndcg(ids, grades) if grades else None
        leaks = len((set(ids) | set(linked)) & forbidden)  # in results OR linked assets
        dups = sum(1 for i, a in enumerate(ids) for b in ids[i + 1:] if frozenset((a, b)) in dup_pairs)

        recalls.append(recall)
        ndcgs.append(score)
        leaks_total += leaks
        nm_correct += out["no_match"] == gold_nm
        variety.append(len({r["type"] for r in out["results"]}))
        dups_total += dups
        points.append((out["best_similarity"], gold_nm))
        short = q["query"][:60] + ("..." if len(q["query"]) > 60 else "")
        rows.append([q["query_id"], short, q["user_id"], pct(recall), "-" if score is None else f"{score:.2f}",
                     leaks, dups, f"{out['no_match']}/{gold_nm}", out["best_similarity"]])
        print(f"  {q['query_id']}: recall {pct(recall)}, leaks {leaks}, best sim {out['best_similarity']}")

    n = len(queries)
    threshold, threshold_acc = best_threshold(points)
    summary = {"recall": mean(recalls), "ndcg": mean(ndcgs), "leaks": leaks_total,
               "no_match_acc": nm_correct / n, "variety": mean(variety), "dups": dups_total,
               "threshold": threshold, "threshold_acc": threshold_acc, "queries": n}

    # Threshold table: best similarity next to gold no_match, lowest first.
    t_rows = [[sim, gold] for sim, gold in sorted(points)]
    text = "\n\n".join([
        "## Part 2 - Retrieval",
        md_table(["Metric", "Value"], [
            ["Queries", n],
            ["Recall@5 (queries with relevant assets)", pct(summary["recall"])],
            ["nDCG@5 (graded, gain 2^g-1)", "-" if summary["ndcg"] is None else f"{summary['ndcg']:.3f}"],
            ["Permission leaks (results + linked), target 0", leaks_total],
            ["No-match accuracy", pct(summary["no_match_acc"])],
            ["Avg distinct asset types in top 5", f"{summary['variety']:.2f}"],
            ["Near-duplicate pairs in top 5 (gold VARIANT_OF / duplicate_of)", dups_total]]),
        "### Per query",
        md_table(["ID", "Query", "User", "Recall@5", "nDCG@5", "Leaks", "Dup pairs", "No-match ours/gold", "Best sim"], rows),
        "### No-match threshold check",
        f"Current NO_MATCH_THRESHOLD = {search.NO_MATCH_THRESHOLD}. "
        f"Suggested: **{threshold}** (separates {pct(threshold_acc)} of queries correctly). Not changed automatically.",
        md_table(["Best similarity", "Gold no_match"], t_rows)])
    return text, summary


# ---- Part 3: lineage ------------------------------------------------------------------

def prf(ours, gold):
    """Precision and recall of two sets. Input: sets. Output: (precision, recall, hits)."""
    hits = len(ours & gold)
    return (hits / len(ours) if ours else None, hits / len(gold) if gold else None, hits)


def part3(mapping):
    """Compare our relationships with gold relationships.

    SAME_ENGAGEMENT is left out: gold has no such edge type (shared ER
    numbers are implied, not listed), so counting it would only lower precision.
    Input: our_location -> gold_id. Output: (markdown text, summary dict).
    """
    with store.connect() as conn:
        rows = conn.execute("SELECT source, target, type FROM relationships WHERE type != 'SAME_ENGAGEMENT'").fetchall()
    ours = [(mapping.get(r["source"]), mapping.get(r["target"]), r["type"]) for r in rows]
    ours = [e for e in ours if e[0] and e[1]]
    gold = load_gold_relationships()

    # (a) ignore type and direction: just "these two are linked".
    a_p, a_r, a_hits = prf({frozenset(e[:2]) for e in ours}, {frozenset(e[:2]) for e in gold})
    # (b) with type (direction still ignored).
    b_p, b_r, b_hits = prf({(frozenset(e[:2]), e[2]) for e in ours}, {(frozenset(e[:2]), e[2]) for e in gold})

    # Per-type counts, to see which kinds of links we miss.
    types = sorted({e[2] for e in ours} | {e[2] for e in gold})
    ours_typed = {(frozenset(e[:2]), e[2]) for e in ours}
    gold_typed = {(frozenset(e[:2]), e[2]) for e in gold}
    type_rows = [[t, sum(1 for e in ours_typed if e[1] == t), sum(1 for e in gold_typed if e[1] == t),
                  sum(1 for e in ours_typed & gold_typed if e[1] == t)] for t in types]

    text = "\n\n".join([
        "## Part 3 - Lineage",
        "Our SAME_ENGAGEMENT links are excluded (gold has no such type).",
        md_table(["Comparison", "Precision", "Recall", "Matched"], [
            ["(a) ignoring type and direction", pct(a_p), pct(a_r), a_hits],
            ["(b) with type", pct(b_p), pct(b_r), b_hits]]),
        "### By type",
        md_table(["Type", "Ours", "Gold", "Matched"], type_rows)])
    return text, {"a": (a_p, a_r), "b": (b_p, b_r)}


# ---- Main ---------------------------------------------------------------------------------

if __name__ == "__main__":
    load_dotenv()  # keys from .env (never printed)
    start = store.now()  # to sum the cost of this run from the logs

    mapping, unmatched = load_manifest()
    print(f"Mapped {len(mapping)} of our assets to gold IDs; unmatched gold IDs: {unmatched or 'none'}")

    text1, s1 = part1(mapping)
    print("Running gold queries ...")
    text2, s2 = part2(mapping)
    text3, s3 = part3(mapping)

    with store.connect() as conn:
        cost = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM logs WHERE time >= ?", (start,)).fetchone()[0]
        # Evaluation queries are not real seller questions: remove the content
        # gaps they created, so the real gap list stays clean.
        conn.execute("DELETE FROM content_gaps WHERE time >= ?", (start,))

    # Write the report.
    header = (f"# Evaluation results\n\nAssets mapped to gold: {len(mapping)} "
              f"(unmatched gold IDs: {', '.join(map(str, unmatched)) or 'none'}). "
              f"Evaluation cost: ${cost:.4f}.")
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        f.write("\n\n".join([header, text1, text2, text3]) + "\n")

    # Short summary on screen.
    print("\n=== SUMMARY ===")
    print(f"Tagging ({s1['assets']} assets):")
    for k, v in s1["accuracy"].items():
        print(f"  {k:<35} {pct(v)}")
    print(f"  share of fields to edit           {pct(s1['edit_share'])}")
    print(f"Retrieval ({s2['queries']} queries): Recall@5 {pct(s2['recall'])}, nDCG@5 "
          f"{'-' if s2['ndcg'] is None else round(s2['ndcg'], 3)}, leaks {s2['leaks']}, "
          f"no-match acc {pct(s2['no_match_acc'])}, variety {s2['variety']:.2f}, dup pairs {s2['dups']}")
    print(f"  suggested NO_MATCH_THRESHOLD {s2['threshold']} (now {search.NO_MATCH_THRESHOLD}), "
          f"separates {pct(s2['threshold_acc'])}")
    print(f"Lineage: (a) P {pct(s3['a'][0])} R {pct(s3['a'][1])} | (b) typed P {pct(s3['b'][0])} R {pct(s3['b'][1])}")
    print(f"Eval cost: ${cost:.4f}   Report: eval_results.md")
