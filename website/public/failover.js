// One letter per successful GET, in observer order. Checked against the lab trace.
(() => {
  const owners = "ABABBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBABABABABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABABA";
  const panel = document.querySelector('#playback');
  const slider = panel.querySelector('input');
  const tracks = panel.querySelectorAll('.track div');
  for (const owner of owners) {
    tracks.forEach((track, index) => {
      const tick = document.createElement('i');
      if (owner === 'AB'[index]) tick.className = 'served';
      track.append(tick);
    });
  }

  function update() {
    const n = slider.valueAsNumber;
    const label = `Request ${n} of ${owners.length} · Guest ${owners[n - 1]} · HTTP 200`;
    panel.querySelector('output').value = label;
    slider.setAttribute('aria-valuetext', label);
    for (const track of tracks) {
      track.querySelector('.selected')?.classList.remove('selected');
      track.children[n - 1].classList.add('selected');
    }
  }

  slider.addEventListener('input', update);
  update();
  panel.hidden = false;
})();
