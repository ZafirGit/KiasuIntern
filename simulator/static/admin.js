// Flows page: KiasuIntern status, copy link, send the agent.
(() => {
  const status = document.getElementById('kiasu-status');
  if (status) {
    fetch('/api/kiasu').then(r => r.json()).then(s => {
      status.className = 'callout' + (s.running ? ' info' : '');
      status.innerHTML = s.running
        ? `KiasuIntern is running at <a href="${s.url}" target="_blank">${s.url}</a>. Agents will use the profile you saved there.`
        : `KiasuIntern isn't running. Start it with <code>start_windows.bat</code> to send agents here. You can still open the forms yourself.`;
    });
  }
  document.querySelectorAll('.flow').forEach(card => {
    const slug = card.dataset.slug, out = card.querySelector('.result'), cap = card.querySelector('.cap'), nl = card.querySelector('.nologin'), link = card.querySelector('[data-link]');
    const url = () => {
      const q = [cap && cap.checked ? 'captcha=1' : '', nl && nl.checked ? 'nologin=1' : ''].filter(Boolean).join('&');
      return `${location.origin}/p/${slug}${q ? '?' + q : ''}`;
    };
    [cap, nl].forEach(x => x && x.addEventListener('change', () => { link.href = url(); }));
    const say = (text, cls) => { out.className = 'small result ' + (cls || ''); out.innerHTML = text; };
    card.querySelector('[data-copy]').addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(url()); say('Link copied. Paste it on KiasuIntern’s Agent Applications page.', 'ok'); }
      catch (e) { say(url()); }
    });
    card.querySelector('[data-send]').addEventListener('click', async e => {
      const b = e.currentTarget; b.disabled = true; say('Sending…');
      try {
        const r = await fetch(`/api/send-agent/${slug}`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                           body: JSON.stringify({ captcha: !!(cap && cap.checked), nologin: !!(nl && nl.checked) }) });
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || 'Something went wrong');
        say(`Agent #${d.run_id} is on its way. A browser window will open. Answer its questions on
             <a href="${d.agents_url}" target="_blank">KiasuIntern → Agent Applications</a>, then check <a href="/admin">Admin</a>.`, 'ok');
      } catch (err) { say(err.message, 'err'); }
      b.disabled = false;
    });
  });
})();
