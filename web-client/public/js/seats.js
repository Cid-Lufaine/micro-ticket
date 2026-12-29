import {
  $, activeHold, ApiError, countdown, el, endOperation, explain, money, notice, openHold, operationKey,
  passEnded, persist, personName, retryNotice, save, seatIndex, seatLabel, session, show, sleep, start,
} from './core.js';
import { geometry, overview, zoneLayout } from './venue.js';

const MAX = 6;
const UNIT = 1.65; // rem per unit of the plan (distance between seats)
const SEAT = 1.45; // rem, diameter of the seat
const PASS_ENDED = new Set(['invalid_admission_pass', 'admission_expired', 'attempts_exhausted']);
const PEOPLE_CHANGED = new Set(['beneficiary_already_has_ticket', 'invalid_beneficiary', 'already_has_ticket']);

const ctx = await start();
const { event, user } = ctx;
const seats = seatIndex(event);
const base = `/v1/queues/${event.event_id}/entries`;
// Taken: the ones the catalogue did not put on sale (IMP-47) and the ones held or sold according to the seat
// map (IMP-46), polled every few seconds. The hold still has the last word.
const offSale = event.off_sale || [];
const REFRESH_MS = 5000;
let taken = new Set(offSale);
let zone = event.zones[0];
const geo = geometry(event);
const venue = overview(event, geo, (i) => pickZone(event.zones[i]));
let chosen = []; // seat_id, in order of number
const people = new Map(); // seat_id → user_id
// Beneficiaries (IMP-49): null until the first answer; then user_id → reason ('' = can be chosen).
let eligibility = null;
let canBuy = true; // I3: one purchase per account and event
const REASON = {
  has_seat: 'already has a ticket', friendship_too_recent: 'friends for less than 24 h', not_friend: 'not listed as a friend',
};
let busy = false;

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
    people.set(id, candidates().find((p) => !used.has(p) && !blocked(p)) || '');
  }
  render();
}

function paintSeat(button) {
  const isTaken = taken.has(button.id);
  button.disabled = isTaken;
  button.textContent = isTaken ? '×' : seats.get(button.id).number;
}

function seatButton(s) {
  const button = el('button', { type: 'button', className: 'seat', id: s.seat_id, title: seatLabel(seats, s.seat_id) });
  paintSeat(button);
  button.onclick = () => toggle(s.seat_id);
  return button;
}

/** Applies a new list of taken seats; if one of them was chosen, says so and drops the selection. */
function applyTaken(next) {
  taken = next;
  const lost = chosen.filter((id) => taken.has(id));
  if (lost.length) {
    chosen = [];
    people.clear();
    notice(`Someone has just taken ${lost.map((id) => seatLabel(seats, id)).join('; ')}. Choose other seats.`,
      'error');
  }
  for (const b of $('rows').querySelectorAll('.seat')) paintSeat(b);
  render();
}

async function refreshSeats() {
  if (busy) return; // during the hold our own seats would look taken
  try {
    const { data } = await ctx.api('GET', `/v1/seat-map/${event.event_id}`);
    if (!busy) applyTaken(new Set([...offSale, ...data.unavailable]));
  } catch {
    // Informative: tried again in the next round.
  }
}

/** You and your friends, in the order of the profile (plus the ones reservation knows). */
function candidates() {
  const ids = [user.user_id, ...user.friends];
  for (const id of eligibility?.keys() ?? []) if (!ids.includes(id)) ids.push(id);
  return ids;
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
  } else if (candidates().every((p) => blocked(p))) {
    text = 'Everyone in your list already has a ticket or cannot receive one yet.';
  } else if (blocked(user.user_id) === 'has_seat') {
    text = 'You already have a ticket for this event: you can choose seats for your friends.';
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
    if (lost.length) notice('Someone in your selection already has a ticket: choose another person.', 'error');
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

function pickZone(z) {
  zone = z;
  renderMap();
  render();
}

function renderMap() {
  // With many zones (stadium) the tab shows only the code; the full name goes in aria-label.
  const compact = event.zones.length > 8;
  $('zones').replaceChildren(...event.zones.map((z) => {
    const b = el('button', { type: 'button', textContent: compact ? z.zone_id : z.name, title: z.name });
    b.setAttribute('aria-pressed', z === zone);
    b.setAttribute('aria-label', `${z.name} · ${money(z.price)}`);
    b.onclick = () => pickZone(z);
    return b;
  }));
  const count = zone.rows.reduce((sum, r) => sum + r.seats.length, 0);
  $('zone-info').textContent = `${zone.name} · ${money(zone.price)} per seat · ${count} seats`;
  const plan = zoneLayout(zone, geo);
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
  $('stage').textContent = geo.plan.field ? 'CAMPO' : 'STAGE';
  $('stage').style.width = rows.style.width;
}

function render() {
  for (const b of $('rows').querySelectorAll('.seat')) {
    const on = chosen.includes(b.id);
    b.setAttribute('aria-pressed', on);
    b.setAttribute('aria-label', `${b.title}: ${b.disabled ? 'not free' : on ? 'chosen' : 'free'}`);
  }
  venue.paint(event.zones.indexOf(zone), chosen, taken);
  $('count').textContent = `${chosen.length}/${MAX}`;
  $('list').replaceChildren(...chosen.map((id) => {
    const select = el('select', { name: id });
    select.setAttribute('aria-label', `Person for ${seatLabel(seats, id)}`);
    select.append(el('option', { value: '', textContent: 'Choose a person…' }),
      ...candidates().map((p) => {
        const why = blocked(p);
        const note = why === 'has_seat' && p === user.user_id ? 'you already have a ticket' : REASON[why];
        return el('option', {
          value: p, textContent: personName(user, p) + (why ? ` — ${note}` : ''),
          disabled: Boolean(why) || [...people].some(([s, q]) => s !== id && q === p),
        });
      }));
    select.value = people.get(id);
    select.disabled = busy;
    select.onchange = () => { people.set(id, select.value); render(); };
    return el('li', {}, el('span', { textContent: seatLabel(seats, id) }), select);
  }));
  show('empty', chosen.length === 0);
  const total = chosen.reduce((sum, id) => sum + seats.get(id).zone.price.amount_minor, 0);
  $('total').textContent = money({ amount_minor: total, currency: 'MXN' });
  $('hold').disabled = busy || !canBuy || !chosen.length || chosen.some((id) => !people.get(id));
  $('hold').textContent = busy ? 'Holding…' : 'Hold seats';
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
      taken = new Set([...taken, ...lost]);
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

// --- Turno -----------------------------------------------------------------------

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

$('event').textContent = event.name;
$('venue').append(venue.node);
$('hold').onclick = hold;
$('leave').onclick = async () => {
  if (!confirm('If you leave you lose your turn. Leave?')) return;
  try {
    await ctx.api('DELETE', `${base}/${session.entryId}`);
  } catch (e) {
    if (e.status !== 404) { notice(explain(e), 'error'); return; }
  }
  passEnded('You left the queue.', 'info');
};
renderMap();
render();
watchPass();
const current = await persist(() => activeHold(ctx)); // after refreshing or going back
if (current) openHold(current, true);
else watchSeats();
