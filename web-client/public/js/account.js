import { $, ApiError, currentUser, login, logout, notice, start } from './core.js';
import { onSubmit, samePasswords, watchPasswordRules } from './forms.js';

const ctx = await start({ needEvent: false });
const role = ctx.user.role;
const roleLabel = role === 'artist' ? 'Artist' : role === 'manager' ? 'Manager' : 'User';
$('email').textContent = ctx.user.email;
$('role').textContent = role !== 'user' ? `(${roleLabel})` : '';
$('role-badge').textContent = roleLabel;
$('logout').onclick = logout;
watchPasswordRules();

onSubmit(async () => {
  if (!samePasswords()) return;
  const password = $('password').value;
  try {
    // Route of auth with an access token: requested with the current session.
    await ctx.api('POST', '/v1/auth/password', { body: { current_password: $('current').value, password } });
  } catch (e) {
    if (e instanceof ApiError && e.code === 'invalid_credentials') {
      notice('The current password is not correct.', 'error');
      return;
    }
    throw e;
  }
  // The change closes every session; this tab logs in again with the new password.
  await login(currentUser().email, password);
  $('form').reset();
  notice('Password changed.', 'info');
});
