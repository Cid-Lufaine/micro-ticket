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
if (isArtist) {
  document.title = 'Offer Concerts — TicketGuard';
  const heading = document.querySelector('#console .page-head h1');
  const subtitle = document.querySelector('#console .page-head p');
  if (heading) heading.textContent = 'Artist Studio — Offer Concerts';
  if (subtitle) subtitle.textContent = 'Publish and manage your own concerts, zone pricing, sale status, and sales totals.';
}

show('console', true);

let venuesById = new Map();
let eventsCursor = null;
let loadedEventsCount = 0;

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
    `${venue.name} · Class ${venue.venue_class} (${venue.shape}) · ${venue.capacity.toLocaleString('en-US')} seats`;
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

function buildPricesEditor(ev) {
  const panel = el('div', { className: 'subbox', hidden: true });
  panel.append(el('div', { className: 'title-with-tip' },
    el('h4', { textContent: 'Update zone prices' }),
    infoTip('UC18 · R14', 'Zone prices can only be updated while the event is in DRAFT or PAUSED status.')));
  const grid = el('div', { className: 'price-grid' });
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
      ? 'Availability per zone (catalog read view — /sales pending M6)'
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
      // Fallback to catalog availability view if reservation's /sales route (M6) is not deployed yet.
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

function renderEventCard(ev) {
  const card = el('article', { className: 'card event-card' });
  const head = el('div', { className: 'event-head' },
    el('div', {},
      el('h3', { textContent: ev.title }),
      el('div', { className: 'meta-line' },
        el('span', { textContent: `${ev.venue.name}, ${ev.venue.city} (Class ${ev.venue.venue_class})` }),
        el('span', { textContent: `Genre: ${ev.genre}` }))),
    statusBadge(ev.status));

  const dates = el('div', { className: 'meta-line' },
    el('span', { textContent: `Event: ${formatDateTime(ev.starts_at)}` }),
    el('span', { textContent: `Sale opens: ${formatDateTime(ev.sale_opens_at)}` }),
    el('span', { textContent: `Cancel window: ${ev.cancellation_window_hours} h` }));

  const zoneSummary = el('div', { className: 'meta-line' },
    ...ev.zones.map((z) => el('span', {
      textContent: `${z.name}: ${z.price ? money(z.price) : 'no price'} (${z.seat_count} seats)`,
    })));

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

  card.append(head, dates, zoneSummary, actions, pricesPanel, salesPanel);
  return card;
}

async function loadEvents({ append = false } = {}) {
  const moreBtn = $('events-more');
  if (append) moreBtn.disabled = true;
  try {
    const qs = new URLSearchParams({ limit: '20' });
    if (append && eventsCursor) qs.set('cursor', eventsCursor);
    const { data } = await ctx.api('GET', `/v1/manager/events?${qs.toString()}`);
    const items = data.items || [];
    eventsCursor = data.next_cursor || null;
    const box = $('events-list');
    if (append) {
      box.append(...items.map(renderEventCard));
      loadedEventsCount += items.length;
    } else {
      box.replaceChildren(...items.map(renderEventCard));
      loadedEventsCount = items.length;
    }
    const suffix = eventsCursor ? '+' : '';
    $('events-count').textContent = `${loadedEventsCount}${suffix} event${loadedEventsCount === 1 && !suffix ? '' : 's'}`;
    show('events-empty', loadedEventsCount === 0);
    show('events-more-wrap', Boolean(eventsCursor));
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
$('refresh').addEventListener('click', () => { notice(''); loadEvents(); });
$('events-more').addEventListener('click', () => { notice(''); loadEvents({ append: true }); });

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
  } catch (e) {
    notice(explain(e), 'error');
  } finally {
    btn.disabled = false;
  }
});

setDefaultDates();
await Promise.all([loadCities(), loadEvents()]).catch((e) => notice(explain(e), 'error'));
