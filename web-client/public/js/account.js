import { $, ApiError, currentUser, login, notice, start } from './core.js';
import { onSubmit, samePasswords } from './forms.js';

const ctx = await start({ needEvent: false });
$('email').textContent = ctx.user.email;
$('role').textContent = ctx.user.role === 'manager' ? '(gerente)' : '';
onSubmit(async () => {
  if (!samePasswords()) return;
  const password = $('password').value;
  try {
    // Ruta de auth con access token: se pide con la sesión vigente.
    await ctx.api('POST', '/v1/auth/password', { body: { current_password: $('current').value, password } });
  } catch (e) {
    if (e instanceof ApiError && e.code === 'invalid_credentials') {
      notice('La contraseña actual no es correcta.', 'error');
      return;
    }
    throw e;
  }
  // El cambio cierra todas las sesiones; esta pestaña vuelve a entrar con la nueva.
  await login(currentUser().email, password);
  $('form').reset();
  notice('Contraseña cambiada.', 'info');
});
