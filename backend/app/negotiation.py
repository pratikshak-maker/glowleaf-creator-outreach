"""Deterministic negotiation engine (pure functions, no I/O).

The AI classification is an *input*; every commercial decision is made here.
Hard invariant: no offer or agreed fee ever exceeds max_fee.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .classifier import Classification

# Public statuses
PENDING, CONFIRMED, DECLINED, NO_RESPONSE, ESCALATED = "PENDING", "CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED"
TERMINAL_STATUSES = {CONFIRMED, DECLINED, NO_RESPONSE, ESCALATED}

# Internal stages (what we are waiting on)
INVITED = "INVITED"
OFFER_PENDING = "OFFER_PENDING"              # we agreed to their fee (<= max) — awaiting explicit yes
MAX_COUNTERED = "MAX_COUNTERED"              # we offered max once — final
CLARIFICATION_REQUESTED = "CLARIFICATION_REQUESTED"
CLOSED = "CLOSED"
AWAITING_STAGES = {INVITED, OFFER_PENDING, MAX_COUNTERED, CLARIFICATION_REQUESTED}

# Email actions the orchestrator should perform
EMAIL_NONE = None
EMAIL_CONFIRMATION = "CONFIRMATION"
EMAIL_OFFER_CONFIRM = "OFFER_CONFIRM"        # "we can do ₹X — please confirm"
EMAIL_MAX_COUNTER = "MAX_COUNTER"            # "our maximum approved budget is ₹X"
EMAIL_REJECTION = "REJECTION"                # polite no after max counter rejected
EMAIL_CLARIFICATION = "CLARIFICATION"
EMAIL_DECLINE_ACK = "DECLINE_ACK"            # thanks-anyway note after a decline
EMAIL_ESCALATION_ACK = "ESCALATION_ACK"      # creator: "we're checking with the team"
EMAIL_UNCLEAR_CLOSE = "UNCLEAR_CLOSE"        # second unclear -> closed


@dataclass(frozen=True)
class InvitationState:
    standard_fee: int
    max_fee: int
    current_offer: int
    stage: str
    status: str
    clarification_count: int = 0
    max_counter_sent: bool = False


@dataclass(frozen=True)
class Decision:
    rule: str                     # e.g. "A", "B", "C-counter"
    decision: str                 # human readable
    status: str
    stage: str
    current_offer: Optional[int]
    agreed_fee: Optional[int] = None
    email: Optional[str] = None
    escalate: bool = False
    escalation_reason: Optional[str] = None
    opt_out: bool = False
    clarification_count: Optional[int] = None
    max_counter_sent: Optional[bool] = None
    decline_reason: Optional[str] = None


def _effective_intent(c: Classification, min_conf: float) -> str:
    if c.opt_out or c.intent == "OPT_OUT":
        return "OPT_OUT"
    if c.exclusivity_requested or c.intent == "EXCLUSIVITY_REQUEST":
        return "EXCLUSIVITY_REQUEST"
    if c.ad_usage_rights_requested or c.intent == "PAID_AD_USAGE_REQUEST":
        return "PAID_AD_USAGE_REQUEST"
    if c.other_special_request or c.intent == "OTHER_SPECIAL_REQUEST":
        return "OTHER_SPECIAL_REQUEST"
    if c.confidence < min_conf:
        return "UNCLEAR"
    if c.intent == "DECLINE":
        return "DECLINE"
    if c.intent == "COUNTEROFFER":
        return "COUNTEROFFER" if c.requested_fee is not None else "UNCLEAR"
    if c.intent == "ACCEPT":
        if not c.accepts_current_offer:
            return "UNCLEAR"
        return "ACCEPT"
    return "UNCLEAR"


def decide(state: InvitationState, c: Classification, min_confidence: float = 0.6) -> Decision:
    """Apply rules A–J to one classified creator reply."""
    assert state.max_fee >= state.standard_fee > 0, "invalid fee configuration"
    intent = _effective_intent(c, min_confidence)
    offer = state.current_offer

    # RULE J — opt-out overrides everything.
    if intent == "OPT_OUT":
        return Decision("J", "Creator opted out; do_not_contact set, no further emails.", DECLINED, CLOSED,
                        offer, opt_out=True, decline_reason="OPT_OUT")

    # RULES E/F/G — special requests: neither agree nor reject; escalate.
    if intent in ("EXCLUSIVITY_REQUEST", "PAID_AD_USAGE_REQUEST", "OTHER_SPECIAL_REQUEST"):
        rule = {"EXCLUSIVITY_REQUEST": "E", "PAID_AD_USAGE_REQUEST": "F", "OTHER_SPECIAL_REQUEST": "G"}[intent]
        reason = {
            "E": "Creator requested exclusivity terms, which the brief does not specify.",
            "F": "Creator requested paid-ad usage / content reuse rights, which the brief does not specify.",
            "G": f"Creator requested a condition not covered by the brief: {c.other_special_request or c.reason}",
        }[rule]
        return Decision(rule, "Escalated to manager — no commitment made.", ESCALATED, CLOSED, offer,
                        email=EMAIL_ESCALATION_ACK, escalate=True, escalation_reason=reason)

    # RULE D — decline.
    if intent == "DECLINE":
        return Decision("D", "Creator declined.", DECLINED, CLOSED, offer, email=EMAIL_DECLINE_ACK,
                        decline_reason=c.reason[:300] if c.reason else "Creator declined")

    # RULE H — unclear: ask once, then treat as no.
    if intent == "UNCLEAR":
        if state.clarification_count < 1:
            return Decision("H-ask", "Reply unclear; asked for clarification (once).", PENDING,
                            CLARIFICATION_REQUESTED, offer, email=EMAIL_CLARIFICATION, clarification_count=1)
        return Decision("H-decline", "Second unclear reply; treated as a decline.", DECLINED, CLOSED, offer,
                        email=EMAIL_UNCLEAR_CLOSE, decline_reason="Reply remained unclear after one clarification")

    # Acceptance of the fee currently on offer (rules A, B-confirm, C-accept).
    if intent == "ACCEPT" or (intent == "COUNTEROFFER" and c.requested_fee == offer and c.accepts_current_offer):
        agreed = min(offer, state.max_fee)  # belt and braces
        rule = {MAX_COUNTERED: "C-accept", OFFER_PENDING: "B-confirm"}.get(state.stage, "A")
        return Decision(rule, f"Creator explicitly accepted ₹{agreed:,}.", CONFIRMED, CLOSED, agreed,
                        agreed_fee=agreed, email=EMAIL_CONFIRMATION)

    # Counteroffer with a specific fee.
    req = int(c.requested_fee)  # type: ignore[arg-type]
    if req == offer:
        # Restated the offered amount without a clear yes: ask them to confirm it.
        return Decision("B-offer", f"Creator named the current offer ₹{req:,}; asked for explicit confirmation.",
                        PENDING, OFFER_PENDING, req, email=EMAIL_OFFER_CONFIRM)
    if req <= state.max_fee:
        if state.stage == MAX_COUNTERED and req > offer:
            # cannot happen when offer == max, kept for safety
            req = offer
        # RULE B — within approved ceiling: agree in principle, require explicit confirmation.
        return Decision("B-offer", f"Requested ₹{req:,} is within the approved maximum; offered it, awaiting "
                        "explicit confirmation.", PENDING, OFFER_PENDING, req, email=EMAIL_OFFER_CONFIRM)
    # RULE C — above the maximum.
    if not state.max_counter_sent:
        return Decision("C-counter", f"Requested ₹{req:,} exceeds the approved maximum; countered once with "
                        f"₹{state.max_fee:,} (final).", PENDING, MAX_COUNTERED, state.max_fee,
                        email=EMAIL_MAX_COUNTER, max_counter_sent=True)
    return Decision("C-reject", f"Creator still wants ₹{req:,} after the final maximum offer; politely declined.",
                    DECLINED, CLOSED, state.max_fee, email=EMAIL_REJECTION,
                    decline_reason=f"Asked ₹{req:,}, above approved maximum ₹{state.max_fee:,}")


def check_invariants(state: InvitationState, d: Decision) -> None:
    """Raise if a decision would breach the approved budget. Called before persisting."""
    if d.current_offer is not None and d.current_offer > state.max_fee:
        raise ValueError(f"Offer {d.current_offer} exceeds max_fee {state.max_fee}")
    if d.agreed_fee is not None and d.agreed_fee > state.max_fee:
        raise ValueError(f"Agreed fee {d.agreed_fee} exceeds max_fee {state.max_fee}")
    if d.status == CONFIRMED and d.agreed_fee is None:
        raise ValueError("CONFIRMED without an agreed fee")
