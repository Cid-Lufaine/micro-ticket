import { $, ApiError, el, explain, formatDateTime, notice, renderHeader, retryNotice, sleep, start } from './core.js';

const ctx = await start({ needEvent: false });
const role = ctx.user.role;
const VERIFY_KEY = `ticketguard-id-verify:${ctx.user.user_id}`;

$('email').textContent = ctx.user.email;
$('user-id').textContent = ctx.user.user_id;

if (role === 'artist') {
  document.title = 'Artist Profile — TicketGuard';
  $('profile-title').textContent = 'Artist Profile';
  $('role-badge').textContent = 'Artist';
  $('profile-desc').textContent = 'Manage your band or artist profile for offering concerts. Artist accounts cannot buy tickets or use friend lists.';
  $('name-label').textContent = 'Band / Artist name';
  $('name').placeholder = 'Band or artist name';
  const link = $('secondary-link');
  link.href = '/manager.html';
  link.textContent = 'Offer Concerts';
} else if (role === 'manager') {
  document.title = 'Manager Profile — TicketGuard';
  $('profile-title').textContent = 'Manager Profile';
  $('role-badge').textContent = 'Manager';
  $('profile-desc').textContent = 'Manage your event administrator contact details. Manager accounts administer events only and cannot buy tickets or use friend lists.';
  $('name-label').textContent = 'Manager / Organization name';
  $('name').placeholder = 'Manager or organization name';
  const link = $('secondary-link');
  link.href = '/manager.html';
  link.textContent = 'Admin Console';
} else {
  $('role-badge').textContent = 'User';
}

// --- Dummy ID Verification (simulated client-side check; never sent or stored on server) ---

const DOC_TYPES = [
  ['national_id', 'National ID (INE / Cédula / ID Card)'],
  ['passport', 'Passport'],
  ['drivers_license', "Driver's License"],
];

function readDemoVerification() {
  try {
    const raw = localStorage.getItem(VERIFY_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeDemoVerification(record) {
  try {
    if (record) localStorage.setItem(VERIFY_KEY, JSON.stringify(record));
    else localStorage.removeItem(VERIFY_KEY);
  } catch { /* ignore storage errors */ }
}

function renderVerificationStatus() {
  const panel = $('verify-panel');
  const flag = $('verify-flag');
  const title = $('verify-status-title');
  const pill = $('verify-status-pill');
  const desc = $('verify-status-desc');
  const meta = $('verify-meta');
  const verifyBtn = $('btn-verify-id');
  const resetBtn = $('btn-verify-reset');

  const record = readDemoVerification();
  const accountVerified = ctx.user.verified === true;

  panel.classList.remove('is-pending', 'is-verified', 'is-unverified');

  if (!accountVerified) {
    panel.classList.add('is-unverified');
    flag.className = 'badge badge-bad';
    flag.textContent = 'Unverified account (R2)';
    pill.className = 'badge badge-bad';
    pill.textContent = 'Action required';
    title.textContent = 'Account verification required';
    desc.textContent = 'This account is not verified in auth-service and cannot join ticket queues (rule R2). You can still preview the simulated ID confirmation flow below.';
    meta.hidden = !record;
    if (record) {
      meta.textContent = `Demo ID check previewed: ${record.docLabel} (${record.masked}) on ${formatDateTime(record.verifiedAt)} · Backend R2 demo flag stays unverified.`;
    }
    verifyBtn.textContent = record ? 'Preview ID check again (Demo)' : 'Verify with ID (Demo)';
    resetBtn.hidden = !record;
    return;
  }

  if (record) {
    panel.classList.add('is-verified');
    flag.className = 'badge badge-ok';
    flag.textContent = 'ID verified (Demo)';
    pill.className = 'badge badge-ok';
    pill.textContent = 'Verified';
    title.textContent = 'Identity confirmed (Demo)';
    desc.textContent = 'Your profile information has been confirmed in this demo session. Present your official ID at the venue entrance along with your named ticket.';
    meta.hidden = false;
    meta.textContent = `${record.docLabel} · ${record.masked} · Holder: ${record.holderName} · Confirmed ${formatDateTime(record.verifiedAt)}`;
    verifyBtn.textContent = 'Update ID check (Demo)';
    resetBtn.hidden = false;
  } else {
    panel.classList.add('is-pending');
    flag.className = 'badge badge-warn';
    flag.textContent = 'ID verification required';
    pill.className = 'badge badge-warn';
    pill.textContent = 'Pending';
    title.textContent = 'Note: identity verification required';
    desc.textContent = role === 'user'
      ? 'TicketGuard issues named, non-transferable tickets. Please confirm your full name and official ID so your profile is verified before attending an event. (Demo only — no document data is sent or stored.)'
      : 'Confirm your identity details with an official ID to display a verified organizer badge in this demo session. (Demo only — no document data is sent or stored.)';
    meta.hidden = true;
    verifyBtn.textContent = 'Verify with ID (Demo)';
    resetBtn.hidden = true;
  }
}

function openVerifyModal() {
  const prev = document.getElementById('tg-verify-backdrop');
  if (prev) prev.remove();

  const currentName = ($('name').value || ctx.user.name || '').trim();
  const holderIn = el('input', {
    id: 'verify-holder-name',
    type: 'text',
    maxLength: 60,
    required: true,
    value: currentName,
    placeholder: 'Full legal name as on ID',
    autocomplete: 'off',
  });
  const docTypeSel = el('select', { id: 'verify-doc-type', required: true },
    ...DOC_TYPES.map(([val, label]) => el('option', { value: val, textContent: label })));
  const docNumIn = el('input', {
    id: 'verify-doc-number',
    type: 'text',
    maxLength: 20,
    required: true,
    placeholder: 'e.g. INE-84920194 (fictional)',
    autocomplete: 'off',
  });
  const fileIn = el('input', {
    id: 'verify-doc-file',
    type: 'file',
    accept: 'image/*,.pdf',
  });
  const fileHint = el('p', {
    className: 'field-hint',
    textContent: 'Optional simulated upload — the file never leaves your browser.',
  });
  const consentIn = el('input', { id: 'verify-consent', type: 'checkbox', required: true });
  const errBox = el('p', { className: 'verify-modal-error', hidden: true });

  docNumIn.addEventListener('input', () => {
    docNumIn.value = docNumIn.value.toUpperCase().replace(/[^A-Z0-9-]/g, '').slice(0, 20);
  });
  fileIn.addEventListener('change', () => {
    const f = fileIn.files?.[0];
    fileHint.textContent = f
      ? `Selected (local preview only): ${f.name} — never uploaded.`
      : 'Optional simulated upload — the file never leaves your browser.';
  });

  const cancelBtn = el('button', { type: 'button', textContent: 'Cancel' });
  const submitBtn = el('button', { type: 'submit', className: 'primary', textContent: 'Confirm & verify (Demo)' });

  const form = el('form', { className: 'stack', noValidate: true },
    el('div', {},
      el('label', { htmlFor: 'verify-holder-name', textContent: 'Full name on ID' }),
      holderIn),
    el('div', {},
      el('label', { htmlFor: 'verify-doc-type', textContent: 'Official document type' }),
      docTypeSel),
    el('div', {},
      el('label', { htmlFor: 'verify-doc-number', textContent: 'Document ID number (fictional)' }),
      docNumIn),
    el('div', {},
      el('label', { htmlFor: 'verify-doc-file', textContent: 'ID photo / scan (optional demo)' }),
      fileIn,
      fileHint),
    el('label', { className: 'verify-check-row' },
      consentIn,
      el('span', { textContent: 'I confirm that my profile information matches my official ID (simulated check).' })),
    errBox,
    el('div', { className: 'tg-modal-actions' }, cancelBtn, submitBtn));

  const modal = el('div', {
    className: 'tg-modal tg-modal--wide',
    role: 'dialog',
    ariaModal: 'true',
    ariaLabelledby: 'tg-verify-title',
  },
  el('div', { className: 'tg-modal-head' },
    el('span', { className: 'tg-modal-icon', ariaHidden: 'true', textContent: 'ID' }),
    el('div', {},
      el('h3', { id: 'tg-verify-title', textContent: 'Verify your identity (Demo)' }),
      el('span', { className: 'badge badge-soft', textContent: 'Simulated · Fictional data only' }))),
  el('p', {
    className: 'tg-modal-body',
    textContent: 'Confirm your identity details for TicketGuard named tickets. Nothing entered here is sent to any server or stored externally.',
  }),
  form);

  const backdrop = el('div', { id: 'tg-verify-backdrop', className: 'tg-modal-backdrop' }, modal);

  const close = () => {
    document.removeEventListener('keydown', onKey);
    backdrop.remove();
  };
  const onKey = (ev) => {
    if (ev.key === 'Escape') {
      ev.preventDefault();
      close();
    }
  };

  cancelBtn.onclick = close;
  backdrop.onclick = (ev) => { if (ev.target === backdrop) close(); };
  document.addEventListener('keydown', onKey);

  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const holderName = holderIn.value.trim();
    const docNum = docNumIn.value.trim();
    let msg = '';
    if (holderName.length < 2) msg = 'Enter your full name as shown on your ID.';
    else if (docNum.replace(/-/g, '').length < 6) msg = 'Enter at least 6 alphanumeric characters for the fictional ID number.';
    else if (!consentIn.checked) msg = 'Confirm the verification checkbox to continue.';
    if (msg) {
      errBox.textContent = msg;
      errBox.hidden = false;
      return;
    }
    errBox.hidden = true;
    submitBtn.disabled = true;
    cancelBtn.disabled = true;
    submitBtn.textContent = 'Verifying document…';
    await sleep(450);

    const docLabel = DOC_TYPES.find(([val]) => val === docTypeSel.value)?.[1] || 'Official ID';
    const last4 = docNum.slice(-4);
    writeDemoVerification({
      holderName,
      docType: docTypeSel.value,
      docLabel,
      masked: `••••${last4}`,
      verifiedAt: new Date().toISOString(),
    });
    renderVerificationStatus();
    close();
    notice(
      ctx.user.verified
        ? 'Identity confirmed (demo). Your profile is now marked as verified.'
        : 'Demo ID check completed locally. Note: this test account remains unverified in auth-service (R2).',
      'info',
    );
  });

  document.body.append(backdrop);
  (currentName ? docNumIn : holderIn).focus();
}

$('btn-verify-id').addEventListener('click', openVerifyModal);
$('btn-verify-reset').addEventListener('click', () => {
  writeDemoVerification(null);
  renderVerificationStatus();
  notice('Demo identity verification status reset to pending.', 'info');
});

async function load() {
  try {
    const { data } = await ctx.api('GET', '/v1/profile/me');
    $('name').value = data.name || '';
    $('phone').value = data.phone || '';
    $('city').value = data.city || '';
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      retryNotice(e, load);
      return;
    }
    if (e instanceof ApiError && e.retryable) {
      retryNotice(e, load);
      return;
    }
    notice(explain(e), 'error');
  }
}

$('profile-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const btn = $('save');
  btn.disabled = true;
  notice('');
  const clean = (id) => $(id).value.trim() || null;
  try {
    const { data } = await ctx.api('PATCH', '/v1/profile/me', {
      body: { name: clean('name'), phone: clean('phone'), city: clean('city') },
    });
    const displayName = data.name || data.email.split('@')[0];
    renderHeader(displayName);
    notice(role === 'artist' ? 'Artist profile updated.' : role === 'manager' ? 'Manager profile updated.' : 'Profile updated.', 'info');
  } catch (e) {
    notice(explain(e), 'error');
  } finally {
    btn.disabled = false;
  }
});

renderVerificationStatus();
await load();
