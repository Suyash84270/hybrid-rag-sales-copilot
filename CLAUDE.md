# Rules for this project (follow strictly)

## Code style
- Write the SIMPLEST code possible. Plain functions, no classes, no clever tricks.
- Comment EVERY line or small block: WHAT it does and WHY, in simple English.
- Every function has a docstring: what it does, inputs, output.
- Each file starts with a comment block explaining its purpose.
- Python only. Streamlit for any UI. No React, no JavaScript.

## Structure
- NO code folders. All files flat in the project root.
- Code files allowed: extract.py, tagger.py, store.py, search.py, app.py, evaluate.py
- Config files allowed: requirements.txt, .env, .gitignore, README.md, CLAUDE.md
- Output files allowed: eval_results.md (written by evaluate.py), REPORT.md
- Data files allowed: sample_queries.txt
- Do not create any other file without asking me first.

## Project facts
- Data is in SIA_Starter_Pack/. The source files are in SIA_Starter_Pack/corpus/.
- NEVER read SIA_Starter_Pack/gold/ except inside evaluate.py (it is the answer key).
- API keys live in .env (ANTHROPIC_API_KEY, OPENAI_API_KEY). Never print or commit them.

## Working style
- Build ONE small piece at a time, then stop and explain it to me simply.
- If something is a simplification or an assumption, say so in a comment.
