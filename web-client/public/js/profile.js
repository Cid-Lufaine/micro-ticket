import {
  $, ApiError, el, emailVerifyKey, explain, formatDateTime, formatMmSs, getVerificationStatus, idVerifyKey, notice,
  renderHeader, retryNotice, sleep, start, writeJsonStorage,
} from './core.js';

const ctx = await start({ needEvent: false });
const role = ctx.user.role;
const EMAIL_KEY = emailVerifyKey(ctx.user.user_id);
const ID_KEY = idVerifyKey(ctx.user.user_id);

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

// --- Dummy Email & 2-Minute ID Verification (client-side simulation; never sent to server) ---

const VERIFY_WAIT_MS = 2 * 60_000;
const DOC_TYPES = [
  ['national_id', 'National ID (INE / Cédula / ID Card)'],
  ['passport', 'Passport'],
  ['drivers_license', "Driver's License"],
];

let verifyTimer = null;
let activeEmailCode = null;

function clearVerifyTimer() {
  if (verifyTimer) {
    clearInterval(verifyTimer);
    verifyTimer = null;
  }
}

function finalizeIdVerification(record) {
  const done = {
    status: 'verified',
    holderName: record.holderName,
    docType: record.docType,
    docLabel: record.docLabel,
    masked: record.masked,
    verifiedAt: new Date().toISOString(),
  };
  writeJsonStorage(ID_KEY, done);
  renderVerificationStatus();
  const st = getVerificationStatus(ctx.user);
  notice(
    !st.backendVerified
      ? 'Demo ID check completed locally. Note: this test account remains unverified in auth-service (R2).'
      : st.readyToBuy
        ? 'Identity & email verified (demo). You can now join queues and purchase tickets!'
        : 'Official ID confirmed (demo). Complete email confirmation above to unlock ticket purchases.',
    'info',
  );
}

function renderVerificationStatus() {
  clearVerifyTimer();

  const panel = $('verify-panel');
  const flag = $('verify-flag');
  const title = $('verify-status-title');
  const pill = $('verify-status-pill');
  const desc = $('verify-status-desc');

  const emailPill = $('email-verify-pill');
  const emailSub = $('email-verify-sub');
  const emailCodeBox = $('email-code-box');
  const sendEmailBtn = $('btn-send-email-code');

  const idPill = $('id-verify-pill');
  const idSub = $('id-verify-sub');
  const timerBox = $('verify-timer-box');
  const countdownEl = $('verify-countdown');
  const progressEl = $('verify-progress');
  const meta = $('verify-meta');
  const verifyBtn = $('btn-verify-id');
  const skipBtn = $('btn-verify-skip');
  const goBuyBtn = $('btn-go-buy');
  const resetBtn = $('btn-verify-reset');

  const st = getVerificationStatus(ctx.user);
  const { emailVerified, emailRecord, idStatus, idRecord, backendVerified, readyToBuy } = st;

  // --- Step 1: Email UI ---
  if (emailVerified) {
    emailPill.className = 'badge badge-ok';
    emailPill.textContent = 'Verified ✓';
    emailSub.textContent = `${ctx.user.email} confirmed on ${formatDateTime(emailRecord.verifiedAt)} (demo).`;
    emailCodeBox.hidden = true;
    sendEmailBtn.hidden = true;
    activeEmailCode = null;
  } else {
    emailPill.className = activeEmailCode ? 'badge badge-accent' : 'badge badge-warn';
    emailPill.textContent = activeEmailCode ? 'Code sent' : 'Pending';
    emailSub.textContent = activeEmailCode
      ? `Enter the 6-digit simulated verification code sent to ${ctx.user.email}.`
      : `Confirm ${ctx.user.email} using a simulated 6-digit verification code.`;
    emailCodeBox.hidden = !activeEmailCode;
    sendEmailBtn.hidden = false;
    sendEmailBtn.textContent = activeEmailCode ? 'Resend demo code' : 'Send verification code (Demo)';
  }

  // --- Step 2: ID UI ---
  timerBox.hidden = true;
  skipBtn.hidden = true;
  if (idStatus === 'verifying' && idRecord) {
    idPill.className = 'badge badge-accent';
    idPill.textContent = 'Verifying';
    idSub.textContent = `Reviewing ${idRecord.docLabel} (${idRecord.masked}) for ${idRecord.holderName}.`;
    timerBox.hidden = false;
    meta.hidden = false;
    meta.textContent = `Submitted ${formatDateTime(new Date(idRecord.startedAt).toISOString())} · 2-minute simulated check`;
    verifyBtn.hidden = true;
    skipBtn.hidden = false;
  } else if (idStatus === 'verified' && idRecord) {
    idPill.className = 'badge badge-ok';
    idPill.textContent = 'Verified ✓';
    idSub.textContent = `Official ID confirmed for ${idRecord.holderName}.`;
    meta.hidden = false;
    meta.textContent = `${idRecord.docLabel} · ${idRecord.masked} · Confirmed ${formatDateTime(idRecord.verifiedAt)}`;
    verifyBtn.hidden = false;
    verifyBtn.textContent = 'Update ID check (Demo)';
  } else {
    idPill.className = 'badge badge-warn';
    idPill.textContent = 'Pending';
    idSub.textContent = 'Confirm your full name and fictional official ID document (2-minute simulated check).';
    meta.hidden = true;
    verifyBtn.hidden = false;
    verifyBtn.textContent = 'Verify with ID (Demo)';
  }

  // --- Overall Banner & Top Flag ---
  panel.classList.remove('is-pending', 'is-verifying', 'is-verified', 'is-unverified');
  resetBtn.hidden = !(emailVerified || idStatus !== 'pending' || activeEmailCode);
  goBuyBtn.hidden = !(role === 'user' && readyToBuy);

  if (!backendVerified) {
    panel.classList.add('is-unverified');
    flag.className = 'badge badge-bad';
    flag.textContent = 'Unverified account (R2)';
    pill.className = 'badge badge-bad';
    pill.textContent = 'Blocked (R2)';
    title.textContent = 'Account unverified in auth-service';
    desc.textContent = 'This demo account is flagged unverified in auth-service and cannot join ticket queues (rule R2). You can still preview both verification steps below.';
  } else if (readyToBuy) {
    panel.classList.add('is-verified');
    flag.className = 'badge badge-ok';
    flag.textContent = role === 'user' ? 'Verified to buy (Demo)' : 'Verified (Demo)';
    pill.className = 'badge badge-ok';
    pill.textContent = 'Complete';
    title.textContent = 'Email & official ID verified (Demo)';
    desc.textContent = role === 'user'
      ? 'Both your email address and official ID are confirmed. You can now join virtual queues and purchase named tickets.'
      : 'Your organizer email and official ID are confirmed for this demo session.';
  } else if (idStatus === 'verifying' && idRecord) {
    panel.classList.add('is-verifying');
    pill.className = 'badge badge-accent';
    pill.textContent = 'In progress';
    title.textContent = 'Verification in progress…';
    desc.textContent = emailVerified
      ? 'Email confirmed. Waiting for the 2-minute simulated ID document check to complete before unlocking purchases.'
      : 'Official ID check is running (2-minute timer). Confirm your email address above while you wait.';
  } else {
    panel.classList.add('is-pending');
    flag.className = 'badge badge-warn';
    flag.textContent = 'Verification required';
    pill.className = 'badge badge-warn';
    pill.textContent = 'Action required';
    title.textContent = role === 'user'
      ? 'Verification required before buying tickets'
      : 'Identity & email verification pending';
    desc.textContent = role === 'user'
      ? 'You cannot join a concert queue or purchase tickets until both your email address and official ID are verified below. (Demo simulation — no data leaves your browser.)'
      : 'Confirm your email address and official ID to display a verified badge in this demo session.';
  }

  // Run live 2-minute timer if ID check is in progress
  if (idStatus === 'verifying' && idRecord) {
    const tick = () => {
      const leftMs = Math.max(0, idRecord.verifyingUntil - Date.now());
      const formatted = formatMmSs(leftMs);
      countdownEl.textContent = formatted;
      flag.className = backendVerified ? 'badge badge-accent' : 'badge badge-bad';
      flag.textContent = backendVerified ? `Verifying ID · ${formatted}` : `Unverified (R2) · ${formatted}`;
      const elapsed = VERIFY_WAIT_MS - leftMs;
      progressEl.style.width = `${Math.min(100, Math.max(0, Math.round((elapsed / VERIFY_WAIT_MS) * 100)))}%`;
      if (leftMs <= 0) {
        clearVerifyTimer();
        finalizeIdVerification(idRecord);
      }
    };
    tick();
    verifyTimer = setInterval(tick, 500);
  }
}

// --- Email Verification Handlers ---

$('btn-send-email-code').addEventListener('click', () => {
  activeEmailCode = String(Math.floor(100000 + Math.random() * 900000));
  $('email-code-preview').textContent = `Simulated inbox (${ctx.user.email}) · Your verification code is: ${activeEmailCode}`;
  $('email-code-input').value = '';
  renderVerificationStatus();
  $('email-code-input').focus();
  notice(`Simulated verification code sent to ${ctx.user.email}: ${activeEmailCode}`, 'info');
});

$('email-code-input').addEventListener('input', () => {
  $('email-code-input').value = $('email-code-input').value.replace(/\D/g, '').slice(0, 6);
});

$('email-code-form').addEventListener('submit', (ev) => {
  ev.preventDefault();
  const entered = $('email-code-input').value.trim();
  if (!activeEmailCode) {
    notice('Send a verification code first.', 'error');
    return;
  }
  if (entered !== activeEmailCode) {
    notice(`Code does not match. Enter the 6-digit demo code shown above (${activeEmailCode}).`, 'error');
    return;
  }
  writeJsonStorage(EMAIL_KEY, { email: ctx.user.email, verifiedAt: new Date().toISOString() });
  activeEmailCode = null;
  renderVerificationStatus();
  const st = getVerificationStatus(ctx.user);
  notice(
    st.readyToBuy
      ? 'Email confirmed! Both email and ID are verified — you can now buy tickets.'
      : 'Email confirmed (demo). Complete Official ID verification below to unlock ticket purchases.',
    'info',
  );
});

// --- Official ID Verification Modal ---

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
  const submitBtn = el('button', { type: 'submit', className: 'primary', textContent: 'Confirm & start 2-min check' });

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
      el('h3', { id: 'tg-verify-title', textContent: 'Verify your official ID (Demo)' }),
      el('span', { className: 'badge badge-soft', textContent: 'Simulated 2-min check · Fictional data only' }))),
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
    submitBtn.textContent = 'Submitting document…';
    await sleep(300);

    const docLabel = DOC_TYPES.find(([val]) => val === docTypeSel.value)?.[1] || 'Official ID';
    const last4 = docNum.slice(-4);
    const now = Date.now();
    writeJsonStorage(ID_KEY, {
      status: 'verifying',
      startedAt: now,
      verifyingUntil: now + VERIFY_WAIT_MS,
      holderName,
      docType: docTypeSel.value,
      docLabel,
      masked: `••••${last4}`,
    });
    renderVerificationStatus();
    close();
    notice('ID submitted for simulated review. Verification countdown started (02:00).', 'info');
  });

  document.body.append(backdrop);
  (currentName ? docNumIn : holderIn).focus();
}

$('btn-verify-id').addEventListener('click', openVerifyModal);
$('btn-verify-skip').addEventListener('click', () => {
  const { idRecord, idStatus } = getVerificationStatus(ctx.user);
  if (idStatus === 'verifying' && idRecord) finalizeIdVerification(idRecord);
});
$('btn-verify-reset').addEventListener('click', () => {
  clearVerifyTimer();
  activeEmailCode = null;
  writeJsonStorage(EMAIL_KEY, null);
  writeJsonStorage(ID_KEY, null);
  renderVerificationStatus();
  notice('Demo email and ID verification reset to pending.', 'info');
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
