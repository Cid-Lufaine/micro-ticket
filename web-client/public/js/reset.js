import { $, authRequest, go, notice, renderHeader, resetSession } from './core.js';
import { onSubmit, samePasswords } from './forms.js';

const token = new URLSearchParams(location.search).get('token');
renderHeader(null);
if (!token) notice('El enlace está incompleto. Pide uno nuevo.', 'error');
onSubmit(async () => {
  if (!samePasswords()) return;
  await authRequest('password-reset/confirm', { token, password: $('password').value });
  resetSession({}, { keepAuth: false }); // todas las sesiones terminaron
  go('/login.html', { text: 'Contraseña cambiada. Inicia sesión con la nueva.', kind: 'info' });
});
