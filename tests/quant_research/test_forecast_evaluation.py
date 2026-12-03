from __future__ import annotations

import math
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from aegis.quant_research.forecasting import (
    ForecastEvaluationReceipt,
    ForecastEvaluationSpec,
    ForecastSample,
    evaluate_forecasts,
)
from apps.forecast_evaluation import demo_forecast_spec, main


@pytest.fixture(scope="module")
def spec() -> ForecastEvaluationSpec:
    return demo_forecast_spec()


def _replace_sample(
    spec: ForecastEvaluationSpec, original: ForecastSample, replacement: ForecastSample
) -> ForecastEvaluationSpec:
    return spec.model_copy(
        update={"samples": tuple(replacement if row is original else row for row in spec.samples)}
    )


def test_offline_evaluation_is_reproducible_and_uses_matched_rows(
    spec: ForecastEvaluationSpec,
) -> None:
    result = evaluate_forecasts(spec)
    reordered = spec.model_copy(update={"samples": spec.samples[::-1]})
    assert result == evaluate_forecasts(reordered)
    assert result == ForecastEvaluationReceipt.model_validate_json(result.model_dump_json())
    invalid = result.model_dump_json().replace(result.content_hash, "0" * 64)
    with pytest.raises(ValidationError, match="digest mismatch"):
        ForecastEvaluationReceipt.model_validate_json(invalid)

    assert result.dataset_kind == "illustrative"
    assert result.return_abstentions == result.volatility_abstentions == 0
    assert result.missing_labels == result.pending_labels == 0
    assert len(result.rows) == 72
    assert {item.matched_rows for item in result.return_metrics} == {72}
    assert {item.matched_rows for item in result.volatility_metrics} == {72}
    assert result.return_metrics[0].mean_daily_rank_ic == pytest.approx(1)
    ridge_rmse = result.return_metrics[0].rmse
    baseline_rmse = result.return_metrics[2].rmse
    assert ridge_rmse is not None and baseline_rmse is not None and ridge_rmse < baseline_rmse

    first_fold = result.folds[0]
    assert max(first_fold.training_dates) < min(first_fold.test_dates)
    assert all(
        row.label and row.label.available_at < min(first_fold.test_dates)
        for row in spec.samples
        if row.prediction_at in first_fold.training_dates
    )


def test_heldout_label_cannot_change_its_fold_and_pending_labels_are_unscored(
    spec: ForecastEvaluationSpec,
) -> None:
    baseline = evaluate_forecasts(spec)
    first_clock = baseline.folds[0].test_dates[0]
    sample = next(row for row in spec.samples if row.prediction_at == first_clock)
    assert sample.label is not None
    two_x = tuple(price * 2 for price in sample.label.asset_session_closes)
    changed_label = sample.label.model_copy(update={"asset_session_closes": two_x})
    changed = evaluate_forecasts(
        _replace_sample(spec, sample, sample.model_copy(update={"label": changed_label}))
    )
    assert changed.input_hash != baseline.input_hash
    assert changed.rows[0].ridge_excess_return == baseline.rows[0].ridge_excess_return
    assert changed.rows[0].realized_excess_return != baseline.rows[0].realized_excess_return

    late = sample.label.model_copy(update={"available_at": spec.evaluated_at + timedelta(days=1)})
    receipt = evaluate_forecasts(
        _replace_sample(spec, sample, sample.model_copy(update={"label": late, "features": ()}))
    )
    assert receipt.rows[0].label_status == "pending"
    assert receipt.rows[0].label_evidence_ids == ()
    assert receipt.rows[0].realized_excess_return is None
    assert receipt.rows[0].ridge_excess_return is None
    assert receipt.pending_labels == receipt.return_abstentions == 1
    assert {item.matched_rows for item in receipt.return_metrics} == {71}


def test_strict_clocks_and_hand_computed_volatility(spec: ForecastEvaluationSpec) -> None:
    sample = spec.samples[0]
    future = sample.features[0].model_copy(
        update={
            "available_at": sample.prediction_at + timedelta(seconds=1),
        }
    )
    with pytest.raises(ValidationError, match="feature unavailable"):
        ForecastSample.model_validate(sample.model_dump() | {"features": (future,)})

    baseline = evaluate_forecasts(spec)
    sample = next(
        row for row in spec.samples if row.prediction_at == baseline.rows[0].prediction_at
    )
    first_return, second_return = sample.historical_daily_returns[-2:]
    short_history = (
        first_return.model_copy(update={"value": 0.01}),
        second_return.model_copy(update={"value": -0.02}),
    )
    result = evaluate_forecasts(
        _replace_sample(
            spec,
            sample,
            sample.model_copy(
                update={
                    "historical_daily_returns": short_history,
                }
            ),
        )
    )
    first = result.rows[0]
    expected = math.sqrt(
        252 * (spec.volatility_decay * 0.01**2 + (1 - spec.volatility_decay) * 0.02**2)
    )
    assert first.ewma_annualized_volatility == pytest.approx(expected)
    assert first.momentum_excess_return is None
    assert result.momentum_abstentions == 1
    assert {metric.matched_rows for metric in result.return_metrics} == {71}
    assert {metric.matched_rows for metric in result.volatility_metrics} == {72}


def test_cli_reads_manifest_and_writes_verified_receipt(
    spec: ForecastEvaluationSpec, tmp_path: Path
) -> None:
    manifest, output = tmp_path / "manifest.json", tmp_path / "receipt.json"
    manifest.write_text(spec.model_dump_json(), encoding="utf-8")
    main([str(manifest), "--out", str(output)])
    assert ForecastEvaluationReceipt.model_validate_json(output.read_bytes()) == evaluate_forecasts(
        spec
    )
