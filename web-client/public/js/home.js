import { $, countdown, currentUser, el, go, loadDemo, money, notice, renderHeader, resetSession, session, showFlash } from './core.js';

const QUEUE_OPENS_BEFORE_MS = 15 * 60_000; // QUEUE_OPENS_BEFORE_SALE_MIN

function when(event) {
  const opens = Date.parse(event.sale_opens_at);
  const node = el('span');
  if (opens <= Date.now()) {
    node.append(el('strong', { className: 'ok', textContent: 'A la venta' }));
  } else if (opens - Date.now() <= 3_600_000) {
    const timer = el('strong', { className: 'timer-inline' });
    node.append('Abre en ', timer);
    countdown(timer, event.sale_opens_at, () => node.replaceChildren(
      el('strong', { className: 'ok', textContent: 'A la venta' })));
  } else {
    const date = new Intl.DateTimeFormat('es-MX', { dateStyle: 'medium', timeStyle: 'short' }).format(opens);
    node.append(`Abre el ${date}`);
  }
  return node;
}

function card(event) {
  const prices = event.zones.map((z) => z.price.amount_minor);
  const from = { amount_minor: Math.min(...prices), currency: event.zones[0].price.currency };
  const join = el('button', { className: 'primary', textContent: 'Hacer fila' });
  join.onclick = () => {
    if (session.eventId !== event.event_id) resetSession({ eventId: event.event_id });
    go(currentUser() ? '/queue.html' : '/login.html?next=/queue.html');
  };
  const queueOpens = event.queue_opens_at
    ? Date.parse(event.queue_opens_at) : Date.parse(event.sale_opens_at) - QUEUE_OPENS_BEFORE_MS;
  const early = queueOpens > Date.now();
  return el('li', { className: 'card event', id: `event-${event.event_id}` },
    el('h2', { textContent: event.name }),
    el('p', { className: 'soft', textContent: `${event.city} · ${event.venue_name} · sala clase ${event.venue_class} · ${event.capacity.toLocaleString('es-MX')} lugares` }),
    el('p', {}, when(event), el('span', { className: 'soft', textContent: ` · desde ${money(from)}` })),
    el('div', { className: 'actions' }, join,
      early ? el('span', { className: 'soft', textContent: 'La fila aún no abre.' }) : ''));
}

async function main() {
  let demo;
  try {
    demo = await loadDemo();
  } catch (e) {
    notice(e.message, 'error');
    return;
  }
  renderHeader(demo);
  showFlash();
  $('events').replaceChildren(...demo.events.map(card));
}

main();
