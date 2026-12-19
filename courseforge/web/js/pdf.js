/* pdf.js: the PDF fixer.

   Four panes behind one verb row: the file table with the queue panel, the
   one-picture-at-a-time review of Claude's drafts (docs.js DescribeReview),
   the alt-text grid, and the compliance census. The Accessibility area delegates
   here through Studio.a11yKinds.pdf, and the same opener is registered as an
   area so #/c/<cid>/pdf works on its own.

   Nothing here reaches Canvas except Upload and Roll back, and both go through
   runJobConfirmed: the server refuses the first attempt with a sentence, this
   page shows that sentence as it was written, and the token only spends on
   that exact change. */
(function () {
  'use strict';

  window.Studio = window.Studio || {};
  Studio.a11yKinds = Studio.a11yKinds || {};
  window.S = window.S || {};
  S.pdf = S.pdf || { filter: 'all', sort: 'worst', dirty: {}, sub: '' };

  const has = name => typeof window[name] === 'function';
  const base = cid => '/pdf/' + encodeURIComponent(cid);
  const FIX = 'Fix accessibility';
  const FIND = 'Find and replace';
  const KINDS = [
    { id: 'html', label: 'Pages', group: FIX,
      title: 'Pages, assignments, discussions, quiz descriptions and the syllabus: '
        + 'the course text Canvas stores as HTML' },
    { id: 'pptx', label: 'PowerPoint', group: FIX,
      title: 'Alt text, slide titles and table header rows inside .pptx files' },
    { id: 'docx', label: 'Word', group: FIX,
      title: 'Alt text, table header rows and heading structure inside .docx files' },
    { id: 'pdf', label: 'PDFs', group: FIX,
      title: 'Tag tree, reading order, OCR, alt text and PDF/UA-1 compliance for .pdf files' },
    { id: 'pdf-text', label: 'in PDFs', group: FIND,
      title: 'Change the words inside PDFs -- a retired name, an old course code. '
        + 'Nothing to do with accessibility.' },
    { id: 'office-text', label: 'in Office files', group: FIND,
      title: 'The same find and replace inside .docx, .pptx and .xlsx. '
        + 'Nothing to do with accessibility.' },
  ];
  const SUBS = [
    { id: '', label: 'Files' },
    { id: 'review', label: 'Review pictures' },
    { id: 'alt', label: 'Alt text' },
    { id: 'prove', label: 'Prove compliance' },
  ];
  const FILTERS = [
    { id: 'all', label: 'All' },
    { id: 'scanned', label: 'Scanned, needs OCR' },
    { id: 'todo', label: 'Not backed up' },
    { id: 'fixed', label: 'Fixed' },
    { id: 'person', label: 'Needs a person' },
    { id: 'unpushed', label: 'Not uploaded' },
    { id: 'placeholder', label: 'Placeholders left' },
    { id: 'drafts', label: 'Drafts to review' },
  ];
  const PASSES = {
    all: () => true,
    scanned: r => !!(r.problem && r.problem.cls === 'scanned-image'),
    todo: r => r.state === 'not fetched',
    fixed: r => r.fixed_size != null,
    person: r => ['queued', 'refused', 'review'].indexOf(r.lane) >= 0,
    unpushed: r => r.state === 'fixed, not uploaded',
    placeholder: r => !!(r.alt && (r.alt.waiting || r.alt.no_picture)),
    drafts: r => !!(r.alt_review && r.alt_review.drafts),
  };

  /* Worst first is the default because it is the question PDF triage used to
     answer on a tab of its own: of these forty, which do I fix first? */
  // A fixed file is no longer one to open first: it sorts by what is left.
  const sev = r => (!r.problem ? -1
    : typeof r.problem.severity_now === 'number' ? r.problem.severity_now : r.problem.severity);
  const byName = (a, b) => String(a.name).localeCompare(String(b.name), undefined, { numeric: true, sensitivity: 'base' });
  const SORTS = [
    { id: 'worst', label: 'Worst first', cmp: (a, b) => (sev(b) - sev(a)) || ((b.pages || 0) - (a.pages || 0)) || byName(a, b) },
    { id: 'name', label: 'Name (A to Z)', cmp: byName },
    { id: 'pages', label: 'Most pages', cmp: (a, b) => ((b.pages || 0) - (a.pages || 0)) || byName(a, b) },
    { id: 'size', label: 'Largest first', cmp: (a, b) => ((b.size || 0) - (a.size || 0)) || byName(a, b) },
    { id: 'state', label: 'State', cmp: (a, b) => String(a.state).localeCompare(String(b.state)) || byName(a, b) },
    { id: 'canvas', label: 'Canvas order', cmp: null },
  ];
  const PROBLEM_PILL = { 3: 'v-fail', 2: 'v-warn' };

  const pillOf = (text, cls) => (has('pill') ? pill(text, cls)
    : '<span class="pill ' + esc(cls || '') + '">' + esc(text) + '</span>');
  const laneOf = lane => (has('lanePill') ? lanePill(lane) : pillOf(lane || 'no lane', ''));
  const stateOf = st => (has('statePill') ? statePill(st) : pillOf(st, ''));
  const bytes = n => (has('fmtBytes') ? fmtBytes(n) : (n == null ? '' : n + ' B'));
  const fmtSize = n => bytes(n);
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));

  function hashFor(cid, sub) {
    const root = S.pdf.viaA11y ? '#/c/' + cid + '/a11y/pdf' : '#/c/' + cid + '/pdf';
    return sub ? root + '/' + sub : root;
  }

  function modal(html) {
    if (has('openModal')) { openModal(html); return $('#modalHost'); }
    $('#modalHost').innerHTML = '<div class="modalBack"><div class="modal">' + html + '</div></div>';
    return $('#modalHost');
  }
  const shut = () => (has('closeModal') ? closeModal() : ($('#modalHost').innerHTML = ''));

  /* ------------------------------------------------------------- the area */
  async function openPdf(cid, rest) {
    rest = Array.isArray(rest) ? rest : [];
    const sub = SUBS.some(s => s.id === rest[0]) ? rest[0] : '';
    S.pdf.courseId = String(cid);
    S.pdf.sub = sub;
    S.pdf.viaA11y = (location.hash || '').indexOf('/a11y/') >= 0;

    showView('area');
    await courseCrumbs(cid, [
      { label: 'Accessibility', href: '#/c/' + cid + '/a11y/html' },
      { label: 'PDFs' },
    ]);
    if (String(S.pdf.courseId) !== String(cid)) return;
    if (!S.pdf.viaA11y && has('areaHead')) {
      areaHead('Accessibility', 'Back up, repair, describe, prove, upload. The originals stay on this computer.');
      if (has('areaTabs')) {
        areaTabs(KINDS.map(k => ({ id: k.id, label: k.label, group: k.group, title: k.title })), 'pdf', id => {
          if (id !== 'pdf') location.hash = '#/c/' + cid + '/a11y/' + id;
        });
      }
    }
    $('#headerActions').innerHTML = '<button class="btn" id="pdfRefresh" '
      + 'title="Read this page again from the copy on this computer">Refresh</button>';
    $('#pdfRefresh').onclick = () => openPdf(cid, rest);

    const body = $('#areaBody');
    body.innerHTML = '<div class="pdfLoading hint">Reading what is on this computer...</div>';
    let st;
    try {
      st = await api(base(cid) + '/state');
    } catch (err) {
      body.innerHTML = '<div class="callout bad">Could not read the PDF state: '
        + esc(firstLine(err.message)) + '</div>';
      return;
    }
    S.pdf.state = st;
    S.pdf.courseLabel = st.course_label || S.pdf.courseLabel;
    paint(cid, st, sub);

    if (has('poll')) {
      onLeave(poll(async () => {
        if (S.pdf.sub !== sub || String(S.pdf.courseId) !== String(cid)) return;
        const fresh = await api(base(cid) + '/state');
        if (sub === 'review') {
          // The review keeps its own place; only the verb row follows the state.
          S.pdf.state = fresh;
          if ($('#pdfVerbs')) renderVerbs(cid, fresh);
          return;
        }
        if (signature(fresh) === signature(S.pdf.state)) { S.pdf.state = fresh; return; }
        S.pdf.state = fresh;
        paint(cid, fresh, sub);
      }, 4000));
    }
  }

  /* A cheap fingerprint so the poller repaints only when something moved. */
  function signature(st) {
    const c = st.counts || {};
    const reading = S.fileListing && !st.listed_at ? 'reading' + S.fileListing.seen : '';
    return [st.listed_at, reading, st.busy, c.files, c.fetched, c.fixed, c.verified, c.compliant,
      c.queued, c.not_uploaded, c.uploaded, c.alt_waiting, c.alt_drafts, c.alt_missing,
      (st.alt_items || []).length, (st.census || {}).compliant,
      (st.files || []).filter(r => r.problem).length, noteKey(st)].join('|');
  }

  function paint(cid, st, sub) {
    const body = $('#areaBody');
    body.innerHTML = ''
      + '<div id="pdfNeeds"></div>'
      + '<div class="pdfVerbs" id="pdfVerbs"></div>'
      + '<div id="pdfFetchNote"></div>'
      + '<p class="hint pdfSummary">' + esc(st.summary || '') + '</p>'
      + '<div id="pdfStats"></div>'
      + '<nav class="pdfSub" aria-label="PDF views">' + SUBS.map(s =>
        '<a class="subTab" href="' + hashFor(cid, s.id) + '"'
        + (s.id === sub ? ' aria-current="page" aria-selected="true"' : '') + '>'
        + esc(s.label) + '</a>').join('') + '</nav>'
      + '<div id="pdfPane"></div>';
    renderVerbs(cid, st);
    renderFetchNote(cid, st);
    if (has('statStrip')) statStrip($('#pdfStats'), stats(st));
    if (has('needCards') && (st.needs || []).length) needCards(st.needs, $('#pdfNeeds'));
    const pane = $('#pdfPane');
    if (sub === 'review') return renderReview(cid, st, pane);
    if (sub === 'alt') return renderAlt(cid, st, pane);
    if (sub === 'prove') return renderProve(cid, st, pane);
    return renderFiles(cid, st, pane);
  }

  function stats(st) {
    const c = st.counts || {};
    return [
      { label: 'Files', value: c.files || 0 },
      { label: 'Fixed & verified', value: c.verified || 0 },
      { label: 'Pass PDF/UA-1', value: (st.census && st.census.files) ? (c.compliant || 0) : '—',
        title: (st.census && st.census.files) ? '' : 'Run Prove compliance to fill this in.' },
      { label: 'Queued for a person', value: c.queued || 0, kind: c.queued ? 'warn' : '' },
      { label: 'Not yet uploaded', value: c.not_uploaded || 0 },
      { label: 'Drafts to review', value: c.alt_drafts || 0, kind: c.alt_drafts ? 'warn' : '',
        title: 'Descriptions Claude wrote that nobody has accepted yet. They are not in the PDFs.' },
      { label: 'Pictures with no description', value: c.alt_missing || 0 },
    ];
  }

  /* Why Describe images is greyed out, in the terms of what was actually
     found. "Nothing is waiting for a description" was true in three quite
     different situations -- nothing has been looked at, nothing has a picture
     in it, everything is already described -- and reading the same sentence
     after a run that reported two files fixed looks exactly like a bug. */
  function whyNoDescribing(st, noEngine) {
    if (st.engine_ok === false) return noEngine;
    const c = st.counts || {};
    const sum = st.alt_summary || {};
    if (!(c.fixed || 0)) {
      return 'Nothing has been looked at yet. Run Back up and fix first; it '
        + 'finds the pictures on the way through.';
    }
    const pictures = sum.unique_images;
    if (pictures === 0) {
      return n1(c.fixed, 'PDF') + ' checked and not one picture in '
        + (c.fixed === 1 ? 'it' : 'them') + ', so there is nothing to describe. '
        + 'Text-only documents are the usual reason.';
    }
    const stuck = sum.no_picture_available || 0;
    return 'Every picture here already has a description'
      + (stuck ? ', apart from ' + n1(stuck, 'figure') + ' no picture could be '
                 + 'made of, which a person has to write' : '') + '.';
  }

  /* ----------------------------------------------------------- the verbs */
  function renderVerbs(cid, st) {
    const c = st.counts || {};
    const engine = st.engine_ok !== false;
    const noEngine = 'Install PyMuPDF, pikepdf and pypdf to read a PDF here.';
    const btn = (id, label, cls, on, why) =>
      '<button class="btn ' + cls + '" id="' + id + '"' + (on ? '' : ' disabled')
      + (why ? ' title="' + esc(why) + '"' : '') + '>' + label + '</button>';
    const canDescribe = engine && (st.alt_items || []).length > 0;
    const canUpload = engine && (c.not_uploaded || 0) > 0;
    const canRoll = (c.fetched || 0) > 0;
    $('#pdfVerbs').innerHTML = ''
      + btn('pdfList', 'Refresh file list', '', true, 'Read the course file list from Canvas again')
      + btn('pdfFix', 'Back up &amp; fix', 'primary', engine,
        engine ? 'Download every original, then repair the copies here. Nothing is sent to Canvas.' : noEngine)
      + btn('pdfDescribe', 'Describe images', 'ai', canDescribe,
        canDescribe ? 'Draft descriptions for the figures still on a placeholder, a batch at a time. '
          + 'They are drafts: nothing goes into a PDF until you accept it under Review pictures.'
          : whyNoDescribing(st, noEngine))
      + btn('pdfUpload', 'Upload', 'danger', canUpload,
        canUpload ? 'Put the fixed PDFs over their originals in Canvas'
          : 'Nothing is fixed and waiting to be uploaded.')
      + btn('pdfProve', 'Prove compliance', '', st.can_prove !== false,
        st.can_prove !== false ? 'Check every fixed PDF against PDF/UA-1 with veraPDF'
          : 'Install veraPDF and Java to check against PDF/UA-1.')
      + '<span class="vsep"></span>'
      + btn('pdfBackup', 'Back up only', '', true, 'Download the originals and change nothing')
      + btn('pdfRoll', 'Roll back', 'danger', canRoll,
        canRoll ? 'Put the original PDFs back over what is in Canvas now'
          : 'No originals are backed up on this computer yet.')
      + '<span class="spacer"></span>'
      + (st.busy ? '<button class="btn" id="pdfStop" title="Stop the job that is running">Stop</button>' : '');

    const go = (id, fn) => { const el = $('#' + id); if (el && !el.disabled) el.onclick = fn; };
    go('pdfList', () => job(cid, 'Refresh file list', '/list', {}));
    go('pdfFix', () => job(cid, 'Back up and fix', '/fix', {}));
    go('pdfDescribe', () => job(cid, 'Describe images with Claude', '/describe', {}));
    go('pdfBackup', () => job(cid, 'Back up only', '/backup', {}));
    go('pdfProve', () => job(cid, 'Prove compliance', '/prove',
      { profile: S.pdf.profile || 'ua1' }, () => { location.hash = hashFor(cid, 'prove'); }));
    go('pdfUpload', () => uploadFlow(cid));
    go('pdfRoll', () => rollbackFlow(cid));
    const stop = $('#pdfStop');
    if (stop) stop.onclick = async () => {
      try {
        const res = await api(base(cid) + '/cancel', { body: {} });
        setStatus(res.message || 'stopping', 'ok');
      } catch (err) { setStatus(firstLine(err.message), 'err'); }
    };
  }

  /* ------------------------------------------------ what did not download */
  /* The last download's outcome, kept by the server (state.last_fetch): how
     many came down, the ones that did not grouped by why (not allowed, the
     network, the file, Canvas busy), the technical line for IT under each,
     and a button that fetches only those again. */
  function noteKey(st) {
    const o = st && st.last_fetch;
    return o ? [o.at, o.failed, o.list_failed ? 1 : 0].join('/') : '';
  }

  function fetchNoteHtml(o) {
    if (!o || o.ok) return '';
    const tech = d => (d ? '<span class="fetchTech">For IT: ' + esc(d) + '</span>' : '');
    if (o.list_failed) {
      const f = o.list_failed;
      return '<div class="callout' + (f.cls === 'denied' ? ' bad' : '') + ' fetchNote">'
        + '<p class="fetchHead"><b>' + esc(o.headline) + '</b></p>'
        + '<p>' + esc(f.sentence) + '</p>' + tech(f.detail)
        + '<p class="fetchActs"><button class="btn" type="button" data-fetch-retry>Try again</button></p></div>';
    }
    const m = o.failed || 0;
    const r = (o.retry_ids || []).length;   // gone-from-course files have nothing to retry
    const groups = o.groups || [];
    let body;
    if (o.all_network) {
      const all = [].concat.apply([], groups.map(g => g.files || []));
      body = '<p>' + esc(o.network_sentence || '') + '</p>' + tech(all[0] && all[0].detail)
        + '<details class="fetchWhich"><summary>Which ' + (m === 1 ? 'PDF' : m + ' PDFs') + '</summary><ul>'
        + all.map(f => '<li>' + esc(f.name) + '</li>').join('') + '</ul></details>';
    } else {
      body = groups.map(g => '<div class="fetchGroup">'
        + '<p class="fetchGroupHead"><b>' + esc(g.label) + '</b> (' + g.count + ')</p>'
        + (g.sentence ? '<p>' + esc(g.sentence) + '</p>' : '')
        + '<ul>' + (g.files || []).map(f => '<li><b>' + esc(f.name) + '</b>'
          + (g.sentence ? '' : ': ' + esc(f.sentence)) + tech(f.detail) + '</li>').join('') + '</ul>'
        + '</div>').join('');
    }
    return '<div class="callout fetchNote">'
      + '<p class="fetchHead"><b>' + esc(o.headline) + '</b>'
      + (o.downloaded || o.kept ? ' The ones that came down stay on this computer and are not downloaded again.' : '')
      + '</p>' + body
      + (r ? '<p class="fetchActs"><button class="btn" type="button" data-fetch-retry>'
        + (r === 1 ? 'Try that PDF again' : 'Try the ' + r + ' again') + '</button></p>' : '')
      + '</div>';
  }

  function renderFetchNote(cid, st) {
    const box = $('#pdfFetchNote');
    if (!box) return;
    const o = st.last_fetch || null;
    const key = noteKey(st);
    // Said aloud once, when it changes while the screen is open; not again on
    // every repaint, and not for an old note found on arrival.
    const fresh = S.pdf.noteCid === String(cid) && S.pdf.noteKey !== undefined && S.pdf.noteKey !== key;
    S.pdf.noteCid = String(cid);
    S.pdf.noteKey = key;
    box.innerHTML = fetchNoteHtml(o);
    const b = box.querySelector('[data-fetch-retry]');
    if (b) b.onclick = () => retryFetch(cid, o);
    if (fresh && o && !o.ok && has('announce')) {
      announce(o.headline + (o.all_network ? ' ' + (o.network_sentence || '') : ''));
    }
  }

  function retryFetch(cid, o) {
    const ids = o.list_failed ? [] : (o.retry_ids || []);
    const n = ids.length;
    runJob(n ? 'Trying the ' + n + ' again' : 'Downloading again',
      () => api(base(cid) + '/fetch', { body: n ? { file_ids: ids } : {} }), res => {
        const out = (res && res.outcome) || {};
        setStatus(firstLine(out.headline || 'downloaded'), out.ok ? 'ok' : 'err');
        if (out.ok && has('announce')) {
          announce((out.headline || 'Downloaded.') + ' Back up and fix repairs them.');
        }
        if (res && res.state) { S.pdf.state = res.state; paint(cid, res.state, S.pdf.sub); }
      });
  }

  /* One shape for every job that does not write to Canvas. */
  function job(cid, title, path, body, after) {
    runJob(title, () => api(base(cid) + path, { body: body || {} }), res => {
      const out = res && (res.outcome || (res.fetch && res.fetch.outcome)
        || (res.list_failed && res.state && res.state.last_fetch));
      if (res && res.cancelled) setStatus('stopped; nothing was sent to Canvas', 'ok');
      else if (out && !out.ok) setStatus(firstLine(out.headline), 'err');
      else setStatus(title.toLowerCase() + ': done', 'ok');
      if (res && res.state) { S.pdf.state = res.state; paint(cid, res.state, S.pdf.sub); }
      // A run that could not download everything has said so already, in the
      // note's own announcement; "finished" on top would talk over it.
      if (has('announce') && !(out && !out.ok)) announce(title + ' finished.');
      if (after) after(res);
    });
  }

  /* ------------------------------------------------------- the file table */
  function renderFiles(cid, st, host) {
    const rows = (st.files || []);
    const filter = PASSES[S.pdf.filter] ? S.pdf.filter : 'all';
    const sort = SORTS.find(x => x.id === S.pdf.sort) || SORTS[0];
    const shown = rows.filter(PASSES[filter]);
    if (sort.cmp) shown.sort(sort.cmp);
    if (!rows.length) {
      host.innerHTML = '<div id="pdfEmpty"></div><div id="pdfQueue"></div>';
      const empty = $('#pdfEmpty');
      // Opening a course reads the file names in the background: say so while it runs.
      const reading = !st.listed_at && S.fileListing && String(S.fileListing.cid) === String(cid);
      const text = st.listed_at
        ? 'No PDFs in this course. Nothing has been sent to Canvas.'
        : reading ? 'Reading this course’s file names from Canvas'
          + (S.fileListing.seen ? ' (' + S.fileListing.seen + ' so far)' : '')
          + '. They appear here in a moment; there is nothing to press.'
        : 'Refresh file list reads this course’s files from Canvas. Back up and fix '
          + 'then downloads a copy of every PDF and repairs the copies on this computer. '
          + 'Nothing is sent to Canvas.';
      if (has('emptyState')) {
        const node = emptyState(text, (st.listed_at || reading) ? null : 'Refresh file list',
          () => job(cid, 'Refresh file list', '/list', {}));
        empty.replaceChildren(node);
      } else empty.innerHTML = '<div class="empty"><p>' + esc(text) + '</p></div>';
      renderQueue(cid, st, $('#pdfQueue'));
      return;
    }
    host.innerHTML = ''
      + '<div class="pdfChips" role="group" aria-label="Show">' + FILTERS.map(f =>
        '<button type="button" class="chip" data-filter="' + f.id + '" aria-pressed="'
        + (f.id === filter) + '">' + esc(f.label) + ' <span class="muted">'
        + rows.filter(PASSES[f.id]).length + '</span></button>').join('') + '</div>'
      + '<div class="gwSelBar"><label class="gwSort">Sort by <select id="pdfSort">' + SORTS.map(o =>
        '<option value="' + o.id + '"' + (o.id === sort.id ? ' selected' : '') + '>' + esc(o.label) + '</option>').join('')
      + '</select></label>'
      + (rows.some(r => r.problem) ? '' : '<span class="muted">The Problem column fills in once the '
        + 'originals are backed up: Back up only is enough, and changes nothing.</span>')
      + '</div>'
      + '<div class="pdfTableWrap"><table class="pdfTable">'
      + '<caption>' + esc(n1(shown.length, 'file') + ' shown of ' + rows.length)
      + '. Nothing is uploaded until you press Upload.</caption>'
      + '<thead><tr>'
      + ['Name', 'Problem', 'Pages', 'Lane', 'State', 'Verify', 'Compliance', 'Alt']
        .map(h => '<th scope="col">' + h + '</th>').join('')
      + '</tr></thead><tbody>'
      + (shown.length ? shown.map(r => fileRow(st, r)).join('')
        : '<tr><td colspan="8" class="muted">Nothing matches that filter.</td></tr>')
      + '</tbody></table></div>'
      + '<div id="pdfQueue"></div>';
    host.querySelectorAll('[data-filter]').forEach(b => {
      b.onclick = () => { S.pdf.filter = b.dataset.filter; renderFiles(cid, st, host); };
    });
    host.querySelectorAll('[data-view-pdf]').forEach(b => {
      b.onclick = () => {
        const r = rows.find(x => String(x.id) === b.dataset.viewPdf);
        if (r) viewPdf(cid, r);
      };
    });
    const sortSel = host.querySelector('#pdfSort');
    if (sortSel) sortSel.onchange = () => {
      S.pdf.sort = sortSel.value;
      renderFiles(cid, st, host);
      const again = host.querySelector('#pdfSort');
      if (again) again.focus();
    };
    renderQueue(cid, st, $('#pdfQueue'));
  }

  function fileRow(st, r) {
    const v = r.verify;
    const verify = !v ? pillOf('not checked', 'v-unknown')
      : pillOf('text', v.text ? 'v-pass' : 'v-fail')
        + pillOf('render', v.render ? 'v-pass' : 'v-fail')
        + pillOf('tree', v.tree ? 'v-pass' : 'v-fail');
    const comp = r.compliance || {};
    let compliance;
    if (comp.verdict === 'pass') compliance = pillOf('pass', 'v-pass');
    else if (comp.verdict === 'fail') compliance = pillOf(n1((comp.rules || []).length, 'rule'), 'v-fail');
    else compliance = pillOf(st.can_prove === false ? 'needs veraPDF' : 'not checked', 'v-unknown');
    const a = r.alt || {};
    const rv = r.alt_review || {};
    // Kept apart: Claude's drafts nobody has accepted, pictures with nothing,
    // and ones a person accepted that go in at the next Upload check.
    const alt = [
      a.described ? pillOf(a.described + ' described', 'v-pass') : '',
      rv.drafts ? pillOf(n1(rv.drafts, 'draft') + ' to review', 'v-warn') : '',
      rv.none ? pillOf(rv.none + ' with no description', 'v-fail') : '',
      rv.pending ? pillOf(rv.pending + ' accepted, goes in at upload', 'v-unknown') : '',
      !rv.drafts && !rv.none && !rv.pending && a.waiting
        ? pillOf(a.waiting + ' placeholder' + (a.waiting === 1 ? '' : 's'), 'v-warn') : '',
    ].join('') || '<span class="muted">no figures</span>';
    return '<tr>'
      + '<th scope="row"><span class="pdfName">' + esc(r.name) + '</span>'
      + (r.folder ? '<span class="muted pdfFolder">' + esc(r.folder) + '</span>' : '')
      + (r.reason ? '<span class="muted pdfWhy">' + esc(r.reason) + '</span>' : '')
      + (r.prealt ? '<span class="muted pdfWhy">mid-description: the re-check has not '
        + 'finished, so this one cannot be uploaded yet</span>' : '')
      + (r.state !== 'not fetched'
        ? '<button type="button" class="btn sm pdfViewBtn" data-view-pdf="' + esc(r.id) + '"'
          + ' aria-label="View ' + esc(r.name) + '">View</button>' : '')
      + pdfCanvasLink(r)
      + '</th>'
      + '<td>' + problemCell(r.problem) + '</td>'
      + '<td class="num">' + (r.pages == null ? '<span class="muted">?</span>' : r.pages) + '</td>'
      + '<td>' + (r.lane ? laneOf(r.lane) : '<span class="muted">not fixed</span>') + '</td>'
      + '<td>' + stateOf(r.state) + (r.fixed_size ? ' <span class="muted">' + esc(bytes(r.fixed_size)) + '</span>' : '') + '</td>'
      + '<td>' + verify + '</td>'
      + '<td>' + compliance + '</td>'
      + '<td>' + alt + '</td>'
      + '</tr>';
  }

  /* Open in Canvas: <Canvas address>/courses/<cid>/files/<file id>, built from
     the connected address and the id the server listed, never from a name. */
  function pdfCanvasLink(r) {
    if (!has('canvasUrl') || !has('canvasLink') || !r) return '';
    const href = canvasUrl(S.pdf.courseId, 'files', r.id);
    return href ? ' ' + canvasLink(href, r.name || '', { cls: 'pdfCanvasLink' }) : '';
  }

  /* ------------------------------------------------------- the viewer */
  /* Page through a PDF here: the original backed up from Canvas, or the
     fixed copy, drawn from this computer. Nothing is sent anywhere. */
  function viewPdf(cid, r) {
    const hasFixed = r.fixed_size != null;
    const html = '<h3>' + esc(r.name) + '</h3>'
      + '<div class="docsViewBar" role="group" aria-label="Which copy to show">'
      + '<button type="button" class="chip" data-which="original" aria-pressed="true">Original</button>'
      + '<button type="button" class="chip" data-which="fixed" aria-pressed="false"'
      + (hasFixed ? '' : ' disabled title="Back up &amp; fix makes the fixed copy"') + '>Fixed</button>'
      + '<span class="hint pdfViewNote" role="status"></span></div>'
      + '<div class="pdfViewHost" tabindex="0" aria-label="' + esc(r.name) + ', drawn here"></div>'
      + '<div class="foot"><span class="hint">Drawn on this computer; nothing is uploaded.</span>'
      + '<span class="spacer"></span><button type="button" class="btn" id="pdfViewClose">Close</button></div>';
    const dialog = has('openModal') ? openModal(html, { cls: 'wide pdfViewModal', label: 'View ' + r.name })
      : modal(html).querySelector('.modal');
    const view = dialog.querySelector('.pdfViewHost');
    const note = dialog.querySelector('.pdfViewNote');
    const url = which => '/api' + base(cid) + '/view/' + encodeURIComponent(r.id)
      + '?which=' + which + '&t=' + Date.now();
    let current = null;
    const show = async which => {
      dialog.querySelectorAll('[data-which]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.which === which)));
      if (!window.PdfView) { note.textContent = 'The viewer did not load.'; return; }
      PdfView.dispose([]);
      view.replaceChildren();
      note.textContent = 'Opening…';
      const u = url(which);
      current = u;
      try {
        const v = await PdfView.mount(view, u);
        if (current !== u) return;
        const n = (v && v.pages) || 0;
        note.textContent = (which === 'fixed' ? 'Fixed · ' : 'Original · ') + n + ' page' + (n === 1 ? '' : 's');
      } catch (err) {
        if (current === u) note.textContent = 'Could not show it: ' + firstLine(err.message);
      }
    };
    dialog.querySelectorAll('[data-which]').forEach(b => { b.onclick = () => show(b.dataset.which); });
    dialog.querySelector('#pdfViewClose').onclick = () => shut();
    // However the dialog goes (Close, Escape), the PDF it drew goes with it.
    const watch = new MutationObserver(() => {
      if (!dialog.isConnected) { watch.disconnect(); if (window.PdfView) PdfView.dispose([]); }
    });
    watch.observe(document.getElementById('modalHost'), { childList: true, subtree: true });
    show('original');
  }

  function problemCell(p) {
    if (!p) return '<span class="muted">not backed up</span>';
    // The finding is about the original. Once the file is fixed the cell says
    // so first, and keeps what was wrong under it as history.
    if (p.fixed) {
      return pillOf(p.fixed === 'canvas' ? 'Fixed in Canvas' : 'Fixed here', 'v-pass')
        + (p.now ? '<span class="muted pdfWhy">' + esc(p.now) + '</span>' : '')
        + '<span class="muted pdfWhy">The original was: ' + esc(p.label)
        + (p.why ? '. ' + esc(p.why) : '') + '</span>';
    }
    return pillOf(p.label, PROBLEM_PILL[p.severity] || 'v-unknown')
      + (p.why ? '<span class="muted pdfWhy">' + esc(p.why) + '</span>' : '')
      + (p.now ? '<span class="pdfWhy pdfNow">' + esc(p.now) + '</span>' : '');
  }

  /* -------------------------------------------------------- the queue panel */
  function renderQueue(cid, st, host) {
    if (!host) return;
    const groups = st.queue || [];
    if (!groups.length) { host.innerHTML = ''; return; }
    const total = groups.reduce((n, g) => n + g.count, 0);
    host.innerHTML = '<section class="pdfQueue"><h3 class="gwH">Needs a person '
      + '<span class="muted">(' + n1(total, 'file') + ')</span></h3>'
      + '<p class="muted">Nothing here was broken: these files were left exactly as they '
      + 'were, and they are not uploaded.</p>'
      + groups.map((g, i) => ''
        + '<div class="pdfQGroup">'
        + '<div class="pdfQHead">' + pillOf(g.severity === 'error' ? 'not fixed' : 'fixed, needs review',
          g.severity === 'error' ? 'v-fail' : 'v-warn')
        + '<b>' + esc(g.reason) + '</b><span class="muted">' + n1(g.count, 'file') + '</span></div>'
        + (g.hint ? '<p class="muted pdfQHint">' + esc(g.hint) + '</p>' : '')
        + '<ul class="applyList">' + g.items.map(it => '<li class="planned'
          + (it.handled ? ' done' : '') + '"><b>' + esc(it.file || it.dir) + '</b> '
          + (it.class_before ? '<span class="muted">' + esc(it.class_before) + '</span> ' : '')
          + '<span class="spacer"></span>'
          + '<button class="btn sm" type="button" data-open="' + esc(it.folder) + '">Open folder</button>'
          + '<button class="btn sm" type="button" data-handled="' + esc(it.dir) + '" '
          + 'data-on="' + (it.handled ? '0' : '1') + '">'
          + (it.handled ? 'Mark not handled' : 'Mark handled') + '</button></li>').join('')
        + '</ul></div>').join('')
      + '</section>';
    host.querySelectorAll('[data-handled]').forEach(b => {
      b.onclick = async () => {
        try {
          const fresh = await api(base(cid) + '/queue',
            { body: { dirs: [b.dataset.handled], handled: b.dataset.on === '1' } });
          S.pdf.state = fresh;
          paint(cid, fresh, S.pdf.sub);
        } catch (err) { setStatus(firstLine(err.message), 'err'); }
      };
    });
    host.querySelectorAll('[data-open]').forEach(b => {
      b.onclick = () => {
        modal('<h3>Where this file is kept</h3><p class="hint">A copy of the original, and '
          + 'everything the repair wrote, is in this folder on your computer.</p>'
          + '<code class="needHow">' + esc(b.dataset.open) + '</code>'
          + '<div class="foot"><span class="spacer"></span>'
          + '<button class="btn" id="pdfPathClose">Close</button></div>');
        const c = $('#pdfPathClose');
        if (c) c.onclick = shut;
      };
    });
  }

  /* ------------------------------------------------------------ alt text */
  function renderAlt(cid, st, host) {
    // A draft from Claude is labelled as one: it is not in the PDF (the figure
    // keeps the placeholder) until it is accepted under Review pictures, or
    // changed here, which makes the words a person's.
    const SRC = { claude: 'Claude’s draft, not accepted', accepted: 'Accepted by a person' };
    const items = (st.alt_items || []).map(it => ({
      key: it.key, picture: it.picture, kind: it.kind, context: it.context,
      alt: it.alt, source: SRC[it.source] || it.source, decorative: !!it.decorative,
      page: it.page, file: it.file,
    }));
    const sum = st.alt_summary || {};
    const noPic = (sum.no_picture_files || []).map((line, i) => ({
      key: 'nopic-' + i, noPicture: true, kind: 'figure', context: String(line),
      alt: '', source: 'placeholder', file: String(line).split(' figure #')[0],
    }));
    const alone = (sum.useless_existing_alt_files || []).map((line, i) => ({
      key: 'alone-' + i, leftAlone: true, kind: 'figure', context: String(line),
      alt: '', source: 'filename', file: String(line).split(' figure #')[0],
    }));
    host.innerHTML = '<div class="pdfAltBar"><span class="hint" id="pdfAltHint"></span>'
      + '<span class="spacer"></span>'
      + '<button class="btn primary" id="pdfAltSave" disabled '
      + 'title="Nothing has been edited yet">Save descriptions</button></div>'
      + '<div id="pdfAltGrid"></div>';
    const hint = $('#pdfAltHint');
    const drafts = (st.alt_items || []).filter(it => it.source === 'claude').length;
    hint.textContent = items.length
      ? n1(items.length, 'picture') + ' waiting'
        + (drafts ? ', ' + n1(drafts, 'draft') + ' from Claude among them (use Review pictures to go '
          + 'through those one at a time)' : '')
        + '. A description is at most 110 characters; '
        + 'leave it empty and tick Decorative for a picture that carries no meaning.'
      : whyNoDescribing(st, 'The PDF engine is not installed, so nothing here can be read.')
        + ' Nothing is uploaded from here.';
    S.pdf.dirty = {};
    const save = $('#pdfAltSave');
    const mark = () => {
      const n = Object.keys(S.pdf.dirty).length;
      save.disabled = !n;
      save.textContent = n ? 'Save ' + n1(n, 'description') : 'Save descriptions';
      save.title = n ? 'Write these into the fixed PDFs and re-check them'
        : 'Nothing has been edited yet';
    };
    if (!has('AltGrid')) {
      $('#pdfAltGrid').innerHTML = '<div class="callout">The shared alt-text grid is not '
        + 'loaded, so the pictures cannot be shown here.</div>';
      return;
    }
    AltGrid($('#pdfAltGrid'), items, {
      noPicture: noPic, leftAlone: alone,
      title: st.course_label,
      onChange: (it) => {
        if (it.noPicture || it.leftAlone) return;
        S.pdf.dirty[it.key] = it.decorative ? '' : String(it.alt || '');
        mark();
      },
      onDescribeAll: () => job(cid, 'Describe images with Claude', '/describe', {}),
    });
    mark();
    save.onclick = () => {
      const alt = S.pdf.dirty;
      if (!Object.keys(alt).length) return;
      runJob('Save descriptions', () => api(base(cid) + '/alt', { body: { alt } }), res => {
        const bad = (res && res.reverify_failed) || [];
        setStatus(bad.length
          ? bad.length + ' file(s) failed the re-check and were put back as they were'
          : 'descriptions written into the fixed PDFs', bad.length ? 'err' : 'ok');
        if (res && res.state) { S.pdf.state = res.state; paint(cid, res.state, 'alt'); }
      });
    };
  }

  /* --------------------------------------------------- prove compliance */
  function renderProve(cid, st, host) {
    const c = st.census || {};
    const sum = st.alt_summary || {};
    // A census already on this computer is worth showing even when the tool
    // that made it is no longer here: it is the last honest measurement.
    if (st.can_prove === false && !c.files) {
      host.innerHTML = '<div class="callout">Proving compliance runs veraPDF, which needs '
        + 'Java. Neither is installed here, so this pane cannot fill in. The files are '
        + 'still fixed and verified; only the PDF/UA-1 scoreboard is missing.</div>'
        + '<div id="pdfProveNeeds"></div>';
      if (has('needCards')) needCards(['verapdf', 'java'], $('#pdfProveNeeds'));
      return;
    }
    if (!c.files) {
      host.innerHTML = '';
      const text = 'Prove compliance runs veraPDF over every fixed PDF and reports, rule by '
        + 'rule, what still fails. It reads files only; nothing is uploaded.';
      if (has('emptyState')) {
        host.replaceChildren(emptyState(text, 'Prove compliance',
          () => job(cid, 'Prove compliance', '/prove', { profile: 'ua1' })));
      } else host.innerHTML = '<div class="empty"><p>' + esc(text) + '</p></div>';
      return;
    }
    const placeholders = (sum.needs_alt || 0) + (sum.no_picture_available || 0);
    host.innerHTML = ''
      + (st.can_prove === false ? '<div class="callout">This is the last census made on a '
        + 'computer that had veraPDF. It cannot be run again here until veraPDF and Java '
        + 'are installed.</div>' : '')
      + '<p class="pdfProveLine"><b>' + c.compliant + ' of ' + c.files + '</b> fixed PDF'
      + (c.files === 1 ? '' : 's') + ' pass ' + esc(c.profile || 'PDF/UA-1') + '. '
      + (c.noncompliant ? n1(c.noncompliant, 'file') + ' still fail' + (c.noncompliant === 1 ? 's' : '') + '.' : '')
      + '</p>'
      + (placeholders ? '<div class="callout pdfHonest"><b>A green report is not the same as '
        + 'an accessible file.</b> ' + n1(sum.needs_alt || 0, 'figure') + ' still carry a safe '
        + 'placeholder description'
        + ((sum.no_picture_available || 0) ? ', and ' + n1(sum.no_picture_available, 'figure')
          + ' cannot be described automatically because no picture of '
          + (sum.no_picture_available === 1 ? 'it' : 'them') + ' could be produced'
          : '')
        + ((sum.useless_existing_alt || 0) ? '. Another ' + n1(sum.useless_existing_alt, 'figure')
          + ' already ' + (sum.useless_existing_alt === 1 ? 'has' : 'have')
          + ' alt text that is only a file name, left exactly as the author wrote it'
          : '')
        + '. Those pass a compliance scan while telling a screen reader nothing. '
        + '<a href="' + hashFor(cid, 'review') + '">Review the descriptions</a>.</div>' : '')
      + '<div class="pdfTableWrap"><table class="pdfTable pdfCensus">'
      + '<caption>Files per rule, not occurrences: one file with a broken table can produce '
      + 'hundreds of hits of the same rule.</caption>'
      + '<thead><tr>' + ['Rule', 'Files', 'Lane', 'Kind', 'For example']
        .map(h => '<th scope="col">' + h + '</th>').join('') + '</tr></thead><tbody>'
      + ((c.rules || []).length ? c.rules.map(r => '<tr>'
        + '<th scope="row">' + esc(r.rule) + '</th>'
        + '<td class="num">' + r.files + '</td>'
        + '<td>' + Object.keys(r.lanes || {}).sort().map(k => laneOf(k)
          + '<span class="muted"> ' + r.lanes[k] + '</span>').join(' ') + '</td>'
        + '<td>' + pillOf(r.kind, r.kind === 'mechanical' ? 'v-warn' : 'v-unknown') + '</td>'
        + '<td class="muted">' + esc((r.examples || []).join(', ')) + '</td>'
        + '</tr>').join('')
        : '<tr><td colspan="5">Every fixed PDF passes. Nothing is left to fix here.</td></tr>')
      + '</tbody></table></div>'
      + '<p class="hint">Mechanical failures are the program’s to fix. Semantic ones need '
      + 'a person to decide what the content means. A source re-export means the original '
      + 'file has to be produced again, usually with its fonts embedded.</p>'
      + '<div class="pdfVerbs"><button class="btn" id="pdfProveAgain"'
      + (st.can_prove === false ? ' disabled title="Install veraPDF and Java to run this again."' : '')
      + '>Run it again</button></div>';
    const again = $('#pdfProveAgain');
    if (again && !again.disabled) {
      again.onclick = () => job(cid, 'Prove compliance', '/prove', { profile: 'ua1' });
    }
  }

  /* ---------------------------------------------------------- the upload */
  function uploadFlow(cid) {
    runJob('Upload: check first', () => api(base(cid) + '/push', { body: { apply: false } }),
      plan => showPlan(cid, plan));
  }

  function showPlan(cid, p) {
    p = p || {};
    const rows = p.rows || [];
    const held = p.held || [];
    const blocked = (p.pending_alt || []).length;
    const host = modal(''
      + '<h3>Upload the fixed PDFs?</h3>'
      + '<p class="hint">' + esc(p.sentence || '') + ' A check only. Nothing has been sent to Canvas.</p>'
      + (blocked ? '<div class="callout bad">' + n1(blocked, 'file') + ' are mid-description '
        + 'and have not been re-checked, so the upload is refused. Run Describe images again '
        + '(it finishes the check), then upload.</div>' : '')
      + unreviewedHtml(p.unreviewed)
      + (p.placeholders ? '<div class="callout">' + n1(p.placeholders, 'figure') + ' still '
        + (p.placeholders === 1 ? 'carries' : 'carry') + ' a placeholder description that no '
        + 'automated step can improve. Uploading now publishes '
        + (p.placeholders === 1 ? 'it' : 'them') + ' as ' + (p.placeholders === 1 ? 'it is' : 'they are')
        + '.</div>' : '')
      + '<ul class="applyList">' + rows.map(r => '<li class="planned"><b>' + esc(r.name) + '</b> '
        + '<span class="muted">' + esc(r.folder || '') + '</span>'
        + picturesNote(r.pictures)
        + '<span class="spacer"></span>'
        + esc(fmtSize(r.from)) + ' &rarr; ' + esc(fmtSize(r.to))
        + (r.already_pushed ? ' <span class="pill">already uploaded</span>' : '')
        + '</li>').join('') + '</ul>'
      + (held.length ? '<h4>Will not be uploaded</h4><ul class="applyList">'
        + held.map(r => '<li class="bad"><b>' + esc(r.name) + '</b> <span class="muted">'
          + esc(r.why || r.reason || 'no verified fixed copy') + '</span></li>').join('')
        + '</ul>' : '')
      + '<div class="foot"><span class="spacer"></span>'
      + '<button class="btn" id="pdfPlanClose">Cancel</button>'
      + (rows.length && !blocked ? '<button class="btn danger" id="pdfPlanGo">Upload '
        + n1(rows.length, 'file') + '</button>' : '')
      + '</div>');
    const close = host.querySelector('#pdfPlanClose');
    if (close) close.onclick = shut;
    const go = host.querySelector('#pdfPlanGo');
    if (go) go.onclick = () => {
      shut();
      runJobConfirmed('Upload the fixed PDFs',
        token => api(base(cid) + '/push', { body: { apply: true, confirm: token } }),
        res => {
          const up = (res && res.uploaded) || [];
          const bad = (res && res.failed) || [];
          setStatus('uploaded ' + up.length + (bad.length ? ', ' + bad.length + ' failed' : ''),
            bad.length ? 'err' : 'ok');
          if (res && res.state) { S.pdf.state = res.state; paint(cid, res.state, S.pdf.sub); }
        },
        { title: 'Upload these PDFs over the originals in Canvas?', verb: 'Yes, upload them' });
    };
  }

  /* Upload says, before anything is confirmed, what goes up without a
     description a person accepted: per file, drafts and nothing kept apart. */
  function picturesNote(p) {
    if (!p || (!p.drafts && !p.none)) return '';
    const bits = [];
    if (p.drafts) bits.push(n1(p.drafts, 'picture') + ' with only a draft');
    if (p.none) bits.push(p.none + ' with no description');
    return ' <span class="pdfPlanPics">' + esc(bits.join(', ')) + ': on the placeholder</span>';
  }

  function unreviewedHtml(u) {
    if (!u || (!u.drafts && !u.none)) return '';
    const files = (u.files || []).length;
    return '<div class="callout pdfUnreviewed"><p><b>'
      + (u.drafts ? n1(u.drafts, 'picture') + ' still ' + (u.drafts === 1 ? 'has' : 'have') + ' only a draft from Claude' : '')
      + (u.drafts && u.none ? ' and ' : '')
      + (u.none ? n1(u.none, 'picture') + ' ' + (u.none === 1 ? 'has' : 'have') + ' no description' : '')
      + '</b>, in ' + n1(files, 'file') + '. They go up with the safe placeholder “Graphic in this document”, '
      + 'never with Claude’s draft. Review pictures first if you want real descriptions in Canvas.</p></div>';
  }

  /* ------------------------------------------------- review, one at a time */
  function renderReview(cid, st, host) {
    if (!window.DescribeReview) {
      host.innerHTML = '<div class="callout">The review screen did not load (docs.js), so the pictures '
        + 'cannot be shown here. Nothing has been changed.</div>';
      return;
    }
    host.innerHTML = '<div class="rvHost"></div>';
    DescribeReview(host.firstElementChild, {
      key: 'pdf:' + cid,
      load: () => api(base(cid) + '/review'),
      decide: (it, body) => api(base(cid) + '/review', { body: { hash: it.hash || it.id, ...body } }),
      context: it => api(base(cid) + '/review/context?hash=' + encodeURIComponent(it.hash || it.id))
        .then(res => (res && res.page_text) || ''),
    });
  }

  /* -------------------------------------------------------- the roll back */
  function rollbackFlow(cid) {
    runJob('Roll back: check first', () => api(base(cid) + '/rollback', { body: { apply: false } }),
      p => showRollback(cid, p || {}));
  }

  function showRollback(cid, p) {
    const rows = p.rows || [];
    const suspect = p.suspect || [];
    const host = modal(''
      + '<h3>Put the original PDFs back?</h3>'
      + '<p class="hint">' + esc(p.sentence || '') + ' A check only. Nothing has been sent to Canvas.</p>'
      + (suspect.length ? '<div class="callout bad">' + n1(suspect.length, 'backed-up original')
        + ' no longer match the size Canvas recorded and will not be restored: '
        + esc(suspect.map(s => s.name).join(', '))
        + '. Run Back up only to fetch clean copies of those first.</div>' : '')
      + '<ul class="applyList">' + rows.map(r => '<li class="planned"><b>' + esc(r.name)
        + '</b> <span class="muted">' + esc(r.folder || '') + '</span>'
        + '<span class="spacer"></span>' + esc(fmtSize(r.size)) + '</li>').join('') + '</ul>'
      + '<div class="foot"><span class="spacer"></span>'
      + '<button class="btn" id="pdfRollClose">Cancel</button>'
      + (rows.length ? '<button class="btn danger" id="pdfRollGo">Restore '
        + n1(rows.length, 'file') + '</button>' : '')
      + '</div>');
    const close = host.querySelector('#pdfRollClose');
    if (close) close.onclick = shut;
    const go = host.querySelector('#pdfRollGo');
    if (go) go.onclick = () => {
      shut();
      runJobConfirmed('Put the original PDFs back',
        token => api(base(cid) + '/rollback', { body: { apply: true, confirm: token } }),
        res => {
          const back = (res && res.restored) || [];
          setStatus('restored ' + back.length, 'ok');
          if (res && res.state) { S.pdf.state = res.state; paint(cid, res.state, S.pdf.sub); }
        },
        { title: 'Put the originals back over Canvas?', verb: 'Yes, restore them' });
    };
  }

  /* ------------------------------------------------------------ register */
  Studio.a11yKinds.pdf = openPdf;
  window.openPdf = openPdf;
  if (has('registerArea')) {
    registerArea({
      id: 'pdf', label: 'PDFs', zone: 'a11y', open: openPdf,
      badge: hub => (hub && hub.pdf && hub.pdf.badge != null) ? hub.pdf.badge : null,
    });
  }
})();
