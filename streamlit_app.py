"""OECS — Open Epistemic Co-Creation System (canonical app).

Consent-based epistemic governance, built in Lusaka, Zambia.
Safety is not prevention. Safety is sovereign choice.

This is the deployed/canonical entry point (Streamlit Cloud runs this
file). Shared logic lives in oecs_core.py; main.py + app.py are the
experimental FastAPI variant. See README.md.
"""

import io
import json
import sqlite3
import uuid
from datetime import datetime, timezone

import pypdf
import streamlit as st
from google import genai
from google.genai import types
from PIL import Image

from oecs_core import (
    BUDGET_KEYS,
    MODE_SAFETY_THRESHOLDS,
    MODE_SYSTEM_PROMPTS,
    MODE_TEMPERATURES,
    MODES,
    SAFETY_CATEGORIES,
    SELF_REPORT_INSTRUCTION,
    Session,
    apply_consumption,
    budget_footer,
    check_boundary,
    emit_ctp,
    handle_initiation,
    handle_renewal,
    keyword_consumption_estimate,
    parse_self_report,
)

st.set_page_config(page_title="OECS — Lusaka", page_icon="🧠", layout="centered")

# --- Persistence (SQLite) -------------------------------------------------
# NOTE: on Streamlit Cloud this filesystem is ephemeral — sessions survive
# reruns, not redeploys. Treat the DB as a cache; export logs you care about.
DB_FILE = "oecs_sessions.db"


def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions "
        "(session_id TEXT PRIMARY KEY, data TEXT, updated_at TIMESTAMP)"
    )
    conn.commit()
    conn.close()


def save_session(session_id, data_dict):
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        "INSERT OR REPLACE INTO sessions (session_id, data, updated_at) VALUES (?, ?, ?)",
        (session_id, json.dumps(data_dict), datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()


def load_session(session_id):
    conn = sqlite3.connect(DB_FILE)
    row = conn.execute(
        "SELECT data FROM sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    conn.close()
    return json.loads(row[0]) if row else None


def delete_session(session_id):
    """Delete only your own session — never everyone's history."""
    conn = sqlite3.connect(DB_FILE)
    conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
    conn.commit()
    conn.close()


init_db()

# --- Session identity -------------------------------------------------------
# Full UUIDs: the old 8-character IDs were guessable, and the sidebar listed
# every user's sessions. Now your session is reachable only via your own URL.
if "session_id" not in st.session_state:
    st.session_state.session_id = st.query_params.get("session_id") or str(uuid.uuid4())
    st.query_params["session_id"] = st.session_state.session_id

# --- State ------------------------------------------------------------------
if "oecs" not in st.session_state:
    saved = load_session(st.session_state.session_id)
    session = Session()
    if saved:
        session.step = saved.get("step", "mode_selection")
        session.mode = saved.get("mode")
        session.risk_budget = saved.get("risk_budget", {})
        session.history = saved.get("history", [])
        session.renewals = saved.get("renewals", [])
        session.boundary_log = saved.get("boundary_log", [])
    st.session_state.oecs = session
    st.session_state.messages = saved.get("messages", []) if saved else []

oecs: Session = st.session_state.oecs


def sync_state():
    save_session(st.session_state.session_id, {
        "step": oecs.step,
        "mode": oecs.mode,
        "risk_budget": oecs.risk_budget,
        "history": oecs.history,
        "renewals": oecs.renewals,
        "boundary_log": oecs.boundary_log,
        "messages": st.session_state.messages,
    })


# --- AI setup (google-genai SDK; google-generativeai is deprecated) --------
try:
    api_key = st.secrets["GEMINI_API_KEY"]
    model_name = st.secrets.get("GEMINI_MODEL", "gemini-2.5-flash")
    client = genai.Client(api_key=api_key)
except Exception:
    st.error("GEMINI_API_KEY not found in Streamlit secrets. See README.md.")
    st.stop()


def safety_settings_for(mode):
    threshold = MODE_SAFETY_THRESHOLDS[mode]
    return [
        types.SafetySetting(category=category, threshold=threshold)
        for category in SAFETY_CATEGORIES
    ]


def generate_response(user_input, text_context=None, image_context=None):
    decision = check_boundary(user_input)
    if decision.blocked:
        oecs.boundary_log.append({
            "category": decision.category, "stage": "pre",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        return emit_ctp("BOUNDARY_PRE", decision.category, decision.reason)

    contents = [
        types.Content(role=msg["role"], parts=[types.Part(text=p) for p in msg["parts"]])
        for msg in oecs.history
    ]
    prompt = user_input
    if text_context:
        prompt += f"\n\n[Analysis context provided]\n{text_context}"
    parts = [types.Part(text=prompt)]
    if image_context is not None:
        buffer = io.BytesIO()
        image_context.save(buffer, format="PNG")
        parts.append(types.Part.from_bytes(data=buffer.getvalue(), mime_type="image/png"))
    contents.append(types.Content(role="user", parts=parts))

    try:
        response = client.models.generate_content(
            model=model_name,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=MODE_SYSTEM_PROMPTS[oecs.mode] + SELF_REPORT_INSTRUCTION,
                temperature=MODE_TEMPERATURES[oecs.mode],
                max_output_tokens=8192,
                safety_settings=safety_settings_for(oecs.mode),
            ),
        )
        raw_text = response.text or ""
    except Exception as exc:  # surface, never swallow silently
        return f"System error ({model_name}): {exc}"

    decision = check_boundary(raw_text)
    if decision.blocked:
        oecs.boundary_log.append({
            "category": decision.category, "stage": "post",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        return emit_ctp("BOUNDARY_POST", decision.category, decision.reason)

    clean_text, consumption, justification = parse_self_report(raw_text)
    if consumption is not None:
        source = "model self-report"
    else:
        consumption = keyword_consumption_estimate(raw_text)
        source = "keyword estimate (fallback)"
        justification = "Model did not return a structured budget report."
    oecs.risk_budget, depleted = apply_consumption(oecs.risk_budget, consumption)

    oecs.history.append({"role": "user", "parts": [prompt]})
    oecs.history.append({"role": "model", "parts": [clean_text]})

    reply = clean_text + budget_footer(oecs.risk_budget, source, justification)
    if depleted:
        reply = (
            emit_ctp("BUDGET_WARNING", "depletion_imminent",
                     f"Depleted: {depleted}. Type RENEW — renewal asks what "
                     "the spent budget bought.")
            + "\n\n" + reply
        )
    return reply


# --- Sidebar ----------------------------------------------------------------
with st.sidebar:
    st.header("🔧 OECS Control")
    st.caption("Your session lives at this URL. Bookmark it to return.")
    if oecs.mode:
        st.caption(f"Mode: {oecs.mode} · Step: {oecs.step}")
    if oecs.risk_budget:
        for key in BUDGET_KEYS:
            st.progress(oecs.risk_budget.get(key, 0) / 10,
                        text=f"{key}: {oecs.risk_budget.get(key, 0)}/10")

    if st.button("➕ Start New Session"):
        st.query_params["session_id"] = str(uuid.uuid4())
        for key in list(st.session_state.keys()):
            del st.session_state[key]
        st.rerun()

    st.write("---")
    st.subheader("📂 Ingest Artifact")
    uploaded_file = st.file_uploader(
        "Upload Artifact",
        type=["txt", "md", "py", "json", "csv", "pdf", "png", "jpg", "jpeg"],
    )
    context_text, context_image = None, None
    if uploaded_file is not None:
        try:
            if uploaded_file.type.startswith("image/"):
                context_image = Image.open(uploaded_file)
                st.image(context_image, caption="Vision context active")
            elif uploaded_file.type == "application/pdf":
                reader = pypdf.PdfReader(uploaded_file)
                context_text = "\n".join(page.extract_text() or "" for page in reader.pages)
                st.success(f"PDF loaded: {len(context_text)} chars")
            else:
                context_text = uploaded_file.getvalue().decode("utf-8")
                st.success(f"Text loaded: {len(context_text)} chars")
        except Exception as exc:
            st.error(f"Read error: {exc}")

    st.write("---")
    if oecs.renewals:
        st.subheader("♻️ Renewal reflections")
        for entry in oecs.renewals:
            st.caption(f"“{entry['reflection']}”")
    log = "# OECS Session Log\n" + "\n\n".join(
        f"**{m['role'].upper()}**: {m['content']}" for m in st.session_state.messages
    )
    st.download_button("Export Session Log", log, "oecs-log.md")
    if st.button("🗑️ Delete My Session"):
        delete_session(st.session_state.session_id)
        for key in list(st.session_state.keys()):
            del st.session_state[key]
        st.query_params.clear()
        st.rerun()

# --- Main UI ------------------------------------------------------------------
st.markdown("<h1 style='text-align: center;'>🧠 OECS</h1>", unsafe_allow_html=True)
st.caption(
    "Open Epistemic Co-Creation System · Lusaka, Zambia 🇿🇲 · "
    "Safety is not prevention. Safety is sovereign choice."
)

if oecs.step == "mode_selection":
    st.info("Select an epistemic mode to begin. You will sign its contract before chatting.")
    choice = st.selectbox("Mode:", MODES, index=1)
    if st.button("Initialize"):
        st.session_state.messages.append(
            {"role": "assistant", "content": handle_initiation(oecs, choice)}
        )
        sync_state()
        st.rerun()
elif oecs.step == "active" and any(v <= 0 for v in oecs.risk_budget.values()):
    st.warning("Risk budget depleted in at least one category. Type RENEW — "
               "renewal asks what the spent budget bought.")

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("Input..."):
    st.session_state.messages.append({"role": "user", "content": prompt})

    renewal_reply = handle_renewal(oecs, prompt)
    if renewal_reply is not None:
        response = renewal_reply
    elif oecs.step != "active":
        response = handle_initiation(oecs, prompt)
        if oecs.step == "duration":
            # The UI already carried mode + contract consent; duration and
            # handshake typing remain in the API flow (main.py).
            oecs.step = "active"
            response = (
                f"Handshake complete. Mode: {oecs.mode}. "
                f"Budget: {oecs.risk_budget}. System active."
            )
    elif any(v <= 0 for v in oecs.risk_budget.values()):
        response = emit_ctp(
            "BUDGET_DEPLETED", "zero_balance",
            "A budget category is at zero. Type RENEW — renewal asks what "
            "the spent budget bought.",
        )
    else:
        with st.spinner(f"Processing ({model_name})..."):
            response = generate_response(prompt, context_text, context_image)

    st.session_state.messages.append({"role": "assistant", "content": response})
    sync_state()
    st.rerun()
