import { $, ApiError, explain, notice, renderHeader, retryNotice, start } from './core.js';

const ctx = await start({ needEvent: false });
const isManager = ctx.user.role === 'manager';

$('email').textContent = ctx.user.email;
$('user-id').textContent = ctx.user.user_id;

if (isManager) {
  document.title = 'Artist / Manager Profile — TicketGuard';
  $('profile-title').textContent = 'Artist / Manager Profile';
  $('role-badge').textContent = 'Artist / Manager';
  $('profile-desc').textContent = 'Manage your artist, band, or concert organizer details. Artist/Manager accounts are kept separate from regular user profiles and friend lists.';
  $('name-label').textContent = 'Artist / Band / Organizer name';
  $('name').placeholder = 'Band, artist, or promoter name';
  const link = $('secondary-link');
  link.href = '/manager.html';
  link.textContent = 'Manager Console';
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
    notice(isManager ? 'Artist / Manager profile updated.' : 'Profile updated.', 'info');
  } catch (e) {
    notice(explain(e), 'error');
  } finally {
    btn.disabled = false;
  }
});

await load();
