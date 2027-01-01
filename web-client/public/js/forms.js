// Account forms: sent with the button disabled, password policy enforced, and errors shown in the notice.
import { $, ApiError, el, explain, notice } from './core.js';

const PASSWORD_RULES = [
  ['10+ characters', (v) => v.length >= 10 && v.length <= 128],
  ['1 uppercase', (v) => /\p{Lu}/u.test(v)],
  ['1 number', (v) => /\d/.test(v)],
  ['1 special char', (v) => /[^\p{L}\p{N}\s]/u.test(v)],
];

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

export function validPassword(value = $('password').value) {
  const ok = PASSWORD_RULES.every(([, test]) => test(value));
  if (ok) return true;
  notice('Password must be at least 10 characters and include at least 1 uppercase letter, 1 number, and 1 special character.', 'error');
  return false;
}

export function samePasswords() {
  if (!validPassword()) return false;
  if ($('password').value === $('confirm').value) return true;
  notice('The passwords do not match.', 'error');
  return false;
}

/** Live visual checklist under #password when #pw-rules exists. */
export function watchPasswordRules() {
  const input = $('password');
  const box = $('pw-rules');
  if (!input || !box) return;
  const items = PASSWORD_RULES.map(([label, test]) => {
    const li = el('li', { className: 'pw-rule', textContent: label });
    return { li, test };
  });
  box.replaceChildren(...items.map((x) => x.li));
  const update = () => {
    const v = input.value;
    for (const { li, test } of items) li.classList.toggle('met', Boolean(v) && test(v));
  };
  input.addEventListener('input', update);
  $('form')?.addEventListener('reset', () => requestAnimationFrame(update));
  update();
}
