import {
  $, ApiError, countdown, el, endOperation, explain, go, money, notice, openHold, operationKey, passEnded,
  persist, personName, retryNotice, save, seatLabel, show, sleep, start,
} from './core.js';

const ctx = await start();
const id = new URLSearchParams(location.search).get('hold');
if (!id) location.replace('/seats.html');
const path = `/v1/holds/${id}`;
const body = { payment_method: { type: 'simulated_card', token: 'tok_demo' } };
let stop = () => {};

function lost(text, attemptsLeft) {
  stop();
  save({ attemptsLeft });
  if (attemptsLeft === 0) passEnded(`${text} You used the 3 attempts of this turn.`);
  else go('/seats.html', { text: `${text} You have ${attemptsLeft} attempts left.`, kind: 'error' });
}

function closed(hold) {
  if (hold.status === 'CONFIRMED') { go(`/order.html?id=${hold.order_id}`); return; }
  const text = {
    EXPIRED: 'The hold expired and the seats were released.',
    CANCELLED: 'The hold was cancelled and the seats were released.',
    PAYMENT_DECLINED: 'The payment was not completed and the seats were released.',
  }[hold.status];
  lost(text, hold.attempts_left);
}

const read = async () => (await ctx.api('GET', path)).data;

/** The countdown reached 0: the sweeper closes the hold in a few seconds. */
async function expired() {
  show('actions', false);
  $('state').textContent = 'Your time is up. Releasing the seats…';
  for (;;) {
    const hold = await persist(read);
    if (hold.status === 'PAYING') { openHold(hold, true); return; }
    if (hold.status !== 'ACTIVE') { closed(hold); return; }
    await sleep(1000);
  }
}

function busy(text) {
  $('pay').disabled = $('cancel').disabled = Boolean(text);
  $('pay').textContent = text || 'Pay';
}

async function pay() {
  notice('');
  busy('Processing the payment…');
  const key = operationKey(`pay:${id}`, body);
  try {
    const r = await ctx.api('POST', `${path}/checkout`, { body, key });
    endOperation(`pay:${id}`);
    stop();
    go(`/order.html?id=${r.data.order_id}`); // 200 PAID or 202 uncertain: the order says which
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (e.code === 'payment_declined') {
      endOperation(`pay:${id}`);
      lost(e.problem.reason === 'platform_failure'
        ? 'The payment could not be processed and the seats were released; this attempt does not count.'
        : 'The payment was declined and the seats were released.', e.problem.attempts_left);
    } else if (e.code === 'hold_expired') {
      stop();
      await expired();
    } else if (e.retryable) {
      if (e.status === 0) { // lost answer: there may be an order in progress
        const hold = await read().catch(() => null);
        if (hold?.order_id) { go(`/order.html?id=${hold.order_id}`); return; }
      }
      retryNotice(e, pay); // same key: never charged twice
    } else {
      busy('');
      notice(explain(e), 'error');
    }
  }
}

async function cancel() {
  if (!confirm('Cancelling releases the seats and uses one of your 3 attempts. Cancel?')) return;
  busy('Cancelling…');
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
    // Every seat of a hold is in one row, so they all cost the same; the total is the price it was held at (R14).
    const price = { ...hold.total, amount_minor: hold.total.amount_minor / hold.seats.length };
    $('list').replaceChildren(...hold.seats.map((s) => el('tr', {},
      el('td', { textContent: seatLabel(ctx.event, s.seat_id) }),
      el('td', { textContent: personName(ctx.user, s.beneficiary_id) }),
      el('td', { className: 'num', textContent: money(price) }))));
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
