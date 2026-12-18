/* CourseForge Design - the home page. The courses this designer is enrolled
   in, the courses they opened from a search, and the search itself, which is
   how most sessions start: an instructor walks in and names their course.
   Also the one-time Canvas setup and the Claude model picker.

   Nothing here reads a student, a submission or a grade. The server's Canvas
   client is content-scoped and refuses those endpoints. */
'use strict';

/* Bumped by every load, so a slow answer cannot paint over a newer one. */
let homePaintSeq = 0;

function homeStill(paintSeq) {
  return S.view === 'picker' && paintSeq === homePaintSeq;
}

async function openCourses(refresh) {
  const paintSeq = ++homePaintSeq;
  showView('picker');
  crumbs([{ label: 'Courses' }]);
  $('#pickerTitle').textContent = 'Courses';
  $('#pickerResume').innerHTML = '';
  $('#btnRefresh').onclick = () => refreshHomeFromCanvas();
  renderHomeActions();
  renderSearch();
  if (S.health && S.health.canvas && S.health.canvas.reason === 'no_token') {
    $('#pickerHint').textContent = 'Connect to Canvas to load your courses.';
    $('#pickerBody').innerHTML = '';
    return;
  }
  const canvasDown = S.health && S.health.canvas && S.health.canvas.ok === false;
  $('#pickerHint').textContent = canvasDown
    ? 'Canvas did not answer. Showing the list saved on this computer…'
    : 'Reading your courses…';

  const ctrl = new AbortController();
  const kill = setTimeout(() => ctrl.abort(), canvasDown ? 12000 : 40000);
  let picked;
  try {
    picked = await api('/picker' + (refresh ? '?refresh=1' : ''), { signal: ctrl.signal });
  } catch (err) {
    const aborted = err && err.name === 'AbortError';
    const msg = aborted
      ? 'Canvas did not answer with the course list. Wait a moment, then press Refresh.'
      : firstLine(err.message);
    if (homeStill(paintSeq)) { $('#pickerHint').textContent = msg; setStatus(msg, 'err'); }
    return;
  } finally {
    clearTimeout(kill);
  }
  if (!homeStill(paintSeq) || S.homeRefreshing) return;
  paintHome(picked);
}

/* Model picker and the token button. The model is the one Build and the
   fixers use; the Assistant has its own per conversation. */
function renderHomeActions() {
  const h = S.health || {};
  const models = h.models || (h.model ? [h.model] : []);
  $('#headerActions').innerHTML =
    (models.length ? `<label class="modelPick" title="Which Claude model Build and the fixers use">Claude
      <select class="modelSel" id="selModel">${models.map(m =>
        `<option value="${esc(m)}"${m === h.model ? ' selected' : ''}>${esc(m)}</option>`).join('')}
      </select></label>` : '')
    + '<button class="btn" id="btnToken" type="button" title="Replace the saved Canvas token">'
    + 'Canvas token…</button>';
  $('#btnToken').onclick = () => openSetup();
  const sel = $('#selModel');
  if (sel) sel.onchange = ev => setModel(ev.target.value);
}

async function setModel(model) {
  const previous = S.health.model;
  try {
    const r = await api('/settings', { body: { model } });
    S.health.model = r.model;
    setStatus('Claude model: ' + r.model, 'ok');
  } catch (err) {
    const sel = $('#selModel');
    if (sel) sel.value = previous;
    setStatus('could not switch model: ' + firstLine(err.message), 'err');
  }
}

/* --------------------------------------------------------------- the list */
function paintHome(picked) {
  S.courses = picked.courses || [];
  S.termInfo = picked.terms || { terms: [] };
  if (S.term == null) S.term = S.termInfo.default || '__all';
  // A course opened from a search shows whatever the term filter says: it was
  // opened on purpose, and hiding it behind a filter would lose it.
  const inTerm = c => c.found || S.term === '__all' || (c.term_label || '') === S.term;
  const list = S.courses.filter(c => !c.excluded).filter(inTerm);
  const found = list.filter(c => c.found);
  const mine = list.filter(c => !c.found);

  renderResume(picked.resume && list.some(c => String(c.id) === String(picked.resume.course_id))
    ? picked.resume : null);

  const terms = S.termInfo.terms || [];
  const opts = terms.map(t =>
    `<option value="${esc(t.label)}"${t.label === S.term ? ' selected' : ''}>${esc(t.label)} (${t.count})</option>`).join('');
  $('#pickerHint').innerHTML =
    `<select class="termSel" id="selTerm" aria-label="Which term">${opts}
       <option value="__all"${S.term === '__all' ? ' selected' : ''}>All terms</option>
     </select>
     <span style="margin-left:10px">${mine.length} course${mine.length === 1 ? '' : 's'} you are enrolled in</span>`;
  $('#selTerm').onchange = ev => { S.term = ev.target.value; paintHome(picked); };

  const section = (title, rows, empty) => `<h3 class="homeGroup">${esc(title)}</h3>` + (rows.length
    ? '<div class="pickList">' + rows.map(courseRow).join('') + '</div>'
    : `<p class="hint">${esc(empty)}</p>`);
  $('#pickerBody').innerHTML =
    (found.length ? section('Opened from a search', found, '') : '')
    + section('Enrolled', mine, S.term === '__all'
      ? 'No courses list you as designer, teacher or TA. Search for a course above.'
      : 'None in this term. Pick another term, or search for the course above.');
  renderStorage();
}

function courseRow(c) {
  const bits = [];
  if (c.term_label && (c.found || S.term === '__all')) bits.push(c.term_label);
  if ((c.teachers || []).length) bits.push(c.teachers.join(', '));
  if (c.known && c.worked_at) bits.push('worked on ' + ago(c.worked_at));
  const right = [];
  if (c.writes_today) right.push(`<span class="pill">${c.writes_today} change${c.writes_today === 1 ? '' : 's'} today</span>`);
  else if (!c.known) right.push('<span class="pill">not opened yet</span>');
  return `<a class="pickRow homeRow" href="#/c/${esc(c.id)}" title="${esc(c.name || '')}">
    <span class="pickCode">${esc(c.code || '')}</span>
    <span><span class="nm">${esc(courseTitle(c))}</span>
      <span class="sub">${esc(bits.join(' · '))}</span></span>
    ${right.length ? `<span class="rt">${right.join('')}</span>` : '<span></span>'}
  </a>`;
}

/* The course worked on last on this computer. Nothing at all when there is
   none: a band about nothing is furniture. */
function renderResume(r) {
  const host = $('#pickerResume');
  if (!host) return;
  if (!r) { host.innerHTML = ''; return; }
  host.innerHTML = `<section class="resumeBand" aria-labelledby="resumeH">
    <p class="resumeLine"><span class="kicker">Last worked on</span>
      <span class="resumeName" id="resumeH">${esc(r.title || '')}</span></p>
    <a class="btn primary sm" href="#/c/${esc(r.course_id)}">Open it</a>
  </section>`;
}

async function refreshHomeFromCanvas() {
  if (S.homeRefreshing || S.view !== 'picker') return;
  const paintSeq = ++homePaintSeq;
  S.homeRefreshing = true;
  const btn = $('#btnRefresh');
  if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
  setStatus('Refreshing from Canvas…');
  try {
    const started = await api('/picker/refresh', { body: {} });
    let info = null;
    for (let i = 0; i < 600; i++) {
      info = await api('/jobs/' + started.job);
      if (!info || info.state !== 'running' || !homeStill(paintSeq)) break;
      await new Promise(resolve => setTimeout(resolve, 500));
    }
    if (!homeStill(paintSeq)) return;
    if (!info || info.state === 'error') throw new Error((info && info.error) || 'The refresh failed.');
    paintHome(info.result || {});
    setStatus('Refreshed from Canvas', 'ok');
  } catch (err) {
    if (paintSeq === homePaintSeq) setStatus(firstLine(err.message), 'err');
  } finally {
    S.homeRefreshing = false;
    if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  }
}

/* ------------------------------------------------------------- the search */
/* By name, course code, teacher, or Canvas course id. The server tries the id,
   then the enrolled list, then Canvas's account course search when this
   designer's account administers a sub-account. Reads only. */
/* The term box beside a course search. An instructor's name used to bring back
   every section they had taught for years; the search now keeps to the current
   and coming terms unless this says otherwise. Shared with Get courses ready. */
function searchTerms() {
  return (S.searchTerms && S.searchTerms.length) ? S.searchTerms
    : [{ value: 'current', label: 'Current and upcoming terms' }, { value: 'all', label: 'All terms' }];
}
function termOptions(value) {
  const want = value || 'current';
  return searchTerms().map(t =>
    `<option value="${esc(t.value)}"${t.value === want ? ' selected' : ''}>${esc(t.label)}</option>`).join('');
}
function termSelectHtml(id, value) {
  return `<select id="${id}" class="homeSearchTerm" aria-label="Which terms to search"
    title="Which terms to search">${termOptions(value)}</select>`;
}
/* The full list of terms comes from the server's calendar, once. `sel` is the
   box to fill when it arrives. */
function loadSearchTerms(sel, value) {
  if (S.searchTerms) return;
  api('/course-search/terms').then(r => {
    S.searchTerms = (r && r.terms) || [];
    if (sel && sel.isConnected) sel.innerHTML = termOptions(sel.value || value);
  }).catch(() => {});
}

function renderSearch() {
  const host = $('#pickerSearch');
  if (!host) return;
  const last = S.search || {};
  host.innerHTML = `<form class="homeSearch" id="homeSearchForm" role="search" aria-label="Find a course">
      <label for="homeSearchQ" class="homeSearchLabel">Find a course</label>
      <div class="homeSearchRow">
        <input type="search" id="homeSearchQ" autocomplete="off" spellcheck="false"
          placeholder="Course name, code like ENG 1113, instructor, or paste the course's Canvas link"
          value="${esc(last.q || '')}">
        ${termSelectHtml('homeSearchTerm', S.searchTerm)}
        <button class="btn primary" type="submit" id="homeSearchGo">Search</button>
      </div>
    </form>
    <div id="homeSearchOut" aria-live="polite"></div>`;
  $('#homeSearchForm').onsubmit = ev => { ev.preventDefault(); runSearch($('#homeSearchQ').value); };
  const term = $('#homeSearchTerm');
  term.onchange = () => {
    S.searchTerm = term.value;
    if ($('#homeSearchQ').value.trim()) runSearch($('#homeSearchQ').value);   // the same search, other terms
  };
  loadSearchTerms(term, S.searchTerm);
  if (last.result) paintSearch(last.result);
}

async function runSearch(q) {
  q = String(q || '').trim();
  const out = $('#homeSearchOut');
  if (!out) return;
  if (!q) { S.search = null; out.innerHTML = ''; return; }
  const go = $('#homeSearchGo');
  if (go) go.disabled = true;
  out.innerHTML = '<p class="hint">Searching Canvas…</p>';
  const seq = (S.searchSeq = (S.searchSeq || 0) + 1);
  try {
    const result = await api('/course-search?q=' + encodeURIComponent(q)
      + '&term=' + encodeURIComponent(S.searchTerm || 'current'));
    if (seq !== S.searchSeq) return;
    S.search = { q, result };
    paintSearch(result);
    // A pasted Canvas link names exactly one course: go straight to it.
    if (result.direct && (result.courses || []).length === 1) openFound(result.courses[0]);
  } catch (err) {
    if (seq !== S.searchSeq) return;
    out.innerHTML = `<p class="callout bad">${esc(firstLine(err.message))}</p>`;
  } finally {
    if (go) go.disabled = false;
  }
}

/* How the server found each course, in words. */
const HOW = { id: 'by course id', enrolled: 'you are enrolled', account: 'in your sub-account' };

function paintSearch(result) {
  const out = $('#homeSearchOut');
  if (!out) return;
  const rows = result.courses || [];
  const notes = (result.notes || []).map(n => `<p class="hint">${esc(n)}</p>`).join('');
  if (!rows.length) {
    out.innerHTML = `<p class="hint">Nothing matched “${esc(result.q || '')}”.</p>` + notes;
    return;
  }
  out.innerHTML = `<div class="pickList homeResults">${rows.map((c, i) => {
    const bits = [c.term_label || c.term, (c.teachers || []).join(', ')].filter(Boolean);
    return `<button type="button" class="pickRow homeRow" data-i="${i}" title="${esc(c.name || '')}">
      <span class="pickCode">${esc(c.code || '')}</span>
      <span><span class="nm">${esc(c.title || c.name || ('Course ' + c.id))}</span>
        <span class="sub">${esc(bits.join(' · '))}</span></span>
      <span class="rt"><span class="pill">${esc(HOW[String(c.how || '').split(':')[0]] || 'found')}</span></span>
    </button>`;
  }).join('')}</div>` + notes;
  out.querySelectorAll('[data-i]').forEach(btn => {
    btn.onclick = () => openFound(rows[+btn.dataset.i]);
  });
}

/* Keep it on the home list, then go to its hub. */
async function openFound(row) {
  if (!row) return;
  try { await api('/course-search/open', { body: row }); }
  catch (err) { setStatus('could not keep it on the list: ' + firstLine(err.message), 'err'); }
  S.courses = (S.courses || []).filter(c => String(c.id) !== String(row.id))
    .concat([{ ...row, found: true }]);
  location.hash = '#/c/' + encodeURIComponent(row.id);
}

/* -------------------------------------------------------------- storage */
/* Saved work lives in the designer's own Canvas user files, so this is the
   number to watch. */
async function renderStorage() {
  const host = $('#storageBar');
  if (!host) return;
  let d;
  try { d = await api('/storage'); }
  catch (_) { host.innerHTML = ''; return; }
  if (!$('#storageBar') || !d.quota) return;
  const mb = n => n / 1e6;
  const pct = Math.min(100, Math.max(0, 100 * d.used / d.quota));
  const level = pct >= 90 ? 'full' : pct >= 70 ? 'warm' : '';
  const tip = `Your Canvas file storage: ${mb(d.used).toFixed(1)} MB of ${
    Math.round(mb(d.quota))} MB used. Saved work goes in ${d.folder}/.`;
  host.innerHTML = `<span class="storeChip ${level}" title="${esc(tip)}">`
    + `<span class="storeCap">Canvas Storage</span>`
    + `<span class="storeRow">`
    + `<span class="storeTrack"><span class="storeFill" style="width:${pct.toFixed(2)}%">`
    + `</span></span><span>${Math.round(mb(d.used))} / ${Math.round(mb(d.quota))} MB</span>`
    + `</span></span>`;
}

/* "5 hours ago", from the browser's clock so the list does not wait on it. */
function ago(iso) {
  if (!iso) return '';
  const when = new Date(iso);
  if (isNaN(when)) return '';
  const secs = (Date.now() - when.getTime()) / 1000;
  if (secs < 90) return 'just now';
  const mins = Math.round(secs / 60);
  if (mins < 60) return mins + ' min ago';
  const hours = Math.round(mins / 60);
  if (hours < 36) return hours + ' hour' + (hours === 1 ? '' : 's') + ' ago';
  const days = Math.round(hours / 24);
  if (days < 14) return days + ' day' + (days === 1 ? '' : 's') + ' ago';
  return Math.round(days / 7) + ' weeks ago';
}

/* ---------------------------------------------------------------- setup */
async function openSetup(afterwards) {
  const host = $('#modalHost');
  let state = {};
  try { state = await api('/setup'); } catch (err) { state = {}; }

  host.innerHTML = `<div class="modalBack"><div class="modal" role="dialog" aria-modal="true"
      aria-labelledby="suTitle" data-studio-modal>
      <h3 id="suTitle">Connect to Canvas</h3>
      <div class="sub">Two things, once. They are saved on this computer only.</div>

      <div class="setupForm">
        <label>Your Canvas web address
          <input type="text" id="suHost" spellcheck="false" autocomplete="off"
            value="${esc(state.base_url || 'https://')}"
            placeholder="https://yourschool.instructure.com">
          <span class="setupHint">The address you log in at, nothing after
            <code>.com</code>.</span>
        </label>

        <label>Your access token
          <span class="setupToken">
            <input type="password" id="suToken" spellcheck="false"
              autocomplete="off" placeholder="paste the token from Canvas">
            <button type="button" class="btn sm" id="suShow"
              title="Show what you pasted">Show</button>
          </span>
          <span class="setupHint" id="suWhere"></span>
        </label>
      </div>

      <details class="setupHow" ${state.token_len ? '' : 'open'}>
        <summary>Where do I get a token?</summary>
        <ol>
          <li>Open <a id="suLink" href="#" target="_blank" rel="noopener">your
            Canvas account settings</a></li>
          <li>Scroll to <b>Approved Integrations</b> and click
            <b>+ New Access Token</b></li>
          <li>Purpose: anything, e.g. <code>courseforge-design</code>. Leave the
            expiry blank.</li>
          <li><b>Generate Token</b>, then copy it straight away. Canvas will not
            show it again.</li>
        </ol>
        <p class="setupHint">Use your own token, never an instructor's. Every
          change is recorded under the account the token belongs to.</p>
      </details>

      <div id="suResult"></div>

      <div class="foot">
        <span class="spacer"></span>
        <button class="btn" id="suCancel" type="button">Cancel</button>
        <button class="btn ai" id="suSave" type="button">Check and save</button>
      </div>
    </div></div>`;

  $('#suWhere').innerHTML = state.token_len
    ? `A token is already saved (${state.token_len} characters). Pasting a new
       one replaces it.`
    : `Saved to <code>${esc(state.token_path || 'canvas.token')}</code>. It is only
       ever sent to your own Canvas.`;

  const syncLink = () => {
    const base = ($('#suHost').value || '').trim().replace(/\/+$/, '');
    $('#suLink').href = (base.startsWith('http') ? base : 'https://' + base)
      + '/profile/settings';
  };
  syncLink();
  $('#suHost').oninput = syncLink;

  $('#suShow').onclick = () => {
    const field = $('#suToken');
    const shown = field.type === 'text';
    field.type = shown ? 'password' : 'text';
    $('#suShow').textContent = shown ? 'Show' : 'Hide';
  };
  $('#suCancel').onclick = () => { host.innerHTML = ''; };

  const save = async (force) => {
    const token = $('#suToken').value;
    const base_url = $('#suHost').value;
    $('#suSave').disabled = true;
    $('#suResult').innerHTML = '<div class="setupBusy"><span class="spin"></span>'
      + 'asking Canvas whether that token works…</div>';
    let r;
    try {
      r = await api('/setup/token', { body: { token, base_url, force } });
    } catch (err) {
      r = { ok: false, error: err.message };
    }
    $('#suSave').disabled = false;
    if (!r.ok) {
      $('#suResult').innerHTML = `<div class="callout bad">${esc(r.error || 'failed')}
        ${r.reason === 'unreachable'
          ? '<button class="btn sm" id="suForce" type="button">Save it anyway</button>' : ''}</div>`;
      const forceBtn = $('#suForce');
      if (forceBtn) forceBtn.onclick = () => save(true);
      return;
    }
    $('#suResult').innerHTML = `<div class="callout ok">
      <b>${r.verified ? 'Connected as ' + esc(r.name) + '.' : 'Saved.'}</b>
      Written to <code>${esc(r.path)}</code>.
      ${r.env_override ? '<br><b>Note:</b> a CANVAS_TOKEN environment variable is '
        + 'set on this computer and takes priority over this file, so the app will '
        + 'keep using that one until you clear it.' : ''}</div>`;
    setTimeout(async () => {
      host.innerHTML = '';
      try { S.health = await api('/health'); } catch (err) { /* the banner covers it */ }
      renderBanners();
      if (afterwards) afterwards(); else openCourses(true);
    }, 1200);
  };
  $('#suSave').onclick = () => save(false);
  $('#suToken').onkeydown = ev => { if (ev.key === 'Enter') save(false); };
  $('#suToken').focus();
}

Object.assign(window.Studio || (window.Studio = {}), { openCourses, openSetup });
