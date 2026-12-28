import { $, currentUser, go, loadDemo, login, renderHeader, showFlash } from './core.js';
import { nextPage, onSubmit } from './forms.js';

// "Crear cuenta" (en la página y en la cabecera) conserva la página de destino.
const keepNext = () => {
  for (const a of document.querySelectorAll('a[href^="/register.html"]')) a.search = location.search;
};

if (currentUser()) location.replace(nextPage());
keepNext();
loadDemo().then(renderHeader, () => renderHeader(null)).then(keepNext);
showFlash();
onSubmit(async () => {
  await login($('email').value, $('password').value);
  go(nextPage());
});
