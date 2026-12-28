const loads = [0, 1, 10, 100];
export const metrics = {
  host_above_clean_kib: {
    unit: 'MiB', factor: 1024, reduction: 'less additional VM memory',
    description: 'Additional memory used by the whole VM relative to its clean boot, including the engine and workloads.'
  },
  host_used_kib: {
    unit: 'MiB', factor: 1024, reduction: 'less total VM memory',
    description: 'Memory used by the entire VM, including Debian, the engine and the workloads. Each run has its own baseline.'
  },
  cpu_busy_ppm: {
    unit: '%', factor: 10000, reduction: 'less CPU time spent busy',
    description: 'Share of the single vCPU spent busy across the whole guest during a 60-second window. The engine and any sleeping workloads share this CPU.'
  },
  median_ready_us: {
    unit: 'ms', factor: 1000, reduction: 'less time to readiness', jobs: true,
    description: 'Per-container time from start request to the first application readiness signal. Starts were sequential with the workload already prepared.'
  },
  median_release_us: {
    unit: 'ms', factor: 1000, reduction: 'less time to release resources', jobs: true,
    description: 'Per-container time from stop request to resource release. This includes checking the exit result and removing runtime state.'
  },
  recovery_us: {
    unit: 'ms', factor: 1000,
    description: 'Skifflet reconciled its local records. Docker restarted its daemon with live restore and reported the running container IDs.'
  },
  shim_pss_kib: {
    unit: 'MiB', factor: 1024, jobs: true,
    description: 'Combined proportional set size (PSS) of the resident shim processes. This overlaps with VM memory and must be read separately.'
  }
};
const sort = list => [...list].sort((a, b) => a - b);

// This versioned CSV contains no quoted or free-text fields. Reject partial pairs.
export function parse(text) {
  const [header, ...lines] = text.trim().split(/\r?\n/);
  const fields = header.split(',');
  if (lines.length !== 40 || new Set(fields).size !== fields.length) throw Error('Incomplete benchmark');
  const pairs = new Map(loads.map(n => [n, Array.from({ length: 5 }, () => ({}))]));
  for (const line of lines) {
    const cells = line.split(',');
    if (cells.length !== fields.length) throw Error('Invalid row');
    const get = name => cells[fields.indexOf(name)];
    const engine = get('engine');
    const load = Number(get('density'));
    const round = Number(get('round'));
    const pair = pairs.get(load)?.[round - 1];
    if (!get('density')?.trim() || !Number.isInteger(round) || !pair || !['skifflet', 'docker'].includes(engine) || pair[engine]) {
      throw Error('Invalid engine pair');
    }
    const values = {};
    for (const [name, metric] of Object.entries(metrics)) {
      if (!load && metric.jobs && name !== 'shim_pss_kib') continue;
      const raw = get(name);
      if (!raw?.trim() || !Number.isFinite(Number(raw)) || Number(raw) < 0) throw Error('Invalid observation');
      values[name] = Number(raw) / metric.factor;
    }
    pair[engine] = values;
  }
  for (const [load, rounds] of pairs) {
    for (const { skifflet, docker } of rounds) {
      if (!skifflet || !docker || skifflet.shim_pss_kib !== 0 || (docker.shim_pss_kib > 0) !== (load > 0)) {
        throw Error('Unexpected supervision profile');
      }
    }
  }
  return pairs;
}

// Keep the original pair order for the table. Compare within each round before sorting.
export function compare(rows, key) {
  const sk = rows.map(pair => pair.skifflet[key]);
  const docker = rows.map(pair => pair.docker[key]);
  const savings = metrics[key].reduction && docker.every((v, i) => v > sk[i])
    ? sort(docker.map((v, i) => 100 * (1 - sk[i] / v)))
    : null;
  return { sk, docker, skRange: sort(sk), dockerRange: sort(docker), savings };
}
