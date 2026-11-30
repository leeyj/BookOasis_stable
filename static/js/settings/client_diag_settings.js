// client_diag_settings.js - "viewer diagnostic log" switch in Settings > General (admin only, 3.2.3).
// The buttons act on their own (POST /api/admin/client-diag); they are not part of the tab's [save].

function setStatus(st) {
  const el = document.getElementById('client-diag-status');
  if (!el) return;
  if (!st || !st.enabled) {
    el.textContent = i18n.t('settings.gen_client_diag_status_off');
    el.style.color = 'var(--app-text-secondary)';
    return;
  }
  const mins = Math.max(1, Math.round((st.remaining_sec || 0) / 60));
  const remaining = mins >= 120
    ? i18n.t('settings.gen_client_diag_hours', { n: Math.round(mins / 60) })
    : i18n.t('settings.gen_client_diag_minutes', { n: mins });
  el.textContent = i18n.t('settings.gen_client_diag_status_on', { remaining });
  el.style.color = '#34d399';
}

async function callClientDiag(method, body) {
  const res = await fetch('/api/admin/client-diag', {
    method,
    headers: method === 'POST' ? { 'Content-Type': 'application/json' } : {},
    body: method === 'POST' ? JSON.stringify(body) : undefined,
    credentials: 'same-origin',
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.success) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

export async function loadClientDiagState() {
  if (!document.getElementById('client-diag-status')) return;
  try {
    setStatus(await callClientDiag('GET'));
  } catch (e) {
    setStatus(null);
  }
}

async function changeClientDiag(off) {
  const hoursEl = document.getElementById('client-diag-hours');
  const hours = parseInt(hoursEl ? hoursEl.value : '24', 10) || 24;
  try {
    const st = await callClientDiag('POST', off ? { off: true } : { hours });
    setStatus(st);
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t(off ? 'settings.gen_client_diag_turned_off' : 'settings.gen_client_diag_turned_on'), 'success');
    }
  } catch (e) {
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('settings.gen_client_diag_fail', { error: e.message || e }), 'error');
    }
  }
}

export function initClientDiagDelegation() {
  if (window.__clientDiagDelegationBound) return;
  window.__clientDiagDelegationBound = true;
  document.addEventListener('click', (event) => {
    const target = event && event.target && typeof event.target.closest === 'function'
      ? event.target.closest('[data-role="client-diag-on"], [data-role="client-diag-off"]')
      : null;
    if (!target) return;
    event.preventDefault();
    changeClientDiag(target.getAttribute('data-role') === 'client-diag-off');
  }, true);
}
