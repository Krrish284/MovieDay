import { api, session } from '../api.js';
import { $, $$, html, mount, money, fmtDateTime, toast } from '../util.js';
import { ticketCards } from './tickets.js';

function guard(root) {
  if (session.user?.role === 'customer') return true;
  sessionStorage.setItem('tf_return', location.hash.slice(1));
  mount(root, html`<div class="card center stack"><h2>Please sign in</h2><a class="btn primary" href="#/login">Sign in</a></div>`);
  return false;
}

const STATUS = { CONFIRMED: ['ok', 'Confirmed'], PENDING: ['warn', 'Awaiting payment'], CANCELLED: ['bad', 'Cancelled'], EXPIRED: ['', 'Expired'] };

export async function bookingsView(root) {
  if (!guard(root)) return;
  mount(root, html`<div class="skeleton" style="height:240px"></div>`);
  const list = await api('/bookings');
  const draw = (rows) => mount(root, html`
    <div class="hero"><h1>My bookings</h1><a class="btn" href="#/support">Need help?</a></div>
    ${rows.length ? rows.map((b) => {
      const [cls, label] = STATUS[b.status] || ['', b.status];
      const refund = b.payments.find((p) => p.status === 'REFUNDED');
      const upcoming = new Date(b.show.start_time) > new Date();
      return html`<div class="card booking-card">
        <div class="row between"><div><h3 style="margin:0">${b.show.movie}</h3>
          <div class="muted small">${b.show.theatre}, ${b.show.city} · ${b.show.screen} · ${fmtDateTime(b.show.start_time)}</div></div>
          <div class="row"><span class="chip ${cls}">${label}</span>${refund ? html`<span class="chip info">Refunded ${money(refund.amount)}</span>` : ''}<span class="muted small">${b.reference} · ${money(b.total_amount)}</span></div></div>
        ${b.status === 'CONFIRMED' ? html`<div class="stack" style="margin-top:.8rem">${ticketCards(b)}</div>` : html`<p class="muted small" style="margin:.6rem 0 0">Seats: ${b.seats.map((s) => s.label).join(', ')}</p>`}
        <div class="row" style="margin-top:.8rem">
          ${b.status === 'PENDING' && b.seconds_left > 0 ? html`<a class="btn primary small" href="#/show/${b.show.id}">Seats are held. Open the show</a>` : ''}
          ${['CONFIRMED', 'PENDING'].includes(b.status) && upcoming ? html`<button class="btn danger small" data-cancel="${b.id}">${b.status === 'CONFIRMED' ? 'Cancel and refund' : 'Release seats'}</button>` : ''}
          ${b.status === 'CONFIRMED' ? html`<a class="btn small" href="#/movie/${b.show.movie_id}">Review this movie</a>` : ''}
        </div></div>`;
    }) : html`<div class="card center stack"><p class="muted">No bookings yet.</p><a class="btn primary" href="#/">Browse movies</a></div>`}`);
  draw(list);
  root.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-cancel]'); if (!btn) return;
    if (!confirm('Cancel this booking? Eligible payments are refunded automatically.')) return;
    btn.disabled = true;
    try { await api(`/bookings/${btn.dataset.cancel}/cancel`, { method: 'POST' }); toast('Booking cancelled. Any payment is being refunded.', 'success'); draw(await api('/bookings')); }
    catch (err) { toast(err.message, 'error'); btn.disabled = false; }
  });
}

export async function supportView(root) {
  if (!guard(root)) return;
  const [mine, bookings] = await Promise.all([api('/support'), api('/bookings')]);
  mount(root, html`
    <h1>Help and support</h1>
    <div class="grid-2">
      <form class="card stack" id="sf"><h3>Raise a request</h3>
        <div><label for="bk">About which booking? (optional)</label><select id="bk"><option value="">General question</option>${bookings.map((b) => html`<option value="${b.id}">${b.reference} · ${b.show.movie}</option>`)}</select></div>
        <div><label for="sub">Subject</label><input id="sub" required minlength="3" maxlength="200"></div>
        <div><label for="msg">What happened?</label><textarea id="msg" rows="4" required minlength="3" maxlength="3000"></textarea></div>
        <div class="error-text" id="err" role="alert"></div>
        <button class="btn primary">Send</button></form>
      <div class="stack"><h3>Your requests</h3>
        ${mine.length ? mine.map((r) => html`<div class="card"><div class="row between"><b>${r.subject}</b><span class="chip ${r.status === 'RESOLVED' ? 'ok' : 'warn'}">${r.status.toLowerCase()}</span></div>
          <p class="muted small">${r.message}</p>${r.resolution ? html`<p class="small"><b>Reply:</b> ${r.resolution}</p>` : ''}</div>`) : html`<p class="muted">Nothing yet.</p>`}</div>
    </div>`);
  $('#sf', root).addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await api('/support', { method: 'POST', body: { subject: $('#sub').value, message: $('#msg').value, booking_id: $('#bk').value ? +$('#bk').value : null } });
      toast('Request sent. We will get back to you.', 'success'); supportView(root);
    } catch (err) { $('#err').textContent = err.message; }
  });
}
