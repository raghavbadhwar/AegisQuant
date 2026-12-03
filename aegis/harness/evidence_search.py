"""Point-in-time keyword evidence search and reproducible recall measurement."""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import date
from statistics import fmean
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from aegis.contracts import EvidenceRecord

KEYWORD_SEARCH_VERSION = "sqlite-fts5-bm25-v1"
_WORD = re.compile(r"[^\W_]+")


class EvidenceSearchScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    workspace_id: str = Field(min_length=1)
    issuer_id: str = Field(min_length=1)
    as_of: AwareDatetime
    period_end: date | None = None
    mode: Literal["historical", "replay", "live_research"] = "historical"


class EvidencePassage(BaseModel):
    """A source excerpt bound by the caller to an authorized workspace and period."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    workspace_id: str = Field(min_length=1)
    evidence: EvidenceRecord
    text: str = Field(min_length=1)
    period_end: date | None = None


def _eligible(
    scope: EvidenceSearchScope, passages: Iterable[EvidencePassage]
) -> dict[str, EvidencePassage]:
    eligible: dict[str, EvidencePassage] = {}
    for passage in passages:
        record = passage.evidence
        if (
            scope.workspace_id != passage.workspace_id
            or scope.issuer_id not in record.entity_ids
            or record.available_at > scope.as_of
            or (scope.period_end is not None and passage.period_end != scope.period_end)
            or record.injection_flags
            or (scope.mode != "live_research" and not record.historical_safe)
            or (scope.mode == "live_research" and record.retrieved_at > scope.as_of)
        ):
            continue
        if record.evidence_id in eligible and eligible[record.evidence_id] != passage:
            raise ValueError(f"conflicting evidence passage {record.evidence_id}")
        eligible[record.evidence_id] = passage
    return eligible


def _match_expression(question: str, limit: int) -> str:
    if not 1 <= limit <= 100:
        raise ValueError("evidence result limit must be between 1 and 100")
    if len(question) > 4_096:
        raise ValueError("evidence question exceeds 4096 characters")
    tokens = tuple(dict.fromkeys(_WORD.findall(question.casefold())))
    if len(tokens) > 64:
        raise ValueError("evidence question exceeds 64 distinct terms")
    return " OR ".join(f'"{token}"' for token in tokens)


@contextmanager
def _keyword_index(eligible: dict[str, EvidencePassage]) -> Iterator[sqlite3.Connection]:
    # Only eligible rows enter the corpus, including BM25's term statistics.
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute(
            "CREATE VIRTUAL TABLE passages USING fts5(evidence_id UNINDEXED, passage_text)"
        )
        conn.executemany(
            "INSERT INTO passages VALUES (?, ?)",
            ((evidence_id, passage.text) for evidence_id, passage in eligible.items()),
        )
        yield conn


def _rank(conn: sqlite3.Connection, match: str, limit: int) -> tuple[str, ...]:
    if not match:
        return ()
    rows = conn.execute(
        "SELECT evidence_id FROM passages WHERE passages MATCH ? "
        "ORDER BY bm25(passages), evidence_id COLLATE BINARY LIMIT ?",
        (match, limit),
    )
    return tuple(str(evidence_id) for (evidence_id,) in rows)


def search_evidence(
    question: str,
    scope: EvidenceSearchScope,
    passages: Iterable[EvidencePassage],
    *,
    limit: int = 5,
) -> tuple[EvidencePassage, ...]:
    """Return attributable keyword matches from an already authorized source collection."""
    match = _match_expression(question, limit)
    if not match:
        return ()
    eligible = _eligible(scope, passages)
    if not eligible:
        return ()
    with _keyword_index(eligible) as conn:
        return tuple(eligible[evidence_id] for evidence_id in _rank(conn, match, limit))


class LabeledEvidenceQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    question: str = Field(min_length=1, max_length=4_096)
    scope: EvidenceSearchScope
    relevant_evidence_ids: frozenset[str] = Field(min_length=1)


class EvidenceSearchEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: str = KEYWORD_SEARCH_VERSION
    cutoff_rank: int
    question_count: int
    recall: float
    no_result_count: int


def evaluate_keyword_search(
    questions: Sequence[LabeledEvidenceQuestion],
    passages: Sequence[EvidencePassage],
    *,
    limit: int = 5,
) -> EvidenceSearchEvaluation:
    """Report macro recall at the chosen rank on caller-supplied annotations."""
    if not questions:
        raise ValueError("search evaluation requires labeled questions")
    by_scope: dict[EvidenceSearchScope, list[LabeledEvidenceQuestion]] = defaultdict(list)
    for case in questions:
        by_scope[case.scope].append(case)
    recalls: list[float] = []
    no_results = 0
    for scope, cases in by_scope.items():
        eligible = _eligible(scope, passages)
        with _keyword_index(eligible) as conn:
            for case in cases:
                labeled = case.relevant_evidence_ids
                if not labeled.issubset(eligible):
                    raise ValueError("search labels must refer to eligible evidence")
                hits = _rank(conn, _match_expression(case.question, limit), limit)
                no_results += not hits
                recalls.append(len(labeled.intersection(hits)) / len(labeled))
    return EvidenceSearchEvaluation(
        cutoff_rank=limit,
        question_count=len(questions),
        recall=fmean(recalls),
        no_result_count=no_results,
    )
