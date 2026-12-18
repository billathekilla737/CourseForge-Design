/* visit.js: the hour an instructor spends with a designer on one course.

   Three tabs in a course, and one page across courses:
     Report card   where the course stands, on one page, to open the visit with
     Questions     everything only the instructor can answer, one at a time
     Summary       what was done and what is still to do, to hand over
     #/prep        look at tomorrow's courses today, so nobody watches a bar

   A visit has an order, and every Visit screen shows it (the path, below the
   tabs): get ready, ask the instructor, fix it, sign off, wrap up, with the
   one thing to do next. Starting and ending the visit live there too, so no
   screen is a dead end. While a visit is in progress the course's other
   areas carry a strip with the way back, because the fixing happens in them.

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
    // The path sits above whichever tab is open and is read on its own, so a
    // slow tab does not hold it up and it does not hold the tab up.
    const guide = document.createElement('div');
    guide.className = 'vsGuide vsNoPrint';
    guide.innerHTML = '<p class="hint">Reading where the visit stands…</p>';
    $('#areaBody').replaceChildren(guide, body);
    guideBox = guide;
    guideAt = tab === 'card' ? (rest[1] === 'fix' ? 'fix' : 'ready')
      : ({ ask: 'ask', signoff: 'signoff', summary: 'wrap' })[tab] || null;
    paintGuide(cid, guide, guideAt);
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
    return openCard(cid, body, rest);
  }

  /* ---------------------------------------------------------------- the path */
  let guideBox = null;
  let guideAt = null;
  const hereHash = () => location.hash.replace(/\/+$/, '');
  const goTo = hash => { if (hereHash() === hash) route(); else location.hash = hash; };

  function loadGuide(cid) {
    const p = api(base(cid) + '/guide');
    S.visit.guideP = p.catch(() => null);        // a tab that needs it waits on this
    return p;
  }

  let guideSeq = 0;
  /* Something half typed in the tab below the path (an answer, a name, a
     note). A repaint of the tab would throw it away. */
  const typedInTab = () => Array.from(document.querySelectorAll('.vsTabBody textarea, .vsTabBody input[type=text]'))
    .some(el => el.value.trim() && !el.readOnly && !el.disabled);
  /* The visit moved on (started, got ready). Read the path again; repaint the
     tab too unless that would lose what is being typed in it. */
  const moveOn = cid => {
    if (!guideBox || !guideBox.isConnected || S.visit.courseId !== String(cid)) return;   // they have left the visit
    if (typedInTab()) EXT.refreshGuide(); else route();
  };

  async function paintGuide(cid, box, at) {
    const seq = ++guideSeq;
    let g;
    try { g = await loadGuide(cid); }
    catch (err) {
      // Keep the box: a later refresh can fill it, and an empty space says nothing.
      if (box.isConnected && seq === guideSeq) {
        box.innerHTML = `<p class="hint">Where the visit stands could not be read (${esc(firstLine(err.message))}).
          The tabs above still work.</p>`;
      }
      return null;
    }
    // An older reading that arrives late must not paint over a newer one.
    if (seq !== guideSeq || S.visit.courseId !== String(cid) || !box.isConnected) return g;
    S.visit.guide = g;
    const v = g.visit || {};
    const nx = g.next || {};
    // The button always leads forward from where the designer is. Before the
    // next step (or on a side tab): to it. On it, or past it because they
    // moved on by themselves: to the step after this screen's, so the path is
    // never a loop back and "fix it", which has no finish line, can be left.
    const order = (g.steps || []).map(st => st.id);
    const iAt = order.indexOf(at), iNx = order.indexOf(nx.step);
    const ahead = !nx.action && iAt >= 0 && iAt >= iNx;
    const cur = ahead ? g.steps[iAt] : null;
    const then = ahead ? g.steps[iAt + 1] : null;
    // On the summary with the visit still on, the thing to do is end it.
    const closing = v.live && at === 'wrap';
    const said = closing ? 'This is the summary so far. End the visit when you are done with the instructor; '
      + 'the summary then covers this visit, ready to print or copy.'
      : !ahead || iAt === iNx ? (nx.text || '') : cur.label + ': ' + cur.note + '.';
    // Canvas already knows who teaches the course; the name is only typed to change it.
    const teachers = (S.course && String(S.course.id) === String(cid) && S.course.teachers) || [];
    const known = teachers.length === 1 ? String(teachers[0]) : '';
    // A visit is for one of two things, and follows that path only. In the demo
    // the room lost track when fixing accessibility and building a course were mixed.
    const WHAT = { fix: 'making this course accessible', build: 'building this course' };
    const other = v.purpose === 'build' ? 'fix' : 'build';
    const top = v.live
      ? `<span><b>Visit in progress</b>${v.instructor ? ' with ' + esc(v.instructor) : ''},
           started ${esc(when(v.started_at))}${v.purpose ? ', for ' + WHAT[v.purpose] : ''}.</span>
         <button class="btn sm" type="button" id="vgSwitch" data-purpose="${other}"
           title="The instructor needs the other one instead. The visit carries on; only the steps below change.">Switch to ${other === 'build' ? 'building it' : 'making it accessible'}</button>
         <span class="spacer"></span>
         <button class="btn${nx.action === 'end' || closing ? ' primary' : ''}" type="button" id="vgEnd">${closing ? 'End the visit' : 'End the visit and open the summary'}</button>`
      : `${v.ended_at ? `<span>The last visit ended ${esc(when(v.ended_at))}.</span>` : ''}
         <label class="vsWho">Instructor <input id="vgWho" type="text" autocomplete="off"
            placeholder="their name, for the summary (optional)" value="${esc(known)}"></label>
         <span class="vsStartGroup" role="group" aria-labelledby="vgWhatLbl">
           <b id="vgWhatLbl">${v.ended_at ? 'Start a new visit. ' : ''}What does the instructor need today?</b>
           <button class="btn primary" type="button" data-start="fix">Make this course accessible</button>
           <button class="btn primary" type="button" data-start="build">Build this course</button>
         </span>
         <span class="hint">Either one starts the visit and marks where the summary begins. It changes nothing in Canvas.</span>`;
    const steps = `<ol class="steps vsPath" aria-label="The order of a visit">${(g.steps || []).map((st, i) =>
      `<li><a class="step${st.state === 'done' ? ' done' : ''}" href="${esc(st.href)}"${st.id === at ? ' aria-current="step"' : ''}>
          <span class="stepNum" aria-hidden="true">${st.state === 'done' ? '✓' : i + 1}</span>
          <span>${esc(st.label)}${st.state === 'done' ? '<span class="srOnly"> (done)</span>' : ''}<span class="vsStepNote">: ${esc(st.note)}</span></span>
        </a></li>`).join('')}</ol>`;
    const btn = nx.action === 'start' || nx.action === 'end' ? ''      // that button is in the row above
      : nx.action === 'prep'
        ? `<button class="btn primary" type="button" id="vgNext">${esc(nx.label)}</button><span class="hint" id="vgEta"></span>`
        : ahead ? (then ? `<a class="btn" href="${esc(then.href)}">Then: ${esc(then.label)}</a>`
          // The last thing a visit leaves behind is the designer's own note of where the course stands.
          : (v.ended_at && !v.live ? `<a class="btn" href="#/c/${esc(cid)}/visit/card/status">Set where the course stands</a>` : ''))
          : `<a class="btn primary" href="${esc(nx.href)}">${esc(nx.label)}</a>`;
    box.innerHTML = `<div class="vsSession">${top}</div>${steps}
      <p class="vsNext"><b>${ahead ? 'Now:' : 'Next:'}</b> <span>${esc(said)}</span> ${btn}</p>`;

    const who = box.querySelector('#vgWho');
    const starts = Array.from(box.querySelectorAll('[data-start]'));
    starts.forEach(start => { start.onclick = async () => {
      starts.forEach(b => { b.disabled = true; });
      try {
        await api(base(cid) + '/session', { body: { action: 'start', instructor: who ? who.value : '',
          purpose: start.dataset.start } });
        setStatus('visit started', 'ok');
        announce('Visit started, for ' + WHAT[start.dataset.start] + '.');
        // Straight to the first thing to do with the instructor, not back to where we were.
        const fresh = await loadGuide(cid).catch(() => null);
        const to = fresh && fresh.next && !fresh.next.action ? fresh.next.href : '';
        // ...unless something is half typed on this tab: then stay, and let the path point the way.
        if (to && to !== hereHash() && !typedInTab()) location.hash = to; else moveOn(cid);
      } catch (err) { starts.forEach(b => { b.disabled = false; }); setStatus(firstLine(err.message), 'err'); }
    }; });
    // Enter in the name box moves to the question; it does not pick an answer for the designer.
    if (who && starts.length) who.onkeydown = ev => { if (ev.key === 'Enter') { ev.preventDefault(); starts[0].focus(); } };
    const sw = box.querySelector('#vgSwitch');
    if (sw) sw.onclick = async () => {
      sw.disabled = true;
      try {
        await api(base(cid) + '/session', { body: { action: 'purpose', purpose: sw.dataset.purpose } });
        setStatus('this visit is now for ' + WHAT[sw.dataset.purpose], 'ok');
        announce('This visit is now for ' + WHAT[sw.dataset.purpose] + '. The steps have changed.');
        EXT.refreshGuide();
      } catch (err) { sw.disabled = false; setStatus(firstLine(err.message), 'err'); }
    };
    const end = box.querySelector('#vgEnd');
    if (end) end.onclick = async () => {
      end.disabled = true;
      try {
        await api(base(cid) + '/session', { body: { action: 'end' } });
        S.visit.since = 'session';
        goTo('#/c/' + cid + '/visit/summary');
      } catch (err) { end.disabled = false; setStatus(firstLine(err.message), 'err'); }
    };
    const prep = box.querySelector('#vgNext');
    if (prep) {
      prep.onclick = () => prepNow(cid, () => moveOn(cid));
      estimateInto(box.querySelector('#vgEta'), { course_ids: [String(cid)], fix_pdfs: true });
    }
    return g;
  }
  /* A tab that changed where the visit stands (a question answered, an
     approval recorded) asks for the path to be read again. */
  EXT.refreshGuide = () => (guideBox && guideBox.isConnected
    ? paintGuide(S.visit.courseId, guideBox, guideAt) : Promise.resolve(null));

  /* ------------------------------------------------------------ report card */
  const SEV = { 3: 'v-fail', 2: 'v-warn', 1: 'v-unknown' };
  /* Questions the deans asked that every instructor will ask again. Plain
     words, and only what is true of each tool in general. */
  const SCORE_HELP = `<details class="vsHelp"><summary>This score, Ally, UDOIT and PDF/UA in plain words</summary>
      <p><b>This score and Ally.</b> CourseForge works its score out itself, from the same kinds of problem Ally
        counts: pictures with no description, files with no headings or tags, scanned PDFs, colours that are hard
        to read. It should move the way the Ally score moves. It will not match it to the point, because Ally
        weighs things its own way and may not have checked the course again yet.</p>
      <p><b>Ally and UDOIT.</b> They look at different things. Ally scores each file and page and shows the
        instructor a gauge. UDOIT checks the text written in Canvas itself (pages, assignments, discussions) and
        lists what to fix. A course can do well in one and still have work to do in the other.</p>
      <p><b>PDF/UA and WCAG.</b> WCAG is the general accessibility standard, for everything a student reads on a
        screen. PDF/UA is the standard for how a PDF is built inside (its tags, reading order and descriptions) so
        a screen reader can read it. "Passes PDF/UA" means a checking program found the PDF built correctly. It
        cannot tell whether a description is accurate or a colour is readable, which is why some checks still
        need a person.</p>
    </details>`;

  function prepNow(cid, after) {
    runJob('Getting the course ready', () => api('/visit/prep', { body: { course_ids: [String(cid)] } }),
      res => {
        const c = ((res && res.courses) || [])[0] || {};
        setStatus(c.errors && c.errors.length ? 'ready, with ' + n1(c.errors.length, 'problem')
          : 'the course is ready', c.errors && c.errors.length ? 'err' : 'ok');
        after();
      });
  }

  async function openCard(cid, body, rest) {
    let c;
    try { c = await api(base(cid) + '/card'); }
    catch (err) { body.innerHTML = `<div class="callout bad">Could not read the course: ${esc(firstLine(err.message))}</div>`; return; }
    if (S.visit.courseId !== String(cid) || !body.isConnected) return;
    const sc = c.score || {};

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
      ${(c.prep_errors || []).length ? `<div class="callout warn">Last time this course was prepared,
          ${esc(n1(c.prep_errors.length, 'step'))} did not finish: ${esc(c.prep_errors.join('; '))}</div>` : ''}
      <section class="vsCard" aria-labelledby="vsCardH">
        <h2 id="vsCardH">${esc(c.course)}</h2>
        ${scoreHtml}
        ${SCORE_HELP}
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

    const again = () => { openCard(cid, body, rest); EXT.refreshGuide(); };
    $('#vsAgain').onclick = () => prepNow(cid, again);
    // "Fix it" on the path lands on the list of what to fix, not the top of the page.
    if (rest && rest[1] === 'fix') {
      const target = body.querySelector('.vsFirst') || body.querySelector('.vsGrid');
      if (target) setTimeout(() => { if (target.isConnected) target.scrollIntoView({ block: 'start' }); }, 80);
    }
    // "Set where the course stands" lands on Status and follow-ups, which a
    // feature paints a moment after the card.
    if (rest && rest[1] === 'status') {
      let tries = 0;
      const seek = () => {
        if (!body.isConnected) return;
        const h = body.querySelector('#vbCardH');
        if (h) h.scrollIntoView({ block: 'start' });
        else if (++tries < 20) setTimeout(seek, 150);
      };
      setTimeout(seek, 120);
    }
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
    if (!st.items.length) {
      // Nothing to ask is one of two different things, and neither sends the
      // designer back where they came from: either the course has not been
      // looked at (do that, here), or there is nothing to ask (go on).
      const g = await (S.visit.guideP || Promise.resolve(null));
      if (S.visit.courseId !== String(cid) || !body.isConnected) return;
      body.innerHTML = '';
      if (!g) {
        body.appendChild(emptyState('There is nothing to ask the instructor right now. Questions come from the '
          + 'course\'s PowerPoint, Word and PDF files once they have been looked at.'));
        return;
      }
      body.appendChild(g.needs_prep
        ? emptyState('There is nothing to ask yet, because this course has not been looked at. Questions come '
          + 'from its PowerPoint, Word and PDF files: pictures with no description, slides with no title, '
          + 'bold lines that may be headings. Get this course ready, above, looks at it: it takes a few '
          + 'minutes and writes nothing to Canvas.')
        : emptyState('There is nothing to ask the instructor about this course. Its files were looked at, and '
          + 'no picture without a description, slide without a title or doubtful heading was found.',
          'Next: see what to fix', () => { location.hash = '#/c/' + cid + '/visit/card/fix'; }));
      return;
    }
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

    const pending = st.pdf_pending
      ? `<div class="callout vsNoPrint">Answers about PDF pictures are saved. One more step writes them
          into the fixed PDFs and checks the files again.
          <button class="btn primary" type="button" id="askFinish">Write them into the PDFs</button></div>` : '';

    let pane;
    if (!q) {
      pane = `<div class="empty"><p>${filter.id === 'open'
        ? '<b>Every question is answered or skipped.</b> Answers for Word and PowerPoint files are '
          + 'applied when each file is uploaded from the Accessibility tabs.'
        : 'Nothing here.'}</p>
        ${filter.id === 'open' ? `<p><a class="btn primary" href="#/c/${esc(cid)}/visit/card/fix">Next: see what to fix</a></p>` : ''}</div>`;
    } else {
      const head = `<p class="vsAskHead">Question ${at + 1} of ${list.length}
        <span class="muted">· ${esc(q.source)} · ${esc(q.file)}${q.where ? ' · ' + esc(q.where) : ''}</span></p>`;
      const nearby = q.context ? `<p class="vsNear"><span class="muted">Text near it:</span> ${esc(q.context)}</p>` : '';
      if (q.type === 'image') {
        pane = `${head}
          <h2 class="vsAskQ">${q.draft ? 'Is this description of the picture right?' : 'What does this picture show, and why is it here?'}</h2>
          ${q.draft ? `<p class="callout vsDraft"><b>Claude drafted the words below; nobody has checked them yet.</b>
            Read them with the instructor. Correct them, or save them as they are if they are right. Until
            someone does, they are not in the file.</p>` : ''}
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
        const box = $('#askText') || body.querySelector('.vsAskActs .btn') || body.querySelector('.empty .btn');
        if (box) box.focus();
        EXT.refreshGuide();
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

  /* Get courses ready for a visit.

     The designer running this is not the one who teaches: the courses to get
     ready belong to the instructors who are coming in, and are rarely on the
     designer's own list. So the page starts with a search (a name, a course
     code, an instructor, or the course's Canvas link) and a list the designer
     builds from it. Courses found before stay on the list; the designer's own
     courses are kept out of the way under a fold. */
  async function openPrep() {
    showView('reports');
    const host = $('#viewReports');
    crumbs([{ label: 'Courses', href: '#/' }, { label: 'Get courses ready' }]);
    $('#headerActions').innerHTML = '';
    host.innerHTML = '<p class="hint">Reading the list…</p>';
    if (!S.courses || !S.courses.length || !S.termInfo) {
      try {
        const got = await api('/picker');
        S.courses = got.courses || [];
        S.termInfo = got.terms || S.termInfo;
      } catch (_) { S.courses = S.courses || []; }
    }
    S.visit.prepPicked = S.visit.prepPicked || new Set();
    S.visit.prepAdded = S.visit.prepAdded || [];           // added this session, newest first
    const picked = S.visit.prepPicked;

    const all = S.courses.filter(c => !c.excluded);
    const order = S.visit.prepAdded;
    // The instructors' courses: found by search, now or on an earlier day.
    const theirs = all.filter(c => c.found || order.includes(String(c.id)))
      .sort((x, y) => {
        const ix = order.indexOf(String(x.id)), iy = order.indexOf(String(y.id));
        return (ix < 0 ? 999 : ix) - (iy < 0 ? 999 : iy);
      });
    const chosen = (S.term && S.term !== '__all') ? S.term : null;
    const term = chosen || (S.termInfo && S.termInfo.default) || null;
    const mine = all.filter(c => !theirs.includes(c) && (!term || c.term_label === term));
    prepTitles = {};
    theirs.concat(mine).forEach(c => { const t = c.title || c.name || ''; prepTitles[t] = (prepTitles[t] || 0) + 1; });
    let status = {};
    try {
      const got = await api('/visit/prep/status', { body: { course_ids: theirs.concat(mine).map(c => String(c.id)) } });
      (got.courses || []).forEach(r => { status[r.course_id] = r; });
    } catch (_) { status = {}; }
    if (location.hash.indexOf('#/prep') !== 0) return;

    const rows = list => list.map(c => {
      const r = status[String(c.id)] || {};
      const who = (c.teachers || []).join(', ');
      return `<tr><td class="gwPick"><input type="checkbox" data-prep="${esc(c.id)}"
          ${picked.has(String(c.id)) ? 'checked' : ''} aria-label="Get ${esc(prepName(c))} ready"></td>
        <td><b>${esc(prepName(c))}</b>
          ${((S.access || {})[String(c.id)] || {}).can_edit === false
            ? pill('view only', 'v-warn') + '<span class="srOnly"> Your account can look at this course but not change it.</span>' : ''}
          <span class="vsPrepWho">${esc([c.code, who, c.term_label].filter(Boolean).join(' · '))}</span></td>
        <td>${r.prepared_at ? esc(when(r.prepared_at)) + ((r.errors || []).length
          ? ' ' + pill(n1(r.errors.length, 'problem'), 'v-warn') : '')
          : '<span class="muted">not yet</span>'}</td>
        <td><a class="btn sm" href="#/c/${esc(c.id)}/visit">Report card</a></td></tr>`;
    }).join('');
    const table = (list, caption) => `<table class="gwTable"><caption class="srOnly">${esc(caption)}</caption>
      <thead><tr><th scope="col" class="gwPick"><span class="srOnly">Pick</span></th><th scope="col">Course</th>
        <th scope="col">Last looked at</th><th scope="col"></th></tr></thead>
      <tbody>${rows(list)}</tbody></table>`;

    host.innerHTML = `<div class="sectionHead">
        <h2>Get courses ready for a visit</h2>
        <span class="hint">Do this before the instructor arrives, so the visit starts with answers instead of a progress bar.</span>
      </div>
      <p class="vsPrepWhat">For each course ticked, this reads the pages, downloads and checks the PowerPoint, Word
        and PDF files (converting old .ppt and .doc files), and checks the syllabus for the required statements.
        It reads Canvas and writes only to this computer. Leave the CourseForge Design window open while it runs;
        a large course can take several minutes.</p>

      <form class="homeSearch vsPrepSearch" id="prepSearchForm" role="search" aria-label="Find the instructor's courses">
        <label for="prepSearchQ" class="homeSearchLabel">Find the instructor's courses</label>
        <div class="homeSearchRow">
          <input type="search" id="prepSearchQ" autocomplete="off" spellcheck="false"
            placeholder="Instructor's name, course name, code like ENG 1113, or paste the course's Canvas link"
            value="${esc(S.visit.prepQ || '')}">
          ${typeof termSelectHtml === 'function' ? termSelectHtml('prepSearchTerm', S.visit.prepTerm) : ''}
          <button class="btn primary" type="submit" id="prepSearchGo">Search</button>
        </div>
      </form>
      <div id="prepSearchOut" aria-live="polite"></div>

      <div class="rpPick">
        <div class="rpPickHead"><b>${theirs.length ? esc(n1(theirs.length, 'course')) + ' on the list' : 'The list is empty'}</b>
          <span class="spacer"></span>
          <label class="tick"><input type="checkbox" id="prepPdfs" checked> Also repair copies of the PDFs here
            <span class="hint">(slower, and the report card is fuller for it)</span></label>
          <button class="btn primary" type="button" id="prepGo">Get them ready</button>
          <span class="hint" id="prepEta"></span></div>
        ${theirs.length ? table(theirs, 'The courses to get ready, and when each was last looked at')
          : `<p class="vsPrepEmpty">Search above for the instructor who is coming in, by name or by course, and add
              their courses here. A course you add stays on this list and on the home page.</p>`}
        ${mine.length ? `<details class="vsPrepMine"${theirs.length ? '' : ' open'}>
            <summary>Your own courses in ${esc(term || 'every term')} (${mine.length})</summary>
            ${table(mine, 'Your own courses, and when each was last looked at')}</details>` : ''}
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

    // ---- the search
    const onList = id => theirs.some(c => String(c.id) === String(id));
    // Canvas is asked, as each course is added, whether this account may change
    // it: found out here, not at Apply after the work is done.
    const noteAccess = (row, got) => {
      const a = got && got.access;
      if (!a) return false;
      S.access = S.access || {};
      S.access[String(row.id)] = a;
      return a.can_edit === false;
    };
    const add = async row => {
      let got;
      try { got = await api('/course-search/open', { body: row }); }
      catch (err) { setStatus('could not keep it on the list: ' + firstLine(err.message), 'err'); return; }
      S.courses = (S.courses || []).filter(c => String(c.id) !== String(row.id)).concat([{ ...row, found: true }]);
      S.visit.prepAdded = [String(row.id)].concat(S.visit.prepAdded.filter(x => x !== String(row.id)));
      picked.add(String(row.id));                         // added in order to be got ready
      const name = row.title || row.name || 'the course';
      if (noteAccess(row, got)) {
        setStatus('added: ' + name + '. Your account can look at it but not change it', 'err');
        announce(name + ' was added to the list and ticked. ' + got.access.sentence);
      } else {
        setStatus('added: ' + name, 'ok');
        announce(name + ' was added to the list and ticked');
      }
      if (location.hash.indexOf('#/prep') === 0) openPrep();
    };
    const paintResults = result => {
      const out = $('#prepSearchOut');
      if (!out) return;
      const found = result.courses || [];
      const notes = (result.notes || []).map(n => `<p class="hint">${esc(n)}</p>`).join('');
      if (!found.length) {
        out.innerHTML = `<p class="hint">Nothing matched “${esc(result.q || '')}”. Try the instructor's last name,
          the course code, or paste the course's link from Canvas.</p>` + notes;
        return;
      }
      out.innerHTML = `<div class="pickList homeResults vsPrepResults">${found.map((c, i) => {
        const bits = [c.term_label || c.term, (c.teachers || []).join(', ')].filter(Boolean);
        const have = onList(c.id);
        return `<div class="pickRow vsPrepRow" title="${esc(c.name || '')}">
          <span class="pickCode">${esc(c.code || '')}</span>
          <span><span class="nm">${esc(c.name || c.title || ('Course ' + c.id))}</span>
            <span class="sub">${esc(bits.join(' · '))}</span></span>
          <span class="rt">${have ? pill('on the list', 'v-pass')
            : `<button type="button" class="btn sm" data-add="${i}"
                aria-label="Add ${esc(c.name || c.title || 'this course')} to the list">Add to the list</button>`}</span>
        </div>`;
      }).join('')}</div>
      ${found.filter(c => !onList(c.id)).length > 1
        ? `<div class="bdActs"><button type="button" class="btn sm" id="prepAddAll">Add all ${found.filter(c => !onList(c.id)).length} to the list</button>
            <span class="hint">For an instructor with several courses.</span></div>` : ''}` + notes;
      out.querySelectorAll('[data-add]').forEach(btn => { btn.onclick = () => add(found[+btn.dataset.add]); });
      const allBtn = $('#prepAddAll');
      if (allBtn) allBtn.onclick = async () => {
        allBtn.disabled = true;
        let viewOnly = 0;
        for (const row of found.filter(c => !onList(c.id))) {
          let got;
          try { got = await api('/course-search/open', { body: row }); } catch (_) { continue; }
          S.courses = (S.courses || []).filter(c => String(c.id) !== String(row.id)).concat([{ ...row, found: true }]);
          S.visit.prepAdded = [String(row.id)].concat(S.visit.prepAdded.filter(x => x !== String(row.id)));
          picked.add(String(row.id));
          if (noteAccess(row, got)) viewOnly += 1;
        }
        if (viewOnly) {
          setStatus('added and ticked. Your account can look at ' + n1(viewOnly, 'of them', 'of them')
            + ' but not change ' + (viewOnly === 1 ? 'it' : 'them'), 'err');
        } else setStatus('added to the list and ticked', 'ok');
        if (location.hash.indexOf('#/prep') === 0) openPrep();
      };
    };
    const search = async q => {
      q = String(q || '').trim();
      S.visit.prepQ = q;
      const out = $('#prepSearchOut');
      if (!q) { S.visit.prepResult = null; if (out) out.innerHTML = ''; return; }
      const btn = $('#prepSearchGo');
      if (btn) btn.disabled = true;
      if (out) out.innerHTML = '<p class="hint">Searching Canvas…</p>';
      const seq = (S.visit.prepSeq = (S.visit.prepSeq || 0) + 1);
      try {
        const result = await api('/course-search?q=' + encodeURIComponent(q)
          + '&term=' + encodeURIComponent(S.visit.prepTerm || 'current'));
        if (seq !== S.visit.prepSeq) return;
        S.visit.prepResult = result;
        // A pasted Canvas link names exactly one course: it goes straight on the list.
        if (result.direct && (result.courses || []).length === 1 && !onList(result.courses[0].id)) {
          add(result.courses[0]);
          return;
        }
        paintResults(result);
      } catch (err) {
        if (seq !== S.visit.prepSeq) return;
        if (out) out.innerHTML = `<p class="callout bad">${esc(firstLine(err.message))}</p>`;
      } finally {
        const again = $('#prepSearchGo');
        if (again && seq === S.visit.prepSeq) again.disabled = false;   // a newer search is still running otherwise
      }
    };
    $('#prepSearchForm').onsubmit = ev => { ev.preventDefault(); search($('#prepSearchQ').value); };
    const termBox = $('#prepSearchTerm');
    if (termBox) {
      termBox.onchange = () => {
        S.visit.prepTerm = termBox.value;
        if ($('#prepSearchQ').value.trim()) search($('#prepSearchQ').value);   // the same search, other terms
      };
      if (typeof loadSearchTerms === 'function') loadSearchTerms(termBox, S.visit.prepTerm);
    }
    if (S.visit.prepResult) paintResults(S.visit.prepResult);
    if (!theirs.length && !S.visit.prepResult) $('#prepSearchQ').focus();
  }

  /* While a visit is in progress, the course's other areas say so and offer
     the way back. The fixing happens in Accessibility and Build; going there
     should not lose the thread of the visit. One small read of this computer. */
  let stripSeq = 0;
  let stripFor = null;         // { cid } while a strip for a visit that builds the course is up
  let stripTimer = null;
  const stripStop = () => { if (stripTimer) { clearInterval(stripTimer); stripTimer = null; } stripFor = null; };

  async function paintStrip(cid, view, areaId) {
    const seq = ++stripSeq;
    const want = cid && (view === 'hub' || view === 'area') && areaId !== 'visit';
    let s = null;
    if (want) { try { s = await api(base(cid) + '/session'); } catch (err) { s = null; } }
    if (seq !== stripSeq) return;
    const cur = document.getElementById('visitStrip');
    if (!s || !s.live) { if (cur) cur.remove(); stripStop(); return; }
    // A visit that is for building the course is spent in Build, not in Visit,
    // so the next step is said here as well. The light answer builds no report
    // card: it is asked again as the work moves on.
    let nextHtml = 'When you are done here, the visit shows what comes next.';
    if (s.purpose === 'build') {
      let g = null;
      try { g = await api(base(cid) + '/guide?light=1'); } catch (err) { g = null; }
      if (seq !== stripSeq) return;
      const nx = g && g.next;
      if (nx && nx.text) {
        const onIt = nx.href && location.hash.replace(/\/+$/, '') === nx.href;
        nextHtml = '<b>Next:</b> ' + esc(nx.text)
          + (nx.href && !nx.action && !onIt ? ` <a class="btn sm" href="${esc(nx.href)}">${esc(nx.label)}</a>` : '');
      }
    }
    const html = `<span><b>Visit in progress</b>${s.instructor ? ' with ' + esc(s.instructor) : ''}${
        s.purpose === 'build' ? ', for building this course' : ''}. ${nextHtml}</span>
      <a class="btn sm" href="#/c/${esc(cid)}/visit">Back to the visit</a>`;
    const el = document.getElementById('visitStrip') || document.createElement('div');   // not <aside>: the shell styles that as a side panel
    const fresh = !el.isConnected;
    el.id = 'visitStrip';
    el.className = 'vsStrip';
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', 'Visit in progress');
    // Left alone when nothing changed, so a link in it being tabbed to or read is not replaced under the reader.
    if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
    const bar = $('#areaBar');
    if (fresh && bar && bar.parentNode) bar.parentNode.insertBefore(el, bar.nextSibling);
    // The steps of a build visit are finished inside Build with no change of
    // screen (the term is laid out, the pieces are written, they go to Canvas),
    // so the strip looks again every few seconds while it is up.
    if (s.purpose === 'build') {
      stripFor = { cid: String(cid), view, areaId };
      if (!stripTimer) {
        stripTimer = setInterval(() => {
          if (!stripFor || document.hidden || !document.getElementById('visitStrip')) return;
          const r = S.route || {};
          if (String(r.courseId) !== stripFor.cid) { stripStop(); return; }
          paintStrip(stripFor.cid, S.view, r.areaId);
        }, 8000);
      }
    } else stripStop();
  }
  document.addEventListener('studio:view', ev => {
    const d = ev.detail || {};
    const r = d.route || {};
    paintStrip(r.courseId, d.view, r.areaId);
  });

  registerArea({ id: 'visit', label: 'Visit', zone: 'visit', open: openVisit, badge: () => null });
  window.openVisit = openVisit;
  window.openPrep = openPrep;
})();
