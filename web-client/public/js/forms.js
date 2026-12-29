// Account forms: sent with the button disabled, and errors shown in the notice.
import { $, ApiError, explain, notice } from './core.js';

/** Only paths of this site: avoids redirecting to another domain with ?next=. */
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
      const wait = err.status === 429 && err.retryAfter ? ` Wait ${err.retryAfter} s.` : '';
      notice(explain(err) + wait, 'error');
    } finally {
      button.disabled = false;
    }
  };
}

export function samePasswords() {
  if ($('password').value === $('confirm').value) return true;
  notice('The passwords do not match.', 'error');
  return false;
}
