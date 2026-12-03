# CBO quarterly forecast capture

A live keyless capture downloaded three quarterly CSVs from the Congressional
Budget Office's public GitHub repository at its initial commit. The application
matched the pinned digest and verified each raw receipt. A second capture
reused the same artifact index. [Capture summary](capture-summary.json) · [Pinned CBO data and license](https://github.com/US-CBO/cbo-data/tree/4b38d1b60ed63dc937d62613dd442278690a2ca1)

CBO dates the CSV repository launch to May 27, 2026. The files therefore become
eligible on May 28 at 04:00 UTC, the next Eastern midnight. Original report
dates and the retrieval times are recorded separately. The query returned an
empty list one microsecond before the cutoff and nine projections at the cutoff.
[CBO release history](https://github.com/US-CBO/cbo-data/blob/c22d416f24055a05cbdf0b49dde4b99f66be66e2/CHANGE_LOG.md) · [Before the cutoff](projections-before-cutoff.json) · [At the cutoff](projections-at-cutoff.json)

| CBO vintage | Q4 2026 real GDP growth, annualized % | Q4 unemployment % | Q4 10-year Treasury yield % |
|---|---:|---:|---:|
| January 2025 | 1.747 | 4.377 | 3.924 |
| September 2025 | 2.117 | 4.225 | 4.132 |
| February 2026 | 1.901 | 4.557 | 4.197 |

The offline result preserved the original decimal strings and physical CSV
lines. A separate parser checked every value and line against the pinned
files. The result's SHA-256 is
`be30bdb2eecb1bb4e3bbd46541df8389f36a9ba1f38cde9d7a0dfe3727180a74`.
[Production checksums](code.sha256) · [Capture and query commands](../../../PIT_DATASET.md#cbo-macro-forecast-vintages)

## Retrospective forecast errors

The January 2025 projection and a persistence baseline were compared for every
quarter that both later vintages label actual. This selects Q1 and Q2 2025 for
all three series. Persistence carries forward the latest actual in the January
file, Q3 2024. Errors are mean absolute percentage-point differences.

| Series | January projection, September actuals | Persistence, September actuals | January projection, February actuals | Persistence, February actuals |
|---|---:|---:|---:|---:|
| Annualized real GDP growth | 1.8745 | 1.8955 | 2.2215 | 2.2425 |
| Unemployment | 0.111 | 0.067 | 0.111 | 0.067 |
| 10-year Treasury rate | 0.2275 | 0.4605 | 0.2275 | 0.4605 |

Each result retains the forecast, baseline and outcome lines. Independent
replay verified the three pinned file hashes and reproduced SHA-256
`61b16097d8a66aa339f17f71357fd61726f7f6133bc34574c844a536896cccb6`.
Run `python retrospective.py /path/to/cbo-data` from this directory against
a local checkout containing the pinned CBO commit.

The six observations share two historical quarters. The exact CSV vintages
became eligible in May 2026, after both outcome quarters had ended. This
comparison measures retrospective errors and revision sensitivity. The
prospective and execution-data requirements remain open.
[Reproduction code](retrospective.py) · [Scores and source lines](retrospective.json)
