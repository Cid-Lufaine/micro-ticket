import { $, currentUser, go, login, renderHeader, showFlash } from './core.js';
import { nextPage, onSubmit } from './forms.js';

// "Create account" (in the page and in the header) keeps the destination page.
const keepNext = () => {
  for (const a of document.querySelectorAll('a[href^="/register.html"]')) a.search = location.search;
};

if (currentUser()) location.replace(nextPage());
keepNext();
renderHeader().then(keepNext);
showFlash();
onSubmit(async () => {
  await login($('email').value, $('password').value);
  go(nextPage());
});
