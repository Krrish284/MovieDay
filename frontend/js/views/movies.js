import { api, session } from '../api.js';
import { $, $$, html, mount, money, fmtDay, fmtTime, dayKey, posterStyle, stars, toast } from '../util.js';

let city = (() => { try { return localStorage.getItem('tf_city') || ''; } catch { return ''; } })();
let tab = 'NOW_SHOWING';

const skeleton = html`<div class="movie-grid">${[1, 2, 3, 4].map(() => html`<div class="skeleton" style="aspect-ratio:2/3"></div>`)}</div>`;

// Real TMDB poster when we have one, otherwise the generated gradient poster.
const BADGE_BG = 'background:#000c;border-color:#fff3;color:#fff';
function posterBlock(m, badge = '') {
  if (m.poster_url) {
    return html`<div class="poster" role="img" aria-label="Poster for ${m.title}" style="background:#111 url('${m.poster_url}') center/cover no-repeat">${badge}</div>`;
  }
  return html`<div class="poster" style="${posterStyle(m.hue)}">${badge}<div class="t">${m.title}</div></div>`;
}

export async function moviesView(root) {
  mount(root, skeleton);
  const [cities, movies] = await Promise.all([api('/cities'), api(`/movies${city ? `?city=${encodeURIComponent(city)}` : ''}`)]);

  const draw = () => {
    const list = movies.filter((m) => (tab === 'NOW_SHOWING' ? m.state === 'NOW_SHOWING' : m.state === 'COMING_SOON'));
    mount(root, html`
      <div class="hero">
        <div><h1>${tab === 'NOW_SHOWING' ? 'Movies around you' : 'Coming soon'}</h1>
          <p class="muted">Live seat availability. Pick a seat, preview the view in 3D, and hold it for 5 minutes while you pay.</p></div>
        <div class="row">
          <div class="tabs" role="tablist"><button data-tab="NOW_SHOWING" class="${tab === 'NOW_SHOWING' ? 'on' : ''}">Now showing</button><button data-tab="COMING_SOON" class="${tab === 'COMING_SOON' ? 'on' : ''}">Coming soon</button></div>
          <select id="city" aria-label="City" style="width:auto"><option value="">All cities</option>${cities.map((c) => html`<option ${c === city ? 'selected' : ''}>${c}</option>`)}</select>
        </div>
      </div>
      ${list.length ? html`<div class="movie-grid">${list.map(card)}</div>` : html`<div class="card center muted">No movies here yet${city ? ` in ${city}` : ''}.</div>`}`);
    $$('[data-tab]', root).forEach((b) => b.addEventListener('click', () => { tab = b.dataset.tab; draw(); }));
    $('#city', root).addEventListener('change', (e) => { city = e.target.value; try { localStorage.setItem('tf_city', city); } catch { /* ignore */ } moviesView(root); });
  };
  draw();
}

function card(m) {
  const style = m.poster_url ? BADGE_BG : '';
  const badge = m.state === 'NOW_SHOWING' ? html`<span class="chip ok badge" style="${style}">${m.upcoming_shows} shows</span>` : html`<span class="chip info badge" style="${style}">Releases ${fmtDay(m.release_date)}</span>`;
  return html`
    <a class="movie-card" href="#/movie/${m.id}">
      ${posterBlock(m, badge)}
      <div class="meta">
        ${m.poster_url ? html`<b>${m.title}</b>` : ''}
        <span class="stars" title="${m.rating} / 5">${m.review_count ? stars(m.rating) : '☆☆☆☆☆'} <span class="muted small">${m.review_count ? `${m.rating} (${m.review_count})` : 'No reviews yet'}</span></span>
        <span class="muted small">${m.genre} · ${m.language} · ${m.duration_min} min</span>
        <span class="muted small">${m.tickets_sold.toLocaleString('en-IN')} tickets sold</span>
      </div>
    </a>`;
}

export async function movieView(root, [id]) {
  mount(root, html`<div class="skeleton" style="height:300px"></div>`);
  const m = await api(`/movies/${id}${city ? `?city=${encodeURIComponent(city)}` : ''}`);
  const canReview = session.user?.role === 'customer';

  const showChips = (shows) => shows.map((s) => {
    const cls = s.available === 0 ? 'out' : s.available / s.total < 0.2 ? 'low' : '';
    return html`<a class="show-chip ${cls}" href="#/show/${s.id}" title="${s.screen}">
      <b>${fmtTime(s.start_time)}</b><span>${s.available === 0 ? 'Sold out' : `${s.available} left`} · from ${money(s.price_min)}</span></a>`;
  });

  const byDay = (shows) => {
    const groups = new Map();
    shows.forEach((s) => { const k = dayKey(s.start_time); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(s); });
    return [...groups.values()].map((g) => html`<div class="day-title">${fmtDay(g[0].start_time)}</div><div class="show-chips">${showChips(g)}</div>`);
  };

  mount(root, html`
    <a class="muted small" href="#/">← All movies</a>
    <div class="movie-hero" style="margin-top:.8rem">
      ${posterBlock(m)}
      <div class="stack">
        <h1>${m.title}</h1>
        <div class="row"><span class="chip">${m.genre}</span><span class="chip">${m.language}</span><span class="chip">${m.duration_min} min</span>
          <span class="stars">${m.review_count ? stars(m.rating) : ''}</span><span class="muted small">${m.review_count ? `${m.rating}/5 from ${m.review_count} reviews` : 'No reviews yet'}</span></div>
        <p>${m.description}</p>
        <p class="muted">${m.tickets_sold.toLocaleString('en-IN')} tickets sold so far</p>
      </div>
    </div>
    <h2>Showtimes</h2>
    ${m.theatres.length ? m.theatres.map((t) => html`<div class="card" style="margin-bottom:1rem"><div class="row between"><h3>${t.name}</h3><span class="muted small">${t.address}</span></div>${byDay(t.shows)}</div>`)
      : html`<div class="card muted">No upcoming shows${city ? ` in ${city}` : ''}.</div>`}
    <h2 style="margin-top:2rem">Reviews</h2>
    ${canReview ? html`<form id="rf" class="card stack" style="max-width:560px"><div class="row"><label for="rating" style="margin:0">Your rating</label>
      <select id="rating" style="width:auto">${[5, 4, 3, 2, 1].map((n) => html`<option value="${n}">${n} ★</option>`)}</select></div>
      <textarea id="comment" rows="2" maxlength="1000" placeholder="What did you think?"></textarea>
      <button class="btn small" style="width:fit-content">Post review</button>
      <span class="muted small">Only customers who booked this movie can review it.</span></form>` : ''}
    <div class="stack" style="margin-top:1rem">${m.reviews.length ? m.reviews.map((r) => html`<div class="card"><span class="stars">${stars(r.rating)}</span> <b>${r.name}</b> <span class="muted small">${fmtDay(r.created_at)}</span><p style="margin:.3rem 0 0">${r.comment}</p></div>`) : html`<p class="muted">Be the first to review.</p>`}</div>`);

  $('#rf', root)?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try { await api(`/movies/${id}/reviews`, { method: 'POST', body: { rating: +$('#rating').value, comment: $('#comment').value } }); toast('Thanks for your review!', 'success'); movieView(root, [id]); }
    catch (err) { toast(err.message, 'error'); }
  });
}
