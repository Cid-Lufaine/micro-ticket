import { $, ApiError, currentUser, login, notice, start } from './core.js';
import { onSubmit, samePasswords } from './forms.js';

const ctx = await start({ needEvent: false });
$('email').textContent = ctx.user.email;
$('role').textContent = ctx.user.role === 'manager' ? '(manager)' : '';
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
