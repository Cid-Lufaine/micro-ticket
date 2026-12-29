import {
  $, ApiError, el, explain, loadEvent, notice, persist, personName, seatIndex, seatLabel, serverNow, show, start,
} from './core.js';

const STATUS = { ISSUED: 'Issued', CANCELLED: 'Cancelled' };
const ctx = await start({ needEvent: false });
if (ctx.user.role === 'manager') {
  show('tickets-app', false);
  show('manager-guard', true);
} else {
const events = new Map(); // event_id → { event, index } from catalog, or null if it cannot be read
let role = 'holder';
let cursor = null;
let turn = 0; // drops the answer of a tab that is no longer active

/** Reads from catalog, once per event, the events of a page of tickets (name, city and seat labels). */
async function fetchEvents(tickets) {
  const missing = [...new Set(tickets.map((t) => t.event_id))].filter((id) => !events.has(id));
  await Promise.all(missing.map(async (id) => {
    try {
      const event = await loadEvent(id);
      events.set(id, { event, index: seatIndex(event) });
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      events.set(id, null); // the ticket is still shown, with ids instead of names
    }
  }));
}

/** R12: only the holder, up to the event's cancellation window. The server decides; this only hides the button. */
function cancellable(t, event) {
  return t.status === 'ISSUED' && t.holder_id === ctx.user.user_id && event
    && serverNow() < Date.parse(event.starts_at) - event.cancellation_window_hours * 3_600_000;
}

function cancelButton(t, event) {
  const button = el('button', { type: 'button', className: 'small', textContent: 'Cancel ticket' });
  button.onclick = async () => {
    if (!confirm(`Cancel your ticket for ${event.name}? The seat goes back on sale and the refund goes to `
      + 'whoever paid for it. This cannot be undone.')) return;
    button.disabled = true;
    try {
      const { data } = await ctx.api('POST', `/v1/tickets/${t.id}/cancel`, { eventId: t.event_id });
      button.closest('.ticket').replaceWith(card(data));
      notice('Ticket cancelled.', 'info');
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      button.disabled = false; // repeating it is safe: a cancelled ticket answers the same
      notice(explain(e), 'error');
    }
  };
  return el('div', { className: 'actions' }, button);
}

function card(t) {
  const known = events.get(t.event_id);
  const event = known?.event;
  return el('li', { className: 'ticket' },
    el('strong', { textContent: event ? `${event.name} · ${event.city}` : `Event ${t.event_id.slice(0, 8)}` }),
    el('span', { textContent: known ? seatLabel(known.index, t.seat_id) : t.seat_id }),
    el('span', { textContent: `Holder: ${personName(ctx.user, t.holder_id)}` }),
    el('span', { textContent: `Paid by: ${personName(ctx.user, t.payer_id)}` }),
    el('span', { className: 'tag', textContent: STATUS[t.status] || t.status }),
    cancellable(t, event) ? cancelButton(t, event) : '');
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
    await fetchEvents(data.items);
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
}
