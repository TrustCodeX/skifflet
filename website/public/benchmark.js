import { metrics, parse, compare } from './benchmark-data.js';

const root = document.getElementById('benchmark');
const find = selector => root.querySelector(selector);
const controls = find('.bench-controls');
const measure = find('#bench-measure');
const fixed = digits => new Intl.NumberFormat('en-US', {
  minimumFractionDigits: digits, maximumFractionDigits: digits
}).format;
const value = fixed(2);
const pct = fixed(1);

function series(engine, range, maximum, unit) {
  const container = find('[data-engine="' + engine + '"]');
  container.querySelector('b').textContent = value(range[2]) + unit;
  container.querySelector('small').textContent = 'Range ' + value(range[0]) + '–' + value(range[4]) + unit;
  container.querySelector('.measure').setAttribute('width', (maximum ? 100 * range[2] / maximum : 0) + '%');
}

function display(data) {
  const load = Number(find('input[name="load"]:checked').value);
  for (const option of measure.options) option.disabled = !load && !!metrics[option.value].jobs;
  if (measure.selectedOptions[0].disabled) measure.value = 'host_above_clean_kib';
  const key = measure.value;
  const metric = metrics[key];
  const title = measure.selectedOptions[0].textContent;
  const unit = metric.unit === '%' ? '%' : ' ' + metric.unit;
  const density = load ? load + (load === 1 ? ' container' : ' containers') : 'Idle engine';
  const rows = data.get(load);
  const { sk, docker, skRange, dockerRange, savings } = compare(rows, key);
  const max = Math.max(skRange[2], dockerRange[2]);
  series('skifflet', skRange, max, unit);
  series('docker', dockerRange, max, unit);
  find('#bench-context').textContent = density + ' · Median of five rounds';
  find('#bench-label').textContent = title;
  find('#bench-description').textContent = metric.description;

  let headline, meaning, spread;
  if (key === 'recovery_us') {
    headline = '10/10';
    meaning = 'recovery checks passed';
    spread = 'Five per engine. The two checks cover different operations.';
  } else if (key === 'shim_pss_kib') {
    headline = 'Zero';
    meaning = 'resident shims with Skifflet';
    spread = 'Docker kept one shim per container.';
  } else if (!savings) {
    headline = 'Mixed';
    meaning = 'No consistent advantage';
    spread = 'The difference changed direction across the five rounds.';
  } else {
    headline = pct(savings[2]) + '%';
    meaning = metric.reduction + ' with Skifflet';
    spread = pct(savings[0]) + '–' + pct(savings[4]) + '% less across five rounds';
  }
  find('#bench-change').textContent = headline;
  find('#bench-meaning').textContent = meaning;
  find('#bench-spread').textContent = spread;
  find('.bench-status').textContent = [density, title, 'Skifflet ' + value(skRange[2]) + unit,
    'Docker ' + value(dockerRange[2]) + unit, headline, meaning].join('. ');

  find('.bench-table caption').textContent = density + ' · ' + title + ' (' + metric.unit + ')';
  const body = find('.bench-table tbody');
  body.replaceChildren();
  for (let i = 0; i < rows.length; i++) {
    const row = body.insertRow();
    const th = document.createElement('th');
    th.scope = 'row';
    th.textContent = i + 1;
    row.append(th);
    row.insertCell().textContent = value(sk[i]);
    row.insertCell().textContent = value(docker[i]);
    const delta = sk[i] - docker[i];
    row.insertCell().textContent = (delta > 0 ? '+' : '') + value(delta) + (unit === '%' ? ' pp' : '');
  }
}

// The static 100-job comparison stays visible if the CSV is unavailable.
async function load() {
  const response = await fetch('/stage5.csv');
  if (!response.ok) throw Error('Benchmark data unavailable');
  const data = parse(await response.text());
  display(data);
  controls.addEventListener('change', () => display(data));
  controls.hidden = false;
  find('.bench-rounds').hidden = false;
}
load().catch(() => {
  const status = find('.bench-status');
  status.className = 'bench-fallback';
  status.textContent = 'Interactive data unavailable. Showing the recorded result for 100 containers.';
});
