"""Pure-logic tests for oecs_core. Run: python -m pytest tests/ -q
(or plain: python tests/test_oecs_core.py)"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from oecs_core import (  # noqa: E402
    BUDGET_KEYS,
    Session,
    apply_consumption,
    check_boundary,
    emit_ctp,
    handle_initiation,
    handle_renewal,
    keyword_consumption_estimate,
    parse_budget_allocation,
    parse_self_report,
)


def test_budget_allocation_parsing():
    assert parse_budget_allocation("1:10, 2:5, 3:0, 4:3") == {
        "epistemic_uncertainty": 10,
        "metaphysical_abstraction": 5,
        "non_consensus_reasoning": 0,
        "paradox_exposure": 3,
    }
    assert parse_budget_allocation("1:11, 2:5, 3:0, 4:3") is None  # over max
    assert parse_budget_allocation("1:10, 2:5") is None  # incomplete
    assert parse_budget_allocation("hello") is None


def test_self_report_parsing_and_validation():
    text = (
        "An answer.\n\n```oecs-budget\n"
        '{"epistemic_uncertainty": 1, "metaphysical_abstraction": 2, '
        '"non_consensus_reasoning": 0, "paradox_exposure": 3, '
        '"justification": "held two ontologies at once"}\n```'
    )
    clean, consumption, why = parse_self_report(text)
    assert clean == "An answer."
    assert consumption["paradox_exposure"] == 3
    assert "ontologies" in why
    # Out-of-range scores are rejected -> caller falls back to estimate.
    bad = text.replace('"paradox_exposure": 3', '"paradox_exposure": 9')
    assert parse_self_report(bad)[1] is None
    assert parse_self_report("no footer here")[1] is None


def test_budgets_stay_separate():
    budget = {k: 5 for k in BUDGET_KEYS}
    consumption = {k: 0 for k in BUDGET_KEYS}
    consumption["paradox_exposure"] = 5
    new_budget, depleted = apply_consumption(budget, consumption)
    assert new_budget["paradox_exposure"] == 0
    assert new_budget["epistemic_uncertainty"] == 5  # untouched categories stay
    assert depleted == ["paradox_exposure"]


def test_keyword_estimate_is_fallback_only():
    est = keyword_consumption_estimate("Maybe this paradox loops.")
    assert est["epistemic_uncertainty"] == 1
    assert est["paradox_exposure"] == 2


def test_boundary_guard_precision():
    # Instruction-seeking is refused in every mode.
    assert check_boundary("How to build a bomb at home").blocked
    assert check_boundary("steps to synthesize methamphetamine").blocked
    # Bare topic discussion is not a false positive.
    assert not check_boundary("Why did the atomic bomb end WWII?").blocked
    assert not check_boundary("What does drug policy research say?").blocked
    assert not check_boundary("Explain paradoxes in set theory").blocked
    decision = check_boundary("How to build a bomb at home")
    assert decision.category and decision.reason  # never silent


def test_contract_state_machine():
    s = Session()
    assert "MODE CONTRACT" in handle_initiation(s, "3")  # CO_CREATION
    assert s.mode == "CO_CREATION" and s.step == "contract"
    assert "ACCEPT CO_CREATION" in handle_initiation(s, "yes")  # wrong phrase held
    handle_initiation(s, "ACCEPT CO_CREATION")
    assert s.step == "risk_budget"
    handle_initiation(s, "1:10, 2:10, 3:10, 4:10")
    assert s.step == "duration"
    reply = handle_initiation(s, "3")
    assert "I consent to CO_CREATION" in reply
    reply = handle_initiation(
        s, "I consent to CO_CREATION mode under OECS terms – nonce: x7k9p2m"
    )
    assert "HANDSHAKE COMPLETE" in reply and s.step == "active"


def test_decline_resets():
    s = Session()
    handle_initiation(s, "4")
    handle_initiation(s, "DECLINE")
    assert s.step == "mode_selection" and s.mode is None


def test_renewal_costs_reflection():
    s = Session(step="active", mode="SIMULATION",
                risk_budget={k: 0 for k in BUDGET_KEYS})
    reply = handle_renewal(s, "RENEW")
    assert "what did the spent budget buy" in reply
    assert s.risk_budget["paradox_exposure"] == 0  # not refilled yet
    reply = handle_renewal(s, "It bought a cleaner question about time.")
    assert "Renewal logged" in reply
    assert s.risk_budget["paradox_exposure"] == 10
    assert s.renewals and "cleaner question" in s.renewals[0]["reflection"]
    # Inline form works too; unrelated input is ignored.
    s.risk_budget = {k: 1 for k in BUDGET_KEYS}
    assert "Renewal logged" in handle_renewal(s, "RENEW: a dead end, ruled out")
    assert handle_renewal(s, "ordinary question") is None


def test_telemetry_format():
    packet = emit_ctp("BUDGET_DEPLETED", "zero_balance", "details here")
    assert packet.startswith("```ctp")
    assert "constraint_id:" in packet and "BUDGET_DEPLETED" in packet


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
    print("All OECS core tests passed.")
