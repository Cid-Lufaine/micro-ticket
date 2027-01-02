// Home page: Ticketmaster-inspired storefront over catalog-service with WebP artwork,
// an upcoming featured carousel, live-demand trending ranking, quick genre chips,
// keyset-paginated concert cards, and full event detail (#/event/<id>).
import {
  $, ApiError, countdown, currentUser, el, formatMmSs, getVerificationStatus, go, infoTip, loadEvent, loadZone, money,
  notice, publicGet, queueOpensAt, renderHeader, resetSession, session, show, showFlash, showVerificationRequiredModal,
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
const shortDate = new Intl.DateTimeFormat('en', { weekday: 'short', day: 'numeric', month: 'short' });
const longDate = new Intl.DateTimeFormat('en', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
  hour: 'numeric', minute: '2-digit' });

const HERO_LIMIT = 5;
const TRENDING_LIMIT = 4;
const DEMAND_SCAN_LIMIT = 18;
const HERO_AUTOPLAY_MS = 6500;

let cursor = null;
let turn = 0; // drops the answer of a filter that is no longer selected
let shown = 0;
let loadedItems = [];
const demandCache = new Map(); // eventId -> { capacity, available, held, taken, pct, soldOut, stale }

// Hero carousel state
let heroEvents = [];
let heroIndex = 0;
let heroTimer = null;
let heroPaused = false;
const prefersReducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

/** Today where the venues are (UTC-6, as catalog's event_date), whatever the time zone of the browser. */
const today = () => new Date(Date.now() - 6 * 3600e3).toISOString().slice(0, 10);
const genreOf = (g) => GENRES[g] || GENRES.other;
const genreImage = (g) => `/img/genres/${GENRES[g] ? g : 'other'}.webp`;

function cheapest(zones) {
  const prices = (zones || []).map((z) => z.price).filter(Boolean);
  if (!prices.length) return null;
  return prices.reduce((a, b) => (b.amount_minor < a.amount_minor ? b : a));
}

function totalCapacity(e) {
  return (e.zones || []).reduce((sum, z) => sum + (z.seat_count || 0), 0);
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

function startPurchase(e) {
  const user = currentUser();
  if (user && user.role === 'user') {
    const st = getVerificationStatus(user);
    if (!st.readyToBuy) {
      if (session.eventId !== e.id) resetSession({ eventId: e.id });
      showVerificationRequiredModal(user);
      return;
    }
  }
  if (session.eventId !== e.id) resetSession({ eventId: e.id });
  go(user ? '/queue.html' : '/login.html?next=/queue.html');
}

function renderVerifyReminder() {
  const box = $('verify-reminder');
  if (!box) return;
  const user = currentUser();
  if (!user || user.role !== 'user') {
    box.hidden = true;
    return;
  }
  const st = getVerificationStatus(user);
  if (st.readyToBuy) {
    box.hidden = true;
    return;
  }
  const missing = [];
  if (!st.emailVerified) missing.push('email confirmation');
  if (st.idStatus === 'verifying') missing.push(`official ID check (${formatMmSs(st.idRemainingMs)} left)`);
  else if (st.idStatus !== 'verified') missing.push('official ID');
  const msg = !st.backendVerified
    ? 'Account unverified (R2): this test account cannot join queues or purchase tickets.'
    : `Verification required before buying tickets — pending: ${missing.join(' and ')}.`;
  box.replaceChildren(
    el('span', { textContent: msg }),
    el('a', { className: 'button small primary', href: '/profile.html', textContent: 'Verify in Profile' }),
  );
  box.hidden = false;
}

function joinButton(e, label = 'Join the queue') {
  const user = currentUser();
  if (user && user.role !== 'user') {
    const roleLabel = user.role === 'artist' ? 'Artist account · Offer concerts only' : 'Manager account · Admin only';
    return el('span', { className: 'badge badge-soft', textContent: roleLabel });
  }
  const join = el('button', { type: 'button', className: 'primary', textContent: label });
  join.onclick = () => startPurchase(e);
  return join;
}

function queueNote(e) {
  const opens = queueOpensAt(e);
  return opens > Date.now()
    ? el('span', { className: 'soft note', textContent: `The queue opens ${dateTime.format(opens)}.` }) : '';
}

function hasActiveFilters() {
  return FILTERS.some((id) => Boolean($(id).value));
}

function artworkImg(e, { eager = false, className = '' } = {}) {
  const [genre] = genreOf(e.genre);
  const img = el('img', {
    src: genreImage(e.genre),
    alt: `${e.title} — ${genre} concert`,
    width: 960,
    height: 540,
    decoding: 'async',
    loading: eager ? 'eager' : 'lazy',
    className,
  });
  if (eager) img.fetchPriority = 'high';
  return img;
}

function demandTag(d) {
  if (!d) return null;
  if (d.soldOut) return { text: 'Sold out', cls: 'hot' };
  if (d.pct >= 75) return { text: `Selling fast · ${d.pct}% booked`, cls: 'hot' };
  if (d.pct >= 25) return { text: `High demand · ${d.pct}% booked`, cls: 'warm' };
  if (d.taken > 0) return { text: `${d.taken.toLocaleString('en')} reserved`, cls: 'active' };
  return null;
}

function meterBar(pct) {
  const fill = el('span', { className: `demand-fill${pct >= 80 ? ' hot' : pct >= 40 ? ' warm' : ''}` });
  fill.style.width = `${Math.max(pct > 0 ? 4 : 0, Math.min(100, pct))}%`;
  return el('div', { className: 'demand-track', ariaHidden: 'true' }, fill);
}

// --- Hero Carousel (Upcoming Featured Concerts) -----------------------------------

function stopHeroAutoplay() {
  if (heroTimer) {
    clearInterval(heroTimer);
    heroTimer = null;
  }
}

function startHeroAutoplay() {
  stopHeroAutoplay();
  if (prefersReducedMotion || heroEvents.length <= 1 || heroPaused || $('hero-section').hidden) return;
  heroTimer = setInterval(() => setHeroSlide(heroIndex + 1), HERO_AUTOPLAY_MS);
}

function setHeroSlide(next) {
  if (!heroEvents.length) return;
  heroIndex = (next + heroEvents.length) % heroEvents.length;
  $('hero-track').style.setProperty('--slide', String(heroIndex));
  $('hero-count').textContent = `${heroIndex + 1} / ${heroEvents.length}`;
  const dots = $('hero-dots').children;
  for (let i = 0; i < dots.length; i += 1) {
    dots[i].classList.toggle('active', i === heroIndex);
    dots[i].setAttribute('aria-selected', String(i === heroIndex));
  }
}

function pickHeroEvents(items) {
  const upcoming = items.filter((e) => state(e).buy);
  const pool = upcoming.length ? upcoming : items;
  return [...pool]
    .sort((a, b) => {
      const sa = state(a);
      const sb = state(b);
      if (Boolean(sa.cls === 'open') !== Boolean(sb.cls === 'open')) return sa.cls === 'open' ? -1 : 1;
      const capDiff = totalCapacity(b) - totalCapacity(a);
      if (capDiff !== 0) return capDiff;
      return Date.parse(a.starts_at) - Date.parse(b.starts_at);
    })
    .slice(0, HERO_LIMIT);
}

function heroSlide(e, idx) {
  const [genre, colour] = genreOf(e.genre);
  const s = state(e);
  const from = cheapest(e.zones);
  const d = demandCache.get(e.id);
  const tag = demandTag(d);
  const user = currentUser();
  const canBuy = s.buy && (!user || user.role === 'user');

  const actions = el('div', { className: 'hero-actions' });
  if (canBuy) {
    const cta = el('button', { type: 'button', className: 'primary hero-cta', textContent: 'Get tickets' });
    cta.onclick = () => startPurchase(e);
    actions.append(cta);
  }
  actions.append(el('a', {
    href: `#/event/${e.id}`,
    className: canBuy ? 'button hero-secondary' : 'button primary hero-cta',
    textContent: 'Event details →',
  }));

  const slide = el('article', { className: 'hero-slide' },
    artworkImg(e, { eager: idx === 0, className: 'hero-img' }),
    el('div', { className: 'hero-scrim', ariaHidden: 'true' }),
    el('div', { className: 'hero-content' },
      el('div', { className: 'hero-badges' },
        el('span', { className: 'hero-eyebrow', textContent: 'Featured upcoming' }),
        el('span', { className: 'pill genre solid', textContent: genre }),
        el('span', { className: `pill state ${s.cls}`, textContent: s.text }),
        tag ? el('span', { className: `pill demand ${tag.cls}`, textContent: tag.text }) : ''),
      el('h2', { className: 'hero-title', textContent: e.title }),
      el('p', { className: 'hero-meta', textContent: `${shortDate.format(Date.parse(e.starts_at))} · ${e.venue.name}, ${e.venue.city}` }),
      el('div', { className: 'hero-footer' },
        from ? el('div', { className: 'hero-price' },
          el('span', { textContent: 'From' }),
          el('strong', { textContent: money(from) })) : '',
        actions)));
  slide.style.setProperty('--genre', colour);
  return slide;
}

function renderHero(items) {
  if (hasActiveFilters() || !items.length) {
    show('hero-section', false);
    stopHeroAutoplay();
    return;
  }
  heroEvents = pickHeroEvents(items);
  if (heroIndex >= heroEvents.length) heroIndex = 0;
  $('hero-track').replaceChildren(...heroEvents.map((e, i) => heroSlide(e, i)));
  $('hero-dots').replaceChildren(...heroEvents.map((e, i) => {
    const dot = el('button', {
      type: 'button',
      className: `hero-dot${i === heroIndex ? ' active' : ''}`,
      ariaLabel: `Show featured concert ${i + 1}: ${e.title}`,
    });
    dot.setAttribute('role', 'tab');
    dot.setAttribute('aria-selected', String(i === heroIndex));
    dot.onclick = () => {
      setHeroSlide(i);
      startHeroAutoplay();
    };
    return dot;
  }));
  const multi = heroEvents.length > 1;
  show('hero-prev', multi);
  show('hero-next', multi);
  show('hero-section', true);
  setHeroSlide(heroIndex);
  startHeroAutoplay();
}

function setupHeroControls() {
  $('hero-prev').onclick = () => { setHeroSlide(heroIndex - 1); startHeroAutoplay(); };
  $('hero-next').onclick = () => { setHeroSlide(heroIndex + 1); startHeroAutoplay(); };
  const frame = $('hero-frame');
  frame.addEventListener('mouseenter', () => { heroPaused = true; stopHeroAutoplay(); });
  frame.addEventListener('mouseleave', () => { heroPaused = false; startHeroAutoplay(); });
  frame.addEventListener('focusin', () => { heroPaused = true; stopHeroAutoplay(); });
  frame.addEventListener('focusout', () => { heroPaused = false; startHeroAutoplay(); });
  frame.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowLeft') { ev.preventDefault(); setHeroSlide(heroIndex - 1); }
    if (ev.key === 'ArrowRight') { ev.preventDefault(); setHeroSlide(heroIndex + 1); }
  });
  let touchX = 0;
  frame.addEventListener('touchstart', (ev) => { touchX = ev.changedTouches[0]?.clientX || 0; }, { passive: true });
  frame.addEventListener('touchend', (ev) => {
    const dx = (ev.changedTouches[0]?.clientX || 0) - touchX;
    if (Math.abs(dx) > 45) setHeroSlide(heroIndex + (dx < 0 ? 1 : -1));
  }, { passive: true });
}

// --- Trending / Most Anticipated Concerts (Ranked by Live Reservations) -----------

function computeDemand(e, av) {
  const capacity = totalCapacity(e);
  if (!av?.zones?.length || capacity <= 0) return null;
  const available = av.zones.reduce((sum, z) => sum + (z.available || 0), 0);
  const held = av.zones.reduce((sum, z) => sum + (z.held || 0), 0);
  const taken = Math.max(0, capacity - available);
  const pct = Math.min(100, Math.round((taken / capacity) * 100));
  const soldOut = !av.stale && av.zones.every((z) => (z.available || 0) + (z.held || 0) === 0);
  return { capacity, available, held, taken, pct, soldOut, stale: Boolean(av.stale) };
}

function renderTrending(items) {
  if (hasActiveFilters() || !items.length) {
    show('trending-section', false);
    return;
  }
  const ranked = [...items]
    .filter((e) => e.status !== 'CANCELLED' && e.status !== 'CLOSED' && Date.parse(e.starts_at) > Date.now())
    .sort((a, b) => {
      const da = demandCache.get(a.id);
      const db = demandCache.get(b.id);
      const aHas = da && da.taken > 0 ? 1 : 0;
      const bHas = db && db.taken > 0 ? 1 : 0;
      if (aHas !== bHas) return bHas - aHas;
      const pctDiff = (db?.pct || 0) - (da?.pct || 0);
      if (pctDiff !== 0) return pctDiff;
      const takenDiff = (db?.taken || 0) - (da?.taken || 0);
      if (takenDiff !== 0) return takenDiff;
      const capDiff = totalCapacity(b) - totalCapacity(a);
      if (capDiff !== 0) return capDiff;
      return Date.parse(a.starts_at) - Date.parse(b.starts_at);
    })
    .slice(0, TRENDING_LIMIT);

  if (!ranked.length) {
    show('trending-section', false);
    return;
  }

  $('trending-list').replaceChildren(...ranked.map((e, idx) => {
    const [genre, colour] = genreOf(e.genre);
    const from = cheapest(e.zones);
    const d = demandCache.get(e.id);
    const tag = demandTag(d);
    const demandCopy = d
      ? (d.soldOut
        ? '100% booked · Sold out'
        : d.taken > 0
          ? `${d.pct}% reserved · ${d.taken.toLocaleString('en')} seats booked`
          : `${d.available.toLocaleString('en')} seats open`)
      : `${totalCapacity(e).toLocaleString('en')} seats · ${SHAPES[e.venue.shape] || e.venue.shape}`;

    const item = el('li', { className: 'trend-card' },
      el('a', { href: `#/event/${e.id}`, className: 'trend-link' },
        el('div', { className: 'trend-media' },
          artworkImg(e, { className: 'trend-img' }),
          el('span', { className: 'trend-rank', textContent: `#${idx + 1}` }),
          tag
            ? el('span', { className: `pill demand ${tag.cls}`, textContent: tag.text })
            : el('span', { className: 'pill genre solid', textContent: genre })),
        el('div', { className: 'trend-body' },
          el('span', { className: 'trend-date', textContent: `${shortDate.format(Date.parse(e.starts_at))} · ${e.venue.city}` }),
          el('h3', { textContent: e.title }),
          el('p', { className: 'soft trend-venue', textContent: e.venue.name }),
          el('div', { className: 'trend-demand' },
            el('div', { className: 'trend-demand-row' },
              el('span', { textContent: demandCopy }),
              from ? el('strong', { textContent: money(from) }) : ''),
            meterBar(d ? d.pct : 0)))));
    item.style.setProperty('--genre', colour);
    return item;
  }));
  show('trending-section', true);
}

function updateCardDemand(e, d) {
  const cardNode = document.getElementById(`event-${e.id}`);
  if (!cardNode || !d) return;
  const slot = cardNode.querySelector('.card-demand');
  if (!slot) return;
  if (d.taken <= 0 && !d.soldOut) {
    slot.replaceChildren();
    slot.hidden = true;
    return;
  }
  const label = d.soldOut
    ? 'Sold out · 100% reserved'
    : d.pct > 0
      ? `${d.pct}% reserved · ${d.taken.toLocaleString('en')} booked`
      : `${d.taken.toLocaleString('en')} ${d.taken === 1 ? 'seat' : 'seats'} booked`;
  slot.replaceChildren(
    el('div', { className: 'card-demand-meta' },
      el('span', { textContent: label }),
      el('span', { className: 'soft', textContent: `${d.available.toLocaleString('en')} left` })),
    meterBar(d.pct));
  slot.hidden = false;
}

async function hydrateDemand(items, mine) {
  const toScan = items.slice(0, DEMAND_SCAN_LIMIT);
  const results = await Promise.allSettled(
    toScan.map(async (e) => {
      const av = await publicGet(`/v1/events/${e.id}/availability`);
      return [e, computeDemand(e, av)];
    }),
  );
  if (mine !== turn) return;
  for (const res of results) {
    if (res.status === 'fulfilled' && res.value[1]) {
      const [e, d] = res.value;
      demandCache.set(e.id, d);
      updateCardDemand(e, d);
    }
  }
  if (!hasActiveFilters()) {
    renderHero(loadedItems);
    renderTrending(loadedItems);
  }
}

// --- Catalogue Event Cards --------------------------------------------------------

function card(e) {
  const [genre, colour] = genreOf(e.genre);
  const s = state(e);
  const from = cheapest(e.zones);
  const d = demandCache.get(e.id);
  const demandSlot = el('div', { className: 'card-demand', hidden: true });

  const li = el('li', { className: 'show-card', id: `event-${e.id}` },
    el('a', { href: `#/event/${e.id}`, className: 'card-media', ariaLabel: `View ${e.title}` },
      artworkImg(e, { className: 'card-img' }),
      el('div', { className: 'card-media-scrim', ariaHidden: 'true' }),
      el('div', { className: 'pills card-pills' },
        el('span', { className: 'pill genre solid', textContent: genre }),
        el('span', { className: `pill state ${s.cls}`, textContent: s.text }))),
    el('div', { className: 'card-body' },
      el('div', { className: 'card-info' },
        el('p', { className: 'card-date', textContent: dateTime.format(Date.parse(e.starts_at)) }),
        el('h2', { textContent: e.title }),
        el('p', { className: 'soft card-venue', textContent: `${e.venue.city} · ${e.venue.name}` }),
        s.buy ? el('p', { className: 'soft card-opening' }, opening(e)) : '',
        demandSlot),
      el('div', { className: 'card-foot' },
        from ? el('div', { className: 'price-from' }, el('span', { className: 'soft', textContent: 'Tickets from' }),
          el('strong', { textContent: money(from) })) : '',
        el('div', { className: 'actions' }, s.buy ? joinButton(e) : '',
          el('a', { href: `#/event/${e.id}`, textContent: 'Details →' })),
        s.buy ? queueNote(e) : '')));
  li.style.setProperty('--genre', colour);
  if (d) {
    // Paint cached occupancy immediately on re-render
    requestAnimationFrame(() => updateCardDemand(e, d));
  }
  return li;
}

// --- List & Filters ---------------------------------------------------------------

function query() {
  const q = new URLSearchParams({ limit: PAGE });
  for (const id of FILTERS) if ($(id).value) q.set(id, $(id).value);
  if (!q.has('from')) q.set('from', today()); // the shop only offers concerts to come
  if (cursor) q.set('cursor', cursor);
  return q;
}

function syncGenreChips() {
  const current = $('genre').value;
  for (const btn of $('genre-chips').children) {
    const active = btn.dataset.genre === current;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
  }
  show('reset-filters', hasActiveFilters());
}

function renderGenreChips() {
  const box = $('genre-chips');
  const entries = [['', 'All concerts', 'var(--blue)'], ...Object.entries(GENRES).map(([k, [label, col]]) => [k, label, col])];
  box.replaceChildren(...entries.map(([key, label, col]) => {
    const btn = el('button', { type: 'button', className: 'genre-chip', textContent: label });
    btn.dataset.genre = key;
    btn.style.setProperty('--chip', col);
    btn.onclick = () => {
      $('genre').value = key;
      keepFilters();
      syncGenreChips();
      load(true);
    };
    return btn;
  }));
  syncGenreChips();
}

async function load(reset) {
  const mine = ++turn;
  syncGenreChips();
  if (reset) {
    cursor = null;
    shown = 0;
    loadedItems = [];
    $('events').replaceChildren();
    show('empty', false);
    if (hasActiveFilters()) {
      show('hero-section', false);
      show('trending-section', false);
      stopHeroAutoplay();
    }
  }
  show('more', false);
  try {
    const page = await publicGet(`/v1/events?${query()}`);
    if (mine !== turn) return;
    loadedItems.push(...page.items);
    $('events').append(...page.items.map(card));
    shown += page.items.length;
    cursor = page.next_cursor;
    show('more', Boolean(cursor));
    show('empty', shown === 0);
    $('counter').textContent = `${shown}${cursor ? '+' : ''} ${shown === 1 ? 'event' : 'events'}`;
    if (reset && !hasActiveFilters()) {
      renderHero(loadedItems);
      renderTrending(loadedItems);
    }
    hydrateDemand(page.items, mine);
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
      syncGenreChips();
      load(true);
    };
  }
  $('reset-filters').onclick = () => {
    for (const id of FILTERS) $(id).value = '';
    limitDates();
    keepFilters();
    syncGenreChips();
    load(true);
  };
  setMin($('from'), today());
  if ($('from').validity.rangeUnderflow) $('from').value = ''; // an old link
  limitDates();
  $('from').onblur = correctDate;
  $('to').onblur = correctDate;
  renderGenreChips();
}

// --- Detail ------------------------------------------------------------------------

function tile(label, value) {
  return el('div', { className: 'tile' }, el('span', { textContent: label }),
    typeof value === 'string' ? el('strong', { textContent: value }) : el('strong', {}, value));
}

const CUSTOM_DESCRIPTIONS = [
  [/queen/i, 'A stadium-scale celebration of iconic rock anthems, soaring harmonies, and electrifying guitar solos performed live under full arena production.'],
  [/daft punk/i, 'An immersive audiovisual electronic showcase featuring signature vocoder hooks, pulsing French house grooves, and synchronized pyramid laser staging.'],
  [/caf[eé]\s+tacvba/i, 'A genre-bending symphonic journey blending Mexican alternative rock, folkloric rhythms, and orchestral arrangements in an unforgettable live set.'],
  [/arctic monkeys/i, 'Razor-sharp indie rock riffs, atmospheric midnight ballads, and high-energy crowd singalongs spanning their acclaimed discography.'],
  [/taylor swift/i, 'A multi-era pop spectacle packed with chart-topping hits, theatrical choreography, and dazzling stadium lighting from opening note to encore.'],
  [/coldplay/i, 'An uplifting stadium experience lit by glowing wristbands, soaring anthemic choruses, and vibrant pyrotechnics beneath the night sky.'],
  [/miles davis/i, 'An intimate evening honoring timeless modal jazz, warm brass improvisation, and soulful acoustic acoustics in a premier concert hall.'],
  [/hans zimmer/i, 'Cinema\'s most iconic film scores brought to life by a powerhouse live orchestra, thunderous percussion, and immersive surround acoustics.'],
  [/world tour/i, 'A flagship international stadium pop production bringing chart-topping hits, choreographed visuals, and massive arena sound to the main stage.'],
  [/latin legends/i, 'An explosive open-air fiesta celebrating the biggest Latin classics and contemporary rhythms with live percussion, horns, and stadium energy.'],
  [/northern rock/i, 'A high-voltage stadium rock showcase uniting roaring guitars, thunderous drums, and non-stop anthems built for a packed arena crowd.'],
  [/rock night/i, 'An electric night of live rock featuring crisp acoustics, driving guitar riffs, and an up-close auditorium atmosphere.'],
  [/indie festival/i, 'A curated live indie showcase spotlighting atmospheric guitars, vintage synths, and standout songwriting in a vibrant arena setting.'],
  [/symphony/i, 'A grand classical performance showcasing lush strings, resonant brass, and timeless orchestral masterworks in refined concert acoustics.'],
];

const GENRE_BLURBS = {
  rock: 'High-energy live rock production with arena-grade sound and full-stage lighting.',
  pop: 'A vibrant pop concert packed with hit singles, choreography, and spectacular visuals.',
  electronic: 'Immersive electronic beats, precision sound design, and synchronized laser visuals.',
  indie: 'Atmospheric live indie performance showcasing guitar textures and intimate crowd energy.',
  jazz: 'Warm, expressive jazz and soul improvisation performed live with rich hall acoustics.',
  acoustic: 'An intimate unplugged acoustic session focused on pure vocals and live musicianship.',
  classical: 'A refined orchestral concert celebrating timeless classical repertoire in concert-hall acoustics.',
  latin: 'A high-spirit Latin music celebration brimming with rhythm, brass, and nonstop dancing.',
  other: 'A premier live music event with curated staging and crisp venue acoustics.',
};

function eventDescription(e, event, tierCount) {
  if (e.description) return e.description;
  const hit = CUSTOM_DESCRIPTIONS.find(([rx]) => rx.test(e.title));
  const lead = hit ? hit[1] : (GENRE_BLURBS[e.genre] || GENRE_BLURBS.other);
  const shapeLabel = SHAPES[e.venue.shape] || e.venue.shape;
  return `${lead} Hosted at ${e.venue.name} (${shapeLabel}) in ${e.venue.city} with ${event.capacity.toLocaleString('en')} seats across ${tierCount} ${tierCount === 1 ? 'price tier' : 'price tiers'}.`;
}

/** Summarizes consecutive coded sections like A01..A06, A13..A18 cleanly. */
function summarizeZoneNames(zones) {
  const names = zones.map((z) => z.name);
  if (names.length <= 3) return names.join(', ');
  const parsed = names.map((n) => {
    const m = /^Section\s+([A-Z])(\d+)$/i.exec(n);
    return m ? { prefix: m[1].toUpperCase(), num: Number(m[2]), raw: `${m[1].toUpperCase()}${m[2]}` } : null;
  });
  if (parsed.every(Boolean)) {
    const ranges = [];
    let i = 0;
    while (i < parsed.length) {
      let j = i;
      while (j + 1 < parsed.length
        && parsed[j + 1].prefix === parsed[i].prefix
        && parsed[j + 1].num === parsed[j].num + 1) {
        j += 1;
      }
      ranges.push(i === j ? parsed[i].raw : `${parsed[i].raw}–${parsed[j].raw}`);
      i = j + 1;
    }
    return `Sections ${ranges.join(', ')}`;
  }
  return `${names.slice(0, 3).join(', ')} +${names.length - 3} more`;
}

function groupByPrice(zones, leftMap) {
  const map = new Map();
  zones.forEach((z, idx) => {
    const key = z.price ? `${z.price.currency}:${z.price.amount_minor}` : 'none';
    if (!map.has(key)) {
      map.set(key, {
        key,
        price: z.price,
        amount: z.price ? z.price.amount_minor : -1,
        zones: [],
        seats: 0,
        available: 0,
        hasAvail: false,
      });
    }
    const g = map.get(key);
    g.zones.push({ ...z, index: idx });
    g.seats += z.seat_count || 0;
    if (leftMap.has(z.zone_id)) {
      g.available += leftMap.get(z.zone_id);
      g.hasAvail = true;
    }
  });
  return [...map.values()].sort((a, b) => b.amount - a.amount);
}

async function detail(id) {
  const box = $('detail-card');
  box.replaceChildren(el('p', { className: 'soft', textContent: 'Loading…' }));
  stopHeroAutoplay();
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
  const d = computeDemand(e, availability);
  const tag = demandTag(d);
  box.style.setProperty('--genre', colour);

  const shares = occupancy(event.zones, availability);
  const priceGroups = groupByPrice(e.zones, left);
  const zoneChips = new Map();
  const groupCards = new Map();
  const picked = el('p', { className: 'zone-info', textContent: 'Choose a zone on the map or a price tier to preview its seats.' });
  let chosen = -1;

  async function selectZoneOnPreview(i) {
    const zone = event.zones[i];
    if (!zone) return;
    chosen = i;
    for (const [zoneId, chip] of zoneChips) chip.classList.toggle('on', zoneId === zone.zone_id);
    for (const [gKey, cardEl] of groupCards) {
      const match = gKey === (zone.price ? `${zone.price.currency}:${zone.price.amount_minor}` : 'none');
      cardEl.classList.toggle('on', match);
    }
    picked.textContent = `${zone.name} · ${takenText(shares.get(zone.zone_id))} · ${money(zone.price)}`;
    plan.select(i);
    try {
      const { rows: seats, unavailable } = await loadZone(id, zone.zone_id);
      if (chosen === i) plan.seats(i, seats, unavailable);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err; // indicative only: the plan stays as it was
    }
  }

  const plan = overview(event, (i) => selectZoneOnPreview(i));
  plan.fill(shares);

  const priceList = el('div', { className: 'price-tiers' }, ...priceGroups.map((g) => {
    const pct = g.hasAvail && g.seats > 0
      ? Math.min(100, Math.round(((g.seats - g.available) / g.seats) * 100))
      : 0;
    const availCopy = g.hasAvail
      ? `${g.available.toLocaleString('en')} of ${g.seats.toLocaleString('en')} available`
      : `${g.seats.toLocaleString('en')} seats`;

    const chipRow = el('div', { className: 'tier-zone-chips' }, ...g.zones.map((z) => {
      const shortName = e.zones.length > 8 ? z.name.replace(/^Section\s+/i, '') : z.name;
      const zAvail = left.has(z.zone_id) ? `${left.get(z.zone_id).toLocaleString('en')} left` : '';
      const chip = el('button', {
        type: 'button',
        className: 'tier-zone-chip',
        title: `${z.name}${zAvail ? ` · ${zAvail}` : ''}`,
      },
      el('strong', { textContent: shortName }),
      zAvail ? el('span', { textContent: zAvail }) : '');
      chip.onclick = () => selectZoneOnPreview(z.index);
      zoneChips.set(z.zone_id, chip);
      return chip;
    }));

    const zonesBlock = g.zones.length > 1
      ? el('details', { className: 'tier-zones-details' },
        el('summary', { className: 'tier-zones-toggle' },
          el('span', { textContent: `View ${g.zones.length} sections` }),
          el('span', { className: 'tier-zones-chevron', ariaHidden: 'true', textContent: '\u25BE' })),
        chipRow)
      : chipRow;

    const tierCard = el('div', { className: 'price-tier-card' },
      el('div', { className: 'price-tier-head' },
        el('div', {},
          el('strong', { className: 'price-tier-amount', textContent: g.price ? money(g.price) : '—' }),
          el('span', { className: 'price-tier-summary', textContent: summarizeZoneNames(g.zones) })),
        el('div', { className: 'price-tier-stats' },
          el('span', { className: 'badge badge-soft', textContent: `${g.zones.length} ${g.zones.length === 1 ? 'section' : 'sections'}` }),
          el('span', { className: 'soft price-tier-avail', textContent: availCopy }))),
      g.hasAvail ? meterBar(pct) : '',
      zonesBlock);

    groupCards.set(g.key, tierCard);
    return tierCard;
  }));

  const heroBanner = el('div', { className: 'detail-hero' },
    artworkImg(e, { eager: true, className: 'detail-hero-img' }),
    el('div', { className: 'detail-hero-scrim', ariaHidden: 'true' }),
    el('div', { className: 'detail-hero-content' },
      el('div', { className: 'pills' },
        el('span', { className: 'pill genre solid', textContent: genre }),
        el('span', { className: `pill state ${s.cls}`, textContent: s.text }),
        tag ? el('span', { className: `pill demand ${tag.cls}`, textContent: tag.text }) : ''),
      el('h1', { textContent: e.title }),
      el('p', { className: 'detail-hero-sub', textContent: `${e.venue.city} · ${e.venue.name} · ${longDate.format(Date.parse(e.starts_at))}` })));

  const aboutBox = el('div', { className: 'detail-about' },
    el('h2', { textContent: 'About this concert' }),
    el('p', { textContent: eventDescription(e, event, priceGroups.length) }));

  box.replaceChildren(
    heroBanner,
    el('div', { className: 'detail-inner' },
      el('div', { className: 'tiles' },
        tile('Date', longDate.format(Date.parse(e.starts_at))),
        tile('Venue', `${e.venue.name}, ${SHAPES[e.venue.shape] || e.venue.shape} · ${event.capacity.toLocaleString('en')} seats on sale`),
        tile('Sale', s.text === 'Sold out' ? s.text : opening(e)),
        tile('Queue', dateTime.format(queueOpensAt(e)))),
      s.buy ? el('div', { className: 'actions' }, joinButton(e), queueNote(e)) : '',
      el('div', { className: 'detail-body' },
        el('div', { className: 'detail-left' },
          aboutBox,
          el('div', { className: 'title-with-tip' },
            el('h2', { textContent: 'Prices by tier' }),
            infoTip('UC02 · R1 · R14 · R19',
              'Public indicative availability grouped by seat price. Ticket prices are locked at hold time and can only change while an event is DRAFT or PAUSED. Once every seat is sold, the sale closes automatically.')),
          priceList,
          el('p', { className: 'soft note', textContent: !availability?.zones.length
            ? 'Availability is not available right now.' : availability.stale
            ? `Approximate availability, last updated ${dateTime.format(Date.parse(availability.as_of))}.` : 'Availability is indicative and updated every few seconds.' })),
        el('div', { className: 'preview preview-sticky' },
          el('div', { className: 'title-with-tip' },
            el('h2', { textContent: 'Venue plan' }),
            infoTip('UC02 · R7',
              'Darker zones have fewer remaining seats. Select any section on the map or inside a price tier to preview individual seats; up to 6 contiguous seats in one row can be held per purchase.', 'right')),
          plan.node,
          occupancyLegend(), picked)),
      el('div', { className: 'policy' },
        el('div', { className: 'title-with-tip' },
          el('strong', { textContent: 'Named anti-resale ticketing policy' }),
          infoTip('R3 · R4 · R6 · R7 · R12 · R16',
            'Each person can hold at most one ticket per event. Buyers can purchase 1 to 6 adjacent seats for themselves and friends added at least 24 hours before sale opening. Tickets are non-transferable and can only be cancelled by the holder within the cancellation window.', 'up')))));
}

// --- Routing: #/event/<id> shows the detail; anything else, the list ---------------

function route() {
  const match = location.hash.match(/^#\/event\/([0-9a-fA-F-]{36})$/);
  if (match) {
    detail(match[1]);
  } else {
    show('detail', false);
    show('catalog', true);
    startHeroAutoplay();
  }
}

$('more').onclick = () => load(false);
$('filters').onsubmit = (ev) => ev.preventDefault();
window.addEventListener('hashchange', route);
setupHeroControls();
renderHeader();
renderVerifyReminder();
showFlash();
await filters();
load(true);
route();
