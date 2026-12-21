import { api, session, showSocket } from '../api.js';
import { $, $$, html, mount, money, fmtDateTime, toast, uuid } from '../util.js';
import { Auditorium, webglAvailable } from '../theatre3d.js';
import { ticketCards } from './tickets.js';

const MAX_SEATS = 6;

export async function showView(root, [id]) {
  const showId = +id;
  const user = session.user;
  const role = user?.role;
  let data = await api(`/shows/${showId}`);

  const seats = new Map();
  const mine = new Set();            // seats held by MY pending booking
  const selected = new Set();
  let booking = null, deadline = 0, totalHold = 300, tick = null, poller = null, aud = null, closeSocket = null;
  let reserving = false, payKey = uuid(), method = 'CARD', scenario = 'normal', payNote = '', paying = false, tickets = null, live = 'offline', lastInfo = null;

  const setSeats = (list) => { seats.clear(); list.forEach((s) => seats.set(s.id, { ...s })); };
  setSeats(data.seats);

  const canBuy = role === 'customer' && !data.started;
  const isCounter = role === 'theatre' && user.theatre_id === data.theatre.id && !data.started;
  const status = (id) => (mine.has(id) ? 'mine' : seats.get(id).status);
  const cats = [...new Map(data.seats.map((s) => [s.category, s.price])).entries()];

  // ------------------------------------------------------------------ skeleton
  const rows = [...new Set(data.seats.map((s) => s.row_index))];
  const aisle = data.screen.aisle_after_col;
  const grid = rows.map((r) => {
    const rs = data.seats.filter((s) => s.row_index === r);
    return html`<div class="seat-row"><span class="row-label">${rs[0].row}</span>${rs.map((s) => html`${aisle && s.number === aisle + 1 ? html`<span class="aisle"></span>` : ''}<button class="seat" data-id="${s.id}" data-cat="${s.category}">${s.number}</button>`)}</div>`;
  });

  mount(root, html`
    <a class="muted small" href="#/movie/${data.movie.id}">← ${data.movie.title}</a>
    <div class="row between" style="margin:.5rem 0 1rem">
      <div><h1 style="margin:0">${data.movie.title}</h1>
        <div class="muted">${data.theatre.name}, ${data.theatre.city} · ${data.screen.name} · ${fmtDateTime(data.start_time)}</div></div>
      <div class="muted small"><span class="live-dot" id="dot"></span><span id="livetxt">Connecting…</span></div>
    </div>
    ${data.started ? html`<div class="card" style="border-color:#6a4a10;margin-bottom:1rem">This show has already started, so booking is closed.</div>` : ''}
    <div class="show-layout">
      <section class="card">
        <div class="screen-curve">SCREEN</div>
        <div class="seat-grid" id="grid" role="group" aria-label="Seat map">${grid}</div>
        <div class="legend">
          ${cats.map(([c, p]) => html`<span><i style="--c:var(--${c.toLowerCase()})"></i>${c[0] + c.slice(1).toLowerCase()} ${money(p)}</span>`)}
          <span><i style="--c:var(--ok)"></i>Yours</span><span><i style="--c:#8a5a14"></i>On hold</span><span><i style="--c:#2d313d"></i>Sold</span>
        </div>
      </section>
      <aside class="side-panel">
        <div class="card view3d">
          <div class="view3d-bar"><b>View from your seat</b>
            <div class="tabs"><button id="m-seat" class="">From seat</button><button id="m-over" class="on">Whole theatre</button></div></div>
          <div class="view3d-stage" id="stage"><div class="view3d-hint" id="hint">Drag to look around · scroll to zoom</div></div>
          <div class="view3d-info" id="info3d"><span class="muted">Hover or tap a seat to see exactly what you would see from it.</span></div>
        </div>
        <div class="card" id="side"></div>
      </aside>
    </div>`);

  // ------------------------------------------------------------------ 3D
  const stage = $('#stage', root);
  if (webglAvailable()) {
    try {
      aud = new Auditorium(stage, data);
      aud.onModeChange = (mode) => { $('#m-seat', root).classList.toggle('on', mode === 'seat'); $('#m-over', root).classList.toggle('on', mode === 'overview'); $('#hint', root).style.display = ''; };
    } catch (e) { stage.innerHTML = '<div class="no-webgl">The 3D view could not start on this device. The seat map still works.</div>'; }
  } else stage.innerHTML = '<div class="no-webgl">3D view needs WebGL, which this browser has turned off. The seat map still works.</div>';

  const syncAud = () => {
    if (!aud) return;
    seats.forEach((s, sid) => aud.setStatus(sid, mine.has(sid) ? 'AVAILABLE' : s.status));
    aud.setSelected([...selected, ...mine]);
  };

  function preview(sid) {
    if (!aud) return;
    lastInfo = aud.viewFromSeat(sid);
    if (!lastInfo) return;
    const st = seats.get(sid);
    $('#info3d', root).innerHTML = html`<b>Seat ${lastInfo.label}</b> <span class="chip">${lastInfo.category.toLowerCase()}</span> <span class="chip ${st.status === 'AVAILABLE' ? 'ok' : 'warn'}">${mine.has(sid) ? 'yours' : st.status.toLowerCase()}</span>
      <div class="muted small" style="margin-top:.25rem">${lastInfo.distance} m from the screen · the screen fills about ${lastInfo.angle}° of your view</div><div class="small">${lastInfo.verdict}</div>`.__raw;
  }
  $('#m-seat', root).addEventListener('click', () => { const sid = [...selected][0] ?? [...mine][0] ?? lastInfo?.id ?? data.seats[Math.floor(data.seats.length * 0.6)].id; preview(sid); });
  $('#m-over', root).addEventListener('click', () => aud?.showOverview());

  // ------------------------------------------------------------------ seat map
  const paintSeat = (sid) => {
    const btn = $(`.seat[data-id="${sid}"]`, root); if (!btn) return;
    const s = seats.get(sid), st = status(sid);
    const label = `${s.row}${s.number}`;
    btn.className = `seat ${st === 'mine' ? 'mine' : s.status}${selected.has(sid) ? ' selected' : ''}`;
    btn.disabled = false;
    btn.setAttribute('aria-label', `Seat ${label}, ${s.category.toLowerCase()}, ${money(s.price)}, ${st === 'AVAILABLE' ? 'available' : st === 'mine' ? 'held for you' : s.status.toLowerCase()}`);
    btn.title = `${label} · ${s.category.toLowerCase()} · ${money(s.price)}`;
    btn.setAttribute('aria-pressed', selected.has(sid) ? 'true' : 'false');
  };
  const paintAll = () => { seats.forEach((_, sid) => paintSeat(sid)); syncAud(); };

  $('#grid', root).addEventListener('click', (e) => {
    const btn = e.target.closest('.seat'); if (!btn) return;
    const sid = +btn.dataset.id, s = seats.get(sid);
    preview(sid);
    if (!(canBuy || isCounter)) return;
    if (booking) { toast('You already have seats on hold. Pay or release them first.'); return; }
    if (s.status !== 'AVAILABLE') { toast(`Seat ${s.row}${s.number} is not available.`); return; }
    if (selected.has(sid)) selected.delete(sid);
    else if (selected.size >= MAX_SEATS) { toast(`You can select up to ${MAX_SEATS} seats.`); return; }
    else selected.add(sid);
    paintSeat(sid); syncAud(); drawSide();
  });
  $('#grid', root).addEventListener('pointerover', (e) => {
    if (e.pointerType !== 'mouse') return;
    const btn = e.target.closest('.seat'); if (btn) preview(+btn.dataset.id);
  });

  async function refreshSeats() {
    try { data = await api(`/shows/${showId}`); } catch { return; }
    setSeats(data.seats);
    for (const sid of [...selected]) if (seats.get(sid)?.status !== 'AVAILABLE') selected.delete(sid);
    paintAll(); drawSide();
  }

  // ------------------------------------------------------------------ live updates
  closeSocket = showSocket(showId, (msg) => {
    if (msg.type !== 'seat_update') return;
    for (const u of msg.seats) {
      const s = seats.get(u.seat_id); if (!s) continue;
      s.status = u.status;
      if (!reserving && selected.has(u.seat_id) && u.status !== 'AVAILABLE' && !mine.has(u.seat_id)) { selected.delete(u.seat_id); toast(`Seat ${s.row}${s.number} was just taken by someone else.`, 'error'); drawSide(); }
      if (u.status === 'BOOKED') mine.delete(u.seat_id);
      paintSeat(u.seat_id);
    }
    syncAud();
  }, (state, reconnected) => {
    live = state;
    $('#dot', root)?.classList.toggle('on', state === 'live');
    const t = $('#livetxt', root); if (t) t.textContent = state === 'live' ? 'Live updates on' : 'Reconnecting…';
    if (reconnected) refreshSeats();   // we may have missed updates while offline
  });

  // ------------------------------------------------------------------ side panel
  const stopTimers = () => { clearInterval(tick); clearInterval(poller); tick = poller = null; };

  function startCountdown(seconds) {
    totalHold = seconds; deadline = performance.now() + seconds * 1000;
    clearInterval(tick);
    tick = setInterval(() => {
      const left = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
      const cd = $('#cd', root), bar = $('#cdbar', root);
      if (cd) { cd.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`; cd.classList.toggle('low', left <= 60); }
      if (bar) bar.style.width = `${(left / totalHold) * 100}%`;
      if (left === 0) holdExpired();
    }, 250);
  }

  function holdExpired() {
    stopTimers();
    if (!booking) return;
    booking = null; mine.clear(); paying = false; payKey = uuid();
    toast('Your 5 minute hold ended and the seats were released.', 'error');
    refreshSeats();
  }

  const clearHold = () => { stopTimers(); booking = null; mine.clear(); paying = false; payKey = uuid(); payNote = ''; };

  async function reserve() {
    if (!user) { sessionStorage.setItem('tf_return', `/show/${showId}`); location.hash = '#/login'; return; }
    const ids = [...selected];
    reserving = true;   // our own LOCKED broadcast can arrive before the HTTP reply: do not treat it as "someone else"
    try {
      const b = await api('/bookings', { method: 'POST', body: { show_id: showId, seat_ids: ids } });
      booking = b; ids.forEach((i) => mine.add(i)); selected.clear();
      startCountdown(b.hold_seconds); paintAll(); drawSide();
    } catch (err) {
      toast(err.message, 'error');
      if (err.code === 'SEATS_UNAVAILABLE') await refreshSeats();
    } finally { reserving = false; }
  }

  async function counterSale() {
    reserving = true;
    try {
      const b = await api('/theatre/counter-booking', { method: 'POST', body: { show_id: showId, seat_ids: [...selected] } });
      selected.clear(); tickets = b; toast('Counter sale complete.', 'success'); await refreshSeats();
    } catch (err) { toast(err.message, 'error'); await refreshSeats(); } finally { reserving = false; }
  }

  async function releaseHold() {
    try { await api(`/bookings/${booking.id}/cancel`, { method: 'POST' }); } catch (err) { toast(err.message, 'error'); }
    clearHold(); await refreshSeats();
  }

  function confirmed(b) {
    stopTimers(); tickets = b; booking = null; mine.clear(); paying = false;
    toast('Booking confirmed. Enjoy the show!', 'success');
    refreshSeats();
  }

  function applyPayment(out) {
    const b = out.booking;
    const p = out.payment ?? [...b.payments].reverse()[0] ?? null;   // polling passes only the booking
    if (b.status === 'CONFIRMED') return confirmed(b);
    if (p?.status === 'FAILED') {
      clearInterval(poller); poller = null; paying = false; payKey = uuid();
      payNote = `Payment failed: ${p.failure_reason || 'the bank declined it'}. Your seats are still held, so you can try again.`;
      toast('Payment failed. Your seats are still held.', 'error'); return drawSide();
    }
    if (['EXPIRED', 'CANCELLED'].includes(b.status)) {
      stopTimers(); const refunded = b.payments.some((x) => x.status === 'REFUNDED');
      clearHold(); payNote = '';
      toast(refunded ? 'Your payment arrived after the 5 minute hold ended. It has been refunded automatically.' : 'This booking is no longer active.', 'error', 8000);
      return refreshSeats();
    }
    drawSide();
  }

  async function pay() {
    paying = true; payNote = ''; drawSide();
    const body = { method, scenario, card_number: ($('#card', root)?.value || '').replace(/\s/g, ''), vpa: $('#vpa', root)?.value || '' };
    try {
      const out = await api(`/bookings/${booking.id}/pay`, { method: 'POST', body, headers: { 'Idempotency-Key': payKey } });
      if (out.processing) {
        payNote = 'Waiting for the bank to confirm. Do not close this page. Your seats stay held.';
        drawSide(); clearInterval(poller);
        poller = setInterval(async () => {
          try { applyPayment({ booking: await api(`/bookings/${booking.id}`) }); } catch { /* keep polling */ }
        }, 1200);
      } else applyPayment(out);
    } catch (err) {
      paying = false; toast(err.message, 'error');
      if (err.code === 'HOLD_EXPIRED') holdExpired(); else drawSide();
    }
  }

  function drawSide() {
    const side = $('#side', root); if (!side) return;
    if (tickets) {
      mount(side, html`<h2>🎉 You're all set</h2><div class="stack">${ticketCards(tickets)}</div>
        <div class="row" style="margin-top:1rem"><a class="btn" href="#/bookings">View my bookings</a><button class="btn ghost" id="again">Book more seats</button></div>`);
      $('#again', side).addEventListener('click', () => { tickets = null; drawSide(); });
      return;
    }
    if (booking) {
      const seatList = booking.seat_ids.map((i) => { const s = seats.get(i); return `${s.row}${s.number}`; }).join(', ');
      mount(side, html`
        <div class="row between"><h2 style="margin:0">Complete payment</h2><div class="countdown" id="cd" aria-live="off">5:00</div></div>
        <div class="progress" style="margin:.4rem 0 .8rem"><i id="cdbar" style="width:100%"></i></div>
        <div class="summary-line"><span>Seats ${seatList}</span><b>${money(booking.total_amount)}</b></div>
        <div class="muted small">Held for you only. If time runs out they are released to everyone.</div>
        <div class="pay-methods" style="margin-top:.9rem">${['CARD', 'UPI', 'NETBANKING'].map((m) => html`<button data-m="${m}" class="${method === m ? 'on' : ''}" ${paying ? 'disabled' : ''}>${m === 'NETBANKING' ? 'Net banking' : m[0] + m.slice(1).toLowerCase()}</button>`)}</div>
        ${method === 'CARD' ? html`<div class="field"><label for="card">Card number</label><input id="card" inputmode="numeric" value="4242 4242 4242 4242" ${paying ? 'disabled' : ''}></div>` : ''}
        ${method === 'UPI' ? html`<div class="field"><label for="vpa">UPI ID</label><input id="vpa" value="demo@upi" ${paying ? 'disabled' : ''}></div>` : ''}
        ${method === 'NETBANKING' ? html`<p class="muted small">You would be redirected to your bank. This demo approves it instantly.</p>` : ''}
        <div class="demo-box"><label for="scn">Demo: what should the bank do?</label>
          <select id="scn" ${paying ? 'disabled' : ''}>
            <option value="normal" ${scenario === 'normal' ? 'selected' : ''}>Approve the payment</option>
            <option value="decline" ${scenario === 'decline' ? 'selected' : ''}>Decline the payment</option>
            <option value="timeout" ${scenario === 'timeout' ? 'selected' : ''}>Charge the card but lose the response</option></select></div>
        <div class="error-text" role="alert">${payNote}</div>
        <div class="row" style="margin-top:.5rem"><button class="btn primary grow" id="pay" ${paying ? 'disabled' : ''}>${paying ? 'Processing…' : `Pay ${money(booking.total_amount)}`}</button>
          <button class="btn ghost" id="release" ${paying ? 'disabled' : ''}>Release</button></div>`);
      $$('[data-m]', side).forEach((b) => b.addEventListener('click', () => { method = b.dataset.m; drawSide(); }));
      $('#scn', side)?.addEventListener('change', (e) => { scenario = e.target.value; });
      $('#pay', side).addEventListener('click', pay);   // payKey is reused on repeated clicks, so a double click cannot charge twice
      $('#release', side).addEventListener('click', releaseHold);
      return;
    }
    const ids = [...selected].sort((a, b) => a - b);
    const total = ids.reduce((n, i) => n + seats.get(i).price, 0);
    if (!ids.length) {
      mount(side, html`<h2>Your seats</h2><p class="muted">${canBuy || isCounter ? `Tap seats to select up to ${MAX_SEATS}. You'll hold them for 5 minutes while you pay.` : role ? 'View only. Sign in as a customer to book.' : 'Sign in to book. You can still explore the seat map and 3D view.'}</p>
        ${!user ? html`<a class="btn primary" href="#/login" id="signin">Sign in to book</a>` : ''}`);
      $('#signin', side)?.addEventListener('click', () => sessionStorage.setItem('tf_return', `/show/${showId}`));
      return;
    }
    mount(side, html`<h2>Your seats</h2>
      ${ids.map((i) => { const s = seats.get(i); return html`<div class="summary-line"><span>${s.row}${s.number} <span class="muted small">${s.category.toLowerCase()}</span></span><span>${money(s.price)}</span></div>`; })}
      <hr style="border:0;border-top:1px solid var(--line)"><div class="summary-line"><b>Total</b><b>${money(total)}</b></div>
      ${isCounter ? html`<button class="btn ok block" id="go">Sell at counter (cash)</button>` : html`<button class="btn primary block" id="go">${user ? `Hold seats for 5 minutes` : 'Sign in to continue'}</button>`}
      <button class="btn ghost block small" id="clear" style="margin-top:.5rem">Clear selection</button>`);
    $('#go', side).addEventListener('click', (e) => { e.target.disabled = true; (isCounter ? counterSale() : reserve()).finally(() => { if (e.target.isConnected) e.target.disabled = false; }); });
    $('#clear', side).addEventListener('click', () => { selected.clear(); paintAll(); drawSide(); });
  }

  paintAll(); drawSide();
  const seed = data.seats.find((s) => s.status === 'AVAILABLE' && s.row_index >= Math.floor(rows.length / 2)) || data.seats[0];
  if (aud && new URLSearchParams(location.hash.split('?')[1] || '').has('view')) preview(seed.id);

  return () => { stopTimers(); closeSocket?.(); aud?.dispose(); };
}
