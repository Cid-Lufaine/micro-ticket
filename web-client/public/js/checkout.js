import {
  $, ApiError, countdown, el, endOperation, explain, go, money, notice, openHold, operationKey, passEnded,
  persist, personName, retryNotice, save, seatIndex, seatLabel, show, sleep, start,
} from './core.js';

const ctx = await start();
const id = new URLSearchParams(location.search).get('hold');
if (!id) location.replace('/seats.html');
const path = `/v1/holds/${id}`;
const seats = seatIndex(ctx.event);
const body = { payment_method: { type: 'simulated_card', token: 'tok_demo' } };
let stop = () => {};

function lost(text, attemptsLeft) {
  stop();
  save({ attemptsLeft });
  if (attemptsLeft === 0) passEnded(`${text} Agotaste los 3 intentos de este turno.`);
  else go('/seats.html', { text: `${text} Te quedan ${attemptsLeft} intentos.`, kind: 'error' });
}

function closed(hold) {
  if (hold.status === 'CONFIRMED') { go(`/order.html?id=${hold.order_id}`); return; }
  const text = {
    EXPIRED: 'La retención venció y los asientos se liberaron.',
    CANCELLED: 'La retención se canceló y los asientos se liberaron.',
    PAYMENT_DECLINED: 'El pago no se completó y los asientos se liberaron.',
  }[hold.status];
  lost(text, hold.attempts_left);
}

const read = async () => (await ctx.api('GET', path)).data;

/** La cuenta llegó a 0: el barrido cierra la retención en unos segundos. */
async function expired() {
  show('actions', false);
  $('state').textContent = 'Tu tiempo terminó. Liberando los asientos…';
  for (;;) {
    const hold = await persist(read);
    if (hold.status === 'PAYING') { openHold(hold, true); return; }
    if (hold.status !== 'ACTIVE') { closed(hold); return; }
    await sleep(1000);
  }
}

function busy(text) {
  $('pay').disabled = $('cancel').disabled = Boolean(text);
  $('pay').textContent = text || 'Pagar';
}

async function pay() {
  notice('');
  busy('Procesando el pago…');
  const key = operationKey(`pay:${id}`, body);
  try {
    const r = await ctx.api('POST', `${path}/checkout`, { body, key });
    endOperation(`pay:${id}`);
    stop();
    go(`/order.html?id=${r.data.order_id}`); // 200 PAID o 202 incierta: lo dice la orden
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (e.code === 'payment_declined') {
      endOperation(`pay:${id}`);
      lost(e.problem.reason === 'platform_failure'
        ? 'El pago no se pudo procesar y los asientos se liberaron; este intento no cuenta.'
        : 'El pago fue rechazado y los asientos se liberaron.', e.problem.attempts_left);
    } else if (e.code === 'hold_expired') {
      stop();
      await expired();
    } else if (e.retryable) {
      if (e.status === 0) { // respuesta perdida: puede haber una orden en curso
        const hold = await read().catch(() => null);
        if (hold?.order_id) { go(`/order.html?id=${hold.order_id}`); return; }
      }
      retryNotice(e, pay); // misma clave: nunca se cobra dos veces
    } else {
      busy('');
      notice(explain(e), 'error');
    }
  }
}

async function cancel() {
  if (!confirm('Cancelar libera los asientos y gasta uno de tus 3 intentos. ¿Cancelar?')) return;
  busy('Cancelando…');
  try {
    await ctx.api('DELETE', path);
  } catch (e) {
    if (e.code !== 'invalid_transition') {
      busy('');
      notice(explain(e), 'error');
      return;
    }
  }
  closed(await persist(read));
}

try {
  const hold = await persist(read);
  if (hold.status === 'PAYING' && hold.order_id) openHold(hold, true);
  else if (hold.status !== 'ACTIVE') closed(hold);
  else {
    $('list').replaceChildren(...hold.seats.map((s) => el('tr', {},
      el('td', { textContent: seatLabel(seats, s.seat_id) }),
      el('td', { textContent: personName(ctx.demo, ctx.user, s.beneficiary_id) }),
      el('td', { className: 'num', textContent: money(seats.get(s.seat_id).zone.price) }))));
    $('total').textContent = money(hold.total);
    $('attempts').textContent = hold.attempts_left;
    $('pay').onclick = pay;
    $('cancel').onclick = cancel;
    show('main');
    stop = countdown($('timer'), hold.expires_at, expired);
  }
} catch (e) {
  if (!(e instanceof ApiError)) throw e;
  if (e.status === 404) location.replace('/seats.html');
  else notice(explain(e), 'error');
}
