import {
  $, ApiError, el, explain, formatDateTime, go, login, notice, publicGet, renderHeader, resetSession, showFlash,
  sleep, statusBadge,
} from './core.js';

const DEMO_PASSWORD = 'TicketGuard2026';

renderHeader();
showFlash();

function copyCommand(cmd, btn) {
  navigator.clipboard?.writeText(cmd).then(() => {
    const prev = btn.textContent;
    btn.textContent = 'Copied ✓';
    setTimeout(() => { btn.textContent = prev; }, 1400);
  }).catch(() => {
    notice(`Command: ${cmd}`, 'info');
  });
}

function commandBox(label, cmd) {
  const copyBtn = el('button', { type: 'button', className: 'small', textContent: 'Copy' });
  copyBtn.onclick = () => copyCommand(cmd, copyBtn);
  return el('div', { className: 'scenario-cmd-box' },
    el('div', { className: 'scenario-cmd-head' },
      el('span', { className: 'soft', textContent: label }),
      copyBtn),
    el('pre', { className: 'scenario-cmd-pre' }, el('code', { textContent: cmd })));
}

function openPreviewModal({ icon, title, subtitle, content, wide = true }) {
  const prev = document.getElementById('tg-scenario-backdrop');
  if (prev) prev.remove();

  const closeBtn = el('button', { type: 'button', className: 'primary', textContent: 'Close' });
  const modal = el('div', {
    className: `tg-modal${wide ? ' tg-modal--wide' : ''}`,
    role: 'dialog',
    ariaModal: 'true',
    ariaLabelledby: 'tg-scenario-title',
  },
  el('div', { className: 'tg-modal-head' },
    el('span', { className: 'tg-modal-icon', ariaHidden: 'true', textContent: icon }),
    el('div', {},
      el('h3', { id: 'tg-scenario-title', textContent: title }),
      el('span', { className: 'soft', textContent: subtitle }))),
  content,
  el('div', { className: 'tg-modal-actions' }, closeBtn));

  const backdrop = el('div', { id: 'tg-scenario-backdrop', className: 'tg-modal-backdrop' }, modal);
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
  document.body.append(backdrop);
  closeBtn.focus();
}

// --- Interactive Fault & Edge-Case Previews -------------------------------------

function openContentionPreview() {
  const resultBox = el('div', { className: 'scenario-sim-log' },
    el('p', { className: 'soft', textContent: 'Press a button below to simulate atomic seat contention or the 3-attempt turn limit.' }));
  const raceBtn = el('button', { type: 'button', className: 'small primary', textContent: 'Simulate 200-buyer race (E1)' });
  const attemptsBtn = el('button', { type: 'button', className: 'small', textContent: 'Simulate 3 failed attempts (R10)' });

  raceBtn.onclick = async () => {
    raceBtn.disabled = true;
    resultBox.replaceChildren(el('p', { textContent: '200 concurrent POST /v1/holds on Section A01, Row C, Seats 10–11…' }));
    await sleep(350);
    resultBox.replaceChildren(
      el('div', { className: 'scenario-kv' },
        el('span', { className: 'badge badge-ok', textContent: '1 × HTTP 201 Created' }),
        el('span', { textContent: 'Ana acquires atomic lock via UPDATE seats SET status = HELD WHERE status = FREE.' })),
      el('div', { className: 'scenario-kv' },
        el('span', { className: 'badge badge-warn', textContent: '199 × HTTP 409 seats_unavailable' }),
        el('span', { textContent: 'All other buyers receive 0 partial seats (all-or-nothing) and see updated map.' })),
      el('div', { className: 'scenario-kv' },
        el('span', { className: 'badge badge-accent', textContent: 'Invariant M5 / I1' }),
        el('span', { textContent: '0 oversold seats · 0 rows returned by tests/invariants/holds.sql.' })));
    raceBtn.disabled = false;
  };

  let left = 3;
  attemptsBtn.onclick = () => {
    left = left > 0 ? left - 1 : 2;
    const status = left > 0
      ? `Attempt failed (declined / cancelled / expired). Attempts remaining on this pass: ${left} of 3.`
      : '3 of 3 attempts exhausted! Reservation publishes hold.closed (attempts=3) → queue-service ends the pass (ATTEMPTS_EXHAUSTED) and returns the buyer to the back of the virtual queue.';
    resultBox.replaceChildren(
      el('div', { className: 'scenario-kv' },
        el('span', { className: `badge ${left > 0 ? 'badge-warn' : 'badge-bad'}`, textContent: left > 0 ? `Attempts left: ${left}/3` : 'Turn ended (0/3)' }),
        el('span', { textContent: status })));
  };

  const content = el('div', { className: 'stack' },
    el('p', { className: 'tg-modal-body', textContent: 'TicketGuard relies on PostgreSQL conditional UPDATE rather than distributed locks (ADR-01). Each admission pass allows at most 3 hold/payment attempts (R10).' }),
    el('div', { className: 'actions' }, raceBtn, attemptsBtn),
    resultBox,
    commandBox('Run real E1 concurrency test:', 'bash tests/load/run.sh e1'));

  openPreviewModal({
    icon: 'E1',
    title: 'Last-Seat Contention & 3-Attempt Limit',
    subtitle: 'ADR-01 · R10 · Atomic PostgreSQL allocation',
    content,
  });
}

function openUncertainPreview() {
  const steps = [
    ['Step 1 · Hold locked', 'badge-accent', 'POST /v1/holds/{id}/checkout sent with Idempotency-Key. Hold moves ACTIVE → PAYING (+120 s grace window).'],
    ['Step 2 · PSP timeout (8 s)', 'badge-warn', 'psp-sim delays 8,000 ms (> 1.2 s timeout). Buyer sees HTTP 202 PAYMENT_UNCERTAIN: "We are confirming your payment" — never a false success.'],
    ['Step 3 · Idempotent reconciliation', 'badge-accent', 'payment-service resolver / reservation reconciler queries with the same Idempotency-Key. Single charge guaranteed (zero duplicate charges).'],
    ['Step 4 · Final settlement', 'badge-ok', 'Order resolves to PAID (tickets issued) or EXPIRED_UNPAID (if PSP later settles, automatic 100% refund is triggered).'],
  ];

  const list = el('div', { className: 'scenario-sim-log' });
  const runBtn = el('button', { type: 'button', className: 'small primary', textContent: 'Play reconciliation timeline' });

  const renderUpTo = (count) => {
    list.replaceChildren(...steps.slice(0, count).map(([label, cls, text]) => el('div', { className: 'scenario-kv' },
      el('span', { className: `badge ${cls}`, textContent: label }),
      el('span', { textContent: text }))));
  };
  renderUpTo(steps.length);

  runBtn.onclick = async () => {
    runBtn.disabled = true;
    for (let i = 1; i <= steps.length; i += 1) {
      renderUpTo(i);
      if (i < steps.length) await sleep(650);
    }
    runBtn.disabled = false;
  };

  const content = el('div', { className: 'stack' },
    el('p', { className: 'tg-modal-body', textContent: 'When the payment provider does not answer within the client budget, TicketGuard never guesses the outcome (ADR-07, M12 ≤ 120 s).' }),
    el('div', { className: 'actions' }, runBtn),
    list,
    commandBox('Inject 8 s PSP delay live (then pay in Checkout):', 'bash scripts/run.sh psp --delay-ms 8000'),
    commandBox('Restore normal PSP behavior:', 'bash scripts/run.sh psp --reset'));

  openPreviewModal({
    icon: 'S2',
    title: 'Uncertain Payment & Reconciliation',
    subtitle: 'ADR-07 · S2 · HTTP 202 PAYMENT_UNCERTAIN',
    content,
  });
}

function openOutagePreview() {
  const statusBox = el('div', { className: 'scenario-sim-log' });
  const downBtn = el('button', { type: 'button', className: 'small btn-danger', textContent: 'Simulate event stack stopped' });
  const upBtn = el('button', { type: 'button', className: 'small primary', textContent: 'Simulate event stack recovered' });

  const showState = (isDown) => {
    statusBox.replaceChildren(
      el('div', { className: 'scenario-kv' },
        el('span', { className: 'badge badge-ok', textContent: 'Catalog · 200 OK' }),
        el('span', { textContent: 'GET /v1/events & /availability keep answering from catalog-service + redis-cache (100% uptime in E3c, M10). Stale flag flips after 30 s.' })),
      el('div', { className: 'scenario-kv' },
        el('span', { className: `badge ${isDown ? 'badge-bad' : 'badge-ok'}`, textContent: isDown ? 'Purchase · 503 Retry-After: 10' : 'Purchase · 200 OK (Recovered)' }),
        el('span', {
          textContent: isDown
            ? 'POST /v1/holds & /checkout fail fast in <1 s with RFC 9457 503 service_unavailable and automatic retry countdown.'
            : 'reservation-service ready in ~8 s (M9 ≤ 30 s). Retrying with the same Idempotency-Key completes cleanly with zero data loss.',
        })));
  };
  showState(true);
  downBtn.onclick = () => showState(true);
  upBtn.onclick = () => showState(false);

  const content = el('div', { className: 'stack' },
    el('p', { className: 'tg-modal-body', textContent: 'Browsing and purchasing are decoupled via RabbitMQ and Redis cache (ADR-04, ADR-06): stopping the event stack never takes down the storefront.' }),
    el('div', { className: 'actions' }, downBtn, upBtn),
    statusBox,
    commandBox('Stop reservation-service live:', 'docker compose --env-file .env -f deploy/event/compose.yaml stop reservation-service'),
    commandBox('Restart reservation-service live:', 'docker compose --env-file .env -f deploy/event/compose.yaml start reservation-service'));

  openPreviewModal({
    icon: 'S4',
    title: 'Event Stack Outage & Graceful Degradation',
    subtitle: 'S4 · E3c · M9 / M10',
    content,
  });
}

function openSecurityPreview() {
  const checks = [
    ['Forged / unsigned / expired JWTs', '401 unauthorized', 'Every service verifies RS256 signatures locally via cached JWKS (M11).'],
    ['Cross-user hold, order, or ticket access', '404 not_found', 'Reading or cancelling another buyer\'s resource never leaks existence (404, not 403).'],
    ['User calling /v1/manager/* routes', '403 forbidden', 'Regular user tokens cannot create, edit, cancel, or read sales of events.'],
    ['Artist / Manager buying or using friends', '403 forbidden', 'Rule R17 enforced in queue, reservation, and profile services.'],
    ['Manager accessing another owner\'s event', '404 not_found', 'Strict owner_id isolation between managers and artists.'],
    ['External call to /internal/* or /psp/*', '404 not_found', 'Not published on Traefik edge or api-gateway (service tokens stay internal).'],
  ];

  const list = el('div', { className: 'scenario-sim-log' },
    ...checks.map(([name, code, detail]) => el('div', { className: 'scenario-kv' },
      el('span', { className: 'badge badge-ok', textContent: code }),
      el('div', {},
        el('strong', { textContent: name }),
        el('div', { className: 'soft', textContent: detail })))));

  const content = el('div', { className: 'stack' },
    el('p', { className: 'tg-modal-body', textContent: 'Experiment E4 executes 41 automated unauthorised-access checks against the live gateways and services.' }),
    list,
    commandBox('Run all 41 security checks live:', 'bash scripts/verify_access.sh'));

  openPreviewModal({
    icon: 'E4',
    title: 'Security & Unauthorised Access (41 Checks)',
    subtitle: 'Experiment E4 · M11 · RS256 JWKS + Role/Owner isolation',
    content,
  });
}

const PREVIEWS = {
  contention: openContentionPreview,
  uncertain: openUncertainPreview,
  outage: openOutagePreview,
  security: openSecurityPreview,
};

for (const btn of document.querySelectorAll('[data-preview]')) {
  btn.addEventListener('click', () => PREVIEWS[btn.dataset.preview]?.());
}

// --- Live 1-Click Account Launchers ---------------------------------------------

async function loginAndGo(email, dest, flashText) {
  notice(`Signing in as ${email}…`, 'info');
  resetSession({}, { keepAuth: false });
  await login(email, DEMO_PASSWORD);
  go(dest, flashText ? { text: flashText, kind: 'info' } : null);
}

async function launchUnverifiedQueue() {
  notice('Signing in as unverified@ticketguard.test and opening an active sale…', 'info');
  resetSession({}, { keepAuth: false });
  await login('unverified@ticketguard.test', DEMO_PASSWORD);
  const { items } = await publicGet('/v1/events?limit=24');
  const open = items.find((e) => e.status === 'ON_SALE' && Date.parse(e.starts_at) > Date.now());
  if (!open) {
    go('/', { text: 'Signed in as unverified@ticketguard.test. Open any concert and try joining the queue to see R2 (403).', kind: 'info' });
    return;
  }
  resetSession({ eventId: open.id }, { keepAuth: true });
  go('/queue.html');
}

const LIVE_ACTIONS = {
  'unverified-queue': launchUnverifiedQueue,
  'unverified-profile': () => loginAndGo('unverified@ticketguard.test', '/profile.html', 'Signed in as unverified@ticketguard.test (R2 unverified demo flag).'),
  'checo-friends': () => loginAndGo('checo.perez@ticketguard.test', '/friends.html', 'Signed in as Sergio Checo Pérez (46/50 friends — mix of ≥24 h and 4 h friendships).'),
  'checo-catalog': () => loginAndGo('checo.perez@ticketguard.test', '/', 'Signed in as Sergio Checo Pérez. Join any concert to see <24 h friends blocked on the seat map (R4).'),
  'ana-profile': () => loginAndGo('ana@ticketguard.test', '/profile.html', 'Signed in as Ana. Try "Verify with ID (Demo)" to walk through identity verification.'),
  'ana-tickets': () => loginAndGo('ana@ticketguard.test', '/tickets.html', 'Signed in as Ana. Open Print / PDF or Add to Wallet on any issued ticket.'),
  'queen-console': () => loginAndGo('queen@ticketguard.test', '/manager.html', 'Signed in as Queen (artist role — Offer Concerts portal).'),
  'manager-console': () => loginAndGo('manager@ticketguard.test', '/manager.html', 'Signed in as Manager (manager role — Admin Console).'),
};

for (const btn of document.querySelectorAll('[data-live]')) {
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      await LIVE_ACTIONS[btn.dataset.live]?.();
    } catch (e) {
      btn.disabled = false;
      notice(e instanceof ApiError ? explain(e) : String(e), 'error');
    }
  });
}

// --- Live Concerts Snapshot (Real API) ------------------------------------------

async function loadLiveSnapshot() {
  const box = $('live-events');
  const btn = $('refresh-live');
  btn.disabled = true;
  box.replaceChildren(el('p', { className: 'soft', textContent: 'Loading live concerts from catalog-service…' }));
  try {
    const { items } = await publicGet('/v1/events?limit=24');
    if (!items.length) {
      box.replaceChildren(el('p', { className: 'soft', textContent: 'No published events found in catalog-service.' }));
      return;
    }
    const avails = await Promise.all(items.map((ev) => publicGet(`/v1/events/${ev.id}/availability`).catch(() => null)));
    const cards = items.map((ev, idx) => {
      const av = avails[idx];
      let availTotal = null;
      let capTotal = null;
      if (av?.zones?.length) {
        availTotal = av.zones.reduce((s, z) => s + (z.available ?? 0), 0);
        capTotal = av.zones.reduce((s, z) => s + (z.available ?? 0) + (z.held ?? 0) + (z.sold ?? 0), 0);
      }
      const isSoldOut = availTotal === 0 && capTotal > 0;
      const pct = capTotal ? Math.round(((capTotal - availTotal) / capTotal) * 100) : null;
      const saleOpened = Date.parse(ev.sale_opens_at) <= Date.now();
      const occText = capTotal
        ? (isSoldOut
          ? `0 / ${capTotal.toLocaleString('en-US')} free (100% sold out)`
          : `${availTotal.toLocaleString('en-US')} / ${capTotal.toLocaleString('en-US')} free (${pct}% taken)`)
        : 'Availability loading…';

      const soldOutLink = el('a', {
        className: 'button small',
        href: `/sold-out.html?demo=1&event=${encodeURIComponent(`${ev.title} — ${ev.venue.name}`)}`,
        textContent: 'Sold-out view',
      });

      return el('article', { className: 'card live-event-item' },
        el('div', { className: 'live-event-top' },
          el('strong', { textContent: ev.title }),
          isSoldOut
            ? el('span', { className: 'badge badge-bad', textContent: 'SOLD OUT' })
            : statusBadge(ev.status)),
        el('div', { className: 'soft live-event-meta', textContent: `${ev.venue.name}, ${ev.venue.city} · ${formatDateTime(ev.starts_at)}` }),
        el('div', { className: 'live-event-occ' },
          el('span', { textContent: occText }),
          el('span', { className: 'soft', textContent: saleOpened ? 'Sale open' : `Opens ${formatDateTime(ev.sale_opens_at)}` })),
        el('div', { className: 'actions' },
          el('a', { className: 'button small primary', href: `/#/event/${ev.id}`, textContent: 'Open concert' }),
          soldOutLink));
    });
    box.replaceChildren(...cards);
  } catch (e) {
    box.replaceChildren(el('p', { className: 'soft', textContent: e instanceof ApiError ? explain(e) : 'Could not reach catalog-service.' }));
  } finally {
    btn.disabled = false;
  }
}

$('refresh-live').addEventListener('click', loadLiveSnapshot);
loadLiveSnapshot();
