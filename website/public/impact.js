// Fixed examples from ADR 0009. No discovery, probes or runtime integration.
(() => {
  const form = document.getElementById('simulation');
  const rows = form.querySelectorAll('tbody tr');
  const routes = form.querySelectorAll('.route');
  const plans = {
    B: {
      title: 'Drain host B',
      description: 'Only C will accept new charges. Which callers can reach it?',
      before: [], after: ['B']
    },
    C: {
      title: 'Drain host C',
      description: 'All three callers have a confirmed route to B. Only B will accept new charges.',
      before: [], after: ['C']
    },
    next: {
      title: 'Drain C while B is draining',
      description: 'B already refuses new work. Compare existing problems with the effect of draining C.',
      before: ['B'], after: ['B', 'C']
    }
  };
  const pathLabels = {
    confirmed: 'Reachable', expired: 'Check expired', denied: 'Policy denied', draining: 'Draining'
  };
  let caller = 'D';

  function snapshot(evidence, draining) {
    const B = draining.includes('B') ? 'draining' : 'confirmed';
    const C = draining.includes('C') ? 'draining' : evidence;
    const eligible = [];
    if (B === 'confirmed') eligible.push('B');
    if (C === 'confirmed') eligible.push('C');
    const uncertain = C === 'expired';
    const paths = uncertain ? [...eligible, 'C?'] : eligible;
    const state = eligible.length ? 'reachable' : uncertain ? 'unknown' : 'blocked';
    return { B, C, state, eligible, paths: paths.join(', ') || 'None' };
  }

  function impact(before, after) {
    if (after.state === 'blocked') {
      return before.state === 'blocked' ? 'Already blocked' : 'Blocked';
    }
    if (after.state === 'unknown') return 'Unknown';
    return after.eligible.length < before.eligible.length ? 'Less redundancy' : 'Still reachable';
  }

  function explain(view, before, phase) {
    const { B, C, state } = view;
    if (B === 'draining' && C === 'draining') {
      if (before.state === 'blocked') {
        return 'B was already draining and policy denied access to C. This caller was blocked before the change.';
      }
      if (before.state === 'unknown') {
        return 'Both hosts are draining. New orders are now blocked. The expired check leaves the earlier outcome unknown.';
      }
      return 'B was already draining. Taking C out of service removes the last route for new charges.';
    }
    if (state === 'blocked') {
      return 'Policy denies this caller access to C. With B draining, there is no way to charge a new order.';
    }
    if (state === 'unknown') {
      return 'B is draining. The last check from E to C expired. A new check could confirm access or reveal a failure.';
    }
    if (C === 'draining') {
      return before.eligible.length === 2
        ? 'B can take new charges. Losing C removes the backup route. B’s spare capacity is unknown.'
        : 'B remains reachable. Draining C removes no confirmed route for this caller. B’s spare capacity is unknown.';
    }
    if (B === 'draining') {
      return phase === 'before'
        ? 'B is already draining. This caller can still charge through C, its last confirmed route.'
        : 'A recent call reached C. New charges still have a path, but we do not know how much traffic C can handle.';
    }
    if (C === 'denied') return 'This caller can use B. Policy denies access to C even though C is healthy.';
    if (C === 'expired') return 'B is reachable. E’s last successful check of C expired, so we cannot count C as a backup.';
    return 'Recent calls reached both payment replicas. Both can accept new charges.';
  }

  function render() {
    const plan = plans[form.elements.plan.value];
    const phase = form.elements.phase.value;
    const evidence = { A: 'confirmed', D: 'denied', E: form.elements.evidence.value };
    document.getElementById('change-title').textContent = plan.title;
    document.getElementById('change-description').textContent = plan.description;

    for (const row of rows) {
      const id = row.dataset.caller;
      const before = snapshot(evidence[id], plan.before);
      const after = snapshot(evidence[id], plan.after);
      const result = impact(before, after);
      const selected = id === caller;
      row.querySelector('button').setAttribute('aria-pressed', String(selected));
      row.cells[1].textContent = before.paths;
      row.cells[2].textContent = after.paths;
      const badge = row.cells[3].querySelector('span');
      badge.textContent = result;
      badge.dataset.tone = result === 'Less redundancy' ? 'reduced' : after.state;

      if (!selected) continue;
      const view = phase === 'before' ? before : after;
      document.getElementById('source-host').textContent = 'Host ' + id;
      for (const route of routes) {
        const condition = view[route.dataset.target];
        route.dataset.path = condition;
        route.querySelector('span').textContent = pathLabels[condition];
      }
      const verdict = phase === 'before' ? pathLabelsForOperation(before.state) : result;
      document.getElementById('verdict').textContent =
        (phase === 'before' ? 'Before' : 'After') + ' · Host ' + id + ' · ' + verdict;
      document.getElementById('rationale').textContent = explain(view, before, phase);
    }
  }

  function pathLabelsForOperation(state) {
    return { reachable: 'Reachable', blocked: 'Blocked', unknown: 'Unknown' }[state];
  }

  for (const row of rows) {
    row.querySelector('button').addEventListener('click', () => {
      caller = row.dataset.caller;
      render();
    });
  }
  form.addEventListener('change', event => {
    if (event.target === form.elements.evidence) caller = 'E';
    render();
  });
  form.addEventListener('reset', () => {
    caller = 'D';
    requestAnimationFrame(render);
  });
  render();
  form.hidden = false;
})();
