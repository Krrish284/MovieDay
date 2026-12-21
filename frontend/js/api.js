// REST client + session storage.

function read(key) { try { return localStorage.getItem(key); } catch { return null; } }
function write(key, val) { try { val === null ? localStorage.removeItem(key) : localStorage.setItem(key, val); } catch { /* private mode */ } }

export const session = {
  token: read('tf_token'),
  user: (() => { try { return JSON.parse(read('tf_user') || 'null'); } catch { return null; } })(),
};

export function setSession(token, user) {
  session.token = token; session.user = user;
  write('tf_token', token); write('tf_user', user ? JSON.stringify(user) : null);
}
export const clearSession = () => setSession(null, null);

export class ApiError extends Error {
  constructor(status, data) {
    super(data?.detail || `Request failed (${status})`);
    this.status = status; this.code = data?.code; this.data = data || {};
  }
}

export async function api(path, { method = 'GET', body, headers = {} } = {}) {
  const opts = { method, headers: { ...headers } };
  if (session.token) opts.headers.Authorization = `Bearer ${session.token}`;
  if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  let res;
  try { res = await fetch(`/api${path}`, opts); }
  catch { throw new ApiError(0, { detail: 'Cannot reach the server. Check your connection.' }); }
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (res.status === 401 && session.token) { clearSession(); window.dispatchEvent(new Event('tf:session')); }
  if (!res.ok) throw new ApiError(res.status, data);
  return data;
}

export function showSocket(showId, onMessage, onState) {
  let ws, closed = false, retry = 0, pinger;
  const connect = () => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    ws = new WebSocket(`${proto}://${location.host}/ws/shows/${showId}`);
    ws.onopen = () => { const again = retry > 0; retry = 0; onState?.('live', again); pinger = setInterval(() => ws.readyState === 1 && ws.send('ping'), 25000); };
    ws.onmessage = (e) => { try { onMessage(JSON.parse(e.data)); } catch { /* pong */ } };
    ws.onclose = () => {
      clearInterval(pinger); onState?.('offline');
      if (!closed) setTimeout(connect, Math.min(8000, 500 * 2 ** retry++));
    };
  };
  connect();
  return () => { closed = true; clearInterval(pinger); ws?.close(); };
}
