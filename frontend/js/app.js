import { session, clearSession } from './api.js';
import { $, html, mount, esc } from './util.js';
import { loginView, registerView } from './views/auth.js';
import { moviesView, movieView } from './views/movies.js';
import { showView } from './views/show.js';
import { bookingsView, supportView } from './views/bookings.js';
import { theatreView, checkerView } from './views/staff.js';
import { adminView } from './views/admin.js';

const routes = [
  [/^\/?$/, moviesView],
  [/^\/movie\/(\d+)$/, movieView],
  [/^\/show\/(\d+)$/, showView],
  [/^\/login$/, loginView],
  [/^\/register$/, registerView],
  [/^\/bookings$/, bookingsView],
  [/^\/support$/, supportView],
  [/^\/theatre$/, theatreView],
  [/^\/checker$/, checkerView],
  [/^\/admin$/, adminView],
];

let cleanup = null;
const app = document.getElementById('app');

function renderNav() {
  const u = session.user;
  const here = location.hash.slice(1) || '/';
  const link = (href, label) => html`<a href="#${href}" class="${here === href ? 'active' : ''}">${label}</a>`;
  const items = [link('/', 'Movies')];
  if (u?.role === 'customer') items.push(link('/bookings', 'My bookings'), link('/support', 'Support'));
  if (u?.role === 'theatre') items.push(link('/theatre', 'Theatre portal'));
  if (u?.role === 'checker') items.push(link('/checker', 'Scan tickets'));
  if (u?.role === 'admin') items.push(link('/admin', 'Admin'), link('/checker', 'Scan tickets'));
  if (u) items.push(html`<span class="who">${u.name}</span>`, html`<button id="logout">Sign out</button>`);
  else items.push(link('/login', 'Sign in'), html`<a class="btn primary small" href="#/register">Create account</a>`);
  mount($('#nav'), html`${items}`);
  $('#logout')?.addEventListener('click', () => { clearSession(); location.hash = '#/'; renderNav(); route(); });
}

export function go(path) { location.hash = '#' + path; }

async function route() {
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  const path = location.hash.slice(1).split('?')[0] || '/';
  renderNav();
  for (const [re, handler] of routes) {
    const m = path.match(re);
    if (m) {
      try {
        const result = await handler(app, m.slice(1), { query: new URLSearchParams(location.hash.split('?')[1] || '') });
        if (typeof result === 'function') cleanup = result;
      } catch (err) {
        mount(app, html`<div class="card center"><h2>Something went wrong</h2><p class="muted">${err.message}</p><a class="btn" href="#/">Back to movies</a></div>`);
      }
      app.focus({ preventScroll: true });
      window.scrollTo(0, 0);
      return;
    }
  }
  mount(app, html`<div class="card center"><h2>Page not found</h2><a class="btn" href="#/">Back to movies</a></div>`);
}

window.addEventListener('hashchange', route);
window.addEventListener('tf:session', () => { renderNav(); });
route();
