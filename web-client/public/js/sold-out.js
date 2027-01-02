// End of the queue when the last ticket is sold (IMP-53). It goes back to the shop after one minute: a browser does
// not let a page close a tab that the page did not open.
import { $, countdown, notice, renderHeader, resetSession, serverNow, start } from './core.js';

const CLOSE_AFTER_MS = 60_000;
const params = new URLSearchParams(location.search);

if (params.get('demo') === '1') {
  renderHeader();
  $('event').textContent = params.get('event') || 'World Tour — Mexico City Stadium (Demo)';
  notice('Demo preview · Simulated Rule R19 (event.sold_out / HTTP 409 sold_out). Queue emptied and auto-closing in 1 minute.', 'info');
  const closeDemo = () => { location.assign('/scenarios.html'); };
  $('close').textContent = 'Back to Demo Scenarios';
  $('close').onclick = closeDemo;
  countdown($('timer'), new Date(serverNow() + CLOSE_AFTER_MS).toISOString(), closeDemo);
} else {
  const ctx = await start();
  $('event').textContent = ctx.event.name;

  function close() {
    resetSession();
    location.replace('/');
  }

  $('close').onclick = close;
  countdown($('timer'), new Date(serverNow() + CLOSE_AFTER_MS).toISOString(), close);
}
