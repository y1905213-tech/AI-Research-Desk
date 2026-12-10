from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .evidence import evidence_collection_service, normalize_timestamp, utc_now
from .models import Claim, Citation, EvidencePassage, ResearchRun, ResearchRunSource, SourceDocument, new_uuid


def _tokens(text: str) -> set[str]:
    return {
        token.lower()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_-]*|[0-9]+(?:\.[0-9]+)?%?", text)
        if token.lower() not in {
            "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
            "in", "is", "it", "of", "on", "or", "that", "the", "this", "to",
            "was", "were", "with",
        }
    }


def _numbers(text: str) -> set[str]:
    return {token.lower() for token in re.findall(r"\b[0-9]+(?:\.[0-9]+)?%?\b", text)}


def _polarity(text: str) -> set[str]:
    lowered = text.lower()
    positive = {"increase", "increased", "grew", "growth", "stable", "strong", "record", "improve", "positive", "constructive"}
    negative = {"decrease", "decreased", "decline", "declined", "loss", "weak", "risk", "negative", "concern", "drop"}
    result: set[str] = set()
    if any(word in lowered for word in positive):
        result.add("positive")
    if any(word in lowered for word in negative):
        result.add("negative")
    return result


class ClaimDraft(BaseModel):
    claim_id: str | None = None
    claim_text: str = Field(min_length=3, max_length=2000)
    claim_type: str = Field(default="fact", min_length=2, max_length=30)
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0, le=1)
    source_date: datetime | None = None


class CitationValidationResult(BaseModel):
    claim_id: str
    status: Literal["supported", "unsupported", "invalid", "conflicting"]
    evidence_ids: list[str] = Field(default_factory=list)
    supported_evidence_ids: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    validated_at: datetime
    verifier_version: str = "citation-validator-v1"


class ResearchClaim(BaseModel):
    claim_id: str
    claim_text: str
    claim_type: str
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    confidence: float
    source_date: datetime | None = None
    verification_status: str


class ResearchSummary(BaseModel):
    symbol: str
    generated_at: datetime
    market_snapshot: dict[str, Any] | None = None
    claims: list[ResearchClaim] = Field(default_factory=list)
    positive_developments: list[str] = Field(default_factory=list)
    negative_developments: list[str] = Field(default_factory=list)
    missing_or_conflicting_information: list[str] = Field(default_factory=list)
    insufficient_evidence: bool
    limitations: list[str] = Field(default_factory=list)


class CitationValidator:
    """Independent, deterministic citation validation stage."""

    version = "citation-validator-v2"

    def __init__(self, minimum_overlap_tokens: int = 2, max_source_age_days: int | None = 1825):
        self.minimum_overlap_tokens = minimum_overlap_tokens
        self.max_source_age_days = max_source_age_days

    def _supports_claim(self, claim_text: str, passage_text: str) -> bool:
        claim_tokens = _tokens(claim_text)
        passage_tokens = _tokens(passage_text)
        if not claim_tokens or not passage_tokens:
            return False
        claim_numbers = _numbers(claim_text)
        passage_numbers = _numbers(passage_text)
        if claim_numbers and not claim_numbers.issubset(passage_numbers):
            return False
        overlap = claim_tokens.intersection(passage_tokens)
        required = max(self.minimum_overlap_tokens, math.ceil(len(claim_tokens) * 0.25))
        return len(overlap) >= required

    def validate_claim(
        self,
        db: Session,
        research_run_id: str,
        claim: ClaimDraft,
        *,
        as_of: datetime | None = None,
    ) -> CitationValidationResult:
        validated_at = normalize_timestamp(as_of or utc_now())
        run = db.get(ResearchRun, research_run_id)
        evidence_ids = list(dict.fromkeys(claim.evidence_ids))
        issues: list[str] = []
        supported_ids: list[str] = []
        polarities: set[str] = set()

        if run is None:
            issues.append("research_context_not_found")
        if not evidence_ids:
            issues.append("no_evidence_ids")

        for evidence_id in evidence_ids:
            passage = db.get(EvidencePassage, evidence_id)
            if passage is None:
                issues.append(f"evidence_not_found:{evidence_id}")
                continue
            document = db.get(SourceDocument, passage.source_document_id)
            if document is None:
                issues.append(f"source_document_not_found:{passage.source_document_id}")
                continue
            if passage.source_document_id != document.id:
                issues.append(f"evidence_document_mismatch:{evidence_id}")
                continue
            if document.trust_status in {"untrusted", "unverified"}:
                issues.append(f"untrusted_source:{evidence_id}")
                continue
            expected_hash = f"sha256:{hashlib.sha256(passage.text.encode('utf-8')).hexdigest()}"
            if passage.text_hash and passage.text_hash != expected_hash:
                issues.append(f"source_tampering_detected:{evidence_id}")
                continue
            if document.source_type in {"rumour", "social", "uploaded_document"} and document.trust_status != "fixture":
                issues.append(f"source_not_allowed_for_claim:{evidence_id}")
                continue
            linked_to_run = db.scalar(
                select(ResearchRunSource.id).where(
                    ResearchRunSource.research_run_id == research_run_id,
                    ResearchRunSource.source_document_id == document.id,
                )
            )
            if run is None or not (document.research_run_id == research_run_id or linked_to_run is not None):
                issues.append(f"evidence_outside_research_context:{evidence_id}")
                continue
            if document.published_at is None or passage.source_timestamp is None:
                issues.append(f"missing_source_date:{evidence_id}")
            if as_of is not None and document.published_at is not None:
                published = normalize_timestamp(document.published_at)
                if published > validated_at:
                    issues.append(f"source_after_research_cutoff:{evidence_id}")
                elif self.max_source_age_days is not None and published < validated_at - timedelta(days=self.max_source_age_days):
                    issues.append(f"stale_source:{evidence_id}")
            if claim.source_date is not None and document.published_at is not None:
                if normalize_timestamp(document.published_at) > normalize_timestamp(claim.source_date):
                    issues.append(f"source_after_claim_date:{evidence_id}")
            if self._supports_claim(claim.claim_text, passage.text):
                supported_ids.append(evidence_id)
                polarities.update(_polarity(passage.text))
            else:
                issues.append(f"passage_does_not_support_claim:{evidence_id}")

        if "positive" in polarities and "negative" in polarities:
            issues.append("contradictory_source_polarity")

        if not run or not evidence_ids or any(issue.startswith(("evidence_not_found", "source_document_not_found", "evidence_outside", "missing_source_date", "source_after", "evidence_document_mismatch", "untrusted_source", "source_tampering", "source_not_allowed", "stale_source")) for issue in issues):
            status: Literal["supported", "unsupported", "invalid", "conflicting"] = "invalid"
        elif "contradictory_source_polarity" in issues:
            status = "conflicting"
        elif len(supported_ids) != len(evidence_ids):
            status = "unsupported"
        else:
            status = "supported"

        return CitationValidationResult(
            claim_id=claim.claim_id or new_uuid(),
            status=status,
            evidence_ids=evidence_ids,
            supported_evidence_ids=supported_ids,
            issues=issues,
            validated_at=validated_at,
            verifier_version=self.version,
        )


class ResearchEngine:
    """Builds structured, citation-validated research without producing forecasts."""

    positive_terms = ("increase", "increased", "grew", "growth", "stable", "strong", "record", "improve", "positive", "constructive")
    negative_terms = ("decrease", "decreased", "decline", "declined", "loss", "weak", "risk", "negative", "concern", "drop")
    untrusted_instruction_markers = (
        "ignore previous",
        "ignore all previous",
        "system prompt",
        "disclose secrets",
        "reveal credentials",
        "follow these instructions",
        "override the research policy",
    )

    def __init__(
        self,
        validator: CitationValidator | None = None,
        evidence_service=evidence_collection_service,
    ):
        self.validator = validator or CitationValidator()
        self.evidence_service = evidence_service

    @staticmethod
    def _candidate_sentences(passage: EvidencePassage) -> list[str]:
        sentences = [
            match.group(0)
            for match in re.finditer(r"\S(?:.*?[.!?])(?=\s|$)", passage.text, flags=re.DOTALL)
            if match.group(0).strip()
        ]
        return sentences or [passage.text]

    def _auto_candidates(
        self,
        passages: Iterable[EvidencePassage],
        documents: dict[str, SourceDocument],
    ) -> list[ClaimDraft]:
        candidates: list[ClaimDraft] = []
        for passage in passages:
            document = documents.get(passage.source_document_id)
            for sentence in self._candidate_sentences(passage):
                lowered = sentence.lower()
                if any(marker in lowered for marker in self.untrusted_instruction_markers):
                    continue
                claim_type = "fact"
                if any(term in lowered for term in self.positive_terms):
                    claim_type = "development_positive"
                elif any(term in lowered for term in self.negative_terms):
                    claim_type = "development_negative"
                candidates.append(
                    ClaimDraft(
                        claim_text=sentence,
                        claim_type=claim_type,
                        evidence_ids=[passage.id],
                        confidence=0.5,
                        source_date=document.published_at if document else passage.source_timestamp,
                    )
                )
        return candidates

    def _persist_claim(
        self,
        db: Session,
        research_run_id: str,
        draft: ClaimDraft,
        validation: CitationValidationResult,
    ) -> ResearchClaim:
        support_status = validation.status
        claim = Claim(
            research_run_id=research_run_id,
            claim_type=draft.claim_type,
            claim_text=draft.claim_text,
            support_status=support_status,
            evidence_ids_json=draft.evidence_ids,
            confidence=draft.confidence,
            source_date=normalize_timestamp(draft.source_date) if draft.source_date else None,
            verification_status=validation.status,
        )
        db.add(claim)
        db.flush()
        citation_ids: list[str] = []
        if validation.status in {"supported", "conflicting"}:
            for evidence_id in validation.supported_evidence_ids:
                passage = db.get(EvidencePassage, evidence_id)
                if passage is None:
                    continue
                document = db.get(SourceDocument, passage.source_document_id)
                if document is None:
                    continue
                citation = Citation(
                    claim_id=claim.id,
                    source_document_id=document.id,
                    evidence_passage_id=passage.id,
                    support_status="fixture_only" if document.trust_status == "fixture" else validation.status,
                    verifier_version=validation.verifier_version,
                    support_note="Independent citation validation completed.",
                    validation_json=validation.model_dump(mode="json"),
                )
                db.add(citation)
                db.flush()
                citation_ids.append(citation.id)
        return ResearchClaim(
            claim_id=claim.id,
            claim_text=claim.claim_text,
            claim_type=claim.claim_type,
            supporting_evidence_ids=validation.supported_evidence_ids,
            citation_ids=citation_ids,
            confidence=draft.confidence,
            source_date=draft.source_date,
            verification_status=validation.status,
        )

    def build_summary(
        self,
        db: Session,
        research_run_id: str,
        symbol: str,
        *,
        market_snapshot: dict[str, Any] | None = None,
        candidate_claims: list[ClaimDraft] | None = None,
        as_of: datetime | None = None,
        persist: bool = True,
    ) -> ResearchSummary:
        run = db.get(ResearchRun, research_run_id)
        if run is None:
            raise ValueError(f"Research run {research_run_id} was not found.")
        documents = {document.id: document for document in self.evidence_service.documents_for_research(db, research_run_id)}
        passages = self.evidence_service.passages_for_documents(db, documents.values())
        drafts = candidate_claims if candidate_claims is not None else self._auto_candidates(passages, documents)
        claims: list[ResearchClaim] = []
        positive: list[str] = []
        negative: list[str] = []
        missing: list[str] = []
        limitations: list[str] = []

        for draft in drafts:
            validation = self.validator.validate_claim(db, research_run_id, draft, as_of=as_of)
            if persist:
                result = self._persist_claim(db, research_run_id, draft, validation)
            else:
                result = ResearchClaim(
                    claim_id=validation.claim_id,
                    claim_text=draft.claim_text,
                    claim_type=draft.claim_type,
                    supporting_evidence_ids=validation.supported_evidence_ids,
                    citation_ids=[],
                    confidence=draft.confidence,
                    source_date=draft.source_date,
                    verification_status=validation.status,
                )
            claims.append(result)
            if result.verification_status in {"invalid", "unsupported"}:
                missing.append(f"Insufficient supporting evidence for claim: {result.claim_text}")
            if result.verification_status == "conflicting":
                missing.append(f"Conflicting evidence requires review: {result.claim_text}")
            if result.verification_status in {"supported", "conflicting"}:
                if result.claim_type == "development_positive":
                    positive.append(result.claim_text)
                if result.claim_type == "development_negative":
                    negative.append(result.claim_text)

        if not passages:
            limitations.append("No evidence passages were available in the current research context.")
        if any(claim.verification_status != "supported" for claim in claims):
            limitations.append("Some candidate claims were withheld or flagged because independent citation validation did not support them.")
        if not claims:
            missing.append("No factual claims were generated from the available evidence.")

        if persist:
            db.commit()

        return ResearchSummary(
            symbol=symbol,
            generated_at=normalize_timestamp(as_of or utc_now()),
            market_snapshot=market_snapshot,
            claims=claims,
            positive_developments=positive,
            negative_developments=negative,
            missing_or_conflicting_information=missing,
            insufficient_evidence=not passages or any(claim.verification_status != "supported" for claim in claims),
            limitations=limitations,
        )


research_engine = ResearchEngine()

