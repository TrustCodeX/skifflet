const scenarios = {
  normal: ['Ready', 'Ready', 'Two eligible replicas',
    'Both hosts report a ready charge interface reachable from checkout.'],
  drain: ['Draining', 'Ready', 'One eligible replica',
    'Host B finishes existing requests. Host C can accept new ones, but its spare capacity is unknown.'],
  down: ['Not ready', 'Not ready', 'Payments at risk',
    'Both hosts report failed checks. Checkout can bypass the cache, but it cannot place an order without payments.'],
  stale: ['Unknown', 'Unknown', 'Availability unknown',
    'Both reports expired. The last known locations remain visible. Check connectivity before assuming an outage.']
};

const controls = document.getElementById('scenarios');
controls.hidden = false;
for (const button of controls.querySelectorAll('button')) {
  button.addEventListener('click', () => {
    const [b, c, result, reason] = scenarios[button.dataset.mode];
    for (const item of controls.querySelectorAll('button')) {
      item.setAttribute('aria-pressed', String(button === item));
    }
    for (const [id, status] of [['B', b], ['C', c]]) {
      const host = document.getElementById(id);
      host.textContent = id + ' · ' + status;
      host.dataset.state = status;
    }
    document.getElementById('result').textContent = result;
    document.getElementById('reason').textContent = reason;
  });
}
