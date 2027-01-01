import { strict as assert } from 'node:assert';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');

test('the playback matches every successful read in the completed two-host run', () => {
  const { reads } = JSON.parse(read('../validation/hosted-site/failover/measurements.json'));
  const html = read('./public/index.html');
  const owners = reads.map(row => row[4]).join('');
  assert.ok(reads.every(row => row[3] === 200));
  assert.ok(read('./public/failover.js').includes(`const owners = "${owners}"`));
  assert.ok(html.includes(`id="request" aria-label="Inspect a recorded request" min="1" max="${reads.length}"`));
  for (const guest of ['A', 'B']) {
    const count = reads.filter(row => row[4] === guest).length;
    assert.ok(html.includes(`Guest ${guest}</span><div aria-hidden="true"></div><b>${count}</b>`));
  }
});
