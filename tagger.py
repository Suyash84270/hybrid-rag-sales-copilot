# tagger.py
# -----------------------------------------------------------------------------
# PURPOSE: Turn one asset dict (from extract.py) into a DRAFT metadata record.
# The record has three blocks, like the brief's schema:
#   common            - identity, location, region, ER number, access
#   business_context  - industry, solution area, persona, customer, ...
#   asset_specific    - slide/page counts, languages, APIs, databases, ...
# Every field is stored as {"value": ..., "confidence": 0.0-1.0}.
# Part 1 fields come from simple rules (cheap, reliable).
# Part 2 fields come from an AI model (OpenAI or Anthropic).
# Part 3: tag_asset() also returns a log (time, tokens, cost) for each call.
# Run "python tagger.py" to tag two sample assets and print the results.
# -----------------------------------------------------------------------------

import json  # parse the AI's JSON answer
import os  # build file paths
import re  # find ER numbers with a pattern
import time  # measure how long the AI call takes
import anthropic  # Anthropic SDK (importing needs no key)
import openai  # OpenAI SDK (importing needs no key)
from dotenv import load_dotenv  # read API keys from the .env file
import extract  # our own extractor, used by the demo at the bottom

# ---- AI provider settings ---------------------------------------------------
PROVIDER = "openai"  # which AI to use: "openai" or "anthropic"
OPENAI_MODEL = "gpt-4.1-mini"  # OpenAI model name
ANTHROPIC_MODEL = "claude-haiku-5-5"  # Anthropic model name
MAX_OUTPUT_TOKENS = 2000  # upper limit for the length of the AI's answer

# Prices in USD per 1 million tokens: (input, output).
# ASSUMPTION: copied from the providers' price pages at the time of writing;
# check them again before trusting the cost numbers.
PRICES = {"gpt-4.1-mini": (0.40, 1.60),
          "claude-haiku-5-5": (1.00, 5.00)}

# Confidence for fields we get from rules (folder names, regex, file facts).
RULE_CONFIDENCE = 0.95

# Region names we expect as the first folder under drives/.
REGIONS = ["AMER", "EMEA", "APAC", "INDIA"]

# ---- Controlled vocabulary ----------------------------------------------------
# ASSUMPTION: this is an assumed company taxonomy (not given in the brief).
# A fixed list makes tags consistent, so search filters and reviewers can rely on them.
TAXONOMY = {
    "INDUSTRIES": ["Manufacturing > Automotive", "Manufacturing > Industrial Equipment",
                   "Financial Services > Banking", "Financial Services > Insurance",
                   "Financial Services > Wealth Management", "Healthcare & Life Sciences > Providers",
                   "Retail & CPG > Grocery", "Telecom & Media > Mobile", "Telecom & Media > Broadband & Fiber",
                   "Transportation & Logistics > Freight & Logistics",
                   "Energy, Resources & Utilities > Mining & Metals",
                   "Cross-Industry"],  # for content not about one industry
    "PERSONAS": ["CIO", "CTO", "CDO", "COO", "CISO", "Head of Operations", "Head of Claims",
                 "Head of Customer Experience", "Head of Supply Chain", "Head of Data Science",
                 "Plant Manager", "Line-of-Business Owner"],
    "SOLUTION_AREAS": ["Predictive Maintenance", "IoT Analytics", "Agentic Workflows", "Document Intelligence",
                       "Copilots", "Conversational AI", "Lakehouse", "Contact Center", "Forecasting",
                       "Cloud Migration", "Computer Vision", "Customer 360", "Personalisation",
                       "Recommendation Systems", "Field Service", "Mobile Apps", "Identity & Access",
                       "Control Tower", "Data Governance", "Fraud Detection"],
}

# Confidence given to an AI value that is not in the taxonomy, so a reviewer checks it.
OFF_TAXONOMY_CONFIDENCE = 0.4

# ---- The prompt sent to the AI ----------------------------------------------
# Placeholders <<FILE_NAME>>, <<FOLDER_PATH>>, <<TEXT>> and <<CODE_FIELDS>>
# are filled in later. We use <<...>> instead of {...} so the JSON braces in
# the example below do not need escaping.
PROMPT = """You are tagging a sales asset (a deck, document or code repository) for a search catalogue.

File name: <<FILE_NAME>>
Folder path: <<FOLDER_PATH>>

Content (shortened):
<<TEXT>>

Return ONLY a JSON object. No text before or after it.
Every field must look like {"value": ..., "confidence": 0.0 to 1.0}.
Confidence means how sure you are, based only on the content above.

Fields:
- title: a clean human title for the asset (not the raw file name).
- industry: list of strings. Each string is ONE full path from broad to specific joined by " > ". Do not split a path into separate items.
  Choose from these, you may add ONE more specific level after them (e.g. "Manufacturing > Automotive > Connected Vehicles"):
  <<INDUSTRIES>>
- solution_area: list. Choose from these: <<SOLUTION_AREAS>>
- persona: list of job titles this asset is aimed at. Choose from these: <<PERSONAS>>
- asset_purpose: exactly one of: Pitch, Case Study, Solution Brief, Reference Architecture, Thought Leadership, Capability Overview, Code Accelerator.
- customer: the customer name; "Confidential" if the text hides it; null if there is no customer.
- business_problem: one sentence describing the customer's problem.
- outcomes: list of quoted result metrics, e.g. "30% fewer breakdowns". Empty list if none.
- technology: list of technologies, platforms or products mentioned.
<<CODE_FIELDS>>
Rules:
- Use only what is in the content. Do not invent numbers or names.
- If a field is unknown, give value null (or an empty list) with low confidence.
"""

# Extra fields asked only for code repositories.
CODE_FIELDS = """- apis_called: list of external APIs or services the code calls.
- databases: list of databases or data stores used.
- deployable: true if the repo can be deployed as is (e.g. has Dockerfile or docker-compose), else false.
"""

# Which AI fields go into which block of the record.
COMMON_AI_FIELDS = ["title"]
BUSINESS_AI_FIELDS = ["industry", "solution_area", "persona", "asset_purpose",
                      "customer", "business_problem", "outcomes", "technology"]
CODE_AI_FIELDS = ["apis_called", "databases", "deployable"]

# Facts extract.py reads straight from the file; they go into asset_specific.
EXTRACTED_FIELDS = ["slide_count", "has_speaker_notes", "page_count",
                    "is_scanned", "languages", "file_count"]


def field(value, confidence):
    """Wrap a value with its confidence score.

    Input: value (any), confidence (float 0.0-1.0).
    Output: dict {"value": value, "confidence": confidence}.
    """
    return {"value": value, "confidence": confidence}


def call_llm(prompt, temperature=0):
    """Send one prompt to the AI chosen in PROVIDER.

    Input: prompt (str), temperature (0 = least random, so the same input
           gives the same output as far as the provider allows).
    Output: (text, input_tokens, output_tokens).
    Raises RuntimeError with a clear message if the model name is not available.
    """
    # Clients are created here, not at import, so a missing key for the
    # provider we are NOT using never causes a crash.
    try:
        if PROVIDER == "openai":
            client = openai.OpenAI()  # reads OPENAI_API_KEY from the environment
            response = client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},  # JSON mode: answer is always valid JSON
                max_tokens=MAX_OUTPUT_TOKENS,
                temperature=temperature,  # 0 = repeatable results
            )
            return (response.choices[0].message.content,
                    response.usage.prompt_tokens,
                    response.usage.completion_tokens)

        if PROVIDER == "anthropic":
            client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
            response = client.messages.create(
                model=ANTHROPIC_MODEL,
                max_tokens=MAX_OUTPUT_TOKENS,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,  # 0 = repeatable results
            )
            return (response.content[0].text,
                    response.usage.input_tokens,
                    response.usage.output_tokens)

    # "Not found" from either SDK almost always means a wrong model name.
    except (openai.NotFoundError, anthropic.NotFoundError) as e:
        raise RuntimeError(
            f"Model '{current_model()}' is not available on your {PROVIDER} account. "
            f"Change OPENAI_MODEL / ANTHROPIC_MODEL at the top of tagger.py. Details: {e}")

    # Any other PROVIDER value is a typo in the constant.
    raise RuntimeError(f"Unknown PROVIDER '{PROVIDER}'. Use 'openai' or 'anthropic'.")


def current_model():
    """Return the model name for the PROVIDER in use.

    Input: none. Output: model name (str).
    """
    return OPENAI_MODEL if PROVIDER == "openai" else ANTHROPIC_MODEL


def parse_json(text):
    """Turn the AI's answer into a dict.

    Input: text (str) returned by the AI.
    Output: dict. Raises ValueError (json error) if it is not valid JSON.
    """
    # Anthropic has no JSON mode, so it may wrap the JSON in ``` fences or
    # add a sentence; keep only the part from the first { to the last }.
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def rule_fields(asset):
    """Part 1: fields from simple rules, no AI.

    Input: asset dict from extract.py.
    Output: (common dict, asset_specific dict), every field wrapped with field().
    """
    location = asset["source_location"]  # e.g. "drives/EMEA/Sales Enablement/..."
    parts = location.split("/")  # split path into folder names

    # Region: content of the Global Centre of Excellence serves every region.
    if "global coe" in location.lower():
        region = field("Global", RULE_CONFIDENCE)
    # Otherwise the first folder after drives/. Repos have no region folder.
    elif parts[0] == "drives" and parts[1].upper() in REGIONS:
        region = field(parts[1].upper(), RULE_CONFIDENCE)
    else:
        # ASSUMPTION: repos are shared by all regions, so "Global", but we are unsure.
        # store.approve_asset later copies the region of the repo's master deck.
        region = field("Global", 0.5)

    # ER number: look in the path first (most reliable), then in the text.
    match = re.search(r"ER-\d{4}", location) or re.search(r"ER-\d{4}", asset["compact_text"])
    er_number = match.group(0) if match else None

    # Access level: words "Restricted" or "CONFIDENTIAL" in the path/file name.
    # SIMPLIFICATION: matched ignoring case; content of the file is not checked.
    secret = "restricted" in location.lower() or "confidential" in location.lower()
    # Never "public" on purpose: safe default. A reviewer can mark content
    # public; a wrong "public" could leak, a wrong "internal" only under-shares.
    access_level = "client_confidential" if secret else "internal"

    # Allowed groups.
    # ASSUMPTION: based on reference/users.csv, a confidential deal is seen by
    # the group "deal-team-ER-XXXX"; internal assets by "all-employees"
    # (reference/access_rules.txt). content-admins see everything anyway.
    if access_level == "client_confidential":
        groups = [f"deal-team-{er_number}"] if er_number else []
    else:
        groups = ["all-employees"]

    common = {"asset_type": field(asset["asset_type"], RULE_CONFIDENCE),
              "file_name": field(asset["file_name"], RULE_CONFIDENCE),
              "location": field(location, RULE_CONFIDENCE),
              "region": region,
              "er_number": field(er_number, RULE_CONFIDENCE),
              "access_level": field(access_level, RULE_CONFIDENCE),
              "allowed_groups": field(groups, RULE_CONFIDENCE)}

    # Asset-specific facts already read by extract.py (only those present).
    specific = {name: field(asset[name], RULE_CONFIDENCE)
                for name in EXTRACTED_FIELDS if name in asset}
    return common, specific


def adjust_confidence(draft, asset):
    """Lower the AI's self-reported confidence with simple rules.

    NOTE: this is a simple heuristic, NOT true calibration. A real fix would
    compare confidences with gold answers and fit a correction.
    Input: draft dict (changed in place), asset dict from extract.py.
    Output: none.
    """
    # Collect every field that came from the AI (rule fields are left alone).
    ai_fields = [draft["common"][name] for name in COMMON_AI_FIELDS]
    ai_fields += [draft["business_context"][name] for name in BUSINESS_AI_FIELDS]
    ai_fields += [draft["asset_specific"][n] for n in CODE_AI_FIELDS if n in draft["asset_specific"]]

    # Little text (or a scan) means the AI had almost nothing to read.
    little_text = len(asset["compact_text"]) < 300 or asset.get("is_scanned", False)

    for f in ai_fields:
        # The AI sometimes returns a bare value instead of {"value", "confidence"}.
        if not isinstance(f, dict):
            continue
        conf = f.get("confidence") or 0.0  # missing confidence counts as 0
        # Rule 1: cap at 0.9, AI fields are never as sure as rule fields (0.95).
        conf = min(conf, 0.9)
        # Rule 2: halve it when the AI had very little text to go on.
        if little_text:
            conf *= 0.5
        # Rule 3: an empty list means "found nothing", so low confidence.
        if isinstance(f.get("value"), list) and not f["value"]:
            conf = 0.3
        f["confidence"] = round(conf, 2)

    # Rule 4: every number in an outcome must appear in the source text,
    # otherwise the AI may have invented it (hallucination).
    outcomes = draft["business_context"].get("outcomes")
    if isinstance(outcomes, dict) and isinstance(outcomes.get("value"), list):
        unverified = []  # outcomes whose numbers we could not find
        for outcome in outcomes["value"]:
            numbers = re.findall(r"\d[\d,.]*\d|\d", str(outcome))  # e.g. "23", "40,000", "1.5"
            if any(n not in asset["compact_text"] for n in numbers):
                unverified.append(outcome)
        if unverified:
            # SIMPLIFICATION: one confidence for the whole list; the doubtful
            # outcomes are listed separately so a reviewer can check them.
            outcomes["confidence"] = min(outcomes["confidence"], 0.4)
            outcomes["unverified"] = unverified

    # Rule 5: a value outside the taxonomy gets low confidence so a reviewer checks it.
    for name in ["industry", "persona", "solution_area"]:
        f = draft["business_context"].get(name)
        if isinstance(f, dict) and not all(in_taxonomy(name, v) for v in (f.get("value") or [])):
            f["confidence"] = min(f.get("confidence") or 0.0, OFF_TAXONOMY_CONFIDENCE)


def in_taxonomy(name, value):
    """Check one value against the TAXONOMY.

    Industry: must start with a listed path and add at most ONE more level.
    Persona / solution area: must be in the list (case ignored).
    Input: field name, one value. Output: True if allowed.
    """
    text = str(value).strip().lower()
    if name == "industry":
        levels = [p.strip() for p in text.split(">")]
        for path in TAXONOMY["INDUSTRIES"]:
            base = [p.strip() for p in path.lower().split(">")]
            if levels[:len(base)] == base and len(levels) <= len(base) + 1:
                return True
        return False
    allowed = TAXONOMY["PERSONAS"] if name == "persona" else TAXONOMY["SOLUTION_AREAS"]
    return text in [a.lower() for a in allowed]


def tag_asset(asset):
    """Build the full draft record for one asset and a log of the AI call.

    Input: asset dict from extract.py.
    Output: (draft dict with 3 blocks, log dict).
    """
    common, specific = rule_fields(asset)  # Part 1: rule-based fields
    draft = {"common": common, "business_context": {}, "asset_specific": specific}

    # Part 2: fill the prompt with this asset's details.
    is_code = asset["asset_type"] == "code"
    prompt = (PROMPT.replace("<<FILE_NAME>>", asset["file_name"])
              .replace("<<FOLDER_PATH>>", asset["folder_path"])
              .replace("<<TEXT>>", asset["compact_text"])
              .replace("<<CODE_FIELDS>>", CODE_FIELDS if is_code else "")
              # Put the controlled vocabulary into the prompt, "; "-separated.
              .replace("<<INDUSTRIES>>", "; ".join(TAXONOMY["INDUSTRIES"]))
              .replace("<<SOLUTION_AREAS>>", "; ".join(TAXONOMY["SOLUTION_AREAS"]))
              .replace("<<PERSONAS>>", "; ".join(TAXONOMY["PERSONAS"])))

    # Call the AI, retrying once if the answer is not valid JSON.
    start = time.time()  # start the stopwatch
    tokens_in, tokens_out, answer = 0, 0, None
    for attempt in range(2):
        text, used_in, used_out = call_llm(prompt, temperature=0)  # same asset -> same draft
        tokens_in += used_in  # count tokens of every attempt, they all cost money
        tokens_out += used_out
        try:
            answer = parse_json(text)
            break  # good JSON, stop retrying
        except ValueError:
            continue  # bad JSON, try once more
    latency = time.time() - start  # stop the stopwatch

    # Put the AI's fields into the right blocks.
    # KNOWN LIMITATION: the confidence the AI gives itself is not well
    # calibrated (it is often too sure); treat it as a rough hint only.
    if answer is None:
        draft["error"] = "AI answer was not valid JSON after 2 attempts"
    else:
        for name in COMMON_AI_FIELDS:
            draft["common"][name] = answer.get(name, field(None, 0.0))
        for name in BUSINESS_AI_FIELDS:
            draft["business_context"][name] = answer.get(name, field(None, 0.0))
        if is_code:
            for name in CODE_AI_FIELDS:
                draft["asset_specific"][name] = answer.get(name, field(None, 0.0))
        adjust_confidence(draft, asset)  # make the AI's confidence more realistic
        if is_code:
            # Code repos have no customer, so we do not trust any AI guess here.
            draft["business_context"]["customer"] = field("N/A", RULE_CONFIDENCE)

    # Part 3: the log for observability (speed, tokens, cost).
    price_in, price_out = PRICES.get(current_model(), (0.0, 0.0))  # unknown model -> cost 0
    log = {"step": "tag_asset",
           "provider": PROVIDER,
           "model": current_model(),
           "latency_s": round(latency, 2),
           "input_tokens": tokens_in,
           "output_tokens": tokens_out,
           "cost_usd": round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 6)}
    return draft, log


# Runs only with "python tagger.py": tag two sample assets.
if __name__ == "__main__":
    load_dotenv()  # put the keys from .env into the environment (never printed)
    corpus = os.path.join(os.path.dirname(os.path.abspath(__file__)), "SIA_Starter_Pack", "corpus")

    # The two test assets: one deck and one repo.
    samples = [
        (os.path.join(corpus, "drives", "EMEA", "Sales Enablement", "Industries", "Manufacturing",
                      "Automotive", "Pursuits", "2025", "ER-2041 Telematics", "Final",
                      "Connected Vehicle Telematics - Pitch Deck v3.pptx"), "deck", extract.extract_pptx),
        (os.path.join(corpus, "repos", "telematics-pdm-accelerator"), "code", extract.extract_repo),
    ]

    # Extract, tag and print each sample.
    for path, asset_type, extractor in samples:
        asset = extract.make_asset(corpus, path, asset_type, extractor)
        draft, log = tag_asset(asset)
        print(json.dumps(draft, indent=2))
        print("LOG:", json.dumps(log))
        print("-" * 70)
