import { api, session } from '../api.js';
import { $, $$, html, mount, money, fmtDateTime, toast } from '../util.js';

function need(root, roles) {
  if (roles.includes(session.user?.role)) return true;
  sessionStorage.setItem('tf_return', location.hash.slice(1));
  mount(root, html`<div class="card center stack"><h2>Staff sign-in required</h2><p class="muted">Use a ${roles.join(' or ')} account.</p><a class="btn primary" href="#/login">Sign in</a></div>`);
  return false;
}

// ------------------------------------------------------------------ theatre portal
export async function theatreView(root) {
  if (!need(root, ['theatre'])) return;
  const d = await api('/theatre/dashboard');
  const localNext = new Date(Date.now() + 36e5 * 24); localNext.setMinutes(0, 0, 0);
  const iso = (dt) => new Date(dt.getTime() - dt.getTimezoneOffset() * 6e4).toISOString().slice(0, 16);

  mount(root, html`
    <div class="hero"><div><h1>${d.theatre.name}</h1><p class="muted">${d.theatre.city} · live from the same seat inventory customers use.</p></div></div>
    <div class="grid-2">
      <section class="card"><h3>Upcoming shows</h3><div class="table-wrap"><table>
        <thead><tr><th>Show</th><th>Screen</th><th>When</th><th>Sold</th><th>Held</th><th>Revenue</th><th></th></tr></thead>
        <tbody>${d.shows.map((s) => html`<tr><td>${s.movie}</td><td>${s.screen}</td><td>${fmtDateTime(s.start_time)}</td>
          <td>${s.booked}/${s.total} <div class="bar" style="width:${Math.round((100 * s.booked) / s.total)}%"></div></td><td>${s.held}</td><td>${money(s.revenue)}</td>
          <td><a class="btn small" href="#/show/${s.id}">Open / counter sale</a></td></tr>`)}</tbody></table></div></section>
      <form class="card stack" id="sf"><h3>Schedule a show</h3>
        <div><label for="mv">Movie</label><select id="mv">${d.movies.map((m) => html`<option value="${m.id}">${m.title} (${m.duration_min} min)</option>`)}</select></div>
        <div><label for="sc">Screen</label><select id="sc">${d.screens.map((s) => html`<option value="${s.id}">${s.name}</option>`)}</select></div>
        <div><label for="st">Start time (your local time)</label><input id="st" type="datetime-local" value="${iso(localNext)}" required></div>
        <div class="row">${['ECONOMY', 'STANDARD', 'PREMIUM', 'RECLINER'].map((c) => html`<div style="flex:1;min-width:90px"><label for="p-${c}">${c[0] + c.slice(1).toLowerCase()} ₹</label><input id="p-${c}" data-cat="${c}" type="number" min="0" placeholder="default"></div>`)}</div>
        <p class="muted small">Shows on one screen cannot overlap, and need a 30 minute cleaning gap. The database enforces this.</p>
        <div class="error-text" id="err" role="alert"></div><button class="btn primary">Create show</button></form>
    </div>`);

  $('#sf', root).addEventListener('submit', async (e) => {
    e.preventDefault();
    const prices = {};
    $$('[data-cat]', root).forEach((i) => { if (i.value !== '') prices[i.dataset.cat] = +i.value; });
    try {
      await api('/theatre/shows', { method: 'POST', body: { movie_id: +$('#mv').value, screen_id: +$('#sc').value, start_time: new Date($('#st').value).toISOString(), prices } });
      toast('Show scheduled.', 'success'); theatreView(root);
    } catch (err) { $('#err').textContent = err.message; }
  });
}

// ------------------------------------------------------------------ ticket checker
export async function checkerView(root) {
  if (!need(root, ['checker', 'admin'])) return;
  const recent = [];
  let stream = null, scanning = false;

  mount(root, html`
    <div class="hero"><div><h1>Entry check</h1><p class="muted">Scan a QR code, or paste the code. Each ticket works exactly once.</p></div></div>
    <div class="grid-2">
      <div class="stack">
        <form class="card stack" id="sf"><label for="tok">Ticket code</label>
          <div class="row"><input id="tok" class="grow" autocomplete="off" autofocus placeholder="Scan or paste ticket code"><button class="btn primary">Check</button></div></form>
        <div class="card stack"><div class="row between"><h3 style="margin:0">Camera scanner</h3><button class="btn small" id="cam">Start camera</button></div>
          <video id="vid" class="scan-video" playsinline muted hidden></video><p class="muted small" id="camnote">Uses your device camera where the browser supports QR detection.</p></div>
      </div>
      <div class="stack"><div id="result" class="scan-result"><span class="muted">Waiting for a ticket…</span></div>
        <div class="card"><h3>Recent scans</h3><div id="recent" class="stack small muted">None yet</div></div></div>
    </div>`);

  const show = (ok, data) => {
    const t = data.ticket;
    mount($('#result', root), html`<div class="big">${ok ? '✅ ENTRY GRANTED' : '⛔ DENIED'}</div>
      <p style="margin:.3rem 0">${data.message || data.detail}</p>
      ${t ? html`<div class="muted">${t.movie} · ${t.theatre} · ${t.screen}<br><b style="font-size:1.4rem;color:var(--text)">Seat ${t.seat}</b> · ${t.category.toLowerCase()} · ${t.booking_reference}</div>` : ''}
      ${data.used_at ? html`<div class="muted small">First used at ${fmtDateTime(data.used_at)}</div>` : ''}`);
    $('#result', root).className = `scan-result ${ok ? 'good' : 'bad'}`;
    recent.unshift({ ok, seat: t?.seat || '-', msg: ok ? 'Admitted' : data.code, at: new Date() });
    mount($('#recent', root), html`${recent.slice(0, 8).map((r) => html`<div class="row between"><span>${r.ok ? '✅' : '⛔'} Seat ${r.seat}</span><span>${r.msg}</span><span>${r.at.toLocaleTimeString()}</span></div>`)}`);
  };

  async function check(token) {
    try { show(true, await api('/checker/scan', { method: 'POST', body: { token } })); }
    catch (err) { show(false, { ...err.data, message: err.message }); }
  }
  $('#sf', root).addEventListener('submit', (e) => { e.preventDefault(); const v = $('#tok').value.trim(); if (v) check(v); $('#tok').value = ''; $('#tok').focus(); });

  $('#cam', root).addEventListener('click', async () => {
    if (scanning) { stop(); return; }
    if (!('BarcodeDetector' in window)) { $('#camnote').textContent = 'This browser cannot detect QR codes. Paste the code instead, or use a hardware scanner (it types the code into the box above).'; return; }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
      const vid = $('#vid'); vid.srcObject = stream; vid.hidden = false; await vid.play(); scanning = true; $('#cam').textContent = 'Stop camera';
      const det = new BarcodeDetector({ formats: ['qr_code'] }); let last = '';
      const loop = async () => {
        if (!scanning) return;
        try { const codes = await det.detect(vid); if (codes[0] && codes[0].rawValue !== last) { last = codes[0].rawValue; await check(last); setTimeout(() => { last = ''; }, 3000); } } catch { /* frame not ready */ }
        setTimeout(loop, 350);
      };
      loop();
    } catch { $('#camnote').textContent = 'Camera permission was denied.'; }
  });
  function stop() { scanning = false; stream?.getTracks().forEach((t) => t.stop()); const v = $('#vid'); if (v) v.hidden = true; const c = $('#cam'); if (c) c.textContent = 'Start camera'; }
  return stop;
}
