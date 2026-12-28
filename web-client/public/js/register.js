import { $, authRequest, go, login, renderHeader } from './core.js';
import { nextPage, onSubmit, samePasswords } from './forms.js';

renderHeader(null);
onSubmit(async () => {
  if (!samePasswords()) return;
  const email = $('email').value;
  await authRequest('register', { email, password: $('password').value });
  await login(email, $('password').value);
  go(nextPage(), { text: 'Cuenta creada. Ya puedes hacer fila.', kind: 'info' });
});
