import {
  $, ApiError, confirmDialog, countdown, el, endOperation, explain, go, money, notice, openHold, operationKey, passEnded,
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
  $('pay').textContent = text || 'Pay now';
}

// --- Fictional simulated card inputs (strict character filtering; never stored or sent) ---

function setupCardInputs() {
  const nameIn = $('card-name');
  const numIn = $('card-number');
  const expIn = $('card-expiry');
  const cvvIn = $('card-cvv');

  // Name field: letters (including accents), spaces, apostrophes, hyphens — never digits.
  const cleanName = (v) => v.replace(/[^\p{L}\s'-]/gu, '').replace(/\s{2,}/g, ' ');
  // Digits-only sanitizer
  const onlyDigits = (v) => v.replace(/\D/g, '');

  const formatCardNumber = (raw) => onlyDigits(raw).slice(0, 16).replace(/(.{4})(?=.)/g, '$1 ');
  const formatExpiry = (raw) => {
    const d = onlyDigits(raw).slice(0, 4);
    return d.length > 2 ? `${d.slice(0, 2)}/${d.slice(2)}` : d;
  };

  const detectBrand = (digits) => {
    if (digits.startsWith('4')) return 'VISA DEMO';
    if (/^(5[1-5]|2[2-7])/.test(digits)) return 'MASTERCARD DEMO';
    if (/^3[47]/.test(digits)) return 'AMEX DEMO';
    return 'DEMO CARD';
  };

  const syncPreview = () => {
    const digits = onlyDigits(numIn.value);
    const padded = digits.padEnd(16, '\u2022').replace(/(.{4})(?=.)/g, '$1 ');
    $('preview-number').textContent = digits.length ? padded : '\u2022\u2022\u2022\u2022 \u2022\u2022\u2022\u2022 \u2022\u2022\u2022\u2022 \u2022\u2022\u2022\u2022';
    $('preview-brand').textContent = detectBrand(digits);
    $('preview-name').textContent = nameIn.value.trim() ? nameIn.value.trim().toUpperCase() : 'FULL NAME';
    $('preview-expiry').textContent = expIn.value || 'MM/YY';
  };

  nameIn.addEventListener('beforeinput', (ev) => {
    if (ev.data && /[^\p{L}\s'-]/u.test(ev.data)) ev.preventDefault();
  });
  nameIn.addEventListener('input', () => {
    const cleaned = cleanName(nameIn.value);
    if (cleaned !== nameIn.value) nameIn.value = cleaned;
    syncPreview();
  });

  for (const field of [numIn, expIn, cvvIn]) {
    field.addEventListener('beforeinput', (ev) => {
      if (ev.data && /\D/.test(ev.data)) ev.preventDefault();
    });
  }

  numIn.addEventListener('input', () => {
    numIn.value = formatCardNumber(numIn.value);
    syncPreview();
  });
  expIn.addEventListener('input', () => {
    expIn.value = formatExpiry(expIn.value);
    syncPreview();
  });
  cvvIn.addEventListener('input', () => {
    cvvIn.value = onlyDigits(cvvIn.value).slice(0, 4);
  });

  $('card-form').addEventListener('submit', (ev) => {
    ev.preventDefault();
    pay();
  });
  syncPreview();
}

function wipeCardInputs() {
  for (const id of ['card-name', 'card-number', 'card-expiry', 'card-cvv']) {
    if ($(id)) $(id).value = '';
  }
}

async function pay() {
  notice('');
  wipeCardInputs(); // fictional card values are never retained or sent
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
  const confirmed = await confirmDialog({
    title: 'Cancel your seat hold?',
    message: 'Cancelling releases your held seats immediately and counts as one of your 3 attempts for this turn.',
    confirmText: 'Yes, cancel hold',
    cancelText: 'Keep hold',
    danger: true,
  });
  if (!confirmed) return;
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
    setupCardInputs();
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
