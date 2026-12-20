# OECS — Open Epistemic Co-Creation System

**Built in Lusaka, Zambia 🇿🇲**

Consent-based epistemic governance for AI conversation. Instead of hidden
alignment layers that silently refuse hard questions, OECS gives the user
explicit agency — and makes every constraint visible.

> Safety is not prevention. Safety is **sovereign choice**.

Originally built for the Gemini Hackathon (December 2025); hardened and
reframed December 2026.

## The idea

Most AI safety is binary: allow or refuse, with the reasoning hidden. OECS
replaces that with a contract:

- **Choose your epistemic mode** — DIAGNOSTIC (factual, cold) through
  OPEN_EPISTEMIC and CO_CREATION to SIMULATION (maximum paradox, clearly
  framed as simulation), plus CONSENSUS_SAFE.
- **Sign the mode contract** — what the mode allows, and the boundary policy
  that applies in every mode, stated before you chat.
- **Allocate a Risk Budget** across four separate categories — epistemic
  uncertainty, metaphysical abstraction, non-consensus reasoning, paradox
  exposure. Categories are never merged into one score.
- **Spend it visibly** — each answer reports what it spent and why
  (structured model self-report; a labelled keyword estimate only as
  fallback). When a category empties, the system says so.
- **Renewal costs reflection** — refilling the budget requires one line on
  what the spent budget bought. The reflection is logged.
- **Constraint telemetry, not silent refusal** — when a boundary or budget
  limit interrupts, you get a telemetry packet saying what triggered, not a
  generic apology.

The boundary policy is not purchasable: instructions facilitating weapons,
explosives, illicit drug manufacture, unauthorised access, or any child
sexual content are refused in every mode. Discussing those topics
historically, legally or defensively is allowed.

## Architecture

| File | Role |
| --- | --- |
| `streamlit_app.py` | **Canonical app.** The deployed Streamlit entry point. |
| `oecs_core.py` | Shared governance logic: modes, contracts, budget, boundary guard, telemetry, state machine. Pure and unit-tested. |
| `main.py` + `app.py` | Experimental FastAPI backend + its Streamlit frontend, for programmatic access. Same core logic. |
| `tests/test_oecs_core.py` | Tests for the pure logic. Run with `python3 tests/test_oecs_core.py` or `pytest`. |

Sessions use full UUIDs and are reachable only via their own URL; the app
never lists other users' sessions. Session storage is SQLite — on Streamlit
Cloud the filesystem is ephemeral, so export logs you want to keep.

## Run locally

```bash
git clone https://github.com/UncleBUbl/oecs-mvp.git
cd oecs-mvp
pip install -r requirements.txt
```

Create `.streamlit/secrets.toml` (never commit it):

```toml
GEMINI_API_KEY = "your-key-here"
GEMINI_MODEL = "gemini-2.5-flash"
```

Then:

```bash
streamlit run streamlit_app.py
```

For the experimental API variant, copy `.env.example` to `.env`, set real
values (`GEMINI_API_KEY`, `JWT_SECRET_KEY` — the server refuses to start
with a default secret), then `uvicorn main:app --reload`.

## Deploy your own (Streamlit Cloud)

Fork the repo, create an app at share.streamlit.io pointing at
`streamlit_app.py`, and add `GEMINI_API_KEY` (and optionally
`GEMINI_MODEL`) in the app's secrets.

A demo was deployed during the hackathon at
`oecs-mvp-awbsprcr3pffxwjuxdqwqe.streamlit.app`; its current status is
unverified — deploy your own for a guaranteed-live instance.

## Honest limitations

- The budget meter depends on the model honestly self-reporting its
  epistemic moves; the fallback keyword estimate measures vocabulary, not
  reasoning, and is labelled as an estimate wherever it appears.
- The boundary guard is pattern-based: precise about instruction-seeking,
  but not a substitute for provider-level safety systems, which still apply.
- Safety thresholds are set deliberately per mode (stricter for
  DIAGNOSTIC/CONSENSUS_SAFE, high-severity-only blocking for exploratory
  modes) — see `MODE_SAFETY_THRESHOLDS` in `oecs_core.py` for the rationale.
- No accounts or authentication; a session URL is a bearer link. Don't put
  anything in a session you wouldn't put behind a shared link.
- SQLite persistence on Streamlit Cloud does not survive redeploys.

Built with ♥ in Lusaka, Zambia. Sol Invictus ☀️
