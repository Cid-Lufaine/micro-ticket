// Formularios de cuenta: envío con el botón deshabilitado y errores en el aviso.
import { $, ApiError, explain, notice } from './core.js';

/** Solo rutas de este sitio: evita redirigir a otro dominio con ?next=. */
export function nextPage(fallback = '/') {
  const next = new URLSearchParams(location.search).get('next') || '';
  return next.startsWith('/') && !next.startsWith('//') ? next : fallback;
}

export function onSubmit(handler) {
  $('form').onsubmit = async (e) => {
    e.preventDefault();
    const button = $('submit');
    button.disabled = true;
    notice('');
    try {
      await handler();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      const wait = err.status === 429 && err.retryAfter ? ` Espera ${err.retryAfter} s.` : '';
      notice(explain(err) + wait, 'error');
    } finally {
      button.disabled = false;
    }
  };
}

export function samePasswords() {
  if ($('password').value === $('confirm').value) return true;
  notice('Las contraseñas no coinciden.', 'error');
  return false;
}
