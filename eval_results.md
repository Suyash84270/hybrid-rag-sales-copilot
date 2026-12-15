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
| business_context.asset_purpose | 38/46 | 83% |
| business_context.industry | 37/46 | 80% |
| business_context.solution_area | 45/46 | 98% |
| business_context.persona | 44/46 | 96% |
| business_context.industry (exact) | 24/46 | 52% |

**Share of fields a reviewer would need to edit: 11%**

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
| Recall@5 (queries with relevant assets) | 80% |
| nDCG@5 (graded, gain 2^g-1) | 0.777 |
| Permission leaks (results + linked), target 0 | 0 |
| No-match accuracy | 96% |
| Avg distinct asset types in top 5 | 2.68 |
| Near-duplicate pairs in top 5 (gold VARIANT_OF / duplicate_of) | 0 |

### Per query

| ID | Query | User | Recall@5 | nDCG@5 | Leaks | Dup pairs | No-match ours/gold | Best sim |
|---|---|---|---|---|---|---|---|---|
| Q01 | I'm meeting the CIO of a European car maker next week about ... | U02 | 50% | 1.00 | 0 | 0 | False/False | 0.626 |
| Q02 | Case studies where we reduced unplanned downtime in plants | U01 | 50% | 0.43 | 0 | 0 | False/False | 0.548 |
| Q03 | Agentic AI for insurance claims | U01 | 67% | 0.47 | 0 | 0 | False/False | 0.727 |
| Q04 | Retail banking cross-sell and personalisation pitch for a CD... | U04 | 100% | 1.00 | 0 | 0 | False/False | 0.581 |
| Q05 | KYC onboarding automation with document AI for a bank | U03 | 100% | 0.65 | 0 | 0 | False/False | 0.472 |
| Q06 | KYC onboarding automation with document AI for a bank | U05 | 100% | 0.99 | 0 | 0 | False/False | 0.685 |
| Q07 | Flutter mobile app accelerator for field technicians | U01 | 100% | 0.83 | 0 | 0 | False/False | 0.614 |
| Q08 | Supply chain visibility control tower for a logistics compan... | U02 | 100% | 1.00 | 0 | 0 | False/False | 0.548 |
| Q09 | What code accelerators do we have in React or Python? | U01 | 100% | 0.88 | 0 | 0 | False/False | 0.334 |
| Q10 | EV battery health analytics | U03 | 50% | 0.92 | 0 | 0 | False/False | 0.637 |
| Q11 | Hindi English contact centre agent assist | U04 | 100% | 0.96 | 0 | 0 | False/False | 0.554 |
| Q12 | Lakehouse migration from Hadoop for an insurer | U01 | 100% | 1.00 | 0 | 0 | False/False | 0.508 |
| Q13 | Wealth management advisor copilot | U02 | 100% | 0.99 | 0 | 0 | False/False | 0.613 |
| Q14 | Hospital patient registration automation | U01 | 100% | 1.00 | 0 | 0 | False/False | 0.536 |
| Q15 | Grocery demand forecasting and fresh waste reduction | U01 | 33% | 0.59 | 0 | 0 | False/False | 0.665 |
| Q16 | Show me a reference architecture for agentic AI | U02 | 100% | 1.00 | 0 | 0 | False/False | 0.702 |
| Q17 | Predictive maintenance for mining haul trucks | U03 | 80% | 0.96 | 0 | 0 | False/False | 0.632 |
| Q18 | Public sector tax fraud detection | U01 | - | - | 0 | 0 | True/True | 0.311 |
| Q19 | Latest manufacturing industry point of view | U02 | 50% | 0.06 | 0 | 0 | True/False | 0.214 |
| Q20 | Code we can reuse for an insurance claims triage demo | U01 | 100% | 0.73 | 0 | 0 | False/False | 0.569 |
| Q21 | Everything related to ER-2041 | U02 | 57% | 0.65 | 0 | 0 | False/False | 0.375 |
| Q22 | Connected car data platform pitch for an OEM | U01 | 60% | 0.32 | 0 | 0 | False/False | 0.64 |
| Q23 | Pitch for a Head of Operations on IoT analytics in factories | U04 | 75% | 0.91 | 0 | 0 | False/False | 0.56 |
| Q24 | GenAI services overview deck for a CTO intro meeting | U01 | 100% | 1.00 | 0 | 0 | False/False | 0.716 |
| Q25 | Case studies only: anything on contact centres or claims | U02 | 50% | 0.31 | 0 | 0 | False/False | 0.534 |

### No-match threshold check

Current NO_MATCH_THRESHOLD = 0.325. Suggested: **0.204** (separates 96% of queries correctly). Not changed automatically.

| Best similarity | Gold no_match |
|---|---|
| 0.214 | False |
| 0.311 | True |
| 0.334 | False |
| 0.375 | False |
| 0.472 | False |
| 0.508 | False |
| 0.534 | False |
| 0.536 | False |
| 0.548 | False |
| 0.548 | False |
| 0.554 | False |
| 0.56 | False |
| 0.569 | False |
| 0.581 | False |
| 0.613 | False |
| 0.614 | False |
| 0.626 | False |
| 0.632 | False |
| 0.637 | False |
| 0.64 | False |
| 0.665 | False |
| 0.685 | False |
| 0.702 | False |
| 0.716 | False |
| 0.727 | False |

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
