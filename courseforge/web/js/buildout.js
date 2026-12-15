/* buildout.js: "Build a whole course", a tab in the Build area.

   For the instructor who arrives with a course they have never taught and an
   empty Canvas shell. Four steps, the same at every level of completion:

     1 Set up     how far to go today, the term's dates, who teaches it
     2 Outline    what the instructor brought, and a topic for each week
     3 Write      Claude writes each piece as an ordinary Build draft
     4 Canvas     what would be created, then one confirmation, then it is there

   Nothing reaches Canvas before step 4, and step 4 goes through
   runJobConfirmed: the server refuses once with a sentence naming exactly
   what will be created, and that sentence is what the person agrees to.

   Registers itself with content.js through Studio.buildTabs. Routes:
     #/c/<cid>/build/course            the tab
     #/c/<cid>/build/course/<step>     setup | outline | write | canvas        */
(function () {
  'use strict';

  window.Studio = window.Studio || {};
  Studio.buildTabs = Studio.buildTabs || [];
  S.buildout = S.buildout || {};

  const base = cid => '/build/' + encodeURIComponent(cid) + '/course';
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const STEPS = [
    { id: 'setup', label: 'Set up' },
    { id: 'outline', label: 'Outline' },
    { id: 'write', label: 'Write' },
    { id: 'canvas', label: 'Put it in Canvas' },
  ];
  const PIECES = [
    { id: 'overview', label: 'Overview' }, { id: 'lesson', label: 'Lesson' },
    { id: 'discussion', label: 'Discussion' }, { id: 'assignment', label: 'Assignment' },
    { id: 'quiz', label: 'Quiz' },
  ];
  const STATE_WORDS = {
    planned: ['not written yet', 'muted'], written: ['written, checks pass', 'v-pass'],
    to_fix: ['written, needs a fix', 'v-fail'], failed: ['could not be written', 'v-fail'],
    in_canvas: ['in Canvas', 'st-pushed'], changed: ['changed since it went to Canvas', 'v-warn'],
  };
  const ACTION_WORDS = { create: ['will be created', 'v-pass'], replace: ['will be replaced', 'v-warn'],
    skip: ['left as it is', 'muted'], rename: ['will be renamed', 'v-warn'],
    use: ['already there, used as it is', 'muted'], keep: ['already there', 'muted'] };

  const alive = (cid, body) => S.buildout.courseId === String(cid) && body.isConnected;

  async function open(cid, body, rest) {
    S.buildout.courseId = String(cid);
    body.innerHTML = '<p class="muted">Reading the course build on this computer…</p>';
    let st;
    try { st = await api(base(cid)); }
    catch (err) {
      if (alive(cid, body)) body.replaceChildren(emptyState('The course build could not be read: '
        + firstLine(err.message) + '. Nothing has been changed.', 'Try again', () => open(cid, body, rest)));
      return;
    }
    if (!alive(cid, body)) return;
    S.buildout.state = st;
    const want = (rest && rest[0]) || '';
    if (!st.plan || want === 'setup') return paintSetup(cid, body, st);
    paint(cid, body, st, STEPS.some(s => s.id === want) ? want : defaultStep(st));
  }

  function defaultStep(st) {
    if (st.needs_outline && (st.missing_topics || []).length) return 'outline';
    if (st.to_write) return 'write';
    return 'canvas';
  }


  /* What is already in the shell, in a sentence. This tool fills the course
     that exists; it never makes a new one. */
  function shellLine(canvas) {
    const sh = canvas && canvas.shell;
    if (!sh) return '';
    const c = sh.counts || {};
    const bits = [];
    [['modules', 'module'], ['pages', 'page'], ['assignments', 'assignment'], ['discussions', 'discussion'],
      ['quizzes', 'quiz', 'quizzes'], ['files', 'file']].forEach(([k, one, many]) => {
      if (c[k]) bits.push(n1(c[k], one, many));
    });
    if (!bits.length && sh.modules) bits.push(n1(sh.modules, 'module'));
    if (sh.has_syllabus) bits.push('a syllabus');
    const state = sh.published ? ' It is published: students can see what is published in it.' : ' It is unpublished.';
    if (sh.empty || (!bits.length && sh.modules === 0)) {
      return `<p class="boShell">The shell is empty${c.files ? ' apart from ' + esc(n1(c.files, 'file')) : ''}: no modules
        and no syllabus yet.${esc(state)} This fills that shell; it does not make a new course.</p>`;
    }
    if (!bits.length) return '';
    return `<p class="boShell">The instructor has already put work in this course: ${esc(bits.join(', '))}.${esc(state)}
      Choose below whether to build on it or start fresh. Either way this works in the course that exists;
      it does not make a new one.</p>`;
  }

  /* Build on what is there, or back it up and start fresh. Shown only when
     the course has something in it. */
  const MODES = [
    { id: 'build_on', label: 'Build on what is there',
      blurb: 'Read the course, lay each module the instructor made on its week of the term, and write only '
        + 'what each week still lacks, to fit beside their work. Their pages, assignments and quizzes stay as they are.' },
    { id: 'fresh', label: 'Start fresh',
      blurb: 'Back the course up, keep the old work as material for Claude to draw from, then clear it out '
        + 'and build new. Nothing is removed without a backup made today, and you are asked first.' },
  ];
  function modeChoice(mode) {
    return `<fieldset class="bdField boModes">
      <legend>What to do with the work already there</legend>
      <div class="boLevelRow" role="radiogroup" aria-label="What to do with the work already there">${MODES.map(m => `
        <button type="button" class="bdLook boLevel boMode" role="radio" data-mode="${m.id}"
          aria-checked="${m.id === mode}"><b>${esc(m.label)}</b>
          <span class="bdHint">${esc(m.blurb)}</span></button>`).join('')}</div>
    </fieldset>`;
  }

  /* ------------------------------------------------------------ step 1 */
  function paintSetup(cid, body, st) {
    const plan = st.plan || {};
    const info = plan.info || {};
    const known = st.known || {};
    const level = plan.level || S.buildout.level || 'skeleton';
    // A course with work in it asks which way to go; an empty shell does not.
    const shellNow = (st.canvas && st.canvas.shell) || null;
    const hasWork = !!(st.existing || (plan.mode && plan.mode !== 'new') || (shellNow && shellNow.empty === false));
    S.buildout.mode = (plan.mode && plan.mode !== 'new') ? plan.mode : (hasWork ? 'build_on' : 'new');
    const v = (a, b) => esc(a != null && a !== '' ? a : (b || ''));
    // What the form opens with: the saved plan's own value, else what Canvas
    // says. After "Read them from Canvas again", Canvas wins.
    const canvas = st.canvas || null;
    const said = (canvas && canvas.said) || {};
    const pick = key => {
      const mine = info[key], theirs = known[key];
      if (S.buildout.preferCanvas && theirs) return theirs;
      return (mine != null && mine !== '') ? mine : (theirs || '');
    };
    const missing = [['title', 'the title'], ['code', 'the course code'], ['instructor', 'who teaches it']]
      .filter(([k]) => !pick(k)).map(([, word]) => word);
    body.innerHTML = `
      ${plan.weeks ? stepsRow(st, 'setup') : ''}
      <form class="bdForm boForm" id="boForm" novalidate>
        <h2 class="bdFormH">Build a whole course</h2>
        <p class="muted">For a course that is new to the instructor. Choose how far to go today; you can
          come back and go further. Nothing is put in Canvas until the last step, and it asks first.</p>

        <fieldset class="bdField boLevels">
          <legend>How far to go today</legend>
          <div class="boLevelRow" role="radiogroup" aria-label="How far to go today">${(st.levels || []).map(l => `
            <button type="button" class="bdLook boLevel" role="radio" data-level="${esc(l.id)}"
              aria-checked="${l.id === level}"><b>${esc(l.label)}</b>
              <span class="bdHint">${esc(l.blurb)}</span></button>`).join('')}</div>
        </fieldset>
        <label class="bdField boBuilt" id="boBuiltWrap" hidden><span>How many weeks to build fully</span>
          <input id="boBuilt" type="number" min="1" max="30" step="1" value="${v((plan.options || {}).built_weeks > 0 && (plan.options || {}).built_weeks !== st.all_weeks ? (plan.options || {}).built_weeks : 3)}">
          <span class="bdHint">Counted from week 1. The other weeks get their overview page.</span></label>

        <section class="boCanvas" aria-labelledby="boCanvasH">
          <h3 id="boCanvasH" class="gwH">This course in Canvas</h3>
          <p class="boFacts" id="boFacts"></p>
          ${shellLine(canvas)}
          ${hasWork ? modeChoice(S.buildout.mode) : ''}
          ${canvas && canvas.error ? `<p class="bdHint">Canvas could not be read just now (${esc(canvas.error)}), so check these by hand.</p>` : ''}
          <details class="boChange" id="boChange"${missing.length ? ' open' : ''}>
            <summary>${missing.length ? 'Canvas does not say ' + esc(missing.join(' or ')) + ': fill it in here'
              : 'Change any of these'}</summary>
            <div class="bdRow">
              <label class="bdField"><span>Course title</span>
                <input id="boTitle" type="text" autocomplete="off" value="${v(pick('title'))}"></label>
              <label class="bdField"><span>Course code</span>
                <input id="boCode" type="text" autocomplete="off" value="${v(pick('code'))}" placeholder="ENG 1113"></label>
            </div>
            <div class="bdRow">
              <label class="bdField"><span>Instructor</span>
                <input id="boInstructor" type="text" autocomplete="off" value="${v(pick('instructor'))}"></label>
              <label class="bdField"><span>Section <span class="boOpt">(optional)</span></span>
                <input id="boSection" type="text" autocomplete="off" value="${v(pick('section'))}"></label>
            </div>
            ${plan.weeks ? '<div class="bdActs"><button class="btn sm" type="button" id="boReread">Read them from Canvas again</button></div>' : ''}
          </details>
        </section>

        <div class="bdRow">
          <label class="bdField"><span>How it meets</span>
            <select id="boFormat">${['', 'Online', 'In person', 'Hybrid'].map(f =>
              `<option value="${esc(f)}"${pick('format') === f ? ' selected' : ''}>${esc(f || '(not said)')}</option>`).join('')}</select>
            <span class="bdHint">${said.format && pick('format') ? 'From ' + esc(said.format) + ' in Canvas.'
              : canvas ? 'Canvas does not say how this course meets. Pick one, or leave it and the syllabus has a marked blank.' : ''}</span></label>
          <label class="bdField"><span>Instructor's email <span class="boOpt">(optional)</span></span>
            <input id="boEmail" type="email" autocomplete="off" value="${v(info.email)}">
            <span class="bdHint">Canvas does not give this app anyone's email. Left empty, the syllabus has a marked blank.</span></label>
        </div>

        <div class="boDates">
          <label class="bdField"><span>First day of class</span>
            <input id="boStart" type="date" required value="${v(pick('start'))}">
            ${said.start && !info.start ? `<span class="bdHint">From ${esc(said.start)}. Check it: that can be the day the course opens, not the first class.</span>` : ''}</label>
          <label class="bdField"><span>Last day of the term <span class="boOpt">(optional)</span></span>
            <input id="boEnd" type="date" value="${plan.weeks ? v(info.end) : ''}">
            <span class="bdHint">Left empty, the college calendar's last day is used.</span></label>
          <label class="bdField"><span>Or a number of weeks</span>
            <input id="boWeeks" type="number" min="1" max="30" step="1" placeholder="for example 8">
            <span class="bdHint">For an 8-week or 4-week term: the weeks with class in them. A week off in the
              middle is added on top, so check the last day shown once the term is laid out, or give the last day instead.</span></label>
        </div>
        <p class="bdHint boCal">The weeks, and the days with no class, come from the college's academic
          calendar. You see them before anything is written.</p>

        <label class="bdField"><span>Course description and outcomes <span class="boOpt">(optional)</span></span>
          <textarea id="boDesc" rows="4" placeholder="The catalogue description, and what students should be able to do by the end.">${v(pick('description'))}</textarea>
          ${!info.description && known.description ? '<span class="bdHint">From the course description in Canvas.</span>' : ''}</label>
        <label class="bdField"><span>Textbook and materials <span class="boOpt">(optional)</span></span>
          <input id="boBook" type="text" autocomplete="off" value="${v(info.textbook)}"></label>
        <label class="bdField"><span>Topics, if the instructor already knows them <span class="boOpt">(optional)</span></span>
          <textarea id="boTopics" rows="4" placeholder="One line for each week, in order. Leave it empty and Claude can propose them in the next step."></textarea></label>
        <label class="bdField boLookField"><span>Look</span>
          <select id="boLook">${(st.looks || []).map(l =>
            `<option value="${esc(l)}"${(plan.look || 'hybrid') === l ? ' selected' : ''}>${esc(l[0].toUpperCase() + l.slice(1))}</option>`).join('')}</select>
          <span class="bdHint">The school's page design. Clean has no background colours; hybrid has a
            coloured title band; rich colours every box.</span></label>

        <div class="bdActs">
          <button class="btn primary" type="submit" id="boGo">${plan.weeks ? 'Save and lay out the term again' : 'Lay out the term'}</button>
          <span class="hint">Nothing is sent to Canvas by this button.</span>
          ${plan.weeks ? `<span class="spacer"></span><a class="btn sm" href="#/c/${esc(cid)}/build/course">Cancel</a>
            <button class="btn sm danger" type="button" id="boDiscard">Start over…</button>` : ''}
        </div>
      </form>
      <section class="boTemplate" id="boTemplate" aria-labelledby="boTplH"></section>`;

    const builtWrap = $('#boBuiltWrap');
    const showBuilt = () => { builtWrap.hidden = (S.buildout.level || level) !== 'starter'; };
    S.buildout.level = level;
    body.querySelectorAll('.boMode').forEach(btn => {
      btn.onclick = () => {
        S.buildout.mode = btn.dataset.mode;
        body.querySelectorAll('.boMode').forEach(b => b.setAttribute('aria-checked', String(b === btn)));
      };
    });
    showBuilt();
    body.querySelectorAll('.boLevel:not(.boMode)').forEach(btn => {
      btn.onclick = () => {
        S.buildout.level = btn.dataset.level;
        body.querySelectorAll('.boLevel:not(.boMode)').forEach(b => b.setAttribute('aria-checked', String(b === btn)));
        showBuilt();
      };
    });
    paintTemplate(cid, st);
    if (plan.weeks) wireSteps(cid, body, st);
    S.buildout.preferCanvas = false;

    // The line that says what Canvas knows follows the boxes under it.
    const facts = () => {
      const val = id => ($('#' + id).value || '').trim();
      const fmt = $('#boFormat').value;
      const bits = [
        [val('boCode'), val('boTitle')].filter(Boolean).join(' ') || 'No title in Canvas',
        val('boSection') ? 'section ' + val('boSection') : '',
        val('boInstructor') ? 'taught by ' + val('boInstructor') : 'no instructor on the course yet',
        fmt ? fmt.toLowerCase() : '',
        known.term || info.term || '',
      ].filter(Boolean);
      $('#boFacts').textContent = bits.join(' · ');
    };
    ['boTitle', 'boCode', 'boInstructor', 'boSection', 'boFormat'].forEach(id => {
      $('#' + id).addEventListener('input', facts);
      $('#' + id).addEventListener('change', facts);
    });
    facts();
    const reread = $('#boReread');
    if (reread) reread.onclick = () => {
      reread.disabled = true;
      api(base(cid) + '?canvas=1').then(fresh => {
        S.buildout.preferCanvas = true;
        setStatus('read from Canvas again; nothing is saved until you lay out the term', 'ok');
        if (alive(cid, body)) paintSetup(cid, body, fresh);
      }).catch(err => { reread.disabled = false; setStatus(firstLine(err.message), 'err'); });
    };

    const discard = $('#boDiscard');
    if (discard) discard.onclick = () => askConfirm({
      summary: 'Throw away this course build: the plan, the outline, the material that was added, and '
        + 'the pieces that were written but not put in Canvas. Anything already in Canvas stays exactly as it is.' },
      () => api(base(cid) + '/discard', { body: { drafts: true } })
        .then(res => {
          S.buildout.sendPlan = null;
          setStatus('the course build was thrown away; nothing in Canvas changed', 'ok');
          history.replaceState(null, '', '#/c/' + cid + '/build/course');
          if (alive(cid, body)) paintSetup(cid, body, res.state);
        })
        .catch(err => setStatus(firstLine(err.message), 'err')),
      { title: 'Start over?', verb: 'Yes, throw it away', note: 'Nothing in Canvas changes.' });

    $('#boForm').onsubmit = ev => {
      ev.preventDefault();
      const start = $('#boStart').value;
      if (!start) { setStatus('give the first day of class', 'err'); $('#boStart').focus(); return; }
      const lvl = S.buildout.level || 'skeleton';
      const form = {
        level: lvl, title: $('#boTitle').value, code: $('#boCode').value,
        instructor: $('#boInstructor').value, section: $('#boSection').value,
        email: $('#boEmail').value, format: $('#boFormat').value,
        start, end: $('#boEnd').value || null, weeks: $('#boWeeks').value || null,
        description: $('#boDesc').value, textbook: $('#boBook').value,
        topics: $('#boTopics').value, look: $('#boLook').value,
        mode: S.buildout.mode || 'new',
      };
      if (lvl === 'starter' && $('#boBuilt').value) form.options = { built_weeks: +$('#boBuilt').value };
      $('#boGo').disabled = true;
      api(base(cid) + '/start', { body: form })
        .then(res => {
          S.buildout.state = res;
          setStatus('the term is laid out: ' + n1((res.modules || []).length, 'module'), 'ok');
          announce('The term is laid out');
          // A course with work in it is read before anything is planned, so the
          // outline opens already knowing what each week has.
          if (res.mode !== 'new' && !res.existing) {
            history.replaceState(null, '', '#/c/' + cid + '/build/course/outline');
            readCourse(cid, body, res);
            return;
          }
          const next = (res.needs_outline || res.mode !== 'new') ? 'outline' : 'write';
          history.replaceState(null, '', '#/c/' + cid + '/build/course/' + next);
          S.buildout.focusStep = true;
          if (alive(cid, body)) paint(cid, body, res, next);
        })
        .catch(err => { $('#boGo').disabled = false; setStatus(firstLine(err.message), 'err'); });
    };
  }

  /* Read what the instructor already built. A read: Canvas is not changed. */
  function readCourse(cid, body, st) {
    runJob('Reading what is already in the course', () => api(base(cid) + '/read', { body: {} }),
      res => {
        setStatus('read: ' + (res.read || 'the course'), 'ok');
        announce('The course has been read');
        S.buildout.focusStep = true;
        repaint(cid, body, res.state, 'outline');
      }, { autoClose: true });
    if (alive(cid, body)) paint(cid, body, st, 'outline');
  }

  /* Which syllabus the new ones are modelled on. The college's own is kept on
     this computer, never in the program: it names a real person. */
  function paintTemplate(cid, st) {
    const host = $('#boTemplate');
    if (!host) return;
    const t = st.template || {};
    const courses = (S.courses || []).filter(c => String(c.id) !== String(cid));
    host.innerHTML = `
      <h3 id="boTplH" class="gwH">The syllabus this one is modelled on</h3>
      <p class="boTplNow">${t.custom
        ? `New syllabi follow <b>the syllabus of ${esc(t.from || 'another course')}</b>${t.saved_at ? ', kept on ' + esc(fmtDate(t.saved_at)) : ''}:
           its sections and the college's statements are kept word for word, and everything about that
           course and its instructor is replaced.`
        : `No college syllabus is set as the model on this computer, so new syllabi use a plain layout
           and leave a marked blank where each college statement belongs (accessibility, Title IX,
           academic integrity and so on). Set one below and those statements are copied in for you.`}</p>
      <div class="bdActs">
        <label class="srOnly" for="boTplCourse">A course whose syllabus is the model</label>
        <select id="boTplCourse"><option value="">Pick a course with a good syllabus…</option>${courses.map(c =>
          `<option value="${esc(c.id)}">${esc(c.name || c.title || ('Course ' + c.id))}</option>`).join('')}</select>
        <button class="btn" type="button" id="boTplSet">Use its syllabus as the model</button>
        ${t.custom ? '<button class="btn sm" type="button" id="boTplClear">Go back to the plain layout</button>' : ''}
      </div>
      <p class="bdHint">Reads that course's syllabus from Canvas once and keeps a copy on this computer.
        Nothing in Canvas changes. It is used only as a pattern; the other instructor's name and contact
        details are never carried into a new syllabus.</p>`;
    $('#boTplSet').onclick = () => {
      const id = $('#boTplCourse').value;
      if (!id) { setStatus('pick the course first', 'err'); $('#boTplCourse').focus(); return; }
      $('#boTplSet').disabled = true;
      api('/build/syllabus-template', { body: { course_id: id } })
        .then(info => { st.template = info; setStatus('that syllabus is now the model', 'ok'); paintTemplate(cid, st); })
        .catch(err => { $('#boTplSet').disabled = false; setStatus(firstLine(err.message), 'err'); });
    };
    const clear = $('#boTplClear');
    if (clear) clear.onclick = () => api('/build/syllabus-template/clear', { body: {} })
      .then(info => { st.template = info; setStatus('back to the plain layout', 'ok'); paintTemplate(cid, st); })
      .catch(err => setStatus(firstLine(err.message), 'err'));
  }

  /* --------------------------------------------------------- the frame */
  function stepsRow(st, current) {
    const done = {
      setup: !!st.plan,
      outline: !!st.plan && !(st.missing_topics || []).length,
      write: !!st.plan && !st.to_write && (st.items || []).length > 0,
      canvas: !!st.plan && (st.counts || {}).in_canvas > 0 && !st.to_write,
    };
    return `<ol class="steps boSteps" aria-label="Steps to build the course">${STEPS.map((s, i) => `
      <li><button class="step${done[s.id] ? ' done' : ''}" type="button" data-bostep="${s.id}"
        aria-current="${s.id === current ? 'step' : 'false'}">
        <span class="stepNum" aria-hidden="true">${i + 1}</span>${esc(s.label)}</button></li>`).join('')}</ol>`;
  }

  /* "2026-12-11" as "Fri, Dec 11", without the time zone moving the day. */
  function shortDay(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    if (!m) return '';
    return new Date(+m[1], +m[2] - 1, +m[3]).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
  }

  /* The numbered steps, on every screen that shows them, set-up included. */
  function wireSteps(cid, body, st) {
    body.querySelectorAll('[data-bostep]').forEach(b => {
      b.onclick = () => {
        const id = b.dataset.bostep;
        history.replaceState(null, '', '#/c/' + cid + '/build/course/' + id);
        if (id === 'setup') paintSetup(cid, body, st); else paint(cid, body, st, id);
      };
    });
  }

  function paint(cid, body, st, step) {
    S.buildout.state = st;
    S.buildout.step = step;
    const plan = st.plan;
    const lvl = (st.levels || []).find(l => l.id === plan.level) || {};
    const teach = plan.weeks.filter(w => w.kind !== 'break').length;
    body.innerHTML = `${stepsRow(st, step)}
      <p class="boSummary"><b>${esc(lvl.label || plan.level)}</b> · ${esc(plan.info.code || '')} ${esc(plan.info.title || '')}
        · ${esc(plan.info.term || '')} · <span class="boSpan">${esc(shortDay(plan.info.start))} to ${esc(shortDay(plan.info.end))}</span>
        · ${esc(n1(teach, 'week'))}${plan.weeks.length > teach
          ? ' and ' + esc(n1(plan.weeks.length - teach, 'week')) + ' with no class' : ''}
        · ${esc(n1((st.items || []).length, 'piece'))} planned</p>
      <div id="boStep"></div>`;
    wireSteps(cid, body, st);
    const host = $('#boStep');
    if (step === 'outline') paintOutline(cid, body, host, st);
    else if (step === 'write') paintWrite(cid, body, host, st);
    else paintCanvas(cid, body, host, st);
    const cur = body.querySelector('.step[aria-current="step"]');
    if (cur && S.buildout.focusStep) { cur.focus(); S.buildout.focusStep = false; }
  }

  const repaint = (cid, body, st, step) => { if (alive(cid, body)) paint(cid, body, st, step || S.buildout.step); };

  /* ------------------------------------------------------------ step 2 */
  function paintOutline(cid, body, host, st) {
    const plan = st.plan;
    const material = plan.material || [];
    const outline = plan.outline || null;
    const missing = st.missing_topics || [];
    host.innerHTML = `
      <section aria-labelledby="boMatH" class="boPanel">
        <h3 id="boMatH" class="gwH">What the instructor brought</h3>
        <p class="muted">An old syllabus, slides, notes, a chapter list: anything that says what the course
          covers. Word, PowerPoint, PDF or plain text. It is read on this computer and used to write the
          course; the files themselves are not uploaded to Canvas. Nothing here is required.</p>
        ${material.length ? `<ul class="boMaterial">${material.map(m => `
          <li><b>${esc(m.name)}</b> <span class="muted">· ${esc(n1(m.words || 0, 'word'))}</span>
            <button class="btn sm" type="button" data-bomrm="${esc(m.id)}" aria-label="Remove ${esc(m.name)}">Remove</button></li>`).join('')}</ul>`
          : '<p class="boNone">Nothing added yet.</p>'}
        <div class="bdActs">
          <label class="btn" for="boFile">Add files…</label>
          <input id="boFile" class="srOnly" type="file" multiple
            accept=".docx,.pptx,.pdf,.txt,.md,.csv,.html,.htm">
          <button class="btn" type="button" id="boPasteBtn" aria-expanded="false" aria-controls="boPasteBox">Paste text instead</button>
          <span class="hint" id="boFileNote" role="status"></span>
        </div>
        <div id="boPasteBox" hidden>
          <label class="bdField"><span>What is it?</span>
            <input id="boPasteName" type="text" autocomplete="off" placeholder="for example: chapter list"></label>
          <label class="bdField"><span>The text</span>
            <textarea id="boPasteText" rows="6"></textarea></label>
          <div class="bdActs"><button class="btn" type="button" id="boPasteAdd">Add this text</button></div>
        </div>
      </section>

      ${existingPanel(st)}
      <section aria-labelledby="boOutH" class="boPanel">
        <h3 id="boOutH" class="gwH">The outline: a topic for each week</h3>
        <fieldset class="boWide"><legend>For the whole course</legend>
          ${[['syllabus', 'Syllabus'], ['start_page', 'Start Here page'], ['syllabus_quiz', 'Syllabus quiz']].map(([k, label]) => `
            <label class="tick"><input type="checkbox" data-wide="${k}" ${(plan.options || {})[k] ? 'checked' : ''}> ${esc(label)}</label>`).join('')}
          ${st.mode === 'build_on' ? `<label class="tick"><input type="checkbox" data-wide="rename_modules"
            ${(plan.options || {}).rename_modules === false ? '' : 'checked'}> Rename the instructor's modules to the calendar names</label>` : ''}
          <span class="boPoints">${[['assignment', 'Assignment'], ['discussion', 'Discussion'], ['quiz', 'Quiz'], ['syllabus-quiz', 'Syllabus quiz']].map(([k, label]) => `
            <label class="boPoint">${esc(label)} <input type="number" min="0" step="1" data-points="${k}"
              value="${esc(String((plan.points || st.default_points || {})[k] ?? ''))}" aria-label="Points for each ${esc(label.toLowerCase())}"> points</label>`).join('')}
            <span class="bdHint">What each one is worth. It applies to pieces written from now on; one already written keeps its points until it is written again or changed on its own page.</span></span>
          ${plan.kept_syllabus && !(plan.options || {}).syllabus ? `<span class="bdHint">The course has a syllabus already, so it is
            kept. Tick Syllabus to write a new one from the model instead; nothing replaces theirs until you say so at the last step.</span>` : ''}
        </fieldset>
        ${plan.calendar_note ? `<p class="muted">${esc(plan.calendar_note)}</p>` : ''}
        ${st.needs_outline
          ? `<p class="muted">Each week's pages are written about its topic and what students should be able
               to do. Type them as the instructor talks, or let Claude propose them from the material and
               then correct them together. A topic you typed is never replaced.</p>`
          : `<p class="muted">A skeleton has no weekly pages, so it needs no topics. Add them if the
               instructor knows them: a topic is added to the module's name.</p>`}
        ${outline && outline.notes ? `<div class="callout"><b>Claude's note on the outline:</b> ${esc(outline.notes)}</div>` : ''}
        <div class="bdActs">
          <button class="btn ai" type="button" id="boPropose">${outline ? 'Ask Claude to propose again' : 'Ask Claude to propose the outline'}</button>
          <span class="hint">${material.length ? 'From ' + esc(n1(material.length, 'file')) + ' and the course description.'
            : 'With no material, it works from the course title and description.'} Nothing is sent to Canvas.</span>
        </div>
        <div class="gwTableWrap"><table class="gwTable boOutline">
          <caption class="srOnly">Every week of the term, its topic, what students should be able to do, and which pieces it gets</caption>
          <thead><tr><th scope="col">Week</th><th scope="col">Topic</th>
            <th scope="col">Students can… <span class="boOpt">(one a line)</span></th>
            <th scope="col">Pieces this week gets</th></tr></thead>
          <tbody>${plan.weeks.map((w, i) => w.kind === 'break' ? `
            <tr class="boBreak"><th scope="row">${esc(w.label)}</th>
              <td colspan="3">${esc(w.name || 'Campus break')}: no class. It gets an empty module of its own so students see the gap.</td></tr>` : `
            <tr data-week="${w.n}">
              <th scope="row">${w.kind === 'finals' ? 'Finals week' : 'Week ' + w.n}
                <span class="boDatesCell">${esc(w.label)}</span>
                ${w.note ? `<span class="boNote">${esc(w.note)}</span>` : ''}
                ${weekModule(st, w, i)}</th>
              <td><label class="srOnly" for="boT${i}">Topic for week ${w.n}</label>
                <input id="boT${i}" class="boTopic" type="text" autocomplete="off" value="${esc(w.topic || '')}"
                  ${missing.includes(w.n) ? 'aria-invalid="true"' : ''}>
                ${w.topic_source === 'claude' ? '<span class="boBy">proposed by Claude</span>' : ''}
                ${missing.includes(w.n) ? '<span class="boNeed">Needs a topic, or untick its pieces.</span>' : ''}</td>
              <td><label class="srOnly" for="boO${i}">What students can do after week ${w.n}</label>
                <textarea id="boO${i}" class="boObjs" rows="3">${esc((w.objectives || []).join('\n'))}</textarea></td>
              <td><fieldset class="boPieces"><legend class="srOnly">Pieces for week ${w.n}</legend>${PIECES.map(p => `
                <label class="tick"><input type="checkbox" data-piece="${p.id}"
                  ${pieceOn(st, w, p.id) ? 'checked' : ''}> ${esc(p.label)}</label>`).join('')}</fieldset></td>
            </tr>`).join('')}</tbody></table></div>
        <div class="bdActs">
          <span class="hint" id="boSaved" role="status">Changes are saved as you make them, on this computer.</span>
          <span class="spacer"></span>
          <button class="btn primary" type="button" id="boToWrite">Next: write it</button>
        </div>
      </section>`;

    // Material
    host.querySelectorAll('[data-bomrm]').forEach(b => {
      b.onclick = () => api(base(cid) + '/material/remove', { body: { id: b.dataset.bomrm } })
        .then(res => { setStatus('removed', 'ok'); repaint(cid, body, res, 'outline'); })
        .catch(err => setStatus(firstLine(err.message), 'err'));
    });
    $('#boFile').onchange = async ev => {
      const files = [...ev.target.files];
      const note = $('#boFileNote');
      let last = null;
      const problems = [];
      for (const f of files) {
        if (f.size > 10 * 1024 * 1024) { problems.push(f.name + ' is larger than 10 MB'); continue; }
        note.textContent = 'Reading ' + f.name + '…';
        try {
          const data = await new Promise((ok, bad) => {
            const r = new FileReader();
            r.onload = () => ok(String(r.result));
            r.onerror = () => bad(new Error('could not be read from the disk'));
            r.readAsDataURL(f);
          });
          last = (await api(base(cid) + '/material', { body: { name: f.name, data } })).state;
        } catch (err) { problems.push(firstLine(err.message)); }
      }
      if (problems.length) banner('warn', '<b>Not everything could be added.</b> ' + esc(problems.join(' · ')));
      setStatus(last ? 'added' : 'nothing was added', last ? 'ok' : 'err');
      if (last) repaint(cid, body, last, 'outline'); else if (note) note.textContent = '';
    };
    $('#boPasteBtn').onclick = () => {
      const box = $('#boPasteBox');
      box.hidden = !box.hidden;
      $('#boPasteBtn').setAttribute('aria-expanded', String(!box.hidden));
      if (!box.hidden) $('#boPasteName').focus();
    };
    $('#boPasteAdd').onclick = () => {
      const text = $('#boPasteText').value;
      if (!text.trim()) { setStatus('there is no text to add', 'err'); $('#boPasteText').focus(); return; }
      api(base(cid) + '/material', { body: { name: $('#boPasteName').value || 'Pasted text', text } })
        .then(res => { setStatus('added', 'ok'); repaint(cid, body, res.state, 'outline'); })
        .catch(err => setStatus(firstLine(err.message), 'err'));
    };

    // Outline edits: saved as they are made.
    let timer = null;
    const collect = () => [...host.querySelectorAll('tr[data-week]')].map(tr => {
      const pieces = {};
      tr.querySelectorAll('[data-piece]').forEach(c => { pieces[c.dataset.piece] = c.checked; });
      const row = { n: +tr.dataset.week, topic: tr.querySelector('.boTopic').value,
        objectives: tr.querySelector('.boObjs').value, pieces };
      const pick = tr.querySelector('.boModule');
      if (pick) row.module = pick.value;
      return row;
    });
    const saveNow = () => {
      clearTimeout(timer); timer = null;
      return api(base(cid) + '/plan', { body: { weeks: collect() } })
        .then(res => { S.buildout.state = res; const s = $('#boSaved'); if (s) s.textContent = 'Saved on this computer.'; return res; });
    };
    const saveSoon = () => {
      const s = $('#boSaved'); if (s) s.textContent = 'Saving…';
      clearTimeout(timer);
      timer = setTimeout(() => saveNow().catch(err => setStatus('could not save: ' + firstLine(err.message), 'err')), 700);
    };
    host.querySelector('.boOutline').addEventListener('input', saveSoon);
    host.querySelector('.boOutline').addEventListener('change', ev => {
      // Choosing a different module changes what the week already has, so the
      // row's ticks and its "already there" line are drawn again.
      if (ev.target.classList.contains('boModule')) {
        const n = +ev.target.closest('tr').dataset.week;
        clearTimeout(timer); timer = null;
        api(base(cid) + '/plan', { body: { weeks: [{ n, module: ev.target.value, pieces: null }] } })
          .then(res => { setStatus('saved', 'ok'); repaint(cid, body, res, 'outline'); })
          .catch(err => setStatus('could not save: ' + firstLine(err.message), 'err'));
        return;
      }
      saveSoon();
    });
    host.querySelectorAll('[data-wide]').forEach(box => {
      box.onchange = () => {
        (timer ? saveNow() : Promise.resolve())
          .then(() => api(base(cid) + '/plan', { body: { options: { [box.dataset.wide]: box.checked } } }))
          .then(res => { setStatus('saved', 'ok'); repaint(cid, body, res, 'outline'); })
          .catch(err => setStatus('could not save: ' + firstLine(err.message), 'err'));
      };
    });
    host.querySelectorAll('[data-points]').forEach(box => {
      box.onchange = () => {
        if (box.value === '' || +box.value < 0) return;
        (timer ? saveNow() : Promise.resolve())
          .then(() => api(base(cid) + '/plan', { body: { points: { [box.dataset.points]: +box.value } } }))
          .then(res => { S.buildout.state = res; setStatus('saved', 'ok'); })
          .catch(err => setStatus('could not save: ' + firstLine(err.message), 'err'));
      };
    });
    const reread = $('#boReadAgain');
    if (reread) reread.onclick = () => (timer ? saveNow() : Promise.resolve()).then(() => readCourse(cid, body, S.buildout.state || st));
    onLeaveSave(saveNow, () => !!timer);

    $('#boPropose').onclick = () => {
      (timer ? saveNow() : Promise.resolve()).then(() => runJob('Planning the weeks with Claude',
        () => api(base(cid) + '/outline', { body: {} }),
        res => { setStatus('the outline is proposed: read it through together', 'ok'); repaint(cid, body, res.state, 'outline'); },
        { autoClose: true })).catch(err => setStatus(firstLine(err.message), 'err'));
    };
    $('#boToWrite').onclick = () => {
      saveNow().then(res => { history.replaceState(null, '', '#/c/' + cid + '/build/course/write');
        S.buildout.focusStep = true; repaint(cid, body, res, 'write'); })
        .catch(err => setStatus('could not save: ' + firstLine(err.message), 'err'));
    };
  }

  /* What was read from the course, and how it sits on the plan. */
  function existingPanel(st) {
    const ex = st.existing;
    if (st.mode === 'new' || (!ex && st.mode !== 'build_on' && st.mode !== 'fresh')) return '';
    if (!ex) {
      return `<section class="boPanel" aria-labelledby="boExH"><h3 id="boExH" class="gwH">Already in the course</h3>
        <p class="muted">The course has not been read yet.</p>
        <div class="bdActs"><button class="btn" type="button" id="boReadAgain">Read what is in the course</button>
          <span class="hint">Reads Canvas. Nothing there is changed.</span></div></section>`;
    }
    const skipped = ex.files_skipped || [];
    const left = (ex.modules || []).filter(m => m.week == null && !m.start);
    return `<section class="boPanel" aria-labelledby="boExH">
      <h3 id="boExH" class="gwH">Already in the course</h3>
      <p class="muted">Read on ${esc(fmtDate(ex.at) || '')}: ${esc(ex.sentence)}.
        ${st.mode === 'build_on'
          ? 'Each module the instructor made is laid on a week below, by the number in its name or by its order; change any of them in the Week column. Their work stays, and Claude writes to fit beside it.'
          : 'Starting fresh: this is kept on this computer for Claude to draw from. It is cleared out of the course at the last step, after the backup.'}</p>
      ${st.mode === 'build_on' && left.length ? `<p class="muted">Not on any week, so left exactly as ${left.length === 1 ? 'it is' : 'they are'}:
        ${esc(left.map(m => m.name).join(', '))}.</p>` : ''}
      ${ex.submitted ? `<div class="callout bad">Work has already been handed in to ${esc(n1(ex.submitted, 'assignment'))}.
        Starting fresh is not offered for this course, because it would delete that work.</div>` : ''}
      ${(ex.notes || []).length ? `<div class="callout">${ex.notes.map(esc).join('<br>')}</div>` : ''}
      ${(ex.files_read || []).length || skipped.length ? `<details class="boFilesRead"><summary>${esc(n1((ex.files_read || []).length, 'file'))}
          read for ${(ex.files_read || []).length === 1 ? 'its' : 'their'} words${skipped.length ? ', ' + esc(String(skipped.length)) + ' not read' : ''}</summary>
        <ul class="boMaterial">${(ex.files_read || []).map(n => `<li><b>${esc(n)}</b> <span class="muted">· read</span></li>`).join('')}
          ${skipped.map(f => `<li><b>${esc(f.name)}</b> <span class="muted">· not read: ${esc(f.why)}</span></li>`).join('')}</ul></details>` : ''}
      <div class="bdActs"><button class="btn sm" type="button" id="boReadAgain">Read the course again</button>
        <span class="hint">If the instructor changed something in Canvas since. Reads only.</span></div>
    </section>`;
  }

  /* Which of the instructor's modules a week is, and what it already holds. */
  function weekModule(st, w, i) {
    if (st.mode !== 'build_on' || !st.existing) return '';
    const mods = st.existing.modules || [];
    if (!mods.length) return '';
    const cur = w.existing ? String(w.existing.id) : 'new';
    const has = (w.existing && w.existing.has) || null;
    const bits = has ? [['page', 'page'], ['assignment', 'assignment'], ['discussion', 'discussion'], ['quiz', 'quiz', 'quizzes']]
      .filter(([k]) => has[k]).map(([k, one, many]) => n1(has[k], one, many)) : [];
    return `<label class="srOnly" for="boM${i}">The module week ${w.n} uses</label>
      <select id="boM${i}" class="boModule"><option value="new"${cur === 'new' ? ' selected' : ''}>a new module</option>${mods.map(m =>
        `<option value="${esc(m.id)}"${String(m.id) === cur ? ' selected' : ''}>${esc(m.name || 'Untitled module')}</option>`).join('')}</select>
      ${has ? `<span class="boNote">Already there: ${esc(bits.join(', ') || 'nothing yet')}. Only what it lacks is ticked.</span>` : ''}`;
  }

  /* A week's ticks: its own if the designer set them, else what the level gives. */
  function pieceOn(st, w, piece) {
    if (w.pieces) return !!w.pieces[piece];
    return (st.items || []).some(it => it.week === w.n && it.role === piece);
  }

  /* An edit still waiting on its timer is saved before the page moves on. */
  function onLeaveSave(saveNow, pending) {
    if (typeof onLeave !== 'function') return;
    onLeave(() => { if (pending()) saveNow().catch(() => {}); });
  }

  /* ------------------------------------------------------------ step 3 */
  function paintWrite(cid, body, host, st) {
    const items = st.items || [];
    const byKey = {};
    items.forEach(it => { byKey[it.key] = it; });
    const c = st.counts || {};
    const missing = st.missing_topics || [];
    const noMaterial = !(st.plan.material || []).length;
    const anyLesson = items.some(it => it.role === 'lesson');
    host.innerHTML = `
      <section class="boPanel" aria-labelledby="boWriteH">
        <h3 id="boWriteH" class="gwH">Write the course</h3>
        <p class="muted">Claude writes each piece in the school's page design and checks it. Each one is
          saved on this computer as a draft you can open, read and change. Nothing is sent to Canvas here.
          To leave out the syllabus, the Start Here page or the syllabus quiz, or to change what each piece is
          worth, use <b>For the whole course</b> on the Outline step.</p>
        ${missing.length ? `<div class="callout bad">${missing.length === 1 ? 'Week ' + esc(missing[0]) + ' has'
          : 'Weeks ' + esc(missing.join(', ')) + ' have'} pieces planned but no topic. Go back to
          <b>Outline</b> and give ${missing.length === 1 ? 'it' : 'them'} a topic, or untick the pieces.</div>` : ''}
        ${noMaterial && anyLesson ? `<div class="callout">No material was added, so the lesson pages are written
          from what is generally taught about each topic, with marked blanks where the instructor's own
          examples belong. Read them with the instructor before they go to students.</div>` : ''}
        <div class="bdActs">
          <button class="btn ai" type="button" id="boWrite" ${st.to_write && !missing.length ? '' : 'disabled'}>${
            st.to_write ? 'Write ' + esc(n1(st.to_write, 'piece')) + ' with Claude' : 'Everything is written'}</button>
          <span class="hint">${st.to_write ? 'About ' + esc(n1(st.minutes, 'minute')) + ', three at a time. You can stop it and carry on later: what is written stays written.'
            : esc(n1(items.length, 'piece')) + ' written.'}</span>
          <span class="spacer"></span>
          <button class="btn${st.to_write ? '' : ' primary'}" type="button" id="boToCanvas">Next: put it in Canvas</button>
        </div>
        <p class="boCounts" role="status">${[
          c.written ? n1(c.written, 'piece') + ' written and passing' : '',
          c.to_fix ? n1(c.to_fix, 'piece') + ' to fix' : '',
          c.failed ? n1(c.failed, 'piece') + ' could not be written' : '',
          c.in_canvas ? n1(c.in_canvas, 'piece') + ' in Canvas' : '',
          c.changed ? n1(c.changed, 'piece') + ' changed since' : '',
          c.planned ? n1(c.planned, 'piece') + ' not written yet' : '',
        ].filter(Boolean).map(esc).join(' · ')}</p>
      </section>
      <div class="gwTableWrap"><table class="gwTable boItems">
        <caption class="srOnly">Every module of the course and the pieces in it</caption>
        <thead><tr><th scope="col">Module and piece</th><th scope="col">What</th>
          <th scope="col">Where it stands</th><th scope="col"><span class="srOnly">Actions</span></th></tr></thead>
        <tbody>${rowsFor(cid, st, null, byKey)}${(st.modules || []).map(m => `
          <tr class="boMod"><th scope="rowgroup" colspan="4">${esc(m.name)}
            ${m.items.length ? '' : '<span class="muted"> · empty for now</span>'}</th></tr>
          ${m.items.map(k => itemRow(cid, byKey[k])).join('')}`).join('')}</tbody></table></div>`;

    const refresh = res => repaint(cid, body, (res && res.state) || st, 'write');
    const run = (title, payload) => runJob(title, () => api(base(cid) + '/write', { body: payload }),
      res => {
        const bad = (res.failed || []).length;
        setStatus(res.stopped ? 'stopped; what was written is kept'
          : bad ? n1(bad, 'piece') + ' could not be written' : 'written', bad ? 'err' : 'ok');
        refresh(res);
      }, { autoClose: true });
    $('#boWrite').onclick = () => run('Writing the course', {});
    host.querySelectorAll('[data-boredo]').forEach(b => {
      b.onclick = () => {
        const it = byKey[b.dataset.boredo];
        const doIt = () => run('Writing “' + it.title + '” again', { keys: [it.key], redo: true });
        if (!it.edited) return doIt();
        askConfirm({ summary: 'You changed “' + it.title + '” by hand. Writing it again replaces your '
          + 'version with a new one from Claude. Your version is not kept.' }, doIt,
          { title: 'Replace your version?', verb: 'Yes, write it again',
            note: 'Nothing in Canvas changes.' });
      };
    });
    $('#boToCanvas').onclick = () => {
      history.replaceState(null, '', '#/c/' + cid + '/build/course/canvas');
      S.buildout.focusStep = true;
      paint(cid, body, st, 'canvas');
    };
  }

  function rowsFor(cid, st, _m, byKey) {
    const loose = (st.items || []).filter(it => !it.module);
    return loose.length ? `<tr class="boMod"><th scope="rowgroup" colspan="4">The course itself</th></tr>
      ${loose.map(it => itemRow(cid, byKey[it.key])).join('')}` : '';
  }

  function itemRow(cid, it) {
    if (!it) return '';
    const [word, cls] = STATE_WORDS[it.state] || [it.state, 'muted'];
    const href = it.draft_id ? '#/c/' + esc(cid) + '/build/draft/' + esc(it.draft_id) : '';
    return `<tr>
      <td class="boItem">${href ? `<a href="${href}">${esc(it.title)}</a>` : esc(it.title)}
        ${it.points != null ? `<span class="muted"> · ${esc(it.points)} points</span>` : ''}
        ${it.questions ? `<span class="muted"> · ${esc(n1(it.questions, 'question'))}</span>` : ''}
        ${it.edited ? '<span class="boBy">changed by you</span>' : ''}</td>
      <td>${esc(it.role_word || '')}</td>
      <td>${pill(word, cls)}${it.why ? `<span class="boWhy">${esc(it.why)}</span>` : ''}
        ${it.error ? `<span class="boWhy">${esc(it.error)}</span>` : ''}
        ${it.url ? ` <a class="cvOpen" href="${esc(it.url)}" target="_blank" rel="noopener"
          aria-label="Open in Canvas: ${esc(it.title)} (opens in a new tab)">Open in Canvas</a>` : ''}</td>
      <td class="boActs">${href ? `<a class="btn sm" href="${href}" aria-label="Open ${esc(it.title)}">Open</a>` : ''}
        ${it.draft_id || it.state === 'failed' ? `<button class="btn sm" type="button" data-boredo="${esc(it.key)}"
          aria-label="Write ${esc(it.title)} again">${it.state === 'failed' ? 'Try again' : 'Write it again'}</button>` : ''}</td>
    </tr>`;
  }

  /* ------------------------------------------------------------ step 4 */
  function paintCanvas(cid, body, host, st) {
    const c = st.counts || {};
    const ready = (c.written || 0) + (c.changed || 0);
    host.innerHTML = `
      ${backupPanel(st)}
      <section class="boPanel" aria-labelledby="boCanH">
        <h3 id="boCanH" class="gwH">Put it in Canvas</h3>
        <p class="muted">Everything is created unpublished unless you tick otherwise, so no student sees it
          until the instructor publishes it. New modules go after any that are already in the course.
          Nothing already in the course is deleted, and nothing this tool did not create is changed.
          You are shown exactly what will happen and asked before any of it does.</p>
        ${st.to_write ? `<div class="callout">${esc(n1(st.to_write, 'piece'))} ${st.to_write === 1 ? 'is' : 'are'} not written yet.
          You can put in what is ready now and come back for the rest: the modules are all created either way.</div>` : ''}
        ${c.to_fix ? `<div class="callout bad">${esc(n1(c.to_fix, 'piece'))} ${c.to_fix === 1 ? 'does' : 'do'} not pass
          the checks and will be left out until fixed. Open ${c.to_fix === 1 ? 'it' : 'them'} from the Write step.</div>` : ''}
        <div class="bdActs">
          <label class="tick"><input type="checkbox" id="boPublish"> Publish what is created</label>
          <label class="tick" id="boSylWrap" hidden><input type="checkbox" id="boSyl"${st.mode === 'fresh' ? ' checked' : ''}> Replace the syllabus that is already in the course</label>
        </div>
        <div class="bdActs">
          <button class="btn primary" type="button" id="boCheck">Check what would happen</button>
          <button class="btn danger" type="button" id="boSend"${st.must_clear ? ' disabled' : ''}>Put it in the course…</button>
          <span class="hint">${st.must_clear ? 'Clear out the old work above first: you chose to start fresh.'
            : esc(n1(ready, 'piece')) + ' ready to go. The check reads the course and changes nothing.'}</span>
        </div>
      </section>
      <div id="boPlan"></div>`;
    const opts = apply => ({ apply, publish: $('#boPublish').checked, replace_syllabus: $('#boSyl').checked });
    wireBackup(cid, body, st);
    const plan = $('#boPlan');
    const showPlan = (p, result) => {
      if (!p) return;
      $('#boSylWrap').hidden = !(p.has_syllabus && !p.syllabus_ours);
      paintPlan(cid, plan, p, result);
    };
    if (S.buildout.sendPlan && S.buildout.sendPlanFor === String(cid)) showPlan(S.buildout.sendPlan);
    $('#boCheck').onclick = () => runJob('Checking what would happen',
      () => api(base(cid) + '/send', { body: opts(false) }),
      res => {
        S.buildout.sendPlan = res.plan; S.buildout.sendPlanFor = String(cid);
        showPlan(res.plan);
        setStatus('checked; nothing was sent', 'ok');
      }, { autoClose: true });
    $('#boSend').onclick = () => runJobConfirmed('Putting the course in Canvas',
      token => api(base(cid) + '/send', { body: Object.assign(opts(true), { confirm: token }) }),
      res => {
        S.buildout.sendPlan = null;
        if (res.nothing) {
          setStatus('there was nothing new to put in the course', 'ok');
          showPlan(res.plan);
          return;
        }
        setStatus('the course is in Canvas', 'ok');
        announce('The course was put in Canvas');
        if (res.state) { S.buildout.state = res.state; }
        if (alive(cid, body)) { paint(cid, body, res.state || st, 'canvas'); paintPlan(cid, $('#boPlan'), res.plan, res); }
      },
      { title: 'Build this in the live course?', verb: 'Yes, build it' });
  }

  /* The backup, and for a fresh start the clearing out that depends on it. */
  function backupPanel(st) {
    if (st.mode === 'new' && !st.existing) return '';
    const b = st.backup;
    const fresh = st.mode === 'fresh';
    const blocked = !!(st.existing && st.existing.submitted);
    return `<section class="boPanel" aria-labelledby="boBakH">
      <h3 id="boBakH" class="gwH">${fresh ? 'First: back up, then clear out the old work' : 'Back up what is there first'}</h3>
      <p class="muted">${b ? `Last backup: <b>${esc(fmtDate(b.at) || '')}</b>, ${esc(b.name || '')}${b.kb ? ' (' + esc(b.kb) + ' KB)' : ''},
          on this computer. ${b.fresh ? '' : 'It is more than a day old, so it may not hold what is in the course now.'}`
        : 'No backup of this course is on this computer yet.'}
        A backup is Canvas's own copy of the whole course. It can be put back from Tools &gt; Import.</p>
      <div class="bdActs">
        <button class="btn${b && b.fresh ? '' : ' primary'}" type="button" id="boBackup">Back up the course now</button>
        <span class="hint">Asks first. Nothing in the course changes.</span>
      </div>
      ${fresh ? `
        <p class="muted">Starting fresh removes the modules, pages, assignments, discussions and quizzes that were in
          the course before. Its files are kept, and so is anything built here. Do this before putting the new
          work in: a new page or quiz that shares a name with an old one would otherwise be left out.</p>
        ${blocked ? '<div class="callout bad">Work has already been handed in in this course, so it cannot be cleared out. Go back to Set up and build on what is there instead.</div>' : ''}
        <div class="bdActs">
          <button class="btn" type="button" id="boClearCheck"${blocked ? ' disabled' : ''}>Check what would be removed</button>
          <button class="btn danger" type="button" id="boClear"${blocked || !(b && b.fresh) ? ' disabled' : ''}>Clear out the old work…</button>
          <span class="hint">${b && b.fresh ? 'You are shown every item and asked before anything is removed.'
            : 'Needs a backup made in the last day.'}</span>
        </div>
        <div id="boClearPlan"></div>` : ''}
    </section>`;
  }

  function wireBackup(cid, body, st) {
    const back = $('#boBackup');
    if (!back) return;
    const reopen = () => api(base(cid)).then(fresh => { if (alive(cid, body)) paint(cid, body, fresh, 'canvas'); });
    back.onclick = () => runJobConfirmed('Backing up the course',
      token => api('/tools/' + encodeURIComponent(cid) + '/export', { body: { type: 'common_cartridge', confirm: token } }),
      () => { setStatus('backed up on this computer', 'ok'); announce('The course was backed up'); reopen(); },
      { title: 'Back up this course?', verb: 'Yes, back it up' });
    // Looked up each time: clearing repaints the step, and the box that was
    // here when the buttons were wired is no longer the one on the page.
    const show = (p, done) => {
      const host = $('#boClearPlan');
      if (!host || !p) return;
      // After the fact, only what really went is listed as removed.
      const stuck = new Set(((done && done.failures) || []).map(f => f.title));
      const rows = (p.rows || []).filter(r => !done || !stuck.has(r.title));
      host.innerHTML = `
        ${p.refusal ? `<div class="callout bad">${esc(p.refusal)}</div>` : ''}
        ${done ? `<div class="callout${done.count ? ' ok' : ''}">${done.count ? '<b>Done.</b> ' : ''}${esc(done.sentence || '')}</div>` : ''}
        ${done && (done.failures || []).length ? `<div class="callout bad"><b>${esc(n1(done.failures.length, 'item'))} could not be removed:</b>
          <ul>${done.failures.map(f => `<li><b>${esc(f.title)}</b>: ${esc(f.reason)}</li>`).join('')}</ul></div>` : ''}
        ${rows.length ? `<h3 class="gwH">${done ? 'Removed' : 'Would be removed'} (${rows.length})</h3>
          <ul class="applyList">${rows.map(r => `<li class="${done ? 'done' : 'planned'}"><b>${esc(r.title || '(untitled)')}</b>
            <span class="muted"> ${esc(r.kind)}</span></li>`).join('')}</ul>
          <p class="muted gwNote">${done ? '' : 'A check only. Nothing has been removed.'}</p>`
          : (p.refusal || done ? '' : '<p class="muted">There is nothing of the old work left to remove.</p>')}`;
    };
    const check = $('#boClearCheck');
    if (check) check.onclick = () => runJob('Checking what would be removed',
      () => api(base(cid) + '/clear', { body: { apply: false } }),
      res => { show(res.plan); setStatus('checked; nothing was removed', 'ok'); }, { autoClose: true });
    const clear = $('#boClear');
    if (clear) clear.onclick = () => runJobConfirmed('Clearing out the old work',
      token => api(base(cid) + '/clear', { body: { apply: true, confirm: token } }),
      res => {
        if (res.nothing) { setStatus('there was nothing left to remove', 'ok'); show(res.plan); return; }
        const bad = (res.failures || []).length;
        setStatus(bad ? 'cleared, but ' + n1(bad, 'item') + ' could not be removed' : 'the old work is cleared out', bad ? 'err' : 'ok');
        announce('The old work was cleared out of the course');
        if (res.state && alive(cid, body)) { paint(cid, body, res.state, 'canvas'); show(res.plan, res); }
      },
      { title: 'Delete the old work from the live course?', verb: 'Yes, delete it' });
  }

  function paintPlan(cid, host, p, done) {
    if (!host || !p) return;
    const rows = p.rows || [];
    const mods = (p.modules || []).filter(m => m.action === 'create' || m.action === 'rename');
    const stale = p.stale || [];
    const result = done && done.result;
    host.innerHTML = `
      ${result ? `<div class="callout ok"><b>Done.</b> ${esc(done.sentence || '')}
          ${done.review_url ? `<a href="${esc(done.review_url)}" target="_blank" rel="noopener">Open the modules in Canvas</a> (opens in a new tab).` : ''}
          ${(result.mismatches || []).length ? `<br><b>Worth a look:</b> ${esc(result.mismatches.slice(0, 4).join('; '))}` : ''}
          <br>Next: give the work its due dates under <a href="#/c/${esc(cid)}/tools">Tools</a>, and when the
          instructor is happy with a module, publish it in Canvas.
          <br>Teaching other sections of this course? Open each one and use <b>Tools &gt; Import</b> with this
          course as the source, so it is built once and copied.</div>`
        : `<div class="callout"><b>${p.nothing && !mods.length ? 'Nothing to do.' : 'This is what would happen.'}</b> ${esc(p.sentence || '')}</div>`}
      ${mods.length ? `<h3 class="gwH">${result ? 'Modules' : 'Modules that would be created or renamed'} (${mods.length})</h3>
        <ul class="applyList">${mods.map(m => `<li class="${result ? 'done' : 'planned'}"><b>${esc(m.name)}</b>
          <span class="muted"> ${esc(result ? (m.action === 'create' ? 'created' : 'renamed')
            : (ACTION_WORDS[m.action] || [m.action])[0])}${m.was ? ' from “' + esc(m.was) + '”' : ''}</span></li>`).join('')}</ul>` : ''}
      ${stale.length ? `<h3 class="gwH">Modules from an earlier run that the plan no longer has (${stale.length})</h3>
        <ul class="applyList">${stale.map(x => `<li class="${x.action === 'remove' ? (result ? 'done' : 'planned') : 'bad'}"><b>${esc(x.name)}</b>
          <span class="muted"> ${x.action === 'remove' ? (result ? 'removed: it was empty' : 'empty, so it will be removed')
            : 'has ' + esc(n1(x.items, 'item')) + ' in it, so it is left. Move or delete it in Canvas if it is not wanted.'}</span></li>`).join('')}</ul>` : ''}
      <h3 class="gwH">Pieces (${rows.length})</h3>
      <div class="gwTableWrap"><table class="gwTable">
        <caption class="srOnly">Every piece of the plan and what would happen to it</caption>
        <thead><tr><th scope="col">Piece</th><th scope="col">What</th><th scope="col">Module</th>
          <th scope="col">What happens</th><th scope="col">Why</th></tr></thead>
        <tbody>${rows.map(r => { const [word, cls] = ACTION_WORDS[r.action] || [r.action, 'muted']; return `<tr>
          <th scope="row">${esc(r.title)}</th><td>${esc(r.what)}</td><td>${esc(r.module || '')}</td>
          <td>${pill(result && r.action !== 'skip' ? (r.action === 'create' ? 'created' : 'replaced') : word, cls)}</td>
          <td class="muted">${esc(r.reason || '')}</td></tr>`; }).join('')}</tbody></table></div>
      <p class="muted gwNote">${result ? '' : 'A check only. Nothing has been sent to Canvas.'}</p>`;
  }

  /* ---------------------------------------------------------- register */
  if (!Studio.buildTabs.some(t => t.id === 'course')) {
    Studio.buildTabs.push({ id: 'course', label: 'Build a whole course', open });
  }
  Studio.buildout = { open };
})();
