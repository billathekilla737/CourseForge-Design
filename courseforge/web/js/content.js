/* content.js: the Build area. Draft a page, syllabus, assignment, discussion,
   quiz or study guide with Claude, read it, edit it, and place it in a module.
   Also the two file tabs: the course plan file and the rubric file.

   A draft is saved on this computer and copied to your Canvas files so another
   PC can pick it up. Place is refused once by the server so the sentence it
   answers with is the one shown here, word for word. Routes:

     #/c/<cid>/build                home: the New cards and the drafts table
     #/c/<cid>/build/new/<kind>     the draft form
     #/c/<cid>/build/draft/<id>     the review screen
     #/c/<cid>/build/<tab>/...      a tab another script registered (see below)
     #/c/<cid>/build/manifest       the course plan file tab
     #/c/<cid>/build/rubrics        the rubrics tab

   Plug-in point. A script loaded after this one adds a tab:
     Studio.buildTabs.push({ id, label, open(courseId, body, rest) })
   The tab row is Drafts, every registered tab in order, Course plan file,
   Rubrics. `body` is a fresh element for this opening only; `rest` is the
   route after the tab id. The list is read each time the area opens.        */
(function () {
  'use strict';

  window.Studio = window.Studio || {};
  Studio.buildTabs = Studio.buildTabs || [];
  S.buildArea = S.buildArea || {};

  const BUILD_KINDS = [
    { id: 'page', label: 'Page', blurb: 'A content page: a topic, an overview, a how-to.' },
    { id: 'syllabus', label: 'Syllabus', blurb: 'The course syllabus. It replaces the syllabus, and nothing else.' },
    { id: 'assignment', label: 'Assignment', blurb: 'Instructions, what to submit, and how it is marked.' },
    { id: 'discussion', label: 'Discussion', blurb: 'A graded discussion: the prompt, and what a good reply does.' },
    { id: 'quiz', label: 'Quiz', blurb: 'Questions with answers and points, plus the description.' },
    { id: 'study-guide', label: 'Study guide', blurb: 'A revision page for an exam or a unit.' },
  ];
  const BUILD_LOOKS = [
    { id: 'clean', label: 'Clean', hint: 'No background colours. The safest for the Ally score.' },
    { id: 'hybrid', label: 'Hybrid', hint: 'A filled hero and footer, plain in between.' },
    { id: 'rich', label: 'Rich', hint: 'Every component filled. The most colour, and the most Ally advisories.' },
  ];
  const QTYPES = [
    { id: 'multiple_choice_question', label: 'Multiple choice' },
    { id: 'true_false_question', label: 'True/false' },
    { id: 'short_answer_question', label: 'Short answer' },
    { id: 'essay_question', label: 'Essay' },
  ];
  const QTYPE_WORDS = {
    multiple_answers_question: 'More than one right answer', fill_in_multiple_blanks_question: 'Fill in the blanks',
    matching_question: 'Matching', numerical_question: 'Number answer', text_only_question: 'Text only, no answer',
  };
  const NO_ANSWERS = ['essay_question', 'text_only_question'];
  const GRADED = ['assignment', 'discussion', 'quiz'];

  const buildKindOf = id => BUILD_KINDS.find(k => k.id === id) || null;
  const buildBase = cid => '/build/' + encodeURIComponent(cid);
  const buildClamp = (text, n) => {
    const s = String(text == null ? '' : text);
    return s.length > n ? s.slice(0, n - 1) + '…' : s;
  };
  const buildPublishWord = on => (on ? 'published, students see it' : 'unpublished, only you see it');
  const qTypeWord = t => (QTYPES.find(x => x.id === t) || {}).label || QTYPE_WORDS[t] || String(t || '');
  const pts = v => { const n = +v; return Number.isFinite(n) ? String(Math.round(n * 100) / 100) : '0'; };
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const handEdited = r => ['html', 'quiz'].filter(k => ((r && r.source) || {})[k] === 'human');
  const editWords = edits => edits.map(e => (e === 'html' ? 'the text' : 'the questions')).join(' and ');
  const sameName = (a, b) => String(a || '').trim().replace(/\s+/g, ' ').toLowerCase()
    === String(b || '').trim().replace(/\s+/g, ' ').toLowerCase();

  /* ------------------------------------------------------------- the area */
  async function openBuild(courseId, rest) {
    rest = Array.isArray(rest) ? rest : [];
    const ext = Studio.buildTabs.filter(t => t && t.id && typeof t.open === 'function');
    const tabs = [{ id: 'home', label: 'Drafts' }]
      .concat(ext.map(t => ({ id: t.id, label: t.label })))
      .concat([{ id: 'manifest', label: 'Course plan file' }, { id: 'rubrics', label: 'Rubrics' }]);
    const tab = tabs.some(t => t.id === rest[0] && t.id !== 'home') ? rest[0] : 'home';
    const seq = (S.buildArea.seq = (S.buildArea.seq || 0) + 1);
    S.buildArea.courseId = String(courseId);
    showView('area');
    // S.course is whatever course was looked at last. A tab opened straight on
    // a Build route, or one that came here from another course's hub, would
    // otherwise name that other course in the crumb above a screen that
    // writes to this one.
    if (typeof ensureCourse === 'function') await ensureCourse(courseId);
    if (seq !== S.buildArea.seq) return;
    crumbs([
      { label: 'Courses', href: '#/' },
      { label: courseTitle(S.course), href: '#/c/' + courseId },
      { label: 'Build' },
    ]);
    $('#headerActions').innerHTML = '';
    areaHead('Build', 'Draft it here, read it here, place it when you are ready. '
      + 'Nothing reaches Canvas until you place it.');
    areaTabs(tabs, tab, id => {
      location.hash = '#/c/' + courseId + '/build' + (id === 'home' ? '' : '/' + id);
    });

    // Each opening paints into its own box. A slow answer for a tab you have
    // already left finds its box disconnected and paints nothing.
    const body = document.createElement('div');
    body.className = 'bdTabBody';
    $('#areaBody').replaceChildren(body);

    const entry = ext.find(t => t.id === rest[0]);
    if (entry) {
      try { return await entry.open(courseId, body, rest.slice(1)); }
      catch (err) {
        if (body.isConnected) {
          body.innerHTML = `<div class="callout bad">This part could not be shown: ${esc(firstLine(err.message))}</div>`;
        }
        return;
      }
    }
    if (rest[0] === 'new') return buildForm(courseId, rest[1] || 'page', body);
    if (rest[0] === 'draft' && rest[1]) return buildReview(courseId, rest[1], body);
    if (rest[0] === 'manifest') return buildManifest(courseId, body);
    if (rest[0] === 'rubrics') return buildRubrics(courseId, body);
    return buildHome(courseId, body);
  }

  function buildSyncBanner(courseId, state, body) {
    const host = body.querySelector('#bdSync');
    if (!host) return;
    const sync = (state && state.sync) || {};
    const did = sync.did || sync.action || '';
    if (did === 'diverged') {
      const who = sync.remote_machine || 'another computer';
      host.innerHTML = `<div class="callout warn">Unpublished drafts, or the course build, also changed on
        ${esc(String(who))}. Nothing has been overwritten yet: choose which copy to keep.
        <div class="foot" style="margin-top:.6rem">
          <button class="btn" id="bdTakeRemote" type="button">Use the Canvas copy</button>
          <button class="btn" id="bdTakeLocal" type="button">Keep this computer's drafts</button>
        </div></div>`;
      const remote = host.querySelector('#bdTakeRemote'), local = host.querySelector('#bdTakeLocal');
      if (remote) remote.onclick = () => {
        if (remote.dataset.armed) return buildResolveSync(courseId, 'remote');
        remote.dataset.armed = '1';
        remote.classList.add('danger');
        remote.textContent = 'Yes, replace this computer\'s drafts';
        const warn = document.createElement('p');
        warn.className = 'hint';
        warn.setAttribute('role', 'status');
        warn.textContent = 'This replaces the drafts and the course build on this computer with the copy from ' + who
          + '. A draft that exists only here is deleted. Click again to go ahead.';
        remote.closest('.callout').appendChild(warn);
      };
      if (local) local.onclick = () => buildResolveSync(courseId, 'local');
      return;
    }
    if (did === 'error') {
      host.innerHTML = `<div class="callout warn">Could not copy drafts to your Canvas
        files: ${esc(sync.reason || sync.detail || 'unknown error')}. They are still saved here.</div>`;
      return;
    }
    if (did === 'picked_up' || did === 'seeded' || did === 'sent' || did === 'in_sync') {
      // What could not be carried from the other PC is said, not dropped in silence.
      const left = (sync.buildout_left_out && sync.buildout_left_out.sentence) || '';
      host.innerHTML = '<p class="hint">Drafts and the course build are saved here and copied to your Canvas files, so another PC signed in as you can pick them up.</p>'
        + (left ? `<div class="callout warn">${esc(left)}</div>` : '');
      return;
    }
    host.innerHTML = '';
  }

  function buildResolveSync(courseId, take) {
    api(buildBase(courseId) + '/sync', { body: { take } })
      .then(() => openBuild(courseId, []))
      .catch(err => setStatus('could not settle the two copies: ' + firstLine(err.message), 'err'));
  }

  /* ------------------------------------------------------------- the home */
  async function buildHome(courseId, body) {
    body.innerHTML = '<p class="muted">Reading drafts…</p>';
    let state;
    try { state = await api(buildBase(courseId) + '/state'); }
    catch (err) {
      if (!body.isConnected) return;
      body.replaceChildren(emptyState('Could not read the Build area: ' + firstLine(err.message)
        + '. Nothing has been changed.', 'Try again', () => buildHome(courseId, body)));
      return;
    }
    if (!body.isConnected) return;
    S.buildArea.state = state;
    const drafts = state.drafts || [];
    body.innerHTML = `
      <div id="bdSync"></div>
      <section aria-labelledby="bdNewH">
        <div class="sectionHead"><h2 id="bdNewH">Something new</h2>
          <span class="hint">Claude writes the first version in the school's house style.
            It is saved here and copied to your Canvas files. Nothing in the course
            changes until you place it.</span></div>
        <div class="cards bdNew">${BUILD_KINDS.map(k => `
          <a class="card bdCard" href="#/c/${esc(courseId)}/build/new/${esc(k.id)}">
            <div class="t">${esc(k.label)}</div><div class="m">${esc(k.blurb)}</div></a>`).join('')}</div>
      </section>
      <section class="hubSection" aria-labelledby="bdDraftsH">
        <div class="sectionHead"><h2 id="bdDraftsH">Drafts</h2>
          <span class="hint">${drafts.length ? esc(drafts.length + ' here, '
            + drafts.filter(d => d.placed).length + ' already placed') : ''}</span></div>
        <div id="bdDrafts"></div>
      </section>`;
    buildSyncBanner(courseId, state, body);
    const host = body.querySelector('#bdDrafts');
    if (!drafts.length) {
      host.replaceChildren(emptyState('No drafts yet. Pick one of the cards above and Claude '
        + 'writes a first version you can read and edit here. Nothing is sent to Canvas until '
        + 'you place it, and placing asks first.'));
      return;
    }
    host.innerHTML = `<div class="gwTableWrap"><table class="gwTable">
      <caption class="srOnly">Every draft in this course, newest first</caption>
      <thead><tr><th scope="col">Title</th><th scope="col">Kind</th><th scope="col">Where it goes</th>
        <th scope="col">Checks</th><th scope="col">State</th><th scope="col">Updated</th>
        <th scope="col"><span class="srOnly">Actions</span></th></tr></thead>
      <tbody>${drafts.map(d => `<tr>
        <th scope="row"><a href="#/c/${esc(courseId)}/build/draft/${esc(d.id)}">${esc(d.title || '(untitled)')}</a>
          ${d.summary ? `<div class="muted">${esc(buildClamp(d.summary, 90))}</div>` : ''}</th>
        <td>${esc((buildKindOf(d.kind) || {}).label || d.kind || '')}
          ${d.questions ? `<span class="muted">· ${esc(d.questions)} questions</span>` : ''}</td>
        <td>${d.module ? esc(d.module) : '<span class="muted">no module yet</span>'}
          ${d.points != null && d.points !== '' ? `<span class="muted"> · ${esc(d.points)} points</span>` : ''}</td>
        <td>${d.scan_ok ? pill('checks pass', 'v-pass')
          : pill((d.scan_failed || 0) + ' to fix', 'v-fail')}</td>
        <td>${d.placed ? pill('placed in Canvas', 'st-pushed') : pill('unpublished draft', 'st-scanned')}</td>
        <td class="muted">${esc(fmtDate(d.updated_at || d.created_at) || '')}</td>
        <td><a class="btn sm" href="#/c/${esc(courseId)}/build/draft/${esc(d.id)}">Open</a></td>
      </tr>`).join('')}</tbody></table></div>`;
  }

  /* -------------------------------------------- module and group pickers */
  /* One picker for the draft form and the review screen. It starts as a text
     box, and becomes a list once the course's modules have been read. A name
     typed by hand is kept: when placing, the server matches it to a module of
     that name, or creates one and says so in the question it asks first. */
  function buildModulePicker(courseId, wrap, opts) {
    const id = opts.id;
    const cur = opts.current || {};
    const hint = opts.hint;
    wrap.innerHTML = `<input id="${esc(id)}" type="text" autocomplete="off"
      placeholder="Reading the module list…" value="${esc(cur.module || '')}">`;
    // An empty course is not a course that could not be read: say which.
    const typed = none => {
      const i = wrap.querySelector('#' + id);
      if (i) i.placeholder = 'Type a module name';
      if (hint) hint.textContent = (none ? 'This course has no modules yet, so type a name for the first one. '
        : 'The module list could not be read, so type the module\'s name. ')
        + 'When you place it, it goes in the module of that name, or a new module is made, and you are told which first.';
    };
    api(buildBase(courseId) + '/modules').then(res => {
      if (!wrap.isConnected) return;
      const rows = (res && res.modules) || [];
      if (!rows.length) { typed(true); return; }
      let pick = '';
      if (cur.module_id && rows.some(m => String(m.id) === String(cur.module_id))) pick = String(cur.module_id);
      else if (cur.module) {
        const hit = rows.find(m => sameName(m.name, cur.module));
        pick = hit ? String(hit.id) : '__new';
      }
      wrap.innerHTML = `<select id="${esc(id)}"><option value="">(no module)</option>${rows.map(m =>
        `<option value="${esc(m.id)}" data-name="${esc(m.name)}"${String(m.id) === pick ? ' selected' : ''}>${
          esc(m.name)}${m.published ? '' : ' (unpublished)'}</option>`).join('')}
        <option value="__new"${pick === '__new' ? ' selected' : ''}>A new module…</option></select>
        <input id="${esc(id)}New" type="text" autocomplete="off" aria-label="Name of the new module"
          placeholder="Name of the new module" value="${esc(pick === '__new' ? cur.module : '')}"
          ${pick === '__new' ? '' : 'hidden'}>`;
      const sel = wrap.querySelector('select'), fresh = wrap.querySelector('#' + id + 'New');
      sel.addEventListener('change', () => {
        fresh.hidden = sel.value !== '__new';
        if (!fresh.hidden) fresh.focus();
      });
    }).catch(() => { if (wrap.isConnected) typed(); });
  }

  function readModulePicker(wrap) {
    const sel = wrap && wrap.querySelector('select');
    if (sel) {
      if (sel.value === '__new') {
        const fresh = wrap.querySelector('input');
        return { module: fresh ? fresh.value.trim() : '', module_id: null };
      }
      const opt = sel.selectedOptions[0];
      return { module: sel.value ? ((opt && opt.dataset.name) || '') : '', module_id: sel.value || null };
    }
    const input = wrap && wrap.querySelector('input');
    return { module: input ? input.value.trim() : '', module_id: null };
  }

  function buildGroupPicker(courseId, wrap, opts) {
    const id = opts.id;
    const cur = String(opts.current || '');
    wrap.innerHTML = `<input id="${esc(id)}" type="text" autocomplete="off" placeholder="(optional)"
      value="${esc(cur)}">`;
    api(buildBase(courseId) + '/groups').then(res => {
      if (!wrap.isConnected) return;
      const rows = (res && res.groups) || [];
      if (!rows.length) return;
      const hit = cur ? rows.find(g => sameName(g.name, cur)) : null;
      const pick = hit ? hit.name : (cur ? '__new' : '');
      wrap.innerHTML = `<select id="${esc(id)}"><option value="">(the default group)</option>${rows.map(g =>
        `<option value="${esc(g.name)}"${g.name === pick ? ' selected' : ''}>${esc(g.name)}</option>`).join('')}
        <option value="__new"${pick === '__new' ? ' selected' : ''}>A new group…</option></select>
        <input id="${esc(id)}New" type="text" autocomplete="off" aria-label="Name of the new assignment group"
          placeholder="Name of the new group" value="${esc(pick === '__new' ? cur : '')}"
          ${pick === '__new' ? '' : 'hidden'}>`;
      const sel = wrap.querySelector('select'), fresh = wrap.querySelector('#' + id + 'New');
      sel.addEventListener('change', () => {
        fresh.hidden = sel.value !== '__new';
        if (!fresh.hidden) fresh.focus();
      });
    }).catch(() => {});
  }

  function readGroupPicker(wrap) {
    const sel = wrap && wrap.querySelector('select');
    if (sel) {
      if (sel.value === '__new') { const f = wrap.querySelector('input'); return f ? f.value.trim() : ''; }
      return sel.value || '';
    }
    const input = wrap && wrap.querySelector('input');
    return input ? input.value.trim() : '';
  }

  /* ------------------------------------------------------------- the form */
  async function buildForm(courseId, kindId, body) {
    const kind = buildKindOf(kindId) || BUILD_KINDS[0];
    const state = S.buildArea.state || await api(buildBase(courseId) + '/state').catch(() => ({}));
    if (!body.isConnected) return;
    S.buildArea.state = state;
    const look = S.buildArea.look || state.default_look || 'clean';
    // Only graded things carry points and an assignment group, and the
    // syllabus is not a module item at all.
    const graded = ['assignment', 'discussion', 'quiz'].includes(kind.id);
    const placed = kind.id !== 'syllabus';
    body.innerHTML = `
      <div class="bdBack"><a class="btn sm" href="#/c/${esc(courseId)}/build">← All drafts</a></div>
      <form class="bdForm" id="bdForm" novalidate>
        <h2 class="bdFormH">New ${esc(kind.label.toLowerCase())}</h2>
        <p class="muted">${esc(kind.blurb)} Claude writes it; you read it before anything is placed.</p>
        <label class="bdField"><span>Title</span>
          <input id="bdTitle" type="text" required autocomplete="off"
            placeholder="What it is called in the module list"></label>
        <div class="bdRow"${placed ? '' : ' hidden'}>
          <label class="bdField"><span>Module</span>
            <span id="bdModuleWrap" class="bdPick"></span>
            <span class="bdHint" id="bdModuleHint">Where it is placed. Leave it as (no module) to leave it out of the modules.</span></label>
          <label class="bdField"><span>Position</span>
            <input id="bdPosition" type="number" min="1" step="1" placeholder="end">
            <span class="bdHint">Which place in that module. Empty means last.</span></label>
        </div>
        <div class="bdRow"${graded ? '' : ' hidden'}>
          <label class="bdField"><span>Points</span>
            <input id="bdPoints" type="number" min="0" step="0.5" placeholder="0"></label>
          <label class="bdField"><span>Assignment group</span>
            <span id="bdGroupWrap" class="bdPick"></span></label>
        </div>
        <fieldset class="bdField bdLooks">
          <legend>Look</legend>
          <div class="bdLookRow" role="radiogroup" aria-label="Look">${BUILD_LOOKS.map(l => `
            <button type="button" class="bdLook" role="radio" data-look="${esc(l.id)}"
              aria-checked="${l.id === look}"><b>${esc(l.label)}</b>
              <span class="bdHint">${esc(l.hint)}</span></button>`).join('')}</div>
        </fieldset>
        <label class="bdField"><span>Brief</span>
          <textarea id="bdBrief" rows="5" placeholder="What it should cover, who it is for, anything it must say. The more you put here, the less you rewrite."></textarea></label>
        <label class="tick bdPublish"><input type="checkbox" id="bdPublish">
          Publish it when it is placed</label>
        <p class="muted bdNote">Left unticked, it is placed unpublished: it is in the course, and
          no student can see it until you publish it yourself.</p>
        <div class="bdActs">
          <button class="btn ai" type="submit" id="bdGo">Draft with Claude</button>
          <span class="hint">Nothing is sent to Canvas by this button.</span>
        </div>
      </form>`;

    body.querySelectorAll('.bdLook').forEach(btn => {
      btn.onclick = () => {
        S.buildArea.look = btn.dataset.look;
        body.querySelectorAll('.bdLook').forEach(b => b.setAttribute('aria-checked', String(b === btn)));
      };
    });
    S.buildArea.look = look;

    const modWrap = body.querySelector('#bdModuleWrap');
    const groupWrap = body.querySelector('#bdGroupWrap');
    buildModulePicker(courseId, modWrap, { id: 'bdModule', hint: body.querySelector('#bdModuleHint') });
    buildGroupPicker(courseId, groupWrap, { id: 'bdGroup' });

    body.querySelector('#bdForm').onsubmit = ev => {
      ev.preventDefault();
      const titleEl = body.querySelector('#bdTitle');
      const title = (titleEl.value || '').trim();
      if (!title) { setStatus('give it a title first', 'err'); titleEl.focus(); return; }
      const where = placed ? readModulePicker(modWrap) : { module: '', module_id: null };
      const val = sel => body.querySelector(sel).value;
      const form = {
        kind: kind.id, title, look: S.buildArea.look,
        module: where.module, module_id: where.module_id,
        position: val('#bdPosition') ? +val('#bdPosition') : null,
        points: val('#bdPoints') ? +val('#bdPoints') : null,
        group: graded ? readGroupPicker(groupWrap) : '',
        publish: body.querySelector('#bdPublish').checked,
        brief: val('#bdBrief') || '',
      };
      runJob('Drafting the ' + kind.label.toLowerCase() + ' “' + buildClamp(title, 40) + '”',
        () => api(buildBase(courseId) + '/draft', { body: form }),
        res => {
          const id = res && (res.id || (res.draft && res.draft.id));
          S.buildArea.state = null;
          if (id) location.hash = '#/c/' + courseId + '/build/draft/' + id;
          else setStatus('the draft came back without an id', 'err');
        }, { autoClose: true });
    };
    const first = body.querySelector('#bdTitle');
    if (first) first.focus();
  }

  /* ----------------------------------------------------------- the review */
  async function buildReview(courseId, draftId, body, opts) {
    opts = opts || {};
    if (!opts.quiet) body.innerHTML = '<p class="muted">Reading the draft…</p>';
    let record, preview;
    try {
      record = (await api(buildBase(courseId) + '/drafts/' + encodeURIComponent(draftId))).draft;
      preview = await api(buildBase(courseId) + '/drafts/' + encodeURIComponent(draftId) + '/preview')
        .catch(() => ({ html: record.html || '' }));
    } catch (err) {
      if (!body.isConnected) return;
      body.replaceChildren(emptyState('That draft could not be read: ' + firstLine(err.message),
        'All drafts', () => { location.hash = '#/c/' + courseId + '/build'; }));
      return;
    }
    if (!body.isConnected) return;
    const kind = buildKindOf(record.kind) || {};
    const findings = record.findings || {};
    const style = findings.style || {};
    const quiz = findings.quiz;
    const placed = record.placed;
    const graded = GRADED.includes(record.kind);
    const inModules = record.kind !== 'syllabus';
    const edits = handEdited(record);
    const back = record.buildout
      ? `<a class="btn sm" href="#/c/${esc(courseId)}/build/course">← The course build</a>`
      : `<a class="btn sm" href="#/c/${esc(courseId)}/build">← All drafts</a>`;
    const points = (record.assignment || {}).points;
    const againSays = placed
      ? 'This draft is already in the course, so the new version is saved as a new draft and this one stays as it is.'
      : edits.length
        ? `You have changed ${editWords(edits)} by hand, so you are asked before anything of yours is replaced.`
        : 'Claude\'s new version replaces this draft.';

    body.innerHTML = `
      <div class="bdBack">${back}</div>
      <div class="bdHead">
        <h2 id="bdTitleH" tabindex="-1">${esc(record.title || '(untitled)')}</h2>
        <span class="hint">${esc(kind.label || record.kind || '')}
          ${record.module ? '· ' + esc(record.module) : ''}
          ${record.look ? '· ' + esc(record.look) + ' look' : ''}</span>
        <span class="spacer"></span>
        ${placed ? pill('placed in Canvas', 'st-pushed') : pill('draft only, not in Canvas yet', 'st-scanned')}
      </div>
      ${placed ? `<div class="callout">This draft was placed on
        ${esc((placed.placed_at || '').slice(0, 10))}.
        ${placed.html_url ? `<a href="${esc(placed.html_url)}" target="_blank" rel="noopener">Open it in Canvas</a>.` : ''}
        Editing it here does not change what is in Canvas. To put a second copy in the course,
        use Draft it again with Claude below: that makes a new draft and leaves this one as it is.</div>` : ''}
      <div class="bdChips" id="bdChips"></div>
      <div id="bdRepairBox"></div>
      <div class="bdPanes">
        <section aria-labelledby="bdPrevH">
          <h3 id="bdPrevH" class="gwH">How it will read</h3>
          <div class="paperFrame canvasPage"><div class="canvasHtml asIs">${(preview && preview.html) || ''}</div></div>
        </section>
        <section aria-labelledby="bdEditH">
          <h3 id="bdEditH" class="gwH" tabindex="-1">The body</h3>
          <label class="srOnly" for="bdHtml">The draft's HTML</label>
          <textarea id="bdHtml" class="bdHtml${edits.includes('html') ? ' edited' : ''}" rows="18" spellcheck="false">${esc(record.html || '')}</textarea>
          <div class="bdEditFoot">
            <span class="hint" id="bdEditHint">${edits.includes('html')
              ? 'Edited by you. Drafting again asks before replacing your changes.'
              : 'Edit it and the border turns blue: it is marked as yours, and drafting again asks before replacing it.'}</span>
            <span class="spacer"></span>
            <button class="btn" type="button" id="bdSave" disabled>Save and re-check</button>
          </div>
          <details class="bdRaw"><summary>The HTML as it will be sent</summary>
            <pre class="bdRawPre">${esc(record.html || '')}</pre></details>
        </section>
      </div>
      ${record.kind === 'quiz' ? `<section class="bdQuiz" aria-labelledby="bdQuizH">
        <h3 id="bdQuizH" class="gwH" tabindex="-1">Questions</h3>
        <p class="muted">Read and change every question here. The correct answer is the one marked
          Correct answer. Save and re-check runs the checks again; nothing is sent to Canvas.</p>
        <div id="bdQEditor"></div>
        <div class="bdActs">
          <button class="btn" type="button" id="bdQSave" disabled>Save and re-check</button>
          <span class="hint" id="bdQHint">${edits.includes('quiz') ? 'Questions edited by you.' : ''}</span>
        </div></section>` : ''}
      <section class="bdWhere" aria-labelledby="bdWhereH">
        <h3 id="bdWhereH" class="gwH" tabindex="-1">Where it goes</h3>
        ${inModules ? `
        <div class="bdRow">
          <label class="bdField"><span>Module</span>
            <span id="bdWModuleWrap" class="bdPick"></span>
            <span class="bdHint" id="bdWModuleHint">Leave it as (no module) to leave it out of the modules.</span></label>
          <label class="bdField"><span>Position</span>
            <input id="bdWPosition" type="number" min="1" step="1" placeholder="end"
              value="${esc(record.position == null ? '' : record.position)}">
            <span class="bdHint">Which place in that module. Empty means last.</span></label>
        </div>
        <div class="bdRow"${graded ? '' : ' hidden'}>
          <label class="bdField"><span>Points</span>
            <input id="bdWPoints" type="number" min="0" step="0.5"
              value="${esc(points == null ? '' : points)}"></label>
          <label class="bdField"><span>Assignment group</span>
            <span id="bdWGroupWrap" class="bdPick"></span>
            <span class="bdHint">A name the course does not have yet makes a new group; you are told before it is made.</span></label>
        </div>
        <label class="tick bdPublish"><input type="checkbox" id="bdWPublish"${record.publish ? ' checked' : ''}>
          Publish it when it is placed</label>` : `
        <p class="muted">A syllabus is not part of the modules: placing it replaces the course's syllabus.
          The current syllabus is saved on this computer first.</p>`}
        ${inModules ? `<div class="bdActs">
          <button class="btn" type="button" id="bdWSave" disabled>Save where it goes</button>
          <span class="hint">${placed ? 'This draft is already in the course; these settings are used if you draft it again.'
            : 'Saved here only. Nothing is sent to Canvas.'}</span>
        </div>` : ''}
      </section>
      <section class="bdAgain" aria-labelledby="bdAgainH">
        <h3 id="bdAgainH" class="gwH">Draft it again with Claude</h3>
        <p class="muted">Claude writes a new version from the brief below and the settings under Where it goes.
          ${esc(againSays)} Nothing is sent to Canvas.</p>
        <label class="bdField"><span>Brief</span>
          <textarea id="bdAgainBrief" rows="4" placeholder="What it should cover, who it is for, anything it must say.">${esc(record.brief || '')}</textarea></label>
        <div class="bdActs">
          <button class="btn ai" type="button" id="bdAgainGo">Draft it again with Claude</button>
        </div>
      </section>
      <div class="bdActs bdPlaceRow">
        <button class="btn danger" type="button" id="bdPlace">Place in course…</button>
        <span class="hint">${esc(buildPublishWord(!!record.publish))}. You are asked first, and the
          question names exactly what will be created, including any new module or assignment group.</span>
        <span class="spacer"></span>
        <button class="btn sm" type="button" id="bdDelete">Delete this draft</button>
      </div>`;

    const q = sel => body.querySelector(sel);
    buildChips(q('#bdChips'), style, quiz);

    /* What has changed on screen and not been saved. One save sends all of
       it, so saving the questions never throws away an edit to the text. */
    const dirty = { html: false, where: false, brief: false };
    const area = q('#bdHtml');
    const save = q('#bdSave');
    area.oninput = () => {
      area.classList.add('edited');
      dirty.html = true;
      save.disabled = false;
      q('#bdEditHint').textContent = 'Edited by you, not saved yet. Save and re-check runs the same checks again; '
        + 'nothing is sent to Canvas.';
    };

    let editor = null;
    if (record.kind === 'quiz') {
      editor = quizEditor(q('#bdQEditor'), record, quiz, {
        quizPoints: () => {
          const el = q('#bdWPoints');
          const v = el && el.value !== '' ? +el.value : points;
          return v == null || v === '' || !Number.isFinite(+v) ? null : +v;
        },
        onDirty: () => {
          q('#bdQSave').disabled = false;
          q('#bdQHint').textContent = 'Changed, not saved yet. Save and re-check to check them again.';
        },
      });
    }

    if (inModules) {
      const modWrap = q('#bdWModuleWrap');
      const groupWrap = q('#bdWGroupWrap');
      buildModulePicker(courseId, modWrap, { id: 'bdWModule', hint: q('#bdWModuleHint'),
        current: { module: record.module, module_id: record.module_id } });
      if (graded) buildGroupPicker(courseId, groupWrap, { id: 'bdWGroup', current: record.group || '' });
      const where = q('.bdWhere');
      const touched = () => { dirty.where = true; q('#bdWSave').disabled = false; };
      where.addEventListener('input', touched);
      where.addEventListener('change', touched);
      const ptsEl = q('#bdWPoints');
      if (ptsEl && editor) ptsEl.addEventListener('input', () => editor.totals());
    }
    q('#bdAgainBrief').addEventListener('input', () => { dirty.brief = true; });

    const isDirty = () => dirty.html || dirty.where || dirty.brief || !!(editor && editor.dirty());
    const readWhere = () => {
      const m = readModulePicker(q('#bdWModuleWrap'));
      const posEl = q('#bdWPosition'), ptsEl = q('#bdWPoints');
      const out = {
        module: m.module, module_id: m.module_id || '',
        position: posEl && posEl.value ? +posEl.value : '',
        publish: !!(q('#bdWPublish') && q('#bdWPublish').checked),
      };
      if (graded) {
        out.group = readGroupPicker(q('#bdWGroupWrap'));
        if (ptsEl && ptsEl.value !== '') out.points = +ptsEl.value;
      }
      return out;
    };
    const saveAll = async () => {
      const change = { id: draftId };
      if (dirty.html) change.html = area.value;
      if (editor && editor.dirty()) {
        change.quiz = Object.assign({}, record.quiz || {}, { questions: editor.questions() });
      }
      if (dirty.where && inModules) Object.assign(change, readWhere());
      if (dirty.brief) change.brief = q('#bdAgainBrief').value;
      const res = await api(buildBase(courseId) + '/drafts', { body: change });
      S.buildArea.state = null;
      return res.draft;
    };
    const buttons = () => ['#bdSave', '#bdQSave', '#bdWSave', '#bdAgainGo', '#bdPlace'].map(q).filter(Boolean);
    const doSave = focusId => {
      buttons().forEach(b => { b.disabled = true; });
      saveAll().then(rec => {
        const f = (rec && rec.findings) || {};
        setStatus('saved here and checked again; nothing was sent to Canvas', 'ok');
        announce(f.ok ? 'Saved. Every check passes.' : 'Saved. Some checks still need fixing.');
        if (body.isConnected) buildReview(courseId, draftId, body, { focus: focusId, quiet: true });
      }).catch(err => {
        if (body.isConnected) buildReview.restore(buttons(), dirty, editor, q);
        setStatus('could not save: ' + firstLine(err.message), 'err');
      });
    };
    save.onclick = () => doSave('bdEditH');
    if (q('#bdQSave')) q('#bdQSave').onclick = () => doSave('bdQuizH');
    if (q('#bdWSave')) q('#bdWSave').onclick = () => doSave('bdWhereH');

    q('#bdAgainGo').onclick = async () => {
      let rec = record;
      if (isDirty()) {
        try { rec = await saveAll(); }
        catch (err) { setStatus('could not save your changes first: ' + firstLine(err.message), 'err'); return; }
        if (!body.isConnected) return;
      }
      const brief = q('#bdAgainBrief').value;
      const mine = handEdited(rec);
      if (rec.placed) return buildAgain(courseId, draftId, body, { brief, mode: 'new' }, rec);
      if (!mine.length) return buildAgain(courseId, draftId, body, { brief, mode: 'replace' }, rec);
      const dialog = openModal(`
        <h3>Keep your changes?</h3>
        <p>You have changed ${esc(editWords(mine))} of “${esc(rec.title || '')}” by hand.
          Drafting again with Claude writes a new version of it.</p>
        <p class="muted">The safe choice keeps your draft exactly as it is and saves Claude's version
          as a second draft, so you can compare them. Nothing is sent to Canvas either way.</p>
        <div class="foot">
          <span class="spacer"></span>
          <button class="btn" type="button" data-again="cancel">Cancel</button>
          <button class="btn danger" type="button" data-again="replace">Replace mine with Claude's</button>
          <button class="btn primary" type="button" data-again="new" autofocus>Keep mine, save Claude's as a new draft</button>
        </div>`, { cls: 'narrow', label: 'Keep your changes?' });
      dialog.querySelectorAll('[data-again]').forEach(btn => {
        btn.onclick = () => {
          const pick = btn.dataset.again;
          closeModal();
          if (pick === 'new') buildAgain(courseId, draftId, body, { brief, mode: 'new' }, rec);
          else if (pick === 'replace') buildAgain(courseId, draftId, body, { brief, mode: 'replace', replace_edits: true }, rec);
          else setStatus('nothing was drafted', 'ok');
        };
      });
    };

    q('#bdPlace').onclick = () => {
      if (isDirty()) {
        setStatus('save your changes first: placing uses what is saved', 'err');
        announce('You have changes that are not saved. Save them first: placing uses what is saved.');
        return;
      }
      const failed = (style.failed || []).concat((quiz && quiz.failed) || []);
      if (failed.length) {
        banner('warn', '<b>This draft does not pass the checks yet.</b> ' + esc(failed[0])
          + ' Fix it above and save, or the server will refuse to place it.');
        setStatus('the checks have to pass before it can be placed', 'err');
        return;
      }
      runJobConfirmed('Placing “' + buildClamp(record.title, 40) + '” in the course',
        token => api(buildBase(courseId) + '/place', {
          body: {
            id: draftId, module_id: record.module_id || null, position: record.position,
            publish: !!record.publish, group: record.group || null,
            module_name: record.module || '', confirm: token,
          },
        }),
        res => {
          const url = res && res.placed && res.placed.html_url;
          setStatus('placed in the course', 'ok');
          announce('The draft was placed in the course');
          if (url) banner('warn', '<b>Placed.</b> <a href="' + esc(url)
            + '" target="_blank" rel="noopener">Open it in Canvas</a>');
          S.buildArea.state = null;
          if (body.isConnected) buildReview(courseId, draftId, body);
        },
        { title: 'Create this in the live course?', verb: 'Yes, create it' });
    };

    q('#bdDelete').onclick = () => {
      askConfirm({ summary: 'Delete the draft “' + (record.title || '') + '” from this '
        + 'computer and from the copy in your Canvas files. The live course is not touched.' },
      () => api(buildBase(courseId) + '/drafts/' + encodeURIComponent(draftId) + '/delete', { body: {} })
        .then(() => { S.buildArea.state = null; setStatus('draft deleted', 'ok'); location.hash = '#/c/' + courseId + '/build'; })
        .catch(err => setStatus('could not delete: ' + firstLine(err.message), 'err')),
      { title: 'Delete this draft?', verb: 'Yes, delete it',
        note: 'Removes the draft here and the copy in your Canvas files. Nothing in the course changes.' });
    };

    buildRepair(courseId, draftId, body, record, preview, { isDirty, saveAll, area });

    if (opts.focus) {
      const el = q('#' + opts.focus);
      if (el) el.focus();
    }
  }
  /* After a failed save the buttons come back as they were. */
  buildReview.restore = (buttons, dirty, editor, q) => {
    buttons.forEach(b => { b.disabled = false; });
    if (!dirty.html && q('#bdSave')) q('#bdSave').disabled = true;
    if (!(editor && editor.dirty()) && q('#bdQSave')) q('#bdQSave').disabled = true;
    if (!dirty.where && q('#bdWSave')) q('#bdWSave').disabled = true;
  };

  /* Draft it again, as a job. A new draft opens on its own screen; the same
     draft repaints here. */
  function buildAgain(courseId, draftId, body, ask, rec) {
    runJob('Drafting “' + buildClamp(rec.title || '', 40) + '” again',
      () => api(buildBase(courseId) + '/drafts/' + encodeURIComponent(draftId) + '/again', { body: ask }),
      res => {
        S.buildArea.state = null;
        const said = (res && res.said) || 'Drafted again. Nothing was sent to Canvas.';
        setStatus(said, 'ok');
        announce(said);
        const id = res && res.id;
        if (id && id !== draftId) location.hash = '#/c/' + courseId + '/build/draft/' + id;
        else if (body.isConnected) buildReview(courseId, draftId, body, { focus: 'bdTitleH' });
      }, { autoClose: true });
  }

  /* ------------------------------------------------- fix what was found */
  /* Beside the checks: one button that fixes what the checks found without
     changing a word a reader sees, then says in plain words what it fixed and
     what is still to do. A picture with no description is never guessed: a
     box per picture asks the designer what it shows and saves that into the
     page through the ordinary save, then checks again. Nothing here reaches
     Canvas. The last result is kept so it survives the repaint. */
  function buildRepair(courseId, draftId, body, record, preview, ctx) {
    const host = body.querySelector('#bdRepairBox');
    if (!host) return;
    const findings = record.findings || {};
    const style = findings.style || {};
    const quiz = findings.quiz;
    const failing = (style.failed || []).length + ((quiz && quiz.failed) || []).length;
    const last = S.buildArea.repaired && S.buildArea.repaired.id === draftId ? S.buildArea.repaired.res : null;
    const altBad = (style.chips || []).some(c => c.id === 'alt' && c.state === 'fail');
    if (!failing && !last) { host.innerHTML = ''; return; }
    host.innerHTML = `<section class="bdRepair" aria-labelledby="bdRepairH">
        <h3 id="bdRepairH" class="gwH" tabindex="-1">${failing ? 'Fix what the checks found' : 'The checks pass'}</h3>
        ${failing ? `<p class="muted">Fixes what can be fixed without changing a single word a reader sees.
          What code can fix exactly is fixed first; Claude is asked only for what is left, and its fix is
          thrown away if any word changes. Saved on this computer only; nothing is sent to Canvas.</p>
        <div class="bdActs">
          <button class="btn ai" type="button" id="bdRepairGo">Fix what the checks found</button>
        </div>` : ''}
        <div id="bdRepairSaid" class="bdRepairSaid" role="status">${last ? buildRepairSaid(last) : ''}</div>
        <div id="bdPics"></div>
      </section>`;
    const go = host.querySelector('#bdRepairGo');
    if (go) {
      go.onclick = async () => {
        let rec = record;
        if (ctx.isDirty()) {
          try { rec = await ctx.saveAll(); }
          catch (err) { setStatus('could not save your changes first: ' + firstLine(err.message), 'err'); return; }
          if (!body.isConnected) return;
        }
        buildRepairRun(courseId, draftId, body, rec, {});
      };
    }
    if (altBad) buildPictures(courseId, draftId, body, host.querySelector('#bdPics'), preview, ctx);
  }

  /* The result, readable without knowing HTML: what was fixed, what Claude
     fixed, anything not kept, and what is still to do and where. */
  function buildRepairSaid(res) {
    const list = items => `<ul class="bdRepairList">${items.map(t => `<li>${esc(t)}</li>`).join('')}</ul>`;
    const out = [];
    if ((res.fixed || []).length) out.push(`<p><b>Fixed:</b></p>${list(res.fixed)}`);
    if ((res.claude_fixed || []).length) out.push(`<p><b>Claude fixed, without changing a word:</b></p>${list(res.claude_fixed)}`);
    if (res.thrown_away) out.push(`<p class="bdRepairNot"><b>Not kept:</b> ${esc(res.thrown_away)}</p>`);
    if ((res.todo || []).length) {
      out.push(`<p><b>Still to do:</b></p>${list(res.todo.map(t => t.what))}`);
      (res.next || []).forEach(s => out.push(`<p class="bdRepairNext">${esc(s)}</p>`));
    }
    if (!out.length) out.push(`<p>${esc(res.said || '')}</p>`);
    else if (res.passes) out.push('<p><b>Every check passes now.</b></p>');
    return out.join('');
  }

  /* Start the fix. A draft whose text was changed by hand answers 409 before
     anything changes, and the person chooses, as with Draft it again. */
  function buildRepairRun(courseId, draftId, body, record, ask) {
    const url = buildBase(courseId) + '/drafts/' + encodeURIComponent(draftId) + '/repair';
    const title = 'Fixing “' + buildClamp(record.title || '', 40) + '”';
    setStatus('fixing what the checks found…');
    api(url, { body: ask || {} }).then(started => {
      runJob(title, () => Promise.resolve(started), res => {
        S.buildArea.state = null;
        S.buildArea.repaired = { id: draftId, res: res || {} };
        const said = (res && res.said) || 'Done. Nothing was sent to Canvas.';
        setStatus(firstLine(said), 'ok');
        announce(said);
        if (body.isConnected) buildReview(courseId, draftId, body, { quiet: true, focus: 'bdRepairH' });
      }, { autoClose: true });
    }).catch(err => {
      if (err.status === 409 && err.body) return buildRepairAsk(courseId, draftId, body, record, err.body);
      setStatus('could not fix it: ' + firstLine(err.message), 'err');
    });
  }

  function buildRepairAsk(courseId, draftId, body, record, info) {
    const safe = info.safe || [];
    const dialog = openModal(`
      <h3>Your own changes</h3>
      <p>You have changed the text of “${esc(record.title || '')}” by hand.</p>
      ${safe.length ? `<p>These can be fixed without touching a word of yours:</p>
        <ul class="bdProblems">${safe.map(s => `<li>${esc(s)}</li>`).join('')}</ul>`
        : '<p>Nothing on it can be fixed without Claude.</p>'}
      <p class="muted">The rest needs Claude to rework how the page is put together. Claude is told to change
        no words, and its fix is thrown away if a single word a reader sees changes. Nothing is sent to Canvas
        either way.</p>
      <div class="foot">
        <span class="spacer"></span>
        <button class="btn" type="button" data-fix="cancel">Cancel</button>
        ${safe.length ? '<button class="btn primary" type="button" data-fix="safe" autofocus>Fix only those</button>' : ''}
        <button class="btn ai" type="button" data-fix="claude"${safe.length ? '' : ' autofocus'}>Let Claude fix the rest too</button>
      </div>`, { cls: 'narrow', label: 'Your own changes' });
    dialog.querySelectorAll('[data-fix]').forEach(btn => {
      btn.onclick = () => {
        const pick = btn.dataset.fix;
        closeModal();
        if (pick === 'safe') buildRepairRun(courseId, draftId, body, record, { mode: 'safe' });
        else if (pick === 'claude') buildRepairRun(courseId, draftId, body, record, { let_claude: true });
        else setStatus('nothing was changed', 'ok');
      };
    });
  }

  /* An alt text written into the HTML: quotes, angle brackets, ampersands and
     anything outside plain ASCII as entities, so the checks stay happy. */
  function altEscape(text) {
    let out = '';
    for (const ch of String(text)) {
      const cp = ch.codePointAt(0);
      if (ch === '&') out += '&amp;';
      else if (ch === '"') out += '&quot;';
      else if (ch === '<') out += '&lt;';
      else if (ch === '>') out += '&gt;';
      else if (cp > 126 || cp < 32) out += '&#' + cp + ';';
      else out += ch;
    }
    return out;
  }
  /* One <img> tag, read with its quotes so a ">" inside a description does not
     end it; a tag too malformed for that is still taken the plain way. The same
     pattern as repair.py's _IMG, so both number the pictures the same way. */
  const IMG_TAG = /<img\b((?:\s+[^\s=\/>"']+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?)*)\s*\/?>|<img\b([^>]*)>/gi;
  const IMG_ATTR = /(\s+)([^\s=\/>"']+)(\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  function imgAttrs(tag, a1, a2) { return a1 !== undefined ? a1 : (a2 || ''); }
  /* The address of every picture in the text, in order (null when it has none). */
  function picSrcs(html) {
    const out = [];
    String(html).replace(IMG_TAG, (tag, a1, a2) => {
      let src = null;
      imgAttrs(tag, a1, a2).replace(IMG_ATTR, (m, sp, name, eq, dq, sq, bare) => {
        if (src === null && name.toLowerCase() === 'src' && eq) src = dq !== undefined ? dq : (sq !== undefined ? sq : bare);
        return m;
      });
      out.push(src);
      return tag;
    });
    return out;
  }
  /* Set the description of the picture at `index`, counted the way the
     checks count pictures (every <img> in order). */
  function setAlt(html, index, text) {
    let i = -1;
    return String(html).replace(IMG_TAG, (tag, a1, a2) => {
      i += 1;
      if (i !== index) return tag;
      const attrs = imgAttrs(tag, a1, a2);
      const tail = tag.slice(4 + attrs.length);
      const val = 'alt="' + altEscape(text) + '"';
      let done = false;
      const next = attrs.replace(IMG_ATTR, (m, sp, name) => {
        if (done || name.toLowerCase() !== 'alt') return m;
        done = true;
        return sp + val;
      });
      return done ? '<img' + next + tail : '<img ' + val + attrs + tail;
    });
  }

  async function buildPictures(courseId, draftId, body, host, preview, ctx) {
    if (!host) return;
    let pics;
    try {
      pics = (await api(buildBase(courseId) + '/drafts/' + encodeURIComponent(draftId) + '/pictures')).pictures || [];
    } catch (err) {
      if (host.isConnected) host.innerHTML = `<p class="muted">The pictures could not be listed: ${esc(firstLine(err.message))}</p>`;
      return;
    }
    if (!host.isConnected) return;
    const bad = pics.filter(p => p.problem);
    if (!bad.length) { host.innerHTML = ''; return; }
    // The pictures as the preview shows them (already made safe by the server).
    const tpl = document.createElement('template');
    tpl.innerHTML = (preview && preview.html) || '';
    const shown = Array.from(tpl.content.querySelectorAll('img'));
    const canShow = shown.length === pics.length;
    host.innerHTML = `<fieldset class="bdPicsBox">
        <legend>Say what each picture shows</legend>
        <p class="muted">A short description for a student who cannot see it: what the picture shows and why it
          is there, in at most 110 letters. Not the file name. If it only decorates the page, tick the box instead.</p>
        ${bad.map(p => {
          const n = p.index + 1;
          return `<div class="bdPic" data-pic="${p.index}">
            <div class="bdPicShow" id="bdPicShow${n}">${canShow ? '' : '<span class="muted">This picture cannot be shown here. See How it will read below.</span>'}</div>
            <div class="bdPicFields">
              <label class="bdField"><span>Picture ${n}: what does it show?</span>
                <input type="text" maxlength="110" data-picalt="${p.index}" aria-describedby="bdPicNote${n}"
                  value="${esc(p.problem === 'long' ? (p.alt || '') : '')}"></label>
              <span class="bdHint" id="bdPicNote${n}">${esc(p.words)}${p.problem === 'filename' && p.alt
                ? ' (' + esc(p.alt) + ')' : ''}</span>
              <label class="tick"><input type="checkbox" data-picdeco="${p.index}">
                It is only decoration: it shows nothing a student needs</label>
            </div></div>`;
        }).join('')}
        <div class="bdActs">
          <button class="btn primary" type="button" id="bdPicSave">Save the descriptions and re-check</button>
          <span class="hint" id="bdPicHint">Saved on this computer only; nothing is sent to Canvas.</span>
        </div>
      </fieldset>`;
    if (canShow) {
      bad.forEach(p => {
        const img = shown[p.index];
        const box = host.querySelector('#bdPicShow' + (p.index + 1));
        if (!img || !box || !img.getAttribute('src')) {
          if (box) box.innerHTML = '<span class="muted">This picture cannot be shown here.</span>';
          return;
        }
        const src = img.getAttribute('src');
        const copy = document.createElement('img');
        copy.alt = '';
        copy.loading = 'lazy';
        // A picture kept somewhere else on the web is not loaded into this page.
        // An empty square tells the designer nothing, so say so and give the way to see it.
        copy.onerror = () => {
          if (!box.isConnected) return;
          let name = String(src).split(/[?#]/)[0].split('/').pop() || 'the picture';
          try { name = decodeURIComponent(name); } catch (e) { /* keep it as written */ }
          box.innerHTML = '<span class="muted">This picture cannot be shown here.</span> '
            + (/^https?:\/\//i.test(src)
              ? `<a href="${esc(src)}" target="_blank" rel="noopener">Open ${esc(name)} (opens in a new tab)</a>`
              : `<span class="muted">${esc(name)}</span>`);
        };
        copy.src = src;
        box.appendChild(copy);
      });
    }
    host.querySelectorAll('[data-picdeco]').forEach(box => {
      box.addEventListener('change', () => {
        const input = host.querySelector('[data-picalt="' + box.dataset.picdeco + '"]');
        if (input) input.disabled = box.checked;
      });
    });
    host.querySelector('#bdPicSave').onclick = () => {
      let html = ctx.area.value;
      // The list was made from the saved draft; the body box may hold changes
      // since. Write only when its pictures are the ones listed, in the same
      // order, so no description lands on the wrong picture.
      const nowSrcs = picSrcs(html);
      if (nowSrcs.length !== pics.length
          || nowSrcs.some((s, k) => s !== (pics[k].src == null ? null : pics[k].src))) {
        setStatus('the pictures in the body box are not the ones listed here: one was added, taken out or moved '
          + 'since. Nothing was saved. Save your changes first, then say what each picture shows again', 'err');
        return;
      }
      let count = 0;
      for (const p of bad) {
        const input = host.querySelector('[data-picalt="' + p.index + '"]');
        const deco = host.querySelector('[data-picdeco="' + p.index + '"]');
        const text = input ? input.value.trim() : '';
        if (deco && deco.checked) { html = setAlt(html, p.index, ''); count += 1; continue; }
        if (!text) continue;
        if (/\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(text)) {
          setStatus('picture ' + (p.index + 1) + ': say what it shows, not its file name', 'err');
          input.focus();
          return;
        }
        html = setAlt(html, p.index, text);
        count += 1;
      }
      if (!count) {
        setStatus('type what a picture shows first, or tick that it is only decoration', 'err');
        const first = host.querySelector('[data-picalt]');
        if (first) first.focus();
        return;
      }
      const btn = host.querySelector('#bdPicSave');
      btn.disabled = true;
      api(buildBase(courseId) + '/drafts', { body: { id: draftId, html } }).then(res => {
        S.buildArea.state = null;
        const ok = res && res.draft && res.draft.findings && res.draft.findings.ok;
        const said = (count === 1 ? 'The description is saved' : count + ' descriptions are saved')
          + ' and the checks ran again. ' + (ok ? 'Every check passes now.' : 'Some checks still need a fix.')
          + ' Nothing was sent to Canvas.';
        S.buildArea.repaired = { id: draftId, res: { said, passes: !!ok, fixed: [], todo: [] } };
        setStatus(firstLine(said), 'ok');
        announce(said);
        if (body.isConnected) buildReview(courseId, draftId, body, { quiet: true, focus: 'bdRepairH' });
      }).catch(err => {
        btn.disabled = false;
        setStatus('could not save the descriptions: ' + firstLine(err.message), 'err');
      });
    };
  }

  /* ------------------------------------------------------ question editor */
  /* Every question with its text, type, points and answers. Edits stay on
     this screen until Save and re-check sends the whole quiz back. The
     correct answer is a labelled radio button and the words "Correct answer",
     never colour alone. Problems from the last check sit with the question
     they are about, and move with it. */
  function quizEditor(host, record, findings, hooks) {
    const per = (findings && findings.questions) || [];
    const raw = ((record.quiz || {}).questions) || [];
    const qs = raw.map((r, i) => Object.assign(qFrom(r), {
      found: { failed: ((per[i] || {}).failed) || [], warned: ((per[i] || {}).warned) || [] }, stale: false,
    }));
    let changed = false;
    const perMsgs = [];
    per.forEach(p => (p.failed || []).forEach(m => perMsgs.push(m)));
    const general = ((findings && findings.failed) || []).filter(f => !perMsgs.some(m => f.endsWith(': ' + m)));

    function qFrom(r) {
      r = r || {};
      const type = r.type || r.question_type || 'multiple_choice_question';
      const answers = (r.answers || []).map(a => {
        if (Array.isArray(a)) return { text: String(a[0] == null ? '' : a[0]), correct: +a[1] > 0 };
        if (a && typeof a === 'object') {
          const text = a.text != null ? a.text : (a.answer_text != null ? a.answer_text : '');
          const correct = ('correct' in a) ? !!a.correct : +(a.weight != null ? a.weight : (a.answer_weight || 0)) > 0;
          return { text: String(text), correct };
        }
        return { text: String(a == null ? '' : a), correct: false };
      });
      const p = r.points != null ? r.points : (r.points_possible != null ? r.points_possible : 1);
      return { name: r.name || r.question_name || '', text: String(r.text != null ? r.text : (r.question_text || '')),
        type, points: p, answers };
    }
    function qOut(x) {
      const out = { text: x.text, type: x.type, points: Number.isFinite(+x.points) ? +x.points : 0 };
      if (x.name) out.name = x.name;
      if (!NO_ANSWERS.includes(x.type)) {
        out.answers = x.answers.map(a => ({ text: a.text,
          correct: x.type === 'short_answer_question' ? true : !!a.correct }));
      }
      return out;
    }
    function touch(x) {
      if (x) x.stale = true;
      if (!changed) { changed = true; if (hooks.onDirty) hooks.onDirty(); }
    }
    function retype(x, type) {
      const prev = x.type;
      x.type = type;
      if (type === 'true_false_question') {
        const right = x.answers.findIndex(a => a.correct);
        const tf = x.answers.length === 2 && prev === 'true_false_question';
        if (!tf) x.answers = [{ text: 'True', correct: right <= 0 }, { text: 'False', correct: right > 0 }];
      } else if (type === 'multiple_choice_question') {
        while (x.answers.length < 2) x.answers.push({ text: '', correct: false });
        let seen = false;
        x.answers.forEach(a => { if (a.correct && !seen) seen = true; else a.correct = false; });
        if (prev === 'short_answer_question' && x.answers.length) x.answers.forEach((a, j) => { a.correct = j === 0; });
      } else if (type === 'short_answer_question') {
        if (!x.answers.length) x.answers.push({ text: '', correct: true });
      }
    }

    function answersHtml(x, i) {
      const n = i + 1;
      if (NO_ANSWERS.includes(x.type)) {
        return '<p class="bdHint bdNoAns">Marked by hand, so it needs no answers.</p>';
      }
      const single = x.type === 'multiple_choice_question' || x.type === 'true_false_question';
      const multi = x.type === 'multiple_answers_question';
      const short = x.type === 'short_answer_question';
      const fixed = x.type === 'true_false_question';
      const legend = short ? 'Accepted answers: any of these counts as right'
        : single ? 'Answers: choose the correct one' : multi ? 'Answers: tick every correct one' : 'Answers';
      return `<fieldset class="bdAns"><legend>${esc(legend)}</legend>
        ${x.answers.map((a, j) => `<div class="bdAnsRow${(single || multi) && a.correct ? ' isRight' : ''}">
          ${single ? `<label class="bdRight"><input type="radio" name="bdQ${i}right" data-act="right" data-j="${j}"
              aria-label="Answer ${j + 1} is the correct answer"${a.correct ? ' checked' : ''}>
              <span aria-hidden="true">${a.correct ? '✓ Correct answer' : 'Mark as correct'}</span></label>` : ''}
          ${multi ? `<label class="bdRight"><input type="checkbox" data-act="rightm" data-j="${j}"
              aria-label="Answer ${j + 1} is correct"${a.correct ? ' checked' : ''}>
              <span aria-hidden="true">${a.correct ? '✓ Correct' : 'Mark as correct'}</span></label>` : ''}
          <span class="bdAnsN" aria-hidden="true">${j + 1}.</span>
          <input type="text" class="bdAnsText" data-f="answer" data-j="${j}" value="${esc(a.text)}"
            aria-label="Question ${n}, answer ${j + 1}${(single || multi) && a.correct ? ' (correct)' : ''}">
          ${fixed ? '' : `<button class="btn sm" type="button" data-act="dela" data-j="${j}"
            aria-label="Remove answer ${j + 1} from question ${n}">Remove</button>`}
        </div>`).join('')}
        ${fixed ? '' : `<button class="btn sm" type="button" data-act="adda">Add an answer</button>`}
      </fieldset>`;
    }

    function qHtml(x, i) {
      const n = i + 1, pid = 'bdQ' + i + 'p';
      const f = x.found || { failed: [], warned: [] };
      const probs = f.failed.length + f.warned.length;
      const types = QTYPES.some(t => t.id === x.type) ? QTYPES : QTYPES.concat([{ id: x.type, label: qTypeWord(x.type) }]);
      return `<li class="bdQ${f.failed.length ? ' hasBad' : ''}" data-i="${i}">
        <fieldset class="bdQSet">
          <legend class="bdQLegend">Question ${n}${x.name ? ': ' + esc(x.name) : ''}${
            f.failed.length ? ' <span class="pill v-fail">to fix</span>' : ''}</legend>
          <div class="bdQTools" role="group" aria-label="Move or remove question ${n}">
            <button class="btn sm" type="button" data-act="up"${i === 0 ? ' disabled' : ''}
              aria-label="Move question ${n} up">Move up</button>
            <button class="btn sm" type="button" data-act="down"${i === qs.length - 1 ? ' disabled' : ''}
              aria-label="Move question ${n} down">Move down</button>
            <button class="btn sm" type="button" data-act="delq" aria-label="Remove question ${n}">Remove question</button>
          </div>
          ${probs ? `<div class="bdQProbs" id="${pid}">
            <p>${x.stale ? 'From the last check, before your latest changes:' : 'From the last check:'}</p>
            <ul>${f.failed.map(m => `<li class="bad"><b>Fix:</b> ${esc(m)}</li>`).join('')}${
              f.warned.map(m => `<li class="warn"><b>Note:</b> ${esc(m)}</li>`).join('')}</ul></div>` : ''}
          <label class="bdField"><span>Question text</span>
            <textarea data-f="text" rows="2"${probs ? ` aria-describedby="${pid}"` : ''}>${esc(x.text)}</textarea></label>
          <div class="bdRow bdQRow">
            <label class="bdField"><span>Type</span>
              <select data-f="type">${types.map(t => `<option value="${esc(t.id)}"${t.id === x.type ? ' selected' : ''}>${
                esc(t.label)}</option>`).join('')}</select></label>
            <label class="bdField"><span>Points</span>
              <input type="number" min="0" step="0.5" data-f="points" value="${esc(x.points)}"></label>
          </div>
          ${answersHtml(x, i)}
        </fieldset></li>`;
    }

    function totals() {
      const el = host.querySelector('#bdQTotals');
      if (!el) return;
      const sum = qs.reduce((t, x) => t + (Number.isFinite(+x.points) ? +x.points : 0), 0);
      const want = hooks.quizPoints ? hooks.quizPoints() : null;
      const off = want != null && qs.length && Math.abs(sum - want) > 0.001;
      el.innerHTML = `<b>${esc(plural(qs.length, 'question'))}, ${esc(pts(sum))} points in total.</b>${off
        ? ` <span class="bdQWarn">Check the points: the questions add up to ${esc(pts(sum))}, but the quiz
            is set to ${esc(pts(want))} under Where it goes. Canvas uses the questions' total, so the quiz
            would be worth ${esc(pts(sum))}.</span>` : ''}`;
    }

    function paint(focus) {
      host.innerHTML = `
        <p class="bdQTotals" id="bdQTotals"></p>
        ${general.length ? `<div class="callout bad"><b>From the last check:</b><ul class="bdProblems">${
          general.map(m => `<li>${esc(m)}</li>`).join('')}</ul></div>` : ''}
        ${qs.length ? `<ol class="bdQList">${qs.map(qHtml).join('')}</ol>`
          : '<p class="muted">No questions yet. Add one below.</p>'}
        <div class="bdActs"><button class="btn" type="button" data-act="addq">Add a question</button></div>`;
      totals();
      if (focus) {
        const el = host.querySelector(focus);
        if (el && !el.disabled) el.focus();
      }
    }

    const at = el => {
      const li = el.closest('.bdQ');
      return li ? +li.dataset.i : -1;
    };
    host.addEventListener('input', ev => {
      const t = ev.target, i = at(t), x = qs[i];
      if (!x || !t.dataset.f || t.dataset.f === 'type') return;
      if (t.dataset.f === 'text') x.text = t.value;
      else if (t.dataset.f === 'points') { x.points = t.value === '' ? 0 : +t.value; totals(); }
      else if (t.dataset.f === 'answer') x.answers[+t.dataset.j].text = t.value;
      touch(x);
    });
    host.addEventListener('change', ev => {
      const t = ev.target, i = at(t), x = qs[i];
      if (!x) return;
      if (t.dataset.f === 'type') {
        retype(x, t.value);
        touch(x);
        paint(`[data-i="${i}"] [data-f="type"]`);
        announce('Question ' + (i + 1) + ' is now ' + qTypeWord(x.type) + '.');
      } else if (t.dataset.act === 'right') {
        x.answers.forEach((a, j) => { a.correct = j === +t.dataset.j; });
        touch(x);
        paint(`[data-i="${i}"] [data-act="right"][data-j="${t.dataset.j}"]`);
      } else if (t.dataset.act === 'rightm') {
        x.answers[+t.dataset.j].correct = t.checked;
        touch(x);
        paint(`[data-i="${i}"] [data-act="rightm"][data-j="${t.dataset.j}"]`);
      }
    });
    host.addEventListener('click', ev => {
      const b = ev.target.closest('button[data-act]');
      if (!b || !host.contains(b)) return;
      const act = b.dataset.act, i = at(b), x = qs[i];
      if (act === 'addq') {
        qs.push({ name: '', text: '', type: 'multiple_choice_question', points: 1,
          answers: [0, 1, 2, 3].map(() => ({ text: '', correct: false })),
          found: { failed: [], warned: [] }, stale: false });
        touch(null);
        paint(`[data-i="${qs.length - 1}"] [data-f="text"]`);
        announce('Question ' + qs.length + ' added. Not saved yet.');
        return;
      }
      if (!x) return;
      if (act === 'up' || act === 'down') {
        const j = act === 'up' ? i - 1 : i + 1;
        if (j < 0 || j >= qs.length) return;
        [qs[i], qs[j]] = [qs[j], qs[i]];
        touch(null);
        const same = `[data-i="${j}"] [data-act="${act}"]`;
        const other = `[data-i="${j}"] [data-act="${act === 'up' ? 'down' : 'up'}"]`;
        paint(same);
        if (!host.contains(document.activeElement)) { const o = host.querySelector(other); if (o) o.focus(); }
        announce('Question ' + (i + 1) + ' moved ' + act + '. It is now question ' + (j + 1) + '.');
      } else if (act === 'delq') {
        qs.splice(i, 1);
        touch(null);
        paint(qs.length ? `[data-i="${Math.min(i, qs.length - 1)}"] [data-f="text"]` : '[data-act="addq"]');
        announce('Question ' + (i + 1) + ' removed. Not saved yet.');
      } else if (act === 'adda') {
        x.answers.push({ text: '', correct: x.type === 'short_answer_question' });
        touch(x);
        paint(`[data-i="${i}"] [data-f="answer"][data-j="${x.answers.length - 1}"]`);
      } else if (act === 'dela') {
        const j = +b.dataset.j;
        x.answers.splice(j, 1);
        touch(x);
        paint(x.answers.length
          ? `[data-i="${i}"] [data-f="answer"][data-j="${Math.min(j, x.answers.length - 1)}"]`
          : `[data-i="${i}"] [data-act="adda"]`);
        announce('Answer ' + (j + 1) + ' removed from question ' + (i + 1) + '.');
      }
    });

    paint();
    return {
      dirty: () => changed,
      questions: () => qs.map(qOut),
      totals,
    };
  }

  /* The scan chips: one h2, headings in order, alt text present, plain ASCII,
     contrast. Each carries its own word, and its detail as a tooltip. */
  function buildChips(host, style, quiz) {
    if (!host) return;
    const chips = (style.chips || []).slice();
    const words = { pass: 'passes', fail: 'fix this', warn: 'have a look' };
    // The checks' own names are a programmer's; these are what each one means.
    const plain = { one_h2: 'One page title', heading_order: 'Headings in order',
      sanitizer: 'Nothing Canvas removes', alt: 'Pictures described', links: 'Links say where they go',
      ascii: 'Plain characters', contrast: 'Readable contrast', palette: 'School colours',
      tables: 'Table headers' };
    if (quiz) chips.push({ id: 'quiz', label: 'Questions', state: quiz.ok ? 'pass' : 'fail',
      detail: (quiz.failed || []).join('; ') });
    if (!chips.length) { host.innerHTML = ''; return; }
    host.innerHTML = chips.map(c => `<span class="pill v-${esc(c.state === 'fail' ? 'fail'
      : c.state === 'warn' ? 'warn' : 'pass')}"${c.detail ? ` title="${esc(c.detail)}"` : ''}>${
      esc(plain[c.id] || c.label)} · ${esc(words[c.state] || c.state)}</span>`).join('')
      + ((style.failed || []).length ? `<span class="bdWhy">${esc(style.failed[0])}</span>` : '');
  }

  /* ----------------------------------------------------------- file tabs */
  /* A "Choose a file…" button that reads a .json file in the browser and
     hands its text on. Nothing is uploaded anywhere but this computer. */
  function buildChooser(id, label) {
    return `<button class="btn primary" type="button" data-choose="${esc(id)}">${esc(label)}</button>
      <input type="file" id="${esc(id)}" class="srOnly" accept=".json,application/json"
        tabindex="-1" aria-hidden="true">`;
  }

  function wireChooser(body, id, onText) {
    const input = body.querySelector('#' + id);
    const btn = body.querySelector(`[data-choose="${id}"]`);
    if (!input || !btn) return;
    btn.onclick = () => input.click();
    input.onchange = async () => {
      const file = input.files && input.files[0];
      input.value = '';
      if (!file) return;
      if (file.size > 5 * 1024 * 1024) {
        setStatus('that file is too big to be a course file (over 5 MB)', 'err');
        return;
      }
      let text;
      try { text = await file.text(); }
      catch (err) { setStatus('that file could not be read: ' + firstLine(err.message), 'err'); return; }
      if (body.isConnected) onText(text, file.name);
    };
  }

  function buildUploadError(host, err, what) {
    const probs = (err && err.body && err.body.problems) || [];
    host.innerHTML = `<div class="callout bad" role="alert"><b>${esc(firstLine(err.message) || ('That ' + what + ' was not saved.'))}</b>${
      probs.length > 1 ? `<ul class="bdProblems">${probs.map(p => `<li>${esc(p)}</li>`).join('')}</ul>` : ''}</div>`;
  }

  /* ------------------------------------------------- the course plan file */
  async function buildManifest(courseId, body, said) {
    body.innerHTML = '<p class="muted">Reading the course plan file…</p>';
    let got;
    try { got = await api(buildBase(courseId) + '/manifest'); }
    catch (err) {
      if (!body.isConnected) return;
      body.replaceChildren(emptyState('Could not read the course plan file: ' + firstLine(err.message)));
      return;
    }
    if (!body.isConnected) return;
    const summary = got.summary;
    const problems = got.problems || [];
    const whole = Studio.buildTabs.find(t => t && t.id === 'course');
    const wholeLink = whole
      ? `<a href="#/c/${esc(courseId)}/build/course">${esc(whole.label || 'Build a whole course')}</a>`
      : '<b>Build a whole course</b>';
    const saidHtml = said ? `<div class="callout" role="status">${esc(said)}</div>` : '';
    if (!summary) {
      body.innerHTML = `${saidHtml}
        <section class="bdFileEmpty empty" role="note" aria-labelledby="bdMfH">
          <h2 id="bdMfH" class="bdFormH">Course plan file</h2>
          <p>A course plan file lists a whole course in one place: its pages, assignments,
            discussions, quizzes and modules, in order. With one, the whole course can be built, or
            built again, in one go, instead of one draft at a time.</p>
          <p>You would use one when setting up a new course from a plan, or giving a course a fresh
            start. The usual way to make one is ${wholeLink}, which writes it for you. If someone has
            given you a course plan file (it ends in .json), choose it here.</p>
          <div class="bdActs">${buildChooser('bdMfFile', 'Choose a file…')}
            <span class="hint">Choosing it only saves it here. You can check it before anything is sent to Canvas.</span></div>
          <div id="bdMfMsg"></div>
        </section>`;
      wireChooser(body, 'bdMfFile', text => buildManifestUpload(courseId, body, text));
      return;
    }
    body.innerHTML = `${saidHtml}
      <p class="muted">This course plan file is saved on this computer and copied to your Canvas files.
        Check first to see what it would do; nothing is sent to Canvas until you say yes.</p>
      <div id="bdMfStats"></div>
      ${problems.length ? `<div class="callout bad"><b>The course plan file has problems, so it cannot be
        sent to Canvas until they are fixed:</b><ul class="bdProblems">${problems.map(p =>
        `<li>${esc(p)}</li>`).join('')}</ul></div>` : ''}
      <div class="bdActs">
        <button class="btn primary" type="button" id="bdMfDry">Check first</button>
        <button class="btn danger" type="button" id="bdMfPush">Send to Canvas…</button>
        <label class="tick"><input type="checkbox" id="bdMfPublish"> Publish what it creates</label>
        ${summary.mode === 'project' ? `
        <label class="tick"><input type="checkbox" id="bdMfSkip"> Leave the modules alone</label>
        <label class="tick"><input type="checkbox" id="bdMfRebuild"> Rebuild the modules</label>` : ''}
        <span class="hint">Check first reads the course and changes nothing.</span>
      </div>
      <div class="bdActs bdFileActs">
        ${buildChooser('bdMfFile', 'Choose a different file…')}
        <button class="btn" type="button" id="bdMfRemove">Remove it</button>
      </div>
      <div id="bdMfMsg"></div>
      <div id="bdMfPlan"></div>`;
    const q = sel => body.querySelector(sel);
    // The server's module-wipe gate reads these two from the request, not from
    // the course plan file, so without them a course that already has modules
    // could never be sent from this screen at all.
    const mfBody = apply => ({
      apply, publish: q('#bdMfPublish').checked,
      skip_modules: !!(q('#bdMfSkip') && q('#bdMfSkip').checked),
      rebuild_modules: !!(q('#bdMfRebuild') && q('#bdMfRebuild').checked),
    });
    statStrip(q('#bdMfStats'), [
      { label: 'Kind', value: summary.mode === 'project' ? 'Whole course' : 'Pages only' },
      { label: 'Pages', value: summary.pages },
      { label: 'Assignments', value: summary.assignments },
      { label: 'Discussions', value: summary.discussions },
      { label: 'Quizzes', value: summary.quizzes },
      { label: 'Modules', value: summary.modules },
    ]);
    wireChooser(body, 'bdMfFile', text => buildManifestUpload(courseId, body, text));
    q('#bdMfRemove').onclick = () => askConfirm({
      summary: 'Remove the course plan file from this computer and from the copy in your Canvas files. '
        + 'Nothing in the course changes, and you can choose the file again later.' },
    () => api(buildBase(courseId) + '/manifest/delete', { body: {} })
      .then(() => {
        S.buildArea.mfPlan = null;
        setStatus('the course plan file was removed; nothing in the course changed', 'ok');
        if (body.isConnected) buildManifest(courseId, body, 'The course plan file was removed. Nothing in the course changed.');
      })
      .catch(err => setStatus('could not remove it: ' + firstLine(err.message), 'err')),
    { title: 'Remove the course plan file?', verb: 'Yes, remove it',
      note: 'Only the file is removed. Nothing in the course changes.' });

    const plan = q('#bdMfPlan');
    // A remembered plan belongs to one course; another course's table must not
    // paint here as if it were this one's.
    if (S.buildArea.mfPlan && S.buildArea.mfPlanFor === String(courseId)) {
      buildManifestPlan(plan, S.buildArea.mfPlan);
    }
    q('#bdMfDry').onclick = () => runJob('Checking the course plan file',
      () => api(buildBase(courseId) + '/manifest/push', { body: mfBody(false) }),
      res => {
        S.buildArea.mfPlan = (res && res.plan) || null;
        S.buildArea.mfPlanFor = String(courseId);
        if (plan.isConnected) buildManifestPlan(plan, S.buildArea.mfPlan);
        setStatus('checked; nothing was sent to Canvas', 'ok');
      }, { autoClose: true });
    q('#bdMfPush').onclick = () => {
      if (problems.length) { setStatus('fix the problems in the course plan file first', 'err'); return; }
      runJobConfirmed('Sending the course plan file to Canvas',
        token => api(buildBase(courseId) + '/manifest/push', {
          body: Object.assign(mfBody(true), { confirm: token }),
        }),
        res => {
          S.buildArea.mfPlan = (res && res.plan) || S.buildArea.mfPlan;
          S.buildArea.mfPlanFor = String(courseId);
          if (plan.isConnected) buildManifestPlan(plan, S.buildArea.mfPlan, res && res.result);
          setStatus('the course plan file was sent to Canvas', 'ok');
          announce('The course plan file was sent to Canvas');
        },
        { title: 'Build this course from the course plan file?', verb: 'Yes, send it' });
    };
  }

  function buildManifestUpload(courseId, body, text) {
    const msg = body.querySelector('#bdMfMsg');
    api(buildBase(courseId) + '/manifest', { body: { manifest: text } })
      .then(res => {
        S.buildArea.mfPlan = null;
        const n = ((res && res.problems) || []).length;
        const said = n
          ? 'The course plan file was saved. It has ' + plural(n, 'problem') + ' to fix before it can be sent to Canvas; they are listed below.'
          : 'The course plan file was saved. Check first to see what it would do in the course.';
        setStatus(n ? 'saved, with problems to fix' : 'the course plan file was saved', n ? 'err' : 'ok');
        announce(said);
        if (body.isConnected) buildManifest(courseId, body, said);
      })
      .catch(err => {
        setStatus('the course plan file was not saved', 'err');
        if (msg && msg.isConnected) buildUploadError(msg, err, 'course plan file');
      });
  }

  function buildManifestPlan(host, plan, result) {
    if (!host) return;
    if (!plan) { host.innerHTML = ''; return; }
    const rows = plan.rows || plan.pages || [];
    const gate = plan.gate || {};
    const verify = plan.verify || {};
    host.innerHTML = `
      ${gate.refused ? `<div class="callout bad"><b>The modules are not rebuilt.</b>
        ${esc(gate.sentence || '')} Tick Leave the modules alone to send the content and keep the
        module list exactly as it is, or Rebuild the modules to replace it, then check again.
        Until one is ticked, nothing is sent.</div>`
        : (gate.sentence ? `<div class="callout">${esc(gate.sentence)}</div>` : '')}
      ${verify.summary ? `<p class="muted">${esc(verify.summary)}</p>` : ''}
      ${(verify.failing || []).length ? `<ul class="applyList">${verify.failing.slice(0, 12).map(f =>
        `<li class="bad"><b>${esc(f.title || f.key || '')}</b>
          <span class="muted"> ${esc((f.problems || []).join('; '))}</span></li>`).join('')}</ul>` : ''}
      <h3 class="gwH">${esc(result ? 'Sent' : 'Would be sent')} (${rows.length})</h3>
      ${rows.length ? `<div class="gwTableWrap"><table class="gwTable">
        <caption class="srOnly">Every item the course plan file would create or update</caption>
        <thead><tr><th scope="col">Title</th><th scope="col">What happens</th>
          <th scope="col">Module</th><th scope="col">Why</th></tr></thead>
        <tbody>${rows.map(r => `<tr>
          <th scope="row">${esc(r.title || r.key || '')}</th>
          <td>${pill(r.action || 'skip', r.action === 'skip' ? 'muted'
            : r.action === 'create' ? 'v-pass' : 'st-fetched')}</td>
          <td>${esc(r.module || '')}</td>
          <td class="muted">${esc(r.reason || '')}</td></tr>`).join('')}</tbody></table></div>`
        : '<div class="empty"><p>The course already matches the course plan file; there is nothing to send.</p></div>'}
      <p class="muted gwNote">${esc(result ? 'Done. ' + (result.count || 0) + ' item(s) written.'
        : 'A check only. Nothing has been sent to Canvas.')}</p>`;
  }

  /* ---------------------------------------------------------- the rubrics */
  async function buildRubrics(courseId, body, said) {
    body.innerHTML = '<p class="muted">Reading the rubric file…</p>';
    let got;
    try { got = await api(buildBase(courseId) + '/rubrics'); }
    catch (err) {
      if (!body.isConnected) return;
      body.replaceChildren(emptyState('Could not read the rubrics: ' + firstLine(err.message)));
      return;
    }
    if (!body.isConnected) return;
    const rubrics = got.rubrics || [];
    const saidHtml = said ? `<div class="callout" role="status">${esc(said)}</div>` : '';
    if (!rubrics.length) {
      body.innerHTML = `${saidHtml}
        <section class="bdFileEmpty empty" role="note" aria-labelledby="bdRbH">
          <h2 id="bdRbH" class="bdFormH">Rubrics</h2>
          <p>A rubric file holds one or more marking rubrics, each with its criteria, its ratings and
            the assignment it belongs to. Use one to give several assignments their rubrics in one go,
            or to bring rubrics over from another course.</p>
          <p>If you have a rubric file (it ends in .json), choose it here. You see every rubric, and
            the assignment it goes on, before anything is sent to Canvas.</p>
          <div class="bdActs">${buildChooser('bdRbFile', 'Choose a file…')}
            <span class="hint">Choosing it only saves it here.</span></div>
          <div id="bdRbMsg"></div>
        </section>`;
      wireChooser(body, 'bdRbFile', text => buildRubricsUpload(courseId, body, text));
      return;
    }
    body.innerHTML = `${saidHtml}
      <p class="muted">${esc(plural(rubrics.length, 'rubric'))} in the rubric file. Check first to see
        which assignment each one goes on; nothing is sent to Canvas until you say yes.</p>
      <div class="gwTableWrap"><table class="gwTable">
        <caption class="srOnly">The rubrics in the rubric file</caption>
        <thead><tr><th scope="col">Rubric</th><th scope="col">Attaches to</th>
          <th scope="col">Criteria</th><th scope="col">Points</th></tr></thead>
        <tbody>${rubrics.map(r => `<tr>
          <th scope="row">${esc(r.title || '(untitled)')}</th>
          <td>${esc(r.assignment || '')}</td>
          <td class="num">${esc((r.criteria || []).length)}</td>
          <td class="num">${esc((r.criteria || []).reduce((n, c) => n + (+c.points || 0), 0))}</td>
        </tr>`).join('')}</tbody></table></div>
      <div class="bdActs">
        <button class="btn primary" type="button" id="bdRbDry">Check first</button>
        <button class="btn danger" type="button" id="bdRbPush">Add them to the course…</button>
        <span class="hint">Check first reads the course's assignments and changes nothing.</span>
      </div>
      <div class="bdActs bdFileActs">
        ${buildChooser('bdRbFile', 'Choose a different file…')}
        <button class="btn" type="button" id="bdRbRemove">Remove it</button>
      </div>
      <div id="bdRbMsg"></div>
      <div id="bdRbPlan"></div>`;
    const q = sel => body.querySelector(sel);
    const plan = q('#bdRbPlan');
    wireChooser(body, 'bdRbFile', text => buildRubricsUpload(courseId, body, text));
    q('#bdRbRemove').onclick = () => askConfirm({
      summary: 'Remove the rubric file from this computer and from the copy in your Canvas files. '
        + 'Rubrics already in the course stay as they are.' },
    () => api(buildBase(courseId) + '/rubrics/delete', { body: {} })
      .then(() => {
        setStatus('the rubric file was removed; nothing in the course changed', 'ok');
        if (body.isConnected) buildRubrics(courseId, body, 'The rubric file was removed. Nothing in the course changed.');
      })
      .catch(err => setStatus('could not remove it: ' + firstLine(err.message), 'err')),
    { title: 'Remove the rubric file?', verb: 'Yes, remove it',
      note: 'Only the file is removed. Nothing in the course changes.' });
    q('#bdRbDry').onclick = () => runJob('Checking the rubrics',
      () => api(buildBase(courseId) + '/rubrics/push', { body: { apply: false } }),
      res => {
        if (plan.isConnected) buildRubricPlan(plan, res && res.plan);
        setStatus('checked; nothing was sent to Canvas', 'ok');
      },
      { autoClose: true });
    q('#bdRbPush').onclick = () => runJobConfirmed('Adding the rubrics to the course',
      token => api(buildBase(courseId) + '/rubrics/push', { body: { apply: true, confirm: token } }),
      res => {
        if (plan.isConnected) buildRubricPlan(plan, res && res.plan, res && res.result);
        setStatus('the rubrics were added to the course', 'ok');
        announce('The rubrics were added to the course in Canvas');
      },
      { title: 'Attach these rubrics in the live course?', verb: 'Yes, add them' });
  }

  function buildRubricsUpload(courseId, body, text) {
    const msg = body.querySelector('#bdRbMsg');
    api(buildBase(courseId) + '/rubrics', { body: { rubrics: text } })
      .then(res => {
        const said = 'The rubric file was saved: ' + plural((res && res.count) || 0, 'rubric')
          + '. Check first to see which assignment each one goes on.';
        setStatus('the rubric file was saved', 'ok');
        announce(said);
        if (body.isConnected) buildRubrics(courseId, body, said);
      })
      .catch(err => {
        setStatus('the rubric file was not saved', 'err');
        if (msg && msg.isConnected) buildUploadError(msg, err, 'rubric file');
      });
  }

  function buildRubricPlan(host, plan, result) {
    if (!host || !plan) return;
    const rows = plan.rows || [];
    host.innerHTML = `<h3 class="gwH">${esc(result ? 'Added' : 'Would be added')} (${
      rows.filter(r => r.action !== 'skip').length})</h3>
      <ul class="applyList">${rows.map(r => `<li class="${r.action === 'skip' ? 'bad'
        : result ? 'done' : 'planned'}"><b>${esc(r.title || '')}</b>
        <span class="muted"> ${esc(r.action)} · ${esc(r.assignment || 'no assignment')}
        ${esc((r.warnings || []).join('; '))}</span></li>`).join('')}</ul>
      <p class="muted gwNote">${esc(result ? 'Done.' : 'A check only. Nothing has been sent to Canvas.')}</p>`;
  }

  /* ------------------------------------------------------------ register */
  window.openBuild = openBuild;
  registerArea({
    id: 'build', label: 'Build', zone: 'build', open: openBuild,
    badge: hub => (hub && hub.build && hub.build.badge != null) ? hub.build.badge : null,
  });
  Object.assign(window.Studio, { openBuild });
})();
