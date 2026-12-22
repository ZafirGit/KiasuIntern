// Small helpers shared by every page.
async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && !(o.body instanceof FormData) && typeof o.body !== 'string') {
    o.body = JSON.stringify(o.body);
    o.headers['Content-Type'] = 'application/json';
  }
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) {
    const msg = (data && (data.error || data.detail)) || `Request failed (${r.status})`;
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
  }
  return data;
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

let _toastTimer;
function toast(msg, isErr = false) {
  let t = document.querySelector('.toast');
  if (!t) { t = document.createElement('div'); t.className = 'toast'; document.body.appendChild(t); }
  t.textContent = msg;
  t.classList.toggle('err', !!isErr);
  t.style.display = 'block';
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => (t.style.display = 'none'), isErr ? 7000 : 3500);
}

async function busy(btn, fn) {
  const old = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> ' + old;
  try { return await fn(); }
  catch (e) { toast(e.message, true); }
  finally { btn.disabled = false; btn.innerHTML = old; }
}

// ---- Dates: always shown in Singapore format and time zone ("16 Dec 2026, 3:42 pm")
const SG = { timeZone: 'Asia/Singapore' };
const isDateOnly = s => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s);
function toDate(s) {
  if (!s) return null;
  const d = isDateOnly(s) ? new Date(s + 'T00:00:00+08:00') : new Date(s);
  return isNaN(d) ? null : d;
}
function fmtDate(s) {
  const d = toDate(s); if (!d) return s || '';
  return d.toLocaleDateString('en-SG', { ...SG, day: 'numeric', month: 'short', year: 'numeric' });
}
function fmtTime(s) {
  const d = toDate(s); if (!d) return s || '';
  return d.toLocaleString('en-SG', { ...SG, day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit', hour12: true });
}
function ago(s) {
  const d = toDate(s); if (!d) return '';
  const mins = Math.round((Date.now() - d) / 60000);
  if (isDateOnly(s)) {
    const days = Math.floor((Date.now() - d) / 86400000);
    return days <= 0 ? 'today' : days === 1 ? 'yesterday' : `${days} days ago`;
  }
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const h = Math.floor(mins / 60);
  if (h < 24) return `${h} h ago`;
  const days = Math.floor(h / 24);
  return days === 1 ? 'yesterday' : `${days} days ago`;
}
const daysAgo = ago;
// "16 Dec 2026, 3:42 pm SGT" or, when the source only gives a date, "16 Dec 2026 (no time given)"
function fmtPosted(s) {
  if (!s) return 'Posting date unknown';
  return isDateOnly(s) ? `${fmtDate(s)} <span class="muted">(source gives no time)</span>` : `${fmtTime(s)} SGT`;
}
function fmtPeriod(start, end) {
  if (!start) return '';
  return end ? `${fmtDate(start)} – ${fmtDate(end)}` : `From ${fmtDate(start)}`;
}
// Names for the places postings come from.
const SOURCES = { mycareersfuture: 'MyCareersFuture', internsg: 'INTERNSG', careersgov: 'Careers@Gov', gradsingapore: 'gradsingapore',
  linkedin: 'LinkedIn alert', indeed: 'Indeed alert', jobstreet: 'JobStreet alert', glints: 'Glints alert', nodeflair: 'NodeFlair alert',
  greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', smartrecruiters: 'SmartRecruiters', workday: 'Workday',
  successfactors: 'SuccessFactors', workable: 'Workable', amazon: 'Amazon', manual: 'Added by me',
  linkedin_search: 'LinkedIn search', indeed_search: 'Indeed search', jobstreet_search: 'JobStreet search' };
// Your status for a job. "saved" is the first stage in Job Tracker.
const APP_STATUS = { new: ['est', 'New'], saved: ['todo', 'To apply'], applying: ['todo', 'Applying'], applied: ['kw', 'Applied'],
  assessment: ['warn', 'Assessment'], interview: ['warn', 'Interview'], offer: ['ok', 'Offer'], rejected: ['bad', 'Rejected'],
  withdrawn: ['est', 'Withdrawn'], ignored: ['est', 'Ignored'] };
const TO_APPLY = ['saved', 'applying'];
const statusOptions = (all, cur) => all.map(s => `<option value="${s}" ${s === cur ? 'selected' : ''}>${APP_STATUS[s][1]}</option>`).join('');

// Who applied: an agent or you. `a` is a job from Job Tracker.
const ROBOT = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M9 14h.01M15 14h.01"/></svg>';
const agentLive = a => ['queued', 'running', 'waiting_input', 'waiting_user', 'ready_to_submit'].includes(a.run_status);
function agentBadge(a) {
  if (a.via_agent) return `<span class="pill agent">${ROBOT}Applied with agent</span>`;
  if (agentLive(a)) return `<a class="pill agent" href="/agents#${a.run_id}">${ROBOT}${['queued', 'running'].includes(a.run_status) ? 'Agent applying' : 'Agent needs you'}</a>`;
  return TO_APPLY.includes(a.status) ? '' : '<span class="pill est">Applied manually</span>';
}
const NO_AGENT = "LinkedIn, Indeed and similar job boards don't allow automated visitors. Add the job to your Job Tracker and apply yourself.";
// Put a posting in Job Tracker without starting an agent. Returns its tracker id.
async function trackJob(jobId) { return (await api(`/api/jobs/${jobId}/track`, { method: 'POST' })).application_id; }
async function applyWithAgent(jobId, btn) {
  await busy(btn, async () => {
    const r = await api(`/api/jobs/${jobId}/apply`, { method: 'POST' });
    toast('Agent started'); setTimeout(() => location.href = '/agents#' + r.run_id, 500);
  });
}
const lines = s => (s || '').split('\n').map(x => x.trim()).filter(Boolean);

// Nav badge: agents waiting for you.
async function refreshNavBadge() {
  try {
    const s = await api('/api/status');
    const b = document.getElementById('agents-badge');
    if (b) { b.textContent = s.agents_waiting || ''; b.style.display = s.agents_waiting ? 'inline-block' : 'none'; }
    const db_ = document.getElementById('drafts-badge');
    if (db_) { db_.textContent = s.drafts || ''; db_.style.display = s.drafts ? 'inline-block' : 'none'; }
    const rb = document.getElementById('replies-badge');
    if (rb) { rb.textContent = s.replies || ''; rb.style.display = s.replies ? 'inline-block' : 'none'; }
    const sc = document.getElementById('scrape-indicator');
    if (sc) sc.style.display = s.scrape_running ? 'flex' : 'none';
    const ns = document.getElementById('next-scrape');
    if (ns) ns.innerHTML = s.scrape_running ? '' : (s.next_run ? `Next scrape<br><b>${fmtTime(s.next_run)}</b>` : 'Daily scrape is off');
  } catch (e) {}
}
refreshNavBadge();
setInterval(refreshNavBadge, 5000);
