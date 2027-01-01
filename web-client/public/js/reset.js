import { $, authRequest, go, notice, renderHeader, resetSession } from './core.js';
import { onSubmit, samePasswords, watchPasswordRules } from './forms.js';

const token = new URLSearchParams(location.search).get('token');
renderHeader();
watchPasswordRules();
if (!token) notice('The link is incomplete. Ask for a new one.', 'error');
onSubmit(async () => {
  if (!samePasswords()) return;
  await authRequest('password-reset/confirm', { token, password: $('password').value });
  resetSession({}, { keepAuth: false }); // every session ended
  go('/login.html', { text: 'Password changed. Log in with the new one.', kind: 'info' });
});
