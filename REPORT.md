# Sales Intelligence Agents: Report

## 1. Executive Summary

Sales teams cannot find or trust their own content. Decks, case studies and code are spread over four regional
drives and GitHub, with messy names and inconsistent tags, so reps rebuild material or use outdated copies.
We built two agents on one shared store. The **Ingestion Copilot** drafts metadata for every asset with rules plus
an LLM, and a human approves it. The **Discovery Agent** answers a seller's question with permission-checked asset cards.
On the 46-asset gold set, a reviewer would need to edit **10%** of fields (down from 36% in our first version).
Search reaches **nDCG@5 0.80** and **Recall@5 78%**, with **0 permission leaks** in 25 queries.
The biggest limitation is time awareness: we store no reliable dates, so questions like "latest" fail.

## 2. Problem Framing Note and POC Diagnosis

**ASSUMPTION (stated up front):** no POC code was shared. We assume a typical first POC: either filename/folder search
plus manual tagging, or a plain RAG ("chunk everything into a vector database and let an LLM answer").

| Symptom | Root cause |
|---|---|
| Poor, inconsistent tags | Tagging is manual, unrewarded work with no controlled vocabulary |
| Search misses context | The index is built on file names and folders, not on file content |
| Nobody sees related assets | No relationship data model; the ER number is never used as a join key |
| Reps use outdated copies | No lifecycle data (variants, versions) |
| Plain RAG is not trusted | No metadata filters, no permissions, duplicates flood results, no human review |

**Metrics**

| Role | Metric | Target | Result |
|---|---|---|---|
| Ingestion primary | Share of fields a reviewer must edit | <= 15% | **10%** |
| Discovery primary | nDCG@5 (graded relevance) | >= 0.75 | **0.799** |
| Guardrail (hard rule) | Permission leaks in results or linked assets | 0 | **0** |

**Riskiest assumption:** AI drafts are good enough that review means "check and approve", not "rewrite".
We tested it by measuring fields-to-edit against gold: **36% -> 11% -> 10%** after adding a controlled vocabulary
and fixing two rules.

**Not building, and why**

| Not built | Why |
|---|---|
| OCR | One scanned PDF in the corpus; we flag it instead (`is_scanned`) |
| Real Drive / GitHub connectors | A mock crawl of `corpus/` behaves the same for a POC |
| SSO | Users and groups come from `users.csv`; the permission logic is the same |
| Google Slides API | Decks are read as .pptx files |
| Generated LLM answers | We return asset cards, not prose, to avoid hallucination |
| SUPERSEDES / PRECEDES inference | Needs reliable dates and version data we do not have |
| Fine-tuning | Prompt + taxonomy + rules already reach the targets |

## 3. Solution Architecture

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

| Path | What happens | Writes | Reads |
|---|---|---|---|
| **Write (ingestion)** | Crawl -> extract short text -> rules + LLM draft -> human review -> committer approves, embeds and links | assets, relationships, logs, edits | assets (to skip unchanged files) |
| **Read (discovery)** | Decompose question -> permission filter -> hybrid retrieval -> rerank -> cards or honest "no match" | logs, content_gaps | assets, relationships |

Only **APPROVED** assets are searchable, so nothing reaches a seller without passing the human gate. Both paths log
every AI call (time, tokens, cost) to the same `logs` table.

## 4. Agent Design and Prompt Engineering

**Rules vs LLM split.** Rules do what is cheap and certain; the LLM does what needs reading.

| Field | Source | Confidence |
|---|---|---|
| region | Folder after `drives/`; "Global CoE" -> Global; repos copy their master deck's region | 0.95 (repos 0.5 -> 0.8) |
| er_number | Regex `ER-\d{4}` on path, then text | 0.95 |
| access_level, allowed_groups | "Restricted"/"Confidential" in path -> `client_confidential`, group `deal-team-ER-XXXX` | 0.95 |
| slide/page count, is_scanned, languages | Read directly by `extract.py` | 0.95 |
| title, industry, solution_area, persona, purpose, customer, problem, outcomes, technology | LLM (gpt-4.1-mini, JSON mode, temperature 0) | AI, then adjusted |

**Tagging prompt.** One prompt per asset with file name, folder path and up to 6,000 characters of text. It asks for
JSON only, every field as `{"value", "confidence"}`, and gives the **taxonomy**: 12 industries (level 1 > level 2,
one extra level allowed), 12 personas, 20 solution areas. It says "use only what is in the content; do not invent".

**Confidence heuristics** (simple rules, not true calibration):

| Rule | Why |
|---|---|
| Cap every AI confidence at 0.9 | AI fields are never as sure as rule fields |
| Text < 300 chars or scanned PDF: x 0.5 | The AI had almost nothing to read |
| Empty list: 0.3 | "Found nothing" is weak evidence |
| A number in an outcome not found in the text: 0.4, listed as "unverified" | Possible hallucination |
| Value outside the taxonomy: 0.4 | Reviewer should check it |

**Query decomposition.** One LLM call turns the question into an `intent` plus filters (industry, persona, region,
asset_type, solution_area), with mappings such as "European" -> EMEA and "car maker" -> Manufacturing > Automotive.

**Hybrid scoring** (in `search.py`):

| Part | Weight |
|---|---|
| Cosine similarity: max of (intent, original question), so a bad rewrite cannot hide a match | base |
| Industry prefix match / solution area / persona / region / asset type | +0.10 / +0.08 / +0.05 / +0.05 / +0.05 |
| Linked to one of the top 5 vector hits | +0.05 |
| Exact ER number typed in the question | +0.50 |

Filters are **soft** (a bonus, never an exclusion), because one wrong AI tag would otherwise hide a good asset.
The **permission filter runs before any scoring**, so a forbidden asset can never appear, not even as a linked asset.

**Rerank** (greedy, top 5): drop near-duplicates (VARIANT_OF link, siblings of one parent, same ER + same type unless
the question names that ER, or cosine > 0.93); penalise an asset type or purpose already picked (-0.05 each).

**No-match rule.** If the best raw similarity is below 0.325, every result is labelled "Partial match" and the
question is saved in `content_gaps` for the content team.

## 5. Data Model

| Table | Key columns | Purpose |
|---|---|---|
| assets | source_location (key), asset_type, er_number, status, metadata (JSON), compact_text, embedding (JSON), file_hash, created_at, approved_at | One row per asset |
| relationships | source, target, type, origin (rule / human) | Lineage graph |
| logs | time, step, provider, model, latency, input/output tokens, cost_usd, details | Observability and cost |
| edits | time, source_location, field, old_value, new_value, user | What reviewers changed |
| content_gaps | time, user_id, query | Questions with no good answer |

**Metadata** follows the brief's three blocks: `common` (identity, region, ER, access), `business_context`
(industry, solution, persona, purpose, customer, problem, outcomes, technology) and `asset_specific`
(slide/page count, scanned, languages, APIs, databases, deployable).

**Schema extensions we added**

| Extension | Why |
|---|---|
| `confidence` on every field | The review form colours fields so reviewers check the weak ones first |
| `status` DRAFT / APPROVED | Human-in-the-loop gate; only APPROVED is searchable |
| `file_hash` | Incremental ingest: unchanged files are never re-tagged (no cost) |
| `unverified` outcomes | Flags metrics whose numbers are not in the source text |
| `origin` on relationships | Separates rule-inferred links from human ones, so rules can be re-run safely |

## 6. Evaluation Results and Error Analysis

**Matching rules.** Normalise = lowercase + remove spaces. Single fields: equal after normalising. List fields
(solution_area, persona): correct if at least one item overlaps. Industry: correct if the paths agree on the first
2 levels; exact match reported separately. Retrieval uses gold graded relevance (gain 2^grade - 1).

**Before vs after** (first version vs final version)

| Metric | Before | After |
|---|---|---|
| access_level / er_number / region | 80% / 93% / 70% | 80% / 93% / **93%** |
| asset_purpose | 85% | 85% |
| industry (2 levels) / exact | 22% / - | **83% / 59%** |
| solution_area / persona | 48% / 52% | **98% / 96%** |
| **Share of fields to edit** | 36% | **10%** |
| Recall@5 / nDCG@5 | 76% / 0.786 | 78% / **0.799** |
| Permission leaks | 0 | 0 |
| No-match accuracy | 96% | 100% |
| Avg distinct types in top 5 / duplicate pairs | 2.60 / 0 | 2.52 / 0 |
| Lineage, ignoring type: precision / recall | 62% / 68% | **77% / 77%** |
| Lineage, with type: precision / recall | 54% / 59% | **68% / 68%** |

Changes in between: controlled taxonomy in the prompt, "Global CoE" region rule, repo region from its master deck,
IMPLEMENTS only to the master deck, exact ER lookup, temperature 0, and embedding the original question too.

> The taxonomy's top levels were aligned with the starter pack's format after error analysis showed the
> vocabulary mismatch; held-out assets will test whether it generalises.

**Stability.** Two full rebuilds at temperature 0 gave the same tagging accuracy (within one asset on industry),
the same Recall@5 on every query, and nDCG@5 of 0.802 vs 0.799. One query is not stable: Q18 sits on the
no-match threshold (best similarity 0.330 vs 0.315), so it flips between "match" and "no match".

**Lineage by type** (final)

| Type | Ours | Gold | Matched |
|---|---|---|---|
| CASE_STUDY_OF | 16 | 13 | 12 |
| VARIANT_OF | 4 | 3 | 3 |
| IMPLEMENTS | 2 | 1 | 0 |
| REFERENCES / SUPERSEDES / PRECEDES | 0 | 2 / 2 / 1 | 0 |

**Five remaining errors and their causes**

| # | Error | Cause |
|---|---|---|
| 1 | Q19 "Latest manufacturing point of view": 0% recall | We store no reliable dates, so "latest" has no meaning to the search |
| 2 | IMPLEMENTS 0 of 1 matched | Our 2 code links are probably what gold calls REFERENCES (deck -> code); gold's IMPLEMENTS likely involves `fs-mobile-app`, which has no ER number to join on (our guess) |
| 3 | 9 public documents tagged `internal` | Deliberate safe default: the rule never says "public"; a reviewer can upgrade |
| 4 | `scan_0042.pdf` has no ER number | No OCR, so the scanned PDF has no text |
| 5 | Q21 "Everything related to ER-2041": 57% recall | Regional copies of the same deck are still collapsed as near-duplicates |

## 7. Scale and Cost

Real numbers from the logs of a full rebuild (gpt-4.1-mini at $0.40 / $1.60 per million tokens,
text-embedding-3-small at $0.02 per million; prices assumed from the price pages).

| Item | Tokens (avg) | Cost | Latency |
|---|---|---|---|
| Tag one asset | 932 in / 262 out | $0.00079 | 4.5 s |
| Embed one asset | 520 | $0.00001 | 0.8 s |
| **Per asset total** | | **~$0.0008** | **~5.3 s** |
| **Per query** (decompose + 2 embeddings + scoring) | 262 in / 41 out | **~$0.00017** | **~3.5 s** |

**Projection for 10,000 assets:** about **$8** for the first full ingest; about 15 hours sequentially, or about
1.5 hours with 10 parallel workers (rate limits permitting). Re-runs cost only for new or changed files.
1,000 queries a day cost about $0.17.

**Crawler design under rate limits**

| Technique | Purpose |
|---|---|
| Job queue (one job per asset) | Workers pull at a controlled rate; failures retry without stopping the crawl |
| Change detection by file hash | Only new or changed files are tagged (already built: `file_hash`) |
| Exponential backoff on 429/5xx | Respect API and Drive/GitHub rate limits |
| Batched embeddings | Up to hundreds of texts per call, far fewer requests |
| Incremental ingest | Already built: `python store.py ingest --folder <path>` |

**Production upgrade:** Postgres + pgvector (SQLite loads every embedding per query, fine for 46 assets, too slow
for 10,000); a real job queue; permissions from SSO groups instead of `users.csv`; real Drive and GitHub connectors.

## 8. Assumptions, Constraints and Known Limitations

| Type | Item |
|---|---|
| Assumption | No POC code was shared; we diagnosed a typical first POC |
| Assumption | The taxonomy in `tagger.py` is our guess of the company's vocabulary |
| Assumption | Confidential deals are visible to group `deal-team-ER-XXXX` (from `users.csv`) |
| Assumption | EMEA holds master decks; other regions copy them (used to orient VARIANT_OF) |
| Assumption | Cost figures use list prices we could not re-check |
| Constraint | Python + Streamlit only; flat files; SQLite |
| Limitation | No OCR: scanned PDFs are flagged, not read |
| Limitation | No dates, so "latest" fails and SUPERSEDES / PRECEDES are never inferred |
| Limitation | No REFERENCES links |
| Limitation | Confidence is self-reported by the AI and adjusted by simple rules, not calibrated |
| Limitation | No-match threshold (0.325) was chosen on one true no-match query; Q18 flips across runs |
| Limitation | Access is never auto-"public" (safe default; under-shares 9 documents) |
| Limitation | Temperature 0 reduces but does not remove run-to-run variation |
| Limitation | Thresholds (variant 0.93, no-match 0.325) and bonus weights are tuned guesses on 46 assets |
