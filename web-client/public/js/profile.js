import { $, ApiError, explain, notice, renderHeader, retryNotice, start } from './core.js';

const ctx = await start({ needEvent: false });

$('email').textContent = ctx.user.email;
$('user-id').textContent = ctx.user.user_id;
$('role-badge').textContent = ctx.user.role;

if (ctx.user.role === 'manager') {
  const link = $('secondary-link');
  link.href = '/manager.html';
  link.textContent = 'Manager console';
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
    notice('Profile updated.', 'info');
  } catch (e) {
    notice(explain(e), 'error');
  } finally {
    btn.disabled = false;
  }
});

await load();
