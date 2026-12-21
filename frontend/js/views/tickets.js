import { html, fmtDateTime, money } from '../util.js';

export function ticketCards(booking) {
  const { show } = booking;
  return booking.seats.map((s) => {
    const t = s.ticket;
    if (!t) return '';
    const cls = t.status === 'USED' ? 'used' : t.status === 'CANCELLED' ? 'cancelled' : '';
    const chip = t.status === 'VALID' ? html`<span class="chip ok">Valid</span>` : t.status === 'USED' ? html`<span class="chip">Used</span>` : html`<span class="chip bad">Cancelled</span>`;
    return html`
      <div class="ticket ${cls}">
        <div>
          <div class="muted small">${show.theatre} · ${show.screen}</div>
          <div><b>${show.movie}</b></div>
          <div class="muted small">${fmtDateTime(show.start_time)}</div>
          <div class="row" style="margin-top:.4rem"><span class="seat-big">${s.label}</span>${chip}<span class="chip">${s.category.toLowerCase()}</span><span class="muted small">${money(s.price)}</span></div>
          <div class="muted small" style="margin-top:.3rem">Ref ${booking.reference}. Show this QR at the entrance. One scan only.</div>
        </div>
        <img src="/api/tickets/qr/${encodeURIComponent(t.token)}.png" alt="QR code for seat ${s.label}" width="112" height="112">
      </div>`;
  });
}
