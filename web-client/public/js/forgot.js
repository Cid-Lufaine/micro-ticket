import { $, authRequest, renderHeader, show } from './core.js';
import { onSubmit } from './forms.js';

renderHeader(null);
onSubmit(async () => {
  await authRequest('password-reset', { email: $('email').value });
  show('form', false);
  show('sent');
});
