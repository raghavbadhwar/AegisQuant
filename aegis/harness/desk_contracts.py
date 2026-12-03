"""Point-in-time inputs and quoted observations for the model-assisted research desk."""

from __future__ import annotations

import hashlib
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

ShortText = Annotated[str, StringConstraints(min_length=1, max_length=600)]
SourceId = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class _DeskContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DeskEvidence(_DeskContract):
    source_id: SourceId
    available_at: AwareDatetime
    text: Annotated[str, StringConstraints(min_length=1, max_length=3000)]
    content_hash: Digest
    source_url: Annotated[str, StringConstraints(max_length=1500)] | None = None

    @model_validator(mode="after")
    def verify_excerpt(self) -> DeskEvidence:
        if not self.source_id.strip() or not self.text.strip():
            raise ValueError("Evidence requires an ID and excerpt.")
        if hashlib.sha256(self.text.encode("utf-8")).hexdigest() != self.content_hash:
            raise ValueError("Evidence excerpt hash does not match its text.")
        return self


class DeskPacket(_DeskContract):
    question: ShortText
    as_of: AwareDatetime
    dataset_kind: Literal["synthetic", "archived", "user_provided"]
    evidence: Annotated[tuple[DeskEvidence, ...], Field(max_length=32)]

    @model_validator(mode="after")
    def verify_collection(self) -> DeskPacket:
        if not self.question.strip():
            raise ValueError("A non-empty research question is required.")
        if len({item.source_id for item in self.evidence}) != len(self.evidence):
            raise ValueError("Evidence IDs must be unique within a packet.")
        byte_count = sum(len(item.text.encode("utf-8")) for item in self.evidence)
        if byte_count > 32000:
            raise ValueError("Evidence excerpts exceed the desk's 32,000-byte request budget.")
        return self

    def eligible(self) -> tuple[DeskEvidence, ...]:
        return tuple(item for item in self.evidence if item.available_at <= self.as_of)


class DeskCitation(_DeskContract):
    source_id: SourceId
    quote: ShortText


class DeskFinding(_DeskContract):
    text: ShortText
    citations: Annotated[tuple[DeskCitation, ...], Field(min_length=1, max_length=4)]

    @model_validator(mode="after")
    def verify_observation(self) -> DeskFinding:
        if not self.text.strip() or not any(
            self.text in citation.quote for citation in self.citations
        ):
            raise ValueError("Finding text must be a verbatim substring of a cited quote.")
        pairs = {(item.source_id, item.quote) for item in self.citations}
        if len(pairs) != len(self.citations):
            raise ValueError("Repeated citations are not allowed.")
        return self


class DeskAnswer(_DeskContract):
    status: Literal["answered", "abstained"]
    findings: Annotated[tuple[DeskFinding, ...], Field(max_length=6)] = ()
    reason: ShortText | None = None

    @model_validator(mode="after")
    def verify_status(self) -> DeskAnswer:
        if self.status == "answered" and (not self.findings or self.reason is not None):
            raise ValueError("An answered result must have findings and no abstention reason.")
        if self.status == "abstained" and (self.findings or not (self.reason or "").strip()):
            raise ValueError("An abstention must have a reason and no findings.")
        if len({item.text for item in self.findings}) != len(self.findings):
            raise ValueError("Repeated findings are not allowed.")
        return self


class DeskReview(_DeskContract):
    accepted: StrictBool
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


def verify_desk_answer(packet: DeskPacket, answer: DeskAnswer) -> None:
    """Check exact quote membership against eligible evidence, with no fuzzy matching."""
    eligible = {item.source_id: item.text for item in packet.eligible()}
    for finding in answer.findings:
        for citation in finding.citations:
            excerpt = eligible.get(citation.source_id)
            if not citation.quote.strip() or excerpt is None or citation.quote not in excerpt:
                raise ValueError("A finding quotes a missing, ineligible or mismatched source.")
