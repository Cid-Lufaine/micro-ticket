import { $, ApiError, explain, money, notice, passEnded, persist, save, show, sleep, start } from './core.js';

const ctx = await start();
const id = new URLSearchParams(location.search).get('id');
if (!id) location.replace('/');
const read = async () => (await ctx.api('GET', `/v1/orders/${id}`)).data;

function panel(name) {
  for (const p of ['pending', 'paid', 'failed']) show(p, p === name);
}

async function failed(order) {
  panel('failed');
  $('why').textContent = order.status === 'EXPIRED_UNPAID'
    ? 'El pago no se confirmó a tiempo y los asientos se liberaron. Si el cobro llegara a completarse, se reembolsa automáticamente.'
    : 'El pago no se completó y los asientos se liberaron.';
  const { data: hold } = await persist(() => ctx.api('GET', `/v1/holds/${order.hold_id}`));
  save({ attemptsLeft: hold.attempts_left });
  $('left').textContent = `Te quedan ${hold.attempts_left} intentos en este turno.`;
  $('next').onclick = () => {
    if (hold.attempts_left === 0) passEnded('Agotaste los 3 intentos de este turno.');
    else location.assign('/seats.html');
  };
  show('next');
}

try {
  for (;;) {
    const order = await persist(read);
    notice('');
    if (order.status === 'PAID') { // único estado que se muestra como éxito
      panel('paid');
      $('summary').textContent = `${order.ticket_ids.length} ticket(s) por ${money(order.total)}.`;
      break;
    }
    if (order.status === 'PAYMENT_FAILED' || order.status === 'EXPIRED_UNPAID') {
      await failed(order);
      break;
    }
    panel('pending');
    for (let s = order.retry_after ?? 5; s > 0; s -= 1) {
      $('wait').textContent = `Nueva consulta en ${s} s`;
      await sleep(1000);
    }
    $('wait').textContent = 'Consultando…';
  }
} catch (e) {
  if (!(e instanceof ApiError)) throw e;
  notice(e.status === 404 ? 'La orden no existe.' : explain(e), 'error');
}
