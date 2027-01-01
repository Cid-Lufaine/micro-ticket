import { $, authRequest, go, login, renderHeader } from './core.js';
import { nextPage, onSubmit, samePasswords, watchPasswordRules } from './forms.js';

renderHeader();
watchPasswordRules();
onSubmit(async () => {
  if (!samePasswords()) return;
  const email = $('email').value;
  await authRequest('register', { email, password: $('password').value });
  await login(email, $('password').value);
  go(nextPage(), { text: 'Account created. You can join the queue now.', kind: 'info' });
});
