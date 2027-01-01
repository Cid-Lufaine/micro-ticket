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
    ? 'The payment was not confirmed in time and the seats were released. If the charge is completed later, it is refunded automatically.'
    : 'The payment was not completed and the seats were released.';
  const { data: hold } = await persist(() => ctx.api('GET', `/v1/holds/${order.hold_id}`));
  save({ attemptsLeft: hold.attempts_left });
  $('left').textContent = `You have ${hold.attempts_left} attempts left in this turn.`;
  $('next').onclick = () => {
    if (hold.attempts_left === 0) passEnded('You used the 3 attempts of this turn.');
    else location.assign('/seats.html');
  };
  show('next');
}

try {
  for (;;) {
    const order = await persist(read);
    notice('');
    if (order.status === 'PAID') { // the only state shown as a success
      save({ entryId: null, pass: null, deadPass: null, attemptsLeft: null });
      panel('paid');
      $('summary').textContent = `${order.ticket_ids.length} ticket(s) for ${money(order.total)}.`;
      break;
    }
    if (order.status === 'PAYMENT_FAILED' || order.status === 'EXPIRED_UNPAID') {
      await failed(order);
      break;
    }
    panel('pending');
    for (let s = order.retry_after ?? 5; s > 0; s -= 1) {
      $('wait').textContent = `Next check in ${s} s`;
      await sleep(1000);
    }
    $('wait').textContent = 'Checking…';
  }
} catch (e) {
  if (!(e instanceof ApiError)) throw e;
  notice(e.status === 404 ? 'The order does not exist.' : explain(e), 'error');
}
