// End of the queue when the last ticket is sold (IMP-53). It goes back to the shop after one minute: a browser does
// not let a page close a tab that the page did not open.
import { $, countdown, resetSession, serverNow, start } from './core.js';

const CLOSE_AFTER_MS = 60_000;

const ctx = await start();
$('event').textContent = ctx.event.name;

function close() {
  resetSession();
  location.replace('/');
}

$('close').onclick = close;
countdown($('timer'), new Date(serverNow() + CLOSE_AFTER_MS).toISOString(), close);
