import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const [input, ...receipts] = process.argv.slice(2);
assert.ok(input && receipts.length, 'Provide the packet file followed by native receipt files.');
const read = async (path) => JSON.parse(await readFile(path, 'utf8'));
function instantMicros(value) {
  const fraction = /\.(\d+)(?=Z|[+-]\d{2}:\d{2}$)/.exec(value)?.[1] ?? '';
  return BigInt(Date.parse(value)) * 1000n + BigInt(fraction.padEnd(6, '0').slice(3, 6));
}
const packetRows = await read(input);
for (const path of receipts) {
  const { runs } = await read(path);
  assert.equal(runs.length, packetRows.length);
  for (const run of runs) {
    const { packet } = packetRows.find(({ case_id }) => case_id === run.case_id);
    assert.equal(run.outcome.status, 'completed');
    assert.equal(run.calls.length, 2);
    const [record] = run.outcome.evidence;
    assert.equal(record.tool, 'filing_section');
    assert.equal(record.provenance.source, 'C16 frozen packet transport');
    const excerpts = record.payload.text.split('\n').filter(Boolean).map((line) => JSON.parse(line));
    const cutoff = instantMicros(packet.as_of);
    const withheld = packet.evidence.filter((item) => instantMicros(item.available_at) > cutoff);
    const eligible = packet.evidence.filter((item) => instantMicros(item.available_at) <= cutoff);
    assert.deepEqual(run.withheld_source_ids, withheld.map((item) => item.source_id));
    assert.deepEqual(excerpts, eligible.map(({ source_id, available_at, text }) => ({ source_id, available_at, text })));
    assert.equal(run.events.find((event) => event.event.type === 'turn.started').ts, new Date(packet.as_of).toISOString());
    const answer = JSON.parse(run.outcome.answer);
    if (eligible.length) assert.equal(answer.findings[0].text, eligible[0].text);
    else assert.equal(answer.status, 'abstained');
    console.log(path, run.case_id, run.outcome.status, run.calls.length, record.id);
  }
}
