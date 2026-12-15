# Sales Intelligence Agents (SIA)

Two small AI helpers for a sales team's content library.
The **Ingestion Copilot** reads decks, PDFs and code repos, drafts their metadata with an AI, and lets a
human review and approve it. The **Discovery Agent** answers a seller's question with the best assets
the seller is allowed to see, and says honestly when nothing matches.

## Setup

1. Python 3.14 (any recent Python 3 should work).
2. Install the libraries:
   ```
   pip install -r requirements.txt
   ```
3. Put your API keys in `.env` (this file is never committed):
   ```
   OPENAI_API_KEY=sk-...
   ANTHROPIC_API_KEY=        # only needed if PROVIDER = "anthropic" in tagger.py
   ```
4. Unzip SIA_Starter_Pack.zip into the project root before running.
   The data must end up in `SIA_Starter_Pack/` (source files in `SIA_Starter_Pack/corpus/`).
   It is not in git.

## Commands

| What | Command |
|---|---|
| Ingest the corpus, drafts only (wait for review) | `python store.py ingest` |
| Ingest and auto-approve (holds back the 2 demo assets) | `python store.py ingest --auto` |
| Ingest everything, incl. the 2 demo assets (needed for evaluation) | `python store.py ingest --auto --include-held` |
| Ingest another folder (it must contain `drives/` and/or `repos/`) | `python store.py ingest --auto --folder <path>` |
| Counts of assets and links, total AI cost | `python store.py stats` |
| Run the web app | `python -m streamlit run app.py` |
| Run one query as a user | `python search.py "predictive maintenance for car makers" --user U02` |
| Run a list of queries | `python search.py --file sample_queries.txt --user U02` |
| Evaluate against the gold answer key (writes `eval_results.md`) | `python evaluate.py` |
| Remove the 2 demo assets again (only for recording the demo) | `python store.py reset-demo` |

Ingestion is incremental: an asset whose file fingerprint has not changed is skipped, so re-running
costs nothing.

## Architecture

```mermaid
flowchart LR
    subgraph WRITE["WRITE PATH - Ingestion Copilot"]
        direction TB
        A[Crawl corpus folder] --> B[extract.py<br/>short text per asset]
        B --> C[tagger.py<br/>rules + LLM tagger]
        C --> D[DRAFT record<br/>with confidence per field]
        D --> E[Review form<br/>app.py]
        E --> F[Committer<br/>store.approve_asset]
    end

    subgraph DB["SQLite - sia.db"]
        direction TB
        G[(assets<br/>+ embeddings)]
        H[(relationships)]
        L[(logs + edits)]
        CG[(content_gaps)]
    end

    subgraph READ["READ PATH - Discovery Agent"]
        direction TB
        Q[Seller query] --> R[Decompose<br/>intent + filters]
        R --> P[Permission filter<br/>applied first]
        P --> S[Hybrid retrieval<br/>embeddings + metadata + links]
        S --> T[Rerank for variety]
        T --> U[Asset cards]
        T --> V[No match<br/>partial matches]
    end

    D -- save draft --> G
    F -- approve + embed --> G
    F -- infer links --> H
    C -. AI call log .-> L
    E -. human edits .-> L
    G -- read --> P
    H -- read --> S
    R -. AI call log .-> L
    V -- log question --> CG
```

## Files

| File | What it does |
|---|---|
| `extract.py` | Turns each deck, PDF and repo into short plain text plus simple facts (slide count, page count, languages). |
| `tagger.py` | Drafts the 3-block metadata: rule-based fields (region, ER number, access) plus AI fields, each with a confidence. |
| `store.py` | SQLite database, embeddings, the committer (approve), relationship rules and incremental ingestion. |
| `search.py` | The Discovery Agent: decompose, permission filter, hybrid retrieval, rerank, no-match check. |
| `app.py` | Streamlit UI: Ingest & Review, Discover, Logs. |
| `evaluate.py` | Scores tagging, retrieval and lineage against `SIA_Starter_Pack/gold/` (the only file that reads it). |
| `sample_queries.txt` | Five example questions for `search.py --file`. |
| `eval_results.md` | The full evaluation report written by `evaluate.py`. |

## Headline results

From the final `python evaluate.py` run (46 assets, 25 gold queries, temperature 0, fresh rebuild).
Full tables in `eval_results.md`.

| Area | Metric | Result |
|---|---|---|
| Tagging | access_level / er_number / region | 80% / 93% / 93% |
| Tagging | asset_purpose / industry (first 2 levels) / industry exact | 85% / 83% / 59% |
| Tagging | solution_area / persona (at least one overlap) | 98% / 96% |
| Tagging | Share of fields a reviewer would need to edit | 10% |
| Retrieval | Recall@5 / nDCG@5 | 78% / 0.799 |
| Retrieval | Permission leaks (results + linked assets) | 0 |
| Retrieval | No-match accuracy | 100% |
| Retrieval | Avg distinct asset types in top 5 / near-duplicate pairs | 2.52 / 0 |
| Lineage | Precision / recall, ignoring type | 77% / 77% |
| Lineage | Precision / recall, with type | 68% / 68% |
| Cost | One evaluation run (25 queries) | $0.0043 |

## Known limitations

- **No OCR.** Scanned PDFs are only flagged `is_scanned`; their content (and ER number) stays unknown.
- **No dates.** We store no reliable dates, so questions like "latest point of view" fail.
- **Missing link types.** We create CASE_STUDY_OF, IMPLEMENTS, VARIANT_OF and SAME_ENGAGEMENT, but never
  SUPERSEDES, PRECEDES or REFERENCES.
- **Self-reported confidence.** The AI rates its own confidence; we adjust it with simple rules
  (caps, empty lists, unverified numbers, off-taxonomy values), which is not true calibration.
- **Fragile no-match threshold.** `NO_MATCH_THRESHOLD = 0.325` was chosen on only one true no-match query,
  and the AI's query rewrite varies between runs, so a query can flip between "match" and "no match".
- **Access is never auto-"public".** Content is tagged `internal` unless its path says it is restricted.
  This is a safe default: a reviewer can mark content public, while a wrong "public" could leak.
- **Assumed taxonomy.** The industry, persona and solution-area lists in `tagger.py` are our assumption of
  the company's vocabulary.
