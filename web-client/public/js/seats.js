import {
  $, activeHold, ApiError, countdown, el, endOperation, explain, getVerificationStatus, go, loadZone, money, notice,
  openHold, operationKey, passEnded, persist, personName, publicGet, retryNotice, save, seatLabel, session, show,
  sleep, start,
} from './core.js';
import { occupancy, occupancyLegend, overview, takenText, zoneLayout } from './venue.js';

const MAX = 6;
const UNIT = 1.65; // rem per unit of the plan (distance between seats)
const SEAT = 1.45; // rem, diameter of the seat
const PASS_ENDED = new Set(['invalid_admission_pass', 'admission_expired', 'attempts_exhausted']);
const PEOPLE_CHANGED = new Set(['beneficiary_already_has_ticket', 'invalid_beneficiary', 'already_has_ticket']);

const ctx = await start();
const { event, user } = ctx;
if (user.role === 'user' && user.verified && !getVerificationStatus(user).readyToBuy) {
  go('/profile.html', {
    text: 'Verify both your email address and official ID before selecting seats or buying tickets.',
    kind: 'error',
  });
  await new Promise(() => {});
}
const seats = new Map(); // seat_id → seat, with its zone and row; only the zones already opened
const base = `/v1/queues/${event.event_id}/entries`;
// The map shows how full each zone is (one request for all). Seats are only requested for the chosen zone: its layout
// once, and every few seconds which ones are taken: those the catalogue did not put on sale (IMP-47) and those held or
// sold according to reservation (IMP-46). The hold still has the last word.
const REFRESH_MS = 5000;
const OCCUPANCY_MS = 15000;
const opened = new Map(); // zone_id → { rows, offSale, taken }
let shares = new Map(); // zone_id → occupancy, from 0 to 1
let zone = null;
let activeTier = 'all';
let dockOpen = false;
const venue = overview(event, (i) => pickZone(event.zones[i]));
let chosen = []; // seat_id, in order of number
const people = new Map(); // seat_id → user_id
// Beneficiaries (IMP-49): null until the first answer; then user_id → reason ('' = can be chosen).
let eligibility = null;
let canBuy = true; // I3: one purchase per account and event
const REASON = {
  has_seat: 'already has a ticket', friendship_too_recent: 'friends for less than 24 h', not_friend: 'not listed as a friend',
  not_verified: 'account not verified',
};
// Friends who cannot receive any ticket yet are not offered (R4, IMP-59); whoever already has one is shown, disabled.
const NOT_OFFERED = new Set(['friendship_too_recent', 'not_friend', 'not_verified']);
let busy = false;
let listed = ''; // what the list of chosen seats shows

if (!session.pass) location.replace('/queue.html');

// --- Selection ------------------------------------------------------------------

function toggle(id) {
  if (busy) return;
  const seat = seats.get(id);
  const numbers = chosen.map((s) => seats.get(s).number);
  const [first, last] = [Math.min(...numbers), Math.max(...numbers)];
  notice('');
  if (chosen.includes(id)) {
    if (seat.number !== first && seat.number !== last) {
      notice('To keep the seats together, remove one from the ends first.');
      return;
    }
    chosen = chosen.filter((s) => s !== id);
    people.delete(id);
  } else {
    const sameRow = chosen.length && seats.get(chosen[0]).row === seat.row;
    const adjacent = sameRow && (seat.number === first - 1 || seat.number === last + 1);
    if (adjacent && chosen.length === MAX) {
      notice(`You can choose at most ${MAX} seats.`);
      return;
    }
    if (chosen.length && !adjacent) {
      notice('The seats must be adjacent and in the same row: you started a new selection.');
      chosen = [];
      people.clear();
    }
    chosen.push(id);
    chosen.sort((a, b) => seats.get(a).number - seats.get(b).number);
    const used = new Set(people.values());
    // Auto-assign only the buyer's own seat; extra seats always prompt to pick a friend explicitly.
    const selfOk = !used.has(user.user_id) && !blocked(user.user_id);
    const assigned = selfOk ? user.user_id : '';
    people.set(id, assigned);
    if (!assigned) setDockOpen(true);
  }
  render();
}

const isTakenSeat = (id) => opened.get(seats.get(id).zone.zone_id).taken.has(id);

function paintSeat(button) {
  const isTaken = isTakenSeat(button.id);
  button.disabled = isTaken;
  button.textContent = isTaken ? '×' : seats.get(button.id).number;
}

function seatButton(s) {
  const button = el('button', { type: 'button', className: 'seat', id: s.seat_id, title: seatLabel(event, s.seat_id) });
  paintSeat(button);
  button.onclick = () => toggle(s.seat_id);
  return button;
}

/** Applies the new list of taken seats of a zone; if one of them was chosen, says so and drops the selection. */
function applyTaken(zoneId, unavailable) {
  const known = opened.get(zoneId);
  known.taken = new Set([...known.offSale, ...unavailable]);
  const lost = chosen.filter(isTakenSeat);
  if (lost.length) {
    chosen = [];
    people.clear();
    notice(`Someone has just taken ${lost.map((id) => seatLabel(event, id)).join('; ')}. Choose other seats.`,
      'error');
  }
  for (const b of $('rows').querySelectorAll('.seat')) paintSeat(b);
  render();
}

async function refreshSeats() {
  if (busy) return; // during the hold our own seats would look taken
  // The zone on screen and, if it is another one, the zone of the chosen seats.
  const ids = new Set([zone, chosen.length ? seats.get(chosen[0]).zone : null]
    .filter((z) => z && opened.has(z.zone_id)).map((z) => z.zone_id));
  await Promise.all([...ids].map(async (id) => {
    try {
      const { data } = await ctx.api('GET', `/v1/seat-map/${event.event_id}?zone_id=${encodeURIComponent(id)}`);
      if (!busy) applyTaken(id, data.unavailable);
    } catch {
      // Informative: tried again in the next round.
    }
  }));
}

async function watchOccupancy() {
  for (;;) {
    if (!document.hidden) {
      try {
        shares = occupancy(event.zones, await publicGet(`/v1/events/${event.event_id}/availability`));
        venue.fill(shares);
        renderTabs();
      } catch (e) {
        if (!(e instanceof ApiError)) throw e; // informative: the colours stay as they were
      }
    }
    await sleep(OCCUPANCY_MS);
  }
}

/** You and your friends, in the order of the profile (plus the ones reservation knows). */
function known() {
  const ids = [user.user_id, ...user.friends];
  for (const id of eligibility?.keys() ?? []) if (!ids.includes(id)) ids.push(id);
  return ids;
}

/** Those offered in the menus: only you until reservation says which friends can receive a ticket. */
function candidates() {
  return known().filter((p) => p === user.user_id || (eligibility && !NOT_OFFERED.has(blocked(p))));
}

function blocked(p) {
  if (!eligibility) return '';
  return eligibility.has(p) ? eligibility.get(p) : 'not_friend';
}

function peopleInfo() {
  const box = $('people-info');
  let text = '';
  box.classList.toggle('error', !canBuy);
  if (!canBuy) {
    text = 'You already made your purchase in this event. Only one purchase per account is allowed.';
  } else if (eligibility && candidates().every((p) => blocked(p))) {
    text = 'Everyone in your list already has a ticket or cannot receive one yet.';
  } else if (blocked(user.user_id) === 'has_seat') {
    text = 'You already have a ticket for this event: you can choose seats for your friends.';
  }
  const hidden = known().length - candidates().length;
  if (canBuy && eligibility && hidden) {
    text += `${text ? ' ' : ''}${hidden} ${hidden === 1 ? 'friend is' : 'friends are'} not listed: they need a verified account and 24 h of friendship.`;
  }
  box.textContent = text;
  show('people-info', Boolean(text));
}

async function refreshPeople() {
  if (busy) return;
  try {
    const { data } = await ctx.api('GET', `/v1/beneficiaries/${event.event_id}`);
    if (busy) return;
    eligibility = new Map(data.people.map((p) => [p.user_id, p.reason || '']));
    canBuy = data.can_buy;
    const lost = [...people].filter(([, p]) => p && blocked(p));
    for (const [seat] of lost) people.set(seat, '');
    if (lost.length) notice('Someone in your selection can no longer receive a ticket: choose another person.', 'error');
    peopleInfo();
    render();
  } catch {
    // Informative: the hold checks it again.
  }
}

async function watchSeats() {
  for (;;) {
    if (!document.hidden) await Promise.all([refreshSeats(), refreshPeople()]);
    await sleep(REFRESH_MS);
  }
}

async function pickZone(z, { scrollToMap = false } = {}) {
  zone = z;
  venue.select(event.zones.indexOf(z));
  renderTabs();
  show('zone-placeholder', false);
  show('zone-map', false);
  const pill = $('zone-price-pill');
  pill.textContent = z.price ? `${money(z.price)} / seat` : '';
  pill.hidden = !z.price;
  $('zone-info').textContent = `${z.name}: loading its seats…`;
  if (scrollToMap && window.scrollY > 260) {
    document.querySelector('.zoom-panel')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
  try {
    if (!opened.has(z.zone_id)) {
      const { rows, off_sale: offSale, unavailable } = await loadZone(event.event_id, z.zone_id);
      for (const row of rows) for (const s of row.seats) seats.set(s.seat_id, { ...s, zone: z, row });
      opened.set(z.zone_id, { rows, offSale, taken: new Set(unavailable) });
    }
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (zone === z) $('zone-info').textContent = `The seats of ${z.name} could not be loaded. Choose it again in a moment.`;
    return;
  }
  if (zone !== z) return; // another zone was chosen meanwhile
  renderZone();
  render();
  refreshSeats();
}

/** Compact price label: "$2,200" when whole currency units, "$2,200.50" otherwise. */
function shortMoney(price) {
  if (!price) return '—';
  const whole = price.amount_minor % 100 === 0;
  return new Intl.NumberFormat('es-MX', {
    style: 'currency',
    currency: price.currency,
    minimumFractionDigits: whole ? 0 : 2,
    maximumFractionDigits: whole ? 0 : 2,
  }).format(price.amount_minor / 100);
}

/** Groups consecutive sections by letter ring/block (e.g. A01–A18 → Section A) while preserving exact event.zones order. */
function groupZones(zones) {
  const codeOf = (z) => z.name.replace(/^Section\s+/i, '');
  const letterOf = (z) => {
    const m = /^([A-Z])\d+/i.exec(codeOf(z));
    return m ? m[1].toUpperCase() : null;
  };
  const hasCodes = zones.length > 8 && zones.filter((z) => letterOf(z)).length >= zones.length * 0.6;
  if (!hasCodes) return [{ key: 'all', title: null, zones }];

  const groups = [];
  for (const z of zones) {
    const letter = letterOf(z) || 'Other';
    const last = groups[groups.length - 1];
    if (last && last.key === letter) {
      last.zones.push(z);
    } else {
      groups.push({ key: letter, title: letter === 'Other' ? 'Other sections' : `Tier ${letter}`, zones: [z] });
    }
  }
  return groups;
}

function priceRangeText(zones) {
  const amounts = zones.map((z) => z.price).filter(Boolean);
  if (!amounts.length) return '';
  const min = amounts.reduce((a, b) => (b.amount_minor < a.amount_minor ? b : a));
  const max = amounts.reduce((a, b) => (b.amount_minor > a.amount_minor ? b : a));
  return min.amount_minor === max.amount_minor
    ? shortMoney(min)
    : `${shortMoney(min)} – ${shortMoney(max)}`;
}

function renderZoneFilters(groups) {
  const bar = $('zone-filters');
  if (groups.length <= 1) {
    bar.hidden = true;
    bar.replaceChildren();
    return;
  }
  bar.hidden = false;
  const makeBtn = (key, label) => {
    const btn = el('button', {
      type: 'button',
      className: `zone-filter-chip${activeTier === key ? ' active' : ''}`,
      textContent: label,
    });
    btn.setAttribute('aria-pressed', String(activeTier === key));
    btn.onclick = () => {
      activeTier = key;
      renderTabs();
    };
    return btn;
  };
  bar.replaceChildren(
    makeBtn('all', `All (${event.zones.length})`),
    ...groups.map((g) => {
      const range = priceRangeText(g.zones);
      return makeBtn(g.key, range ? `${g.title} · ${range}` : g.title);
    }),
  );
}

function renderTabs() {
  const compact = event.zones.length > 8;
  const prevButtons = [...$('zones').querySelectorAll('button')];
  const focused = prevButtons.indexOf(document.activeElement);
  const groups = groupZones(event.zones);
  renderZoneFilters(groups);

  const makeTile = (z) => {
    const share = shares.get(z.zone_id);
    const pct = share === undefined ? 0 : Math.round(share * 100);
    const code = compact ? z.name.replace(/^Section\s+/i, '') : z.name;
    const status = share === undefined ? '—' : share >= 1 ? 'Full' : `${pct}% taken`;

    const barFill = el('span', { className: 'zone-tile-fill' });
    barFill.style.width = `${pct}%`;

    const b = el('button', { type: 'button', className: `zone-tile${share >= 1 ? ' full' : ''}`, title: `${z.name} · ${money(z.price)} · ${takenText(share)}` },
      el('span', { className: 'zone-tile-top' },
        el('strong', { className: 'zone-tile-code', textContent: code }),
        el('span', { className: 'zone-tile-occ', textContent: status })),
      el('span', { className: 'zone-tile-price', textContent: shortMoney(z.price) }),
      el('span', { className: 'zone-tile-bar', ariaHidden: 'true' }, barFill));
    b.style.setProperty('--taken', `${pct}%`);
    b.setAttribute('aria-pressed', String(z === zone));
    b.setAttribute('aria-label', `${z.name} · ${money(z.price)} · ${takenText(share)}`);
    b.onclick = () => pickZone(z, { scrollToMap: true });
    return b;
  };

  if (groups.length === 1 && !groups[0].title) {
    $('zones').replaceChildren(
      el('div', { className: 'zone-grid zone-grid--wide' }, ...groups[0].zones.map(makeTile)),
    );
  } else {
    $('zones').replaceChildren(...groups.map((g) => {
      const range = priceRangeText(g.zones);
      const wrap = el('div', { className: 'zone-group' },
        el('div', { className: 'zone-group-head' },
          el('strong', { textContent: g.title }),
          el('span', { className: 'zone-group-meta', textContent: `${g.zones.length} sections${range ? ` · ${range}` : ''}` })),
        el('div', { className: 'zone-grid' }, ...g.zones.map(makeTile)));
      wrap.hidden = activeTier !== 'all' && activeTier !== g.key;
      return wrap;
    }));
  }

  const nextButtons = [...$('zones').querySelectorAll('button')];
  if (focused >= 0 && nextButtons[focused]) nextButtons[focused].focus();
}

function renderZone() {
  const share = shares.get(zone.zone_id);
  const occPart = share !== undefined ? ` · ${takenText(share)}` : '';
  $('zone-info').textContent = `${zone.name} · ${zone.seat_count} seats${occPart}`;
  const pill = $('zone-price-pill');
  pill.textContent = zone.price ? `${money(zone.price)} / seat` : '';
  pill.hidden = !zone.price;
  const plan = zoneLayout(opened.get(zone.zone_id).rows, event.plan);
  const at = (node, o) => {
    node.style.left = `${o.x * UNIT}rem`;
    node.style.top = `${o.y * UNIT}rem`;
    return node;
  };
  const rows = $('rows');
  rows.style.width = `${plan.width * UNIT + SEAT}rem`;
  rows.style.height = `${plan.height * UNIT + SEAT}rem`;
  rows.replaceChildren(
    ...plan.labels.map((l) => at(el('span', { className: 'row-name', textContent: l.text }), l)),
    ...plan.seats.map((s) => at(seatButton(s.seat), s)),
  );
  $('stage').textContent = event.plan.field ? 'FIELD' : 'STAGE';
  $('stage').style.width = rows.style.width;
  show('zone-placeholder', false);
  show('zone-map', true);
}

/**
 * The chosen seats with their menu of people. Built again only when something in it changed: replacing a menu
 * closes it, and the answers that arrive every REFRESH_MS usually bring nothing new.
 */
function renderList() {
  const shown = JSON.stringify([busy, chosen, [...people], candidates().map((p) => [p, blocked(p)])]);
  if (shown === listed) return;
  listed = shown;
  const focused = $('list').contains(document.activeElement) ? document.activeElement.name : null;
  $('list').replaceChildren(...chosen.map((id) => {
    const select = el('select', { name: id });
    select.setAttribute('aria-label', `Person for ${seatLabel(event, id)}`);
    const cur = people.get(id) || '';
    const selfTakenElsewhere = [...people].some(([s, q]) => s !== id && q === user.user_id);
    const promptText = selfTakenElsewhere || blocked(user.user_id) ? '— Choose a friend —' : '— Choose a person —';
    const placeholder = el('option', { value: '', textContent: promptText, disabled: true });
    placeholder.selected = !cur;
    select.append(placeholder,
      ...candidates().map((p) => {
        const why = blocked(p);
        const note = why === 'has_seat' && p === user.user_id ? 'you already have a ticket' : REASON[why];
        return el('option', {
          value: p, textContent: personName(user, p) + (why ? ` — ${note}` : ''),
          disabled: Boolean(why) || [...people].some(([s, q]) => s !== id && q === p),
        });
      }));
    select.value = cur;
    select.disabled = busy;
    select.onchange = () => { people.set(id, select.value); render(); };
    return el('li', {}, el('span', { textContent: seatLabel(event, id) }), select);
  }));
  if (focused) $('list').querySelector(`select[name="${CSS.escape(focused)}"]`)?.focus();
}

function setDockOpen(open) {
  dockOpen = Boolean(open);
  $('dock-drawer').hidden = !dockOpen;
  $('toggle-dock').setAttribute('aria-expanded', String(dockOpen));
  $('dock-chevron').textContent = dockOpen ? '\u25BE' : '\u25B4';
}

function render() {
  for (const b of $('rows').querySelectorAll('.seat')) {
    const on = chosen.includes(b.id);
    b.setAttribute('aria-pressed', on);
    b.setAttribute('aria-label', `${b.title}: ${b.disabled ? 'not free' : on ? 'chosen' : 'free'}`);
  }
  $('count').textContent = `${chosen.length}/${MAX}`;
  renderList();
  show('empty', chosen.length === 0);
  const totalMinor = chosen.reduce((sum, id) => sum + seats.get(id).zone.price.amount_minor, 0);
  const currency = chosen.length ? seats.get(chosen[0]).zone.price.currency : 'MXN';
  const totalText = shortMoney({ amount_minor: totalMinor, currency });
  $('total').textContent = totalText;
  if (chosen.length) {
    const unitPrice = seats.get(chosen[0]).zone.price;
    const unitText = shortMoney(unitPrice);
    const word = chosen.length === 1 ? 'ticket' : 'tickets';
    $('dock-summary').textContent = `${chosen.length} ${word} \u00D7 ${unitText} =`;
  } else {
    $('dock-summary').textContent = 'No seats yet \u00B7';
  }
  $('hold').disabled = busy || !canBuy || !chosen.length || chosen.some((id) => !people.get(id));
  $('hold').textContent = busy ? 'Holding…' : 'Hold & Pay';
  $('attempts').textContent = session.attemptsLeft ?? 3;
}

// --- Hold -----------------------------------------------------------------------

async function hold() {
  const body = {
    event_id: event.event_id,
    seats: chosen.map((id) => ({ seat_id: id, beneficiary_id: people.get(id) })),
  };
  const key = operationKey('hold', body);
  busy = true;
  render();
  try {
    let r;
    for (let i = 0; ; i += 1) {
      try {
        r = await ctx.api('POST', '/v1/holds', { body, key, pass: session.pass });
        break;
      } catch (e) {
        if (e.code !== 'admission_not_ready' || i >= 10) throw e; // IMP-14
        await sleep(1000);
      }
    }
    endOperation('hold');
    save({ attemptsLeft: r.data.attempts_left });
    openHold(r.data);
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (e.status === 0) { // lost answer (S3): was it created?
      const found = await activeHold(ctx).catch(() => null);
      if (found) { endOperation('hold'); openHold(found); return; }
    }
    busy = false;
    if (e.retryable) {
      render();
      $('hold').disabled = true; // repeated from the notice, with the same key
      retryNotice(e, () => { render(); if (!$('hold').disabled) hold(); });
      return;
    }
    endOperation('hold');
    if (PASS_ENDED.has(e.code)) { passEnded(explain(e)); return; }
    if (e.code === 'seats_unavailable') {
      const lost = chosen.filter((id) => new RegExp(`\\b${id}\\b`).test(e.problem.detail || ''));
      for (const id of lost) opened.get(seats.get(id).zone.zone_id).taken.add(id);
      chosen = [];
      people.clear();
      for (const b of $('rows').querySelectorAll('.seat')) paintSeat(b);
      refreshSeats(); // whatever else was taken since the last poll
    }
    if (PEOPLE_CHANGED.has(e.code)) refreshPeople();
    render();
    notice(explain(e), 'error');
    if (e.code === 'already_has_ticket') $('notice').append(' ', el('a', { href: '/tickets.html', textContent: 'See my tickets' }));
  }
}

// --- Turn -----------------------------------------------------------------------

async function watchPass() {
  let stop = null;
  for (;;) {
    try {
      const { data } = await ctx.api('GET', `${base}/${session.entryId}`);
      if (data.status !== 'ADMITTED') { location.replace('/queue.html'); return; }
      show('inactive', Boolean(data.inactive_expires_at));
      if (data.inactive_expires_at && !stop) {
        stop = countdown($('timer'), data.inactive_expires_at, () => passEnded(explain({ code: 'admission_expired' })));
      } else if (!data.inactive_expires_at && stop) {
        stop();
        stop = null;
      }
    } catch (e) {
      if (e.status === 404) { location.replace('/queue.html'); return; }
    }
    await sleep(10000);
  }
}

function syncDockGeometry() {
  const dock = document.querySelector('.checkout-dock');
  const overviewCard = document.querySelector('.overview-panel');
  if (!dock || !overviewCard) return;
  if (window.innerWidth > 960) {
    const r = overviewCard.getBoundingClientRect();
    if (r.width > 0) {
      dock.style.left = `${Math.round(r.left)}px`;
      dock.style.width = `${Math.round(r.width)}px`;
      dock.style.right = 'auto';
    }
  } else {
    dock.style.left = '';
    dock.style.width = '';
    dock.style.right = '';
  }
}

$('event').textContent = event.name;
$('venue').append(venue.node, occupancyLegend());
$('sections-count').textContent = `${event.zones.length} ${event.zones.length === 1 ? 'section' : 'sections'}`;
$('toggle-sections').onclick = () => {
  const body = $('sections-body');
  const nextOpen = body.hidden;
  body.hidden = !nextOpen;
  $('toggle-sections').setAttribute('aria-expanded', String(nextOpen));
  $('sections-toggle-label').textContent = nextOpen ? 'Hide \u25B4' : 'Show \u25BE';
};
$('toggle-dock').onclick = () => setDockOpen(!dockOpen);
$('hold').onclick = hold;
syncDockGeometry();
window.addEventListener('resize', syncDockGeometry, { passive: true });
if (window.ResizeObserver) {
  new ResizeObserver(syncDockGeometry).observe(document.querySelector('.overview-panel'));
}
renderTabs();
render();
watchPass();
const current = await persist(() => activeHold(ctx)); // after refreshing or going back
if (current) openHold(current, true);
else {
  watchOccupancy();
  watchSeats();
}
