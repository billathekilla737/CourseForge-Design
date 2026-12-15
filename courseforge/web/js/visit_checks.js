/* visit_checks.js: "More checks", a tab in the Visit area.

   Three looks at the course the accessibility scans do not take: files nothing
   links to, videos to check for captions, links that do not work, and dates or
   terms that may be out of date. Running the checks reads Canvas and tries each
   outside link; it changes nothing in Canvas. The ticks and "this is fine"
   marks are kept on this computer only. */
(function () {
  'use strict';
  window.Studio = window.Studio || {};
  Studio.visit = Studio.visit || {};
  Studio.visit.tabs = Studio.visit.tabs || [];

  const base = cid => '/visit/' + encodeURIComponent(cid) + '/checks';
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const when = iso => (typeof fmtDate === 'function' && fmtDate(iso)) || iso || '';
  const isWeb = u => /^https?:\/\//i.test(String(u || ''));
  const outLink = (url, text, cls) => isWeb(url)
    ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer"${cls ? ` class="${cls}"` : ''}>${esc(text)}<span class="srOnly"> (opens in a new tab)</span></a>`
    : esc(text);
  const pageLink = (url, title) => isWeb(url)
    ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(title || 'Untitled')}<span class="srOnly"> (opens in Canvas in a new tab)</span></a>`
    : esc(title || 'Untitled');
  const STATUS = {
    broken: ['does not work', 'v-fail'],
    gone: ['file is gone', 'v-fail'],
    unchecked: ['open it by hand', 'v-unknown'],
  };

  async function open(cid, body) {
    let st;
    try { st = await api(base(cid)); }
    catch (err) { body.innerHTML = `<div class="callout bad">Could not read the last checks: ${esc(firstLine(err.message))}</div>`; return; }
    if (!body.isConnected) return;
    paint(cid, body, st);
  }

  function runChecks(cid, body) {
    runJob('Running the checks', () => api(base(cid) + '/run', { body: {} }), res => {
      if (res && res.at) {
        setStatus(res.stopped ? 'stopped; what was checked so far is shown' : 'the checks are done', 'ok');
        if (body.isConnected) paint(cid, body, res);
      } else if (body.isConnected) open(cid, body);
    });
  }

  function paint(cid, body, st) {
    const intro = `<div class="vcHead vsNoPrint">
        <p class="vcWhat">These look at the course in Canvas for things the accessibility scans do not
          cover: files nothing links to, videos that may need captions, links that do not work, and
          dates or terms that may be out of date. Running them reads the course and tries each outside
          link. <b>Nothing in Canvas is changed.</b></p>
        <button class="btn primary" type="button" id="vcRun">${st.at ? 'Run the checks again' : 'Run the checks'}</button>
        <span class="hint">${st.at ? 'Last run ' + esc(when(st.at)) + '.' : ''} Larger courses take a few minutes.</span>
      </div>`;
    if (!st.at) {
      body.innerHTML = intro;
      body.appendChild(emptyState('The checks have not been run for this course yet.',
        'Run the checks', () => runChecks(cid, body)));
      $('#vcRun').onclick = () => runChecks(cid, body);
      return;
    }
    const c = st.counts || {};
    const jump = (id, text) => `<li><button type="button" class="vcJump" data-jump="${id}">${esc(text)}</button></li>`;
    body.innerHTML = `${intro}
      ${st.stopped ? '<div class="callout warn">The last run was stopped before it finished. Some links were not tried.</div>' : ''}
      ${(st.errors || []).length ? `<div class="callout warn">Part of the course could not be read:
          ${esc(st.errors.join(' '))}</div>` : ''}
      <nav class="vcSumm vsNoPrint" aria-label="What was found">
        <ul>
          ${jump('vcFiles', n1(c.unused || 0, 'file') + ' nothing links to')}
          ${jump('vcVideos', n1(c.videos || 0, 'video') + ' to check for captions')}
          ${jump('vcLinks', n1(c.broken || 0, 'link') + ((c.broken || 0) === 1 ? ' does' : ' do') + ' not work'
            + (c.unchecked ? ', ' + c.unchecked + ' to open by hand' : ''))}
          ${jump('vcDated', n1(c.dated || 0, 'thing') + ' that may be out of date')}
        </ul>
      </nav>
      <section class="vcSec" aria-labelledby="vcFiles"></section>
      <section class="vcSec" aria-labelledby="vcVideos"></section>
      <section class="vcSec" aria-labelledby="vcLinks"></section>
      <section class="vcSec" aria-labelledby="vcDated"></section>`;
    $('#vcRun').onclick = () => runChecks(cid, body);
    body.querySelectorAll('[data-jump]').forEach(b => {
      b.onclick = () => {
        const h = document.getElementById(b.dataset.jump);
        if (h) {
          // The page scrolls inside its own pane. scrollIntoView also nudges
          // the window itself, which pushes the tab bar off the top with no
          // way to scroll it back, so the window is put straight back.
          h.scrollIntoView({ block: 'start' });
          window.scrollTo(0, 0);
          h.focus({ preventScroll: true });
        }
      };
    });
    const secs = body.querySelectorAll('.vcSec');
    paintFiles(cid, secs[0], st);
    paintVideos(cid, secs[1], st);
    paintLinks(secs[2], st);
    paintDated(cid, secs[3], st);
  }

  /* Save a mark; on success hand back the fresh state. */
  async function mark(cid, what, id, on) {
    try {
      const st = await api(base(cid) + '/mark', { body: { what, id, on } });
      return st;
    } catch (err) {
      setStatus(firstLine(err.message), 'err');
      return null;
    }
  }

  /* Keep the jump list's counts in step after a mark, without repainting. */
  function recount(st) {
    const c = st.counts || {};
    const set = (id, text) => { const b = document.querySelector(`[data-jump="${id}"]`); if (b) b.textContent = text; };
    set('vcFiles', n1(c.unused || 0, 'file') + ' nothing links to');
    set('vcVideos', n1(c.videos || 0, 'video') + ' to check for captions');
    set('vcDated', n1(c.dated || 0, 'thing') + ' that may be out of date');
  }

  /* ---------------------------------------------------------------- files */
  function paintFiles(cid, el, st) {
    const u = st.unused;
    const c = st.counts || {};
    const head = `<h2 id="vcFiles" tabindex="-1">Files nothing links to</h2>`;
    if (!u) {
      el.innerHTML = head + '<p class="muted">The course\'s files or modules could not be read, so this was not worked out.</p>';
      return;
    }
    const total = (u.groups || []).reduce((a, g) => a + g.files.length, 0);
    el.innerHTML = `${head}
      <p class="vcLead"><span id="vcFilesCount">${esc(n1(c.unused || 0, 'file'))}</span> of ${esc(String(u.listed || 0))}
        in the course ${(c.unused || 0) === 1 ? 'is' : 'are'} not linked from any page, assignment, discussion, quiz
        description, the syllabus or a module. Ask the instructor: <b>do you still use these?</b> A file nobody
        uses does not need fixing.</p>
      <p class="hint">This does not look inside quiz questions or announcements, so a file used only there
        shows up here too. When the instructor says a file is still used, tick <b>Still used</b>: it comes
        off the count on this computer. Nothing in Canvas changes, and no file is deleted, moved or hidden.</p>
      ${total ? (u.groups || []).map(g => `
        <h3 class="vcGroup">${esc(g.label)} <span class="muted">· ${esc(n1(g.count, 'file'))}, ${esc(g.size_text)}</span></h3>
        <table class="gwTable vcTable"><caption class="srOnly">${esc(g.label)} nothing links to</caption>
          <thead><tr><th scope="col">File</th><th scope="col">Folder</th><th scope="col" class="vcNum">Size</th>
            <th scope="col" class="vcTick">Still used</th></tr></thead>
          <tbody>${g.files.map(f => `<tr${f.set_aside ? ' class="vcAside"' : ''}>
            <td>${esc(f.name)}</td><td>${f.folder ? esc(f.folder) : '<span class="muted">top folder</span>'}</td>
            <td class="vcNum">${esc(f.size_text)}</td>
            <td class="vcTick"><input type="checkbox" data-file="${esc(f.id)}" ${f.set_aside ? 'checked' : ''}
              aria-label="Still used: ${esc(f.name)}"></td></tr>`).join('')}</tbody></table>`).join('')
        : '<p class="vsGood">Every file in the course is linked from somewhere.</p>'}`;
    el.querySelectorAll('[data-file]').forEach(cb => {
      cb.onchange = async () => {
        const fresh = await mark(cid, 'file', cb.dataset.file, cb.checked);
        if (!fresh) { cb.checked = !cb.checked; return; }
        cb.closest('tr').classList.toggle('vcAside', cb.checked);
        const fc = (fresh.counts || {}).unused || 0;
        const cnt = $('#vcFilesCount');
        if (cnt) cnt.textContent = n1(fc, 'file');
        recount(fresh);
        announce(cb.checked ? 'marked as still used; ' + n1(fc, 'file') + ' left' : 'back on the list; ' + n1(fc, 'file') + ' left');
      };
    });
  }

  /* --------------------------------------------------------------- videos */
  function paintVideos(cid, el, st) {
    const vids = st.videos || [];
    el.innerHTML = `<h2 id="vcVideos" tabindex="-1">Videos to check for captions</h2>
      <p class="vcLead">Every video needs accurate captions. Whether a video has them cannot be told from
        here, except for a video placed straight in the page with a captions track. Open each one, check the
        captions are there and right, then tick it. The tick is kept on this computer only.</p>
      ${vids.length ? `<table class="gwTable vcTable"><caption class="srOnly">Videos in the course</caption>
        <thead><tr><th scope="col">Video</th><th scope="col">Where it is</th>
          <th scope="col" class="vcTick">Captions confirmed</th></tr></thead>
        <tbody>${vids.map(v => `<tr${v.confirmed ? ' class="vcAside"' : ''}>
          <td><span class="vcKind">${esc(v.provider)}</span>
            ${v.video_url ? outLink(v.video_url, v.text || 'Open the video') : esc(v.text || '')}
            ${v.captions_track ? ' ' + pill('has a captions track', 'v-pass') : ''}</td>
          <td>${pageLink(v.page_url, v.title)}</td>
          <td class="vcTick"><input type="checkbox" data-video="${esc(v.id)}" ${v.confirmed ? 'checked' : ''}
            aria-label="Captions confirmed for ${esc(v.text || v.provider)} on ${esc(v.title || 'this page')}"></td></tr>`).join('')}
        </tbody></table>`
        : '<p class="vsGood">No videos were found in the pages.</p>'}`;
    el.querySelectorAll('[data-video]').forEach(cb => {
      cb.onchange = async () => {
        const fresh = await mark(cid, 'video', cb.dataset.video, cb.checked);
        if (!fresh) { cb.checked = !cb.checked; return; }
        cb.closest('tr').classList.toggle('vcAside', cb.checked);
        recount(fresh);
        const left = (fresh.counts || {}).videos || 0;
        announce((cb.checked ? 'captions confirmed; ' : 'tick removed; ') + n1(left, 'video') + ' left to check');
      };
    });
  }

  /* ---------------------------------------------------------------- links */
  function paintLinks(el, st) {
    const L = st.links || {};
    const lc = L.counts || {};
    const pages = L.pages || [];
    el.innerHTML = `<h2 id="vcLinks" tabindex="-1">Links that do not work</h2>
      <p class="vcLead">${esc(n1((lc.works || 0) + (lc.broken || 0) + (lc.unchecked || 0), 'outside link'))} tried:
        ${esc(String(lc.works || 0))} worked, ${esc(String(lc.broken || 0))} did not,
        ${esc(String(lc.unchecked || 0))} could not be checked.
        ${lc.gone ? esc(n1(lc.gone, 'link')) + ' to a course file that is no longer there.' : ''}</p>
      <p class="hint">"Open it by hand" usually means the site turns away automatic checks, or took too long:
        the link may well work. Links to local or private network addresses are never opened from here.
        ${lc.not_tried ? esc(n1(lc.not_tried, 'link')) + ' were not tried because the run was stopped.' : ''}
        ${L.over_limit ? esc(n1(L.over_limit, 'link')) + ' past the limit for one run were not tried.' : ''}</p>
      ${pages.length ? pages.map(p => `
        <h3 class="vcGroup">${pageLink(p.page_url, p.title)}</h3>
        <ul class="vcLinks">${p.links.map(l => {
          const s = STATUS[l.status] || ['to check', 'v-unknown'];
          return `<li>${pill(s[0], s[1])}
            <span class="vcLinkText">${esc(l.text || 'Link with no text')}</span>
            <span class="vcUrl">${l.status === 'gone' ? esc(l.url) : outLink(l.url, l.url)}</span>
            <span class="muted">${esc(l.reason || '')}${l.code ? ' (' + esc(String(l.code)) + ')' : ''}</span></li>`;
        }).join('')}</ul>`).join('')
        : '<p class="vsGood">Every link that was tried works.</p>'}`;
  }

  /* ---------------------------------------------------------------- dated */
  function paintDated(cid, el, st) {
    const all = st.dated || [];
    const open = all.filter(d => !d.dismissed);
    const fine = all.filter(d => d.dismissed);
    const row = (d, btn) => `<li class="vcDate" data-row="${esc(d.id)}">
        <p class="vcSnip">${esc(d.before)}<mark>${esc(d.match)}</mark>${esc(d.after)}</p>
        <p class="vcMeta"><span>${esc(d.label)}</span> · ${pageLink(d.page_url, d.title)}
          ${btn}</p></li>`;
    el.innerHTML = `<h2 id="vcDated" tabindex="-1">Dates, terms and contact details to double-check</h2>
      <p class="vcLead">Words in the pages that may have been carried over from an earlier term${st.term ? ' (this course is ' + esc(st.term) + ')' : ''}:
        an earlier term, a full date in an earlier year, office hours and email addresses. Only clear cases are
        listed, so some may be missed. Mark one "This is fine" to take it off the list on this computer.</p>
      ${open.length ? `<ul class="vcDates">${open.map(d => row(d,
          `<button class="btn sm" type="button" data-fine="${esc(d.id)}">This is fine</button>`)).join('')}</ul>`
        : '<p class="vsGood">Nothing left to double-check.</p>'}
      ${fine.length ? `<details class="vcFine"><summary>Marked as fine (${fine.length})</summary>
          <ul class="vcDates">${fine.map(d => row(d,
            `<button class="btn sm" type="button" data-back="${esc(d.id)}">Put it back on the list</button>`)).join('')}</ul></details>` : ''}`;
    const act = async (b, id, on) => {
      const rows = [...el.querySelectorAll(on ? '[data-fine]' : '[data-back]')];
      const at = rows.indexOf(b);
      const fresh = await mark(cid, 'dated', id, on);
      if (!fresh) return;
      recount(fresh);
      paintDated(cid, el, fresh);
      if (!on) { const d = el.querySelector('.vcFine'); if (d) d.open = true; }
      const next = [...el.querySelectorAll(on ? '[data-fine]' : '[data-back]')];
      const target = next[Math.min(at, next.length - 1)] || $('#vcDated');
      if (target) target.focus();
      announce(on ? 'marked as fine; ' + n1((fresh.counts || {}).dated || 0, 'thing') + ' left'
        : 'put back on the list');
    };
    el.querySelectorAll('[data-fine]').forEach(b => { b.onclick = () => act(b, b.dataset.fine, true); });
    el.querySelectorAll('[data-back]').forEach(b => { b.onclick = () => act(b, b.dataset.back, false); });
  }

  Studio.visit.tabs.push({ id: 'checks', label: 'More checks', open: (cid, body) => open(cid, body) });
})();
