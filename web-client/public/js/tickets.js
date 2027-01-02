import {
  $, ApiError, confirmDialog, el, explain, formatDateTime, loadEvent, notice, persist, personName, save, seatLabel,
  serverNow, session, show, start,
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

  // --- Printable E-Ticket (PDF) & Simulated Mobile Wallet Pass --------------------

  const WALLET_KEY = (ticketId) => `ticketguard-wallet:${ticketId}`;

  function isInWallet(ticketId) {
    try { return Boolean(localStorage.getItem(WALLET_KEY(ticketId))); } catch { return false; }
  }

  function setInWallet(ticketId, added) {
    try {
      if (added) localStorage.setItem(WALLET_KEY(ticketId), new Date().toISOString());
      else localStorage.removeItem(WALLET_KEY(ticketId));
    } catch { /* ignore */ }
  }

  /** Deterministic 25x25 vector QR-style SVG built with DOM nodes (100% CSP-safe, no external libs). */
  function makeQrSvgElement(seed, size = 148) {
    const NS = 'http://www.w3.org/2000/svg';
    const N = 25;
    const grid = Array.from({ length: N }, () => Array(N).fill(null));

    const placeFinder = (r0, c0) => {
      for (let dr = -1; dr <= 7; dr += 1) {
        for (let dc = -1; dc <= 7; dc += 1) {
          const r = r0 + dr;
          const c = c0 + dc;
          if (r < 0 || r >= N || c < 0 || c >= N) continue;
          const border = dr === -1 || dr === 7 || dc === -1 || dc === 7;
          const ring = dr === 0 || dr === 6 || dc === 0 || dc === 6;
          const core = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          grid[r][c] = !border && (ring || core);
        }
      }
    };
    placeFinder(0, 0);
    placeFinder(0, N - 7);
    placeFinder(N - 7, 0);

    // Alignment pattern at (16, 16)
    for (let dr = -2; dr <= 2; dr += 1) {
      for (let dc = -2; dc <= 2; dc += 1) {
        const ring = Math.abs(dr) === 2 || Math.abs(dc) === 2;
        const center = dr === 0 && dc === 0;
        grid[16 + dr][16 + dc] = ring || center;
      }
    }
    // Timing lines
    for (let i = 8; i < N - 8; i += 1) {
      if (grid[6][i] === null) grid[6][i] = i % 2 === 0;
      if (grid[i][6] === null) grid[i][6] = i % 2 === 0;
    }

    // Deterministic FNV-1a + xorshift PRNG from seed
    let h = 2166136261;
    for (let i = 0; i < seed.length; i += 1) {
      h ^= seed.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    let state = (h >>> 0) || 0x9e3779b9;
    const nextBit = () => {
      state ^= state << 13;
      state ^= state >>> 17;
      state ^= state << 5;
      return ((state >>> 0) & 1) === 1;
    };

    const vb = N + 4;
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${vb} ${vb}`);
    svg.setAttribute('width', String(size));
    svg.setAttribute('height', String(size));
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'Ticket QR code');

    const bg = document.createElementNS(NS, 'rect');
    bg.setAttribute('width', String(vb));
    bg.setAttribute('height', String(vb));
    bg.setAttribute('fill', '#ffffff');
    svg.append(bg);

    const group = document.createElementNS(NS, 'g');
    group.setAttribute('fill', '#0f172a');
    for (let r = 0; r < N; r += 1) {
      for (let c = 0; c < N; c += 1) {
        const filled = grid[r][c] === null ? nextBit() : grid[r][c];
        if (filled) {
          const rect = document.createElementNS(NS, 'rect');
          rect.setAttribute('x', String(c + 2));
          rect.setAttribute('y', String(r + 2));
          rect.setAttribute('width', '1');
          rect.setAttribute('height', '1');
          group.append(rect);
        }
      }
    }
    svg.append(group);
    return svg;
  }

  function triggerDownload(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = el('a', { href: url, download: filename });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function downloadCalendarIcs(t, event) {
    if (!event?.starts_at) {
      notice('Event schedule is unavailable for calendar export.', 'error');
      return;
    }
    const toIcsDate = (ms) => new Date(ms).toISOString().replace(/[-:]/g, '').replace(/\.\d{3}Z$/, 'Z');
    const startMs = Date.parse(event.starts_at);
    const endMs = startMs + 2.5 * 3_600_000;
    const seatText = seatLabel(event, t.seat_id);
    const holder = personName(ctx.user, t.holder_id).replace(/\s*\(you\)\s*$/i, '');
    const cleanIcs = (s) => String(s || '').replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n');
    const ics = [
      'BEGIN:VCALENDAR',
      'VERSION:2.0',
      'PRODID:-//TicketGuard//Concert Pass//EN',
      'BEGIN:VEVENT',
      `UID:${t.id}@ticketguard.local`,
      `DTSTAMP:${toIcsDate(Date.now())}`,
      `DTSTART:${toIcsDate(startMs)}`,
      `DTEND:${toIcsDate(endMs)}`,
      `SUMMARY:${cleanIcs(`${event.name} — TicketGuard Pass`)}`,
      `LOCATION:${cleanIcs(`${event.venue_name}, ${event.city}`)}`,
      `DESCRIPTION:${cleanIcs(`Named Ticket Holder: ${holder}\\nSeat: ${seatText}\\nPass ID: ${t.id}\\nBring official photo ID matching the ticket holder name.`)}`,
      'END:VEVENT',
      'END:VCALENDAR',
      '',
    ].join('\r\n');
    const slug = event.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 32) || 'concert';
    triggerDownload(`ticketguard-${slug}-${t.id.slice(0, 8)}.ics`, ics, 'text/calendar;charset=utf-8');
    notice('Calendar pass (.ics) downloaded.', 'info');
  }

  function buildPrintableSheetNode(t, event) {
    const title = event ? event.name : `Event ${t.event_id.slice(0, 8)}`;
    const venueLine = event ? `${event.venue_name} · ${event.city}` : 'Venue details unavailable';
    const dateLine = event
      ? `${shortDate.format(Date.parse(event.starts_at))} · ${shortTime.format(Date.parse(event.starts_at))}`
      : '—';
    const seatText = event ? seatLabel(event, t.seat_id) : t.seat_id;
    const holder = personName(ctx.user, t.holder_id).replace(/\s*\(you\)\s*$/i, '');
    const payer = personName(ctx.user, t.payer_id).replace(/\s*\(you\)\s*$/i, '');
    const passCode = `TG-${t.id.slice(0, 8).toUpperCase()}`;

    const field = (label, value, mono = false) => el('div', {},
      el('div', { className: 'eticket-field-label', textContent: label }),
      el('div', { className: `eticket-field-val${mono ? ' mono' : ''}`, textContent: value }));

    return el('article', { className: 'eticket-sheet' },
      el('div', { className: 'eticket-banner' },
        el('div', {},
          el('div', { className: 'eticket-brand' },
            'ticket',
            el('span', { textContent: 'guard' })),
          el('div', { className: 'eticket-brand-sub', textContent: 'Official Named E-Ticket · Anti-Resale Platform' })),
        el('span', { className: 'eticket-pill', textContent: 'Non-Transferable · Issued' })),
      el('div', { className: 'eticket-body' },
        el('div', {},
          el('h2', { className: 'eticket-title', textContent: title }),
          el('p', { className: 'eticket-meta', textContent: `${dateLine} · ${venueLine}` }),
          el('div', { className: 'eticket-seat-box' },
            el('div', { className: 'eticket-seat-label', textContent: 'Assigned Seat' }),
            el('div', { className: 'eticket-seat-val', textContent: seatText })),
          el('div', { className: 'eticket-details' },
            field('Ticket Holder', holder),
            field('Paid By', payer),
            field('Issued At', formatDateTime(t.issued_at)),
            field('Status', STATUS[t.status] || t.status),
            field('Ticket ID', t.id, true),
            field('Order ID', t.order_id, true))),
        el('aside', { className: 'eticket-qr-col' },
          makeQrSvgElement(`TG|${t.id}|${t.event_id}|${t.seat_id}`, 152),
          el('div', { className: 'eticket-qr-code', textContent: passCode }),
          el('div', { className: 'eticket-qr-hint', textContent: 'Scan at venue entrance (Demo QR)' }))),
      el('div', { className: 'eticket-footer' },
        el('strong', { textContent: 'Anti-scalping entry policy (R3 / R6): ' }),
        'This ticket is strictly personal and tied to the holder named above. Present a valid official photo ID matching the ticket holder name at the gate.'));
  }

  /** CSP-compliant print / Save as PDF preview using @media print on #print-ticket-root. */
  function printTicketPdf(t, event) {
    const prev = document.getElementById('tg-print-backdrop');
    if (prev) prev.remove();
    const prevRoot = document.getElementById('print-ticket-root');
    if (prevRoot) prevRoot.remove();

    const printRoot = el('div', { id: 'print-ticket-root', className: 'print-ticket-root' },
      buildPrintableSheetNode(t, event));
    document.body.append(printRoot);

    const doPrint = () => {
      const cleanup = () => {
        document.body.classList.remove('printing-ticket');
        window.removeEventListener('afterprint', cleanup);
      };
      window.addEventListener('afterprint', cleanup);
      document.body.classList.add('printing-ticket');
      window.print();
      setTimeout(cleanup, 1500);
    };

    const printBtn = el('button', { type: 'button', className: 'primary', textContent: 'Print / Save as PDF' });
    printBtn.onclick = doPrint;
    const icsBtn = el('button', { type: 'button', textContent: 'Calendar (.ics)' });
    icsBtn.disabled = !event?.starts_at;
    icsBtn.onclick = () => downloadCalendarIcs(t, event);
    const closeBtn = el('button', { type: 'button', textContent: 'Close' });

    const modal = el('div', {
      className: 'tg-modal tg-modal--eticket',
      role: 'dialog',
      ariaModal: 'true',
      ariaLabelledby: 'tg-print-title',
    },
    el('div', { className: 'tg-modal-head' },
      el('span', { className: 'tg-modal-icon', ariaHidden: 'true', textContent: 'PDF' }),
      el('div', {},
        el('h3', { id: 'tg-print-title', textContent: 'Printable E-Ticket / PDF' }),
        el('span', { className: 'soft', textContent: 'Click Print / Save as PDF and choose "Save as PDF" in your browser print dialog.' }))),
    buildPrintableSheetNode(t, event),
    el('div', { className: 'wallet-modal-actions' }, printBtn, icsBtn, closeBtn));

    const backdrop = el('div', { id: 'tg-print-backdrop', className: 'tg-modal-backdrop' }, modal);
    const close = () => {
      document.removeEventListener('keydown', onKey);
      document.body.classList.remove('printing-ticket');
      backdrop.remove();
      printRoot.remove();
    };
    const onKey = (ev) => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        close();
      }
    };
    closeBtn.onclick = close;
    backdrop.onclick = (ev) => { if (ev.target === backdrop) close(); };
    document.addEventListener('keydown', onKey);
    document.body.append(backdrop);
    printBtn.focus();
  }

  function openWalletModal(t, event, onStateChange) {
    const prev = document.getElementById('tg-wallet-backdrop');
    if (prev) prev.remove();

    const title = event ? event.name : `Event ${t.event_id.slice(0, 8)}`;
    const venueLine = event ? `${event.venue_name}, ${event.city}` : 'Venue details unavailable';
    const dateLine = event
      ? `${shortDate.format(Date.parse(event.starts_at))} · ${shortTime.format(Date.parse(event.starts_at))}`
      : '—';
    const seatText = event ? seatLabel(event, t.seat_id) : t.seat_id;
    const holder = personName(ctx.user, t.holder_id).replace(/\s*\(you\)\s*$/i, '');
    const passCode = `TG-${t.id.slice(0, 8).toUpperCase()}`;

    const walletStatus = el('span', { className: 'badge' });
    const addWalletBtn = el('button', { type: 'button', className: 'primary' });
    const syncWalletState = () => {
      const saved = isInWallet(t.id);
      walletStatus.className = saved ? 'badge badge-ok' : 'badge badge-soft';
      walletStatus.textContent = saved ? 'In Wallet (Demo)' : 'Simulated Pass';
      addWalletBtn.textContent = saved ? 'Added to Wallet ✓ (Remove)' : 'Add to Apple / Google Wallet (Demo)';
      if (onStateChange) onStateChange(saved);
    };

    addWalletBtn.onclick = () => {
      const next = !isInWallet(t.id);
      setInWallet(t.id, next);
      syncWalletState();
      notice(
        next
          ? 'Ticket added to Mobile Wallet (simulated demo — real .pkpass signing requires Apple/Google certificates).'
          : 'Ticket removed from simulated Mobile Wallet.',
        'info',
      );
    };

    const icsBtn = el('button', { type: 'button', textContent: 'Calendar (.ics)' });
    icsBtn.disabled = !event?.starts_at;
    icsBtn.onclick = () => downloadCalendarIcs(t, event);

    const pdfBtn = el('button', { type: 'button', textContent: 'Print / PDF' });
    pdfBtn.onclick = () => printTicketPdf(t, event);

    const closeBtn = el('button', { type: 'button', textContent: 'Close' });

    const passCard = el('div', { className: 'wallet-pass-card' },
      el('div', { className: 'wallet-pass-top' },
        el('div', {},
          el('span', { className: 'wallet-brand', textContent: 'TICKETGUARD' }),
          el('span', { className: 'wallet-sub', textContent: 'MOBILE CONCERT PASS' })),
        walletStatus),
      el('div', { className: 'wallet-pass-event' },
        el('strong', { textContent: title }),
        el('span', { textContent: `${dateLine} · ${venueLine}` })),
      el('div', { className: 'wallet-pass-grid' },
        el('div', {},
          el('span', { className: 'wallet-field-label', textContent: 'Seat' }),
          el('span', { className: 'wallet-field-val', textContent: seatText })),
        el('div', {},
          el('span', { className: 'wallet-field-label', textContent: 'Holder (ID required)' }),
          el('span', { className: 'wallet-field-val', textContent: holder })),
        el('div', {},
          el('span', { className: 'wallet-field-label', textContent: 'Pass Code' }),
          el('span', { className: 'wallet-field-val mono', textContent: passCode }))),
      el('div', { className: 'wallet-qr-wrap' },
        makeQrSvgElement(`TG|${t.id}|${t.event_id}|${t.seat_id}`, 136),
        el('span', { className: 'wallet-qr-caption', textContent: `${passCode} · Non-transferable` })));

    const modal = el('div', {
      className: 'tg-modal tg-modal--wide',
      role: 'dialog',
      ariaModal: 'true',
      ariaLabelledby: 'tg-wallet-title',
    },
    el('div', { className: 'tg-modal-head' },
      el('span', { className: 'tg-modal-icon', ariaHidden: 'true', textContent: 'W' }),
      el('div', {},
        el('h3', { id: 'tg-wallet-title', textContent: 'Digital Wallet Pass' }),
        el('span', { className: 'soft', textContent: 'Simulated Apple / Google Wallet preview' }))),
    passCard,
    el('div', { className: 'wallet-modal-actions' }, addWalletBtn, icsBtn, pdfBtn, closeBtn));

    const backdrop = el('div', { id: 'tg-wallet-backdrop', className: 'tg-modal-backdrop' }, modal);
    const close = () => {
      document.removeEventListener('keydown', onKey);
      backdrop.remove();
    };
    const onKey = (ev) => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        close();
      }
    };
    closeBtn.onclick = close;
    backdrop.onclick = (ev) => { if (ev.target === backdrop) close(); };
    document.addEventListener('keydown', onKey);
    syncWalletState();
    document.body.append(backdrop);
    addWalletBtn.focus();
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
        // Record in browser demo queue so Manager Console -> Refund Approvals reflects live cancellations too.
        try {
          const key = 'ticketguard-refund-queue';
          const list = JSON.parse(localStorage.getItem(key) || '[]');
          const entry = {
            id: `rf-${data.id.slice(0, 8)}`,
            ticketId: data.id,
            eventTitle: event ? `${event.name} · ${event.city}` : `Event ${data.event_id.slice(0, 8)}`,
            seat: event ? seatLabel(event, data.seat_id) : data.seat_id,
            holder: personName(ctx.user, data.holder_id).replace(/\s*\(you\)\s*$/i, ''),
            payer: personName(ctx.user, data.payer_id).replace(/\s*\(you\)\s*$/i, ''),
            reason: 'HOLDER_CANCELLED (R12 · Live cancellation)',
            amountMinor: data.refund?.amount_minor || 0,
            currency: data.refund?.currency || 'MXN',
            requestedAt: data.cancelled_at || new Date().toISOString(),
            status: 'PENDING',
          };
          localStorage.setItem(key, JSON.stringify([entry, ...list.filter((x) => x.ticketId !== data.id)]));
        } catch { /* ignore storage errors */ }
        button.closest('.ticket').replaceWith(card(data));
        notice('Ticket cancelled. Your refund is being processed.', 'ok');
      } catch (e) {
        if (!(e instanceof ApiError)) throw e;
        button.disabled = false; // repeating it is safe: a cancelled ticket answers the same
        notice(explain(e), 'error');
      }
    };
    return button;
  }

  function ticketActions(t, event) {
    const buttons = [];
    if (t.status === 'ISSUED') {
      const pdfBtn = el('button', { type: 'button', className: 'small', textContent: 'Print / PDF' });
      pdfBtn.onclick = () => printTicketPdf(t, event);
      const walletBtn = el('button', {
        type: 'button',
        className: `small${isInWallet(t.id) ? ' btn-wallet-saved' : ''}`,
        textContent: isInWallet(t.id) ? 'In Wallet ✓' : 'Add to Wallet',
      });
      walletBtn.onclick = () => openWalletModal(t, event, (saved) => {
        walletBtn.textContent = saved ? 'In Wallet ✓' : 'Add to Wallet';
        walletBtn.classList.toggle('btn-wallet-saved', saved);
      });
      buttons.push(pdfBtn, walletBtn);
    }
    if (cancellable(t, event)) buttons.push(cancelButton(t, event));
    return buttons.length ? el('div', { className: 'ticket-actions' }, ...buttons) : '';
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
          ticketActions(t, event)),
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
