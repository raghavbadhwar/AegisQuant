"""Run the offline forecast comparison on a local JSON manifest or illustrative sample."""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from aegis.quant_research.forecasting import (
    ForecastEvaluationSpec,
    ForecastFeature,
    ForecastLabel,
    ForecastSample,
    HistoricalDailyReturn,
    evaluate_forecasts,
)


def demo_forecast_spec() -> ForecastEvaluationSpec:
    """Generate an illustrative sample with a reproducible, known feature relationship."""
    start = datetime(2025, 1, 1, 21, tzinfo=UTC)
    samples: list[ForecastSample] = []
    for index in range(20, 50):
        decision = start + timedelta(days=index)
        for offset, ticker in enumerate(("DEMOA", "DEMOB", "DEMOC", "DEMOD")):
            feature = float(offset - 1) + math.sin(index * 0.6)
            excess = feature * 0.012 + math.sin(index + offset) * 0.004
            history = tuple(
                HistoricalDailyReturn(
                    value=math.sin(day * 0.9 + offset) * 0.01,
                    session_end=start + timedelta(days=day),
                    available_at=start + timedelta(days=day),
                    evidence_id=f"illustrative-price-{ticker}-{day}",
                )
                for day in range(index - 19, index + 1)
            )
            samples.append(
                ForecastSample(
                    ticker=ticker,
                    prediction_at=decision,
                    features=(
                        ForecastFeature(
                            name="illustrative_signal",
                            value=feature,
                            available_at=decision,
                            evidence_id=f"illustrative-signal-{ticker}-{index}",
                        ),
                    ),
                    historical_daily_returns=history,
                    label=ForecastLabel(
                        entry_at=decision + timedelta(hours=16),
                        exit_at=decision + timedelta(days=2),
                        available_at=decision + timedelta(days=2),
                        asset_entry_price=100.0,
                        asset_session_closes=(100.0 * (1.0 + excess / 2.0), 100.0 * (1.0 + excess)),
                        benchmark_entry_price=100.0,
                        benchmark_exit_price=100.0,
                        evidence_ids=(f"illustrative-label-{ticker}-{index}",),
                    ),
                )
            )
    return ForecastEvaluationSpec(
        dataset_id="aegis-illustrative-forecast-sample-v1",
        dataset_kind="illustrative",
        benchmark_id="illustrative-flat-benchmark",
        evaluated_at=start + timedelta(days=52),
        feature_names=("illustrative_signal",),
        samples=tuple(samples),
        horizon_sessions=2,
        minimum_train_dates=12,
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", nargs="?", type=Path, help="local ForecastEvaluationSpec JSON")
    parser.add_argument("--demo", action="store_true", help="use the illustrative offline sample")
    parser.add_argument("--out", type=Path, help="write the receipt to a new file")
    options = parser.parse_args(argv)
    if options.demo == (options.manifest is not None):
        parser.error("provide a manifest or --demo")

    try:
        if options.manifest is None:
            spec = demo_forecast_spec()
        else:
            spec = ForecastEvaluationSpec.model_validate_json(options.manifest.read_bytes())
        payload = evaluate_forecasts(spec).model_dump_json(indent=2) + "\n"
        if options.out is None:
            print(payload, end="")
        else:
            with options.out.open("x", encoding="utf-8") as stream:
                stream.write(payload)
    except ValidationError as exc:
        for error in exc.errors(include_input=False, include_context=False, include_url=False):
            location = ".".join(str(part) for part in error["loc"])
            print_message = f"{location}: {error['msg']}" if location else error["msg"]
            print(print_message, file=sys.stderr)
        parser.exit(2, "Forecast evaluation validation failed.\n")
    except (OSError, ValueError, ArithmeticError) as exc:
        parser.exit(2, f"Forecast evaluation failed: {exc}\n")


if __name__ == "__main__":
    main()
