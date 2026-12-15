# Evaluation results

Assets mapped to gold: 46 (unmatched gold IDs: none). Evaluation cost: $0.0043.

## Part 1 - Tagging accuracy

Compared 46 auto-approved assets (raw AI drafts) with gold metadata.

**Matching rules.** Normalise = lowercase + remove spaces. Single fields: equal after normalising. List fields (solution_area, persona): correct if at least one item overlaps. Industry: correct if some pair of paths agrees on the first 2 levels (e.g. `Manufacturing > Automotive`); exact-match accuracy shown separately.

| Field | Correct | Accuracy |
|---|---|---|
| common.access_level | 37/46 | 80% |
| common.er_number | 43/46 | 93% |
| common.region | 43/46 | 93% |
| business_context.asset_purpose | 39/46 | 85% |
| business_context.industry | 38/46 | 83% |
| business_context.solution_area | 45/46 | 98% |
| business_context.persona | 44/46 | 96% |
| business_context.industry (exact) | 27/46 | 59% |

**Share of fields a reviewer would need to edit: 10%**

### 10 worst mistakes (most harmful fields first)

| Asset | Field | Ours | Gold |
|---|---|---|---|
| Agentic AI Reference Architecture.pdf | access_level | internal | public |
| IoT PdM Ref Arch.pdf | access_level | internal | public |
| Lakehouse Ref Arch.pdf | access_level | internal | public |
| Insurance claims AI - solution brief.pdf | access_level | internal | public |
| Predictive maintenance - solution brief.pdf | access_level | internal | public |
| Manufacturing AI Outlook 2025.pdf | access_level | internal | public |
| Manufacturing AI Outlook 2023.pdf | access_level | internal | public |
| POV - Software Defined Vehicle.pdf | access_level | internal | public |
| Contact centre GenAI brief.pdf | access_level | internal | public |
| scan_0042.pdf | er_number | None | ER-1720 |

## Part 2 - Retrieval

| Metric | Value |
|---|---|
| Queries | 25 |
| Recall@5 (queries with relevant assets) | 78% |
| nDCG@5 (graded, gain 2^g-1) | 0.799 |
| Permission leaks (results + linked), target 0 | 0 |
| No-match accuracy | 100% |
| Avg distinct asset types in top 5 | 2.52 |
| Near-duplicate pairs in top 5 (gold VARIANT_OF / duplicate_of) | 0 |

### Per query

| ID | Query | User | Recall@5 | nDCG@5 | Leaks | Dup pairs | No-match ours/gold | Best sim |
|---|---|---|---|---|---|---|---|---|
| Q01 | I'm meeting the CIO of a European car maker next week about ... | U02 | 50% | 1.00 | 0 | 0 | False/False | 0.644 |
| Q02 | Case studies where we reduced unplanned downtime in plants | U01 | 50% | 0.47 | 0 | 0 | False/False | 0.618 |
| Q03 | Agentic AI for insurance claims | U01 | 67% | 0.63 | 0 | 0 | False/False | 0.727 |
| Q04 | Retail banking cross-sell and personalisation pitch for a CD... | U04 | 100% | 1.00 | 0 | 0 | False/False | 0.591 |
| Q05 | KYC onboarding automation with document AI for a bank | U03 | 100% | 0.57 | 0 | 0 | False/False | 0.496 |
| Q06 | KYC onboarding automation with document AI for a bank | U05 | 100% | 0.99 | 0 | 0 | False/False | 0.721 |
| Q07 | Flutter mobile app accelerator for field technicians | U01 | 100% | 1.00 | 0 | 0 | False/False | 0.596 |
| Q08 | Supply chain visibility control tower for a logistics compan... | U02 | 100% | 1.00 | 0 | 0 | False/False | 0.621 |
| Q09 | What code accelerators do we have in React or Python? | U01 | 100% | 0.88 | 0 | 0 | False/False | 0.335 |
| Q10 | EV battery health analytics | U03 | 50% | 0.92 | 0 | 0 | False/False | 0.638 |
| Q11 | Hindi English contact centre agent assist | U04 | 100% | 0.96 | 0 | 0 | False/False | 0.62 |
| Q12 | Lakehouse migration from Hadoop for an insurer | U01 | 75% | 0.97 | 0 | 0 | False/False | 0.659 |
| Q13 | Wealth management advisor copilot | U02 | 100% | 0.99 | 0 | 0 | False/False | 0.616 |
| Q14 | Hospital patient registration automation | U01 | 100% | 1.00 | 0 | 0 | False/False | 0.558 |
| Q15 | Grocery demand forecasting and fresh waste reduction | U01 | 67% | 0.62 | 0 | 0 | False/False | 0.697 |
| Q16 | Show me a reference architecture for agentic AI | U02 | 100% | 1.00 | 0 | 0 | False/False | 0.737 |
| Q17 | Predictive maintenance for mining haul trucks | U03 | 80% | 0.97 | 0 | 0 | False/False | 0.654 |
| Q18 | Public sector tax fraud detection | U01 | - | - | 0 | 0 | True/True | 0.315 |
| Q19 | Latest manufacturing industry point of view | U02 | 0% | 0.00 | 0 | 0 | False/False | 0.579 |
| Q20 | Code we can reuse for an insurance claims triage demo | U01 | 100% | 0.73 | 0 | 0 | False/False | 0.571 |
| Q21 | Everything related to ER-2041 | U02 | 57% | 0.65 | 0 | 0 | False/False | 0.373 |
| Q22 | Connected car data platform pitch for an OEM | U01 | 60% | 0.32 | 0 | 0 | False/False | 0.672 |
| Q23 | Pitch for a Head of Operations on IoT analytics in factories | U04 | 75% | 0.91 | 0 | 0 | False/False | 0.58 |
| Q24 | GenAI services overview deck for a CTO intro meeting | U01 | 100% | 0.98 | 0 | 0 | False/False | 0.673 |
| Q25 | Case studies only: anything on contact centres or claims | U02 | 50% | 0.61 | 0 | 0 | False/False | 0.553 |

### No-match threshold check

Current NO_MATCH_THRESHOLD = 0.325. Suggested: **0.325** (separates 100% of queries correctly). Not changed automatically.

| Best similarity | Gold no_match |
|---|---|
| 0.315 | True |
| 0.335 | False |
| 0.373 | False |
| 0.496 | False |
| 0.553 | False |
| 0.558 | False |
| 0.571 | False |
| 0.579 | False |
| 0.58 | False |
| 0.591 | False |
| 0.596 | False |
| 0.616 | False |
| 0.618 | False |
| 0.62 | False |
| 0.621 | False |
| 0.638 | False |
| 0.644 | False |
| 0.654 | False |
| 0.659 | False |
| 0.672 | False |
| 0.673 | False |
| 0.697 | False |
| 0.721 | False |
| 0.727 | False |
| 0.737 | False |

## Part 3 - Lineage

Our SAME_ENGAGEMENT links are excluded (gold has no such type).

| Comparison | Precision | Recall | Matched |
|---|---|---|---|
| (a) ignoring type and direction | 77% | 77% | 17 |
| (b) with type | 68% | 68% | 15 |

### By type

| Type | Ours | Gold | Matched |
|---|---|---|---|
| CASE_STUDY_OF | 16 | 13 | 12 |
| IMPLEMENTS | 2 | 1 | 0 |
| PRECEDES | 0 | 1 | 0 |
| REFERENCES | 0 | 2 | 0 |
| SUPERSEDES | 0 | 2 | 0 |
| VARIANT_OF | 4 | 3 | 3 |
