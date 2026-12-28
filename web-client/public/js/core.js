// Sesión, llamadas a la API, avisos y cuentas regresivas. Compartido por todas las pantallas.

const CLIENT_TIMEOUT_MS = 5000; // SAD 4.4: 5 s; el peor checkout responde en 4,2 s (IMP-25)
const SESSION = 'ticketguard';

// --- Sesión: por pestaña, para poder usar dos usuarios a la vez ----------------

export const session = JSON.parse(sessionStorage.getItem(SESSION) || '{}');

export function save(changes = {}) {
  Object.assign(session, changes);
  sessionStorage.setItem(SESSION, JSON.stringify(session));
}

/** Borra todo lo de la compra en curso; la sesión de auth se conserva salvo que se pida. */
export function resetSession(values = {}, { keepAuth = true } = {}) {
  const { auth } = session;
  for (const k of Object.keys(session)) delete session[k];
  if (keepAuth && auth) session.auth = auth;
  save(values);
}

export function go(page, flash) {
  if (flash) save({ flash });
  location.assign(page);
}

const never = () => new Promise(() => {});

/** Muestra el aviso que dejó la pantalla anterior. */
export function showFlash() {
  if (session.flash) {
    notice(session.flash.text, session.flash.kind);
    delete session.flash;
    save();
  }
}

// demo.json simula catalog (eventos y planos) y profile (nombres y amigos). Lo escribe el seeder.
export async function loadDemo() {
  const r = await fetch('/demo/demo.json', { cache: 'no-store' });
  if (!r.ok) throw new Error('Faltan los datos de la demo: el seeder no ha terminado (o reinicia los datos).');
  return r.json();
}

// --- Sesión de auth-service (SAD 4.5): access token de 15 min, refresh token de 7 días ---

const REFRESH_MARGIN_MS = 60_000; // se renueva si al access token le queda menos de 1 min
const loggedIn = () => Boolean(session.auth && session.auth.refreshExp > Date.now());
export const currentUser = () => (loggedIn() ? session.auth.user : null);

function keepTokens(data) {
  const now = Date.now();
  save({
    auth: {
      access: data.access_token, accessExp: now + data.expires_in * 1000,
      refresh: data.refresh_token, refreshExp: now + data.refresh_expires_in * 1000, user: data.user,
    },
  });
}

/** Llamada a /v1/auth sin token de usuario. */
export async function authRequest(path, body, headers = {}) {
  let r;
  let data = null;
  try {
    r = await fetch(`/v1/auth/${path}`, {
      method: 'POST', cache: 'no-store', body: JSON.stringify(body), signal: AbortSignal.timeout(CLIENT_TIMEOUT_MS),
      headers: { 'Content-Type': 'application/json', 'X-Request-ID': crypto.randomUUID(), ...headers },
    });
    const text = await r.text();
    data = text && /json/.test(r.headers.get('content-type') || '') ? JSON.parse(text) : null;
  } catch {
    throw new ApiError(0, { code: 'network', detail: 'No hubo respuesta del servidor.' }, 5);
  }
  if (!r.ok) throw new ApiError(r.status, data || {}, Number(r.headers.get('retry-after')) || null);
  return { status: r.status, data };
}

export async function login(email, password) {
  const { data } = await authRequest('login', { email, password });
  keepTokens(data);
  return data.user;
}

/** La sesión terminó (refresh token vencido o rechazado): a iniciar sesión y volver aquí después. */
function sessionEnded(text = 'Tu sesión terminó. Inicia sesión de nuevo.') {
  resetSession({}, { keepAuth: false });
  go(`/login.html?next=${encodeURIComponent(location.pathname + location.search)}`, { text, kind: 'error' });
  return never();
}

let refreshing = null; // una sola renovación a la vez, aunque haya llamadas en paralelo
async function refreshTokens() {
  refreshing ||= (async () => {
    try {
      const { data } = await authRequest('refresh', { refresh_token: session.auth.refresh });
      keepTokens(data);
    } catch (e) {
      if (e.status === 401 || e.status === 422) return sessionEnded();
      throw e; // sin respuesta o 503: se reintenta como cualquier otra llamada
    } finally {
      refreshing = null;
    }
    return undefined;
  })();
  return refreshing;
}

async function accessToken() {
  if (!loggedIn()) return sessionEnded();
  if (session.auth.accessExp - Date.now() < REFRESH_MARGIN_MS) await refreshTokens();
  return session.auth.access;
}

export async function logout() {
  const refresh = session.auth?.refresh;
  resetSession({}, { keepAuth: false });
  if (refresh) await authRequest('logout', { refresh_token: refresh }).catch(() => {});
  go('/login.html', { text: 'Cerraste sesión.', kind: 'info' });
}

/** Nombre del perfil simulado; si la cuenta es nueva, la parte local del correo. */
export function profileOf(demo, user) {
  const p = demo?.profiles?.find((x) => x.user_id === user.user_id);
  return { ...user, name: p?.name || user.email.split('@')[0], friends: p?.friends || [] };
}

/** Cabecera: nombre, "Mi cuenta" y "Cerrar sesión"; sin sesión, enlaces para entrar. */
export function renderHeader(demo) {
  const box = document.getElementById('who');
  if (!box) return;
  const user = currentUser();
  if (!user) {
    box.replaceChildren(el('a', { href: '/login.html', textContent: 'Iniciar sesión' }), ' · ',
      el('a', { href: '/register.html', textContent: 'Crear cuenta' }));
    return;
  }
  const out = el('button', { type: 'button', className: 'small', id: 'logout', textContent: 'Cerrar sesión' });
  out.onclick = logout;
  box.replaceChildren(el('span', { id: 'username', textContent: profileOf(demo, user).name }), ' ',
    el('a', { href: '/account.html', textContent: 'Mi cuenta' }), ' ', out);
}

/**
 * Exige sesión y (salvo needEvent: false) el evento elegido en el inicio.
 * Devuelve { demo, user, event, api }.
 */
export async function start({ needEvent = true } = {}) {
  let demo;
  try {
    demo = await loadDemo();
  } catch (e) {
    notice(e.message, 'error');
    return never();
  }
  if (!loggedIn()) return sessionEnded('Inicia sesión para continuar.');
  renderHeader(demo);
  const event = demo.events.find((e) => e.event_id === session.eventId) || null;
  if (needEvent && !event) {
    location.replace('/');
    return never();
  }
  const user = profileOf(demo, session.auth.user);
  const ctx = { demo, user, event, api: (m, p, o) => call(event, m, p, o) };
  showFlash();
  return ctx;
}

// --- API -----------------------------------------------------------------------

export class ApiError extends Error {
  constructor(status, problem = {}, retryAfter = null) {
    super(problem.detail || problem.title || `HTTP ${status}`);
    Object.assign(this, { status, problem, retryAfter, code: problem.code || 'http_error' });
  }

  /** No se sabe si la petición tuvo efecto, o no lo tuvo: se repite con la misma clave. */
  get retryable() {
    return this.status === 0 || this.status === 429 || this.status >= 500;
  }
}

let skew = 0; // reloj del servidor − reloj del navegador
export const serverNow = () => Date.now() + skew;

async function call(event, method, path, options = {}, retried = false) {
  const { body, key, pass } = options;
  const headers = { Authorization: `Bearer ${await accessToken()}`, 'X-Request-ID': crypto.randomUUID() };
  if (event) headers['X-Event-ID'] = event.event_id;
  if (body) headers['Content-Type'] = 'application/json';
  if (key) headers['Idempotency-Key'] = key;
  if (pass) headers['X-Admission-Pass'] = pass;
  let r;
  let data = null;
  try {
    r = await fetch(path, {
      method, headers, body: body && JSON.stringify(body), cache: 'no-store',
      signal: AbortSignal.timeout(CLIENT_TIMEOUT_MS),
    });
    const text = await r.text();
    data = text && /json/.test(r.headers.get('content-type') || '') ? JSON.parse(text) : null; // un 204 no trae cuerpo
  } catch {
    throw new ApiError(0, { code: 'network', detail: 'No hubo respuesta del servidor.' }, 5);
  }
  const date = Date.parse(r.headers.get('date'));
  // Date tiene resolución de segundos: solo corrige relojes realmente desajustados.
  if (date) skew = Math.abs(date - Date.now()) < 3000 ? 0 : date - Date.now();
  if (r.status === 401 && (data?.code || 'unauthorized') === 'unauthorized') {
    // Token vencido antes de lo previsto (reloj desajustado): se renueva y se repite una vez.
    if (retried) return sessionEnded();
    await refreshTokens();
    return call(event, method, path, options, true);
  }
  if (!r.ok) throw new ApiError(r.status, data || {}, Number(r.headers.get('retry-after')) || null);
  return { status: r.status, data };
}

const TEXT = {
  network: 'No hubo respuesta del servidor.',
  service_unavailable: 'El servicio no está disponible en este momento.',
  payment_unavailable: 'Los pagos no están disponibles en este momento. Tu retención se conserva.',
  too_many_requests: 'Demasiadas peticiones seguidas.',
  queue_not_open: 'La fila todavía no está abierta.',
  account_not_verified: 'Tu cuenta no está verificada: no puedes comprar.',
  event_not_found: 'El evento no existe.',
  sale_not_open: 'La venta no está abierta en este momento.',
  seats_unavailable: 'Alguno de los asientos ya no está libre. Elige otros.',
  seats_not_contiguous: 'Elige de 1 a 6 asientos contiguos de la misma fila.',
  already_has_ticket: 'Ya tienes una compra confirmada para este evento.',
  beneficiary_already_has_ticket: 'Una de las personas ya tiene asiento en este evento.',
  admission_expired: 'Tu turno venció por inactividad.',
  invalid_admission_pass: 'Tu turno ya terminó.',
  attempts_exhausted: 'Agotaste los 3 intentos de este turno. Puedes volver a la fila.',
  admission_not_ready: 'Tu turno aún se está registrando.',
  hold_expired: 'La retención venció y los asientos se liberaron.',
  not_friend: 'Solo puedes asignar asientos a tus amigos.',
  friendship_too_recent: 'La amistad es demasiado reciente para esta venta.',
  duplicate_beneficiary: 'Cada asiento necesita una persona distinta.',
  invalid_credentials: 'El correo o la contraseña no son correctos.',
  email_taken: 'Ese correo ya tiene una cuenta. Inicia sesión o recupera tu contraseña.',
  token_expired: 'El enlace venció o ya se usó. Pide uno nuevo.',
  validation_error: 'Revisa los datos: la contraseña debe tener de 8 a 128 caracteres.',
};
export function explain(e) {
  return TEXT[e.problem?.reason] || TEXT[e.code] || `${e.message} (${e.code})`;
}

// --- Pantalla ------------------------------------------------------------------

export const $ = (id) => document.getElementById(id);
export const show = (id, visible = true) => { $(id).hidden = !visible; };

export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

let noticeTimer;
export function notice(text, kind = 'info') {
  clearInterval(noticeTimer);
  const box = $('notice');
  box.className = `notice ${kind}`;
  box.replaceChildren(el('span', { textContent: text }));
  box.hidden = !text;
}

/** Aviso con cuenta atrás; al llegar a 0 (o antes, si el usuario lo pide) llama a `retry`. */
export function retryNotice(e, retry, { auto = false } = {}) {
  let left = e.retryAfter || 5;
  notice(explain(e), 'error');
  const label = el('span');
  const button = el('button', { type: 'button', className: 'small', textContent: 'Reintentar' });
  const tick = () => {
    button.disabled = left > 0;
    label.textContent = left > 0 ? ` Reintento disponible en ${left} s. ` : ' ';
    if (left <= 0) {
      clearInterval(noticeTimer);
      if (auto) button.click();
    }
    left -= 1;
  };
  button.onclick = () => { notice(''); retry(); };
  $('notice').append(label, button);
  noticeTimer = setInterval(tick, 1000);
  tick();
}

/** Repite una consulta hasta que responda; muestra el motivo mientras tanto. */
export async function persist(fn) {
  for (;;) {
    try {
      const value = await fn();
      return value;
    } catch (e) {
      if (!(e instanceof ApiError) || !e.retryable) throw e;
      await new Promise((resolve) => { retryNotice(e, resolve, { auto: true }); });
    }
  }
}

export const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });

export function countdown(node, until, onEnd) {
  const end = Date.parse(until);
  const tick = () => {
    const left = Math.max(0, Math.ceil((end - serverNow()) / 1000));
    node.textContent = `${String(Math.floor(left / 60)).padStart(2, '0')}:${String(left % 60).padStart(2, '0')}`;
    node.classList.toggle('urgent', left <= 60);
    if (left === 0) {
      clearInterval(timer);
      onEnd();
    }
  };
  const timer = setInterval(tick, 500);
  tick();
  return () => clearInterval(timer);
}

export const money = (m) => new Intl.NumberFormat('es-MX', { style: 'currency', currency: m.currency })
  .format(m.amount_minor / 100);

/** Índice del plano: seat_id → zona, fila y número. */
export function seatIndex(event) {
  const index = new Map();
  for (const zone of event.zones) {
    for (const row of zone.rows) {
      for (const s of row.seats) index.set(s.seat_id, { ...s, zone, row });
    }
  }
  return index;
}
export function seatLabel(index, id) {
  const s = index.get(id);
  return s ? `${s.zone.name}, fila ${s.row.row_id.split('-R')[1] ?? s.row.row_id}, asiento ${s.number}` : id;
}
export function personName(demo, user, id) {
  if (id === user.user_id) return `${user.name} (tú)`;
  return demo.profiles.find((u) => u.user_id === id)?.name || id;
}

/** Clave de idempotencia de una operación: la misma mientras no haya respuesta definitiva. */
export function operationKey(name, body) {
  const signature = JSON.stringify(body);
  const keys = session.keys || {};
  if (keys[name]?.signature !== signature) {
    keys[name] = { signature, key: crypto.randomUUID() };
    save({ keys });
  }
  return keys[name].key;
}
export function endOperation(name) {
  if (session.keys) delete session.keys[name];
  save();
}

/** El pase terminó: volver a la fila sin que un ADMITTED atrasado devuelva a los asientos. */
export function passEnded(text, kind = 'error') {
  save({ deadPass: session.pass, pass: null });
  go('/queue.html', { text, kind });
}

export async function activeHold(ctx) {
  const { data } = await ctx.api('GET', `/v1/holds?event_id=${ctx.event.event_id}&status=active`);
  return data.items[0] || null;
}

export function openHold(hold, replace = false) {
  const page = hold.status === 'PAYING' && hold.order_id
    ? `/order.html?id=${hold.order_id}` : `/checkout.html?hold=${hold.id}`;
  if (replace) location.replace(page); else location.assign(page);
}
