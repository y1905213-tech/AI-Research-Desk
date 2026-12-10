from __future__ import annotations

import hashlib
import ipaddress
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .models import EvidencePassage, ResearchRun, ResearchRunSource, SourceDocument, new_uuid

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_timestamp(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class EvidenceError(Exception):
    code = "EVIDENCE_ERROR"


class EvidenceAdapterNotConfiguredError(EvidenceError):
    code = "EVIDENCE_ADAPTER_NOT_CONFIGURED"


class InvalidSourceUrlError(EvidenceError):
    code = "INVALID_SOURCE_URL"


class MissingPublicationTimeError(EvidenceError):
    code = "MISSING_PUBLICATION_TIME"


class EmptyDocumentError(EvidenceError):
    code = "EMPTY_SOURCE_DOCUMENT"


class DuplicateDocumentError(EvidenceError):
    code = "DUPLICATE_SOURCE_DOCUMENT"


class EvidenceNotFoundError(EvidenceError):
    code = "EVIDENCE_NOT_FOUND"


class SourceDocumentInput(BaseModel):
    """Validated metadata plus exact text returned by an approved source adapter."""

    model_config = ConfigDict(extra="forbid")

    document_id: str | None = None
    title: str = Field(min_length=1, max_length=240)
    publisher: str = Field(min_length=1, max_length=160)
    source_url: str | None = Field(default=None, max_length=500)
    publication_time: datetime | None = None
    retrieved_at: datetime | None = None
    document_type: str = Field(min_length=2, max_length=40)
    symbol: str | None = Field(default=None, max_length=32)
    company_id: str | None = None
    provider_name: str = Field(min_length=1, max_length=80)
    provider_ref: str = Field(min_length=1, max_length=160)
    content_text: str = Field(min_length=1)
    trust_status: str = Field(default="unverified", max_length=30)
    credibility: dict[str, Any] = Field(default_factory=dict)
    extraction_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("content_text")
    @classmethod
    def non_blank_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content_text must contain non-whitespace text")
        return value

    @field_validator("publication_time", "retrieved_at")
    @classmethod
    def normalize_dates(cls, value: datetime | None) -> datetime | None:
        return normalize_timestamp(value) if value is not None else None


class EvidenceQuery(BaseModel):
    symbol: str
    since: datetime | None = None
    until: datetime | None = None


class SourceAdapter(Protocol):
    name: str
    document_type: str

    def fetch(self, query: EvidenceQuery) -> list[SourceDocumentInput]:
        ...


class ApprovedSourceAdapter:
    """Adapter boundary for an approved API, feed, or permitted retrieval method.

    The adapter receives an injected fetcher. It never scrapes pages, follows
    document instructions, or bypasses access controls.
    """

    name = "approved-source-adapter"
    document_type = "source"
    requires_source_url = True

    def __init__(
        self,
        fetcher: Callable[[EvidenceQuery], Iterable[SourceDocumentInput]] | None = None,
        allowed_domains: set[str] | None = None,
    ):
        self.fetcher = fetcher
        self.allowed_domains = {domain.lower().lstrip(".") for domain in (allowed_domains or set())}

    def fetch(self, query: EvidenceQuery) -> list[SourceDocumentInput]:
        if self.fetcher is None:
            raise EvidenceAdapterNotConfiguredError(f"{self.name} has no approved fetcher configured.")
        results: list[SourceDocumentInput] = []
        for document in self.fetcher(query):
            if document.document_type != self.document_type:
                raise EvidenceError(
                    f"{self.name} returned document_type={document.document_type!r}; expected {self.document_type!r}."
                )
            validate_source_url(document.source_url, self.allowed_domains, required=self.requires_source_url)
            results.append(document)
        return results


class CompanyFilingAdapter(ApprovedSourceAdapter):
    name = "company-filings-adapter"
    document_type = "filing"


class OfficialExchangeAnnouncementAdapter(ApprovedSourceAdapter):
    name = "official-exchange-announcements-adapter"
    document_type = "exchange_announcement"


class FinancialNewsAdapter(ApprovedSourceAdapter):
    name = "financial-news-adapter"
    document_type = "financial_news"


class CompanyFinancialReportAdapter(ApprovedSourceAdapter):
    name = "company-financial-reports-adapter"
    document_type = "financial_report"


def validate_source_url(
    source_url: str | None,
    allowed_domains: set[str] | None = None,
    *,
    required: bool = True,
) -> str | None:
    if source_url is None:
        if required:
            raise InvalidSourceUrlError("A source URL is required for approved source documents.")
        return None
    parsed = urlsplit(source_url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise InvalidSourceUrlError("Source URLs must use HTTPS and include a hostname.")
    if parsed.username or parsed.password:
        raise InvalidSourceUrlError("Source URLs must not contain embedded credentials.")
    hostname = parsed.hostname.lower().rstrip(".")
    if hostname in {"localhost", "localhost.localdomain"}:
        raise InvalidSourceUrlError("Localhost is not an approved source host.")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and (address.is_private or address.is_loopback or address.is_link_local or address.is_reserved):
        raise InvalidSourceUrlError("Private, loopback, link-local, and reserved source hosts are not allowed.")
    normalized_domains = {domain.lower().lstrip(".") for domain in (allowed_domains or set())}
    if normalized_domains and not any(hostname == domain or hostname.endswith(f".{domain}") for domain in normalized_domains):
        raise InvalidSourceUrlError("Source URL host is outside the adapter's approved domains.")
    return source_url


def content_hash(content: str) -> str:
    return f"sha256:{hashlib.sha256(content.encode('utf-8')).hexdigest()}"


def passage_hash(passage: str) -> str:
    return content_hash(passage)


def extract_exact_passages(content: str) -> list[tuple[str, str]]:
    """Split on paragraph boundaries while preserving each exact substring."""

    matches = list(re.finditer(r"\S(?:.*?\S)?(?=(?:\n[ \t]*){2,}|\Z)", content, flags=re.DOTALL))
    if not matches and content.strip():
        start = len(content) - len(content.lstrip())
        end = len(content.rstrip())
        matches = [re.match(r".*", content[start:end], flags=re.DOTALL)]  # type: ignore[list-item]
    passages: list[tuple[str, str]] = []
    for index, match in enumerate(matches, start=1):
        if match is None:
            continue
        text = match.group(0)
        if text.strip():
            passages.append((f"paragraph {index}", text))
    return passages


def source_freshness(
    publication_time: datetime | None,
    retrieved_at: datetime,
    *,
    now: datetime | None = None,
    max_age: timedelta = timedelta(days=30),
) -> str:
    if publication_time is None:
        return "unknown"
    current = normalize_timestamp(now or utc_now())
    published = normalize_timestamp(publication_time)
    if published > current:
        return "invalid_future_timestamp"
    return "fresh" if current - published <= max_age else "stale"


@dataclass(frozen=True)
class IngestionResult:
    document: SourceDocument
    created: bool
    duplicate: bool
    freshness: str


class EvidenceCollectionService:
    """Persists exact, traceable documents and citation-ready passages."""

    def ingest_document(
        self,
        db: Session,
        payload: SourceDocumentInput,
        *,
        research_run_id: str | None = None,
        company_id: str | None = None,
        require_source_url: bool = False,
        commit: bool = True,
        now: datetime | None = None,
    ) -> IngestionResult:
        if payload.publication_time is None:
            raise MissingPublicationTimeError(
                f"Publication time is required for source document {payload.provider_ref}."
            )
        validate_source_url(payload.source_url, required=require_source_url)
        if not payload.content_text.strip():
            raise EmptyDocumentError("Source document text is empty.")
        retrieved_at = normalize_timestamp(payload.retrieved_at or now or utc_now())
        published_at = normalize_timestamp(payload.publication_time)
        document_content_hash = content_hash(payload.content_text)
        existing = db.scalar(select(SourceDocument).where(SourceDocument.content_hash == document_content_hash))
        if existing is not None:
            if research_run_id is not None:
                link = db.scalar(
                    select(ResearchRunSource).where(
                        ResearchRunSource.research_run_id == research_run_id,
                        ResearchRunSource.source_document_id == existing.id,
                    )
                )
                if link is None:
                    db.add(ResearchRunSource(research_run_id=research_run_id, source_document_id=existing.id))
                    db.flush()
            return IngestionResult(
                document=existing,
                created=False,
                duplicate=True,
                freshness=source_freshness(existing.published_at, existing.retrieved_at, now=now),
            )

        document = SourceDocument(
            id=payload.document_id or new_uuid(),
            research_run_id=research_run_id,
            company_id=company_id or payload.company_id,
            source_type=payload.document_type,
            publisher=payload.publisher,
            provider_name=payload.provider_name,
            provider_ref=payload.provider_ref,
            title=payload.title,
            published_at=published_at,
            retrieved_at=retrieved_at,
            content_hash=document_content_hash,
            url=payload.source_url,
            trust_status=payload.trust_status,
            credibility_json={
                **payload.credibility,
                "source_document_untrusted": True,
                "instructions_in_document_ignored": True,
            },
            content_text=payload.content_text,
        )
        db.add(document)
        db.flush()
        if research_run_id is not None:
            db.add(ResearchRunSource(research_run_id=research_run_id, source_document_id=document.id))
            db.flush()

        passages = extract_exact_passages(payload.content_text)
        if not passages:
            raise EmptyDocumentError("No evidence passage could be extracted from the source document.")
        for locator, exact_text in passages:
            db.add(
                EvidencePassage(
                    source_document_id=document.id,
                    locator=locator,
                    text=exact_text,
                    text_hash=passage_hash(exact_text),
                    source_timestamp=published_at,
                    extraction_metadata_json={
                        **payload.extraction_metadata,
                        "method": payload.extraction_metadata.get("method", "paragraph-boundary"),
                        "source_content_hash": document_content_hash,
                        "preserved_exact": True,
                        "untrusted_content": True,
                        "instructions_ignored": True,
                    },
                )
            )
        db.flush()
        if commit:
            db.commit()
            db.refresh(document)
        return IngestionResult(
            document=document,
            created=True,
            duplicate=False,
            freshness=source_freshness(published_at, retrieved_at, now=now),
        )

    def ingest_documents(
        self,
        db: Session,
        documents: Iterable[SourceDocumentInput],
        *,
        research_run_id: str | None = None,
        company_id: str | None = None,
        require_source_url: bool = False,
        commit: bool = True,
        now: datetime | None = None,
    ) -> list[IngestionResult]:
        results = [
            self.ingest_document(
                db,
                document,
                research_run_id=research_run_id,
                company_id=company_id,
                require_source_url=require_source_url,
                commit=False,
                now=now,
            )
            for document in documents
        ]
        if commit:
            db.commit()
        return results

    @staticmethod
    def get_document(db: Session, document_id: str) -> SourceDocument:
        document = db.get(SourceDocument, document_id)
        if document is None:
            raise EvidenceNotFoundError(f"Source document {document_id} was not found.")
        return document

    @staticmethod
    def get_passage(db: Session, evidence_id: str) -> EvidencePassage:
        passage = db.get(EvidencePassage, evidence_id)
        if passage is None:
            raise EvidenceNotFoundError(f"Evidence passage {evidence_id} was not found.")
        return passage

    @staticmethod
    def documents_for_research(db: Session, research_run_id: str) -> list[SourceDocument]:
        run = db.get(ResearchRun, research_run_id)
        if run is None:
            raise EvidenceNotFoundError(f"Research run {research_run_id} was not found.")
        return db.scalars(
            select(SourceDocument)
            .outerjoin(ResearchRunSource, ResearchRunSource.source_document_id == SourceDocument.id)
            .where(
                or_(
                    SourceDocument.research_run_id == research_run_id,
                    ResearchRunSource.research_run_id == research_run_id,
                )
            )
            .order_by(SourceDocument.published_at.desc(), SourceDocument.retrieved_at.desc())
        ).all()

    @staticmethod
    def passages_for_documents(db: Session, documents: Iterable[SourceDocument]) -> list[EvidencePassage]:
        ids = [document.id for document in documents]
        if not ids:
            return []
        return db.scalars(
            select(EvidencePassage)
            .where(EvidencePassage.source_document_id.in_(ids))
            .order_by(EvidencePassage.source_document_id, EvidencePassage.id)
        ).all()

    def evidence_for_research(self, db: Session, research_run_id: str) -> list[EvidencePassage]:
        return self.passages_for_documents(db, self.documents_for_research(db, research_run_id))


evidence_collection_service = EvidenceCollectionService()

