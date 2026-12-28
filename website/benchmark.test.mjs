import { strict as assert } from 'node:assert';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { metrics, parse, compare } from './public/benchmark-data.js';

const read = file => readFileSync(new URL('./public/' + file, import.meta.url), 'utf8');
const csv = read('stage5.csv');
const data = parse(csv);
const [header, ...rows] = csv.trim().split('\n');

test('the downloadable export covers five paired rounds at every density', () => {
  assert.equal(createHash('sha256').update(csv).digest('hex'),
    'c72700a961306f275b3b78e7c25b22a373ad4310c46e6ba1319cff2b368ec6d9');
  assert.deepEqual(parse([header, ...rows.toReversed()].join('\r\n')), data);
  assert.deepEqual([...data.keys()], [0, 1, 10, 100]);
  let count = 0;
  for (const [load, pairs] of data) {
    assert.equal(pairs.length, 5);
    for (const [key, metric] of Object.entries(metrics)) {
      if (!load && metric.jobs) continue;
      const { sk, docker } = compare(pairs, key);
      assert.ok([...sk, ...docker].every(Number.isFinite));
      count++;
    }
  }
  assert.equal(count, 25);
});

test('the no-script comparison matches the full 100-container sample', () => {
  const html = read('index.html');
  const { skRange, dockerRange, savings } = compare(data.get(100), 'host_above_clean_kib');
  for (const range of [skRange, dockerRange]) {
    assert.ok(html.includes('>' + range[2].toFixed(2) + ' MiB</b>'));
    assert.ok(html.includes('Range ' + range[0].toFixed(2) + '–' + range[4].toFixed(2) + ' MiB'));
  }
  assert.equal(savings[2].toFixed(1), '91.7');
  assert.ok(html.includes('>' + savings[2].toFixed(1) + '%</strong>'));
  assert.ok(html.includes(savings[0].toFixed(1) + '–' + savings[4].toFixed(1) + '% less'));
  assert.equal(compare(data.get(100), 'host_used_kib').savings[2].toFixed(1), '63.7');
});

test('pair before sorting, convert units once and avoid ranking unlike operations', () => {
  const idle = compare(data.get(0), 'host_above_clean_kib');
  assert.equal(idle.savings[2].toFixed(1), '93.1');
  assert.notEqual(idle.savings[2], 100 * (1 - idle.skRange[2] / idle.dockerRange[2]));
  assert.equal(compare(data.get(100), 'cpu_busy_ppm').dockerRange[2], 11.2334);
  assert.equal(compare(data.get(100), 'median_ready_us').skRange[2], 96.212);
  assert.equal(compare(data.get(100), 'shim_pss_kib').skRange[2], 0);
  assert.equal(compare(data.get(100), 'recovery_us').savings, null);
  assert.equal(compare(data.get(0), 'cpu_busy_ppm').savings, null);
  assert.equal(compare(data.get(1), 'median_release_us').savings, null);
});

test('reject incomplete, duplicated or malformed observations', () => {
  const replaceCell = (field, value) => {
    const cells = rows[1].split(',');
    cells[header.split(',').indexOf(field)] = value;
    return csv.replace(rows[1], cells.join(','));
  };
  for (const invalid of [
    [header, ...rows.slice(1)].join('\n'), csv.replace(rows[1], rows[0]),
    replaceCell('density', '2'), replaceCell('engine', 'unknown'), replaceCell('round', '6'),
    replaceCell('cpu_busy_ppm', 'NaN'), replaceCell('host_used_kib', '-1'),
    replaceCell('median_ready_us', ''), replaceCell('shim_pss_kib', '12')
  ]) assert.throws(() => parse(invalid));
});
