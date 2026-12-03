"""Replay a frozen portfolio of original filing comparison cases offline."""
import errno
import json
import socket
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

repo, archive, suite = map(Path, sys.argv[1:4])
release_sha = sys.argv[4]
sys.path.insert(0, str(repo))
from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.pit_data.archive import read_artifact_ledger
from aegis.pit_data.filing_review import compare_archived_filings
from aegis.pit_data.sec_original import verify_original_primary

try:
    with socket.socket():
        raise AssertionError('Replay allowed a network socket.')
except PermissionError as error:
    assert error.errno == errno.EPERM

source_ledger = (archive / 'normalized' / 'artifact_ledger.jsonl').read_bytes()
indexed = {row.accession: row for row in read_artifact_ledger(archive / 'normalized' / 'artifact_ledger.jsonl')}
suite_bytes = suite.read_bytes()
results = []
for case in json.loads(suite_bytes):
    pair = (case['previous'], case['current'])
    source_rows = [indexed[accession] for accession in pair]
    cutoff = datetime.fromisoformat(case['cutoff'])
    assert all(row.entity_id == case['issuer'] and row.available_at <= cutoff for row in source_rows)
    assert source_rows[1].available_at == cutoff
    for row in source_rows:
        assert sha256(verify_original_primary(archive, row)).hexdigest() == row.sha256
    comparison = compare_archived_filings(archive, *pair, as_of=cutoff)
    earlier = compare_archived_filings(archive, *pair, as_of=cutoff - timedelta(microseconds=1))
    assert not earlier.source_cells and all(c.reason == 'input_after_cutoff' for c in earlier.changes)
    changes = {c.metric: c for c in comparison.changes}
    change = changes[case['metric']]
    assert change.status == 'compared' and change.delta == Decimal(case['delta'])
    margin = changes['gross_margin_pct']
    if 'margin_operands' in case:
        a, b, c, d = map(Decimal, case['margin_operands'])
        expected = 100 * (c / d - a / b)
        display_precision = Decimal('0.0000000001')
        assert margin.status == 'compared'
        assert margin.delta.quantize(display_precision) == expected.quantize(display_precision)
    else:
        assert margin.status == 'abstained' and margin.reason == case['margin_reason']
    trade = changes['net_trade_receivables']
    if 'trade_delta' in case:
        assert trade.status == 'compared' and trade.delta == Decimal(case['trade_delta'])
    else:
        assert trade.status == 'abstained' and trade.reason == case['trade_reason']
    for cell in comparison.source_cells:
        assert cell.raw_content_hash == indexed[cell.accession].sha256
        assert cell.source_url.endswith(cell.source_coordinate)
    packet = filing_desk_packet(archive, *pair, as_of=cutoff, question='What changed in the audited comparable metrics?', dataset_kind='archived')
    results.append({'issuer':case['issuer'], 'comparison':comparison, 'prior_cutoff':earlier.as_of,
                    'packet_sha256':canonical_sha256(packet)})
print(canonical_json({'schema':'aegis-historical-filing-replay-v1',
    'release_commit':release_sha, 'suite_sha256':sha256(suite_bytes).hexdigest(),
    'ledger_sha256':sha256(source_ledger).hexdigest(),
    'network_socket_denied':True, 'cases':results}))
