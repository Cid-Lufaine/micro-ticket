import {
  $, ApiError, callWithEvent, confirmDialog, el, explain, formatDateTime, infoTip, money, notice, publicGet, retryNotice,
  show, start, statusBadge,
} from './core.js';

const ctx = await start({ needEvent: false });

if (!['artist', 'manager'].includes(ctx.user.role)) {
  notice('Artist or manager role required to access this console.', 'error');
  throw new Error('manager_role_required');
}

const isArtist = ctx.user.role === 'artist';
const isManager = ctx.user.role === 'manager';

if (isArtist) {
  document.title = 'Offer Concerts — TicketGuard';
  $('console-heading').textContent = 'Artist Studio — Offer Concerts';
  $('console-subtitle').textContent = 'Publish and manage your own concerts, zone pricing, sale status, and sales totals.';
  $('kpi-third-label').textContent = 'Account scope';
  $('kpi-third-val').textContent = 'Artist';
  $('kpi-third-badge').textContent = 'Own concerts only';
} else {
  show('tab-refunds', true);
}

show('console', true);

let venuesById = new Map();
let eventsCursor = null;
let loadedEvents = [];
let activeTab = 'events';

// --- Tab Navigation -------------------------------------------------------------

function switchTab(tab) {
  if (tab === 'refunds' && !isManager) return;
  activeTab = tab;
  show('panel-events', tab === 'events');
  show('panel-create', tab === 'create');
  show('panel-refunds', tab === 'refunds' && isManager);
  show('events-filter-wrap', tab === 'events');
  for (const btn of document.querySelectorAll('[data-tab]')) {
    btn.setAttribute('aria-pressed', String(btn.dataset.tab === tab));
  }
}

for (const btn of document.querySelectorAll('[data-tab]')) {
  btn.addEventListener('click', () => switchTab(btn.dataset.tab));
}
$('btn-new-event').addEventListener('click', () => switchTab('create'));
$('btn-back-events').addEventListener('click', () => switchTab('events'));

// --- Manager-Only Refund Approvals (Demo Queue, localStorage-backed) ------------

const REFUND_QUEUE_KEY = 'ticketguard-refund-queue';

function defaultDemoRefunds() {
  const now = Date.now();
  return [
    {
      id: 'rf-demo-101',
      ticketId: '8a4f2c11-90de-4c2a-9120-a11c33d09101',
      eventTitle: 'Rock Night · Monterrey',
      seat: 'Section A01, row B, seat 14',
      holder: 'Ana',
      payer: 'Ana',
      reason: 'HOLDER_CANCELLED (R12 · >48 h before show)',
      amountMinor: 185000,
      currency: 'MXN',
      requestedAt: new Date(now - 18 * 60_000).toISOString(),
      status: 'PENDING',
    },
    {
      id: 'rf-demo-102',
      ticketId: '4e91b802-32f1-4ab7-8e40-b22d44e18202',
      eventTitle: 'World Tour · Mexico City',
      seat: 'Section B04, row E, seat 8',
      holder: 'Bruno',
      payer: 'Ana',
      reason: 'HOLDER_CANCELLED (R12 · Partial order refund)',
      amountMinor: 240000,
      currency: 'MXN',
      requestedAt: new Date(now - 47 * 60_000).toISOString(),
      status: 'PENDING',
    },
    {
      id: 'rf-demo-103',
      ticketId: '7c30d915-77a2-4d11-b031-c33e55f27303',
      eventTitle: 'Indie Festival · Mexico City',
      seat: 'Section C02, row H, seat 21',
      holder: 'Carla',
      payer: 'Diego',
      reason: 'DUPLICATE_CHARGE_CHECK (S2 · Late PSP settle)',
      amountMinor: 120000,
      currency: 'MXN',
      requestedAt: new Date(now - 2 * 3_600_000).toISOString(),
      status: 'APPROVED',
      decidedAt: new Date(now - 95 * 60_000).toISOString(),
    },
  ];
}

function loadRefundQueue() {
  try {
    const raw = localStorage.getItem(REFUND_QUEUE_KEY);
    if (!raw) {
      const seed = defaultDemoRefunds();
      localStorage.setItem(REFUND_QUEUE_KEY, JSON.stringify(seed));
      return seed;
    }
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : defaultDemoRefunds();
  } catch {
    return defaultDemoRefunds();
  }
}

function saveRefundQueue(items) {
  try { localStorage.setItem(REFUND_QUEUE_KEY, JSON.stringify(items)); } catch { /* ignore */ }
}

const REFUND_BADGE = {
  PENDING: ['badge-warn', 'Pending approval'],
  APPROVED: ['badge-ok', 'Approved · Refunded'],
  HELD: ['badge-bad', 'Held for review'],
};

function renderRefunds() {
  if (!isManager) return;
  const all = loadRefundQueue();
  const pendingCount = all.filter((r) => r.status === 'PENDING').length;

  $('kpi-third-val').textContent = String(pendingCount);
  $('kpi-third-badge').className = `badge ${pendingCount > 0 ? 'badge-warn' : 'badge-ok'}`;
  $('kpi-third-badge').textContent = pendingCount > 0 ? 'Needs review' : 'All settled';
  $('tab-refunds').textContent = pendingCount > 0 ? `Refund approvals (${pendingCount})` : 'Refund approvals';

  const filter = $('refund-filter').value;
  const visible = filter === 'all' ? all : all.filter((r) => r.status === filter);
  const list = $('refunds-list');
  list.replaceChildren();
  show('refunds-empty', visible.length === 0);

  for (const r of visible) {
    const [badgeCls, badgeLabel] = REFUND_BADGE[r.status] || ['badge-soft', r.status];
    const actions = el('div', { className: 'row-actions' },
      el('span', { className: `badge ${badgeCls}`, textContent: badgeLabel }));

    if (r.status !== 'APPROVED') {
      const approveBtn = el('button', { type: 'button', className: 'primary small', textContent: 'Approve refund' });
      approveBtn.onclick = async () => {
        const ok = await confirmDialog({
          title: `Approve 100% refund (${money({ amount_minor: r.amountMinor, currency: r.currency })})?`,
          message: `Disburse refund to payer ${r.payer} for "${r.eventTitle}" (${r.seat}).`,
          confirmText: 'Approve refund',
          cancelText: 'Cancel',
        });
        if (!ok) return;
        const next = loadRefundQueue().map((item) => (
          item.id === r.id ? { ...item, status: 'APPROVED', decidedAt: new Date().toISOString() } : item
        ));
        saveRefundQueue(next);
        renderRefunds();
        notice(`Refund approved for ${r.holder} (${money({ amount_minor: r.amountMinor, currency: r.currency })}).`, 'info');
      };
      actions.append(approveBtn);
    }

    if (r.status === 'PENDING') {
      const holdBtn = el('button', { type: 'button', className: 'small btn-danger', textContent: 'Hold' });
      holdBtn.onclick = async () => {
        const ok = await confirmDialog({
          title: 'Hold refund for manual review?',
          message: `Pause disbursement for ${r.holder} (${r.eventTitle}) until verified by finance.`,
          confirmText: 'Hold refund',
          cancelText: 'Keep pending',
          danger: true,
        });
        if (!ok) return;
        const next = loadRefundQueue().map((item) => (
          item.id === r.id ? { ...item, status: 'HELD', decidedAt: new Date().toISOString() } : item
        ));
        saveRefundQueue(next);
        renderRefunds();
        notice(`Refund for ${r.holder} placed on hold for review.`, 'info');
      };
      actions.append(holdBtn);
    }

    const metaBits = [
      r.seat,
      `Holder: ${r.holder} · Payer: ${r.payer}`,
      r.reason,
      `Requested ${formatDateTime(r.requestedAt)}`,
    ];
    if (r.decidedAt) metaBits.push(`Updated ${formatDateTime(r.decidedAt)}`);

    list.append(el('div', { className: 'item-row refund-row' },
      el('div', { className: 'item-meta' },
        el('div', { className: 'refund-title-line' },
          el('span', { className: 'item-title', textContent: r.eventTitle }),
          el('span', { className: 'refund-amount', textContent: money({ amount_minor: r.amountMinor, currency: r.currency }) })),
        el('span', { className: 'item-sub', textContent: metaBits.join(' · ') })),
      actions));
  }
}

if (isManager) {
  $('refund-filter').addEventListener('change', renderRefunds);
  $('refund-reset').addEventListener('click', () => {
    saveRefundQueue(defaultDemoRefunds());
    renderRefunds();
    notice('Demo refund approval queue reset.', 'info');
  });
  $('kpi-third-card').classList.add('kpi-clickable');
  $('kpi-third-card').addEventListener('click', () => switchTab('refunds'));
}

// --- Create Event Helpers -------------------------------------------------------

function venueDateUtcMinus6(isoString) {
  // Catalog enforces event_date == starts_at in venue local time (UTC-6, no DST; M13).
  return new Date(Date.parse(isoString) - 6 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function toLocalInputValue(date) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
    + `T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function setDefaultDates() {
  const now = new Date();
  const sale = new Date(now.getTime() + 60 * 60 * 1000);
  sale.setSeconds(0, 0);
  const starts = new Date(now.getTime() + 30 * 24 * 60 * 60 * 1000);
  starts.setHours(20, 0, 0, 0);
  $('sale-opens-at').value = toLocalInputValue(sale);
  $('starts-at').value = toLocalInputValue(starts);
  $('queue-opens-at').value = '';
}

function toIso(localVal) {
  return localVal ? new Date(localVal).toISOString() : null;
}

function renderCreateZonePrices(venue) {
  const box = $('create-prices');
  box.replaceChildren();
  if (!venue) {
    $('venue-summary').textContent = 'Select a venue to configure prices per zone.';
    return;
  }
  $('venue-summary').textContent =
    `${venue.name} · Class ${venue.venue_class} (${venue.shape}) · ${venue.capacity.toLocaleString('en-US')} seats · ${venue.zones.length} zones`;
  for (const z of venue.zones) {
    const input = el('input', {
      type: 'number', min: '0', step: '0.01', required: true,
      value: (z.default_price_minor / 100).toFixed(2),
    });
    input.dataset.zoneId = z.zone_id;
    box.append(el('div', {},
      el('label', { textContent: `${z.name} (${z.seat_count} seats)` }),
      input));
  }
}

async function loadCities() {
  const { items } = await publicGet('/v1/cities');
  const select = $('city');
  select.replaceChildren(el('option', { value: '', textContent: 'Select city...' }));
  for (const c of items) {
    select.append(el('option', { value: c.id, textContent: `${c.name} (${c.id})` }));
  }
}

async function loadVenuesForCity(cityId) {
  const select = $('venue');
  venuesById = new Map();
  renderCreateZonePrices(null);
  if (!cityId) {
    select.disabled = true;
    select.replaceChildren(el('option', { value: '', textContent: 'Select a city first' }));
    return;
  }
  select.disabled = true;
  select.replaceChildren(el('option', { value: '', textContent: 'Loading venues...' }));
  const { items } = await publicGet(`/v1/venues?city=${encodeURIComponent(cityId)}`);
  select.replaceChildren(el('option', { value: '', textContent: 'Select venue...' }));
  for (const v of items) {
    venuesById.set(v.id, v);
    select.append(el('option', {
      value: v.id,
      textContent: `${v.name} — Class ${v.venue_class} (${v.capacity} seats)`,
    }));
  }
  select.disabled = false;
  if (items.length > 0) {
    select.value = items[0].id;
    renderCreateZonePrices(items[0]);
  }
}

async function runAction(btn, method, path, body, successText) {
  btn.disabled = true;
  notice('');
  try {
    await ctx.api(method, path, body ? { body } : {});
    notice(successText, 'info');
    await loadEvents();
  } catch (e) {
    notice(explain(e), 'error');
    btn.disabled = false;
  }
}

// --- Clean Event Cards ----------------------------------------------------------

function buildPricesEditor(ev) {
  const panel = el('div', { className: 'subbox', hidden: true });
  panel.append(el('div', { className: 'title-with-tip' },
    el('h4', { textContent: 'Update zone prices' }),
    infoTip('UC18 · R14', 'Zone prices can only be updated while the event is in DRAFT or PAUSED status.')));
  const grid = el('div', { className: 'price-grid price-grid--scroll' });
  const inputs = [];
  for (const z of ev.zones) {
    const currentMajor = z.price ? (z.price.amount_minor / 100).toFixed(2) : '0.00';
    const inp = el('input', { type: 'number', min: '0', step: '0.01', required: true, value: currentMajor });
    inp.dataset.zoneId = z.zone_id;
    inputs.push(inp);
    grid.append(el('div', {},
      el('label', { textContent: z.name }),
      inp));
  }
  const form = el('form', { className: 'stack' }, grid);
  const saveBtn = el('button', { type: 'submit', className: 'primary small', textContent: 'Save prices' });
  const cancelBtn = el('button', { type: 'button', className: 'small', textContent: 'Close' });
  cancelBtn.onclick = () => { panel.hidden = true; };
  form.append(el('div', { className: 'actions' }, saveBtn, cancelBtn));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const prices = inputs.map((inp) => ({
      zone_id: inp.dataset.zoneId,
      amount_minor: Math.round(Number(inp.value) * 100),
      currency: 'MXN',
    }));
    await runAction(saveBtn, 'PATCH', `/v1/manager/events/${ev.id}/prices`, { prices }, 'Prices updated.');
  });
  panel.append(form);
  return panel;
}

function renderSalesTable(panel, ev, sales, { fallback = false } = {}) {
  panel.replaceChildren();
  panel.append(el('h4', {
    textContent: fallback
      ? 'Availability per zone (catalog read view)'
      : `Sales totals per zone (as of ${formatDateTime(sales.as_of)})`,
  }));
  const tbody = el('tbody');
  for (const z of sales.zones) {
    const free = fallback ? z.available : z.free;
    const tr = el('tr', {},
      el('td', { textContent: ev.zones.find((x) => x.zone_id === z.zone_id)?.name ?? z.zone_id }),
      el('td', { className: 'num', textContent: String(free) }),
      el('td', { className: 'num', textContent: String(z.held) }),
      el('td', { className: 'num', textContent: String(z.sold) }));
    if (!fallback) tr.append(el('td', { className: 'num', textContent: money(z.revenue) }));
    tbody.append(tr);
  }
  const headRow = el('tr', {},
    el('th', { textContent: 'Zone' }),
    el('th', { className: 'num', textContent: 'Free' }),
    el('th', { className: 'num', textContent: 'Held' }),
    el('th', { className: 'num', textContent: 'Sold' }));
  if (!fallback) headRow.append(el('th', { className: 'num', textContent: 'Revenue' }));

  const table = el('table', {}, el('thead', {}, headRow), tbody);
  if (!fallback && sales.totals) {
    const t = sales.totals;
    table.append(el('tfoot', {}, el('tr', {},
      el('th', { textContent: 'Total' }),
      el('th', { className: 'num', textContent: String(t.free) }),
      el('th', { className: 'num', textContent: String(t.held) }),
      el('th', { className: 'num', textContent: String(t.sold) }),
      el('th', { className: 'num', textContent: money(t.revenue) }))));
  }
  panel.append(table);
}

async function toggleSales(ev, panel, btn) {
  if (!panel.hidden) {
    panel.hidden = true;
    return;
  }
  btn.disabled = true;
  notice('');
  try {
    const { data } = await callWithEvent(ev.id, 'GET', `/v1/manager/events/${ev.id}/sales`);
    renderSalesTable(panel, ev, data);
    panel.hidden = false;
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      try {
        const avail = await publicGet(`/v1/events/${ev.id}/availability`);
        renderSalesTable(panel, ev, avail, { fallback: true });
        panel.hidden = false;
      } catch (inner) {
        notice(explain(inner), 'error');
      }
    } else {
      notice(explain(e), 'error');
    }
  } finally {
    btn.disabled = false;
  }
}

function summarizeZonePricing(zones) {
  const priced = zones.filter((z) => z.price).map((z) => z.price.amount_minor);
  const totalSeats = zones.reduce((sum, z) => sum + (z.seat_count || 0), 0);
  if (!priced.length) return `${zones.length} zones · ${totalSeats.toLocaleString('en-US')} seats · No prices set`;
  const min = Math.min(...priced);
  const max = Math.max(...priced);
  const cur = zones.find((z) => z.price)?.price.currency || 'MXN';
  const range = min === max ? money({ amount_minor: min, currency: cur })
    : `${money({ amount_minor: min, currency: cur })} – ${money({ amount_minor: max, currency: cur })}`;
  return `${zones.length} zones · ${totalSeats.toLocaleString('en-US')} seats · ${range}`;
}

function renderEventCard(ev) {
  const card = el('article', { className: 'event-row-card' });
  const head = el('div', { className: 'event-head' },
    el('div', {},
      el('h3', { textContent: ev.title }),
      el('div', { className: 'meta-line' },
        el('span', { textContent: `${ev.venue.name}, ${ev.venue.city} (Class ${ev.venue.venue_class})` }),
        el('span', { textContent: ev.genre.toUpperCase() }))),
    statusBadge(ev.status));

  const dates = el('div', { className: 'meta-line' },
    el('span', { textContent: `Starts: ${formatDateTime(ev.starts_at)}` }),
    el('span', { textContent: `Sale opens: ${formatDateTime(ev.sale_opens_at)}` }),
    el('span', { textContent: `Cancel window: ${ev.cancellation_window_hours} h` }),
    el('span', { textContent: summarizeZonePricing(ev.zones) }));

  const zoneDrawer = el('details', { className: 'zone-price-drawer' },
    el('summary', { textContent: `Zone prices (${ev.zones.length})` }),
    el('div', { className: 'zone-pills-grid' },
      ...ev.zones.map((z) => el('span', {
        className: 'zone-price-pill',
        textContent: `${z.name}: ${z.price ? money(z.price) : '—'}`,
      }))));

  const pricesPanel = buildPricesEditor(ev);
  const salesPanel = el('div', { className: 'subbox', hidden: true });
  const actions = el('div', { className: 'row-actions' });

  if (ev.status === 'DRAFT') {
    const pub = el('button', { type: 'button', className: 'primary small', textContent: 'Publish' });
    pub.onclick = () => runAction(pub, 'POST', `/v1/manager/events/${ev.id}/publish`, null,
      `Event "${ev.title}" published.`);
    actions.append(pub);
  }
  if (ev.status === 'ON_SALE') {
    const pause = el('button', { type: 'button', className: 'small', textContent: 'Pause sale' });
    pause.onclick = () => runAction(pause, 'POST', `/v1/manager/events/${ev.id}/pause`, null,
      `Event "${ev.title}" paused.`);
    actions.append(pause);
  }
  if (ev.status === 'PAUSED') {
    const resume = el('button', { type: 'button', className: 'primary small', textContent: 'Resume sale' });
    resume.onclick = () => runAction(resume, 'POST', `/v1/manager/events/${ev.id}/resume`, null,
      `Event "${ev.title}" resumed.`);
    actions.append(resume);
  }
  if (ev.status === 'DRAFT' || ev.status === 'PAUSED') {
    const editPrices = el('button', { type: 'button', className: 'small', textContent: 'Edit prices' });
    editPrices.onclick = () => { pricesPanel.hidden = !pricesPanel.hidden; };
    actions.append(editPrices);
  }
  if (ev.status !== 'DRAFT') {
    const totals = el('button', { type: 'button', className: 'small', textContent: 'Sales totals' });
    totals.onclick = () => toggleSales(ev, salesPanel, totals);
    actions.append(totals);
  }
  if (ev.status === 'DRAFT' || ev.status === 'ON_SALE' || ev.status === 'PAUSED') {
    const cancel = el('button', { type: 'button', className: 'small btn-danger', textContent: 'Cancel event' });
    cancel.onclick = async () => {
      const confirmed = await confirmDialog({
        title: `Cancel "${ev.title}"?`,
        message: 'Every sold ticket will be refunded 100%, active holds will be released, and the virtual queue will close.',
        confirmText: 'Yes, cancel event',
        cancelText: 'Keep event',
        danger: true,
      });
      if (!confirmed) return;
      runAction(cancel, 'POST', `/v1/manager/events/${ev.id}/cancel`, null,
        `Cancellation accepted for "${ev.title}" (refunds processing).`);
    };
    actions.append(cancel);
  }

  card.append(head, dates, zoneDrawer, actions, pricesPanel, salesPanel);
  return card;
}

function renderEventList() {
  const statusFilter = $('events-status-filter').value;
  const q = $('events-search').value.trim().toLowerCase();

  const onSale = loadedEvents.filter((e) => e.status === 'ON_SALE').length;
  const draft = loadedEvents.filter((e) => e.status === 'DRAFT').length;
  const paused = loadedEvents.filter((e) => e.status === 'PAUSED').length;

  $('kpi-total-events').textContent = String(loadedEvents.length);
  $('kpi-draft-badge').textContent = `${draft} draft`;
  $('kpi-onsale-events').textContent = String(onSale);
  const pausedBadge = $('kpi-paused-badge');
  pausedBadge.textContent = `${paused} paused`;
  pausedBadge.hidden = paused === 0;

  const visible = loadedEvents.filter((ev) => {
    if (statusFilter !== 'all' && ev.status !== statusFilter) return false;
    if (q) {
      const hay = `${ev.title} ${ev.venue.name} ${ev.venue.city} ${ev.genre}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const box = $('events-list');
  box.replaceChildren(...visible.map(renderEventCard));
  $('events-count').textContent = `${visible.length} event${visible.length === 1 ? '' : 's'}`;
  const empty = $('events-empty');
  empty.textContent = loadedEvents.length === 0
    ? 'You have not created any events yet.'
    : 'No events match your current filter.';
  show('events-empty', visible.length === 0);
  show('events-more-wrap', Boolean(eventsCursor));
}

async function loadEvents({ append = false } = {}) {
  const moreBtn = $('events-more');
  if (append) moreBtn.disabled = true;
  try {
    const qs = new URLSearchParams({ limit: '50' });
    if (append && eventsCursor) qs.set('cursor', eventsCursor);
    const { data } = await ctx.api('GET', `/v1/manager/events?${qs.toString()}`);
    const items = data.items || [];
    eventsCursor = data.next_cursor || null;
    loadedEvents = append ? [...loadedEvents, ...items] : items;
    renderEventList();
  } catch (e) {
    if (e instanceof ApiError && e.retryable) {
      retryNotice(e, () => loadEvents({ append }));
      return;
    }
    notice(explain(e), 'error');
  } finally {
    moreBtn.disabled = false;
  }
}

$('city').addEventListener('change', (ev) => {
  loadVenuesForCity(ev.target.value).catch((e) => notice(explain(e), 'error'));
});
$('venue').addEventListener('change', (ev) => {
  renderCreateZonePrices(venuesById.get(ev.target.value) || null);
});
$('refresh').addEventListener('click', () => {
  notice('');
  loadEvents();
  if (isManager) renderRefunds();
});
$('events-more').addEventListener('click', () => { notice(''); loadEvents({ append: true }); });
$('events-status-filter').addEventListener('change', renderEventList);
$('events-search').addEventListener('input', renderEventList);

$('create-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const venueId = $('venue').value;
  if (!venueId) {
    notice('Select a city and venue first.', 'error');
    return;
  }
  const startsRaw = $('starts-at').value;
  const saleRaw = $('sale-opens-at').value;
  const queueRaw = $('queue-opens-at').value;
  const prices = [...$('create-prices').querySelectorAll('input')].map((inp) => ({
    zone_id: inp.dataset.zoneId,
    amount_minor: Math.round(Number(inp.value) * 100),
    currency: 'MXN',
  }));
  const startsIso = toIso(startsRaw);
  const body = {
    venue_id: venueId,
    title: $('title').value.trim(),
    genre: $('genre').value,
    event_date: venueDateUtcMinus6(startsIso),
    starts_at: startsIso,
    sale_opens_at: toIso(saleRaw),
    cancellation_window_hours: Number($('cancel-hours').value),
    prices,
  };
  if (queueRaw) body.queue_opens_at = toIso(queueRaw);

  const btn = $('create-submit');
  btn.disabled = true;
  notice('');
  try {
    const { data } = await ctx.api('POST', '/v1/manager/events', { body });
    $('title').value = '';
    notice(`DRAFT event "${data.title}" created. Click Publish when ready to open sales.`, 'info');
    await loadEvents();
    switchTab('events');
  } catch (e) {
    notice(explain(e), 'error');
  } finally {
    btn.disabled = false;
  }
});

setDefaultDates();
if (isManager) renderRefunds();
await Promise.all([loadCities(), loadEvents()]).catch((e) => notice(explain(e), 'error'));
