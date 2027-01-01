import {
  $, ApiError, confirmDialog, el, explain, loadEvent, notice, persist, personName, save, seatLabel, serverNow, session,
  show, start,
} from './core.js';

const STATUS = { ISSUED: 'Issued', CANCELLED: 'Cancelled' };
const KNOWN_GENRES = new Set(['rock', 'pop', 'electronic', 'indie', 'jazz', 'acoustic', 'classical', 'latin', 'other']);
const shortDate = new Intl.DateTimeFormat('en', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
const shortTime = new Intl.DateTimeFormat('en', { hour: 'numeric', minute: '2-digit' });
const AVATAR_TONES = ['tone-blue', 'tone-emerald', 'tone-violet', 'tone-amber', 'tone-rose', 'tone-teal'];

const ctx = await start({ needEvent: false });
if (ctx.user.role !== 'user') {
  show('tickets-app', false);
  show('manager-guard', true);
} else {
  const events = new Map(); // event_id → { event } from catalog, or null if it cannot be read
  const companionsByEvent = new Map(); // event_id → Set<user_id> of friends going to the same event
  let role = 'holder';
  let cursor = null;
  let turn = 0; // drops the answer of a tab that is no longer active
  let rawTickets = [];

  const genreImage = (g) => `/img/genres/${KNOWN_GENRES.has(g) ? g : 'other'}.webp`;

  /** 2 uppercase letters: first letter of first name + first letter of last name. */
  function initialsOf(label) {
    const clean = (label || '').replace(/\s*\(you\)\s*$/i, '').replace(/^#/, '').trim();
    if (!clean) return '??';
    const parts = clean.split(/[\s._-]+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return clean.slice(0, 2).toUpperCase();
  }

  function toneFor(id) {
    let hash = 0;
    for (let i = 0; i < id.length; i += 1) hash = ((hash << 5) - hash + id.charCodeAt(i)) | 0;
    return AVATAR_TONES[Math.abs(hash) % AVATAR_TONES.length];
  }

  function avatarNode(userId, label, size = '') {
    const text = initialsOf(label);
    return el('span', {
      className: `avatar-circle ${toneFor(userId)}${size ? ` avatar-${size}` : ''}`,
      title: label,
      ariaHidden: 'true',
      textContent: text,
    });
  }

  function personChip(userId, roleLabel = '') {
    const label = personName(ctx.user, userId);
    return el('span', { className: 'person-chip' },
      avatarNode(userId, label, 'sm'),
      el('span', { className: 'person-chip-text' },
        roleLabel ? el('span', { className: 'person-chip-role', textContent: `${roleLabel}: ` }) : '',
        el('strong', { textContent: label })));
  }

  function relativeWhen(iso) {
    if (!iso) return null;
    const diffMs = Date.parse(iso) - serverNow();
    if (diffMs <= 0) return { text: 'Past event', cls: 'badge-soft' };
    const days = Math.ceil(diffMs / 86_400_000);
    if (days <= 1) return { text: 'Tomorrow / Today', cls: 'badge-warn' };
    if (days <= 7) return { text: `In ${days} days`, cls: 'badge-ok' };
    return { text: `In ${days} days`, cls: 'badge-accent' };
  }

  /** Reads from catalog, once per event, the events of a page of tickets (name, city, genre, date, seat labels). */
  async function fetchEvents(tickets) {
    const missing = [...new Set(tickets.map((t) => t.event_id))].filter((id) => !events.has(id));
    await Promise.all(missing.map(async (id) => {
      try {
        events.set(id, { event: await loadEvent(id) });
      } catch (e) {
        if (!(e instanceof ApiError)) throw e;
        events.set(id, null); // the ticket is still shown, with ids instead of names
      }
    }));
  }

  /** Collects friends going with you per event across tickets you paid for or that friends paid for you. */
  async function fetchCompanions() {
    companionsByEvent.clear();
    const results = await Promise.allSettled([
      ctx.api('GET', '/v1/tickets?role=buyer&limit=100'),
      ctx.api('GET', '/v1/tickets?role=holder&limit=100'),
    ]);
    for (const res of results) {
      if (res.status !== 'fulfilled') continue;
      for (const t of res.value.data.items || []) {
        if (t.status !== 'ISSUED') continue;
        const set = companionsByEvent.get(t.event_id) || new Set();
        if (t.holder_id && t.holder_id !== ctx.user.user_id) set.add(t.holder_id);
        if (t.payer_id && t.payer_id !== ctx.user.user_id) set.add(t.payer_id);
        if (set.size) companionsByEvent.set(t.event_id, set);
      }
    }
  }

  /** R12: only the holder, up to the event's cancellation window. The server decides; this only hides the button. */
  function cancellable(t, event) {
    return t.status === 'ISSUED' && t.holder_id === ctx.user.user_id && event
      && serverNow() < Date.parse(event.starts_at) - event.cancellation_window_hours * 3_600_000;
  }

  function cancelButton(t, event) {
    const button = el('button', { type: 'button', className: 'small btn-danger', textContent: 'Cancel ticket' });
    button.onclick = async () => {
      const confirmed = await confirmDialog({
        title: `Cancel ticket for ${event.name}?`,
        message: 'The seat will return to inventory and a 100% refund will be issued to whoever paid for it. This action cannot be undone.',
        confirmText: 'Yes, cancel ticket',
        cancelText: 'Keep ticket',
        danger: true,
      });
      if (!confirmed) return;
      button.disabled = true;
      try {
        const { data } = await ctx.api('POST', `/v1/tickets/${t.id}/cancel`, { eventId: t.event_id });
        if (session.eventId === t.event_id) save({ entryId: null, pass: null, deadPass: null, attemptsLeft: null });
        const idx = rawTickets.findIndex((item) => item.id === t.id);
        if (idx >= 0) rawTickets[idx] = data;
        button.closest('.ticket').replaceWith(card(data));
        notice('Ticket cancelled. Your refund is being processed.', 'ok');
      } catch (e) {
        if (!(e instanceof ApiError)) throw e;
        button.disabled = false; // repeating it is safe: a cancelled ticket answers the same
        notice(explain(e), 'error');
      }
    };
    return el('div', { className: 'ticket-actions' }, button);
  }

  function card(t) {
    const known = events.get(t.event_id);
    const event = known?.event;
    const isCancelled = t.status === 'CANCELLED';
    const when = event ? relativeWhen(event.starts_at) : null;

    // Friends attending this concert with you (excluding the current ticket's holder when viewing someone else's)
    const friendsGoing = [...(companionsByEvent.get(t.event_id) || [])]
      .filter((fid) => fid !== ctx.user.user_id)
      .sort((a, b) => personName(ctx.user, a).localeCompare(personName(ctx.user, b)));

    const media = event
      ? el('a', { href: `/#/event/${t.event_id}`, className: 'ticket-media', ariaLabel: `View ${event.name}` },
        el('img', {
          src: genreImage(event.genre),
          alt: event.name,
          width: 320,
          height: 180,
          loading: 'lazy',
          decoding: 'async',
        }),
        when && !isCancelled ? el('span', { className: `badge ticket-when ${when.cls}`, textContent: when.text }) : '')
      : '';

    const companionsRow = friendsGoing.length
      ? el('div', { className: 'ticket-companions' },
        el('span', { className: 'companions-label', textContent: 'Going with' }),
        el('div', { className: 'companions-list' },
          ...friendsGoing.map((fid) => {
            const name = personName(ctx.user, fid);
            return el('span', { className: 'companion-pill', title: name },
              avatarNode(fid, name, 'xs'),
              el('span', { textContent: name }));
          })))
      : '';

    const detailsDrawer = el('details', { className: 'ticket-details' },
      el('summary', { className: 'ticket-details-toggle' },
        el('span', { textContent: 'Ticket details' }),
        el('span', { className: 'ticket-details-chevron', ariaHidden: 'true', textContent: '\u25BE' })),
      el('div', { className: 'ticket-details-body' },
        personChip(t.holder_id, 'Holder'),
        personChip(t.payer_id, 'Paid by'),
        el('span', { className: 'ticket-id-pill soft', textContent: `Pass #${t.id.slice(0, 8)}` })));

    return el('li', { className: `ticket ticket-pass${isCancelled ? ' is-cancelled' : ''}` },
      media,
      el('div', { className: 'ticket-main' },
        el('div', { className: 'ticket-head' },
          el('div', {},
            el('strong', {
              className: 'ticket-title',
              textContent: event ? `${event.name} · ${event.city}` : `Event ${t.event_id.slice(0, 8)}`,
            }),
            event ? el('span', {
              className: 'ticket-meta',
              textContent: `${shortDate.format(Date.parse(event.starts_at))} · ${shortTime.format(Date.parse(event.starts_at))} · ${event.venue_name}`,
            }) : ''),
          el('span', {
            className: `badge tag ${isCancelled ? 'badge-bad' : 'badge-ok'}`,
            textContent: STATUS[t.status] || t.status,
          })),
        el('div', { className: 'ticket-seat-row' },
          el('div', { className: 'ticket-seat' },
            el('span', { textContent: known ? seatLabel(known.event, t.seat_id) : t.seat_id })),
          cancellable(t, event) ? cancelButton(t, event) : ''),
        companionsRow,
        detailsDrawer));
  }

  function applyFiltersAndRender() {
    const filter = $('ticket-filter').value;
    const sort = $('ticket-sort').value;
    const q = $('ticket-search').value.trim().toLowerCase();
    const now = serverNow();

    let items = rawTickets.filter((t) => {
      const ev = events.get(t.event_id)?.event;
      if (filter === 'upcoming') {
        if (t.status !== 'ISSUED') return false;
        if (ev && Date.parse(ev.starts_at) <= now) return false;
      } else if (filter === 'active') {
        if (t.status !== 'ISSUED') return false;
      } else if (filter === 'cancelled') {
        if (t.status !== 'CANCELLED') return false;
      }
      if (q) {
        const friends = [...(companionsByEvent.get(t.event_id) || [])].map((id) => personName(ctx.user, id)).join(' ');
        const haystack = [
          ev?.name, ev?.city, ev?.venue_name,
          personName(ctx.user, t.holder_id),
          personName(ctx.user, t.payer_id),
          friends,
        ].filter(Boolean).join(' ').toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });

    items = [...items].sort((a, b) => {
      const ea = events.get(a.event_id)?.event;
      const eb = events.get(b.event_id)?.event;
      if (sort === 'name') {
        return (ea?.name || a.event_id).localeCompare(eb?.name || b.event_id);
      }
      const ta = ea ? Date.parse(ea.starts_at) : Number.MAX_SAFE_INTEGER;
      const tb = eb ? Date.parse(eb.starts_at) : Number.MAX_SAFE_INTEGER;
      if (sort === 'latest') return tb - ta;
      // Soonest upcoming first; push cancelled/past below active upcoming
      const aActive = a.status === 'ISSUED' && ta > now ? 0 : 1;
      const bActive = b.status === 'ISSUED' && tb > now ? 0 : 1;
      if (aActive !== bActive) return aActive - bActive;
      return ta - tb;
    });

    $('list').replaceChildren(...items.map(card));
    const empty = $('empty');
    empty.textContent = rawTickets.length === 0 ? 'There are no tickets.' : 'No tickets match your current filter.';
    show('empty', items.length === 0);
    const counter = $('tickets-counter');
    counter.textContent = `${items.length}${cursor ? '+' : ''} ${items.length === 1 ? 'ticket' : 'tickets'}`;
    counter.hidden = rawTickets.length === 0;
  }

  async function load(reset) {
    const mine = ++turn;
    if (reset) {
      cursor = null;
      rawTickets = [];
      $('list').replaceChildren();
      show('empty', false);
    }
    show('more', false);
    const query = `/v1/tickets?role=${role}&limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`;
    try {
      const [{ data }] = await Promise.all([
        persist(() => ctx.api('GET', query)),
        reset ? fetchCompanions() : Promise.resolve(),
      ]);
      await fetchEvents(data.items);
      if (mine !== turn) return;
      rawTickets = reset ? [...data.items] : [...rawTickets, ...data.items];
      cursor = data.next_cursor;
      show('more', Boolean(cursor));
      applyFiltersAndRender();
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      notice(explain(e), 'error');
    }
  }

  for (const b of document.querySelectorAll('[data-role]')) {
    b.onclick = () => {
      role = b.dataset.role;
      for (const o of document.querySelectorAll('[data-role]')) o.setAttribute('aria-pressed', String(o === b));
      load(true);
    };
  }
  $('ticket-filter').onchange = applyFiltersAndRender;
  $('ticket-sort').onchange = applyFiltersAndRender;
  $('ticket-search').oninput = applyFiltersAndRender;
  $('more').onclick = () => load(false);
  load(true);
}
