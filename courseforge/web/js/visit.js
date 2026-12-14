/* visit.js: the hour an instructor spends with a designer on one course.

   Three tabs in a course, and one page across courses:
     Report card   where the course stands, on one page, to open the visit with
     Questions     everything only the instructor can answer, one at a time
     Summary       what was done and what is still to do, to hand over
     #/prep        look at tomorrow's courses today, so nobody watches a bar

   Nothing here writes to Canvas. Prep reads it; answers are saved on this
   computer beside the files they belong to, where Review and Upload already
   look; the summary is a page. An instructor is often watching this screen,
   so it is written in their words, not the tool's. */
(function () {
  'use strict';

  S.visit = S.visit || { askFilter: 'open', askAt: null, since: 'session' };
  /* Plug-in points (docs/VISIT-EXTENSIONS.md). A feature script loaded after
     this one adds to them; nothing here has to change for a new feature.
       tabs:        [{ id, label, open(cid, body, rest) }]  extra tabs, before Summary
       cardExtras:  [fn(cid, card, el)]  a section under the report card; fill `el`
       estimate:    fn({ course_ids, fix_pdfs }) -> Promise<string>  "about 12 minutes" */
  window.Studio = window.Studio || {};
  const EXT = (Studio.visit = Studio.visit || {});
  EXT.tabs = EXT.tabs || [];
  EXT.cardExtras = EXT.cardExtras || [];
  const allTabs = () => [TABS[0], TABS[1], ...EXT.tabs.map(t => ({ id: t.id, label: t.label })), TABS[2]];
  const estimateInto = (node, ask) => {
    if (!node || typeof EXT.estimate !== 'function') return;
    Promise.resolve().then(() => EXT.estimate(ask))
      .then(text => { if (node.isConnected) node.textContent = text ? ' ' + text : ''; })
      .catch(() => {});
  };
  const base = cid => '/visit/' + encodeURIComponent(cid);
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const when = iso => (typeof fmtDate === 'function' && fmtDate(iso)) || iso || '';
  const TABS = [
    { id: 'card', label: 'Report card' },
    { id: 'ask', label: 'Questions for the instructor' },
    { id: 'summary', label: 'Summary' },
  ];

  async function openVisit(cid, rest) {
    rest = Array.isArray(rest) ? rest : [];
    const tab = allTabs().some(t => t.id === rest[0]) ? rest[0] : 'card';
    S.visit.courseId = String(cid);
    showView('area');
    await courseCrumbs(cid, [{ label: 'Visit' }]);
    if (S.visit.courseId !== String(cid)) return;
    $('#headerActions').innerHTML = '';
    areaHead('Visit', 'For the hour with the instructor: where the course stands, what only '
      + 'they can answer, and what to hand them at the end. Nothing here changes Canvas.');
    areaTabs(allTabs(), tab, id => { if (id !== tab) location.hash = '#/c/' + cid + '/visit/' + id; });
    // Each opening paints into its own box. Clicking from one tab to the next
    // before the first has answered used to let the slow answer paint over the
    // tab now showing; a box that has been replaced is no longer connected,
    // and every tab checks that before it paints.
    const body = document.createElement('div');
    body.className = 'vsTabBody';
    body.innerHTML = '<p class="hint">Reading what is on this computer…</p>';
    $('#areaBody').replaceChildren(body);
    const ext = EXT.tabs.find(t => t.id === tab);
    if (ext) {
      try { return await ext.open(cid, body, rest.slice(1)); }
      catch (err) {
        body.innerHTML = `<div class="callout bad">This part could not be shown: ${esc(firstLine(err.message))}</div>`;
        return;
      }
    }
    if (tab === 'ask') return openAsk(cid, body);
    if (tab === 'summary') return openSummary(cid, body);
    return openCard(cid, body);
  }

  /* ------------------------------------------------------------ report card */
  const SEV = { 3: 'v-fail', 2: 'v-warn', 1: 'v-unknown' };

  function prepNow(cid, after) {
    runJob('Getting the course ready', () => api('/visit/prep', { body: { course_ids: [String(cid)] } }),
      res => {
        const c = ((res && res.courses) || [])[0] || {};
        setStatus(c.errors && c.errors.length ? 'ready, with ' + n1(c.errors.length, 'problem')
          : 'the course is ready', c.errors && c.errors.length ? 'err' : 'ok');
        after();
      });
  }

  async function openCard(cid, body) {
    let c;
    try { c = await api(base(cid) + '/card'); }
    catch (err) { body.innerHTML = `<div class="callout bad">Could not read the course: ${esc(firstLine(err.message))}</div>`; return; }
    if (S.visit.courseId !== String(cid) || !body.isConnected) return;
    const sc = c.score || {};
    const sess = c.session || {};
    const live = sess.started_at && !sess.ended_at;

    const scoreHtml = sc.now == null
      ? `<div class="vsScore none"><span class="vsScoreNote">${esc(sc.headline || 'No score yet.')}</span></div>`
      : `<div class="vsScore">
          <div class="vsNum"><span class="vsNumLbl">Before</span><b>${esc(sc.before_text)}</b></div>
          <span class="vsArrow" aria-hidden="true">→</span>
          <div class="vsNum now"><span class="vsNumLbl">Now</span><b>${esc(sc.now_text)}</b></div>
          <div class="vsScoreNote"><p>${esc(sc.headline || '')}</p>
            ${sc.caveat ? `<p class="muted">${esc(sc.caveat)}</p>` : ''}
            <details><summary>How this is measured</summary><p class="muted">${esc(sc.method || '')}</p></details>
          </div></div>`;

    const section = s => {
      const none = !s.listed;
      const waiting = s.listed && !s.looked_at;
      // Before anything has been read, "none" would be a guess.
      const head = none ? (c.needs_prep ? 'not looked at yet' : 'none in this course')
        : waiting ? n1(s.listed, 'file') + ', not looked at yet'
          : s.looked_at + ' looked at · ' + s.clean + ' with nothing to fix';
      return `<article class="vsSec">
        <h3><a href="${esc(s.href)}">${esc(s.label)}</a></h3>
        <p class="muted">${esc(head)}</p>
        ${s.findings.length ? `<ul class="vsFind">${s.findings.map(f =>
          `<li>${pill(f.severity >= 3 ? 'fix first' : f.severity === 2 ? 'to fix' : 'to check', SEV[f.severity] || 'v-unknown')} ${esc(f.text)}</li>`).join('')}</ul>`
          : (s.looked_at ? '<p class="vsGood">Nothing found to fix.</p>' : '')}
        ${s.waiting_upload ? `<p class="hint">${esc(n1(s.waiting_upload, 'fixed file'))} on this computer, not uploaded yet.</p>` : ''}
      </article>`;
    };

    const pol = c.policies;
    body.innerHTML = `
      <div class="vsSession vsNoPrint">
        ${live
          ? `<span><b>Visit in progress</b>${sess.instructor ? ' with ' + esc(sess.instructor) : ''},
              started ${esc(when(sess.started_at))}.</span>
             <span class="spacer"></span>
             <a class="btn" href="#/c/${esc(cid)}/visit/ask">Go to the questions</a>
             <button class="btn primary" type="button" id="vsEnd">End the visit and open the summary</button>`
          : `<label class="vsWho">Instructor <input id="vsInstructor" type="text" autocomplete="off"
                placeholder="their name, for the summary (optional)" value=""></label>
             <button class="btn primary" type="button" id="vsStart">Start the visit</button>
             <span class="hint">Marks where the summary begins. It changes nothing in Canvas.</span>`}
      </div>
      ${c.needs_prep ? `<div class="callout warn vsNoPrint"><b>This course has not been looked at yet.</b>
          Getting it ready reads the pages and downloads and checks the files. It takes a few minutes
          and writes nothing to Canvas.
          <button class="btn primary" type="button" id="vsPrep">Get this course ready</button>
          <span class="hint" id="vsPrepEta"></span></div>` : ''}
      ${(c.prep_errors || []).length ? `<div class="callout warn">Last time this course was prepared,
          ${esc(n1(c.prep_errors.length, 'step'))} did not finish: ${esc(c.prep_errors.join('; '))}</div>` : ''}
      <section class="vsCard" aria-labelledby="vsCardH">
        <h2 id="vsCardH">${esc(c.course)}</h2>
        ${scoreHtml}
        ${c.first.length ? `<div class="vsFirst"><h3>Start here</h3>
          <ol>${c.first.map(f => `<li><a href="${esc(f.href)}">${esc(f.text)}</a></li>`).join('')}</ol></div>` : ''}
        <div class="vsGrid">${c.sections.map(section).join('')}
          <article class="vsSec">
            <h3>Syllabus statements</h3>
            ${pol ? `<p>${esc(pol.summary || '')}</p>
                ${pol.missing.length ? `<ul class="vsFind">${pol.missing.map(m =>
                  `<li>${pill('missing', 'v-warn')} ${esc(m)}</li>`).join('')}</ul>` : ''}`
              : '<p class="muted">Not checked yet. Getting the course ready checks it.</p>'}
          </article>
          <article class="vsSec">
            <h3><a href="#/c/${esc(cid)}/visit/ask">Questions for the instructor</a></h3>
            <p>${c.questions.total ? esc(c.questions.open + ' open of ' + c.questions.total)
              : '<span class="muted">None so far.</span>'}</p>
            <p class="muted">What a picture shows, what a slide is called, whether a bold line is a heading.</p>
          </article>
        </div>
      </section>
      <div id="vsExtras"></div>
      <p class="hint vsNoPrint">${c.prepared_at ? 'Looked at ' + esc(when(c.prepared_at)) + '. ' : ''}
        <button class="btn sm" type="button" id="vsAgain">Look at the course again</button>
        <button class="btn sm" type="button" id="vsPrint">Print this page</button></p>`;

    const again = () => openCard(cid, body);
    const start = $('#vsStart');
    if (start) start.onclick = async () => {
      try {
        await api(base(cid) + '/session', { body: { action: 'start', instructor: $('#vsInstructor').value } });
        setStatus('visit started', 'ok');
        again();
      } catch (err) { setStatus(firstLine(err.message), 'err'); }
    };
    const end = $('#vsEnd');
    if (end) end.onclick = async () => {
      try {
        await api(base(cid) + '/session', { body: { action: 'end' } });
        S.visit.since = 'session';
        location.hash = '#/c/' + cid + '/visit/summary';
      } catch (err) { setStatus(firstLine(err.message), 'err'); }
    };
    const prep = $('#vsPrep');
    if (prep) prep.onclick = () => prepNow(cid, again);
    $('#vsAgain').onclick = () => prepNow(cid, again);
    estimateInto($('#vsPrepEta'), { course_ids: [String(cid)], fix_pdfs: true });
    const extras = $('#vsExtras');
    EXT.cardExtras.forEach(fn => {
      const el = document.createElement('section');
      el.className = 'vsExtra';
      extras.appendChild(el);
      Promise.resolve().then(() => fn(cid, c, el)).then(html => {
        if (typeof html === 'string') el.innerHTML = html;
        if (!el.childNodes.length) el.remove();
      }).catch(() => el.remove());
    });
    $('#vsPrint').onclick = () => window.print();
  }

  /* ------------------------------------------------------------- questions */
  const ASK_FILTERS = [
    { id: 'open', label: 'To ask', test: q => q.open },
    { id: 'done', label: 'Answered', test: q => q.done },
    { id: 'skipped', label: 'Skipped', test: q => q.skipped },
  ];

  async function openAsk(cid, body) {
    let st;
    try { st = await api(base(cid) + '/ask'); }
    catch (err) { body.innerHTML = `<div class="callout bad">Could not read the questions: ${esc(firstLine(err.message))}</div>`; return; }
    if (S.visit.courseId !== String(cid) || !body.isConnected) return;
    paintAsk(cid, body, st);
  }

  function paintAsk(cid, body, st) {
    const mem = S.visit;
    const filter = ASK_FILTERS.find(f => f.id === mem.askFilter) || ASK_FILTERS[0];
    const list = st.items.filter(filter.test);
    let q = list.find(x => x.id === mem.askAt) || list[0] || null;
    mem.askAt = q ? q.id : null;
    const at = q ? list.indexOf(q) : -1;

    const chips = `<div class="chips vsNoPrint" role="group" aria-label="Show">${ASK_FILTERS.map(f =>
      `<button class="chip" type="button" data-askf="${f.id}" aria-pressed="${f.id === filter.id}">${esc(f.label)}
        <span class="cnum">${st.items.filter(f.test).length}</span></button>`).join('')}</div>`;

    if (!st.items.length) {
      body.innerHTML = '';
      body.appendChild(emptyState('There is nothing to ask yet. Questions appear once the course\'s '
        + 'PowerPoint, Word and PDF files have been looked at: pictures with no description, slides '
        + 'with no title, bold lines that may be headings.', 'Open the report card',
        () => { location.hash = '#/c/' + cid + '/visit/card'; }));
      return;
    }

    const pending = st.pdf_pending
      ? `<div class="callout vsNoPrint">Answers about PDF pictures are saved. One more step writes them
          into the fixed PDFs and checks the files again.
          <button class="btn primary" type="button" id="askFinish">Write them into the PDFs</button></div>` : '';

    let pane;
    if (!q) {
      pane = `<div class="empty"><p>${filter.id === 'open'
        ? '<b>Every question is answered or skipped.</b> Answers for Word and PowerPoint files are '
          + 'applied when each file is uploaded from the Accessibility tabs.'
        : 'Nothing here.'}</p></div>`;
    } else {
      const head = `<p class="vsAskHead">Question ${at + 1} of ${list.length}
        <span class="muted">· ${esc(q.source)} · ${esc(q.file)}${q.where ? ' · ' + esc(q.where) : ''}</span></p>`;
      const nearby = q.context ? `<p class="vsNear"><span class="muted">Text near it:</span> ${esc(q.context)}</p>` : '';
      if (q.type === 'image') {
        pane = `${head}
          <h2 class="vsAskQ">What does this picture show, and why is it here?</h2>
          <div class="vsAskPic">${q.picture
            ? `<img src="${esc(q.picture)}" alt="The picture being described">`
            : '<p class="muted">No preview could be made of this picture. Open the file to see it.</p>'}</div>
          ${nearby}
          <label class="vsAskLbl" for="askText">In the instructor's words</label>
          <textarea id="askText" rows="3" maxlength="600"
            placeholder="For example: a labelled diagram of a plant cell; the point is where the nucleus sits">${esc(q.answer || '')}</textarea>
          <p class="hint"><span id="askCount"></span> A description is read aloud to a student who cannot see the
            picture. Up to 110 characters is kept.</p>
          <div class="vsAskActs">
            <button class="btn primary" type="button" id="askSave">Save and go to the next</button>
            <button class="btn ai" type="button" id="askPolish"
              title="Claude shortens what you typed into a description of at most 110 characters. You can still edit it.">Tidy it with Claude</button>
            <button class="btn" type="button" id="askDeco"
              title="For a picture that carries no information, such as a border or a stock photo">It is only decoration</button>
            <button class="btn" type="button" id="askSkip">Skip for now</button>
          </div>`;
      } else if (q.type === 'title') {
        pane = `${head}
          <h2 class="vsAskQ">This slide has no title. What is it about?</h2>
          ${q.context ? `<blockquote class="vsQuote">${esc(q.context)}</blockquote>`
            : '<p class="muted">The slide has no text to show here.</p>'}
          <label class="vsAskLbl" for="askText">Slide title</label>
          <input id="askText" type="text" maxlength="120" value="${esc(q.answer || '')}"
            placeholder="A few words, as it would appear at the top of the slide">
          <p class="hint">A screen reader announces the title when a student moves to the slide.</p>
          <div class="vsAskActs">
            <button class="btn primary" type="button" id="askSave">Save and go to the next</button>
            <button class="btn ai" type="button" id="askPolish"
              title="Type what the slide is about in a sentence; Claude makes a short title of it">Make a title with Claude</button>
            <button class="btn" type="button" id="askSkip">Skip for now</button>
          </div>`;
      } else {
        pane = `${head}
          <h2 class="vsAskQ">Is this line meant to be a heading?</h2>
          <blockquote class="vsQuote"><b>${esc(q.text || '')}</b></blockquote>
          ${nearby}
          <p class="hint">It is bold, but a screen reader does not announce bold. A real heading lets a
            student jump to this part of the document.</p>
          <div class="vsAskActs">
            <button class="btn primary" type="button" id="askYes">Yes, make it a heading</button>
            <button class="btn" type="button" id="askNo">No, it is just bold</button>
            <button class="btn" type="button" id="askSkip">Skip for now</button>
          </div>`;
      }
    }

    body.innerHTML = `<p class="vsAskSum" role="status">${esc(st.open)} to ask · ${esc(st.answered)} answered
        · ${esc(st.skipped)} skipped</p>${chips}${pending}
      <div class="vsAsk">
        <div class="vsAskPane">${pane}</div>
        <ol class="vsAskList" aria-label="${esc(filter.label)}">${list.map((x, i) =>
          `<li><button type="button" class="vsAskItem" data-ask="${esc(x.id)}" aria-current="${x.id === mem.askAt}">
            <span class="vsAskKind">${x.type === 'image' ? 'Picture' : x.type === 'title' ? 'Slide title' : 'Heading?'}</span>
            <span class="muted">${esc(x.file)}${x.where ? ' · ' + esc(x.where) : ''}</span></button></li>`).join('')}</ol>
      </div>`;

    body.querySelectorAll('[data-askf]').forEach(b => {
      b.onclick = () => { mem.askFilter = b.dataset.askf; mem.askAt = null; paintAsk(cid, body, st); };
    });
    body.querySelectorAll('[data-ask]').forEach(b => {
      b.onclick = () => { mem.askAt = b.dataset.ask; paintAsk(cid, body, st); };
    });
    const finish = $('#askFinish');
    if (finish) finish.onclick = () => runJob('Writing the answers into the PDFs',
      () => api(base(cid) + '/ask/finish', { body: {} }),
      res => { setStatus('the PDF answers are in the files', 'ok'); paintAsk(cid, body, (res && res.state) || st); });
    if (!q) return;

    const next = () => { const after = list[at + 1] || list[at - 1]; mem.askAt = after ? after.id : null; };
    const send = async (extra, said) => {
      try {
        const fresh = await api(base(cid) + '/ask/answer', { body: { id: q.id, ...extra } });
        next();
        setStatus(said, 'ok');
        if (typeof announce === 'function') announce(said);
        paintAsk(cid, body, fresh);
        const box = $('#askText') || body.querySelector('.vsAskActs .btn');
        if (box) box.focus();
      } catch (err) { setStatus(firstLine(err.message), 'err'); }
    };
    const text = $('#askText');
    const count = $('#askCount');
    if (text && count) {
      const tick = () => { count.textContent = text.value.trim().length + ' characters.'; };
      text.oninput = tick; tick();
    }
    if (text) text.onkeydown = ev => {
      if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey || q.type === 'title')) { ev.preventDefault(); $('#askSave').click(); }
    };
    const save = $('#askSave');
    if (save) save.onclick = () => send({ text: text.value }, 'saved');
    const deco = $('#askDeco');
    if (deco) deco.onclick = () => send({ decorative: true }, 'marked as decoration');
    const skip = $('#askSkip');
    if (skip) skip.onclick = () => send({ skip: true }, 'skipped for now');
    const yes = $('#askYes'), no = $('#askNo');
    if (yes) yes.onclick = () => send({ heading: true }, 'it will become a heading');
    if (no) no.onclick = () => send({ heading: false }, 'left as bold');
    const polish = $('#askPolish');
    if (polish) polish.onclick = async () => {
      if (text.value.trim().length < 3) { setStatus('type what the instructor said first', 'err'); text.focus(); return; }
      const label = polish.textContent;
      polish.disabled = true; polish.textContent = 'Asking Claude…';
      try {
        const out = await api(base(cid) + '/ask/polish',
          { body: { said: text.value, context: q.context || '', what: q.type } });
        text.value = out.text || text.value;
        if (text.oninput) text.oninput();
        setStatus('Claude tidied it; read it before you save', 'ok');
        text.focus();
      } catch (err) { setStatus(firstLine(err.message), 'err'); }
      polish.disabled = false; polish.textContent = label;
    };
    if (text && !text.value) text.focus();
  }

  /* --------------------------------------------------------------- summary */
  const SINCE = [
    { id: 'session', label: 'This visit' }, { id: 'today', label: 'Today' },
    { id: 'week', label: 'The last 7 days' }, { id: 'all', label: 'Everything on record' },
  ];

  async function openSummary(cid, body) {
    let s;
    try { s = await api(base(cid) + '/summary?since=' + encodeURIComponent(S.visit.since || 'session')); }
    catch (err) { body.innerHTML = `<div class="callout bad">Could not build the summary: ${esc(firstLine(err.message))}</div>`; return; }
    if (S.visit.courseId !== String(cid) || !body.isConnected) return;
    const sc = s.score || {};
    const sess = s.session || {};
    const list = (items, empty) => items.length
      ? `<ul>${items.map(t => `<li>${esc(t)}</li>`).join('')}</ul>` : `<p class="muted">${esc(empty)}</p>`;
    body.innerHTML = `
      <div class="vsSumBar vsNoPrint">
        <label>Covers <select id="sumSince">${SINCE.map(o =>
          `<option value="${o.id}"${o.id === (S.visit.since || 'session') ? ' selected' : ''}>${esc(o.label)}</option>`).join('')}</select></label>
        <span class="spacer"></span>
        <button class="btn" type="button" id="sumCopy">Copy as text for an email</button>
        <button class="btn primary" type="button" id="sumPrint">Print or save as PDF</button>
      </div>
      <article class="vsPaper" aria-labelledby="sumH">
        <h2 id="sumH">Course accessibility visit</h2>
        <p class="vsPaperMeta"><b>${esc(s.course)}</b>${sess.instructor ? ' · ' + esc(sess.instructor) : ''}
          · ${esc(new Date().toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' }))}
          <span class="muted">· covers ${esc(s.covers)}</span></p>
        ${sc.now != null ? `<p class="vsPaperScore">Accessibility score: <b>${esc(sc.before_text)}</b> before,
            <b>${esc(sc.now_text)}</b> now. <span class="muted">CourseForge's own measure of the same
            problems Ally counts; expect it to move with the Ally score, not to match it.</span></p>` : ''}
        <h3>What was changed in Canvas</h3>
        ${s.changes.length ? `<ul>${s.changes.map(c => `<li>${esc(c.sentence || '')}
            <span class="muted">${esc(when(c.at))}</span></li>`).join('')}</ul>`
          : '<p class="muted">Nothing was changed in Canvas in this period.</p>'}
        <h3>Still with you, the instructor</h3>
        ${list(s.instructor_todo, 'Nothing. There is nothing waiting on you.')}
        <h3>Still with the designer</h3>
        ${list(s.designer_todo, 'Nothing outstanding.')}
        ${(s.extras || []).map(x => `<h3>${esc(x.title)}</h3>
          <ul>${x.lines.map(t => `<li>${esc(t)}</li>`).join('')}</ul>`).join('')}
      </article>`;
    $('#sumSince').onchange = ev => { S.visit.since = ev.target.value; openSummary(cid, body); };
    $('#sumPrint').onclick = () => window.print();
    $('#sumCopy').onclick = async () => {
      try {
        await navigator.clipboard.writeText(s.text || '');
        setStatus('copied; paste it into an email', 'ok');
      } catch (_) {
        const area = document.createElement('textarea');
        area.value = s.text || '';
        area.className = 'vsCopyBox';
        area.setAttribute('aria-label', 'The summary as text; select it and copy');
        area.rows = 12;
        body.appendChild(area);
        area.focus(); area.select();
        setStatus('select the text below and copy it', 'ok');
      }
    };
  }

  /* --------------------------------------------- across courses: prep ahead */
  /* Two sections of one course share a title; Canvas's full name carries the
     section number, so it is used whenever the short title would not tell
     two rows apart. */
  let prepTitles = {};
  const prepName = c => {
    const t = c.title || c.name || '';
    return (prepTitles[t] > 1 && c.name) ? c.name : t;
  };

  async function openPrep() {
    showView('reports');
    const host = $('#viewReports');
    crumbs([{ label: 'Courses', href: '#/' }, { label: 'Get courses ready' }]);
    $('#headerActions').innerHTML = '';
    host.innerHTML = '<p class="hint">Reading your courses…</p>';
    if (!S.courses || !S.courses.length || !S.termInfo) {
      try {
        const got = await api('/picker');
        S.courses = got.courses || [];
        S.termInfo = got.terms || S.termInfo;
      } catch (_) { S.courses = S.courses || []; }
    }
    const chosen = (S.term && S.term !== '__all') ? S.term : null;
    const term = chosen || (S.termInfo && S.termInfo.default) || null;
    const list = S.courses.filter(c => !c.excluded && (!term || c.term_label === term));
    prepTitles = {};
    list.forEach(c => { const t = c.title || c.name || ''; prepTitles[t] = (prepTitles[t] || 0) + 1; });
    let status = {};
    try {
      const got = await api('/visit/prep/status', { body: { course_ids: list.map(c => String(c.id)) } });
      (got.courses || []).forEach(r => { status[r.course_id] = r; });
    } catch (_) { status = {}; }
    S.visit.prepPicked = S.visit.prepPicked || new Set();
    const picked = S.visit.prepPicked;

    host.innerHTML = `<div class="sectionHead">
        <h2>Get courses ready for a visit</h2>
        <span class="hint">Do this before the instructor arrives, so the visit starts with answers instead of a progress bar.</span>
      </div>
      <p class="vsPrepWhat">For each course ticked, this reads the pages, downloads and checks the PowerPoint, Word
        and PDF files (converting old .ppt and .doc files), and checks the syllabus for the required statements.
        It reads Canvas and writes only to this computer. Leave the CourseForge Design window open while it runs;
        a large course can take several minutes.</p>
      <div class="rpPick">
        <div class="rpPickHead"><b>${esc(n1(list.length, 'course'))}</b>
          <span class="hint">${esc(term || 'all terms')}</span><span class="spacer"></span>
          <label class="tick"><input type="checkbox" id="prepPdfs" checked> Also repair copies of the PDFs here
            <span class="hint">(slower, and the report card is fuller for it)</span></label>
          <button class="btn primary" type="button" id="prepGo">Get them ready</button>
          <span class="hint" id="prepEta"></span></div>
        <table class="gwTable"><caption class="srOnly">Courses, and when each was last looked at</caption>
          <thead><tr><th scope="col" class="gwPick"><span class="srOnly">Pick</span></th><th scope="col">Course</th>
            <th scope="col">Last looked at</th><th scope="col"></th></tr></thead>
          <tbody>${list.map(c => {
            const r = status[String(c.id)] || {};
            return `<tr><td class="gwPick"><input type="checkbox" data-prep="${esc(c.id)}"
                ${picked.has(String(c.id)) ? 'checked' : ''} aria-label="Get ${esc(prepName(c))} ready"></td>
              <td><b>${esc(prepName(c))}</b></td>
              <td>${r.prepared_at ? esc(when(r.prepared_at)) + ((r.errors || []).length
                ? ' ' + pill(n1(r.errors.length, 'problem'), 'v-warn') : '')
                : '<span class="muted">not yet</span>'}</td>
              <td><a class="btn sm" href="#/c/${esc(c.id)}/visit">Report card</a></td></tr>`;
          }).join('') || '<tr><td colspan="4" class="muted">No courses in this term.</td></tr>'}</tbody></table>
      </div>`;

    const go = $('#prepGo');
    const paintGo = () => {
      go.disabled = !picked.size;
      go.textContent = picked.size ? 'Get ' + n1(picked.size, 'course') + ' ready' : 'Get them ready';
      go.title = picked.size ? '' : 'Tick at least one course';
      const eta = $('#prepEta');
      if (eta) eta.textContent = '';
      if (picked.size) estimateInto(eta, { course_ids: [...picked], fix_pdfs: $('#prepPdfs').checked });
    };
    host.querySelectorAll('[data-prep]').forEach(cb => {
      cb.onchange = () => { if (cb.checked) picked.add(cb.dataset.prep); else picked.delete(cb.dataset.prep); paintGo(); };
    });
    paintGo();
    // Repairing PDFs is the slow part, so the time hint follows this tick too.
    $('#prepPdfs').onchange = paintGo;
    go.onclick = () => {
      const ids = [...picked];
      runJob('Getting ' + n1(ids.length, 'course') + ' ready',
        () => api('/visit/prep', { body: { course_ids: ids, fix_pdfs: $('#prepPdfs').checked } }),
        res => {
          const bad = ((res && res.failures) || []).length;
          setStatus(bad ? 'done, with ' + n1(bad, 'problem') : n1(ids.length, 'course') + ' ready', bad ? 'err' : 'ok');
          picked.clear();
          if (location.hash.indexOf('#/prep') === 0) openPrep();
        });
    };
  }

  registerArea({ id: 'visit', label: 'Visit', zone: 'visit', open: openVisit, badge: () => null });
  window.openVisit = openVisit;
  window.openPrep = openPrep;
})();
