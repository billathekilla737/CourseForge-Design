/* CourseForge Design - the course hub. One screen per course: a navy band with
   the name and a few figures, a card per area saying where it stands (from
   local state only, so it paints at once), the install cards for anything
   missing, and the last eight things CourseForge wrote to Canvas here. Also the
   home page's "Across courses" rail. */
(function () {
  'use strict';

  S.hub = S.hub || {};

  /* The cards, in the order the area bar shows them. `blurb` is the empty
     state: what the first action does, and that nothing is pushed. */
  const CARDS = [
    // First, and across the whole row: the hour with the instructor is what a
    // course is opened for, and the card says what to do next in it.
    { id: 'visit', label: 'Visit', zone: 'visit', href: cid => `#/c/${cid}/visit`,
      blurb: 'The hour with the instructor, in order: get the course ready, ask what only they can answer, fix it, get their sign-off, hand them the summary.' },
    { id: 'a11y', label: 'Accessibility', zone: 'a11y', href: cid => `#/c/${cid}/a11y`,
      blurb: 'Fix pages, PowerPoints, Word files and PDFs to ADA and Ally standards. Every change is verified against the original and sent to Canvas only when you confirm.' },
    { id: 'build', label: 'Build', zone: 'build', href: cid => `#/c/${cid}/build`,
      blurb: 'Draft a page, assignment, quiz or study guide with Claude, then place it in a module. Drafts stay here until you place them.' },
    { id: 'tools', label: 'Tools', zone: 'tools', href: cid => `#/c/${cid}/tools`,
      blurb: 'Shift due dates, export or clone the course, tidy the course menu, back up a quiz. Each one checks first and asks before anything is sent to Canvas.' },
    { id: 'assistant', label: 'Assistant', zone: 'ai', href: cid => `#/c/${cid}/assistant`,
      blurb: 'Ask for work in plain words. Every Canvas write stops for your Allow, with the exact command shown.' },
    { id: 'record', label: 'Record', zone: 'record', href: cid => `#/c/${cid}/record`,
      blurb: 'Every change CourseForge makes in this course, written down as it happens with the designer who made it. Kept in your own Canvas files, so it outlives this PC.' },
  ];

  const stillHere = cid => S.view === 'hub' && S.route && String(S.route.courseId) === String(cid);

  /* ------------------------------------------------------------- access */
  /* Whether Canvas will take changes to this course from this account, asked
     when the course is opened and shown on every screen of it. A designer can
     often open a course on another campus and not change it; that used to be
     found out at Apply, after the work was done. One small read of the course
     itself, remembered for the session; "Check again" asks afresh. */
  S.access = S.access || {};
  let accessSeq = 0;
  function paintAccess(cid, a) {
    const cur = document.getElementById('accessStrip');
    if (!a || a.can_edit !== false) { if (cur) cur.remove(); return; }
    const el = cur || document.createElement('div');
    el.id = 'accessStrip';
    el.dataset.cid = String(cid);
    el.className = 'banner warn accessStrip';
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', 'This course cannot be changed from this account');
    el.innerHTML = `<span><b>View only.</b> ${esc(a.sentence || '')}
        ${a.detail ? `<span class="bannerHint">${esc(a.detail)}</span>` : ''}</span>
      <button class="btn sm" type="button" id="accessAgain">Check again</button>`;
    const bar = $('#areaBar');
    if (!cur && bar && bar.parentNode) bar.parentNode.insertBefore(el, bar.nextSibling);
    el.querySelector('#accessAgain').onclick = async () => {
      setStatus('asking Canvas again…');
      try {
        const fresh = await api('/courses/' + encodeURIComponent(cid) + '/access?fresh=1');
        if (fresh.can_edit != null) {             // not known leaves what was known in place
          S.access[String(cid)] = fresh;
          if (S.route && String(S.route.courseId) === String(cid)) paintAccess(cid, fresh);
        }
        // Three answers, not two: "could not find out" is not "yes".
        if (fresh.can_edit === true) {
          setStatus('Canvas says your account can change this course', 'ok');
          announce('Canvas says your account can change this course now.');
        } else if (fresh.can_edit === false) {
          setStatus('still view only', 'err');
          announce('Still view only. ' + (fresh.sentence || ''));
        } else {
          setStatus('Canvas could not be asked just now; the warning stays until it can', 'err');
          announce('Canvas could not be asked just now. The warning stays until it can.');
        }
      } catch (err) { setStatus(firstLine(err.message), 'err'); }
    };
    if (!cur) announce('View only. ' + (a.sentence || ''));      // said once, when it first appears
  }
  document.addEventListener('studio:view', async ev => {
    const d = ev.detail || {};
    const r = d.route || {};
    const seq = ++accessSeq;
    const cid = r.courseId && (d.view === 'hub' || d.view === 'area') ? String(r.courseId) : '';
    if (!cid) { paintAccess('', null); return; }
    let a = S.access[cid];
    // Another course's warning must not sit on this one while Canvas is asked.
    const shown = document.getElementById('accessStrip');
    if (shown && shown.dataset.cid !== cid) shown.remove();
    if (!a || a.can_edit == null) {
      try { a = await api('/courses/' + encodeURIComponent(cid) + '/access'); } catch (err) { a = null; }
      if (a) S.access[cid] = a;
    }
    if (seq === accessSeq) paintAccess(cid, a);
  });

  /* --------------------------------------------- the course's file list */
  /* Opening a course reads the names of its files from Canvas, once, in the
     background, so the Word, PowerPoint and PDF tabs are not empty and nobody
     has to press a list button first. Names only: nothing is downloaded and
     nothing is written. The server decides whether the lists are still fresh;
     this only asks, and repaints the course page when new lists arrive. The
     tabs themselves re-read their state every few seconds, so they follow. */
  const listAsked = {};                      // course id -> when this page last asked
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const inCourse = cid => S.route && String(S.route.courseId) === String(cid);

  /* Progress, where it is already looked for and costs no room: the status
     line in the header, with a small spinner and a running count. Nothing to
     click and nothing moves. A screen reader hears it once ("Reading this
     course's file names from Canvas") and once more when it is done: the
     spinner and the count are hidden from it, so it is not read out a page
     at a time. It never writes over a message some other action put there. */
  function listProgress(cid, st) {
    const el = $('#status');
    if (!el || !inCourse(cid)) return;
    const mine = el.querySelector('.fileListing');
    if (el.textContent.trim() && !mine) return;              // somebody else's message: left alone
    const seen = st && st.progress && st.progress.seen;
    const tail = seen ? ' · ' + seen + ' so far' : '…';
    if (mine) { mine.querySelector('.flCount').textContent = tail; return; }
    el.className = 'status';
    el.innerHTML = '<span class="fileListing"><span class="spin" aria-hidden="true"></span>'
      + 'Reading this course’s file names from Canvas<span class="flCount" aria-hidden="true">'
      + esc(tail) + '</span></span>';
  }
  function listDone(cid, text, cls) {
    S.fileListing = null;
    const el = $('#status');
    if (!el || !inCourse(cid)) return;
    if (el.textContent.trim() && !el.querySelector('.fileListing')) return;
    setStatus(text, cls);
  }

  async function listCourseFiles(cid) {
    if (listAsked[cid] && Date.now() - listAsked[cid] < 60000) return;
    listAsked[cid] = Date.now();
    let st;
    try { st = await api(`/courses/${encodeURIComponent(cid)}/files/list`, { body: {} }); }
    catch (err) { listAsked[cid] = 0; return; }
    if (st.busy) { listAsked[cid] = 0; return; }            // a job is running: ask on the next visit
    if (!(st.started || st.running)) return;
    // The file tabs read this to say "reading the names" in place of "nothing listed yet".
    S.fileListing = { cid: String(cid), seen: 0 };
    listProgress(cid, st);
    for (let i = 0; i < 150 && st.running; i++) {
      await sleep(600);
      try { st = await api(`/courses/${encodeURIComponent(cid)}/files/list`); }
      catch (err) { listDone(cid, '', ''); return; }
      if (S.fileListing) S.fileListing.seen = (st.progress && st.progress.seen) || 0;
      if (st.running) listProgress(cid, st);
    }
    if (st.running) { listDone(cid, '', ''); return; }
    if (st.error || !st.result) {
      // Quiet: the tabs' own Refresh file list says why when it is pressed.
      listDone(cid, 'The file names could not be read from Canvas just now', 'err');
      return;
    }
    const n = st.result.total || 0;
    listDone(cid, n === 1 ? '1 file in this course, listed from Canvas'
      : n + ' files in this course, listed from Canvas', 'ok');
    if (!stillHere(cid)) return;
    try {
      const hub = await api(`/courses/${cid}/hub`);
      if (stillHere(cid)) { adopt(cid, hub); paint(cid, hub); }
    } catch (err) { /* the page keeps what it had */ }
  }
  document.addEventListener('studio:view', ev => {
    const d = ev.detail || {};
    const r = d.route || {};
    if (r.courseId && (d.view === 'hub' || d.view === 'area')) listCourseFiles(String(r.courseId));
  });

  /* ---------------------------------------------------------------- open */
  async function openHub(courseId) {
    showView('hub');
    $('#hubTitle').textContent = (S.course && String(S.course.id) === String(courseId)
      && courseTitle(S.course)) || 'Course';
    $('#hubSub').textContent = 'Loading…';
    $('#hubStats').innerHTML = '';
    $('#hubBody').innerHTML = '';
    $('#headerActions').innerHTML = `<button class="btn" id="hubRefresh"
      title="Read where each area stands again. Nothing is written.">Refresh</button>`;
    $('#hubRefresh').onclick = () => refreshHub(courseId);

    const course = await ensureCourse(courseId);
    if (!stillHere(courseId)) return;
    crumbs([{ label: 'Courses', href: '#/' }, { label: courseTitle(course) }]);
    $('#hubTitle').textContent = courseTitle(course);
    $('#hubTitle').title = course.name || '';
    document.title = `${courseTitle(course)} · CourseForge Design`;

    let hub;
    try { hub = await api(`/courses/${courseId}/hub`); }
    catch (err) {
      if (!stillHere(courseId)) return;
      $('#hubSub').textContent = '';
      $('#hubBody').replaceChildren(emptyState('Could not load this course: ' + firstLine(err.message)
        + '. Nothing has been changed.', 'Try again', () => openHub(courseId)));
      return;
    }
    if (!stillHere(courseId)) return;
    adopt(courseId, hub);
    paint(courseId, hub);
  }

  /* Keep what the server said where the area bar and the areas can see it. */
  function adopt(courseId, hub) {
    S.hub = { ...S.hub, courseId, areas: hub.areas || {}, data: hub, at: Date.now() };
    const c = hub.course || {};
    if (c.name && (!S.course || String(S.course.id) !== String(courseId) || /^Course \d+$/.test(S.course.name || ''))) {
      S.course = { ...(S.course && String(S.course.id) === String(courseId) ? S.course : {}), ...c };
    }
    renderAreaBar(courseId, null);
  }

  /* --------------------------------------------------------------- paint */
  function paint(courseId, hub) {
    const course = { ...(S.course || {}), ...(hub.course || {}) };
    $('#hubTitle').textContent = courseTitle(course) || 'Course ' + courseId;
    const bits = [];
    if (course.term_label || course.term) bits.push(course.term_label || course.term);
    if (course.code) bits.push(course.code);
    if ((course.teachers || []).length) bits.push(course.teachers.join(', '));
    $('#hubSub').textContent = bits.join(' · ');
    statStrip($('#hubStats'), hub.stats || []);

    const areas = hub.areas || {};
    // The live course, from the connected Canvas address and the course id
    // only. No known address, no link.
    const live = typeof canvasUrl === 'function' ? canvasUrl(courseId) : '';
    const liveLink = live && typeof canvasLink === 'function'
      ? `<p class="hubCanvas">${canvasLink(live, courseTitle(course),
        { text: 'Open this course in Canvas', cls: 'btn sm' })}</p>` : '';
    $('#hubBody').innerHTML = liveLink + `
      <div class="hubGrid">${CARDS.map(c => cardHtml(c, courseId, areas[c.id], hub)).join('')}</div>
      <div id="hubNeeds" class="hubSection"></div>
      <section class="hubSection" aria-labelledby="hubLedgerH">
        <div class="sectionHead"><h2 id="hubLedgerH">What changed in this course</h2>
          <span class="hint">The last eight Canvas writes from CourseForge, every area.</span></div>
        <div id="hubLedger"></div>
      </section>`;

    const needs = hub.needs || [];
    if (needs.length) {
      const host = $('#hubNeeds');
      host.innerHTML = `<div class="sectionHead"><h2>Install to enable</h2>
        <span class="hint">These tools are missing on this machine. Everything else works without them.</span></div>
        <div id="hubNeedCards"></div>`;
      needCards(needs, $('#hubNeedCards'));
    }
    renderLedger($('#hubLedger'), (hub.ledger || []).slice(0, 8), {
      empty: 'Nothing has been written to Canvas from here yet.',
      onChange: () => openHub(courseId),
    });
  }

  function cardHtml(c, courseId, a, hub) {
    a = a || {};
    const installed = a.installed !== false;
    const lines = (a.lines && a.lines.length) ? a.lines : [installed ? c.blurb : 'Not installed in this build.'];
    const acts = (a.actions && a.actions.length) ? a.actions.slice() : (installed ? [{ label: 'Open ' + c.label, href: c.href(courseId) }] : []);
    const badge = a.badge;
    const hasBadge = !(badge == null || badge === 0 || badge === '');
    return `<article class="hubCard ${installed ? '' : 'off'}" data-zone="${c.zone}" aria-labelledby="hubCard-${c.id}">
      <h2 id="hubCard-${c.id}">${installed ? `<a href="${c.href(courseId)}">${esc(c.label)}</a>` : esc(c.label)}
        ${hasBadge ? `<span class="n" title="${esc(a.badge_title || 'waiting for you')}">${esc(badge)}</span>` : ''}</h2>
      <ul class="hubLines">${lines.map(l => `<li>${esc(l)}</li>`).join('')}</ul>
      ${(a.needs && a.needs.length) ? `<p class="zoneNote">Needs ${esc(a.needs.join(', '))}: see the install cards below.</p>` : ''}
      ${a.error ? `<p class="zoneNote bad">${esc(a.error)}</p>` : ''}
      <div class="hubActs">${acts.map((x, i) => actHtml(x, i === 0)).join('')}</div>
    </article>`;
  }

  function actHtml(x, primary) {
    const cls = `btn ${primary ? 'primary' : ''} ${x.cls || ''}`.trim();
    if (x.href) return `<a class="${cls}" href="${esc(x.href)}"${x.title ? ` title="${esc(x.title)}"` : ''}>${esc(x.label)}</a>`;
    return `<button class="${cls}" type="button" disabled title="${esc(x.title || 'Not available here')}">${esc(x.label)}</button>`;
  }

  /* ------------------------------------------------------------- refresh */
  /* Read where each area stands again. Local only. */
  function refreshHub(courseId) {
    runJob('Refreshing this course',
      () => api(`/courses/${courseId}/hub/refresh`, { body: {} }),
      result => { if (stillHere(courseId) && result) { adopt(courseId, result); paint(courseId, result); } },
      { autoClose: true });
  }

  /* ----------------------------------------------- across courses rail */
  /* Beside the course list on the home page: the tools that work on several
     courses at once. Painted on the shell's studio:picker event. */
  function renderAcross(host) {
    if (!host) return;
    const batchOn = typeof openBatch === 'function' || (window.Studio && window.Studio.areas && window.Studio.areas.has('a11y'));
    const reportsOn = typeof openReports === 'function';
    const item = (href, ic, title, blurb, on) => {
      const note = on ? blurb : 'Not installed in this build.';
      const body = `<span class="ic${on ? ' ' + ic : ''}"></span>
        <span><span class="t">${esc(title)}</span>
        <span class="m">${esc(note)}</span></span>`;
      if (!on) {
        return `<span class="acrossItem off" aria-disabled="true" title="${esc(note)}">${body}</span>`;
      }
      return `<a class="acrossItem" href="${href}" title="${esc(note)}">${body}</a>`;
    };
    host.innerHTML = `<div class="sectionHead"><h2 id="acrossH">Across courses</h2>
      <span class="hint">several at once</span></div>
    <div class="acrossCol">
    <section class="acrossStack" aria-labelledby="acrossH">
      ${item('#/prep', 'visit', 'Get courses ready for a visit',
        'Look at tomorrow\'s courses today: pages, files and the syllabus. Reads Canvas; changes nothing.', batchOn)}
      ${item('#/batch', 'a11y', 'Batch Course Restyle',
        'Restyle and verify pages across several courses at once. Checks first.', batchOn)}
      ${item('#/files', 'a11y', 'ADA file compliance',
        'PDFs, slide decks and Word documents across several courses. Survey first; nothing is uploaded until you say so.', batchOn)}
      ${item('#/reports', 'record', 'Reports',
        'An accessibility score with a before and an after, and every syllabus checked against the statements the college requires.', reportsOn)}
    </section>
    </div>`;
  }

  document.addEventListener('studio:picker', ev => renderAcross(ev.detail && ev.detail.host));

  window.openHub = openHub;
  Object.assign(window.Studio || (window.Studio = {}), { openHub, refreshHub });
})();
