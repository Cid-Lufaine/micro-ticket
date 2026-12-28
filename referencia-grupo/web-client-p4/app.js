(() => {
  const DEMO_PASSWORD = "TicketGuard2026!";
  const FRIEND_LIMIT = 50;
  const THEME_KEY = "ticketguard_theme";

  const state = {
    accessToken: null,
    refreshToken: null,
    jwt: null,
    profile: null,
    friends: [],
    pendingRequests: [],
    activeSubView: null,
    attemptsLeft: 3,
    tickets: [],
    uncertainOrder: null,
  };

  const $ = (id) => document.getElementById(id);

  // ── Theme (White & Blue Light default + Dark Mode toggle) ──────────────────

  function applyTheme(theme) {
    const mode = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", mode);
    $("icon-moon").classList.toggle("hidden", mode === "dark");
    $("icon-sun").classList.toggle("hidden", mode === "light");
    localStorage.setItem(THEME_KEY, mode);
  }

  applyTheme(localStorage.getItem(THEME_KEY) || "light");

  $("btn-theme").addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "dark" ? "light" : "dark");
  });

  // ── Helpers ────────────────────────────────────────────────────────────────

  function showToast(message, type = "info") {
    const el = $("toast");
    el.className = `toast toast-${type}`;
    el.textContent = message;
    el.classList.remove("hidden");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add("hidden"), 6500);
  }

  function decodeJwt(token) {
    try {
      const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      const pad = part + "=".repeat((4 - (part.length % 4)) % 4);
      return JSON.parse(atob(pad));
    } catch {
      return null;
    }
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleString("en-US", {
      year: "numeric", month: "short", day: "2-digit",
      hour: "2-digit", minute: "2-digit",
    });
  }

  function isEligible24h(iso) {
    return iso ? Date.now() - new Date(iso).getTime() >= 24 * 3600 * 1000 : false;
  }

  function extractError(data, status) {
    if (data?.detail) {
      if (typeof data.detail === "string") return data.detail;
      if (Array.isArray(data.detail)) return data.detail.map((e) => e.msg).join(" · ");
      return data.detail.detail || data.detail.code || `HTTP Error ${status}`;
    }
    return `HTTP Error ${status}`;
  }

  async function api(path, { method = "GET", body = null, auth = false, _retried = false } = {}) {
    const headers = { Accept: "application/json" };
    if (body !== null) headers["Content-Type"] = "application/json";
    if (auth && state.accessToken) headers["Authorization"] = `Bearer ${state.accessToken}`;

    const res = await fetch(path, {
      method,
      headers,
      body: body !== null ? JSON.stringify(body) : undefined,
    });
    if (res.status === 401 && auth && !_retried && state.refreshToken) {
      const ok = await refreshSessionSilent();
      if (ok) return api(path, { method, body, auth, _retried: true });
    }
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
    return { ok: res.ok, status: res.status, data };
  }

  async function refreshSessionSilent() {
    if (!state.refreshToken) return false;
    const res = await fetch("/api/auth/v1/auth/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ refresh_token: state.refreshToken }),
    });
    if (!res.ok) return false;
    const data = await res.json();
    state.accessToken = data.access_token;
    state.refreshToken = data.refresh_token;
    state.jwt = decodeJwt(state.accessToken);
    return true;
  }

  // ── Auth Screen Switching ──────────────────────────────────────────────────

  function setAuthMode(mode) {
    document.querySelectorAll(".auth-tab").forEach((b) =>
      b.classList.toggle("active", b.dataset.authMode === mode)
    );
    $("form-login").classList.toggle("hidden", mode !== "login");
    $("form-register").classList.toggle("hidden", mode !== "register");
    $("form-reset-wrap").classList.toggle("hidden", mode !== "reset");
  }

  document.querySelectorAll(".auth-tab").forEach((btn) => {
    btn.addEventListener("click", () => setAuthMode(btn.dataset.authMode));
  });

  // ── Role Routing & Portal Navigation ───────────────────────────────────────

  function renderNavForRole(role) {
    const nav = $("main-nav");
    const items =
      role === "manager"
        ? [
            { id: "manager-panel-events", label: "My Events" },
            { id: "manager-panel-profile", label: "My Profile" },
          ]
        : [
            { id: "user-panel-friends", label: "My Friends" },
            { id: "user-panel-profile", label: "My Profile" },
            { id: "user-panel-tickets", label: "My Tickets" },
          ];

    nav.innerHTML = items
      .map((item, idx) => `<button class="nav-tab ${idx === 0 ? "active" : ""}" data-sub="${item.id}" type="button">${item.label}</button>`)
      .join("");
    nav.classList.remove("hidden");

    nav.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => activateSubView(btn.dataset.sub));
    });
    activateSubView(items[0].id);
  }

  function activateSubView(panelId) {
    state.activeSubView = panelId;
    document.querySelectorAll(".nav-tab").forEach((b) =>
      b.classList.toggle("active", b.dataset.sub === panelId)
    );
    document.querySelectorAll(".sub-panel").forEach((p) =>
      p.classList.toggle("hidden", p.id !== panelId)
    );
  }

  async function enterPortal() {
    const role = state.jwt?.role || "user";
    $("view-auth").classList.add("hidden");
    $("view-user").classList.toggle("hidden", role !== "user");
    $("view-manager").classList.toggle("hidden", role !== "manager");

    $("user-chip").classList.remove("hidden");
    $("btn-logout").classList.remove("hidden");
    $("user-chip-role").textContent = role;
    $("topbar-subtitle").textContent =
      role === "manager" ? "Manager Portal · Event Administration" : "User Portal · Profile & Friends";

    renderNavForRole(role);
    await loadProfileData(role);
  }

  function logout() {
    state.accessToken = null;
    state.refreshToken = null;
    state.jwt = null;
    state.profile = null;
    state.friends = [];
    state.pendingRequests = [];
    state.attemptsLeft = 3;
    state.tickets = [];
    state.uncertainOrder = null;

    $("view-user").classList.add("hidden");
    $("view-manager").classList.add("hidden");
    $("view-auth").classList.remove("hidden");
    $("main-nav").classList.add("hidden");
    $("user-chip").classList.add("hidden");
    $("btn-logout").classList.add("hidden");
    $("topbar-subtitle").textContent = "Named Event Ticketing Platform";
    showToast("Signed out successfully.", "info");
  }

  $("btn-logout").addEventListener("click", logout);

  // ── Login / Register / Reset ───────────────────────────────────────────────

  async function loginWith(email, password) {
    const res = await api("/api/auth/v1/auth/login", {
      method: "POST",
      body: { email, password },
    });
    if (!res.ok) {
      showToast(extractError(res.data, res.status), "err");
      return;
    }
    state.accessToken = res.data.access_token;
    state.refreshToken = res.data.refresh_token;
    state.jwt = decodeJwt(state.accessToken);
    $("user-chip-email").textContent = email;
    await enterPortal();
    showToast(`Welcome, ${state.profile?.name || email}.`, "ok");
  }

  $("form-login").addEventListener("submit", async (e) => {
    e.preventDefault();
    await loginWith($("login-email").value.trim(), $("login-password").value);
  });

  document.querySelectorAll("[data-demo-email]").forEach((btn) => {
    btn.addEventListener("click", () => loginWith(btn.dataset.demoEmail, DEMO_PASSWORD));
  });

  $("form-register").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = $("reg-email").value.trim();
    const password = $("reg-password").value;
    const passwordConfirm = $("reg-password-confirm").value;
    const role = $("reg-role").value;

    if (password !== passwordConfirm) {
      showToast("Passwords do not match. Please verify both fields.", "err");
      $("reg-password-confirm").focus();
      return;
    }

    const res = await api("/api/auth/v1/auth/register", {
      method: "POST",
      body: { email, password, role },
    });
    if (!res.ok) {
      showToast(extractError(res.data, res.status), "err");
      return;
    }
    showToast("Account created. Syncing your profile...", "info");
    await new Promise((r) => setTimeout(r, 700));
    await loginWith(email, password);
  });

  $("form-reset-request").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = $("reset-email").value.trim();
    const res = await api("/api/auth/v1/auth/password-reset", {
      method: "POST",
      body: { email },
    });
    showToast(res.data?.message || "If that email exists, a reset link has been sent.", "info");
    $("reset-email").value = "";
  });

  $("form-reset-confirm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await api("/api/auth/v1/auth/password-reset/confirm", {
      method: "POST",
      body: {
        token: $("reset-token").value.trim(),
        new_password: $("reset-new-password").value,
      },
    });
    if (res.ok) {
      showToast("Password reset successfully. You can sign in now.", "ok");
      $("reset-token").value = "";
      $("reset-new-password").value = "";
      setAuthMode("login");
    } else {
      showToast(extractError(res.data, res.status), "err");
    }
  });

  // ── Shared Profile & Account Actions (User & Manager) ──────────────────────

  async function loadProfileData(role) {
    const pRes = await api("/api/profile/v1/profile/me", { auth: true });
    if (pRes.ok) {
      state.profile = pRes.data;
      $("user-chip-email").textContent = pRes.data.email;

      if (role === "manager") {
        $("m-prof-email").value = pRes.data.email || "";
        $("m-prof-name").value = pRes.data.name || "";
        $("m-prof-phone").value = pRes.data.phone || "";
        $("m-prof-city").value = pRes.data.city || "";
      } else {
        $("u-prof-email").value = pRes.data.email || "";
        $("u-prof-name").value = pRes.data.name || "";
        $("u-prof-phone").value = pRes.data.phone || "";
        $("u-prof-city").value = pRes.data.city || "";
        $("u-verified-badge").textContent = state.jwt?.verified ? "Verified account (R2)" : "Unverified";
      }
    } else if (pRes.status === 404) {
      showToast("Your profile is still being created after registration; please refresh in a moment.", "info");
    }

    if (role === "user") {
      await loadUserFriends();
    }
  }

  async function saveProfile(name, phone, city) {
    const res = await api("/api/profile/v1/profile/me", {
      method: "PATCH",
      auth: true,
      body: {
        name: name.trim() || null,
        phone: phone.trim() || null,
        city: city.trim() || null,
      },
    });
    if (res.ok) {
      state.profile = res.data;
      showToast("Profile updated successfully.", "ok");
    } else {
      showToast(extractError(res.data, res.status), "err");
    }
  }

  async function changePassword(currentPassword, newPassword, formEl) {
    const res = await api("/api/auth/v1/auth/password", {
      method: "POST",
      auth: true,
      body: { current_password: currentPassword, new_password: newPassword },
    });
    if (res.ok) {
      formEl.reset();
      showToast("Password updated successfully.", "ok");
    } else {
      showToast(extractError(res.data, res.status), "err");
    }
  }

  $("form-user-profile").addEventListener("submit", (e) => {
    e.preventDefault();
    saveProfile($("u-prof-name").value, $("u-prof-phone").value, $("u-prof-city").value);
  });
  $("form-manager-profile").addEventListener("submit", (e) => {
    e.preventDefault();
    saveProfile($("m-prof-name").value, $("m-prof-phone").value, $("m-prof-city").value);
  });

  $("form-user-password").addEventListener("submit", (e) => {
    e.preventDefault();
    changePassword($("u-pwd-current").value, $("u-pwd-new").value, e.target);
  });
  $("form-manager-password").addEventListener("submit", (e) => {
    e.preventDefault();
    changePassword($("m-pwd-current").value, $("m-pwd-new").value, e.target);
  });

  // ── User Friends (UC06, R4, R5) ────────────────────────────────────────────

  async function loadUserFriends() {
    const [fRes, rRes] = await Promise.all([
      api("/api/profile/v1/friends?limit=50", { auth: true }),
      api("/api/profile/v1/friends/requests?limit=50", { auth: true }),
    ]);
    state.friends = fRes.ok ? (fRes.data.items || []) : [];
    state.pendingRequests = rRes.ok ? (rRes.data.items || []) : [];
    renderFriends();
    renderPending();
    renderCheckoutBeneficiaries();
    renderTicketsList();
  }

  function renderFriends() {
    const total = state.friends.length;
    const eligible = state.friends.filter((f) => isEligible24h(f.since)).length;
    const pct = Math.min(100, Math.round((total / FRIEND_LIMIT) * 100));

    $("u-r4-count").textContent = `${total} / ${FRIEND_LIMIT}`;
    $("u-eligible-count").textContent = String(eligible);

    const badge = $("u-r4-badge");
    const bar = $("u-r4-bar");
    bar.style.width = `${pct}%`;

    if (total >= FRIEND_LIMIT) {
      badge.textContent = "Limit reached";
      badge.className = "badge badge-danger";
      bar.className = "progress-fill full";
    } else if (total >= 48) {
      badge.textContent = `${FRIEND_LIMIT - total} left`;
      badge.className = "badge badge-amber";
      bar.className = "progress-fill warn";
    } else {
      badge.textContent = `${FRIEND_LIMIT - total} available`;
      badge.className = "badge badge-blue";
      bar.className = "progress-fill";
    }

    const q = ($("u-friends-search").value || "").trim().toLowerCase();
    const list = state.friends.filter(
      (f) => !q || (f.friend_name || "").toLowerCase().includes(q) || (f.friend_email || "").toLowerCase().includes(q)
    );

    const el = $("u-friends-list");
    if (!list.length) {
      el.innerHTML = `<p class="muted small">No friends found.</p>`;
      return;
    }

    el.innerHTML = list
      .map((f) => {
        const ok24 = isEligible24h(f.since);
        return `<div class="list-row">
          <div>
            <div class="list-title">
              ${escapeHtml(f.friend_name || f.friend_email)}
              <span class="badge ${ok24 ? "badge-ok" : "badge-amber"}">${ok24 ? "Eligible ≥ 24 h" : "Recent < 24 h"}</span>
            </div>
            <div class="list-sub">${escapeHtml(f.friend_email)} · Friends since ${fmtDate(f.since)}</div>
          </div>
          <button class="btn btn-danger btn-sm" data-remove="${f.friend_id}" type="button">Remove</button>
        </div>`;
      })
      .join("");

    el.querySelectorAll("[data-remove]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api(`/api/profile/v1/friends/${btn.dataset.remove}`, {
          method: "DELETE",
          auth: true,
        });
        if (res.ok) {
          showToast("Friendship removed.", "ok");
          await loadUserFriends();
        } else {
          showToast(extractError(res.data, res.status), "err");
        }
      });
    });
  }

  function renderPending() {
    const count = state.pendingRequests.length;
    $("u-pending-count").textContent = String(count);
    $("u-pending-pill").textContent = `${count} pending`;

    const el = $("u-pending-list");
    if (!count) {
      el.innerHTML = `<p class="muted small">No pending incoming friend requests.</p>`;
      return;
    }

    el.innerHTML = state.pendingRequests
      .map((r) => {
        const displayName = r.sender_name || r.sender_email || "User";
        const emailPart = r.sender_email ? `${escapeHtml(r.sender_email)} · ` : "";
        return `<div class="list-row">
          <div>
            <div class="list-title">${escapeHtml(displayName)}</div>
            <div class="list-sub">${emailPart}Received ${fmtDate(r.created_at)}</div>
          </div>
          <button class="btn btn-ok btn-sm" data-accept="${r.request_id}" type="button">Accept</button>
        </div>`;
      })
      .join("");

    el.querySelectorAll("[data-accept]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api(`/api/profile/v1/friends/requests/${btn.dataset.accept}:accept`, {
          method: "POST",
          auth: true,
        });
        if (res.ok) {
          showToast(`You are now friends with ${res.data.friend_name || res.data.friend_email}.`, "ok");
          await loadUserFriends();
        } else {
          showToast(extractError(res.data, res.status), "err");
        }
      });
    });
  }

  $("form-send-friend").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = $("friend-invite-email").value.trim();
    const res = await api("/api/profile/v1/friends/requests", {
      method: "POST",
      auth: true,
      body: { email },
    });
    if (res.ok) {
      $("friend-invite-email").value = "";
      showToast(`Friend request sent to ${email}.`, "ok");
    } else {
      showToast(extractError(res.data, res.status), "err");
    }
  });

  $("u-friends-search").addEventListener("input", renderFriends);
  $("btn-refresh-friends").addEventListener("click", loadUserFriends);

  // ── User Checkout & Tickets (UC10, UC11, UC13, UC14, R4, R7, R10, R11, R12) ──

  function fmtMoney(minor, currency) {
    const sym = currency === "EUR" ? "€" : "$";
    return `${sym}${(minor / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`;
  }

  function unitPriceMinor() {
    return $("co-currency").value === "EUR" ? 6500 : 120000;
  }

  function renderAttemptsBadge() {
    const badge = $("u-attempts-badge");
    const payBtn = $("btn-co-pay");
    const resetBtn = $("btn-co-reset-attempts");
    badge.textContent = `Attempts left: ${state.attemptsLeft} / 3 (R10)`;
    if (state.attemptsLeft <= 0) {
      badge.className = "badge badge-danger";
      payBtn.disabled = true;
      resetBtn.classList.remove("hidden");
    } else if (state.attemptsLeft === 1) {
      badge.className = "badge badge-amber";
      payBtn.disabled = false;
      resetBtn.classList.add("hidden");
    } else {
      badge.className = "badge badge-blue";
      payBtn.disabled = false;
      resetBtn.classList.add("hidden");
    }
  }

  function renderCheckoutBeneficiaries() {
    const count = parseInt($("co-seat-count").value, 10) || 1;
    const currency = $("co-currency").value;
    $("co-total-display").textContent = fmtMoney(count * unitPriceMinor(), currency);

    const eligibleFriends = state.friends.filter((f) => isEligible24h(f.since));
    const recentCount = state.friends.length - eligibleFriends.length;
    const meLabel = `${state.profile?.name || state.profile?.email || "Me"} (Buyer)`;
    const meId = state.profile?.user_id || state.jwt?.sub || "self";

    const options = [
      { id: meId, label: meLabel },
      ...eligibleFriends.map((f) => ({
        id: f.friend_id,
        label: `${f.friend_name || f.friend_email} (${f.friend_email})`,
      })),
    ];

    const wrap = $("co-beneficiaries");
    let html = "";
    for (let i = 0; i < count; i++) {
      const seat = `B1-R05-S${10 + i}`;
      const defaultIdx = Math.min(i, options.length - 1);
      html += `<div class="beneficiary-row">
        <span class="seat-pill">${seat}</span>
        <select class="co-ben-select" data-seat="${seat}">
          ${options.map((o, idx) => `<option value="${escapeHtml(o.id)}" data-label="${escapeHtml(o.label)}" ${idx === defaultIdx ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("")}
        </select>
      </div>`;
    }
    if (recentCount > 0) {
      html += `<div class="muted small">Rule R4: ${recentCount} friend(s) linked less than 24 h ago are excluded from checkout.</div>`;
    }
    wrap.innerHTML = html;
    renderAttemptsBadge();
  }

  function renderTicketsList() {
    $("u-tickets-count").textContent = `${state.tickets.length} ticket${state.tickets.length === 1 ? "" : "s"}`;
    const el = $("u-tickets-list");
    if (!state.tickets.length) {
      el.innerHTML = `<p class="muted small">No issued tickets in this session yet. Complete an approved checkout to view them here and test cancellation with refund (R12).</p>`;
      return;
    }

    el.innerHTML = state.tickets
      .map((t) => `<div class="list-row">
        <div>
          <div class="list-title">
            <span class="seat-pill">${escapeHtml(t.seat)}</span>
            ${escapeHtml(t.beneficiary_label)}
            <span class="badge ${t.status === "CANCELLED" ? "badge-amber" : "badge-ok"}">${t.status === "CANCELLED" ? "Cancelled · Refunded" : "Issued (PAID)"}</span>
          </div>
          <div class="list-sub">
            ${fmtMoney(t.amount_minor, t.currency)} · payment <code>${escapeHtml(t.payment_id.slice(0, 8))}…</code> · ticket <code>${escapeHtml(t.ticket_id.slice(0, 8))}…</code>
          </div>
        </div>
        ${t.status === "ISSUED"
          ? `<button class="btn btn-danger btn-sm" data-cancel-ticket="${t.ticket_id}" type="button">Cancel (R12)</button>`
          : `<span class="muted small">Refunded</span>`}
      </div>`)
      .join("");

    el.querySelectorAll("[data-cancel-ticket]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const tid = btn.dataset.cancelTicket;
        const t = state.tickets.find((x) => x.ticket_id === tid);
        if (!t) return;
        btn.disabled = true;
        const res = await api("/api/demo-tickets/cancel", {
          method: "POST",
          auth: true,
          body: {
            payment_id: t.payment_id,
            ticket_id: t.ticket_id,
            amount_minor: t.amount_minor,
            reason: "holder_cancellation_r12",
          },
        });
        if (res.ok) {
          t.status = "CANCELLED";
          renderTicketsList();
          showToast(`Ticket ${t.seat} cancelled. Refund of ${fmtMoney(t.amount_minor, t.currency)} recorded in payment_db.`, "ok");
        } else {
          btn.disabled = false;
          showToast(extractError(res.data, res.status), "err");
        }
      });
    });
  }

  function showCheckoutOutcome(kind, html) {
    const box = $("co-outcome");
    box.className = `outcome-box outcome-${kind}`;
    box.innerHTML = html;
    box.classList.remove("hidden");
  }

  async function reconcileUncertain() {
    if (!state.uncertainOrder) return;
    const { idempotency_key, seats, currency, unit } = state.uncertainOrder;
    const res = await api(`/api/demo-checkout/reconcile?idempotency_key=${encodeURIComponent(idempotency_key)}`, { auth: true });
    if (res.ok && res.data?.found && res.data.payment) {
      const p = res.data.payment;
      if (p.status === "SUCCEEDED") {
        seats.forEach((s) => {
          state.tickets.unshift({
            ticket_id: crypto.randomUUID(),
            payment_id: p.payment_id,
            seat: s.seat,
            beneficiary_label: s.label,
            amount_minor: unit,
            currency,
            status: "ISSUED",
          });
        });
        state.uncertainOrder = null;
        renderTicketsList();
        showCheckoutOutcome("ok", `<strong>Reconciled → PAID (SUCCEEDED)</strong><div>Payment was confirmed by <code>payment-service</code> and ${seats.length} ticket(s) were issued.</div>`);
      } else {
        state.uncertainOrder = null;
        showCheckoutOutcome("err", `<strong>Reconciled → FAILED (${escapeHtml(p.failure_code || "declined")})</strong><div>Payment was declined and seats were released.</div>`);
      }
    } else {
      showCheckoutOutcome(
        "warn",
        `<strong>Still PAYMENT_UNCERTAIN (202)</strong>
         <div>No definitive outcome from <code>payment-service</code> yet. Never displaying success before <code>PAID</code> (S2).</div>
         <div><button id="btn-reconcile-now" class="btn btn-outline btn-sm" type="button">Check reconciliation now</button></div>`
      );
      $("btn-reconcile-now")?.addEventListener("click", reconcileUncertain);
    }
  }

  $("co-seat-count").addEventListener("change", renderCheckoutBeneficiaries);
  $("co-currency").addEventListener("change", renderCheckoutBeneficiaries);

  $("btn-co-reset-attempts").addEventListener("click", () => {
    state.attemptsLeft = 3;
    $("co-outcome").classList.add("hidden");
    renderAttemptsBadge();
    showToast("New simulated admission pass granted: 3 attempts restored.", "info");
  });

  $("form-checkout").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (state.attemptsLeft <= 0) return;

    const selects = Array.from(document.querySelectorAll(".co-ben-select"));
    const seats = selects.map((s) => ({
      seat: s.dataset.seat,
      id: s.value,
      label: s.selectedOptions[0]?.dataset.label || s.value,
    }));

    // R3 / R7: every seat must belong to a different beneficiary
    const uniqueIds = new Set(seats.map((s) => s.id));
    if (uniqueIds.size !== seats.length) {
      showToast("Rule R3 / R7: each seat must be assigned to a distinct beneficiary (at most 1 ticket per person per event).", "err");
      return;
    }

    const currency = $("co-currency").value;
    const unit = unitPriceMinor();
    const totalMinor = seats.length * unit;
    const orderId = crypto.randomUUID();
    const idemKey = `ui-checkout-${orderId}`;

    const payBtn = $("btn-co-pay");
    payBtn.disabled = true;
    payBtn.textContent = "Processing with PSP...";

    const res = await api("/api/demo-checkout", {
      method: "POST",
      auth: true,
      body: {
        order_id: orderId,
        idempotency_key: idemKey,
        payer_id: state.profile?.user_id || state.jwt?.sub,
        amount_minor: totalMinor,
        currency,
        payment_token: $("co-card-token").value.trim(),
      },
    });

    payBtn.textContent = "Pay now";
    renderAttemptsBadge();

    if (res.status === 200 && res.data?.status === "PAID") {
      const p = res.data.payment;
      seats.forEach((s) => {
        state.tickets.unshift({
          ticket_id: crypto.randomUUID(),
          payment_id: p.payment_id,
          seat: s.seat,
          beneficiary_label: s.label,
          amount_minor: unit,
          currency,
          status: "ISSUED",
        });
      });
      renderTicketsList();
      showCheckoutOutcome(
        "ok",
        `<strong>Payment approved — PAID (${res.data.latency_ms} ms via psp-sim)</strong>
         <div>Issued <strong>${seats.length} ticket(s)</strong> for ${fmtMoney(totalMinor, currency)}. Payment ID: <code>${escapeHtml(p.payment_id)}</code>.</div>`
      );
    } else if (res.status === 402) {
      state.attemptsLeft = Math.max(0, state.attemptsLeft - 1);
      renderAttemptsBadge();
      const extra =
        state.attemptsLeft === 0
          ? "All 3 attempts used (R10 / S5): your admission pass has ended and you must re-join the virtual queue."
          : `You have <strong>${state.attemptsLeft} attempt(s) left</strong> before re-queuing (R10).`;
      showCheckoutOutcome(
        "err",
        `<strong>Payment declined — HTTP 402 (${escapeHtml(res.data?.failure_code || "card_declined")}, ${res.data?.latency_ms ?? "?"} ms)</strong>
         <div>The simulated gateway (30% decline rate) declined the charge and seats were released. ${extra}</div>`
      );
    } else if (res.status === 202) {
      state.uncertainOrder = { idempotency_key: idemKey, seats, currency, unit };
      showCheckoutOutcome(
        "warn",
        `<strong>Uncertain outcome — HTTP 202 PAYMENT_UNCERTAIN (retry_after: 5 s)</strong>
         <div>${escapeHtml(res.data?.detail || "Awaiting payment confirmation.")}</div>
         <div><button id="btn-reconcile-now" class="btn btn-outline btn-sm" type="button">Check reconciliation now</button></div>`
      );
      $("btn-reconcile-now")?.addEventListener("click", reconcileUncertain);
    } else {
      showCheckoutOutcome("err", `<strong>HTTP Error ${res.status}</strong><div>${escapeHtml(extractError(res.data, res.status))}</div>`);
    }
  });
})();
