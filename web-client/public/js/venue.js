// Plano de la sala. Las coordenadas de cada asiento (x, y; unidad = separación entre asientos, eje y hacia
// abajo) y el plano (escenario, campo, punto al que miran los asientos) vienen del catálogo (/v1/events/{id}/plan).
// Si un evento no las trae, se dibuja una rejilla: una zona detrás de otra frente al escenario.

const SVG = 'http://www.w3.org/2000/svg';

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

/** { plan, pos: Map seat_id → [x, y] } */
export function geometry(event) {
  const pos = new Map();
  const all = event.zones.flatMap((z) => z.rows.flatMap((r) => r.seats));
  if (event.plan && all.every((s) => Number.isFinite(s.x) && Number.isFinite(s.y))) {
    for (const s of all) pos.set(s.seat_id, [s.x, s.y]);
    return { plan: event.plan, pos };
  }
  const width = Math.max(...event.zones.flatMap((z) => z.rows.map((r) => r.seats.length)));
  let y = 5;
  for (const z of event.zones) {
    for (const r of z.rows) {
      for (const s of r.seats) pos.set(s.seat_id, [s.number - (width + 1) / 2, y]);
      y += 1;
    }
    y += 1.5;
  }
  return { plan: { shape: 'teatro', stage: [-width / 2 + 2, 0, width - 4, 3], focus: [0, 1.5] }, pos };
}

function bounds(points) {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/**
 * Vista general de la sala: un punto por asiento, agrupados por zona. Clic en una zona → onPick(índice).
 * Devuelve { node, paint(zoneIndex, chosen, taken) } para marcar la zona activa y los asientos.
 */
export function overview(event, { plan, pos }, onPick) {
  const pts = [...pos.values()];
  const [stageX, stageY, stageW, stageH] = plan.stage;
  pts.push([stageX, stageY], [stageX + stageW, stageY + stageH]);
  if (plan.field) {
    const [cx, cy, rx, ry] = plan.field;
    pts.push([cx - rx, cy - ry], [cx + rx, cy + ry]);
  }
  const [x0, y0, x1, y1] = bounds(pts);
  const pad = 1.5;
  const root = svg('svg', {
    viewBox: `${x0 - pad} ${y0 - pad} ${x1 - x0 + 2 * pad} ${y1 - y0 + 2 * pad}`, class: 'venue', 'aria-hidden': 'true',
  });
  if (plan.field) {
    const [cx, cy, rx, ry] = plan.field;
    root.append(svg('ellipse', { cx, cy, rx, ry, class: 'field' }));
  }
  root.append(svg('rect', { x: stageX, y: stageY, width: stageW, height: stageH, rx: 0.6, class: 'stage-shape' }));
  const label = svg('text', {
    x: stageX + stageW / 2, y: stageY + stageH / 2, class: 'stage-label',
    transform: stageH > stageW ? `rotate(-90 ${stageX + stageW / 2} ${stageY + stageH / 2})` : '',
  });
  label.textContent = 'ESCENARIO';
  root.append(label);

  const groups = [];
  const dots = new Map();
  event.zones.forEach((z, i) => {
    const g = svg('g', { class: 'zone' });
    const title = svg('title');
    title.textContent = z.name;
    g.append(title);
    for (const r of z.rows) {
      for (const s of r.seats) {
        const [cx, cy] = pos.get(s.seat_id);
        const dot = svg('circle', { cx, cy, r: 0.42 });
        dots.set(s.seat_id, dot);
        g.append(dot);
      }
    }
    g.addEventListener('click', () => onPick(i));
    groups.push(g);
    root.append(g);
  });

  let marked = [];
  function paint(active, chosen, taken) {
    groups.forEach((g, i) => g.classList.toggle('on', i === active));
    for (const dot of marked) dot.classList.remove('chosen', 'taken');
    marked = [];
    for (const [ids, cls] of [[taken, 'taken'], [chosen, 'chosen']]) {
      for (const id of ids) {
        const dot = dots.get(id);
        if (dot) { dot.classList.add(cls); marked.push(dot); }
      }
    }
  }
  return { node: root, paint };
}

/**
 * Asientos de una zona listos para dibujar: girados en cuartos de vuelta para que miren hacia arriba
 * (hacia el escenario o el campo) y trasladados para que la esquina superior izquierda quede en (0, 0).
 * Devuelve { seats: [{ seat, x, y }], labels: [{ text, x, y }], width, height }.
 */
export function zoneLayout(zone, { plan, pos }) {
  const raw = zone.rows.flatMap((r) => r.seats.map((s) => pos.get(s.seat_id)));
  const cx = raw.reduce((sum, p) => sum + p[0], 0) / raw.length;
  const cy = raw.reduce((sum, p) => sum + p[1], 0) / raw.length;
  const facing = Math.atan2(plan.focus[1] - cy, plan.focus[0] - cx);
  const turn = Math.round((-Math.PI / 2 - facing) / (Math.PI / 2)) * (Math.PI / 2);
  const [cos, sin] = [Math.cos(turn), Math.sin(turn)];
  const rotate = ([x, y]) => [cx + (x - cx) * cos - (y - cy) * sin, cy + (x - cx) * sin + (y - cy) * cos];

  const seats = [];
  const labels = [];
  for (const r of zone.rows) {
    const placed = r.seats.map((s) => ({ seat: s, p: rotate(pos.get(s.seat_id)) }));
    seats.push(...placed);
    // La etiqueta de la fila va antes del primer asiento, en la dirección de la fila.
    const [a, b] = [placed[0].p, placed[1]?.p ?? [placed[0].p[0] + 1, placed[0].p[1]]];
    const step = 1.3 / (Math.hypot(b[0] - a[0], b[1] - a[1]) || 1);
    const p = [a[0] - (b[0] - a[0]) * step, a[1] - (b[1] - a[1]) * step];
    labels.push({ text: r.row_id.split('-R')[1] ?? r.row_id, p });
  }
  const [x0, y0, x1, y1] = bounds([...seats, ...labels].map((o) => o.p));
  const shift = (o) => ({ ...o, x: o.p[0] - x0, y: o.p[1] - y0 });
  return { seats: seats.map(shift), labels: labels.map(shift), width: x1 - x0, height: y1 - y0 };
}
