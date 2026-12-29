// Home page: the public catalogue (catalog-service) and the entry to the purchase flow.
// List: GET /v1/events (FILTERS, keyset pages). Detail (#/event/<id>): the event, its plan and
// availability per zone. "Join the queue" keeps the event in the session and goes to queue.html (or to log in).
import {
  $, ApiError, countdown, currentUser, el, go, loadEvent, loadZone, money, notice, publicGet, queueOpensAt, renderHeader,
  resetSession, session, show, showFlash,
} from './core.js';
import { occupancy, occupancyLegend, overview, takenText } from './venue.js';

const PAGE = 24;
const FILTERS = ['city', 'genre', 'shape', 'from', 'to']; // element ids = query parameters
const GENRES = {
  rock: ['Rock', '#dc2626'], pop: ['Pop', '#db2777'], electronic: ['Electronic', '#7c3aed'],
  indie: ['Indie', '#0d9488'], jazz: ['Jazz & Soul', '#d97706'], acoustic: ['Acoustic', '#ea580c'],
  classical: ['Classical', '#2563eb'], latin: ['Latin', '#16a34a'], other: ['Live music', '#64748b'],
};
const SHAPES = { theater: 'theater', auditorium: 'auditorium', stadium: 'stadium', grand_stadium: 'grand stadium' };
const dateTime = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'short' });
const longDate = new Intl.DateTimeFormat('en', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
  hour: 'numeric', minute: '2-digit' });

let cursor = null;
let turn = 0; // drops the answer of a filter that is no longer selected
let shown = 0;

/** Today where the venues are (UTC-6, as catalog's event_date), whatever the time zone of the browser. */
const today = () => new Date(Date.now() - 6 * 3600e3).toISOString().slice(0, 10);
const genreOf = (g) => GENRES[g] || GENRES.other;

function cheapest(zones) {
  const prices = zones.map((z) => z.price).filter(Boolean);
  if (!prices.length) return null;
  return prices.reduce((a, b) => (b.amount_minor < a.amount_minor ? b : a));
}

/** Sale state: a pill text and class, and whether buying is possible. */
function state(e) {
  if (e.status === 'PAUSED') return { text: 'Sale paused', cls: '' };
  if (e.status === 'CANCELLED') return { text: 'Cancelled', cls: 'ended' };
  if (e.status === 'CLOSED' || Date.parse(e.starts_at) <= Date.now()) return { text: 'Sale closed', cls: 'ended' };
  if (Date.parse(e.sale_opens_at) <= Date.now()) return { text: 'On sale', cls: 'open', buy: true };
  return { text: 'Coming soon', cls: '', buy: true };
}

/** "On sale", a countdown in the last hour, or the opening date. */
function opening(e) {
  const node = el('span');
  const opens = Date.parse(e.sale_opens_at);
  if (opens <= Date.now()) {
    node.append(el('strong', { className: 'ok', textContent: 'Sale open' }));
  } else if (opens - Date.now() <= 3_600_000) {
    const timer = el('strong', { className: 'timer-inline' });
    node.append('Sale opens in ', timer);
    countdown(timer, e.sale_opens_at, () => node.replaceChildren(
      el('strong', { className: 'ok', textContent: 'Sale open' })));
  } else {
    node.append(`Sale opens ${dateTime.format(opens)}`);
  }
  return node;
}

function joinButton(e) {
  const user = currentUser();
  if (user && user.role !== 'user') {
    const label = user.role === 'artist' ? 'Artist account · Offer concerts only' : 'Manager account · Admin only';
    return el('span', { className: 'badge badge-soft', textContent: label });
  }
  const join = el('button', { type: 'button', className: 'primary', textContent: 'Join the queue' });
  join.onclick = () => {
    if (session.eventId !== e.id) resetSession({ eventId: e.id });
    go(currentUser() ? '/queue.html' : '/login.html?next=/queue.html');
  };
  return join;
}

function queueNote(e) {
  const opens = queueOpensAt(e);
  return opens > Date.now()
    ? el('span', { className: 'soft note', textContent: `The queue opens ${dateTime.format(opens)}.` }) : '';
}

function card(e) {
  const [genre, colour] = genreOf(e.genre);
  const s = state(e);
  const from = cheapest(e.zones);
  return el('li', { className: 'show-card', id: `event-${e.id}`, style: `--genre: ${colour}` },
    el('div', {},
      el('div', { className: 'pills' },
        el('span', { className: 'pill genre', textContent: genre }),
        el('span', { className: `pill state ${s.cls}`, textContent: s.text })),
      el('h2', { textContent: e.title }),
      el('p', { className: 'soft', textContent: `${e.venue.city} · ${e.venue.name}` }),
      el('p', { textContent: dateTime.format(Date.parse(e.starts_at)) }),
      s.buy ? el('p', { className: 'soft' }, opening(e)) : ''),
    el('div', {},
      from ? el('div', { className: 'price-from' }, el('span', { className: 'soft', textContent: 'Tickets from' }),
        el('strong', { textContent: money(from) })) : '',
      el('div', { className: 'actions' }, s.buy ? joinButton(e) : '',
        el('a', { href: `#/event/${e.id}`, textContent: 'Details →' })),
      s.buy ? queueNote(e) : ''));
}

// --- List -------------------------------------------------------------------------

function query() {
  const q = new URLSearchParams({ limit: PAGE });
  for (const id of FILTERS) if ($(id).value) q.set(id, $(id).value);
  if (!q.has('from')) q.set('from', today()); // the shop only offers concerts to come
  if (cursor) q.set('cursor', cursor);
  return q;
}

async function load(reset) {
  const mine = ++turn;
  if (reset) {
    cursor = null;
    shown = 0;
    $('events').replaceChildren();
    show('empty', false);
  }
  show('more', false);
  try {
    const page = await publicGet(`/v1/events?${query()}`);
    if (mine !== turn) return;
    $('events').append(...page.items.map(card));
    shown += page.items.length;
    cursor = page.next_cursor;
    show('more', Boolean(cursor));
    show('empty', shown === 0);
    $('counter').textContent = `${shown}${cursor ? '+' : ''} ${shown === 1 ? 'event' : 'events'}`;
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (mine === turn) unavailable(e);
  }
}

function unavailable(e) {
  notice(e.status === 0 || e.status >= 500
    ? 'The catalogue is not available right now. Reload the page in a moment.'
    : `The catalogue could not be read (${e.code}).`, 'error');
}

function keepFilters() {
  const q = new URLSearchParams();
  for (const id of FILTERS) if ($(id).value) q.set(id, $(id).value);
  history.replaceState(null, '', `${location.pathname}${q.size ? `?${q}` : ''}${location.hash}`);
}

/** Only when it changes: writing `min` makes the browser forget what is half typed in the field. */
function setMin(input, day) {
  if (input.min !== day) input.min = day;
}

/** "From" starts today and "To" starts at "From". A "To" left before the new "From" is cleared. */
function limitDates(changed) {
  setMin($('from'), today());
  if ($('from').validity.rangeUnderflow) return; // half-typed year: wait for the rest
  setMin($('to'), $('from').value || today());
  if ($('to').validity.rangeUnderflow && changed !== 'to') $('to').value = '';
}

/** The calendar does not offer a day before the limit, but it can be typed: on leaving the field it becomes the limit. */
function correctDate(ev) {
  if (!ev.target.validity.rangeUnderflow) return;
  ev.target.value = ev.target.min;
  ev.target.onchange();
}

async function filters() {
  const wanted = new URLSearchParams(location.search);
  for (const [value, [label]] of Object.entries(GENRES)) {
    $('genre').append(el('option', { value, textContent: label }));
  }
  try {
    const cities = await publicGet('/v1/cities');
    $('city').append(...cities.items.map((c) => el('option', { value: c.id, textContent: c.name })));
  } catch (e) {
    if (!(e instanceof ApiError)) throw e; // the list still works without the city names
  }
  for (const id of FILTERS) {
    $(id).value = wanted.get(id) || '';
    $(id).onchange = () => {
      limitDates(id);
      if ($(id).validity.rangeUnderflow) return;
      keepFilters();
      load(true);
    };
  }
  setMin($('from'), today());
  if ($('from').validity.rangeUnderflow) $('from').value = ''; // an old link
  limitDates();
  $('from').onblur = correctDate;
  $('to').onblur = correctDate;
}

// --- Detail ------------------------------------------------------------------------

function tile(label, value) {
  return el('div', { className: 'tile' }, el('span', { textContent: label }),
    typeof value === 'string' ? el('strong', { textContent: value }) : el('strong', {}, value));
}

async function detail(id) {
  const box = $('detail-card');
  box.replaceChildren(el('p', { className: 'soft', textContent: 'Loading…' }));
  show('catalog', false);
  show('detail', true);
  window.scrollTo({ top: 0 });
  let e;
  let event;
  try {
    [e, event] = await Promise.all([publicGet(`/v1/events/${id}`), loadEvent(id)]);
  } catch (err) {
    if (!(err instanceof ApiError)) throw err;
    box.replaceChildren(el('p', { textContent: err.status === 404
      ? 'This event does not exist or is no longer published.'
      : 'The catalogue is not available right now. Try again in a moment.' }));
    return;
  }
  let availability = null;
  try {
    availability = await publicGet(`/v1/events/${id}/availability`);
  } catch (err) {
    if (!(err instanceof ApiError)) throw err; // indicative only (SAD M7): the page works without it
  }
  const left = new Map((availability?.zones || []).map((z) => [z.zone_id, z.available]));
  const [genre, colour] = genreOf(e.genre);
  const s = state(e);
  // A held seat may still come back: only with every seat sold there is nothing to queue for (IMP-53).
  if (s.buy && availability?.zones.length && !availability.stale
    && availability.zones.every((z) => z.available + z.held === 0)) {
    Object.assign(s, { buy: false, text: 'Sold out', cls: 'ended' });
  }
  box.style.setProperty('--genre', colour);

  const shares = occupancy(event.zones, availability);
  const rows = new Map();
  const table = el('table', { className: 'prices' },
    el('thead', {}, el('tr', {}, el('th', { textContent: 'Zone' }), el('th', { className: 'num', textContent: 'Seats' }),
      el('th', { className: 'num', textContent: 'Available' }), el('th', { className: 'num', textContent: 'Price' }))),
    el('tbody', {}, ...e.zones.map((z) => {
      const row = el('tr', {}, el('td', { textContent: z.name }),
        el('td', { className: 'num', textContent: z.seat_count.toLocaleString('en') }),
        el('td', { className: 'num', textContent: left.has(z.zone_id) ? left.get(z.zone_id).toLocaleString('en') : '—' }),
        el('td', { className: 'num', textContent: z.price ? money(z.price) : '—' }));
      rows.set(z.zone_id, row);
      return row;
    })));
  const picked = el('p', { className: 'zone-info', textContent: 'Choose a zone to see its seats.' });
  let chosen = -1;
  const plan = overview(event, async (i) => {
    const zone = event.zones[i];
    chosen = i;
    for (const [zoneId, row] of rows) row.classList.toggle('on', zoneId === zone.zone_id);
    picked.textContent = `${zone.name} · ${takenText(shares.get(zone.zone_id))} · ${money(zone.price)}`;
    plan.select(i);
    try {
      const { rows: seats, unavailable } = await loadZone(id, zone.zone_id);
      if (chosen === i) plan.seats(i, seats, unavailable);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err; // indicative only: the plan stays as it was
    }
  });
  plan.fill(shares);

  box.replaceChildren(
    el('div', { className: 'pills' }, el('span', { className: 'pill genre', textContent: genre }),
      el('span', { className: `pill state ${s.cls}`, textContent: s.text })),
    el('h1', { textContent: e.title }),
    el('p', { className: 'soft', textContent: `${e.venue.city} · ${e.venue.name}` }),
    el('div', { className: 'tiles' },
      tile('Date', longDate.format(Date.parse(e.starts_at))),
      tile('Venue', `${e.venue.name}, ${SHAPES[e.venue.shape] || e.venue.shape} · ${event.capacity.toLocaleString('en')} seats on sale`),
      tile('Sale', s.text === 'Sold out' ? s.text : opening(e)),
      tile('Queue', dateTime.format(queueOpensAt(e)))),
    s.buy ? el('div', { className: 'actions' }, joinButton(e), queueNote(e)) : '',
    el('div', { className: 'detail-body' },
      el('div', {}, el('h2', { textContent: 'Prices' }), table,
        el('p', { className: 'soft note', textContent: !availability?.zones.length
          ? 'Availability is not available right now.' : availability.stale
          ? `Approximate availability, last updated ${dateTime.format(Date.parse(availability.as_of))}.` : 'Availability is indicative and updated every few seconds.' })),
      el('div', { className: 'preview' }, el('h2', { textContent: 'Venue plan' }), plan.node,
        occupancyLegend(), picked,
        el('p', { className: 'soft note', textContent: 'The darker a zone, the fewer seats are left. Click one to see its seats: the grey ones are taken.' }))),
    el('div', { className: 'policy' }, el('strong', { textContent: 'TicketGuard anti-resale policy' }),
      el('p', { textContent: 'Each person can hold one ticket per event. You can buy up to 6 adjacent seats for '
        + 'yourself and friends of at least 24 hours; every ticket is issued in its holder\'s name and cannot be '
        + 'transferred or resold.' })));
}

// --- Routing: #/event/<id> shows the detail; anything else, the list ---------------

function route() {
  const match = location.hash.match(/^#\/event\/([0-9a-fA-F-]{36})$/);
  if (match) {
    detail(match[1]);
  } else {
    show('detail', false);
    show('catalog', true);
  }
}

$('more').onclick = () => load(false);
$('filters').onsubmit = (ev) => ev.preventDefault();
window.addEventListener('hashchange', route);
renderHeader();
showFlash();
await filters();
load(true);
route();
