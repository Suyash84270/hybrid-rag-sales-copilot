# app.py
# -----------------------------------------------------------------------------
# PURPOSE: The Streamlit web app for the Sales Intelligence Agents.
# Three pages, picked in the sidebar:
#   Ingest & Review - the Ingestion Copilot: draft metadata with the AI,
#                     let a human review/edit it, then approve it.
#   Discover        - search the approved assets as a chosen user.
#   Logs            - AI call logs, human edits and total cost.
# Start it with:  python -m streamlit run app.py
# -----------------------------------------------------------------------------

import copy  # deep copy of the metadata before we change it
import os  # file paths
import re  # recognise an ER number like ER-2041
import streamlit as st  # the web UI
from dotenv import load_dotenv  # API keys from .env
import extract  # crawl the corpus
import search  # the Discovery Agent
import store  # database and approval logic
import tagger  # AI drafting

load_dotenv()  # put the keys from .env into the environment (never shown)
store.init_db()  # make sure the tables exist
CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "SIA_Starter_Pack", "corpus")

# Section titles for the three metadata blocks.
SECTIONS = {"common": "Common", "business_context": "Business context",
            "asset_specific": "Asset-specific"}


@st.cache_data
def crawl_corpus():
    """Crawl the corpus once and remember the result (Streamlit cache).

    Input: none. Output: list of asset dicts from extract.crawl.
    """
    # shortcut: the cache never refreshes while the app runs; restart the app
    # (or press "C" > Clear cache) after files in the corpus change.
    return extract.crawl(CORPUS)


def badge(confidence):
    """Coloured confidence label: green >= 0.8, orange 0.5-0.8, red < 0.5.

    Input: confidence (float or None). Output: markdown string.
    """
    c = confidence or 0.0  # missing confidence shows as 0
    colour = "green" if c >= 0.8 else "orange" if c >= 0.5 else "red"
    return f":{colour}[**{c:.2f}**]"  # Streamlit's coloured-text markdown


def draw_field(name, f, key):
    """Draw one editable field with its confidence badge.

    Input: field name, field dict {"value", "confidence"}, unique widget key.
    Output: the (possibly edited) value, converted back to its original type.
    """
    value = f.get("value") if isinstance(f, dict) else f  # tolerate bare values
    left, right = st.columns([5, 1])  # wide input, narrow badge
    with right:
        st.markdown(badge(f.get("confidence") if isinstance(f, dict) else None))
    with left:
        # Yes/no values: a checkbox is clearer than typing "true".
        if isinstance(value, bool):
            return st.checkbox(name, value=value, key=key)
        # Whole numbers (slide count, page count): a number box.
        if isinstance(value, int):
            return int(st.number_input(name, value=value, step=1, key=key))
        # Lists: shown as comma-separated text, split back after editing.
        if isinstance(value, list):
            text = st.text_input(name, value=", ".join(str(v) for v in value), key=key)
            # shortcut: we split on "comma + space" so numbers like "40,000" stay
            # whole; an item that itself contains ", " gets split in two.
            return [part.strip() for part in re.split(r",\s+", text) if part.strip()]
        # Everything else is plain text; an empty box means "no value" (None).
        text = st.text_input(name, value="" if value is None else str(value), key=key)
        return text or None


def draft_matches(query):
    """Find assets for the typed text and draft metadata for new ones.

    Input: query (str): an ER number or part of a path.
    Output: none (shows messages in the page).
    """
    query = query.strip()
    assets = crawl_corpus()
    if re.fullmatch(r"ER-\d{4}", query.upper()):
        er = query.upper()
        # Look in the path AND the text: repos carry their ER number only
        # inside their files (e.g. the README), not in their folder name.
        matches = [a for a in assets if er in a["source_location"] or er in a["compact_text"]]
    else:
        matches = [a for a in assets if query.lower() in a["source_location"].lower()]

    if not query or not matches:
        st.warning("Nothing matches. Type an ER number (e.g. ER-2041) or part of a file path.")
        return

    for asset in matches:
        loc = asset["source_location"]
        existing = store.get_asset(loc)
        # Already in the database (DRAFT or APPROVED): do not pay to tag it again.
        if existing:
            st.info(f"Already {existing['status']}: {loc}")
            continue
        with st.spinner(f"Drafting {asset['file_name']} ..."):
            draft, log = tagger.tag_asset(asset)  # AI call
            store.log_step(log, details=loc)  # observability
            store.save_draft(asset, draft, store.file_hash(os.path.join(CORPUS, loc)))
        st.success(f"Drafted: {loc}  ({log['latency_s']} s, ${log['cost_usd']:.4f})")


def review_form(loc):
    """Show the review form for one DRAFT asset and approve it on submit.

    Input: source_location of a DRAFT asset. Output: none.
    """
    asset = store.get_asset(loc)
    metadata = asset["metadata"]
    if "error" in metadata:
        st.error(f"Drafting problem: {metadata['error']}")

    final = copy.deepcopy(metadata)  # start from the draft, overwrite edited values
    # A form only sends its values when the button is pressed (no reload per keystroke).
    with st.form(key=f"form-{loc}"):
        for block, title in SECTIONS.items():
            st.subheader(title)
            for name, f in metadata.get(block, {}).items():
                # Doubtful outcomes (numbers not found in the text) get a warning.
                if name == "outcomes" and isinstance(f, dict) and f.get("unverified"):
                    st.warning("Unverified outcomes (number not found in the source): "
                               + "; ".join(f["unverified"]))
                new_value = draw_field(name, f, key=f"{loc}|{block}|{name}")
                # Write the value back, keeping the confidence as it was.
                if isinstance(final[block][name], dict):
                    final[block][name]["value"] = new_value
                else:
                    final[block][name] = {"value": new_value, "confidence": None}
        reviewer = st.text_input("Reviewer", value="content.ops (U06)")
        approved = st.form_submit_button("Approve")

    if approved:
        with st.spinner("Approving, embedding and linking ..."):
            store.approve_asset(loc, final, reviewer)  # the committer
        st.success("Status: APPROVED")
        # Show every link of this asset, with the title of the asset on the other end.
        links = store.get_related(loc)
        if not links:
            st.info("No relationships found.")
        for link in links:
            other = link["target"] if link["source"] == loc else link["source"]
            other_title = store.value_of(store.get_asset(other)["metadata"], "common", "title")
            arrow = "→" if link["source"] == loc else "←"  # direction of the link
            st.write(f"**{link['type']}** {arrow} {other_title}  \n`{other}`")


def page_ingest():
    """Page 1: the Ingestion Copilot (draft, review, approve).

    Input: none. Output: none.
    """
    st.header("Ingest & Review")
    query = st.text_input("Asset path or ER number")
    if st.button("Draft metadata"):
        draft_matches(query)

    st.divider()
    drafts = [a["source_location"] for a in store.list_assets("DRAFT")]
    if not drafts:
        st.info("No drafts waiting for review.")
        return
    loc = st.selectbox("Drafts waiting for review", drafts)
    review_form(loc)


def page_discover():
    """Page 2: the Discovery Agent (search as a chosen user).

    Input: none. Output: none.
    """
    st.header("Discover")
    users = search.load_users()
    # Dropdown shows "name - role"; we keep the user_id behind it.
    labels = {f"{u['name']} - {u['role']}": u["user_id"] for u in users}
    user_id = labels[st.selectbox("Search as", list(labels))]
    query = st.text_input("What are you looking for?")
    if not (st.button("Search") and query.strip()):
        return

    with st.spinner("Searching ..."):
        out = search.search(query.strip(), user_id)

    # The AI's reading of the question, in a small box.
    d = out["decomposition"]
    used_filters = {name: values for name, values in d["filters"].items() if values}
    st.info(f"**Intent:** {d['intent']}  \n**Filters:** {used_filters or 'none'}")

    # Honest "no match" message.
    if out["no_match"]:
        st.warning("No asset directly answers this. Closest partial matches:  \n"
                   "_This question was logged as a content gap._")

    # One card per result.
    for r in out["results"]:
        with st.container(border=True):
            label = " · Partial match" if out["no_match"] else ""
            st.markdown(f"### {r['title']}")
            st.caption(f"{r['type']} · {r['purpose']} · {r['region']} · score {r['score']}{label}  \n`{r['source_location']}`")
            st.markdown("**Why it matched**")
            st.markdown("\n".join(f"- {reason}" for reason in r["reasons"]))
            if r["related"]:
                st.markdown("**Linked assets**")
                st.markdown("\n".join(
                    f"- {link['type']} {'→' if link['direction'] == 'out' else '←'} {link['title']}"
                    for link in r["related"]))


def page_logs():
    """Page 3: total cost, the last 100 AI logs and all human edits.

    Input: none. Output: none.
    """
    st.header("Logs")
    with store.connect() as conn:
        cost = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM logs").fetchone()[0]
        logs = [dict(r) for r in conn.execute("SELECT * FROM logs ORDER BY time DESC LIMIT 100")]
        edits = [dict(r) for r in conn.execute("SELECT * FROM edits ORDER BY time DESC")]
    st.metric("Total AI cost (USD)", f"${cost:.4f}")
    st.subheader("Last 100 AI calls")
    st.dataframe(logs)
    st.subheader("Human edits")
    st.dataframe(edits)


# Sidebar navigation: pick one page.
page = st.sidebar.radio("Page", ["Ingest & Review", "Discover", "Logs"])
if page == "Ingest & Review":
    page_ingest()
elif page == "Discover":
    page_discover()
else:
    page_logs()
