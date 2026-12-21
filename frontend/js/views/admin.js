import { api, session } from '../api.js';
import { $, $$, html, mount, money, fmtDateTime, toast } from '../util.js';

export async function adminView(root) {
  if (session.user?.role !== 'admin') {
    sessionStorage.setItem('tf_return', '/admin');
    mount(root, html`<div class="card center stack"><h2>Administrator sign-in required</h2><a class="btn primary" href="#/login">Sign in</a></div>`);
    return;
  }
  mount(root, html`<div class="skeleton" style="height:300px"></div>`);
  const [stats, health, disc, analytics, audit, support] = await Promise.all([
    api('/admin/stats'), api('/admin/health'), api('/admin/discrepancies'), api('/admin/analytics'), api('/admin/audit?limit=40'), api('/admin/support'),
  ]);
  const maxMovie = Math.max(1, ...analytics.by_movie.map((m) => m.tickets));
  const maxHour = Math.max(1, ...analytics.by_hour_utc.map((m) => m.tickets));
  const flag = (ok) => html`<span class="chip ${ok ? 'ok' : 'bad'}">${ok ? 'OK' : 'DOWN'}</span>`;
  const issues = Object.entries(disc.items).filter(([, v]) => (Array.isArray(v) ? v.length : v));

  mount(root, html`
    <div class="hero"><div><h1>Control room</h1><p class="muted">Monitoring and integrity checks. The rules themselves are enforced by the software and database, not by hand.</p></div>
      <button class="btn" id="refresh">Refresh</button></div>

    <div class="stat-grid">
      <div class="stat"><b>${money(stats.revenue)}</b><span>Gross payments</span></div>
      <div class="stat"><b>${money(stats.refunded)}</b><span>Refunded</span></div>
      <div class="stat"><b>${stats.tickets_sold}</b><span>Tickets sold</span></div>
      <div class="stat"><b>${stats.tickets_scanned}</b><span>Scanned at entry</span></div>
      <div class="stat"><b>${stats.occupancy_percent}%</b><span>Upcoming occupancy (${stats.upcoming_shows} shows)</span></div>
      <div class="stat"><b>${stats.customers}</b><span>Customers</span></div>
    </div>

    <div class="grid-2" style="margin-top:1rem">
      <section class="card stack"><h3>System health</h3>
        <div class="row between"><span>PostgreSQL</span>${flag(health.database)}</div>
        <div class="row between"><span>Redis</span>${flag(health.redis)}</div>
        <div class="row between"><span>Seat-lock backend</span><span class="chip info">${health.lock_backend}</span></div>
        <div class="row between"><span>Notifications queued / failed</span><span>${health.pending_notifications} / ${health.failed_notifications}</span></div>
        <div class="row between"><span>Expired holds not yet released</span><span>${health.unreleased_expired_holds}</span></div></section>

      <section class="card stack"><div class="row between"><h3 style="margin:0">Integrity check</h3><button class="btn small" id="recon">Run reconciliation</button></div>
        ${disc.ok ? html`<p><span class="chip ok">All clear</span> every payment matches a booking, every booked seat has an owner, every ticket is accounted for.</p>`
          : html`<p><span class="chip bad">${disc.total} issue(s)</span></p>${issues.map(([k, v]) => html`<div class="small"><b>${k.replaceAll('_', ' ')}</b>: <span class="muted">${Array.isArray(v) ? JSON.stringify(v) : v}</span></div>`)}`}
        <p class="muted small">Reconciliation asks the payment gateway about stuck payments and settles them, then re-checks.</p></section>
    </div>

    <div class="grid-2" style="margin-top:1rem">
      <section class="card stack"><h3>Sales by movie <span class="muted small">(anonymised)</span></h3>
        ${analytics.by_movie.length ? analytics.by_movie.map((m) => html`<div><div class="row between small"><span>${m.movie}</span><span>${m.tickets} · ${money(m.revenue)}</span></div><div class="bar" style="width:${(100 * m.tickets) / maxMovie}%"></div></div>`) : html`<p class="muted">No sales yet.</p>`}
        <p class="muted small">${analytics.unique_buyers} unique buyers (hashed). ${analytics.note}</p></section>
      <section class="card stack"><h3>Tickets by show hour (UTC)</h3>
        ${analytics.by_hour_utc.length ? analytics.by_hour_utc.map((h) => html`<div class="row small"><span style="width:3.5rem">${String(h.hour).padStart(2, '0')}:00</span><div class="bar" style="width:${(70 * h.tickets) / maxHour}%"></div><span>${h.tickets}</span></div>`) : html`<p class="muted">No data yet.</p>`}</section>
    </div>

    <div class="grid-2" style="margin-top:1rem">
      <section class="card stack"><h3>Customer support</h3>
        ${support.length ? support.map((r) => html`<div class="card" style="background:var(--surface-2)"><div class="row between"><b>${r.subject}</b><span class="chip ${r.status === 'RESOLVED' ? 'ok' : 'warn'}">${r.status.toLowerCase()}</span></div>
          <div class="muted small">${r.customer} · ${fmtDateTime(r.at)}</div><p class="small">${r.message}</p>
          ${r.status === 'OPEN' ? html`<div class="row"><input class="grow" data-res="${r.id}" placeholder="Resolution note"><button class="btn small" data-resolve="${r.id}">Resolve</button></div>` : html`<p class="small muted">Resolution: ${r.resolution}</p>`}</div>`) : html`<p class="muted">No requests.</p>`}</section>
      <section class="card"><h3>Audit trail</h3><div class="table-wrap" style="max-height:420px;overflow:auto"><table><thead><tr><th>When</th><th>Action</th><th>Entity</th></tr></thead>
        <tbody>${audit.map((a) => html`<tr><td>${fmtDateTime(a.at)}</td><td>${a.action}</td><td>${a.entity} #${a.entity_id}</td></tr>`)}</tbody></table></div></section>
    </div>`);

  $('#refresh', root).addEventListener('click', () => adminView(root));
  $('#recon', root).addEventListener('click', async (e) => {
    e.target.disabled = true;
    try { const r = await api('/admin/reconcile', { method: 'POST' }); toast(`Checked ${r.checked} stuck payment(s), settled ${r.settled}.`, 'success'); adminView(root); }
    catch (err) { toast(err.message, 'error'); e.target.disabled = false; }
  });
  $$('[data-resolve]', root).forEach((b) => b.addEventListener('click', async () => {
    try { await api(`/admin/support/${b.dataset.resolve}/resolve`, { method: 'POST', body: { resolution: $(`[data-res="${b.dataset.resolve}"]`, root).value } }); adminView(root); }
    catch (err) { toast(err.message, 'error'); }
  }));
}
