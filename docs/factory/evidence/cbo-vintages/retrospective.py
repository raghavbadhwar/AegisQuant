"""Reproduce archived CBO errors on two completed 2025 quarters."""

import csv
import json
import subprocess
import sys
from decimal import Decimal
from hashlib import sha256
from io import StringIO
from pathlib import Path

revision = "4b38d1b60ed63dc937d62613dd442278690a2ca1"
series_ids = ("real_gdp_pct_change", "unemployment_rate", "treasury_note_rate_10yr")
expected = {
    "2025-01": "d62a6138d19d14d9fec117742683edb716f3810de302950d20592384b92523ea",
    "2025-09": "31c2986c194dd83ea188399961dfc87c6c694adbde13e6a102c934bef439591c",
    "2026-02": "eda9f9eb6607461621504a973ff7609ef627ccfd02d8096219843efccf55ca7f",
}


def load(vintage, repo):
    relative = f"data/economic/economic_projections/quarterly_{vintage}.csv"
    raw = subprocess.check_output(["git", "-C", str(repo), "show", f"{revision}:{relative}"])
    assert sha256(raw).hexdigest() == expected[vintage]
    reader = csv.DictReader(StringIO(raw.decode()))
    result = {}
    for entry in reader:
        if entry["variable"] not in series_ids:
            continue
        index = (entry["variable"], entry["date"], entry["estimate_type"])
        assert index not in result
        result[index] = (Decimal(entry["value"]), reader.line_num)
    return result


def render(value_and_line):
    value, source_line = value_and_line
    return {"value": str(value), "line": source_line}


def score(rows, label):
    forecast_error = []
    baseline_error = []
    for row in rows:
        expected_value = Decimal(row[label]["value"])
        forecast_error.append(abs(Decimal(row["forecast"]["value"]) - expected_value))
        baseline_error.append(abs(Decimal(row["persistence"]["value"]) - expected_value))
    return {
        "labels_vintage": label,
        "forecast_mae_percentage_points": str(sum(forecast_error) / len(rows)),
        "persistence_mae_percentage_points": str(sum(baseline_error) / len(rows)),
    }


repo = Path(sys.argv[1])
initial, subsequent, sensitivity = (load(vintage, repo) for vintage in expected)
report = {
    "study": "Retrospective CBO projection comparison against last actual persistence",
    "source_commit": revision,
    "source_sha256": expected,
    "exact_csv_available_at_conservative": "2026-05-28T04:00:00Z",
    "qualification_scope": (
        "descriptive and correlated; no prospective validation, exchange fills, or costs"
    ),
    "series": {},
}
for series in series_ids:
    baseline_quarter = max(q for s, q, t in initial if s == series and t == "actual")
    quarters = sorted(
        q
        for s, q, t in initial
        if s == series
        and t == "projected"
        and q >= "2025q1"
        and (s, q, "actual") in subsequent
        and (s, q, "actual") in sensitivity
    )
    assert quarters == ["2025q1", "2025q2"]
    rows = []
    for quarter in quarters:
        rows.append(
            {
                "quarter": quarter,
                "forecast": render(initial[series, quarter, "projected"]),
                "persistence": render(initial[series, baseline_quarter, "actual"]),
                "2025-09": render(subsequent[series, quarter, "actual"]),
                "2026-02": render(sensitivity[series, quarter, "actual"]),
            }
        )
    report["series"][series] = {
        "persistence_quarter": baseline_quarter,
        "rows": rows,
        "scores": [score(rows, label) for label in ("2025-09", "2026-02")],
    }
print(json.dumps(report, sort_keys=True, separators=(",", ":")))
