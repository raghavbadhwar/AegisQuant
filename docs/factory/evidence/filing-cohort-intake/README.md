# Offline cohort intake evidence

C41 compares two approved metadata manifests without reading any financial
cells, evidence packets, or labels. It checks exact bytes before comparing
normalized issuer CIKs, SEC accessions and complete reporting windows.
A shared endpoint is an overlap. The report publishes counts and input
digests without listing case identities.

The included development example represents only the original and amended
Solésence documents in the published C36 correction audit. It has four
unique accession/window pairs from that audit's source cells. The two
candidate files are fabricated demonstrations. The September 30 example
uses a different issuer and accession, but its reporting window starts on
the last day of the known development quarter and fails the check. The
disjoint example passes against this one audit. Neither example represents
an actual holdout or establishes a new qualification award.
[Source correction receipt](../material-omission-audit/solesence-correction.json)

Run from the repository root:

```bash
set -euo pipefail
root=docs/factory/evidence/filing-cohort-intake
scratch=$(mktemp -d)
trap 'rm -r "$scratch"' EXIT
(cd "$root" && sha256sum -c SHA256SUMS)
development=$(awk '$2 == "development-solesence.json" {print $1}' "$root/SHA256SUMS")
for candidate in overlapping disjoint; do
  label="synthetic-$candidate.json"
  digest=$(awk -v label="$label" '$2 == label {print $1}' "$root/SHA256SUMS")
  code=0
  .venv/bin/python -m aegis.harness.desk_cohort_intake \
    --development "$root/development-solesence.json" --development-sha256 "$development" \
    --candidate "$root/$label" --candidate-sha256 "$digest" > "$scratch/$candidate.json" || code=$?
  expected=0
  if [ "$candidate" = overlapping ]; then expected=1; fi
  test "$code" = "$expected" || exit 1
  cmp "$scratch/$candidate.json" "$root/$candidate.report.json" || exit 1
done
```

The study custodian approves and pins complete manifests before use.
The source-ledger review still establishes window completeness, data rights
and filing availability. Finance reviewers still label and adjudicate cases
independently. [Study protocol](../../STUDY_PROTOCOL.md)
