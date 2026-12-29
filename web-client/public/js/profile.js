import { $, ApiError, explain, notice, renderHeader, retryNotice, start } from './core.js';

const ctx = await start({ needEvent: false });
const role = ctx.user.role;

$('email').textContent = ctx.user.email;
$('user-id').textContent = ctx.user.user_id;

if (role === 'artist') {
  document.title = 'Artist Profile — TicketGuard';
  $('profile-title').textContent = 'Artist Profile';
  $('role-badge').textContent = 'Artist';
  $('profile-desc').textContent = 'Manage your band or artist profile for offering concerts. Artist accounts cannot buy tickets or use friend lists.';
  $('name-label').textContent = 'Band / Artist name';
  $('name').placeholder = 'Band or artist name';
  const link = $('secondary-link');
  link.href = '/manager.html';
  link.textContent = 'Offer Concerts';
} else if (role === 'manager') {
  document.title = 'Manager Profile — TicketGuard';
  $('profile-title').textContent = 'Manager Profile';
  $('role-badge').textContent = 'Manager';
  $('profile-desc').textContent = 'Manage your event administrator contact details. Manager accounts administer events only and cannot buy tickets or use friend lists.';
  $('name-label').textContent = 'Manager / Organization name';
  $('name').placeholder = 'Manager or organization name';
  const link = $('secondary-link');
  link.href = '/manager.html';
  link.textContent = 'Admin Console';
} else {
  $('role-badge').textContent = 'User';
}

async function load() {
  try {
    const { data } = await ctx.api('GET', '/v1/profile/me');
    $('name').value = data.name || '';
    $('phone').value = data.phone || '';
    $('city').value = data.city || '';
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      retryNotice(e, load);
      return;
    }
    if (e instanceof ApiError && e.retryable) {
      retryNotice(e, load);
      return;
    }
    notice(explain(e), 'error');
  }
}

$('profile-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const btn = $('save');
  btn.disabled = true;
  notice('');
  const clean = (id) => $(id).value.trim() || null;
  try {
    const { data } = await ctx.api('PATCH', '/v1/profile/me', {
      body: { name: clean('name'), phone: clean('phone'), city: clean('city') },
    });
    const displayName = data.name || data.email.split('@')[0];
    renderHeader(displayName);
    notice(role === 'artist' ? 'Artist profile updated.' : role === 'manager' ? 'Manager profile updated.' : 'Profile updated.', 'info');
  } catch (e) {
    notice(explain(e), 'error');
  } finally {
    btn.disabled = false;
  }
});

await load();
