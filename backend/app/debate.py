from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from .models import AgentMessage
from .providers import LLMProvider
from .research_engine import ClaimDraft, research_engine
from .evidence import normalize_timestamp


PROMPT_VERSION = "debate-orchestrator-v2"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _envelope(
    role: str,
    payload: dict[str, Any],
    *,
    evidence_ids: list[str],
    prompt_version: str = PROMPT_VERSION,
    message_type: str = "debate_position",
) -> dict[str, Any]:
    claims = payload.get("claims") or []
    return {
        **payload,
        "role": role,
        "model": payload.get("model") or payload.get("provider") or "fixture-agent-provider",
        "provider": payload.get("provider") or payload.get("model") or "fixture-agent-provider",
        "prompt_version": prompt_version,
        "executed_at": utc_now().isoformat(),
        "message_type": message_type,
        "claims": claims,
        "evidence_ids": payload.get("evidence_ids") or evidence_ids,
        "confidence": float(payload.get("confidence", 0.0)),
        "counterarguments": payload.get("counterarguments") or ([payload["objection"]] if payload.get("objection") else []),
        "uncertainty": payload.get("uncertainty") or payload.get("objection") or "Evidence quality and provider mode remain explicit limitations.",
        "validation_results": payload.get("citation_receipts") or [],
    }


def validate_agent_assertions(db: Session, run_id: str, payload: dict[str, Any], *, as_of: datetime | None) -> dict[str, Any]:
    receipts: list[dict[str, Any]] = []
    for assertion in payload.get("claims", []):
        if not isinstance(assertion, dict):
            continue
        evidence_ids = assertion.get("evidence_ids") or payload.get("evidence_ids") or []
        source_date = assertion.get("source_date")
        if isinstance(source_date, str):
            source_date = datetime.fromisoformat(source_date.replace("Z", "+00:00"))
        validation = research_engine.validator.validate_claim(
            db,
            run_id,
            ClaimDraft(
                claim_text=str(assertion.get("claim_text", "")),
                claim_type=str(assertion.get("claim_type", "agent_assertion")),
                evidence_ids=[str(item) for item in evidence_ids],
                confidence=float(assertion.get("confidence", payload.get("confidence", 0.5))),
                source_date=normalize_timestamp(source_date) if source_date else None,
            ),
            as_of=as_of,
        )
        receipts.append(validation.model_dump(mode="json"))
    payload["citation_receipts"] = receipts
    payload["validation_results"] = receipts
    payload["rejected_claims"] = [receipt for receipt in receipts if receipt["status"] != "supported"]
    payload["supported_claims"] = [receipt for receipt in receipts if receipt["status"] == "supported"]
    return payload


def synthesize_judge(
    *,
    evidence_ids: list[str],
    market_snapshot: dict[str, Any],
    debate_messages: list[dict[str, Any]],
    llm_name: str,
) -> dict[str, Any]:
    """Build a Judge decision from validated receipts rather than averaged confidence."""

    receipts: list[dict[str, Any]] = []
    for message in debate_messages:
        receipts.extend(message.get("citation_receipts") or [])

    accepted = [item for item in receipts if item.get("status") == "supported"]
    rejected = [item for item in receipts if item.get("status") in {"unsupported", "invalid"}]
    conflicting = [item for item in receipts if item.get("status") == "conflicting"]
    freshness = str(market_snapshot.get("freshness") or "unknown")
    evidence_quality = "insufficient"
    verdict = "inconclusive"
    withhold_forecast = True
    confidence = 0.2

    if conflicting:
        evidence_quality = "conflicting"
        verdict = "inconclusive"
        confidence = 0.15
    elif len(accepted) >= 2 and not rejected:
        evidence_quality = "adequate_for_fixture_demo"
        verdict = "evidence_supported_but_synthetic"
        withhold_forecast = False
        confidence = 0.55
    elif accepted and rejected:
        evidence_quality = "mixed"
        verdict = "inconclusive"
        confidence = 0.25
    elif accepted:
        evidence_quality = "thin"
        verdict = "inconclusive"
        confidence = 0.22

    accepted_why = (
        f"{len(accepted)} assertion(s) were accepted because the citation validator found matching passages, numbers, research-run evidence IDs, and in-cutoff publication dates."
        if accepted
        else "No assertions were accepted: the validator did not find supporting passages inside the research cutoff."
    )
    rejected_why = (
        f"{len(rejected)} assertion(s) were rejected for missing evidence, unsupported wording, untrusted sources, or fabricated IDs."
        if rejected
        else "No assertions were rejected for invalid or unsupported evidence."
    )
    conflicting_why = (
        f"{len(conflicting)} assertion(s) were marked conflicting because supporting passages disagreed in polarity."
        if conflicting
        else "No polarity conflicts were detected among supported passages."
    )
    insufficient_why = (
        "The Judge withholds a live-quality forecast because evidence is thin, mixed, conflicting, or fixture-only."
        if withhold_forecast
        else "A measurable fixture forecast may be published only after this evidence gate; it remains synthetic."
    )

    return {
        "role": "judge",
        "model": llm_name,
        "provider": llm_name,
        "prompt_version": PROMPT_VERSION,
        "executed_at": utc_now().isoformat(),
        "stance": verdict,
        "verdict": verdict,
        "withhold_forecast": withhold_forecast,
        "confidence": confidence,
        "decision_rule": "Do not average specialist confidence. Accept a claim only with a supported citation receipt, reject unverified or out-of-cutoff evidence, and return inconclusive when evidence is mixed, conflicting, or insufficient.",
        "synthesis": (
            f"The Judge reviewed {len(debate_messages)} specialist messages and {len(receipts)} citation receipts against {len(evidence_ids)} evidence passages. "
            f"Evidence quality is {evidence_quality}. {accepted_why} {rejected_why} {conflicting_why} {insufficient_why}"
        ),
        "disagreement_summary": "Bull argues for a constructive fixture path, Bear argues that monitored sector demand is not persistence, Skeptic tests provenance, and rebuttals must still pass citation validation.",
        "evidence_accepted": accepted_why,
        "evidence_rejected": rejected_why,
        "evidence_conflicting": conflicting_why,
        "evidence_insufficient": insufficient_why,
        "confidence_limitations": [
            "Fixture-only evidence unless a live provider is verified",
            "Judge confidence is an evidence-quality statement, not an average of Bull/Bear/Skeptic scores",
            "Any published probability is synthetic until live providers are verified",
        ],
        "uncertainty": f"Market snapshot freshness is {freshness}. Live corroboration is unverified.",
        "counterarguments": ["A stronger contrary filing or verified negative catalyst would reverse a constructive reading."],
        "evidence_ids": evidence_ids,
        "market_snapshot": market_snapshot,
        "claims": [
            {
                "claim_text": "The company reported a stable operating trend in the illustrative period.",
                "claim_type": "judge_evidence",
                "evidence_ids": evidence_ids[:1],
                "confidence": 0.55,
            },
            {
                "claim_text": "Sector demand remains a monitored variable.",
                "claim_type": "judge_evidence",
                "evidence_ids": evidence_ids[1:2],
                "confidence": 0.45,
            },
        ],
    }


class DebateOrchestrator:
    """Structured Research → Bull/Bear → Skeptic → rebuttals → Judge flow."""

    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def run(
        self,
        db: Session,
        run_id: str,
        *,
        agent_context: dict[str, Any],
        evidence_ids: list[str],
        as_of: datetime | None,
        market_snapshot: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        sequence = 0
        stored: list[dict[str, Any]] = []

        def persist(role: str, message_type: str, payload: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal sequence
            raw = self.llm.complete(role, {**agent_context, **(extra or {})}, evidence_ids)
            wrapped = _envelope(role, raw, evidence_ids=evidence_ids, message_type=message_type)
            wrapped = validate_agent_assertions(db, run_id, wrapped, as_of=as_of)
            db.add(AgentMessage(research_run_id=run_id, agent_role=role, message_type=message_type, sequence_no=sequence, content_json=wrapped))
            sequence += 1
            stored.append(wrapped)
            return wrapped

        persist("research", "evidence_packet", {})
        persist("bull", "debate_position", {})
        persist("bear", "debate_position", {})
        skeptic = persist("skeptic", "audit", {})
        persist("bull_rebuttal", "rebuttal", {}, extra={"prior_skeptic": skeptic})
        persist("bear_rebuttal", "rebuttal", {}, extra={"prior_skeptic": skeptic})

        judge_payload = synthesize_judge(
            evidence_ids=evidence_ids,
            market_snapshot=market_snapshot,
            debate_messages=stored,
            llm_name=self.llm.name,
        )
        judge_payload = validate_agent_assertions(db, run_id, judge_payload, as_of=as_of)
        db.add(AgentMessage(research_run_id=run_id, agent_role="judge", message_type="synthesis", sequence_no=99, content_json=judge_payload))
        return stored, judge_payload
