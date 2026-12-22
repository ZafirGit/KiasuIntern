// Recruiter contacts and outreach emails. Used by the Recruiters and Emails pages and inside each job in Job Tracker.

const Contacts = {
  jobId: null, list: [],
  onDraft: e => { location.href = '/emails#' + e.id; },
  onLoad: () => {},
  SRC: { posting: 'In the job posting', company_site: 'Company website', web_search: 'Web search', manual: 'Added by you',
         email_pattern_guess: 'Guessed email format' },

  async load() {
    const [list, links] = await Promise.all([api('/api/contacts?job_id=' + this.jobId), api(`/api/jobs/${this.jobId}/search_links`)]);
    this.list = list;
    document.getElementById('contacts-n').textContent = list.length ? `${list.length} contact${list.length > 1 ? 's' : ''}` : '';
    document.getElementById('contacts-links').innerHTML = links.map(l =>
      `<div style="padding:4px 0"><a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.label)} ↗</a></div>`).join('');
    document.getElementById('contacts-list').innerHTML = list.length ? list.map(c => this.card(c)).join('')
      : '<div class="empty">No contacts yet. Press <b>Find contacts</b>, or add one by hand.</div>';
    this.onLoad(list);
  },
  card(c) {
    const conf = { high: 'ok', medium: 'kw', low: 'est' }[c.confidence] || 'est';
    const guess = c.source_kind === 'email_pattern_guess';
    const web = u => /^https?:/i.test(u || '');
    return `<div class="req" style="${guess ? 'border-color:var(--warn-line)' : ''}">
      <div class="row">
        <div class="grow"><b>${esc(c.name || '(no name)')}</b> <span class="muted">${esc(c.title || '')}</span></div>
        <span class="pill ${conf}">${esc(c.confidence || '')} confidence</span>
      </div>
      <div class="meta" style="margin-top:6px">
        ${c.email ? `<span class="mi">✉️ <a href="mailto:${esc(c.email)}">${esc(c.email)}</a>${guess ? ' <span class="pill warn">unverified guess</span>' : ''}</span>` : ''}
        ${web(c.linkedin_url) ? `<span class="mi">🔗 <a href="${esc(c.linkedin_url)}" target="_blank" rel="noopener">LinkedIn profile ↗</a></span>` : ''}
        <span class="mi muted">Source: ${esc(this.SRC[c.source_kind] || c.source_kind)}${web(c.source_url) ? ` · <a href="${esc(c.source_url)}" target="_blank" rel="noopener">view</a>` : ''}</span>
      </div>
      ${c.notes ? `<div class="muted small" style="margin-top:6px">${esc(c.notes)}</div>` : ''}
      <div class="row" style="margin-top:8px;gap:6px">
        <button class="sm primary" onclick="Contacts.draft(${c.id}, this)">Draft email to ${c.name ? esc(c.name.split(' ')[0]) : 'this contact'}</button>
        <button class="sm" onclick="Contacts.editEmail(${c.id})">Edit email</button>
        <button class="sm danger" onclick="Contacts.del(${c.id})">Remove</button>
      </div></div>`;
  },
  async find(btn) {
    await busy(btn, async () => {
      toast('Searching public sources… this can take 20–60 seconds');
      const r = await api(`/api/jobs/${this.jobId}/find_contacts`, { method: 'POST' });
      const el = document.getElementById('find-log');
      el.style.display = '';
      el.innerHTML = `<b>Found ${r.found} contact(s), ${r.saved} new.</b><br>` + r.log.map(esc).join('<br>');
      await this.load();
    });
  },
  async draft(cid, btn) {
    await busy(btn, async () => {
      toast('Writing a draft with Gemini…');
      this.onDraft(await api('/api/emails/draft', { method: 'POST', body: { job_id: this.jobId, contact_id: cid } }));
    });
  },
  async editEmail(cid) {
    const v = prompt('Email address for this contact:', (this.list.find(c => c.id === cid) || {}).email || '');
    if (v === null) return;
    await api('/api/contacts/' + cid, { method: 'PUT', body: { email: v.trim() } }); this.load();
  },
  async del(cid) { await api('/api/contacts/' + cid, { method: 'DELETE' }); this.load(); },
  async addManual(btn) {
    const v = id => document.getElementById(id).value.trim();
    await busy(btn, async () => {
      await api('/api/contacts', { method: 'POST', body: { job_id: this.jobId, name: v('m-name'),
        title: v('m-title'), email: v('m-email'), linkedin_url: v('m-li'), notes: v('m-notes') } });
      ['m-name', 'm-title', 'm-email', 'm-li', 'm-notes'].forEach(i => document.getElementById(i).value = '');
      toast('Contact added'); await this.load();
    });
  },
};

const Emails = {
  sel: null, cur: null, status: {},
  jobId: null,  // set: only this job's emails
  onSelect: () => {}, onList: () => {},
  ST: { draft: ['kw', 'Draft'], sent: ['ok', 'Sent'], failed: ['bad', 'Failed'], opened_in_mail_app: ['warn', 'Opened in Gmail'] },

  async init() {
    this.status = await api('/api/outreach/status');
    document.getElementById('send-mode').innerHTML = this.status.smtp_configured
      ? `Send button sends from <b>${esc(this.status.smtp_user)}</b>.`
      : 'In-app sending is off, so you send approved drafts from Gmail (one click). To send from here, add SMTP details to .env.';
    await this.loadList();
  },
  contactOptions(cs) {
    const el = document.getElementById('contact'), old = el.value;
    el.innerHTML = '<option value="">Hiring team (no contact)</option>' +
      cs.map(c => `<option value="${c.id}">${esc(c.name || c.email || 'Contact')}${c.title ? ' · ' + esc(c.title.slice(0, 40)) : ''}${c.email ? '' : ' (no email)'}</option>`).join('');
    if (cs.some(c => String(c.id) === old)) el.value = old;
  },
  async loadList() {
    const list = await api('/api/emails' + (this.jobId ? '?job_id=' + this.jobId : ''));
    if (!this.sel && list.length) this.sel = list[0].id;
    document.getElementById('email-list').innerHTML = list.length ? list.map(e => {
      const [c, l] = this.ST[e.status] || ['est', e.status];
      return `<div class="run ${e.id === this.sel ? 'sel' : ''}" onclick="Emails.pick(${e.id})">
        <div class="row"><b class="grow">${esc(this.jobId ? (e.to_name || e.to_email || 'Hiring team') : e.company || '')}</b><span class="pill ${c}">${l}</span></div>
        <div class="small">${esc(e.subject || '(no subject)')}</div>
        <div class="muted small">${this.jobId ? (e.status === 'sent' ? 'Sent ' + fmtTime(e.sent_at) : 'Edited ' + fmtTime(e.updated_at))
          : `To ${esc(e.to_name || e.to_email || '—')} · ${fmtTime(e.updated_at)}`}</div></div>`;
    }).join('') : '<div class="panel empty">No emails yet.</div>';
    this.onList(list);
    if (this.sel) await this.loadEditor();
  },
  async pick(id) { this.sel = id; this.onSelect(id); await this.loadList(); },

  async loadEditor() {
    const cur = this.cur = await api('/api/emails/' + this.sel);
    const sent = cur.status === 'sent', smtp = this.status.smtp_configured;
    const [c, l] = this.ST[cur.status] || ['est', cur.status];
    document.getElementById('email-editor').innerHTML = `<div class="panel">
      <div class="row"><div class="grow"><div class="muted small">${esc(cur.company || '')} · ${esc(cur.job_title || '')}</div></div>
        <span class="pill ${c}">${l}</span></div>
      ${cur.error && cur.status === 'failed' ? `<div class="callout" style="margin-top:10px">${esc(cur.error)}</div>` : ''}
      ${sent ? `<div class="callout info" style="margin-top:10px">Sent ${fmtTime(cur.sent_at)} SGT.</div>` : ''}
      <div class="grid2" style="margin-top:10px">
        <label class="f">To (email)<input type="email" id="e-to" value="${esc(cur.to_email || '')}" ${sent ? 'disabled' : ''}></label>
        <label class="f">Recipient name<input type="text" id="e-name" value="${esc(cur.to_name || '')}" ${sent ? 'disabled' : ''}></label>
      </div>
      <label class="f" style="margin-top:10px">Subject<input type="text" id="e-subj" value="${esc(cur.subject || '')}" ${sent ? 'disabled' : ''}></label>
      <label class="f" style="margin-top:10px">Message<textarea id="e-body" style="min-height:320px;line-height:1.6" ${sent ? 'disabled' : ''}>${esc(cur.body || '')}</textarea></label>
      <div class="row" style="margin-top:8px"><span class="muted small" id="wc"></span></div>
      ${sent ? '' : `
      <label class="chk" style="margin-top:8px" title="${smtp ? '' : 'Only when sending from the app. In Gmail, attach it yourself.'}">
        <input type="checkbox" id="e-attach" ${cur.attach_resume ? 'checked' : ''}> Attach my resume (tailored PDF for this posting if there is one)</label>
      <div class="row" style="margin-top:14px">
        <button onclick="Emails.save(this)">Save edits</button>
        ${smtp ? `<button class="ok" onclick="Emails.askSend()">Send…</button>` : ''}
        <button onclick="Emails.openGmail()">Open in Gmail ↗</button>
        <a class="btn" href="${esc(cur.mailto_url)}">Open in mail app</a>
        <div class="grow"></div>
        <button class="sm" onclick="Emails.markSent()">I sent it myself</button>
        <button class="sm danger" onclick="Emails.del()">Delete</button>
      </div>`}
    </div>`;
    const b = document.getElementById('e-body');
    const wc = () => document.getElementById('wc').textContent = `${(b.value.match(/\S+/g) || []).length} words`;
    b.addEventListener('input', wc); wc();
  },
  formBody() {
    const el = id => document.getElementById(id);
    return { to_email: el('e-to').value.trim(), to_name: el('e-name').value.trim(), subject: el('e-subj').value, body: el('e-body').value,
             attach_resume: el('e-attach') ? el('e-attach').checked : false };
  },
  async save(btn) {
    const go = async () => { this.cur = await api('/api/emails/' + this.sel, { method: 'PUT', body: this.formBody() }); toast('Saved'); await this.loadList(); };
    return btn ? busy(btn, go) : go();
  },
  async askSend() {
    await this.save();
    const cur = this.cur, id = this.sel;
    if (!cur.to_email) return toast('Add the recipient email first', true);
    document.getElementById('confirm-body').innerHTML = `<div>To</div><div>${esc(cur.to_name ? cur.to_name + ' <' + cur.to_email + '>' : cur.to_email)}</div>
      <div>Subject</div><div>${esc(cur.subject)}</div><div>Attachment</div><div>${cur.attach_resume ? 'Your resume (PDF)' : 'None'}</div>`;
    const d = document.getElementById('confirm-dlg');
    document.getElementById('confirm-send').onclick = async ev => {
      await busy(ev.target, async () => {
        await api(`/api/emails/${id}/send`, { method: 'POST', body: { confirm: true } });
        d.close(); toast('Email sent'); await this.loadList();
      });
    };
    d.showModal();
  },
  async openGmail() {
    await this.save();
    window.open(this.cur.gmail_url, '_blank', 'noopener');
    await api(`/api/emails/${this.sel}/status`, { method: 'POST', body: { status: 'opened_in_mail_app' } });
    toast('Opened in Gmail. Review it there and press Send. Then click “I sent it myself”.');
    this.loadList();
  },
  async markSent() { await api(`/api/emails/${this.sel}/status`, { method: 'POST', body: { status: 'sent' } }); this.loadList(); },
  async del() {
    if (!confirm('Delete this email?')) return;
    await api('/api/emails/' + this.sel, { method: 'DELETE' });
    this.sel = null; this.onSelect(null);
    document.getElementById('email-editor').innerHTML = '<div class="panel empty">Write a draft to see it here.</div>';
    this.loadList();
  },
  async newDraft(btn, jobId) {
    await busy(btn, async () => {
      toast('Writing a draft with Gemini…');
      const c = document.getElementById('contact').value;
      const e = await api('/api/emails/draft', { method: 'POST', body: { job_id: jobId,
        contact_id: c ? parseInt(c) : null, instructions: document.getElementById('instr').value } });
      await this.pick(e.id);
    });
  },
};

function searchStatus(st) {
  return st.search_provider
    ? `<span class="pill ok">Web search on (${esc(st.search_provider)})</span> Searches public LinkedIn profiles and pages, the posting and the company's website.`
    : `<span class="pill warn">Web search off</span> Only the posting and the company's website are checked. Add a free <code>TAVILY_API_KEY</code> to <code>.env</code> to also find recruiters' public LinkedIn profiles.`;
}

// Postings for a picker: the jobs you are tracking first.
async function jobPicker(el) {
  const { jobs } = await api('/api/jobs?show_expired=true&show_oot=true&sort=posted');
  const opts = list => list.map(j => `<option value="${j.id}">${esc(j.company)} — ${esc(j.title)}</option>`).join('');
  const tracked = jobs.filter(j => j.application_id), rest = jobs.filter(j => !j.application_id);
  el.innerHTML = (tracked.length ? `<optgroup label="In Job Tracker">${opts(tracked)}</optgroup>` : '')
    + (rest.length ? `<optgroup label="Other postings">${opts(rest)}</optgroup>` : '');
  const want = new URLSearchParams(location.search).get('job');
  if (want && el.querySelector(`option[value="${CSS.escape(want)}"]`)) el.value = want;
}
