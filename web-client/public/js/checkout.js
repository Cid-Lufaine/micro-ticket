import {
  $, ApiError, confirmDialog, countdown, el, endOperation, explain, getVerificationStatus, go, money, notice, openHold,
  operationKey, passEnded, persist, personName, retryNotice, save, seatLabel, show, sleep, start,
} from './core.js';

const ctx = await start();
if (ctx.user.role === 'user' && ctx.user.verified && !getVerificationStatus(ctx.user).readyToBuy) {
  go('/profile.html', {
    text: 'Verify both your email address and official ID before completing checkout.',
    kind: 'error',
  });
  await new Promise(() => {});
}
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

let processing = false;

function busy(text) {
  processing = Boolean(text);
  $('cancel').disabled = processing;
  $('pay').disabled = processing || !isCardComplete();
  $('pay').textContent = text || 'Pay now';
}

// --- Fictional simulated card inputs (strict character + completeness checks; never stored or sent) ---

const CARD_NAME_MAX = 26; // standard payment card embossing character limit
const cleanName = (v) => v.replace(/[^\p{L}\s'-]/gu, '').replace(/\s{2,}/g, ' ').slice(0, CARD_NAME_MAX);
const onlyDigits = (v) => v.replace(/\D/g, '');

function currentMonthYear() {
  const now = new Date();
  return { year: now.getFullYear(), month: now.getMonth() + 1 };
}

function isExpiryValid(monthVal, yearVal) {
  const m = Number(monthVal);
  const y = Number(yearVal);
  if (!m || !y || m < 1 || m > 12) return false;
  const { year, month } = currentMonthYear();
  return y > year || (y === year && m >= month);
}

function cardValidationError() {
  const name = ($('card-name')?.value || '').trim();
  const digits = onlyDigits($('card-number')?.value || '');
  const expMonth = $('card-exp-month')?.value || '';
  const expYear = $('card-exp-year')?.value || '';
  const cvv = onlyDigits($('card-cvv')?.value || '');

  if (name.length < 2) return 'Enter the cardholder name (letters only).';
  if (name.length > CARD_NAME_MAX) return `Cardholder name must be at most ${CARD_NAME_MAX} characters.`;
  if (digits.length !== 16) return `Enter all 16 digits of the card number (${digits.length}/16).`;
  if (!expMonth || !expYear) return 'Select the card expiry month and year.';
  if (!isExpiryValid(expMonth, expYear)) return 'The selected expiry date has already passed.';
  if (cvv.length < 3 || cvv.length > 4) return 'Enter a 3- or 4-digit CVV.';
  return '';
}

function isCardComplete() {
  return cardValidationError() === '';
}

function setupCardInputs() {
  const nameIn = $('card-name');
  const numIn = $('card-number');
  const monthSel = $('card-exp-month');
  const yearSel = $('card-exp-year');
  const cvvIn = $('card-cvv');
  const nameBadge = $('card-name-count');
  const digitsBadge = $('card-digits-count');

  const { year: curYear, month: curMonth } = currentMonthYear();

  // Populate Month dropdown (01..12) and Year dropdown (current year .. +10 years)
  monthSel.replaceChildren(
    el('option', { value: '', textContent: 'MM', disabled: true, selected: true }),
    ...Array.from({ length: 12 }, (_, idx) => {
      const m = String(idx + 1).padStart(2, '0');
      return el('option', { value: m, textContent: m });
    }),
  );
  yearSel.replaceChildren(
    el('option', { value: '', textContent: 'YYYY', disabled: true, selected: true }),
    ...Array.from({ length: 11 }, (_, offset) => {
      const y = String(curYear + offset);
      return el('option', { value: y, textContent: y });
    }),
  );

  const syncMonthBounds = () => {
    const selectedYear = Number(yearSel.value);
    const isCurrentYear = selectedYear === curYear;
    for (const opt of monthSel.options) {
      if (!opt.value) continue;
      opt.disabled = isCurrentYear && Number(opt.value) < curMonth;
    }
    if (isCurrentYear && monthSel.value && Number(monthSel.value) < curMonth) {
      monthSel.value = String(curMonth).padStart(2, '0');
    }
  };

  const formatCardNumber = (raw) => onlyDigits(raw).slice(0, 16).replace(/(.{4})(?=.)/g, '$1 ');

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
    if (nameBadge) {
      const len = nameIn.value.length;
      nameBadge.textContent = `${len} / ${CARD_NAME_MAX}`;
      nameBadge.classList.toggle('complete', nameIn.value.trim().length >= 2 && len <= CARD_NAME_MAX);
      nameBadge.classList.toggle('at-limit', len >= CARD_NAME_MAX);
    }
    const mm = monthSel.value || 'MM';
    const yy = yearSel.value ? yearSel.value.slice(-2) : 'YY';
    $('preview-expiry').textContent = `${mm}/${yy}`;
    digitsBadge.textContent = `${digits.length} / 16`;
    digitsBadge.classList.toggle('complete', digits.length === 16);
    if (!processing) $('pay').disabled = !isCardComplete();
  };

  nameIn.addEventListener('beforeinput', (ev) => {
    if (ev.data && /[^\p{L}\s'-]/u.test(ev.data)) {
      ev.preventDefault();
      return;
    }
    if (ev.data) {
      const selected = (nameIn.selectionEnd ?? 0) - (nameIn.selectionStart ?? 0);
      if (nameIn.value.length - selected >= CARD_NAME_MAX) ev.preventDefault();
    }
  });
  nameIn.addEventListener('input', () => {
    const cleaned = cleanName(nameIn.value);
    if (cleaned !== nameIn.value) nameIn.value = cleaned;
    syncPreview();
  });

  for (const field of [numIn, cvvIn]) {
    field.addEventListener('beforeinput', (ev) => {
      if (ev.data && /\D/.test(ev.data)) ev.preventDefault();
    });
  }

  numIn.addEventListener('input', () => {
    numIn.value = formatCardNumber(numIn.value);
    syncPreview();
  });
  monthSel.addEventListener('change', () => { syncMonthBounds(); syncPreview(); });
  yearSel.addEventListener('change', () => { syncMonthBounds(); syncPreview(); });
  cvvIn.addEventListener('input', () => {
    cvvIn.value = onlyDigits(cvvIn.value).slice(0, 4);
    syncPreview();
  });

  $('card-form').addEventListener('submit', (ev) => {
    ev.preventDefault();
    pay();
  });
  syncMonthBounds();
  syncPreview();
}

function wipeCardInputs() {
  for (const id of ['card-name', 'card-number', 'card-cvv']) {
    if ($(id)) $(id).value = '';
  }
  if ($('card-exp-month')) $('card-exp-month').value = '';
  if ($('card-exp-year')) $('card-exp-year').value = '';
}

async function pay() {
  const err = cardValidationError();
  if (err) {
    notice(err, 'error');
    return;
  }
  notice('');
  busy('Processing the payment…');
  const key = operationKey(`pay:${id}`, body);
  try {
    const r = await ctx.api('POST', `${path}/checkout`, { body, key });
    endOperation(`pay:${id}`);
    wipeCardInputs(); // fictional card values are never retained or sent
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
