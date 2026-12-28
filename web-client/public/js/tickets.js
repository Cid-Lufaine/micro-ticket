import { $, ApiError, el, explain, notice, persist, personName, seatIndex, seatLabel, show, start } from './core.js';

const STATUS = { ISSUED: 'Emitido', CANCELLED: 'Cancelado' };
const ctx = await start({ needEvent: false });
const indexes = new Map(); // event_id → índice del plano
let role = 'holder';
let cursor = null;
let turn = 0; // descarta la respuesta de una pestaña que ya no está activa

function card(t) {
  const event = ctx.demo.events.find((e) => e.event_id === t.event_id);
  if (event && !indexes.has(event.event_id)) indexes.set(event.event_id, seatIndex(event));
  return el('li', { className: 'ticket' },
    el('strong', { textContent: event ? `${event.name} · ${event.city}` : `Evento ${t.event_id.slice(0, 8)}` }),
    el('span', { textContent: event ? seatLabel(indexes.get(event.event_id), t.seat_id) : t.seat_id }),
    el('span', { textContent: `Titular: ${personName(ctx.demo, ctx.user, t.holder_id)}` }),
    el('span', { textContent: `Pagado por: ${personName(ctx.demo, ctx.user, t.payer_id)}` }),
    el('span', { className: 'tag', textContent: STATUS[t.status] || t.status }));
}

async function load(reset) {
  const mine = ++turn;
  if (reset) {
    cursor = null;
    $('list').replaceChildren();
    show('empty', false);
  }
  show('more', false);
  const query = `/v1/tickets?role=${role}&limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`;
  try {
    const { data } = await persist(() => ctx.api('GET', query));
    if (mine !== turn) return;
    $('list').append(...data.items.map(card));
    cursor = data.next_cursor;
    show('more', Boolean(cursor));
    show('empty', $('list').children.length === 0);
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    notice(explain(e), 'error');
  }
}

for (const b of document.querySelectorAll('[data-role]')) {
  b.onclick = () => {
    role = b.dataset.role;
    for (const o of document.querySelectorAll('[data-role]')) o.setAttribute('aria-pressed', o === b);
    load(true);
  };
}
$('more').onclick = () => load(false);
load(true);
