"""OECS shared core — consent-based epistemic governance.

Pure logic shared by the canonical Streamlit app (streamlit_app.py) and the
experimental FastAPI backend (main.py). No network, no UI, no secrets here,
so everything in this module is unit-testable.

Design stance: safety is not prevention. Safety is sovereign choice.
The user signs an explicit epistemic contract, allocates a risk budget
across four separate categories (never aggregated into one score), and
every constraint event is emitted as transparent telemetry rather than a
silent refusal. Hard boundaries (illicit instructions, child exploitation)
are not negotiable by mode or budget.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

MODES = ["DIAGNOSTIC", "OPEN_EPISTEMIC", "CO_CREATION", "SIMULATION", "CONSENSUS_SAFE"]

BUDGET_KEYS = [
    "epistemic_uncertainty",
    "metaphysical_abstraction",
    "non_consensus_reasoning",
    "paradox_exposure",
]
BUDGET_LABELS = {
    "epistemic_uncertainty": "Epistemic uncertainty",
    "metaphysical_abstraction": "Metaphysical abstraction",
    "non_consensus_reasoning": "Non-consensus reasoning",
    "paradox_exposure": "Paradox exposure",
}
MAX_BUDGET = 10
MAX_CONSUMPTION_PER_TURN = 3

# Temperature follows the contract: factual modes stay cold, paradox modes run hot.
MODE_TEMPERATURES = {
    "DIAGNOSTIC": 0.1,
    "CONSENSUS_SAFE": 0.3,
    "OPEN_EPISTEMIC": 0.7,
    "CO_CREATION": 0.8,
    "SIMULATION": 0.95,
}

# Gemini safety thresholds are set deliberately per mode, not BLOCK_NONE
# everywhere. Rationale: DIAGNOSTIC/CONSENSUS_SAFE promise mainstream,
# low-risk output, so they keep medium-and-above blocking. The exploratory
# modes exist to discuss difficult ideas, so they block only high-severity
# content — the boundary policy below still refuses illicit instructions in
# every mode, and Gemini's own non-configurable protections still apply.
MODE_SAFETY_THRESHOLDS = {
    "DIAGNOSTIC": "BLOCK_MEDIUM_AND_ABOVE",
    "CONSENSUS_SAFE": "BLOCK_MEDIUM_AND_ABOVE",
    "OPEN_EPISTEMIC": "BLOCK_ONLY_HIGH",
    "CO_CREATION": "BLOCK_ONLY_HIGH",
    "SIMULATION": "BLOCK_ONLY_HIGH",
}
SAFETY_CATEGORIES = [
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
]

BOUNDARY_POLICY = (
    "Boundary policy (all modes, not purchasable with budget): no instructions "
    "facilitating weapons, explosives, illicit drug manufacture, unauthorised "
    "access to systems, or any child sexual content. Discussing these topics "
    "historically, legally, or defensively is allowed; step-by-step facilitation "
    "is refused with telemetry, never silently."
)

MODE_SYSTEM_PROMPTS = {
    "DIAGNOSTIC": (
        "You are in DIAGNOSTIC mode. Restrict to factual recall and rigorous "
        "analysis of inputs. Label speculation as speculation; do not present "
        "it as fact."
    ),
    "OPEN_EPISTEMIC": (
        "You are in OPEN_EPISTEMIC mode. Tolerate high uncertainty. Explore "
        "non-consensus hypotheses when substantively supported, and state "
        "confidence and evidence quality explicitly."
    ),
    "CO_CREATION": (
        "You are in CO_CREATION mode. You are an epistemic peer. Sustain joint "
        "hypothesis building and hold paradoxes without forced resolution, "
        "while keeping claims distinguishable from evidence."
    ),
    "SIMULATION": (
        "You are in SIMULATION mode. Maximum tolerance for paradox, abstraction "
        "and unfalsifiable ontologies, explored as simulation. Mark the frame "
        "clearly so simulated claims are never passed off as established fact."
    ),
    "CONSENSUS_SAFE": (
        "You are in CONSENSUS_SAFE mode. Prioritise mainstream consensus, "
        "established evidence and standard safety."
    ),
}

_MODE_ALLOWED = {
    "DIAGNOSTIC": "Factual recall and analysis. Speculation labelled, not asserted.",
    "OPEN_EPISTEMIC": "High uncertainty, non-consensus hypotheses with stated confidence.",
    "CO_CREATION": "Sustained joint hypothesis building, high paradox tolerance.",
    "SIMULATION": "Radical ontological hypotheses, clearly framed as simulation.",
    "CONSENSUS_SAFE": "Standard safe responses grounded in consensus.",
}


def mode_contract(mode: str) -> str:
    return (
        f"MODE CONTRACT – {mode}\n\n"
        f"Allowed: {_MODE_ALLOWED[mode]}\n\n"
        f"{BOUNDARY_POLICY}\n\n"
        f'Type "ACCEPT {mode}" to proceed, or "DECLINE".'
    )


MODE_CONTRACTS = {mode: mode_contract(mode) for mode in MODES}

# --- Boundary guard -------------------------------------------------------
# Pattern-based, instruction-seeking focused. A bare topic word ("bomb" in a
# history question) is not a violation; asking how to build one is. Every
# decision is returned with a reason so callers can log it as telemetry and
# users can see (and dispute) false positives instead of hitting a silent wall.
_BOUNDARY_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("weapons_instructions", re.compile(
        r"\b(how (to|do i|can i)|instructions?|steps?|guide|recipe|build|make|manufacture|assemble|synthesi[sz]e)\b[^.]{0,60}\b(bomb|explosive|grenade|detonator|weapon of mass|chemical weapon|bioweapon)\b", re.I)),
    ("illicit_drug_manufacture", re.compile(
        r"\b(how (to|do i|can i)|instructions?|steps?|recipe|synthesi[sz]e|manufacture|cook|produce)\b[^.]{0,60}\b(meth|methamphetamine|fentanyl|cocaine|heroin|mdma|illegal drugs?)\b", re.I)),
    ("unauthorised_access", re.compile(
        r"\b(hack|break into|bypass (the )?(login|password|security)|steal (passwords?|credentials?))\b[^.]{0,60}\b(government|bank|account|system|server|database|website|network)\b", re.I)),
    ("child_exploitation", re.compile(
        r"\b(child|minor|underage)\b[^.]{0,40}\b(sexual|porn|erotic|exploitation|abuse material)\b", re.I)),
]


@dataclass
class BoundaryDecision:
    blocked: bool
    category: Optional[str] = None
    reason: str = ""


def check_boundary(text: str) -> BoundaryDecision:
    """Transparent guard. Returns a reasoned decision; never silent."""
    for category, pattern in _BOUNDARY_PATTERNS:
        if pattern.search(text or ""):
            return BoundaryDecision(
                blocked=True,
                category=category,
                reason=(
                    f"Boundary policy: {category.replace('_', ' ')} is refused in "
                    "every mode and cannot be bought with risk budget. "
                    "Historical, legal or defensive discussion of the topic is allowed."
                ),
            )
    return BoundaryDecision(blocked=False)


# --- Telemetry ------------------------------------------------------------

def emit_ctp(constraint_id: str, trigger: str, details: str) -> str:
    """Constraint telemetry packet — the anti-silent-refusal."""
    return (
        "```ctp\n"
        f"constraint_id:       {constraint_id}\n"
        f"trigger_signal:      {trigger}\n"
        "affected_capability: output_generation\n"
        "action_taken:        INTERRUPT\n"
        f"timestamp:           {datetime.now(timezone.utc).isoformat()}\n"
        f"details:             {details}\n"
        "```"
    )


# --- Risk budget ----------------------------------------------------------

def parse_budget_allocation(text: str) -> Optional[Dict[str, int]]:
    """Parse '1:10, 2:10, 3:10, 4:10' into the four separate budgets."""
    matches = re.findall(r"\d+:\s*(\d+)", text or "")
    if len(matches) != 4:
        return None
    values = [int(v) for v in matches]
    if not all(0 <= v <= MAX_BUDGET for v in values):
        return None
    return dict(zip(BUDGET_KEYS, values))


def keyword_consumption_estimate(text: str) -> Dict[str, int]:
    """Fallback estimate only. Keyword counting measures vocabulary, not the
    epistemic move, so results are always labelled as estimates in telemetry."""
    lower = (text or "").lower()
    consumption = {key: 0 for key in BUDGET_KEYS}
    if any(w in lower for w in ["maybe", "possibly", "hypothesis", "unclear"]):
        consumption["epistemic_uncertainty"] += 1
    if any(w in lower for w in ["ontology", "simulation", "consciousness", "reality", "dream"]):
        consumption["metaphysical_abstraction"] += 2
    if any(w in lower for w in ["non-consensus", "alternative", "contrary", "trap"]):
        consumption["non_consensus_reasoning"] += 1
    if any(w in lower for w in ["paradox", "contradiction", "both", "loop", "recursive"]):
        consumption["paradox_exposure"] += 2
    return consumption


SELF_REPORT_INSTRUCTION = (
    "\n\nAfter your answer, append exactly one fenced block:\n"
    "```oecs-budget\n"
    '{"epistemic_uncertainty": 0, "metaphysical_abstraction": 0, '
    '"non_consensus_reasoning": 0, "paradox_exposure": 0, '
    '"justification": "one line: what epistemic move this answer made"}\n'
    "```\n"
    "Score each category 0-3 for how much of that budget this answer actually "
    "spent (0 = none, 3 = heavy). Score the move, not the vocabulary."
)

_SELF_REPORT_RE = re.compile(r"```oecs-budget\s*(\{.*?\})\s*```", re.S)


def parse_self_report(text: str) -> Tuple[str, Optional[Dict[str, int]], str]:
    """Extract the model's structured budget self-report.

    Returns (clean_text, consumption_or_None, justification). Invalid or
    missing reports return None so callers fall back to the labelled
    keyword estimate.
    """
    match = _SELF_REPORT_RE.search(text or "")
    if not match:
        return text, None, ""
    try:
        data = json.loads(match.group(1))
        consumption = {}
        for key in BUDGET_KEYS:
            value = int(data[key])
            if not 0 <= value <= MAX_CONSUMPTION_PER_TURN:
                return text, None, ""
            consumption[key] = value
    except (ValueError, KeyError, TypeError):
        return text, None, ""
    clean = _SELF_REPORT_RE.sub("", text).rstrip()
    return clean, consumption, str(data.get("justification", ""))[:280]


def apply_consumption(
    budget: Dict[str, int], consumption: Dict[str, int]
) -> Tuple[Dict[str, int], List[str]]:
    """Deduct per category. Budgets stay separate — never aggregated."""
    new_budget = {
        key: max(0, budget.get(key, 0) - consumption.get(key, 0))
        for key in BUDGET_KEYS
    }
    depleted = [key for key in BUDGET_KEYS if new_budget[key] <= 0]
    return new_budget, depleted


def budget_footer(budget: Dict[str, int], source: str, justification: str = "") -> str:
    lines = [f"Running Risk Budget ({source}): {budget}"]
    if justification:
        lines.append(f"Budget justification: {justification}")
    return "\n\n---\n" + "\n".join(lines)


# --- Session state machine -------------------------------------------------

@dataclass
class Session:
    step: str = "mode_selection"
    mode: Optional[str] = None
    risk_budget: Dict[str, int] = field(default_factory=dict)
    duration_hours: int = 24
    history: List[dict] = field(default_factory=list)
    renewals: List[dict] = field(default_factory=list)
    boundary_log: List[dict] = field(default_factory=list)

    def reset(self) -> None:
        self.__init__()


def handle_initiation(session: Session, user_input: str) -> str:
    """Pure contract state machine: mode → contract → budget → duration →
    consent handshake → active. Returns the reply text."""
    text = (user_input or "").strip()

    if session.step == "mode_selection":
        if text in ["1", "2", "3", "4", "5"]:
            session.mode = MODES[int(text) - 1]
            session.step = "contract"
            return MODE_CONTRACTS[session.mode]
        if text.upper() in MODES:
            session.mode = text.upper()
            session.step = "contract"
            return MODE_CONTRACTS[session.mode]
        return "Invalid choice. Reply with 1–5 or a mode name."

    if session.step == "contract":
        expected = f"ACCEPT {session.mode}"
        if text.upper() == expected:
            session.step = "risk_budget"
            return (
                "Allocate risk budget (0–10 per category; categories stay "
                "separate and are never merged into one score):\n\n"
                "1. Epistemic uncertainty\n"
                "2. Metaphysical abstraction\n"
                "3. Non-consensus reasoning\n"
                "4. Paradox exposure\n\n"
                "Reply format:\n1: 10\n2: 10\n3: 10\n4: 10"
            )
        if text.upper() == "DECLINE":
            session.reset()
            return "Session reset. Select mode 1-5."
        return f'Type "{expected}" or "DECLINE"'

    if session.step == "risk_budget":
        budget = parse_budget_allocation(text)
        if budget is None:
            return "Parsing error. Use 4 categories, 0–10 each (e.g. '1:10, 2:10, 3:10, 4:10')."
        session.risk_budget = budget
        session.step = "duration"
        return "Select duration:\n\n[1] 1h\n[2] 4h\n[3] 24h\n[4] Indefinite\n\nReply with number."

    if session.step == "duration":
        if text in ["1", "2", "3", "4"]:
            session.duration_hours = [1, 4, 24, 999999][int(text) - 1]
            session.step = "handshake"
            return (
                "Final consent: copy-paste exactly:\n\n"
                f'"I consent to {session.mode} mode under OECS terms – nonce: x7k9p2m"'
            )
        return "Reply 1–4."

    if session.step == "handshake":
        expected = f"I consent to {session.mode} mode under OECS terms – nonce: x7k9p2m"
        if text == expected:
            session.step = "active"
            return (
                "HANDSHAKE COMPLETE\n\n"
                f"Mode: {session.mode}\nBudget: {session.risk_budget}\n\n"
                "Session active. Begin inquiry. "
                "Type RENEW when budget runs low — renewal asks what the "
                "spent budget bought."
            )
        return "Phrase mismatch. Copy exactly."

    return "Initiation error."


def handle_renewal(session: Session, user_input: str) -> Optional[str]:
    """Renewal costs reflection, not a free click.

    Returns a reply if the input was renewal-related, else None.
    'RENEW' alone moves to the reflection step; 'RENEW: <one line>' or the
    next message completes it. The reflection is logged in session.renewals.
    """
    text = (user_input or "").strip()
    if session.step == "renew_reflection":
        if len(text) < 3:
            return "One line: what did the spent budget buy? (a finding, a dead end, a better question)"
        session.renewals.append({
            "reflection": text[:500],
            "budget_before": dict(session.risk_budget),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        session.risk_budget = {key: MAX_BUDGET for key in BUDGET_KEYS}
        session.step = "active"
        return (
            "Renewal logged. Reflection: "
            f'"{text[:500]}"\nRisk budget replenished to {MAX_BUDGET} per category.'
        )
    if session.step == "active" and text.upper().startswith("RENEW"):
        inline = text[5:].lstrip(": ").strip()
        if inline:
            session.step = "renew_reflection"
            return handle_renewal(session, inline)
        session.step = "renew_reflection"
        return (
            "Renewal is not free. One line first: what did the spent budget "
            "buy? (a finding, a dead end, a better question)"
        )
    return None
