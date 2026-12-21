// Widgets used by the practice application sites, built the way real application sites build them:
// type-to-search lists, button dropdowns, Yes/No buttons, Add sections, hidden file inputs and autosave.
(() => {
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const form = document.getElementById('appform');

  // ---- autosave: Admin sees the answers even if nobody presses Submit
  let timer = null;
  function save(fileInput) {
    if (!form) return;
    const fd = new FormData(form);
    $$('input[type=file]', form).forEach(i => { if (i !== fileInput) fd.delete(i.name); });
    fetch(`/api/attempts/${form.dataset.aid}/draft/${form.dataset.page}`, { method: 'POST', body: fd }).catch(() => {});
  }
  function later() { clearTimeout(timer); timer = setTimeout(() => save(null), 700); }
  if (form) {
    form.addEventListener('input', later);
    form.addEventListener('change', e => { if (e.target.type === 'file') save(e.target); else later(); });
  }

  // ---- type-to-search lists (role=combobox)
  $$('.cbx').forEach(box => {
    const input = box.querySelector('input'), lb = box.querySelector('[role=listbox]');
    const show = () => {
      const q = input.value.trim().toLowerCase();
      let n = 0;
      $$('[role=option]', lb).forEach(o => { const hit = !q || o.dataset.v.toLowerCase().includes(q); o.hidden = !hit; n += hit; });
      lb.hidden = n === 0;
      input.setAttribute('aria-expanded', String(!lb.hidden));
    };
    const hide = () => { lb.hidden = true; input.setAttribute('aria-expanded', 'false'); };
    input.addEventListener('input', show);
    input.addEventListener('focus', show);
    input.addEventListener('blur', () => setTimeout(hide, 150));
    input.addEventListener('keydown', e => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      const first = $$('[role=option]', lb).find(o => !o.hidden);
      if (first && !lb.hidden) { input.value = first.dataset.v; hide(); later(); }
    });
    $$('[role=option]', lb).forEach(o => o.addEventListener('mousedown', e => {
      e.preventDefault(); input.value = o.dataset.v; hide(); later();
    }));
  });

  // ---- button dropdowns (Workday's "Select One")
  $$('.dd-wrap').forEach(w => {
    const btn = w.querySelector('button.dd'), lb = w.querySelector('[role=listbox]'), hidden = w.querySelector('input[type=hidden]');
    btn.addEventListener('click', () => { lb.hidden = !lb.hidden; btn.setAttribute('aria-expanded', String(!lb.hidden)); });
    $$('[role=option]', lb).forEach(o => o.addEventListener('click', () => {
      hidden.value = o.dataset.v; btn.textContent = o.dataset.v; lb.hidden = true; btn.setAttribute('aria-expanded', 'false'); later();
    }));
  });

  // ---- Yes / No buttons (Ashby)
  $$('.yn').forEach(g => {
    const hidden = g.previousElementSibling;
    $$('button', g).forEach(b => b.addEventListener('click', () => {
      $$('button', g).forEach(x => x.setAttribute('aria-pressed', String(x === b)));
      hidden.value = b.dataset.v; later();
    }));
  });

  // ---- sections that appear after pressing Add
  $$('.addsec').forEach(s => {
    const add = s.querySelector('button.add'), body = s.querySelector('.addbody');
    add.addEventListener('click', () => { body.hidden = false; add.hidden = true; });
  });

  // ---- hidden file inputs behind Attach / Select files, and drop zones
  $$('button.pick').forEach(b => b.addEventListener('click', () => document.getElementById(b.dataset.for).click()));
  $$('input[type=file]').forEach(i => i.addEventListener('change', () => {
    const out = document.querySelector(`.fname[data-for="${i.id}"]`);
    if (out && i.files.length) out.textContent = 'Attached: ' + i.files[0].name;
  }));
  $$('.drop').forEach(d => {
    const input = d.querySelector('input[type=file]');
    d.addEventListener('dragover', e => { e.preventDefault(); d.classList.add('over'); });
    d.addEventListener('dragleave', () => d.classList.remove('over'));
    d.addEventListener('drop', e => {
      e.preventDefault(); d.classList.remove('over');
      if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; input.dispatchEvent(new Event('change', { bubbles: true })); }
    });
  });

  // ---- Workday's "Start Your Application" choice
  $$('[data-open]').forEach(b => b.addEventListener('click', () => document.getElementById(b.dataset.open).showModal()));
  $$('[data-close]').forEach(b => b.addEventListener('click', () => b.closest('dialog').close()));
})();
