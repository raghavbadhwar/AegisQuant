from datetime import UTC, date, datetime, timedelta

import pytest

from aegis.contracts import EvidenceRecord
from aegis.harness.evidence_search import (
    EvidencePassage,
    EvidenceSearchScope,
    LabeledEvidenceQuestion,
    evaluate_keyword_search,
    search_evidence,
)

AS_OF = datetime(2025, 5, 8, tzinfo=UTC)
PERIOD = date(2025, 3, 31)


def _passage(
    evidence_id: str,
    text: str,
    *,
    workspace: str = "desk-a",
    issuer: str = "issuer-a",
    period: date = PERIOD,
    available: datetime = AS_OF,
    retrieved: datetime | None = None,
    historical_safe: bool = True,
    flags: list[str] | None = None,
) -> EvidencePassage:
    return EvidencePassage(
        workspace_id=workspace,
        period_end=period,
        text=text,
        evidence=EvidenceRecord(
            evidence_id=evidence_id,
            source_id="test-source",
            content_hash="3" * 64,
            raw_uri="fixture://report",
            entity_ids=[issuer],
            document_type="10-Q",
            available_at=available,
            retrieved_at=retrieved or available,
            source_quality=1.0,
            extraction_confidence=1.0,
            historical_safe=historical_safe,
            injection_flags=flags or [],
            parser_version="fixture-v1",
            extractor_version="fixture-v1",
        ),
    )


def test_keyword_ranking_excludes_ineligible_passages_from_fts_corpus() -> None:
    scope = EvidenceSearchScope(
        workspace_id="desk-a", issuer_id="issuer-a", as_of=AS_OF, period_end=PERIOD
    )
    text = "gross margin declined"
    passages = (
        _passage("second", text),
        _passage("first", text),
        _passage("future", text, available=AS_OF + timedelta(days=1)),
        _passage("private", text, workspace="desk-b"),
        _passage("foreign", text, issuer="issuer-b"),
        _passage("wrong-period", text, period=date(2024, 3, 31)),
        _passage("unsafe", text, historical_safe=False),
        _passage("flagged", text, flags=["prompt-injection"]),
    )

    assert search_evidence('"gross margin" OR *', scope, passages) == (
        passages[1],
        passages[0],
    )
    assert search_evidence("unmatched", scope, passages) == ()


def test_live_search_and_labels_use_document_eligibility() -> None:
    scope = EvidenceSearchScope(
        workspace_id="desk-a", issuer_id="issuer-a", as_of=AS_OF, mode="live_research"
    )
    passages = (
        _passage("inventory", "inventory inventory inventory"),
        _passage("receivables", "inventory and trade receivables"),
        _passage("not-ingested", "inventory", retrieved=AS_OF + timedelta(seconds=1)),
    )
    cases = (
        LabeledEvidenceQuestion(
            question="inventory",
            scope=scope,
            relevant_evidence_ids=frozenset({"inventory", "receivables"}),
        ),
        LabeledEvidenceQuestion(
            question="trade receivables",
            scope=scope,
            relevant_evidence_ids=frozenset({"receivables"}),
        ),
    )

    result = evaluate_keyword_search(cases, passages, limit=1)
    assert result.recall == 0.75
    assert result.question_count == 2
    assert result.no_result_count == 0
    assert result.cutoff_rank == 1

    with pytest.raises(ValueError, match="eligible evidence"):
        evaluate_keyword_search(
            [cases[0].model_copy(update={"relevant_evidence_ids": frozenset({"not-ingested"})})],
            passages,
        )
