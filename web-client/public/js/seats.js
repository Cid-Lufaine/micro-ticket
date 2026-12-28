import {
  $, activeHold, ApiError, countdown, el, endOperation, explain, money, notice, openHold, operationKey,
  passEnded, persist, personName, retryNotice, save, seatIndex, seatLabel, session, show, sleep, start,
} from './core.js';
import { geometry, overview, zoneLayout } from './venue.js';

const MAX = 6;
const UNIT = 1.65; // rem por unidad del plano (separación entre asientos)
const SEAT = 1.45; // rem, diámetro del asiento
const PASS_ENDED = new Set(['invalid_admission_pass', 'admission_expired', 'attempts_exhausted']);
const PEOPLE_CHANGED = new Set(['beneficiary_already_has_ticket', 'invalid_beneficiary', 'already_has_ticket']);

const ctx = await start();
const { event, user, demo } = ctx;
const seats = seatIndex(event);
const base = `/v1/queues/${event.event_id}/entries`;
// Ocupados: los que el catálogo no puso a la venta (IMP-47) y los retenidos o vendidos según el mapa de
// asientos (IMP-46), que se consulta cada pocos segundos. La retención sigue siendo lo definitivo.
const offSale = event.off_sale || [];
const REFRESH_MS = 5000;
let taken = new Set(offSale);
let zone = event.zones[0];
const geo = geometry(event);
const venue = overview(event, geo, (i) => pickZone(event.zones[i]));
let chosen = []; // seat_id, en orden de número
const people = new Map(); // seat_id → user_id
// Beneficiarios (IMP-49): null hasta la primera respuesta; luego user_id → motivo ('' = se puede elegir).
let eligibility = null;
let canBuy = true; // I3: una compra por cuenta y evento
const REASON = {
  has_seat: 'ya tiene boleto', friendship_too_recent: 'amistad de menos de 24 h', not_friend: 'no figura como amigo',
};
let busy = false;

if (!session.pass) location.replace('/queue.html');

// --- Selección ------------------------------------------------------------------

function toggle(id) {
  if (busy) return;
  const seat = seats.get(id);
  const numbers = chosen.map((s) => seats.get(s).number);
  const [first, last] = [Math.min(...numbers), Math.max(...numbers)];
  notice('');
  if (chosen.includes(id)) {
    if (seat.number !== first && seat.number !== last) {
      notice('Para conservar un bloque contiguo, quita primero un asiento de los extremos.');
      return;
    }
    chosen = chosen.filter((s) => s !== id);
    people.delete(id);
  } else {
    const sameRow = chosen.length && seats.get(chosen[0]).row === seat.row;
    const adjacent = sameRow && (seat.number === first - 1 || seat.number === last + 1);
    if (adjacent && chosen.length === MAX) {
      notice(`Puedes elegir como máximo ${MAX} asientos.`);
      return;
    }
    if (chosen.length && !adjacent) {
      notice('Los asientos deben ser contiguos y de la misma fila: empezaste una selección nueva.');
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

/** Aplica una nueva lista de ocupados; si alguno estaba elegido, se avisa y se suelta la selección. */
function applyTaken(next) {
  taken = next;
  const lost = chosen.filter((id) => taken.has(id));
  if (lost.length) {
    chosen = [];
    people.clear();
    notice(`Alguien acaba de ocupar ${lost.map((id) => seatLabel(seats, id)).join('; ')}. Elige otros asientos.`,
      'error');
  }
  for (const b of $('rows').querySelectorAll('.seat')) paintSeat(b);
  render();
}

async function refreshSeats() {
  if (busy) return; // durante la retención los propios asientos aparecerían ocupados
  try {
    const { data } = await ctx.api('GET', `/v1/seat-map/${event.event_id}`);
    if (!busy) applyTaken(new Set([...offSale, ...data.unavailable]));
  } catch {
    // Informativo: se reintenta en la siguiente vuelta.
  }
}

/** Tú y tus amigos, en el orden del perfil (más los que conozca reservation). */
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
    text = 'Ya hiciste tu compra en este evento. Solo se permite una compra por cuenta.';
  } else if (candidates().every((p) => blocked(p))) {
    text = 'Todas las personas de tu lista ya tienen boleto o aún no pueden recibirlo.';
  } else if (blocked(user.user_id) === 'has_seat') {
    text = 'Ya tienes boleto para este evento: puedes elegir asientos para tus amigos.';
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
    if (lost.length) notice('Alguien de tu selección ya tiene boleto: elige a otra persona.', 'error');
    peopleInfo();
    render();
  } catch {
    // Informativo: la retención vuelve a comprobarlo.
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
  // Con muchas zonas (estadio) la pestaña muestra solo el código; el nombre completo va en aria-label.
  const compact = event.zones.length > 8;
  $('zones').replaceChildren(...event.zones.map((z) => {
    const b = el('button', { type: 'button', textContent: compact ? z.zone_id : z.name, title: z.name });
    b.setAttribute('aria-pressed', z === zone);
    b.setAttribute('aria-label', `${z.name} · ${money(z.price)}`);
    b.onclick = () => pickZone(z);
    return b;
  }));
  const count = zone.rows.reduce((sum, r) => sum + r.seats.length, 0);
  $('zone-info').textContent = `${zone.name} · ${money(zone.price)} por asiento · ${count} asientos`;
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
  $('stage').textContent = geo.plan.field ? 'CAMPO' : 'ESCENARIO';
  $('stage').style.width = rows.style.width;
}

function render() {
  for (const b of $('rows').querySelectorAll('.seat')) {
    const on = chosen.includes(b.id);
    b.setAttribute('aria-pressed', on);
    b.setAttribute('aria-label', `${b.title}: ${b.disabled ? 'no libre' : on ? 'elegido' : 'libre'}`);
  }
  venue.paint(event.zones.indexOf(zone), chosen, taken);
  $('count').textContent = `${chosen.length}/${MAX}`;
  $('list').replaceChildren(...chosen.map((id) => {
    const select = el('select', { name: id });
    select.setAttribute('aria-label', `Persona para ${seatLabel(seats, id)}`);
    select.append(el('option', { value: '', textContent: 'Elige a una persona…' }),
      ...candidates().map((p) => {
        const why = blocked(p);
        const note = why === 'has_seat' && p === user.user_id ? 'ya tienes boleto' : REASON[why];
        return el('option', {
          value: p, textContent: personName(demo, user, p) + (why ? ` — ${note}` : ''),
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
  $('hold').textContent = busy ? 'Reteniendo…' : 'Retener asientos';
  $('attempts').textContent = session.attemptsLeft ?? 3;
}

// --- Retención -------------------------------------------------------------------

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
    if (e.status === 0) { // respuesta perdida (S3): ¿se creó?
      const found = await activeHold(ctx).catch(() => null);
      if (found) { endOperation('hold'); openHold(found); return; }
    }
    busy = false;
    if (e.retryable) {
      render();
      $('hold').disabled = true; // se repite desde el aviso, con la misma clave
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
      refreshSeats(); // el resto de lo ocupado desde la última consulta
    }
    if (PEOPLE_CHANGED.has(e.code)) refreshPeople();
    render();
    notice(explain(e), 'error');
    if (e.code === 'already_has_ticket') $('notice').append(' ', el('a', { href: '/tickets.html', textContent: 'Ver mis tickets' }));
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
  if (!confirm('Si sales pierdes tu turno. ¿Salir?')) return;
  try {
    await ctx.api('DELETE', `${base}/${session.entryId}`);
  } catch (e) {
    if (e.status !== 404) { notice(explain(e), 'error'); return; }
  }
  passEnded('Saliste de la fila.', 'info');
};
renderMap();
render();
watchPass();
const current = await persist(() => activeHold(ctx)); // tras refrescar o volver atrás
if (current) openHold(current, true);
else watchSeats();
