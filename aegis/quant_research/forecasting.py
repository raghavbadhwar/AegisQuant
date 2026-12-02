"""Offline, point-in-time comparison of simple return and volatility forecasts."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, timedelta
from itertools import groupby, pairwise
from statistics import fmean
from typing import Annotated, Literal, Self

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pydantic import (
    AwareDatetime,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    model_validator,
)

from aegis.contracts import canonical_sha256
from aegis.contracts._base import ContractModel, normalize_ticker
from aegis.quant_research.hashing import build_hashed
from aegis.research_lab.validation import interval_purged_walk_forward

_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_Price = Annotated[FiniteFloat, Field(gt=0)]
_Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_MIN_VOLATILITY_RETURNS = 2
_MOMENTUM_RETURNS = 20
_SESSION_ANNUALIZATION = 252


class _FrozenContract(ContractModel):
    model_config = ConfigDict(frozen=True)


class ForecastFeature(_FrozenContract):
    name: _Text
    value: FiniteFloat
    available_at: AwareDatetime
    evidence_id: _Text


class HistoricalDailyReturn(_FrozenContract):
    value: Annotated[FiniteFloat, Field(gt=-1)]
    session_end: AwareDatetime
    available_at: AwareDatetime
    evidence_id: _Text

    @model_validator(mode="after")
    def validate_availability(self) -> Self:
        if self.available_at < self.session_end:
            raise ValueError("a daily return cannot be available before its session ends")
        return self


class ForecastLabel(_FrozenContract):
    """Certified input clocks and prices for a forward horizon beginning at an eligible fill."""

    entry_at: AwareDatetime
    exit_at: AwareDatetime
    available_at: AwareDatetime
    asset_entry_price: _Price
    asset_session_closes: tuple[_Price, ...] = Field(min_length=1)
    benchmark_entry_price: _Price
    benchmark_exit_price: _Price
    evidence_ids: tuple[_Text, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_clocks(self) -> Self:
        if not self.entry_at < self.exit_at <= self.available_at:
            raise ValueError("a label must be available no earlier than its exit, after entry")
        return self

    @property
    def excess_return(self) -> float:
        asset_growth = self.asset_session_closes[-1] / self.asset_entry_price
        benchmark_growth = self.benchmark_exit_price / self.benchmark_entry_price
        return asset_growth - benchmark_growth

    @property
    def annualized_volatility(self) -> float:
        prices = (self.asset_entry_price, *self.asset_session_closes)
        variance = fmean((current / prior - 1.0) ** 2 for prior, current in pairwise(prices))
        return math.sqrt(variance * _SESSION_ANNUALIZATION)


class ForecastSample(_FrozenContract):
    ticker: _Text
    prediction_at: AwareDatetime
    features: tuple[ForecastFeature, ...]
    historical_daily_returns: tuple[HistoricalDailyReturn, ...]
    label: ForecastLabel | None = None

    @model_validator(mode="after")
    def validate_cutoffs(self) -> Self:
        if self.ticker != normalize_ticker(self.ticker):
            raise ValueError("sample ticker must use its normalized form")
        if len({feature.name for feature in self.features}) != len(self.features):
            raise ValueError("sample feature names must be unique")
        if any(feature.available_at > self.prediction_at for feature in self.features):
            raise ValueError("sample includes a feature unavailable at prediction time")
        returns = self.historical_daily_returns
        if any(item.available_at > self.prediction_at for item in returns):
            raise ValueError("sample includes a return unavailable at prediction time")
        if any(later.session_end <= earlier.session_end for earlier, later in pairwise(returns)):
            raise ValueError("historical return sessions must be strictly increasing")
        if self.label is not None and self.label.entry_at <= self.prediction_at:
            raise ValueError("the eligible label entry must follow the decision cutoff")
        return self


class ForecastEvaluationSpec(_FrozenContract):
    """One shared UTC decision cutoff per trading date from a point-in-time data producer."""

    schema_version: Literal["aegis-forecast-evaluation-v1"] = "aegis-forecast-evaluation-v1"
    dataset_id: _Text
    dataset_kind: Literal["public", "licensed", "synthetic", "illustrative"]
    benchmark_id: _Text
    evaluated_at: AwareDatetime
    feature_names: tuple[_Text, ...] = Field(min_length=1)
    samples: tuple[ForecastSample, ...] = Field(min_length=2)
    horizon_sessions: Annotated[int, Field(gt=0)] = 20
    minimum_train_dates: Annotated[int, Field(ge=2)] = 30
    n_splits: Annotated[int, Field(gt=0)] = 3
    embargo_days: Annotated[int, Field(ge=0, le=365)] = 1
    ridge_alpha: Annotated[FiniteFloat, Field(gt=0)] = 1.0
    volatility_decay: Annotated[FiniteFloat, Field(gt=0, lt=1)] = 0.94

    @model_validator(mode="after")
    def validate_sample(self) -> Self:
        if len(set(self.feature_names)) != len(self.feature_names):
            raise ValueError("evaluation feature names must be unique")
        required = set(self.feature_names)
        cutoffs = {row.prediction_at for row in self.samples}
        if len({cutoff.astimezone(UTC).date() for cutoff in cutoffs}) != len(cutoffs):
            raise ValueError("each UTC date must share a single decision cutoff")
        keys = {(row.prediction_at, row.ticker) for row in self.samples}
        if len(keys) != len(self.samples):
            raise ValueError("each ticker may appear once per decision cutoff")
        for row in self.samples:
            if row.prediction_at > self.evaluated_at:
                raise ValueError("decision cutoff follows evaluation cutoff")
            if any(feature.name not in required for feature in row.features):
                raise ValueError("sample contains a feature absent from the specification")
            if row.label and len(row.label.asset_session_closes) != self.horizon_sessions:
                raise ValueError("the label must have one close price per horizon session")
        return self


class ForecastEvaluationRow(_FrozenContract):
    ticker: _Text
    prediction_at: AwareDatetime
    feature_evidence_ids: tuple[_Text, ...]
    label_evidence_ids: tuple[_Text, ...]
    ridge_excess_return: FiniteFloat | None
    momentum_excess_return: FiniteFloat | None
    ewma_annualized_volatility: FiniteFloat | None
    rolling_annualized_volatility: FiniteFloat | None
    realized_excess_return: FiniteFloat | None
    realized_annualized_volatility: FiniteFloat | None
    label_status: Literal["mature", "pending", "missing"]


class ForecastFold(_FrozenContract):
    training_dates: tuple[AwareDatetime, ...]
    test_dates: tuple[AwareDatetime, ...]
    ridge_training_rows: int


class ForecastError(_FrozenContract):
    method: _Text
    matched_rows: int
    mae: FiniteFloat | None
    rmse: FiniteFloat | None
    mean_daily_rank_ic: FiniteFloat | None
    rank_ic_dates: int


class ForecastEvaluationReceipt(_FrozenContract):
    method_version: Literal["ridge-momentum-ewma-v1"] = "ridge-momentum-ewma-v1"
    dataset_id: _Text
    dataset_kind: Literal["public", "licensed", "synthetic", "illustrative"]
    benchmark_id: _Text
    evaluated_at: AwareDatetime
    feature_names: tuple[_Text, ...]
    horizon_sessions: int
    ridge_alpha: FiniteFloat
    volatility_decay: FiniteFloat
    input_hash: _Digest
    folds: tuple[ForecastFold, ...]
    rows: tuple[ForecastEvaluationRow, ...]
    return_metrics: tuple[ForecastError, ...]
    volatility_metrics: tuple[ForecastError, ...]
    return_abstentions: int
    momentum_abstentions: int
    volatility_abstentions: int
    missing_labels: int
    pending_labels: int
    content_hash: _Digest

    @model_validator(mode="after")
    def validate_digest(self) -> Self:
        if canonical_sha256(self.model_dump(exclude={"content_hash"})) != self.content_hash:
            raise ValueError("forecast evaluation receipt digest mismatch")
        return self


def _feature_vector(row: ForecastSample, names: tuple[str, ...]) -> tuple[float, ...] | None:
    if len(row.features) != len(names):
        return None
    by_name = {feature.name: feature.value for feature in row.features}
    return tuple(by_name[name] for name in names)


def _fit_ridge(
    features: Sequence[tuple[float, ...]],
    targets: Sequence[float],
    alpha: float,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], float]:
    design = np.asarray(features, dtype=np.float64)
    center = design.mean(axis=0)
    scale = design.std(axis=0)
    scale[scale == 0] = 1.0
    standardized = (design - center) / scale
    intercept = fmean(targets)
    lhs = standardized.T @ standardized + alpha * np.eye(design.shape[1])
    rhs = standardized.T @ (np.asarray(targets) - intercept)
    return center, scale, np.linalg.solve(lhs, rhs), intercept


def _volatility(values: tuple[float, ...], decay: float) -> tuple[float | None, float | None]:
    if len(values) < _MIN_VOLATILITY_RETURNS:
        return None, None
    squared = tuple(value**2 for value in values)
    variance = squared[0]
    for value in squared[1:]:
        variance = decay * variance + (1.0 - decay) * value
    return (
        math.sqrt(variance * _SESSION_ANNUALIZATION),
        math.sqrt(fmean(squared) * _SESSION_ANNUALIZATION),
    )


def _score(
    method: str,
    observations: Sequence[tuple[AwareDatetime, float, float]],
    *,
    rank: bool = False,
) -> ForecastError:
    errors = [predicted - actual for _, predicted, actual in observations]
    daily_ics: list[float] = []
    if rank:
        for _, group in groupby(observations, key=lambda item: item[0]):
            pairs = [(predicted, actual) for _, predicted, actual in group]
            if len(pairs) < 3:
                continue
            predicted, actual = zip(*pairs, strict=True)
            if len(set(predicted)) > 1 and len(set(actual)) > 1:
                predicted_ranks = pd.Series(predicted).rank(method="average")
                actual_ranks = pd.Series(actual).rank(method="average")
                daily_ics.append(float(predicted_ranks.corr(actual_ranks)))
    return ForecastError(
        method=method,
        matched_rows=len(errors),
        mae=fmean(abs(error) for error in errors) if errors else None,
        rmse=math.sqrt(fmean(error**2 for error in errors)) if errors else None,
        mean_daily_rank_ic=fmean(daily_ics) if daily_ics else None,
        rank_ic_dates=len(daily_ics),
    )


def _evaluate_row(
    row: ForecastSample,
    spec: ForecastEvaluationSpec,
    fit: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], float] | None,
) -> ForecastEvaluationRow:
    vector = _feature_vector(row, spec.feature_names)
    ridge = None
    if fit is not None and vector is not None:
        center, scale, weights, intercept = fit
        ridge = float((np.asarray(vector) - center) / scale @ weights + intercept)

    returns = tuple(item.value for item in row.historical_daily_returns[-_MOMENTUM_RETURNS:])
    momentum = None
    if len(returns) == _MOMENTUM_RETURNS:
        compounded = math.prod(1.0 + value for value in returns) - 1.0
        momentum = max(-0.25, min(0.25, compounded * 0.35))
    ewma, rolling = _volatility(returns, spec.volatility_decay)
    label = row.label
    mature = label is not None and label.available_at <= spec.evaluated_at
    return ForecastEvaluationRow(
        ticker=row.ticker,
        prediction_at=row.prediction_at,
        feature_evidence_ids=tuple(
            sorted(
                {
                    *(feature.evidence_id for feature in row.features),
                    *(
                        item.evidence_id
                        for item in row.historical_daily_returns[-_MOMENTUM_RETURNS:]
                    ),
                }
            )
        ),
        label_evidence_ids=label.evidence_ids if label is not None and mature else (),
        ridge_excess_return=ridge,
        momentum_excess_return=momentum,
        ewma_annualized_volatility=ewma,
        rolling_annualized_volatility=rolling,
        realized_excess_return=label.excess_return if label is not None and mature else None,
        realized_annualized_volatility=(
            label.annualized_volatility if label is not None and mature else None
        ),
        label_status="mature" if mature else "pending" if label is not None else "missing",
    )


def evaluate_forecasts(spec: ForecastEvaluationSpec) -> ForecastEvaluationReceipt:
    """Fit each ridge only on earlier date groups with known, non-overlapping labels."""
    samples = tuple(sorted(spec.samples, key=lambda row: (row.prediction_at, row.ticker)))
    dates_and_groups = tuple(
        (date, tuple(group)) for date, group in groupby(samples, key=lambda row: row.prediction_at)
    )
    dates = tuple(date for date, _ in dates_and_groups)
    # Decline all training rows on a decision date whose matured labels overlap a test date.
    group_label_ends = tuple(
        max(
            (
                row.label.available_at
                for row in group
                if row.label is not None and row.label.available_at <= spec.evaluated_at
            ),
            default=date,
        )
        for date, group in dates_and_groups
    )
    splits = interval_purged_walk_forward(
        dates,
        group_label_ends,
        spec.n_splits,
        minimum_train=spec.minimum_train_dates,
        embargo=timedelta(days=spec.embargo_days),
    )

    rows: list[ForecastEvaluationRow] = []
    folds: list[ForecastFold] = []
    for training, test in splits:
        train_features: list[tuple[float, ...]] = []
        train_targets: list[float] = []
        for index in training:
            for row in dates_and_groups[index][1]:
                vector = _feature_vector(row, spec.feature_names)
                if vector is not None and row.label and row.label.available_at < dates[test[0]]:
                    train_features.append(vector)
                    train_targets.append(row.label.excess_return)
        fit = (
            _fit_ridge(train_features, train_targets, spec.ridge_alpha)
            if len(train_targets) >= 2
            else None
        )
        folds.append(
            ForecastFold(
                training_dates=tuple(dates[index] for index in training),
                test_dates=tuple(dates[index] for index in test),
                ridge_training_rows=len(train_targets),
            )
        )
        for index in test:
            rows.extend(_evaluate_row(row, spec, fit) for row in dates_and_groups[index][1])

    return_sample = [
        (
            row.prediction_at,
            row.realized_excess_return,
            row.ridge_excess_return,
            row.momentum_excess_return,
        )
        for row in rows
        if row.realized_excess_return is not None
        and row.ridge_excess_return is not None
        and row.momentum_excess_return is not None
    ]
    volatility_sample = [
        (
            row.prediction_at,
            row.realized_annualized_volatility,
            row.ewma_annualized_volatility,
            row.rolling_annualized_volatility,
        )
        for row in rows
        if row.realized_annualized_volatility is not None
        and row.ewma_annualized_volatility is not None
        and row.rolling_annualized_volatility is not None
    ]
    return build_hashed(
        ForecastEvaluationReceipt,
        dataset_id=spec.dataset_id,
        dataset_kind=spec.dataset_kind,
        benchmark_id=spec.benchmark_id,
        evaluated_at=spec.evaluated_at,
        feature_names=spec.feature_names,
        horizon_sessions=spec.horizon_sessions,
        ridge_alpha=spec.ridge_alpha,
        volatility_decay=spec.volatility_decay,
        input_hash=canonical_sha256(spec.model_copy(update={"samples": samples})),
        folds=tuple(folds),
        rows=tuple(rows),
        return_metrics=(
            _score(
                "ridge",
                [(date, ridge, actual) for date, actual, ridge, _ in return_sample],
                rank=True,
            ),
            _score(
                "momentum",
                [(date, momentum, actual) for date, actual, _, momentum in return_sample],
                rank=True,
            ),
            _score("zero", [(date, 0.0, actual) for date, actual, _, _ in return_sample]),
        ),
        volatility_metrics=(
            _score("ewma", [(date, ewma, actual) for date, actual, ewma, _ in volatility_sample]),
            _score(
                "rolling",
                [(date, rolling, actual) for date, actual, _, rolling in volatility_sample],
            ),
        ),
        return_abstentions=sum(row.ridge_excess_return is None for row in rows),
        momentum_abstentions=sum(row.momentum_excess_return is None for row in rows),
        volatility_abstentions=sum(row.ewma_annualized_volatility is None for row in rows),
        missing_labels=sum(row.label_status == "missing" for row in rows),
        pending_labels=sum(row.label_status == "pending" for row in rows),
    )
