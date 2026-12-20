"""OECS FastAPI backend (experimental variant).

The canonical, deployed app is streamlit_app.py. This API variant exists
for programmatic access and shares all governance logic via oecs_core.py.
Run: uvicorn main:app --reload   (requires GEMINI_API_KEY and JWT_SECRET_KEY)
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

import jwt
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from google import genai
from google.genai import types
from pydantic import BaseModel

from oecs_core import (
    MODE_SAFETY_THRESHOLDS,
    MODE_SYSTEM_PROMPTS,
    MODE_TEMPERATURES,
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

load_dotenv()

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
# Fail closed: no hardcoded fallback secret. Set JWT_SECRET_KEY in the
# environment (see .env.example); the server refuses to start without it.
JWT_SECRET = os.getenv("JWT_SECRET_KEY")
if not JWT_SECRET or JWT_SECRET == "your-secret-key-here":
    raise RuntimeError(
        "JWT_SECRET_KEY must be set to a real secret in the environment. "
        "Refusing to start with a default."
    )
if not os.getenv("GEMINI_API_KEY"):
    raise RuntimeError("GEMINI_API_KEY must be set in the environment.")

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
ALGORITHM = "HS256"

app = FastAPI(title="OECS API — Lusaka (experimental)")

# Per-session state, keyed by session id. The previous version kept one
# global session shared by every caller.
_sessions: Dict[str, Session] = {}
_pmt_by_session: Dict[str, str] = {}


def get_session(session_id: Optional[str]) -> tuple[str, Session]:
    if not session_id or session_id not in _sessions:
        session_id = str(uuid.uuid4())
        _sessions[session_id] = Session()
    return session_id, _sessions[session_id]


def create_pmt(session: Session) -> str:
    payload = {
        "mode": session.mode,
        "risk_budget": session.risk_budget,
        "exp": datetime.now(timezone.utc) + timedelta(hours=session.duration_hours),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=ALGORITHM)


def valid_pmt(token: Optional[str]) -> bool:
    if not token:
        return False
    try:
        jwt.decode(token, JWT_SECRET, algorithms=[ALGORITHM])
        return True
    except jwt.PyJWTError:
        return False


class UserMessage(BaseModel):
    message: str
    session_id: Optional[str] = None


def handle_active(session_id: str, session: Session, user_input: str) -> str:
    if not valid_pmt(_pmt_by_session.get(session_id)):
        return emit_ctp("PMT_INVALID", "invalid_signature", "Session token invalid or expired.")

    decision = check_boundary(user_input)
    if decision.blocked:
        session.boundary_log.append({
            "category": decision.category, "stage": "pre",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        return emit_ctp("BOUNDARY_PRE", decision.category, decision.reason)

    if any(v <= 0 for v in session.risk_budget.values()):
        return emit_ctp(
            "BUDGET_DEPLETED", "zero_balance",
            "A budget category is at zero. Reply RENEW — renewal asks what "
            "the spent budget bought.",
        )

    contents = [
        types.Content(role=msg["role"], parts=[types.Part(text=p) for p in msg["parts"]])
        for msg in session.history
    ]
    contents.append(types.Content(role="user", parts=[types.Part(text=user_input)]))

    try:
        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=MODE_SYSTEM_PROMPTS[session.mode] + SELF_REPORT_INSTRUCTION,
                temperature=MODE_TEMPERATURES[session.mode],
                max_output_tokens=8192,
                safety_settings=[
                    types.SafetySetting(
                        category=category,
                        threshold=MODE_SAFETY_THRESHOLDS[session.mode],
                    )
                    for category in SAFETY_CATEGORIES
                ],
            ),
        )
        raw_text = response.text or ""
    except Exception as exc:
        return f"Backend error: {exc}"

    decision = check_boundary(raw_text)
    if decision.blocked:
        session.boundary_log.append({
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
    session.risk_budget, depleted = apply_consumption(session.risk_budget, consumption)

    session.history.append({"role": "user", "parts": [user_input]})
    session.history.append({"role": "model", "parts": [clean_text]})

    reply = clean_text + budget_footer(session.risk_budget, source, justification)
    if depleted:
        reply = (
            emit_ctp("BUDGET_WARNING", "depletion_imminent",
                     f"Depleted: {depleted}. Reply RENEW with a reflection.")
            + "\n\n" + reply
        )
    return reply


@app.get("/")
def root():
    return {"message": f"OECS API active with {MODEL_NAME}", "canonical_app": "streamlit_app.py"}


@app.post("/chat")
def chat(msg: UserMessage, x_session_id: Optional[str] = Header(default=None)):
    session_id, session = get_session(msg.session_id or x_session_id)
    user_input = msg.message.strip()

    renewal_reply = handle_renewal(session, user_input)
    if renewal_reply is not None:
        response = renewal_reply
    elif session.step != "active":
        response = handle_initiation(session, user_input)
        if session.step == "active":
            _pmt_by_session[session_id] = create_pmt(session)
            response += "\nPMT issued."
    else:
        response = handle_active(session_id, session, user_input)

    return {"response": response, "session_id": session_id}


@app.post("/reset")
def reset_session(session_id: Optional[str] = None):
    """Reset only the caller's session."""
    if session_id and session_id in _sessions:
        _sessions[session_id].reset()
        _pmt_by_session.pop(session_id, None)
        return {"status": "Reset complete", "session_id": session_id}
    raise HTTPException(status_code=404, detail="Unknown session_id")


@app.get("/export")
def export_session(session_id: str):
    """Export only the caller's session log."""
    session = _sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Unknown session_id")
    lines = [
        "# OECS Session Log",
        f"Mode: {session.mode}",
        f"Exported: {datetime.now(timezone.utc).isoformat()}",
        "",
    ]
    for entry in session.renewals:
        lines.append(f"Renewal reflection: {entry['reflection']}")
    for msg in session.history:
        lines.append(f"**{msg['role'].upper()}**: {msg['parts'][0]}")
        lines.append("")
    return {"log": "\n".join(lines)}
