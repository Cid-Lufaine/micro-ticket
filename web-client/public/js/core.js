// Session, API calls, notices and countdowns. Shared by every screen.

const CLIENT_TIMEOUT_MS = 5000; // SAD 4.4: 5 s; the worst checkout answers in 4.2 s (IMP-25)
const SESSION = 'ticketguard';
const THEME_KEY = 'ticketguard-theme';

// --- Theme: White & Blue (light default) + Navy Dark Mode (P4 style) -----------

function applyTheme(theme) {
  const next = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem(THEME_KEY, next); } catch { /* ignore */ }
  const btn = document.getElementById('btn-theme');
  if (btn) {
    btn.title = next === 'dark' ? 'Switch to light mode' : 'Switch to dark mode';
    btn.replaceChildren(svgIcon(next === 'dark' ? 'sun' : 'moon'));
  }
}

function initTheme() {
  let saved = null;
  try { saved = localStorage.getItem(THEME_KEY); } catch { /* ignore */ }
  applyTheme(saved === 'dark' ? 'dark' : 'light');
}

function svgIcon(kind) {
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  const add = (tag, attrs) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    svg.append(node);
  };
  if (kind === 'shield') {
    svg.setAttribute('viewBox', '0 0 64 64');
    svg.setAttribute('width', '38');
    svg.setAttribute('height', '38');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('aria-hidden', 'true');
    add('path', {
      class: 'logo-shield',
      d: 'M32 3 Q22 10 11 11 L11 24 A5.5 5.5 0 0 1 11 35 C11 47 21 55 32 60 C43 55 53 47 53 35 A5.5 5.5 0 0 1 53 24 L53 11 Q42 10 32 3 Z',
    });
    add('path', {
      class: 'logo-lock-shackle',
      'stroke-width': '4.2',
      'stroke-linecap': 'round',
      d: 'M25.5 27 V23 A6.5 6.5 0 0 1 38.5 23 V27',
    });
    add('rect', {
      class: 'logo-lock-body',
      x: '20.5', y: '26.5', width: '23', height: '18.5', rx: '3.6',
    });
    add('path', {
      class: 'logo-check',
      'stroke-width': '4',
      'stroke-linecap': 'butt',
      'stroke-linejoin': 'miter',
      d: 'M25.5 35.5 L30.2 40.2 L45.5 25',
    });
    return svg;
  }
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', '18');
  svg.setAttribute('height', '18');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  if (kind === 'moon') {
    add('path', { d: 'M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z' });
  } else {
    add('circle', { cx: '12', cy: '12', r: '5' });
    for (const [x1, y1, x2, y2] of [
      [12, 1, 12, 3], [12, 21, 12, 23], [4.22, 4.22, 5.64, 5.64], [18.36, 18.36, 19.78, 19.78],
      [1, 12, 3, 12], [21, 12, 23, 12], [4.22, 19.78, 5.64, 18.36], [18.36, 5.64, 19.78, 4.22],
    ]) add('line', { x1: String(x1), y1: String(y1), x2: String(x2), y2: String(y2) });
  }
  return svg;
}

initTheme();

// --- Global Tooltip Portal: renders every "?" SRS tooltip on document.body (z-index 9999)
// so no overflow:auto/hidden ancestor can ever clip it. -------------------------

function initTooltips() {
  if (document.documentElement.classList.contains('js-tips')) return;
  document.documentElement.classList.add('js-tips');
  const portal = document.createElement('div');
  portal.id = 'tip-portal';
  portal.className = 'info-tip-portal';
  portal.setAttribute('role', 'tooltip');
  portal.hidden = true;
  document.body.append(portal);

  let active = null;

  function position(tip) {
    if (window.innerWidth <= 640) {
      portal.style.left = '';
      portal.style.top = '';
      return;
    }
    const rect = tip.getBoundingClientRect();
    const pr = portal.getBoundingClientRect();
    const pad = 12;
    const gap = 8;
    const preferUp = tip.classList.contains('info-tip--up');
    const fitsBelow = rect.bottom + gap + pr.height <= window.innerHeight - pad;
    const fitsAbove = rect.top - gap - pr.height >= pad;
    const placeAbove = (preferUp && fitsAbove) || (!fitsBelow && fitsAbove);
    const top = placeAbove
      ? Math.max(pad, rect.top - gap - pr.height)
      : Math.min(window.innerHeight - pr.height - pad, rect.bottom + gap);
    let left = rect.left;
    if (tip.classList.contains('info-tip--right')) left = rect.right - pr.width;
    else if (tip.classList.contains('info-tip--center')) left = rect.left + rect.width / 2 - pr.width / 2;
    left = Math.max(pad, Math.min(window.innerWidth - pr.width - pad, left));
    portal.style.left = `${Math.round(left)}px`;
    portal.style.top = `${Math.round(top)}px`;
  }

  function open(tip) {
    const src = tip.querySelector('.info-tip-box');
    if (!src) return;
    active = tip;
    portal.replaceChildren(...[...src.children].map((n) => n.cloneNode(true)));
    portal.hidden = false;
    position(tip);
  }

  function close(tip) {
    if (tip && active !== tip) return;
    active = null;
    portal.hidden = true;
  }

  document.addEventListener('mouseover', (ev) => {
    const tip = ev.target.closest?.('.info-tip');
    if (tip) open(tip);
  });
  document.addEventListener('mouseout', (ev) => {
    const tip = ev.target.closest?.('.info-tip');
    if (tip && !tip.contains(ev.relatedTarget)) close(tip);
  });
  document.addEventListener('focusin', (ev) => {
    const tip = ev.target.closest?.('.info-tip');
    if (tip) open(tip);
  });
  document.addEventListener('focusout', (ev) => {
    const tip = ev.target.closest?.('.info-tip');
    if (tip && !tip.contains(ev.relatedTarget)) close(tip);
  });
  window.addEventListener('scroll', () => { if (active) position(active); }, { passive: true, capture: true });
  window.addEventListener('resize', () => { if (active) position(active); }, { passive: true });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initTooltips, { once: true });
} else {
  initTooltips();
}

// --- Session: per tab, so that two users can be used at once --------------------

export const session = JSON.parse(sessionStorage.getItem(SESSION) || '{}');

export function save(changes = {}) {
  Object.assign(session, changes);
  sessionStorage.setItem(SESSION, JSON.stringify(session));
}

/** Deletes everything about the purchase in progress; auth's session is kept unless asked otherwise. */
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

/** Shows the notice left by the previous screen. */
export function showFlash() {
  if (session.flash) {
    notice(session.flash.text, session.flash.kind);
    delete session.flash;
    save();
  }
}

// --- Catalog (public: events, plans, availability) -----------------------------

const QUEUE_OPENS_BEFORE_MS = 15 * 60_000; // queue-service default (QUEUE_OPENS_BEFORE_SALE_MIN)

/** GET on a public catalog route: no token, no event header. */
export async function publicGet(path) {
  let r;
  let data = null;
  try {
    r = await fetch(path, { signal: AbortSignal.timeout(CLIENT_TIMEOUT_MS) });
    data = /json/.test(r.headers.get('content-type') || '') ? await r.json() : null;
  } catch {
    throw new ApiError(0, { code: 'network', detail: 'No response from the server.' }, 5);
  }
  if (!r.ok) throw new ApiError(r.status, data || {}, Number(r.headers.get('retry-after')) || null);
  return data;
}

/** When the queue opens: the event's own time, or the queue-service default before the sale. */
export function queueOpensAt(event) {
  return event.queue_opens_at ? Date.parse(event.queue_opens_at)
    : Date.parse(event.sale_opens_at) - QUEUE_OPENS_BEFORE_MS;
}

/**
 * The event as the purchase screens use it: catalog's event plus its plan, with the price, size and outline of each
 * zone but not its seats, which come from loadZone. Throws ApiError 404 if it does not exist or is not published.
 */
export async function loadEvent(id) {
  const [e, plan] = await Promise.all([publicGet(`/v1/events/${id}`), publicGet(`/v1/events/${id}/plan?view=sections`)]);
  return {
    event_id: e.id, name: e.title, genre: e.genre, status: e.status, city: e.venue.city,
    venue_name: e.venue.name, venue_class: e.venue.venue_class, capacity: plan.zones.reduce((sum, z) => sum + z.on_sale, 0),
    starts_at: e.starts_at, sale_opens_at: e.sale_opens_at, queue_opens_at: e.queue_opens_at,
    cancellation_window_hours: e.cancellation_window_hours,
    zones: plan.zones, plan: plan.plan,
  };
}
/** Seats of one zone: { rows, off_sale, unavailable }. The state is indicative. */
export const loadZone = (event, zone) => publicGet(`/v1/events/${event}/zones/${encodeURIComponent(zone)}/seatmap`);

// --- auth-service session (SAD 4.5): 15 min access token, 7-day refresh token ---

const REFRESH_MARGIN_MS = 60_000; // renewed when the access token has less than 1 min left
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

/** Call to /v1/auth without a user token. */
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
    throw new ApiError(0, { code: 'network', detail: 'The server did not answer.' }, 5);
  }
  if (!r.ok) throw new ApiError(r.status, data || {}, Number(r.headers.get('retry-after')) || null);
  return { status: r.status, data };
}

export async function login(email, password) {
  const { data } = await authRequest('login', { email, password });
  keepTokens(data);
  return data.user;
}

/** The session ended (refresh token expired or rejected): log in and come back here afterwards. */
function sessionEnded(text = 'Your session ended. Log in again.') {
  resetSession({}, { keepAuth: false });
  go(`/login.html?next=${encodeURIComponent(location.pathname + location.search)}`, { text, kind: 'error' });
  return never();
}

let refreshing = null; // a single renewal at a time, even with calls in parallel
async function refreshTokens() {
  refreshing ||= (async () => {
    try {
      const { data } = await authRequest('refresh', { refresh_token: session.auth.refresh });
      keepTokens(data);
    } catch (e) {
      if (e.status === 401 || e.status === 422) return sessionEnded();
      throw e; // no answer or 503: retried like any other call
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
  go('/login.html', { text: 'You logged out.', kind: 'info' });
}

// --- Profile: name and friends of the signed-in user ----------------------------

/**
 * The signed-in user with their profile name, friend ids and a map id → name.
 * A new account's profile is created asynchronously (user.registered): until it exists, or if profile-service
 * is down, the name is the local part of the email and there are no friends.
 */
export async function loadProfile(user = currentUser()) {
  const people = { ...user, name: user.email.split('@')[0], friends: [], names: new Map() };
  try {
    const { data: me } = await call(null, 'GET', '/v1/profile/me');
    if (me.name) people.name = me.name;
    if (user.role === 'user') {
      const { data } = await call(null, 'GET', '/v1/friends?limit=100'); // R4: at most 50 friends
      for (const f of data.items) people.names.set(f.friend_id, f.friend_name || f.friend_email.split('@')[0]);
      // By name: a stable order for the seat lists (the first free friend is suggested for each extra seat).
      people.friends = [...people.names.keys()].sort((a, b) => people.names.get(a).localeCompare(people.names.get(b)));
    }
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
  }
  return people;
}

/** Header: P4-style sticky topbar with shield mark, nav tabs, user chip, theme toggle and log out. */
export async function renderHeader(name) {
  const header = document.querySelector('header');
  const box = document.getElementById('who');
  if (!header || !box) return;

  const user = currentUser();
  const path = location.pathname;
  const isActive = (href) => (href === '/' ? (path === '/' || path === '/index.html') : path === href);

  // Brand lockup (Ticket-shield SVG + ticketguard wordmark + Anti-Resale Platform)
  const brand = el('a', { className: 'brand', href: '/' },
    el('span', { className: 'brand-mark' }, svgIcon('shield')),
    el('span', { className: 'brand-text' },
      el('span', { className: 'brand-name' },
        el('span', { className: 'brand-ticket', textContent: 'ticket' }),
        el('span', { className: 'brand-guard', textContent: 'guard' })),
      el('span', { className: 'brand-sub', textContent: 'Anti-Resale Platform' })));

  // Center pill navigation (strictly separated across User, Artist, and Manager portals)
  const role = user?.role;
  const navItems = role === 'artist'
    ? [
      ['/', 'Concerts'],
      ['/manager.html', 'Offer Concerts'],
      ['/profile.html', 'Artist Profile'],
      ['/account.html', 'My account'],
    ]
    : role === 'manager'
      ? [
        ['/', 'Concerts'],
        ['/manager.html', 'Admin Console'],
        ['/profile.html', 'Manager Profile'],
        ['/account.html', 'My account'],
      ]
      : user
        ? [
          ['/', 'Concerts'],
          ['/tickets.html', 'My tickets'],
          ['/friends.html', 'Friends'],
          ['/profile.html', 'Profile'],
          ['/account.html', 'My account'],
        ]
        : [
          ['/', 'Concerts'],
          ['/tickets.html', 'My tickets'],
        ];
  const nav = el('nav', { className: 'nav-tabs', ariaLabel: 'Main navigation' },
    ...navItems.map(([href, label]) => el('a', {
      href,
      className: `nav-tab${isActive(href) ? ' active' : ''}`,
      textContent: label,
    })));

  // Theme toggle button
  const currentTheme = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  const themeBtn = el('button', {
    type: 'button',
    id: 'btn-theme',
    className: 'icon-btn',
    title: currentTheme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode',
    ariaLabel: 'Toggle theme',
  }, svgIcon(currentTheme === 'dark' ? 'sun' : 'moon'));
  themeBtn.onclick = () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');

  // Right actions inside #who (Log out lives inside My account)
  box.className = 'topbar-actions';
  header.replaceChildren(brand, nav, box);

  if (!user) {
    box.replaceChildren(
      el('a', { href: '/login.html', className: 'button small', textContent: 'Log in' }),
      el('a', { href: '/register.html', className: 'button primary small', textContent: 'Create account' }),
      themeBtn,
    );
  } else {
    const displayName = name || user.email.split('@')[0];
    const nameEl = el('span', { id: 'username', className: 'user-chip-name', textContent: displayName });
    const chip = el('a', { className: 'user-chip', href: '/account.html', title: 'My account & sign out' },
      el('span', { className: 'role-badge', textContent: role || 'user' }),
      nameEl);
    box.replaceChildren(chip, themeBtn);
    if (!name) {
      const loaded = await loadProfile(user);
      nameEl.textContent = loaded.name;
    }
  }
}

/**
 * Requires a session and (unless needEvent: false) the event chosen in the catalogue.
 * Returns { user, event, api }; user has name, friends and names (from profile-service).
 */
export async function start({ needEvent = true, requireRole = needEvent ? 'user' : null } = {}) {
  if (!loggedIn()) return sessionEnded('Log in to continue.');
  const authUser = session.auth.user;
  if (requireRole) {
    const allowed = Array.isArray(requireRole) ? requireRole : [requireRole];
    if (!allowed.includes(authUser.role)) {
      const dest = authUser.role === 'user' ? '/' : '/manager.html';
      const msg = authUser.role === 'user'
        ? 'This console is reserved for artist and manager accounts.'
        : 'Only regular user accounts can buy tickets or manage friends.';
      go(dest, { text: msg, kind: 'error' });
      return never();
    }
  }
  let event = null;
  if (needEvent) {
    if (!session.eventId) {
      location.replace('/');
      return never();
    }
    try {
      event = await loadEvent(session.eventId);
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      if (e.status === 404) {
        go('/', { text: 'That event is no longer available.', kind: 'error' });
        return never();
      }
      notice(`${explain(e)} The catalogue could not be read; reload the page to try again.`, 'error');
      return never();
    }
  }
  await recordVerification();
  const user = await loadProfile(session.auth.user);
  renderHeader(user.name);
  const ctx = { user, event, api: (m, p, o) => call(event, m, p, o) };
  showFlash();
  return ctx;
}

// --- API -----------------------------------------------------------------------

export class ApiError extends Error {
  constructor(status, problem = {}, retryAfter = null) {
    super(problem.detail || problem.title || `HTTP ${status}`);
    Object.assign(this, { status, problem, retryAfter, code: problem.code || 'http_error' });
  }

  /** The request may or may not have had an effect: it is repeated with the same key. */
  get retryable() {
    return this.status === 0 || this.status === 429 || this.status >= 500;
  }
}

let skew = 0; // server clock − browser clock
export const serverNow = () => Date.now() + skew;

async function call(event, method, path, options = {}, retried = false) {
  const { body, key, pass, eventId = event?.event_id } = options; // eventId: screens without a chosen event
  const headers = { Authorization: `Bearer ${await accessToken()}`, 'X-Request-ID': crypto.randomUUID() };
  if (eventId) headers['X-Event-ID'] = eventId;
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
    data = text && /json/.test(r.headers.get('content-type') || '') ? JSON.parse(text) : null; // a 204 has no body
  } catch {
    throw new ApiError(0, { code: 'network', detail: 'The server did not answer.' }, 5);
  }
  const date = Date.parse(r.headers.get('date'));
  // Date has a resolution of seconds: it only corrects clocks that are really off.
  if (date) skew = Math.abs(date - Date.now()) < 3000 ? 0 : date - Date.now();
  if (r.status === 401 && (data?.code || 'unauthorized') === 'unauthorized') {
    // Token expired earlier than expected (clock off): renewed and repeated once.
    if (retried) return sessionEnded();
    await refreshTokens();
    return call(event, method, path, options, true);
  }
  if (!r.ok) throw new ApiError(r.status, data || {}, Number(r.headers.get('retry-after')) || null);
  return { status: r.status, data };
}

const TEXT = {
  network: 'The server did not answer.',
  service_unavailable: 'The service is not available right now.',
  payment_unavailable: 'Payments are not available right now. Your hold is kept.',
  too_many_requests: 'Too many requests in a row.',
  queue_not_open: 'The queue is not open yet.',
  sold_out: 'Every ticket of this event has been sold.',
  account_not_verified: 'Your account is not verified: you cannot buy.',
  event_not_found: 'The event does not exist.',
  sale_not_open: 'The sale is not open right now.',
  seats_unavailable: 'One of the seats is no longer free. Choose others.',
  seats_not_contiguous: 'Choose 1 to 6 adjacent seats in the same row.',
  already_has_ticket: 'You already have a confirmed purchase for this event.',
  beneficiary_already_has_ticket: 'One of the people already has a seat in this event.',
  admission_expired: 'Your turn expired because of inactivity.',
  invalid_admission_pass: 'Your turn has ended.',
  attempts_exhausted: 'You used the 3 attempts of this turn. You can go back to the queue.',
  admission_not_ready: 'Your turn is still being registered.',
  hold_expired: 'The hold expired and the seats were released.',
  not_friend: 'You can only assign seats to your friends.',
  friendship_too_recent: 'The friendship is too recent for this sale.',
  duplicate_beneficiary: 'Each seat needs a different person.',
  invalid_credentials: 'The email or the password is not correct.',
  email_taken: 'That email already has an account. Log in or recover your password.',
  token_expired: 'The link expired or was already used. Ask for a new one.',
  validation_error: 'Check the data: minimum 10 characters, at least 1 uppercase letter, 1 number, and 1 special character.',
  forbidden: 'You do not have permission to perform this action.',
  profile_not_found: 'Your profile is still being created; try again in a moment.',
  friend_limit_reached: 'Friend limit reached (maximum 50 friends per user).',
  daily_request_limit_reached: 'Daily friend request limit reached (maximum 5 requests per 24 hours).',
  invalid_cursor: 'Invalid pagination cursor.',
  venue_date_taken: 'That venue already has an event scheduled on that date.',
  prices_locked: 'Prices can only be edited while the event is in DRAFT or PAUSED status.',
  pause_window_closed: 'A sale cannot be paused within 48 hours of the event start.',
  price_missing: 'Every zone must have a price before publishing the event.',
  invalid_transition: 'This action is not allowed in the event current status.',
  venue_not_found: 'The selected venue does not exist.',
  zone_not_found: 'One of the selected zones does not belong to this venue.',
  cancellation_window_closed: 'Too close to the event to cancel this ticket.',
  not_ticket_holder: 'Only the ticket holder can cancel a ticket.',
};
export function explain(e) {
  return TEXT[e.problem?.reason] || TEXT[e.code] || `${e.message} (${e.code})`;
}

// --- Screen ------------------------------------------------------------------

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

/** Notice with a countdown; at 0 (or earlier, if the user asks) it calls `retry`. */
export function retryNotice(e, retry, { auto = false } = {}) {
  let left = e.retryAfter || 5;
  notice(explain(e), 'error');
  const label = el('span');
  const button = el('button', { type: 'button', className: 'small', textContent: 'Retry' });
  const tick = () => {
    button.disabled = left > 0;
    label.textContent = left > 0 ? ` Retry available in ${left} s. ` : ' ';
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

/** Repeats a query until it answers; shows the reason meanwhile. */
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

/** Rows are read as letters: "01" is A. No venue has more than 26 in a section (a test of catalog checks it). */
export function rowName(number) {
  const n = Number(number);
  return n >= 1 && n <= 26 ? String.fromCharCode(64 + n) : String(number);
}

/** "Section A01, row E, seat 12". catalog builds every seat_id as zone-Rrow-Sseat. */
export function seatLabel(event, id) {
  const [, zoneId, row, seat] = /^(.+)-R([^-]+)-S(\d+)$/.exec(id) || [];
  const zone = event.zones.find((z) => z.zone_id === zoneId);
  return zone ? `${zone.name}, row ${rowName(row)}, seat ${Number(seat)}` : id;
}
/** Name of the user or one of their friends (profile-service); anyone else shows a short id. */
export function personName(user, id) {
  if (id === user.user_id) return `${user.name} (you)`;
  return user.names.get(id) || `#${id.slice(0, 8)}`;
}

/** Idempotency key of an operation: the same one until there is a final answer. */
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

/** The pass ended: back to the queue without a late ADMITTED returning to the seats. */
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

// --- Shared helpers added for Profile, Friends and Manager screens (K3) --------

/** Authenticated call with an explicit X-Event-ID header (e.g., manager sales totals). */
export function callWithEvent(eventId, method, path, options = {}) {
  return call(eventId ? { event_id: eventId } : null, method, path, options);
}

/** Human-readable date/time formatting for profile, friends and manager views. */
export function formatDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat('en-US', {
    year: 'numeric', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit',
  }).format(d);
}

const BADGE_CLASS = {
  ON_SALE: 'badge-ok',
  ACTIVE: 'badge-ok',
  PAID: 'badge-ok',
  DRAFT: 'badge-soft',
  PAUSED: 'badge-warn',
  PENDING: 'badge-warn',
  CANCELLED: 'badge-bad',
  CLOSED: 'badge-soft',
};

/** Renders a subtle "?" hover/focus tooltip displaying an SRS specification note. */
export function infoTip(ref, text, align = '') {
  const tip = el('span', {
    className: `info-tip${align ? ` info-tip--${align}` : ''}`,
    tabIndex: 0,
    ariaLabel: `${ref}: ${text}`,
  },
  el('span', { className: 'info-tip-badge', textContent: '?', ariaHidden: 'true' }),
  el('span', { className: 'info-tip-box', role: 'tooltip' },
    el('span', { className: 'info-tip-ref', textContent: `SRS · ${ref}` }),
    el('span', { className: 'info-tip-text', textContent: text })));
  return tip;
}

/** In-page styled confirmation dialog replacing browser window.confirm(). Returns Promise<boolean>. */
export function confirmDialog({
  title = 'Confirm action',
  message = '',
  confirmText = 'Confirm',
  cancelText = 'Cancel',
  danger = false,
} = {}) {
  return new Promise((resolve) => {
    const prev = document.getElementById('tg-confirm-backdrop');
    if (prev) prev.remove();

    const cancelBtn = el('button', { type: 'button', id: 'modal-cancel', textContent: cancelText });
    const okBtn = el('button', {
      type: 'button',
      id: 'modal-confirm',
      className: danger ? 'btn-danger-solid' : 'primary',
      textContent: confirmText,
    });
    const modal = el('div', {
      className: 'tg-modal',
      role: 'dialog',
      ariaModal: 'true',
      ariaLabelledby: 'tg-modal-title',
    },
    el('div', { className: 'tg-modal-head' },
      el('span', { className: `tg-modal-icon${danger ? ' danger' : ''}`, ariaHidden: 'true', textContent: danger ? '!' : '?' }),
      el('h3', { id: 'tg-modal-title', textContent: title })),
    el('p', { className: 'tg-modal-body', textContent: message }),
    el('div', { className: 'tg-modal-actions' }, cancelBtn, okBtn));

    const backdrop = el('div', { id: 'tg-confirm-backdrop', className: 'tg-modal-backdrop' }, modal);

    const finish = (answer) => {
      document.removeEventListener('keydown', onKey);
      backdrop.remove();
      resolve(answer);
    };
    const onKey = (ev) => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        finish(false);
      }
    };

    cancelBtn.onclick = () => finish(false);
    okBtn.onclick = () => finish(true);
    backdrop.onclick = (ev) => { if (ev.target === backdrop) finish(false); };
    document.addEventListener('keydown', onKey);
    document.body.append(backdrop);
    okBtn.focus();
  });
}

/** Renders a status badge pill element. */
export function statusBadge(status) {
  return el('span', {
    className: `badge ${BADGE_CLASS[status] || 'badge-soft'}`,
    textContent: status,
  });
}

// --- Client-side Demo Verification (Email + 2-min Official ID gate before buying) ---

export const emailVerifyKey = (userId) => `ticketguard-email-verify:${userId}`;
export const idVerifyKey = (userId) => `ticketguard-id-verify:${userId}`;

function readJsonStorage(key) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function writeJsonStorage(key, value) {
  try {
    if (value) localStorage.setItem(key, JSON.stringify(value));
    else localStorage.removeItem(key);
  } catch { /* ignore storage errors */ }
}

export function formatMmSs(ms) {
  const secs = Math.max(0, Math.ceil(ms / 1000));
  return `${String(Math.floor(secs / 60)).padStart(2, '0')}:${String(secs % 60).padStart(2, '0')}`;
}

/**
 * Returns the demo Email + Official ID verification state for a user account.
 * Auto-promotes an elapsed 2-minute ID verification timer to 'verified'.
 */
export function getVerificationStatus(user = currentUser()) {
  if (!user) {
    return { emailVerified: false, emailRecord: null, idStatus: 'pending', idRemainingMs: 0, idRecord: null, backendVerified: false, readyToBuy: false };
  }
  if (user.identity_verified_at && user.verified === true) { // recorded in the account (IMP-59)
    const verifiedAt = user.identity_verified_at;
    return {
      emailVerified: true, emailRecord: { verifiedAt }, idStatus: 'verified', idRemainingMs: 0,
      idRecord: { status: 'verified', holderName: user.name || user.email, docLabel: 'Official ID', masked: 'on file', verifiedAt },
      backendVerified: true, readyToBuy: true, recorded: true,
    };
  }
  const emailRecord = readJsonStorage(emailVerifyKey(user.user_id));
  const emailVerified = Boolean(emailRecord?.verifiedAt);

  let idRecord = readJsonStorage(idVerifyKey(user.user_id));
  if (idRecord && !idRecord.status && idRecord.verifiedAt) idRecord.status = 'verified';
  if (idRecord?.status === 'verifying' && Date.now() >= idRecord.verifyingUntil) {
    idRecord = {
      status: 'verified',
      holderName: idRecord.holderName,
      docType: idRecord.docType,
      docLabel: idRecord.docLabel,
      masked: idRecord.masked,
      verifiedAt: new Date(idRecord.verifyingUntil).toISOString(),
    };
    writeJsonStorage(idVerifyKey(user.user_id), idRecord);
  }

  const idStatus = idRecord?.status === 'verified'
    ? 'verified'
    : idRecord?.status === 'verifying'
      ? 'verifying'
      : 'pending';
  const idRemainingMs = idStatus === 'verifying' ? Math.max(0, idRecord.verifyingUntil - Date.now()) : 0;
  const backendVerified = user.verified === true;
  const readyToBuy = backendVerified && emailVerified && idStatus === 'verified';

  return { emailVerified, emailRecord, idStatus, idRemainingMs, idRecord, backendVerified, readyToBuy };
}

/** Keeps in the tab what auth-service answers about the account, and forgets what this browser had. */
function keepAccount(account) {
  session.auth.user = account;
  save();
  writeJsonStorage(emailVerifyKey(account.user_id), null);
  writeJsonStorage(idVerifyKey(account.user_id), null);
  return account;
}

/** Once both steps are done here, auth-service records it: other browsers and the friends' lists learn it (IMP-59). */
export async function recordVerification() {
  const st = getVerificationStatus();
  if (!st.readyToBuy || st.recorded) return null;
  try {
    return keepAccount((await call(null, 'PUT', '/v1/auth/identity-verification')).data);
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    return null; // it stays in this browser and the next page tries again
  }
}

/** Undoes the check, to show it again. */
export async function resetVerification() {
  return keepAccount((await call(null, 'DELETE', '/v1/auth/identity-verification')).data);
}

/** In-page blocker modal shown when a user tries to buy before confirming Email & Official ID. */
export function showVerificationRequiredModal(user = currentUser()) {
  const prev = document.getElementById('tg-verify-gate-backdrop');
  if (prev) prev.remove();

  const st = getVerificationStatus(user);
  const emailBadge = st.emailVerified
    ? el('span', { className: 'badge badge-ok', textContent: 'Verified ✓' })
    : el('span', { className: 'badge badge-warn', textContent: 'Pending' });

  const idBadge = st.idStatus === 'verified'
    ? el('span', { className: 'badge badge-ok', textContent: 'Verified ✓' })
    : st.idStatus === 'verifying'
      ? el('span', { className: 'badge badge-accent', textContent: 'Validating ID…' })
      : el('span', { className: 'badge badge-warn', textContent: 'Pending' });

  const checklist = el('div', { className: 'verify-gate-list' },
    el('div', { className: 'verify-gate-row' },
      el('div', {},
        el('strong', { textContent: '1. Email confirmation' }),
        el('div', { className: 'soft', textContent: user?.email || 'Confirm your email address.' })),
      emailBadge),
    el('div', { className: 'verify-gate-row' },
      el('div', {},
        el('strong', { textContent: '2. Official ID verification' }),
        el('div', { className: 'soft', textContent: 'Confirm your identity with an official ID.' })),
      idBadge));

  if (!st.backendVerified) {
    checklist.append(el('div', { className: 'verify-gate-row' },
      el('div', {},
        el('strong', { textContent: 'Account status (R2)' }),
        el('div', { className: 'soft', textContent: 'This test account is marked unverified in auth-service.' })),
      el('span', { className: 'badge badge-bad', textContent: 'Blocked by server' })));
  }

  const closeBtn = el('button', { type: 'button', textContent: 'Close' });
  const goBtn = el('button', { type: 'button', className: 'primary', textContent: 'Go to My Profile to verify' });

  const modal = el('div', {
    className: 'tg-modal tg-modal--wide',
    role: 'dialog',
    ariaModal: 'true',
    ariaLabelledby: 'tg-verify-gate-title',
  },
  el('div', { className: 'tg-modal-head' },
    el('span', { className: 'tg-modal-icon danger', ariaHidden: 'true', textContent: '!' }),
    el('div', {},
      el('h3', { id: 'tg-verify-gate-title', textContent: 'Verification required before buying' }),
      el('span', { className: 'soft', textContent: 'Anti-resale policy · R2 / R3' }))),
  el('p', {
    className: 'tg-modal-body',
    textContent: 'To protect concerts from scalpers, you must verify both your email address and your official ID before joining a virtual queue or purchasing tickets.',
  }),
  checklist,
  el('div', { className: 'tg-modal-actions' }, closeBtn, goBtn));

  const backdrop = el('div', { id: 'tg-verify-gate-backdrop', className: 'tg-modal-backdrop' }, modal);
  const close = () => {
    document.removeEventListener('keydown', onKey);
    backdrop.remove();
  };
  const onKey = (ev) => {
    if (ev.key === 'Escape') {
      ev.preventDefault();
      close();
    }
  };
  closeBtn.onclick = close;
  goBtn.onclick = () => {
    close();
    go('/profile.html');
  };
  backdrop.onclick = (ev) => { if (ev.target === backdrop) close(); };
  document.addEventListener('keydown', onKey);
  document.body.append(backdrop);
  goBtn.focus();
}
