(() => {
  const THEME_KEY = "ticketguard_theme";
  const $ = (id) => document.getElementById(id);

  // ── Shared Light / Dark Mode ───────────────────────────────────────────────

  function applyTheme(theme) {
    const mode = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", mode);
    $("icon-moon").classList.toggle("hidden", mode === "dark");
    $("icon-sun").classList.toggle("hidden", mode === "light");
    localStorage.setItem(THEME_KEY, mode);
  }
  applyTheme(localStorage.getItem(THEME_KEY) || "light");
  $("btn-theme").addEventListener("click", () => {
    applyTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");
  });

  function showToast(msg, type = "info") {
    const el = $("toast");
    el.className = `toast toast-${type}`;
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add("hidden"), 6000);
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtMoney(minor, currency = "MXN") {
    const sym = currency === "EUR" ? "€" : "$";
    return `${sym}${(minor / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`;
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleString("en-US", { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function statusBadge(st) {
    if (st === "SUCCEEDED") return `<span class="badge badge-ok">SUCCEEDED</span>`;
    if (st === "REFUNDED") return `<span class="badge badge-blue">REFUNDED</span>`;
    if (st === "FAILED") return `<span class="badge badge-danger">FAILED</span>`;
    return `<span class="badge badge-amber">${escapeHtml(st)}</span>`;
  }

  async function opPost(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body),
    });
    return { ok: res.ok, status: res.status, data: await res.json() };
  }

  // ── Refresh Health, Queues & Payments ──────────────────────────────────────

  async function refreshAll() {
    const [hRes, pRes] = await Promise.all([
      fetch("/operator/health").then((r) => r.json()),
      fetch("/operator/payments").then((r) => r.json()),
    ]);

    const svcs = [
      ["auth-service :8001", hRes.services?.auth],
      ["profile-service :8002", hRes.services?.profile],
      ["payment-service :8003", hRes.services?.payment],
      ["psp-sim :8004", hRes.services?.psp_sim],
    ];
    $("health-grid").innerHTML = svcs
      .map(([name, s]) => `<div class="kpi card">
        <div class="kpi-label">${name}</div>
        <div class="kpi-value-row">
          <span class="badge ${s?.ok ? "badge-ok" : "badge-danger"}">${s?.ok ? "HEALTHY" : "DOWN"}</span>
          <span class="muted small">${s?.ms ?? 0} ms</span>
        </div>
      </div>`)
      .join("");

    const queues = hRes.queues || [];
    $("op-queues").innerHTML = queues.length
      ? queues.map((q) => `<div class="list-row">
          <div>
            <div class="list-title"><code>${escapeHtml(q.name)}</code></div>
            <div class="list-sub">Active consumers: <strong>${q.consumers}</strong></div>
          </div>
          <span class="badge ${q.messages > 0 ? "badge-amber" : "badge-ok"}">${q.messages} queued</span>
        </div>`).join("")
      : `<p class="muted small">Could not read RabbitMQ queues.</p>`;

    const pc = hRes.counts?.payment_db || {};
    const ac = hRes.counts?.auth_db || {};
    const pr = hRes.counts?.profile_db || {};
    $("op-db-summary").innerHTML = `
      <div class="list-row">
        <div><strong>payment_db</strong><div class="list-sub">SUCCEEDED: ${pc.succeeded ?? "?"} · FAILED: ${pc.failed ?? "?"} · REFUNDED: ${pc.refunded ?? "?"}</div></div>
        <span class="badge badge-blue">${pc.payments ?? "?"} payments · ${pc.refunds ?? "?"} refunds</span>
      </div>
      <div class="list-row">
        <div><strong>payment_db · Outbox / Idempotency</strong><div class="list-sub">Unpublished outbox: ${pc.outbox_pending ?? "?"} · processed_messages (ticket.cancelled): ${pc.processed_messages ?? "?"}</div></div>
        <span class="badge badge-ok">${pc.outbox ?? "?"} outbox</span>
      </div>
      <div class="list-row">
        <div><strong>auth_db &amp; profile_db</strong><div class="list-sub">Accounts: ${ac.accounts ?? "?"} · Profiles: ${pr.profiles ?? "?"} · Friendships: ${pr.friendships ?? "?"}</div></div>
        <span class="badge badge-blue">In sync</span>
      </div>
    `;

    const items = pRes.items || [];
    $("op-payments-tbody").innerHTML = items
      .map((p) => `<tr>
        <td>${statusBadge(p.status)}${p.failure_code ? ` <span class="muted small">(${escapeHtml(p.failure_code)})</span>` : ""}</td>
        <td><strong>${fmtMoney(p.amount_minor, p.currency)}</strong></td>
        <td>${fmtMoney(p.refunded_minor, p.currency)} <span class="muted">(${p.refund_count})</span></td>
        <td><code>${escapeHtml(p.idempotency_key)}</code></td>
        <td title="${escapeHtml(p.payment_id)}"><code>${escapeHtml(p.payment_id.slice(0, 8))}…</code></td>
        <td class="muted">${fmtDate(p.created_at)}</td>
        <td><button class="btn btn-outline btn-sm" data-pick-pay="${escapeHtml(p.payment_id)}" data-pick-ord="${escapeHtml(p.order_id)}" data-pick-idem="${escapeHtml(p.idempotency_key)}" data-pick-rem="${Math.max(100, p.amount_minor - p.refunded_minor)}" type="button">Select</button></td>
      </tr>`)
      .join("");

    $("op-payments-tbody").querySelectorAll("[data-pick-pay]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("op-ref-pid").value = btn.dataset.pickPay;
        $("op-ref-oid").value = btn.dataset.pickOrd;
        $("op-ref-amount").value = btn.dataset.pickRem;
        $("op-ref-tid").value = crypto.randomUUID();
        $("op-lookup-key").value = btn.dataset.pickIdem;
        $("op-idem").value = btn.dataset.pickIdem;
        showToast("Payment loaded into the Reconciler and Refund panels.", "info");
      });
    });
  }

  // ── Charge / Idempotency / 401 Tests ───────────────────────────────────────

  function newIdemKey() {
    const k = `op-${crypto.randomUUID().slice(0, 12)}`;
    $("op-idem").value = k;
    return k;
  }

  async function runCharge(tokenMode, freshKey) {
    const idem = freshKey ? newIdemKey() : ($("op-idem").value.trim() || newIdemKey());
    const res = await opPost("/operator/charge", {
      idempotency_key: idem,
      amount_minor: parseInt($("op-amount").value, 10) || 120000,
      currency: $("op-currency").value,
      payment_token: $("op-token").value.trim(),
      token_mode: tokenMode,
    });
    const d = res.data;
    const st = d.http_status;
    let note = "";
    if (st === 201) note = "201 Created — new charge executed via psp-sim and payment.completed written to outbox.";
    else if (st === 200) note = "200 OK — idempotent replay: returned existing payment WITHOUT re-charging psp-sim.";
    else if (st === 401) note = "401 Unauthorized — access correctly denied due to missing X-Service-Token.";
    else note = `HTTP ${st}`;

    $("op-charge-result").innerHTML = `
      <div class="outcome-box ${st === 201 || st === 200 ? "outcome-ok" : "outcome-err"}" style="margin-top:0">
        <strong>${escapeHtml(note)} (${d.latency_ms ?? 0} ms)</strong>
        <pre class="code-box">${escapeHtml(JSON.stringify(d.body, null, 2))}</pre>
      </div>`;

    if (d.body?.payment_id) {
      $("op-ref-pid").value = d.body.payment_id;
      $("op-ref-oid").value = d.body.order_id || "";
      $("op-ref-amount").value = Math.floor((d.body.amount_minor || 120000) / 2);
      $("op-ref-tid").value = crypto.randomUUID();
      $("op-lookup-key").value = idem;
    }
    refreshAll();
  }

  $("btn-op-new-charge").addEventListener("click", () => runCharge("valid", true));
  $("btn-op-replay").addEventListener("click", () => runCharge("valid", false));
  $("btn-op-no-token").addEventListener("click", () => runCharge("empty", false));

  // ── Lookup / Reconciler ────────────────────────────────────────────────────

  $("form-op-lookup").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = $("op-lookup-key").value.trim();
    const res = await fetch(`/operator/lookup?idempotency_key=${encodeURIComponent(key)}`).then((r) => r.json());
    $("op-lookup-result").innerHTML = `
      <div class="outcome-box ${res.http_status === 200 ? "outcome-ok" : "outcome-warn"}" style="margin-top:0">
        <strong>HTTP ${res.http_status} (${res.latency_ms} ms)</strong>
        <pre class="code-box">${escapeHtml(JSON.stringify(res.body, null, 2))}</pre>
      </div>`;
  });

  // ── Refunds (HTTP & RabbitMQ) ──────────────────────────────────────────────

  async function runHttpRefund(freshTicket) {
    const pid = $("op-ref-pid").value.trim();
    if (!pid) { showToast("Select a payment first.", "err"); return; }
    const tid = freshTicket ? crypto.randomUUID() : ($("op-ref-tid").value.trim() || crypto.randomUUID());
    $("op-ref-tid").value = tid;
    const res = await opPost("/operator/refund", {
      payment_id: pid,
      ticket_id: tid,
      amount_minor: parseInt($("op-ref-amount").value, 10) || 60000,
      reason: "operator_refund_test",
    });
    const d = res.data;
    const st = d.http_status;
    let label = `HTTP ${st}`;
    if (st === 201) label = "201 Created — refund applied (payment transitions to REFUNDED once full amount is covered).";
    else if (st === 200) label = "200 OK — idempotent refund replay (duplicate ticket_id not refunded twice).";
    else if (st === 422) label = "422 Unprocessable Entity — payment is not refundable or amount exceeds remaining balance.";

    $("op-refund-result").innerHTML = `
      <div class="outcome-box ${st === 201 || st === 200 ? "outcome-ok" : "outcome-err"}" style="margin-top:0">
        <strong>${escapeHtml(label)} (${d.latency_ms} ms)</strong>
        <pre class="code-box">${escapeHtml(JSON.stringify(d.body, null, 2))}</pre>
      </div>`;
    refreshAll();
  }

  $("btn-op-ref-http").addEventListener("click", () => runHttpRefund(true));
  $("btn-op-ref-replay").addEventListener("click", () => runHttpRefund(false));

  $("btn-op-ref-rmq").addEventListener("click", async () => {
    const oid = $("op-ref-oid").value.trim();
    if (!oid) { showToast("Select a payment with an Order ID first.", "err"); return; }
    const tid = crypto.randomUUID();
    $("op-ref-tid").value = tid;
    const res = await opPost("/operator/publish-ticket-cancelled", {
      order_id: oid,
      ticket_id: tid,
      refund_amount_minor: parseInt($("op-ref-amount").value, 10) || 60000,
      reason: "event_cancelled_r15",
    });
    const d = res.data;
    $("op-refund-result").innerHTML = `
      <div class="outcome-box ${d.routed ? "outcome-ok" : "outcome-warn"}" style="margin-top:0">
        <strong>ticket.cancelled event published to RabbitMQ (routed: ${d.routed})</strong>
        <div class="small">payment-service consumes it asynchronously and records event_id in <code>processed_messages</code>.</div>
        <pre class="code-box">${escapeHtml(JSON.stringify(d.event, null, 2))}</pre>
      </div>`;
    setTimeout(refreshAll, 700);
  });

  $("btn-refresh-all").addEventListener("click", refreshAll);

  // Boot
  newIdemKey();
  $("op-ref-tid").value = crypto.randomUUID();
  refreshAll();
})();
