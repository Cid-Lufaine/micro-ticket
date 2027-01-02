// Static-friendly enhancement for queue-full.html (UC07, R8): renders the header/theme and optional demo preview banner.
import { $, notice, renderHeader } from './core.js';

renderHeader();

const params = new URLSearchParams(location.search);
if (params.get('demo') === '1') {
  notice('Demo preview · Simulated HTTP 503 queue_full (Retry-After: 120 s) when waiting + admitted reaches 3× venue capacity (R8).', 'info');
  const retry = document.querySelector('.actions a.button');
  if (retry) {
    retry.href = '/scenarios.html';
    retry.textContent = 'Back to Demo Scenarios';
  }
}
