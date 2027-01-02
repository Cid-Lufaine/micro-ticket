import {
  $, ApiError, explain, getVerificationStatus, go, notice, personName, retryNotice, save, seatLabel, session, show,
  sleep, start,
} from './core.js';

const ENDED = {
  PAID: 'You already completed your purchase in this turn.',
  ATTEMPTS_EXHAUSTED: 'You used the 3 attempts of this turn.',
  LEFT: 'You left the queue.',
  INACTIVE: 'Your turn expired because of inactivity.',
  EVENT_CANCELLED: 'The event was cancelled.',
  EVENT_CLOSED: 'The sale of this event ended.',
};
const CLOSED = new Set(['EVENT_CANCELLED', 'EVENT_CLOSED']);

const ctx = await start();
if (ctx.user.role === 'user' && ctx.user.verified && !getVerificationStatus(ctx.user).readyToBuy) {
  go('/profile.html', {
    text: 'Verify both your email address and official ID before joining a virtual queue or buying tickets.',
    kind: 'error',
  });
  await new Promise(() => {});
}
const base = `/v1/queues/${ctx.event.event_id}/entries`;
$('event').textContent = ctx.event.name;
let left = false;

function names(ids) {
  const list = ids.map((id) => personName(ctx.user, id));
  return list.length > 1 ? `${list.slice(0, -1).join(', ')} and ${list.at(-1)}` : list[0];
}

/** Notices of the queue (IMP-48): a friend is buying, someone bought you a ticket or you already bought. */
function social(entry) {
  const ticket = entry.holder_ticket;
  const gift = ticket && ticket.payer_id !== ctx.user.user_id ? ticket : null;
  let text = '';
  let ask = false;
  if (entry.has_purchased) {
    text = 'You already made your purchase in this event. Only one purchase per account is allowed, so when your '
      + 'turn comes you will not be able to buy again. You can leave the queue.';
  } else if (gift) {
    const seat = seatLabel(ctx.event, gift.seat_id);
    const who = personName(ctx.user, gift.payer_id);
    if (session.keepAfterTicket === gift.ticket_id) {
      text = `You already have a ticket (${seat}, from ${who}). You are still in the queue to buy for your other friends.`;
    } else {
      text = `${who} bought you a ticket! ${seat}. You can no longer buy one for yourself, but you can stay in the `
        + 'queue to buy tickets for your other friends.';
      ask = true;
    }
  } else if (entry.friends_admitted?.length) {
    const many = entry.friends_admitted.length > 1;
    text = `${names(entry.friends_admitted)} ${many ? 'are' : 'is'} already choosing seats and `
      + 'can buy your ticket. You keep your place in the queue.';
  }
  $('social-text').textContent = text;
  show('social', Boolean(text));
  show('social-actions', ask);
  $('ticket-stay').onclick = () => { save({ keepAfterTicket: gift.ticket_id }); social(entry); };
}

function showEnded(reason) {
  show('waiting', false);
  show('ended');
  $('reason').textContent = ENDED[reason] || 'Your turn has ended.';
  show('again', !CLOSED.has(reason) && reason !== 'PAID');
  show('mine', reason === 'PAID');
}

/** Returns the seconds until the next poll, or null if no more polls are needed. */
function apply(entry) {
  save({ entryId: entry.entry_id });
  if (entry.status === 'ADMITTED') {
    // The pass has already ended for reservation: queue-service will know shortly.
    if (entry.admission_pass === session.deadPass) {
      $('position').textContent = '—';
      $('status').textContent = 'Closing your previous turn…';
      return 2;
    }
    save({ pass: entry.admission_pass, deadPass: null });
    location.replace('/seats.html');
    return null;
  }
  if (entry.status === 'WAITING') {
    $('position').textContent = entry.position ?? '…';
    $('status').textContent = Date.parse(ctx.event.sale_opens_at) > Date.now()
      ? 'The sale is not open yet; you keep your place.' : 'The queue is moving; you keep your place.';
    social(entry);
    return entry.poll_after ?? 2;
  }
  save({ pass: null, entryId: null });
  if (entry.ended_reason === 'SOLD_OUT') {
    location.replace('/sold-out.html');
    return null;
  }
  showEnded(entry.ended_reason);
  return null;
}

async function wait(seconds) {
  for (let s = seconds; s > 0 && !left; s -= 1) {
    $('next').textContent = `Next check in ${s} s`;
    await sleep(1000);
  }
  $('next').textContent = 'Checking…';
}

function failed(e) {
  if (e.code === 'queue_full') {
    location.replace('/queue-full.html'); // R8
  } else if (e.code === 'sold_out') {
    save({ entryId: null, pass: null });
    location.replace('/sold-out.html');
  } else if (e.retryable) {
    retryNotice(e, run, { auto: true });
  } else if (e.code === 'queue_not_open') {
    retryNotice(Object.assign(e, { retryAfter: 5 }), run, { auto: true });
  } else if (e.status === 404 && session.entryId) {
    save({ entryId: null, pass: null });
    showEnded('');
  } else if (e.code === 'already_has_ticket') {
    show('waiting', false);
    showEnded('PAID');
  } else {
    show('waiting', false);
    notice(explain(e), 'error');
  }
}

async function run() {
  show('waiting');
  show('ended', false);
  try {
    let entry = session.entryId
      ? (await ctx.api('GET', `${base}/${session.entryId}`)).data
      : (await ctx.api('POST', base)).data; // the same entry if there was an active one (D5)
    for (;;) {
      const seconds = apply(entry);
      if (seconds === null) return;
      await wait(seconds);
      if (left) return;
      entry = (await ctx.api('GET', `${base}/${session.entryId}`)).data;
    }
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (!left) failed(e);
  }
}

$('leave').onclick = async () => {
  left = true;
  $('leave').disabled = true;
  try {
    if (session.entryId) await ctx.api('DELETE', `${base}/${session.entryId}`);
    save({ entryId: null, pass: null });
    go('/');
  } catch (e) {
    left = false;
    $('leave').disabled = false;
    if (e.status === 404) {
      save({ entryId: null, pass: null });
      go('/');
    } else {
      retryNotice(e, run);
    }
  }
};
$('ticket-leave').onclick = () => $('leave').click();
$('again').onclick = () => { save({ entryId: null }); notice(''); run(); };

run();
