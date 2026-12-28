import {
  $, ApiError, explain, go, notice, personName, retryNotice, save, seatIndex, seatLabel, session, show, sleep, start,
} from './core.js';

const ENDED = {
  PAID: 'Ya completaste tu compra en este turno.',
  ATTEMPTS_EXHAUSTED: 'Agotaste los 3 intentos de este turno.',
  LEFT: 'Saliste de la fila.',
  INACTIVE: 'Tu turno venció por inactividad.',
  EVENT_CANCELLED: 'El evento fue cancelado.',
  EVENT_CLOSED: 'La venta de este evento terminó.',
};
const CLOSED = new Set(['EVENT_CANCELLED', 'EVENT_CLOSED']);

const ctx = await start();
const base = `/v1/queues/${ctx.event.event_id}/entries`;
$('event').textContent = ctx.event.name;
let left = false;

function names(ids) {
  const list = ids.map((id) => personName(ctx.demo, ctx.user, id));
  return list.length > 1 ? `${list.slice(0, -1).join(', ')} y ${list.at(-1)}` : list[0];
}

/** Avisos de la fila (IMP-48): un amigo está comprando, te compraron un boleto o ya compraste. */
function social(entry) {
  const ticket = entry.holder_ticket;
  const gift = ticket && ticket.payer_id !== ctx.user.user_id ? ticket : null;
  let text = '';
  let ask = false;
  if (entry.has_purchased) {
    text = 'Ya hiciste tu compra en este evento. Solo se permite una compra por cuenta, así que cuando llegue tu '
      + 'turno no podrás comprar otra vez. Puedes salir de la fila.';
  } else if (gift) {
    const seat = seatLabel(seatIndex(ctx.event), gift.seat_id);
    const who = personName(ctx.demo, ctx.user, gift.payer_id);
    if (session.keepAfterTicket === gift.ticket_id) {
      text = `Ya tienes boleto (${seat}, de ${who}). Sigues en la fila para comprar a tus otros amigos.`;
    } else {
      text = `¡${who} te compró un boleto! ${seat}. Ya no puedes comprar uno para ti, pero puedes seguir en la `
        + 'fila para comprar boletos a tus otros amigos.';
      ask = true;
    }
  } else if (entry.friends_admitted?.length) {
    const many = entry.friends_admitted.length > 1;
    text = `${names(entry.friends_admitted)} ${many ? 'ya están' : 'ya está'} eligiendo asientos y `
      + `${many ? 'pueden' : 'puede'} comprarte tu boleto. Tú conservas tu lugar en la fila.`;
  }
  $('social-text').textContent = text;
  show('social', Boolean(text));
  show('social-actions', ask);
  $('ticket-stay').onclick = () => { save({ keepAfterTicket: gift.ticket_id }); social(entry); };
}

function showEnded(reason) {
  show('waiting', false);
  show('ended');
  $('reason').textContent = ENDED[reason] || 'Tu turno terminó.';
  show('again', !CLOSED.has(reason) && reason !== 'PAID');
  show('mine', reason === 'PAID');
}

/** Devuelve los segundos hasta la siguiente consulta, o null si no hay que consultar más. */
function apply(entry) {
  save({ entryId: entry.entry_id });
  if (entry.status === 'ADMITTED') {
    // Pase ya terminado para reservation: queue-service lo sabrá en breve.
    if (entry.admission_pass === session.deadPass) {
      $('position').textContent = '—';
      $('status').textContent = 'Cerrando tu turno anterior…';
      return 2;
    }
    save({ pass: entry.admission_pass, deadPass: null });
    location.replace('/seats.html');
    return null;
  }
  if (entry.status === 'WAITING') {
    $('position').textContent = entry.position ?? '…';
    $('status').textContent = Date.parse(ctx.event.sale_opens_at) > Date.now()
      ? 'La venta aún no abre; conservas tu lugar.' : 'La fila está avanzando; conservas tu lugar.';
    social(entry);
    return entry.poll_after ?? 2;
  }
  save({ pass: null, entryId: null });
  showEnded(entry.ended_reason);
  return null;
}

async function wait(seconds) {
  for (let s = seconds; s > 0 && !left; s -= 1) {
    $('next').textContent = `Próxima consulta en ${s} s`;
    await sleep(1000);
  }
  $('next').textContent = 'Consultando…';
}

function failed(e) {
  if (e.code === 'queue_full') {
    location.replace('/queue-full.html'); // R8
  } else if (e.retryable) {
    retryNotice(e, run, { auto: true });
  } else if (e.code === 'queue_not_open') {
    retryNotice(Object.assign(e, { retryAfter: 5 }), run, { auto: true });
  } else if (e.status === 404 && session.entryId) {
    save({ entryId: null, pass: null });
    showEnded('');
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
      : (await ctx.api('POST', base)).data; // la misma entrada si ya había una activa (D5)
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
