"""Versioned, replayable controls around desk answers."""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from aegis.contracts import canonical_sha256
from aegis.harness.desk_contracts import DeskAnswer, DeskCitation, DeskFinding, DeskPacket, Digest

_SENTENCE = re.compile(r"(?<=[!?])\s+|(?<=\.)\s+|\n+")
_NUMBER = r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?"
_AMOUNT = re.compile(rf"(?<![\w,.])(?:-?\$\s*{_NUMBER}|-?{_NUMBER}\s+USD)\b")
MAX_CONFLICT_CONTEXTS = 32


class DeskPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal["aegis-desk-policy-v1"] = "aegis-desk-policy-v1"
    abstain_on_amount_conflict: StrictBool = False
    cite_matching_sources: StrictBool = False
    conflict_contexts: Annotated[tuple[Digest, ...], Field(max_length=MAX_CONFLICT_CONTEXTS)] = ()


def _amount_context(excerpt: str) -> tuple[Digest, Decimal] | None:
    matches = tuple(_AMOUNT.finditer(excerpt))
    if len(matches) != 1:
        return None
    match = matches[0]
    amount = match.group().replace("$", "").replace(",", "").removesuffix("USD")
    amount = "".join(amount.split())
    return canonical_sha256((excerpt[: match.start()], excerpt[match.end() :])), Decimal(amount)


def _sentences(packet: DeskPacket) -> dict[str, set[str]]:
    sentences: dict[str, set[str]] = defaultdict(set)
    for source in packet.eligible():
        for excerpt in _SENTENCE.split(source.text):
            sentences[excerpt.strip()].add(source.source_id)
    return sentences


def _conflicts(sentences: dict[str, set[str]], answer: DeskAnswer) -> set[Digest]:
    amounts: dict[Digest, set[Decimal]] = defaultdict(set)
    for excerpt in sentences:
        parsed = _amount_context(excerpt)
        if parsed is not None:
            context, amount = parsed
            amounts[context].add(amount)
    conflicts = set()
    for finding in answer.findings:
        parsed = _amount_context(finding.text)
        if parsed is not None and finding.text in sentences and len(amounts[parsed[0]]) > 1:
            conflicts.add(parsed[0])
    return conflicts


def desk_conflict_contexts(packet: DeskPacket, answer: DeskAnswer) -> set[Digest]:
    """Identify exact, point-in-time contexts for narrowly scoped candidate controls."""
    return _conflicts(_sentences(packet), answer)


def apply_desk_policy(packet: DeskPacket, answer: DeskAnswer, policy: DeskPolicy) -> DeskAnswer:
    """Apply bounded controls to an already grounded and model-reviewed answer."""
    if answer.status == "abstained" or not (
        policy.abstain_on_amount_conflict
        or policy.cite_matching_sources
        or policy.conflict_contexts
    ):
        return answer

    sentences = _sentences(packet)
    if policy.abstain_on_amount_conflict or policy.conflict_contexts:
        conflicts = _conflicts(sentences, answer)
        if conflicts and (
            policy.abstain_on_amount_conflict or conflicts.intersection(policy.conflict_contexts)
        ):
            return DeskAnswer(
                status="abstained",
                reason="Eligible sources report different monetary amounts in the same context.",
            )
    if not policy.cite_matching_sources:
        return answer
    findings = []
    for finding in answer.findings:
        citations = list(finding.citations)
        present = {citation.source_id for citation in citations}
        for source_id in sorted(sentences.get(finding.text, set()) - present):
            if len(citations) == 4:
                break
            citations.append(DeskCitation(source_id=source_id, quote=finding.text))
        findings.append(DeskFinding(text=finding.text, citations=tuple(citations)))
    return DeskAnswer(status="answered", findings=tuple(findings))
