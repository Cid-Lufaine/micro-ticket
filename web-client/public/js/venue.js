// Plan of the venue. The overview draws one shape per zone, coloured by how full it is; the seats of a zone are only
// requested when somebody chooses it. Coordinates (unit = distance between seats, y axis downwards) and the plan
// (stage, field, point the seats face) come from the catalogue.

import { el, money, rowName } from './core.js';

const SVG = 'http://www.w3.org/2000/svg';

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

function bounds(points) {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** zone_id → share of its seats that cannot be bought (0 to 1), from the answer of /availability. */
export function occupancy(zones, availability) {
  const left = new Map((availability?.zones || []).map((z) => [z.zone_id, z.available]));
  return new Map(zones.filter((z) => left.has(z.zone_id)).map((z) => [z.zone_id, Math.max(0, 1 - left.get(z.zone_id) / z.seat_count)]));
}

/** "35 % taken". Never rounds to full while a seat is left, nor to empty once one is taken. */
export function takenText(share) {
  if (share === undefined) return 'occupancy unknown';
  if (share >= 1) return 'full';
  return `${share <= 0 ? 0 : Math.min(99, Math.max(1, Math.round(share * 100)))} % taken`;
}

/** Key of the colours: one hue, from light (free) to dark (full). */
export function occupancyLegend() {
  return el('p', { className: 'occupancy-legend' }, el('span', { textContent: 'Free' }),
    el('i', { className: 'occupancy-ramp' }), el('span', { textContent: 'Full' }));
}

function zoneCenter(pts) {
  const half = Math.floor(pts.length / 2);
  if (half < 2) {
    const [x0, y0, x1, y1] = bounds(pts);
    return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, width: x1 - x0, depth: y1 - y0 };
  }
  const mid = (start, len) => {
    const a = pts[start + Math.floor((len - 1) / 2)];
    const b = pts[start + Math.ceil((len - 1) / 2)];
    return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  };
  const front = mid(0, half);
  const back = mid(half, pts.length - half);
  const frontW = Math.hypot(pts[half - 1][0] - pts[0][0], pts[half - 1][1] - pts[0][1]);
  const backW = Math.hypot(pts[pts.length - 1][0] - pts[half][0], pts[pts.length - 1][1] - pts[half][1]);
  const depth = Math.hypot(back[0] - front[0], back[1] - front[1]);
  return {
    x: (front[0] + back[0]) / 2,
    y: (front[1] + back[1]) / 2,
    width: (frontW + backW) / 2,
    depth,
  };
}

function zoneLines(name, compact) {
  const short = compact ? name.replace(/^Section\s+/i, '') : name;
  const words = short.split(/\s+/).filter(Boolean);
  if (words.length >= 2 && short.length > 8) {
    const cut = Math.ceil(words.length / 2);
    return [words.slice(0, cut).join(' '), words.slice(cut).join(' ')];
  }
  return [short];
}

/**
 * Overview of the venue: one shape per zone. Click on a zone → onPick(index).
 * Returns { node, select(index), fill(shares), seats(index, rows, unavailable) }; seats draws the ones of a single zone.
 */
export function overview({ zones, plan }, onPick) {
  const [stageX, stageY, stageW, stageH] = plan.stage;
  const pts = [...zones.flatMap((z) => z.outline), [stageX, stageY], [stageX + stageW, stageY + stageH]];
  if (plan.field) {
    const [cx, cy, rx, ry] = plan.field;
    pts.push([cx - rx, cy - ry], [cx + rx, cy + ry]);
  }
  const [x0, y0, x1, y1] = bounds(pts);
  const pad = 1.5;
  const viewW = x1 - x0 + 2 * pad;
  const viewH = y1 - y0 + 2 * pad;
  const viewSpan = Math.max(viewW, viewH);
  const compact = zones.length > 8;
  const root = svg('svg', {
    viewBox: `${x0 - pad} ${y0 - pad} ${viewW} ${viewH}`, class: 'venue', 'aria-hidden': 'true',
  });
  if (plan.field) {
    const [cx, cy, rx, ry] = plan.field;
    root.append(svg('ellipse', { cx, cy, rx, ry, class: 'field' }));
  }
  root.append(svg('rect', { x: stageX, y: stageY, width: stageW, height: stageH, rx: 0.6, class: 'stage-shape' }));
  const stageFs = Math.max(1.4, Math.min(viewSpan * 0.024, Math.min(stageW, stageH) * 0.55));
  const label = svg('text', {
    x: stageX + stageW / 2, y: stageY + stageH / 2, class: 'stage-label',
    'font-size': stageFs.toFixed(2),
    transform: stageH > stageW ? `rotate(-90 ${stageX + stageW / 2} ${stageY + stageH / 2})` : '',
  });
  label.textContent = 'STAGE';
  root.append(label);

  const shapes = zones.map((z, i) => {
    const g = svg('g', { class: 'zone unknown' });
    const title = svg('title');
    title.textContent = z.price ? `${z.name} · ${money(z.price)}` : z.name;
    g.append(title, svg('polygon', { points: z.outline.map((p) => p.join(',')).join(' ') }));

    const c = zoneCenter(z.outline);
    const lines = zoneLines(z.name, compact);
    const maxChars = Math.max(...lines.map((l) => l.length));
    const fs = Math.max(
      viewSpan * 0.016,
      Math.min(
        viewSpan * (compact ? 0.026 : 0.042),
        (c.depth * 0.68) / lines.length,
        (c.width * 0.84) / Math.max(1.8, maxChars * 0.6),
      ),
    );
    const text = svg('text', {
      x: c.x.toFixed(2),
      y: c.y.toFixed(2),
      class: 'zone-label',
      'font-size': fs.toFixed(2),
    });
    if (lines.length === 1) {
      text.textContent = lines[0];
    } else {
      const step = fs * 1.15;
      const startY = c.y - ((lines.length - 1) * step) / 2;
      lines.forEach((line, li) => {
        const tspan = svg('tspan', { x: c.x.toFixed(2), y: (startY + li * step).toFixed(2) });
        tspan.textContent = line;
        text.append(tspan);
      });
    }
    g.append(text);

    g.addEventListener('click', () => onPick(i));
    root.append(g);
    return g;
  });

  function clearSeats() {
    for (const dots of root.querySelectorAll('.dots')) dots.remove();
  }
  function select(active) {
    clearSeats();
    shapes.forEach((g, i) => g.classList.toggle('on', i === active));
    if (shapes[active]) root.append(shapes[active]); // on top, so that its border is seen whole
  }
  function fill(shares) {
    shapes.forEach((g, i) => {
      const share = shares.get(zones[i].zone_id);
      const price = zones[i].price ? ` · ${money(zones[i].price)}` : '';
      g.classList.toggle('unknown', share === undefined);
      g.classList.toggle('dark', share !== undefined && share >= 0.45);
      g.style.setProperty('--taken', `${Math.round((share ?? 0) * 100)}%`);
      g.querySelector('title').textContent = `${zones[i].name}${price} · ${takenText(share)}`;
    });
  }
  function seats(i, rows, unavailable) {
    clearSeats();
    const gone = new Set(unavailable);
    const dots = svg('g', { class: 'dots' });
    for (const s of rows.flatMap((r) => r.seats)) {
      dots.append(svg('circle', { cx: s.x, cy: s.y, r: 0.42, class: gone.has(s.seat_id) ? 'taken' : '' }));
    }
    shapes[i].append(dots);
  }
  return { node: root, select, fill, seats };
}

/**
 * Seats of a zone ready to draw: turned in quarter turns so that they face up (towards the
 * stage or the field) and moved so that the top left corner is at (0, 0).
 * Returns { seats: [{ seat, x, y }], labels: [{ text, x, y }], width, height }.
 */
export function zoneLayout(rows, plan) {
  const raw = rows.flatMap((r) => r.seats.map((s) => [s.x, s.y]));
  const cx = raw.reduce((sum, p) => sum + p[0], 0) / raw.length;
  const cy = raw.reduce((sum, p) => sum + p[1], 0) / raw.length;
  const facing = Math.atan2(plan.focus[1] - cy, plan.focus[0] - cx);
  const turn = Math.round((-Math.PI / 2 - facing) / (Math.PI / 2)) * (Math.PI / 2);
  const [cos, sin] = [Math.cos(turn), Math.sin(turn)];
  const rotate = ([x, y]) => [cx + (x - cx) * cos - (y - cy) * sin, cy + (x - cx) * sin + (y - cy) * cos];

  const seats = [];
  const labels = [];
  for (const r of rows) {
    const placed = r.seats.map((s) => ({ seat: s, p: rotate([s.x, s.y]) }));
    seats.push(...placed);
    // The label of the row goes before the first seat, in the direction of the row.
    const [a, b] = [placed[0].p, placed[1]?.p ?? [placed[0].p[0] + 1, placed[0].p[1]]];
    const step = 1.3 / (Math.hypot(b[0] - a[0], b[1] - a[1]) || 1);
    const p = [a[0] - (b[0] - a[0]) * step, a[1] - (b[1] - a[1]) * step];
    labels.push({ text: rowName(r.row_id.split('-R')[1] ?? r.row_id), p });
  }
  const [x0, y0, x1, y1] = bounds([...seats, ...labels].map((o) => o.p));
  const shift = (o) => ({ ...o, x: o.p[0] - x0, y: o.p[1] - y0 });
  return { seats: seats.map(shift), labels: labels.map(shift), width: x1 - x0, height: y1 - y0 };
}
