import { $, ApiError, confirmDialog, el, explain, formatDateTime, notice, retryNotice, show, start } from './core.js';

const FRIEND_LIMIT = 50;
const PAGE_SIZE = 100; // R4 caps friends at 50 max, so one request always returns exact counts
const DAY_MS = 24 * 3600 * 1000;

const ctx = await start({ needEvent: false });

if (ctx.user.role !== 'user') {
  show('friends-app', false);
  show('manager-guard', true);
} else {
  $('r4-bar').style.width = '0%';

  let friends = [];
  let friendsCursor = null;
  let requests = [];
  let requestsCursor = null;
  let dailySent = 0;
  let dailyLimit = 5;

  function renderDailyQuota() {
    const reached = dailySent >= dailyLimit;
    const badge = $('daily-quota-badge');
    badge.textContent = `${dailySent} / ${dailyLimit} sent today`;
    badge.className = `badge ${reached ? 'badge-bad' : dailySent >= dailyLimit - 1 ? 'badge-warn' : 'badge-accent'}`;
    $('invite-submit').disabled = reached;
    $('invite-email').disabled = reached;
    const hint = $('daily-quota-hint');
    hint.textContent = reached
      ? `Daily limit reached (${dailyLimit} requests per 24 hours). You can send more requests once a slot frees up.`
      : '';
    hint.hidden = !reached;
  }

  const isEligible24h = (iso) => Boolean(iso) && (Date.now() - Date.parse(iso) >= DAY_MS);

  function renderKpis() {
    const count = friends.length;
    $('r4-count').textContent = `${count} / ${FRIEND_LIMIT}`;
    const pct = Math.min(100, Math.round((count / FRIEND_LIMIT) * 100));
    const bar = $('r4-bar');
    bar.style.width = `${pct}%`;
    bar.className = `progress-fill${count >= FRIEND_LIMIT ? ' full' : count >= 45 ? ' warn' : ''}`;

    const badge = $('r4-badge');
    if (count >= FRIEND_LIMIT) {
      badge.className = 'badge badge-bad';
      badge.textContent = 'Limit reached';
    } else if (count >= 45) {
      badge.className = 'badge badge-warn';
      badge.textContent = `${FRIEND_LIMIT - count} left`;
    } else {
      badge.className = 'badge badge-accent';
      badge.textContent = 'Available';
    }

    const eligibleCount = friends.filter((f) => isEligible24h(f.since)).length;
    const recentCount = count - eligibleCount;
    $('eligible-count').textContent = String(eligibleCount);
    $('eligible-sub').textContent = count === 0
      ? 'Add friends to assign seats at checkout'
      : recentCount > 0
        ? `${recentCount} recent (< 24 h waiting)`
        : 'All friends eligible (≥ 24 h)';

    $('pending-count').textContent = String(requests.length);
    $('pending-pill').textContent = `${requests.length} pending`;
  }

  function renderRequests() {
    const box = $('pending-list');
    box.replaceChildren();
    show('pending-empty', requests.length === 0);
    show('pending-more', Boolean(requestsCursor));

    for (const r of requests) {
      const title = r.sender_name || r.sender_email || r.sender_id;
      const sub = [r.sender_email, `Sent ${formatDateTime(r.created_at)}`].filter(Boolean).join(' · ');
      const acceptBtn = el('button', { type: 'button', className: 'primary small', textContent: 'Accept' });
      const rejectBtn = el('button', { type: 'button', className: 'small btn-danger', textContent: 'Reject' });
      acceptBtn.onclick = () => acceptRequest(r.request_id, acceptBtn, rejectBtn);
      rejectBtn.onclick = () => rejectRequest(r.request_id, title, acceptBtn, rejectBtn);
      box.append(el('div', { className: 'item-row' },
        el('div', { className: 'item-meta' },
          el('span', { className: 'item-title', textContent: title }),
          el('span', { className: 'item-sub', textContent: sub })),
        el('div', { className: 'row-actions' }, acceptBtn, rejectBtn)));
    }
  }

  function renderFriends() {
    const query = $('friends-search').value.trim().toLowerCase();
    const visible = query
      ? friends.filter((f) =>
        (f.friend_name || '').toLowerCase().includes(query)
        || (f.friend_email || '').toLowerCase().includes(query))
      : friends;

    const box = $('friends-list');
    box.replaceChildren();
    const empty = $('friends-empty');
    empty.textContent = friends.length === 0
      ? 'You have not added any friends yet.'
      : 'No friends match your filter.';
    show('friends-empty', visible.length === 0);
    show('friends-more', Boolean(friendsCursor));

    for (const f of visible) {
      const eligible = isEligible24h(f.since);
      const title = f.friend_name || f.friend_email;
      const sub = [f.friend_email, `Friends since ${formatDateTime(f.since)}`].filter(Boolean).join(' · ');
      const pill = el('span', {
        className: `badge ${eligible ? 'badge-ok' : 'badge-warn'}`,
        textContent: eligible ? '≥ 24 h eligible' : '< 24 h too recent',
      });
      const removeBtn = el('button', { type: 'button', className: 'small btn-danger', textContent: 'Remove' });
      removeBtn.onclick = () => removeFriend(f, removeBtn);

      box.append(el('div', { className: 'item-row' },
        el('div', { className: 'item-meta' },
          el('span', { className: 'item-title', textContent: title }),
          el('span', { className: 'item-sub', textContent: sub })),
        el('div', { className: 'row-actions' }, pill, removeBtn)));
    }
  }

  async function fetchFriends({ append = false } = {}) {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
    if (append && friendsCursor) params.set('cursor', friendsCursor);
    const { data } = await ctx.api('GET', `/v1/friends?${params}`);
    friends = append ? [...friends, ...data.items] : data.items;
    friendsCursor = data.next_cursor;
    renderKpis();
    renderFriends();
  }

  async function fetchRequests({ append = false } = {}) {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
    if (append && requestsCursor) params.set('cursor', requestsCursor);
    const { data } = await ctx.api('GET', `/v1/friends/requests?${params}`);
    requests = append ? [...requests, ...data.items] : data.items;
    requestsCursor = data.next_cursor;
    if (typeof data.daily_sent === 'number') dailySent = data.daily_sent;
    if (typeof data.daily_limit === 'number') dailyLimit = data.daily_limit;
    renderKpis();
    renderRequests();
    renderDailyQuota();
  }

  async function loadAll() {
    notice('');
    try {
      await Promise.all([fetchFriends(), fetchRequests()]);
    } catch (e) {
      if (e instanceof ApiError && e.retryable) {
        retryNotice(e, loadAll);
        return;
      }
      notice(explain(e), 'error');
    }
  }

  async function acceptRequest(requestId, acceptBtn, rejectBtn) {
    acceptBtn.disabled = true;
    rejectBtn.disabled = true;
    notice('');
    try {
      await ctx.api('POST', `/v1/friends/requests/${requestId}:accept`);
      notice('Friend request accepted.', 'info');
      await loadAll();
    } catch (e) {
      notice(explain(e), 'error');
      acceptBtn.disabled = false;
      rejectBtn.disabled = false;
    }
  }

  async function rejectRequest(requestId, senderName, acceptBtn, rejectBtn) {
    const confirmed = await confirmDialog({
      title: 'Reject friend request?',
      message: `Decline the friend request from ${senderName}? They will not be notified.`,
      confirmText: 'Reject request',
      cancelText: 'Keep pending',
      danger: true,
    });
    if (!confirmed) return;
    acceptBtn.disabled = true;
    rejectBtn.disabled = true;
    notice('');
    try {
      await ctx.api('POST', `/v1/friends/requests/${requestId}:reject`);
      notice('Friend request rejected.', 'info');
      await loadAll();
    } catch (e) {
      notice(explain(e), 'error');
      acceptBtn.disabled = false;
      rejectBtn.disabled = false;
    }
  }

  async function removeFriend(friend, btn) {
    const confirmed = await confirmDialog({
      title: 'Remove friend?',
      message: `Remove ${friend.friend_name || friend.friend_email} from your friends list? You will need to wait 24 hours again if you re-add them later.`,
      confirmText: 'Remove friend',
      cancelText: 'Keep friend',
      danger: true,
    });
    if (!confirmed) return;
    btn.disabled = true;
    notice('');
    try {
      await ctx.api('DELETE', `/v1/friends/${friend.friend_id}`);
      notice('Friend removed.', 'info');
      await loadAll();
    } catch (e) {
      notice(explain(e), 'error');
      btn.disabled = false;
    }
  }

  $('invite-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (dailySent >= dailyLimit) return;
    const email = $('invite-email').value.trim();
    if (!email) return;
    const btn = $('invite-submit');
    btn.disabled = true;
    notice('');
    try {
      const { data } = await ctx.api('POST', '/v1/friends/requests', { body: { email } });
      if (typeof data?.daily_sent === 'number') dailySent = data.daily_sent;
      if (typeof data?.daily_limit === 'number') dailyLimit = data.daily_limit;
      $('invite-form').reset();
      // Privacy-safe neutral notice: never discloses if account exists, received, or rejected.
      notice('Request submitted. For privacy, TicketGuard does not confirm whether an account exists, received, or declined it.', 'info');
    } catch (e) {
      if (e instanceof ApiError && e.code === 'daily_request_limit_reached') {
        dailySent = dailyLimit;
      }
      notice(explain(e), 'error');
    } finally {
      renderDailyQuota();
    }
  });

  $('friends-search').addEventListener('input', renderFriends);
  $('refresh').addEventListener('click', loadAll);
  $('friends-more').addEventListener('click', async () => {
    const btn = $('friends-more');
    btn.disabled = true;
    try {
      await fetchFriends({ append: true });
    } catch (e) {
      notice(explain(e), 'error');
    } finally {
      btn.disabled = false;
    }
  });
  $('pending-more').addEventListener('click', async () => {
    const btn = $('pending-more');
    btn.disabled = true;
    try {
      await fetchRequests({ append: true });
    } catch (e) {
      notice(explain(e), 'error');
    } finally {
      btn.disabled = false;
    }
  });

  await loadAll();
}
