import { api, setSession, ApiError } from '../api.js';
import { $, html, mount, toast } from '../util.js';

const HOME = { customer: '/', theatre: '/theatre', checker: '/checker', admin: '/admin' };

function afterLogin(user) {
  window.dispatchEvent(new Event('tf:session'));
  const back = sessionStorage.getItem('tf_return');
  sessionStorage.removeItem('tf_return');
  location.hash = '#' + (back || HOME[user.role] || '/');
}

export function loginView(root) {
  mount(root, html`
    <form class="card form stack" id="f" novalidate>
      <h1>Welcome back</h1>
      <div class="field"><label for="email">Email</label><input id="email" type="email" autocomplete="username" required></div>
      <div class="field"><label for="pw">Password</label><input id="pw" type="password" autocomplete="current-password" required></div>
      <div class="error-text" id="err" role="alert"></div>
      <button class="btn primary block" type="submit">Sign in</button>
      <p class="muted small center">New here? <a href="#/register" style="text-decoration:underline">Create an account</a></p>
      <details class="small muted"><summary>Demo accounts</summary>
        <p>Customer: customer@MovieDay.dev / password123<br>
        Second customer: customer2@MovieDay.dev / password123<br>
        Theatre manager: theatre1@MovieDay.dev / password123<br>
        Gate staff: checker1@MovieDay.dev / password123<br>
        Admin: admin@MovieDay.dev / admin123</p></details>
    </form>`);
  $('#f').addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector('button'); btn.disabled = true;
    try {
      const out = await api('/auth/login', { method: 'POST', body: { email: $('#email').value.trim(), password: $('#pw').value } });
      setSession(out.token, out.user); afterLogin(out.user);
    } catch (err) { $('#err').textContent = err instanceof ApiError ? err.message : 'Sign in failed'; btn.disabled = false; }
  });
}

export function registerView(root) {
  mount(root, html`
    <form class="card form stack" id="f" novalidate>
      <h1>Create your account</h1>
      <div class="field"><label for="name">Full name</label><input id="name" autocomplete="name" required minlength="2"></div>
      <div class="field"><label for="email">Email</label><input id="email" type="email" autocomplete="email" required></div>
      <div class="field"><label for="phone">Phone (optional)</label><input id="phone" type="tel" autocomplete="tel"></div>
      <div class="field"><label for="pw">Password (min 8 characters)</label><input id="pw" type="password" autocomplete="new-password" minlength="8" required></div>
      <div class="error-text" id="err" role="alert"></div>
      <button class="btn primary block" type="submit">Create account</button>
      <p class="muted small center">Already registered? <a href="#/login" style="text-decoration:underline">Sign in</a></p>
    </form>`);
  $('#f').addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector('button'); btn.disabled = true;
    try {
      const out = await api('/auth/register', { method: 'POST', body: { name: $('#name').value, email: $('#email').value.trim(), phone: $('#phone').value || null, password: $('#pw').value } });
      setSession(out.token, out.user); toast('Account created. Welcome!', 'success'); afterLogin(out.user);
    } catch (err) { $('#err').textContent = err.message; btn.disabled = false; }
  });
}
