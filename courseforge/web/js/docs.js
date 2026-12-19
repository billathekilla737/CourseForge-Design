/* docs.js: the Documents part of Accessibility -- PowerPoint, Word, PDF text,
   and Office text. (PDF triage is the Problem column of the PDFs tab now.)

   a11y.js owns the area chrome (the kind tabs) and calls in here through
   Studio.a11yKinds[kind]; the same openers are registered as their own area so
   #/c/<cid>/docs/<kind> works on its own. Every kind is the shared four-step
   gateway: List, Scan, Review, Apply. Nothing reaches Canvas before step 4,
   and step 4 shows the server's own sentence, naming each file, before it
   sends. Only the ticked files are reviewed and uploaded.

   The backend (courseforge/docs/routes.py) predates the gateway component and
   speaks a slightly different dialect; docsFitGateway() below is the one place
   that translates, and it says exactly what differs. */
(function () {
  'use strict';

  window.Studio = window.Studio || {};
  const DocsStudio = window.Studio;
  DocsStudio.a11yKinds = DocsStudio.a11yKinds || {};
  S.docs = S.docs || {};

  /* Two jobs share this screen and they are not variations on each other.
     Some tabs make a file usable by a screen reader; two change the words
     inside a file and have nothing to do with accessibility. Left ungrouped,
     "Word" and "Office text" sat next to each other looking like the same
     idea twice -- which is how it read to the person who built it. So each
     kind names its job, and the first line of every screen says which job it
     is doing and which it is not. */
  const FIX = 'Fix accessibility';
  const FIND = 'Find and replace';

  const DOCS_KINDS = [
    {
      id: 'pptx', label: 'PowerPoint', one: 'deck', many: 'PowerPoint files', alt: true,
      group: FIX,
      title: 'Alt text, slide titles and table header rows inside .pptx files',
      blurb: 'Makes the PowerPoint files in this course readable by a screen reader: '
        + 'alt text, slide titles, table header rows. It never changes the wording. '
        + 'To do that, use Find and replace.',
      empty: 'Refresh the list reads the file names from Canvas. Fetch & scan downloads a '
        + 'copy of each deck and reads it for missing alt text, untitled slides and tables '
        + 'without a header row. Nothing is uploaded.',
    },
    {
      id: 'docx', label: 'Word', one: 'document', many: 'Word documents', alt: true,
      group: FIX,
      title: 'Alt text, table header rows and heading structure inside .docx files',
      blurb: 'Makes the Word files in this course readable by a screen reader: alt text, '
        + 'table header rows, real headings. It never changes the wording. To do that, '
        + 'use Find and replace.',
      empty: 'Refresh the list reads the file names from Canvas. Fetch & scan downloads a '
        + 'copy of each document and reads it for missing alt text, tables without a header '
        + 'row and paragraphs that look like headings. Nothing is uploaded.',
    },
    {
      id: 'pdf-text', label: 'in PDFs', one: 'PDF', many: 'PDF files', map: true,
      group: FIND,
      title: 'Change the words inside PDFs. Nothing to do with accessibility.',
      blurb: 'Changes the words inside PDFs: a retired name, an old course code, a dead '
        + 'link. This is not an accessibility fix. For tagging, OCR and alt text, use '
        + 'PDFs under Fix accessibility.',
      empty: 'Type what to look for, then Fetch & scan reads every page of every PDF for it. '
        + 'Nothing is uploaded, and nothing is replaced until you write the replacement yourself.',
    },
    {
      id: 'office-text', label: 'in Office files', one: 'file', many: 'Office files', map: true,
      group: FIND,
      title: 'The same find and replace inside .docx, .pptx and .xlsx. '
        + 'Nothing to do with accessibility.',
      blurb: 'The same find and replace, inside .docx, .pptx and .xlsx. This is not an '
        + 'accessibility fix. For alt text and headings, use Word or PowerPoint under '
        + 'Fix accessibility.',
      empty: 'Type what to look for, then Fetch & scan reads the text of every Office file '
        + 'for it. Nothing is uploaded, and nothing is replaced until you write the '
        + 'replacement yourself.',
    },
  ];
  const docsKindOf = id => DOCS_KINDS.find(k => k.id === id) || null;
  const docsBase = (cid, kindId) => '/a11y/' + encodeURIComponent(cid) + '/' + kindId;
  const docsMem = kindId => (S.docs[kindId] = S.docs[kindId] || {});
  /* Open in Canvas: <Canvas address>/courses/<cid>/files/<file id>. An old
     file that was replaced in Canvas opens the new file when the row names
     it, otherwise the original (now hidden) one. */
  const docsCanvasId = it => (it && it.state === 'replaced' && (it.new_id || it.new_file_id))
    || (it && it.id);
  function docsCanvasLink(courseId, it) {
    if (typeof canvasUrl !== 'function' || typeof canvasLink !== 'function' || !it) return '';
    const href = canvasUrl(courseId, 'files', docsCanvasId(it));
    return href ? '<span class="muted"> · </span>' + canvasLink(href, it.name || '') : '';
  }
  const docsClamp = (text, n) => {
    const s = String(text == null ? '' : text);
    return s.length > n ? s.slice(0, n - 1) + '…' : s;
  };

  /* ------------------------------------------------------------- the area */
  /* a11y.js already paints the head and the kind tabs, so arriving through it
     only needs the body. Arriving straight on #/c/<cid>/docs/<kind> borrows
     a11y.js's chrome when it is loaded, and paints a plain head when it is
     not, so the area is never a blank screen. */
  async function openDocs(courseId, rest) {
    rest = Array.isArray(rest) ? rest : [];
    // PDF triage is now the PDFs tab's Problem column and worst-first sort.
    if (rest[0] === 'triage') { location.replace('#/c/' + courseId + '/a11y/pdf'); return; }
    const kindId = docsKindOf(rest[0]) ? rest[0] : 'pptx';
    if (typeof openA11y === 'function') {
      return openA11y(courseId, [kindId].concat(rest.slice(1)));
    }
    showView('area');
    await courseCrumbs(courseId, [{ label: 'Documents' }]);
    $('#headerActions').innerHTML = '';
    areaHead('Documents', 'Fetch, scan, fix, verify, upload. The originals are kept here.');
    areaTabs(DOCS_KINDS.map(k => ({ id: k.id, label: k.label, group: k.group, title: k.title })), kindId,
      id => { location.hash = '#/c/' + courseId + '/docs/' + id; });
    return docsOpenKind(courseId, kindId, rest.slice(1));
  }

  /* ------------------------------------------------------------ one kind */
  function docsOpenKind(courseId, kindId, rest) {
    const kind = docsKindOf(kindId);
    const host = $('#areaBody');
    if (!host) return;
    if (!kind) { host.innerHTML = ''; host.appendChild(emptyState('No such document kind.')); return; }
    const mem = docsMem(kindId);
    mem.courseId = String(courseId);
    mem.rest = rest || [];
    mem.stepped = false;

    mem.noteKey = undefined;
    host.innerHTML = `<p class="docsBlurb">${esc(kind.blurb)}</p>
      <div class="docsVerbs" id="docsVerbs"></div>
      <div id="docsFetchNote"></div>
      <div id="docsPictures"></div>
      <div id="docsGw"></div>`;
    docsEnsureTab(courseId, kindId);
    docsRenderVerbs(courseId, kind);
    if (kind.alt && (mem.pictures || (rest && rest[0] === 'review'))) docsPictures(courseId, kind, true);

    if (typeof renderGateway !== 'function') {
      $('#docsGw').innerHTML = '<div class="callout bad">The shared gateway component '
        + '(components.js) did not load, so the steps cannot be shown. Nothing has been '
        + 'changed.</div>';
      return;
    }
    const gw = renderGateway($('#docsGw'), {
      kind: kindId,
      courseId: String(courseId),
      label: kind.many,
      listLabel: 'Refresh file list',
      pollMs: 4000,
      endpoints: {
        state: docsBase(courseId, kindId) + '/state',
        list: docsBase(courseId, kindId) + '/list',
        fetch: docsBase(courseId, kindId) + '/fetch',
        describe: kind.alt ? docsBase(courseId, kindId) + '/describe' : null,
        // '/fixes' on this backend saves one person's edits for one file; it is
        // not the component's "compute the fixes" call. docsFitGateway rewires
        // the button instead of pointing at it.
        fixes: null,
        push: docsBase(courseId, kindId) + '/push',
      },
      listColumns: docsColumns(kind),
      // Worst first, as on PDFs: the point of the list is where to start.
      defaultSort: kind.alt ? 'issues' : 'canvas',
      // Upload counts what the server would actually send: fetched, scanned,
      // not an old format, with a fix saved, and not already uploaded as is.
      canApply: docsCanUpload,
      notReady: 'None of the ticked files has a fix to upload yet. Scan them, then make or '
        + 'accept fixes here in Review.',
      reviewRenderer: (rhost, state) => docsReview(rhost, state, courseId, kind),
      confirmTitle: kind.report ? 'Nothing is ever uploaded from here'
        : 'Upload the fixed ' + kind.many + ' over the originals?',
      describeLabel: 'Describe images with Claude',
    });
    mem.gw = gw;
    docsFitGateway($('#docsGw'), courseId, kind, gw);
  }

  /* If a kind is ever opened that the strip a11y.js painted does not carry,
     a person would see no tab held down at all. Take the tabs that are
     already up, add the one that is missing, and keep every other tab
     pointing where it pointed before. */
  function docsEnsureTab(courseId, kindId) {
    const host = $('#areaTabs');
    if (!host) return;
    const tabs = [...host.querySelectorAll('.subTab')].map(b => ({
      id: b.dataset.tab, label: b.textContent.trim(),
    })).filter(t => t.id);
    if (!tabs.length) return;                    // nobody painted tabs: nothing to line up with
    if (host.querySelector('.subTab[aria-selected="true"][data-tab="' + CSS.escape(kindId) + '"]')) return;
    if (!tabs.some(t => t.id === kindId)) {
      tabs.push({ id: kindId, label: (docsKindOf(kindId) || {}).label || kindId });
    }
    areaTabs(tabs, kindId, id => {
      const owner = typeof openA11y !== 'function' ? 'docs' : 'a11y';
      location.hash = '#/c/' + courseId + '/' + owner + '/' + id;
    });
  }

  // What the server's push would actually send: fetched, scanned, not an old
  // format, with a fix saved, and not already uploaded as it stands.
  const docsCanUpload = it => !!it.scanned && !!it.has_fixes
    && !['unsupported', 'pushed', 'replaced'].includes(it.state);
  const DOCS_PROBLEM_PILL = { 3: 'v-fail', 2: 'v-warn', 1: 'v-unknown', 0: 'v-pass' };
  function docsProblem(it) {
    const p = it.problem;
    if (!p) return '<span class="muted">not scanned yet</span>';
    // The finding is about the original. Once the file is fixed the cell says
    // so first, and keeps what was wrong under it as history.
    if (p.fixed) {
      return pill(p.fixed === 'canvas' ? 'Fixed in Canvas' : 'Fixed here', 'v-pass')
        + (p.now ? `<span class="muted docsWhy">${esc(p.now)}</span>` : '')
        + `<span class="muted docsWhy">The original had: ${esc(p.why || p.label)}</span>`;
    }
    return pill(p.label, DOCS_PROBLEM_PILL[p.severity] || 'v-unknown')
      + (p.why ? `<span class="muted docsWhy">${esc(p.why)}</span>` : '')
      + (p.now ? `<span class="docsWhy docsNow">${esc(p.now)}</span>` : '');
  }

  /* The list table. The component's default columns read `kind`/`type`, which
     these rows do not carry; these read what the rows actually have. */
  function docsColumns(kind) {
    const cols = [
      { label: 'Name', key: 'name', render: it => `<b>${esc(it.name || it.id)}</b>`
        + (it.folder ? `<span class="muted"> · ${esc(it.folder)}</span>` : '')
        + docsCanvasLink(docsMem(kind.id).courseId, it) },
      // What is wrong with the original, worst finding as the label and the
      // whole list under it; the server builds it from the scan.
      ...(kind.alt ? [{ label: 'Problem', key: 'problem', render: it => docsProblem(it) }] : []),
      { label: 'Type', key: 'ext', render: it => esc((it.ext || '').replace(/^\./, '') || '—') },
      { label: 'Size', key: 'size', render: it => `<span class="num">${esc(fmtBytes(it.size))}</span>` },
      { label: 'Modified', key: 'modified', render: it => `<span class="muted">${esc(fmtDate(it.modified) || '')}</span>` },
    ];
    if (kind.alt) {
      // Three counts kept apart: Claude's drafts nobody has reviewed, pictures
      // with nothing at all, and pictures a person has settled.
      cols.push({ label: 'Alt text', key: 'alt_todo', render: it => {
        const bits = [];
        if (it.alt_drafts) bits.push(pill(it.alt_drafts + (it.alt_drafts === 1 ? ' draft' : ' drafts') + ' to review', 'v-warn'));
        if (it.alt_missing) bits.push(pill(it.alt_missing + ' with no description', 'v-fail'));
        if (it.alt_done) bits.push(pill(it.alt_done + ' described', 'ok'));
        if (bits.length) return bits.join(' ');
        if (it.alt_todo) return pill(it.alt_todo + ' still to describe', 'warn');
        return it.images ? pill('all have alt text', 'ok') : '<span class="muted">no pictures</span>';
      } });
    } else if (kind.map) {
      cols.push({ label: 'Matches', key: 'hits', render: it => (it.hits
        ? esc(it.hits + ' on ' + (it.pages || '?') + ' pages')
        : '<span class="muted">none</span>') });
    } else {
      cols.push({ label: 'Class', key: 'cls', render: it => (it.cls
        ? pill(it.cls, 'tri-' + esc(it.cls).replace(/[^a-z]+/g, '-'))
        : '<span class="muted">not scanned</span>') });
    }
    cols.push({ label: 'State', key: 'state', render: it => statePill(it.state) });
    return cols;
  }

  /* ------------------------------------------------------------- the verbs */
  function docsRenderVerbs(courseId, kind) {
    const host = $('#docsVerbs');
    if (!host) return;
    const mem = docsMem(kind.id);
    let html = '';
    if (kind.map) {
      html += `<label class="docsPat"><span>Look for</span>
        <input type="search" id="docsPattern" value="${esc(mem.pattern || '')}"
          placeholder="a course code, a name, a regular expression"
          aria-describedby="docsPatHint"></label>
        <button class="btn" id="docsPatGo" type="button">Scan with this</button>
        <span class="hint" id="docsPatHint">Read-only: it searches the copies on this computer.</span>`;
    }
    if (kind.alt) {
      html += `<button class="btn" id="docsReviewBtn" type="button" aria-expanded="${!!mem.pictures}"
        aria-controls="docsPictures">Review picture descriptions<span class="docsReviewN"></span></button>
        <span class="hint">Claude’s descriptions are drafts until you accept them, one picture at a time.</span>`;
    }
    if (!kind.report) {
      html += `<span class="spacer"></span>
        <button class="btn danger" id="docsRestore" type="button"
        title="Upload the kept originals back over the fixed files. You are asked first.">Put the originals back</button>`;
    }
    host.innerHTML = html;                       // report-only kinds have no verbs at all

    const go = $('#docsPatGo');
    if (go) {
      const input = $('#docsPattern');
      const run = () => {
        const pattern = (input.value || '').trim();
        if (!pattern) { setStatus('type what to look for first', 'err'); input.focus(); return; }
        mem.pattern = pattern;
        runJob('Scanning for “' + docsClamp(pattern, 40) + '”',
          () => api(docsBase(courseId, kind.id) + '/pattern', { body: { pattern } }),
          () => { setStatus('scanned; nothing was changed', 'ok'); docsRefresh(courseId, kind.id); },
          { autoClose: true });
      };
      go.onclick = run;
      input.onkeydown = ev => { if (ev.key === 'Enter') { ev.preventDefault(); run(); } };
    }
    const rv = $('#docsReviewBtn');
    if (rv) rv.onclick = () => docsPictures(courseId, kind, !docsMem(kind.id).pictures, true);
    const restore = $('#docsRestore');
    if (restore) {
      restore.onclick = () => runJobConfirmed('Putting the original ' + kind.many + ' back',
        token => api(docsBase(courseId, kind.id) + '/restore', { body: { confirm: token } }),
        res => {
          const n = ((res && res.restored) || []).length;
          setStatus(n ? n + ' original file(s) put back' : 'there was nothing to put back', n ? 'ok' : 'err');
          docsRefresh(courseId, kind.id);
        },
        { title: 'Put the originals back in Canvas?', verb: 'Yes, put them back' });
    }
  }

  /* Never location.reload(), and never a second gateway on the same screen:
     the one that is up re-reads the state. */
  function docsRefresh(courseId, kindId) {
    const mem = docsMem(kindId);
    if (mem.gw && typeof mem.gw.refresh === 'function') mem.gw.refresh();
  }

  /* ----------------------------------------------------- the review panes */
  /* Why a ticked file is not in the review. "No files have been scanned yet"
     was technically true for an old .ppt nobody can scan, and said nothing
     about what to do with it. Each reason names the files and the next step. */
  function docsReviewGaps(kind, old, waiting) {
    const names = list => list.slice(0, 3).map(r => r.name).join(', ')
      + (list.length > 3 ? ' and ' + (list.length - 3) + ' more' : '');
    const are = n => (n === 1 ? ' is ' : ' are ');
    const bits = [];
    if (old.length) {
      // Old formats are converted by Fetch & scan; what is left here is the
      // ones that could not be, and the converter's own reason.
      const modern = kind.id === 'pptx' ? '.pptx' : '.docx';
      const why = (old.find(r => r.convert_error) || {}).convert_error;
      bits.push(`<p><b>${old.length}${old.length === 1 ? ' old-format file' : ' old-format files'} `
        + `could not be converted</b> (${esc(names(old))}). `
        + (why ? esc(why) : `Open ${old.length === 1 ? 'it' : 'each one'} in ${esc(kind.label)}, `
          + `save as ${modern}, and upload that copy to Canvas.`) + '</p>');
    }
    if (waiting.length) {
      bits.push(`<p><b>${waiting.length}${are(waiting.length)}not scanned yet</b> (${esc(names(waiting))}). `
        + 'Go back to <b>Scan</b> and click <b>Fetch &amp; scan</b>. Nothing is uploaded.</p>');
    }
    return bits.length ? `<div class="callout docsGaps">${bits.join('')}</div>` : '';
  }

  function docsReview(host, state, courseId, kind) {
    const rows = (state && state.items) || [];
    // An old .ppt or .doc can carry a report that only says it is unsupported;
    // that is not something to review.
    const old = rows.filter(r => r.state === 'unsupported');
    const waiting = rows.filter(r => r.state !== 'unsupported' && !r.scanned);
    const ready = rows.filter(r => r.scanned && r.state !== 'unsupported');
    const gaps = docsReviewGaps(kind, old, waiting);
    if (!ready.length) {
      host.innerHTML = gaps || '';
      if (!gaps) host.replaceChildren(emptyState('No ' + kind.many + ' have been scanned yet. Fetch & scan '
        + 'downloads a copy of each one and reads it; nothing is uploaded.'));
      return;
    }
    const mem = docsMem(kind.id);
    if (!ready.some(r => String(r.id) === String(mem.file))) mem.file = String(ready[0].id);
    host.innerHTML = `${gaps}<div class="docsPick">
        <label for="docsFile">File</label>
        <select id="docsFile">${ready.map(r => `<option value="${esc(r.id)}"
          ${String(r.id) === String(mem.file) ? 'selected' : ''}>${esc(r.name)}${
          r.folder ? ' — ' + esc(r.folder) : ''}</option>`).join('')}</select>
        <span class="hint">${esc(ready.length)} scanned of ${esc(rows.length)}. Edits save as you
          make them, on this computer only.</span>
      </div>
      <div id="docsOne" class="docsOne"><p class="muted">Reading the scan…</p></div>`;
    $('#docsFile').onchange = ev => {
      mem.file = ev.target.value;
      docsLoadFile(courseId, kind);
    };
    docsLoadFile(courseId, kind);
  }

  async function docsLoadFile(courseId, kind) {
    const mem = docsMem(kind.id);
    const fid = mem.file;
    const host = $('#docsOne');
    if (!host || !fid) return;
    let report;
    try {
      report = await api(docsBase(courseId, kind.id) + '/file/' + encodeURIComponent(fid) + '/report');
    } catch (err) {
      host.innerHTML = `<div class="callout bad">Could not read the scan for that file: ${esc(firstLine(err.message))}</div>`;
      return;
    }
    if (String(mem.file) !== String(fid) || !host.isConnected) return;   // moved on while it loaded
    mem.report = report;
    const headRow = report.row || ((mem.gw && mem.gw.state && mem.gw.state.items) || [])
      .find(r => String(r.id) === String(fid)) || { id: fid };
    const fileHead = docsCanvasLink(courseId, headRow)
      ? `<p class="docsFileHead"><b>${esc(headRow.name || '')}</b>${docsCanvasLink(courseId, headRow)}</p>` : '';
    if (!kind.alt) {
      docsMapPane(host, courseId, kind, fid, report);
      if (fileHead) host.insertAdjacentHTML('afterbegin', fileHead);
      return;
    }
    host.innerHTML = fileHead + docsConvertNote(report.row || {}, kind)
      + docsViewShell(kind, mem, report.row || {}) + '<div id="docsFixesPane"></div>';
    docsWireView(host, courseId, kind, fid);
    docsAltPane($('#docsFixesPane'), courseId, kind, fid, report);
  }

  /* ------------------------------------------------- the in-app viewer */
  /* Page through the file here rather than opening PowerPoint or Word. The
     original is the copy downloaded from Canvas (for an old .ppt or .doc, the
     copy converted from it); "With your fixes" builds the fixed copy on this
     computer first and shows exactly what Upload would send. */
  /* A converted old file: say what Upload will do with it before anyone
     presses it, in the same words the confirmation will use. */
  function docsConvertNote(row, kind) {
    if (!row.converted) return '';
    if (row.state === 'replaced') {
      return `<div class="callout docsConvert"><p><b>Replaced in Canvas.</b> ${esc(row.new_name || '')}
        is in Canvas in place of ${esc(row.name)}, and the old file is hidden. Put the originals
        back undoes it.</p></div>`;
    }
    return `<div class="callout docsConvert"><p><b>Converted from ${esc(row.ext)} on this computer.</b>
      Upload puts <b>${esc(row.new_name || '')}</b> in Canvas in place of ${esc(row.name)}: every link
      in pages, assignments, discussions, quizzes and the syllabus, and every module item that opens
      the old file, is pointed at the new one, and the old file is hidden, not deleted. You are asked
      first, and Put the originals back undoes it.</p></div>`;
  }

  function docsViewShell(kind, mem, row) {
    const which = mem.view || 'source';
    const asIs = row && row.converted ? 'As converted' : 'As it is now';
    return `<details class="docsView"${mem.viewOpen ? ' open' : ''}>
        <summary>View the ${esc(kind.one)}</summary>
        <div class="docsViewBar" role="group" aria-label="Which copy to show">
          <button type="button" class="chip" data-view="source" aria-pressed="${which === 'source'}">${esc(asIs)}</button>
          <button type="button" class="chip" data-view="fixed" aria-pressed="${which === 'fixed'}">With your fixes</button>
          <span class="hint docsViewNote" role="status"></span>
        </div>
        <div class="docsViewHost" tabindex="0" aria-label="The ${esc(kind.one)}, drawn here"></div>
        <p class="hint docsViewCaveat">Drawn here, close to how ${esc(kind.label)} shows it; unusual
          fonts and animations can look different. Nothing is uploaded.</p>
      </details>`;
  }

  function docsWireView(host, courseId, kind, fid) {
    const mem = docsMem(kind.id);
    const box = host.querySelector('.docsView');
    const view = host.querySelector('.docsViewHost');
    const note = host.querySelector('.docsViewNote');
    if (!box || !view) return;
    const url = which => '/api' + docsBase(courseId, kind.id) + '/file/' + encodeURIComponent(fid)
      + '/view?which=' + which + '&t=' + Date.now();
    const say = (text, bad) => { note.textContent = text; note.classList.toggle('bad', !!bad); };
    const show = async which => {
      mem.view = which;
      box.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === which)));
      if (typeof window.OfficeView !== 'object') { say('The viewer did not load.', true); return; }
      try {
        if (which === 'fixed') {
          say('Building the fixed copy here…');
          const res = await api(docsBase(courseId, kind.id) + '/file/' + encodeURIComponent(fid) + '/prepare', { body: {} });
          if (!res.has_fixed) {
            say('The fixed copy did not pass its check: ' + ((res.problems || []).join('; ') || 'no reason given'), true);
            OfficeView.dispose(view); view.replaceChildren();
            return;
          }
        }
        say('Opening…');
        const n = await OfficeView.mount(view, url(which), kind.id);
        if (String(docsMem(kind.id).file) !== String(fid)) return;
        const unit = kind.id === 'pptx' ? 'slide' : 'page';
        say((which === 'fixed' ? 'With your fixes · ' : '') + n + ' ' + unit + (n === 1 ? '' : 's'));
      } catch (err) {
        say('Could not show it: ' + firstLine(err.message), true);
      }
    };
    box.addEventListener('toggle', () => {
      mem.viewOpen = box.open;
      if (box.open && !view.childElementCount) show(mem.view || 'source');
      if (!box.open && window.OfficeView) OfficeView.dispose(view);
    });
    box.querySelectorAll('[data-view]').forEach(b => { b.onclick = () => show(b.dataset.view); });
    if (box.open) show(mem.view || 'source');
    onLeave(() => { if (window.OfficeView) OfficeView.dispose(view); });
  }

  /* --------------------------------------------- pptx and docx: the fixes */
  /* Who wrote it, as the grid's pill says it. A draft from Claude is named as
     a draft: it is shown so it can be read and changed, and it goes into the
     file only once it is accepted on the review screen (or changed here,
     which makes the words a person's). */
  const DOCS_SOURCE = { human: 'you', accepted: 'Accepted by a person',
    model: 'Claude’s draft, not accepted', claude: 'Claude’s draft, not accepted' };

  function docsAltPane(host, courseId, kind, fid, report) {
    const fixes = report.fixes || {};
    const sources = fixes.sources || {};
    /* What this file's fixes now are, as the controls see them. Titles,
       headings and the header-row tick are sent whole. Picture descriptions
       are sent ONLY for the pictures a person changed here: this pane may
       have been loaded while a picture was a draft, and sending every picture
       back would put Claude's draft over what was decided since on the review
       screen or in the Visit. The server merges key by key. */
    const edit = {
      alts: { ...(fixes.alts || {}) },
      titles: { ...(fixes.titles || {}) },
      headings: { ...(fixes.headings || {}) },
      table_headers: fixes.table_headers !== false,
    };
    const alts = edit.alts;
    let changed = {};

    const save = docsDebounce(() => {
      const send = changed;
      changed = {};
      const body = { titles: edit.titles, headings: edit.headings,
        table_headers: edit.table_headers, alts: send };
      api(docsBase(courseId, kind.id) + '/fixes', { body: { file_id: fid, fixes: body } })
        .then(() => setStatus('saved here; nothing is uploaded', 'ok'))
        .catch(err => {
          changed = { ...send, ...changed };       // try those again with the next save
          setStatus('could not save: ' + firstLine(err.message), 'err');
        });
    }, 450);

    const images = (report.images || []).map(im => ({
      key: im.key,
      picture: im.has_picture
        ? '/api' + docsBase(courseId, kind.id) + '/picture?file=' + encodeURIComponent(fid)
          + '&hash=' + encodeURIComponent(im.hash || '') + '&key=' + encodeURIComponent(im.key)
        : '',
      noPicture: !im.has_picture,
      kind: im.slide ? 'slide image' : 'image',
      page: im.slide || null,
      file: im.name || '',
      context: im.slide_context || '',
      alt: alts[im.key] != null ? alts[im.key] : (im.current_alt || ''),
      decorative: alts[im.key] === '' ? true : !!im.decorative,
      source: alts[im.key] != null ? (DOCS_SOURCE[sources[im.key]] || 'you')
        : (im.current_alt ? 'file' : 'none'),
    }));

    const drafts = (report.images || []).filter(im => im.review_state === 'draft' || im.review_state === 'skipped').length;
    host.innerHTML = `${drafts ? `<div class="callout docsDraftNote"><p><b>${drafts}
        ${drafts === 1 ? 'description in this file is a draft' : 'descriptions in this file are drafts'} from Claude.</b>
        A draft is not put in the file until a person accepts it. Use <b>Review picture descriptions</b> above to
        go through them one at a time; changing the words here also makes them yours.</p></div>` : ''}
      <div id="docsAlt"></div><div id="docsOther"></div>`;
    AltGrid($('#docsAlt'), images, {
      title: report.meta && report.meta.display_name,
      onChange: (item, patch) => {
        if ('decorative' in patch) alts[item.key] = patch.decorative ? '' : (item.alt || '');
        else alts[item.key] = item.alt || '';
        changed[item.key] = alts[item.key];
        save();
      },
    });
    docsOtherFixes($('#docsOther'), kind, report, edit, save);
  }

  /* The fixes that are not alt text: slide titles, header rows, and the
     appearance changes that are opt-in because they move things on the page. */
  function docsOtherFixes(host, kind, report, edit, save) {
    const untitled = report.report && report.report.untitled || [];
    const tables = ((report.report && report.report.tables) || []).filter(t => !t.header_row);
    const faux = (report.report && report.report.faux_heading_candidates) || [];
    if (!untitled.length && !tables.length && !faux.length) {
      host.innerHTML = '<p class="muted docsNone">Nothing else to fix in this file: every '
        + 'slide or section has a title and every table has a header row.</p>';
      return;
    }
    const rows = [];
    untitled.forEach(u => rows.push(`<tr>
      <th scope="row">Slide title</th>
      <td><span class="muted">slide ${esc(u.slide)}</span>
        ${u.existing_text ? `<div class="docsCtx">${esc(docsClamp(u.existing_text, 90))}</div>` : ''}</td>
      <td><label class="srOnly" for="docsT${esc(u.slide)}">Title for slide ${esc(u.slide)}</label>
        <input id="docsT${esc(u.slide)}" type="text" data-title="${esc(u.slide)}"
          value="${esc(edit.titles[String(u.slide)] || '')}"
          placeholder="What this slide is about, in a few words"></td></tr>`));
    faux.forEach(f => rows.push(`<tr>
      <th scope="row">Heading</th>
      <td><div class="docsCtx">${esc(docsClamp(f.text, 90))}</div>
        <span class="muted">paragraph ${esc(f.index)} — looks like a heading, is styled as body text</span></td>
      <td><label class="tick"><input type="checkbox" data-head="${esc(f.index)}"
        ${edit.headings[String(f.index)] ? 'checked' : ''}> Make it a real heading (H3)</label>
        <div class="muted">This changes how the page looks.</div></td></tr>`));
    if (tables.length) {
      rows.push(`<tr><th scope="row">Table header rows</th>
        <td>${tables.map(t => `<div class="docsCtx">${esc(t.slide ? 'slide ' + t.slide : 'table ' + ((t.index || 0) + 1))}
          — ${esc(t.rows)} rows × ${esc(t.cols)} columns</div>`).join('')}</td>
        <td><label class="tick"><input type="checkbox" id="docsTh" ${edit.table_headers ? 'checked' : ''}>
          Mark the first row as the header row</label>
          <div class="muted">Screen readers read it back with every cell.</div></td></tr>`);
    }
    host.innerHTML = `<h3 class="gwH">Other fixes in this file</h3>
      <div class="gwTableWrap"><table class="gwTable">
        <caption class="srOnly">Fixes other than alt text, for this file</caption>
        <thead><tr><th scope="col">What</th><th scope="col">Where</th><th scope="col">Fix</th></tr></thead>
        <tbody>${rows.join('')}</tbody></table></div>
      <p class="muted gwNote">Saved on this computer as you type. Nothing is uploaded until
        the last step, and that step asks first.</p>`;

    host.querySelectorAll('[data-title]').forEach(input => {
      input.oninput = () => { edit.titles[input.dataset.title] = input.value; save(); };
    });
    host.querySelectorAll('[data-head]').forEach(cb => {
      cb.onchange = () => {
        if (cb.checked) edit.headings[cb.dataset.head] = 3; else delete edit.headings[cb.dataset.head];
        save();
      };
    });
    const th = host.querySelector('#docsTh');
    if (th) th.onchange = () => { edit.table_headers = th.checked; save(); };
  }

  /* ------------------------------------------- pdf-text and office-text */
  function docsMapPane(host, courseId, kind, fid, report) {
    const scan = report.report || {};
    const fixes = report.fixes || {};
    const map = Array.isArray(fixes.map) ? fixes.map.slice() : [];
    const hazards = (report.row && report.row.hazards) || [];
    const hits = scan.hits || [];
    const byTerm = new Map();
    hits.forEach(h => {
      const term = h.term || '';
      const seen = byTerm.get(term) || { term, count: 0, pages: [], context: h.context || '' };
      seen.count += 1;
      if (seen.pages.length < 6 && seen.pages.indexOf(h.page) < 0) seen.pages.push(h.page);
      byTerm.set(term, seen);
    });
    const terms = [...byTerm.values()];
    const replacementFor = term => {
      const found = map.find(m => m.find === term);
      return found ? (found.replace || '') : '';
    };

    const save = docsDebounce(() => {
      api(docsBase(courseId, kind.id) + '/fixes', { body: { file_id: fid, fixes: { map } } })
        .then(() => setStatus('saved here; nothing is uploaded', 'ok'))
        .catch(err => setStatus('could not save: ' + firstLine(err.message), 'err'));
    }, 450);

    const legacy = scan.unsupported || (report.row && report.row.state === 'unsupported');
    host.innerHTML = `
      ${hazards.length || legacy ? `<div class="callout bad">
        <b>Read this before you replace anything in this file.</b>
        <ul class="docsHaz">${hazards.map(h => `<li>${esc(h)}</li>`).join('')}
        ${legacy ? '<li>This is a legacy .doc/.ppt/.xls file. It cannot be edited here: save it '
          + 'as .docx, .pptx or .xlsx in Office first, then scan again.</li>' : ''}</ul></div>` : ''}
      ${terms.length ? `<div class="gwTableWrap"><table class="gwTable">
        <caption class="srOnly">Every match in this file, and what to put in its place</caption>
        <thead><tr><th scope="col">Found</th><th scope="col">Where</th>
          <th scope="col">In context</th><th scope="col">Replace with</th></tr></thead>
        <tbody>${terms.map((t, i) => `<tr>
          <th scope="row"><code>${esc(t.term)}</code></th>
          <td class="muted">${esc(t.count)} time${t.count === 1 ? '' : 's'}${
            t.pages.length ? ' · p' + t.pages.map(p => esc(p)).join(', ') : ''}</td>
          <td class="docsCtx">${esc(docsClamp(t.context, 110))}</td>
          <td><label class="srOnly" for="docsR${i}">Replacement for ${esc(t.term)}</label>
            <input id="docsR${i}" type="text" data-find="${esc(t.term)}"
              value="${esc(replacementFor(t.term))}"
              placeholder="leave blank to leave it alone"></td></tr>`).join('')}
        </tbody></table></div>`
        : '<div class="empty"><p>No matches in this file for the current pattern. Change the '
          + 'pattern above and scan again; nothing is uploaded either way.</p></div>'}
      <p class="muted gwNote">A replacement is saved on this computer as you type. The file in
        Canvas is untouched until the last step, and that step asks first.</p>`;

    host.querySelectorAll('[data-find]').forEach(input => {
      input.oninput = () => {
        const find = input.dataset.find;
        const at = map.findIndex(m => m.find === find);
        const value = input.value;
        if (!value) { if (at >= 0) map.splice(at, 1); }
        else if (at >= 0) map[at] = { find, replace: value };
        else map.push({ find, replace: value });
        save();
      };
    });
  }

  /* ------------------------------------------------------- the translator */
  /* Three things the Documents backend says differently from what the gateway
     component expects. Rather than paraphrasing the server anywhere else, the
     difference is handled here, once, in the open:

       1. `state.summary` is a counts object, not a sentence. The component
          prints it straight into the foot, which reads "[object Object]".
       2. `POST .../fixes` saves one file's edits and needs a file_id; it is not
          the component's "compute the fixes" step. Scanning already computed
          them, so the button only has to move to Review.
       3. Upload is the server's push with the ticked file ids. There is no
          separate dry run: the push runs every check itself, and its confirm
          sentence names each file it would upload before anything is sent.

     A report-only kind (none is shown on screen now) gets Upload disabled
     with a sentence saying why. */
  function docsFitGateway(host, courseId, kind, gw) {
    const root = host && host.querySelector('.gw');
    if (!root || !gw) return;
    const mem = docsMem(kind.id);
    const summaryNode = root.querySelector('.gwSummary');

    const sentence = () => {
      const c = (gw.state && gw.state.summary) || null;
      if (!c || typeof c !== 'object') return '';
      const bits = [c.files + ' ' + (c.files === 1 ? kind.one : kind.many)];
      if (c.fetched != null) bits.push(c.fetched + ' fetched');
      if (kind.alt && c.alt_drafts) bits.push(c.alt_drafts + (c.alt_drafts === 1 ? ' draft' : ' drafts') + ' to review');
      if (kind.alt && c.alt_missing) bits.push(c.alt_missing + (c.alt_missing === 1 ? ' picture' : ' pictures') + ' with no description');
      if (kind.alt && c.alt_todo && c.alt_drafts == null) bits.push(c.alt_todo + ' still need a description');
      if (kind.alt && c.alt_done) bits.push(c.alt_done + ' described');
      if (kind.map && c.hits) bits.push(c.hits + ' matches');
      if (c.verified) bits.push(c.verified + ' verified, not yet uploaded');
      if (c.failed) bits.push(c.failed + ' failed verify and will not be uploaded');
      if (c.pushed) bits.push(c.pushed + ' uploaded');
      if (c.unsupported) bits.push(c.unsupported + ' in a legacy format');
      return bits.join(' · ');
    };

    // Ticked old-format files are replaced rather than overwritten, and the
    // question says so: "over the originals" was not true for them.
    const replacing = () => {
      const ticked = new Set(gw.picked.map(String));
      return ((gw.state && gw.state.items) || []).some(it => ticked.has(String(it.id)) && it.converted);
    };
    const apply = () => {
      const swap = replacing();
      runJobConfirmed(swap ? 'Uploading and replacing' : 'Uploading the fixed ' + kind.many,
        token => api(docsBase(courseId, kind.id) + '/push',
          { body: { apply: true, confirm: token, keys: gw.picked } }),
        res => {
          const n = ((res && res.uploaded) || []).length;
          setStatus(n ? n + ' file(s) sent to Canvas' : 'nothing was uploaded', n ? 'ok' : 'err');
          announce(n + ' file(s) sent to Canvas');
          gw.goto(4);
          gw.refresh();
        },
        { title: swap ? 'Replace the old files in Canvas?'
          : 'Upload the fixed ' + kind.many + ' over the originals?',
          verb: swap ? 'Yes, replace them' : 'Yes, upload them' });
    };

    /* What the last Fetch and scan could not do. The server keeps it
       (state.last_fetch), so it survives the poll and a reload: which files,
       grouped by why, and a button that fetches only those again. */
    const retry = o => {
      const ids = o.list_failed ? [] : (o.retry_ids || []);
      const n = ids.length;
      runJob(n ? 'Trying the ' + n + ' again' : 'Fetching and scanning again',
        () => api(docsBase(courseId, kind.id) + '/fetch', { body: n ? { file_ids: ids } : {} }),
        res => {
          const out = (res && res.outcome) || {};
          setStatus(firstLine(out.headline || 'fetched'), out.ok ? 'ok' : 'err');
          if (out.ok) announce(out.headline || 'Fetched');
          gw.refresh();
        });
    };
    const paintNote = () => {
      const box = document.getElementById('docsFetchNote');
      if (!box || !gw.state) return;
      const o = gw.state.last_fetch || null;
      const key = o ? [o.at, o.failed, o.list_failed ? 1 : 0].join('|') : '';
      if (box.dataset.key === key) return;
      const fresh = mem.noteKey !== undefined && mem.noteKey !== key;
      mem.noteKey = key;
      box.dataset.key = key;
      box.innerHTML = docsFetchNoteHtml(o);
      const b = box.querySelector('[data-fetch-retry]');
      if (b) b.onclick = () => retry(o);
      if (fresh && o && !o.ok) announce(o.headline + (o.all_network ? ' ' + o.network_sentence : ''));
    };

    const polish = () => {
      paintNote();
      /* The state here carries no step, so the gateway would open at List
         every time even when the scanning is long done. Once, on the first
         state that arrives, pick up where the work actually is. */
      if (!mem.stepped && gw.state && (gw.state.items || []).length) {
        mem.stepped = true;
        const rows = gw.state.items;
        // Back to the scanned list rather than straight into Review: Review
        // shows only ticked files, and a fresh visit has nothing ticked.
        const ready = rows.some(r => /fixes ready|verified|failed|pushed/.test(r.state || ''));
        const scanned = rows.some(r => r.scanned);
        if (ready || scanned) gw.goto(2);
      }
      if (summaryNode) {
        const want = sentence();
        if (want && summaryNode.textContent !== want) summaryNode.textContent = want;
      }
      // How many are waiting for a person, on the button that opens the review.
      const rvN = document.querySelector('#docsReviewBtn .docsReviewN');
      if (rvN && gw.state && gw.state.summary) {
        const c = gw.state.summary;
        const n = (c.alt_drafts || 0) + (c.alt_missing || 0);
        const text = n ? ' (' + n + ' to review)' : '';
        if (rvN.textContent !== text) rvN.textContent = text;
      }
      // The component counts and enables Apply from the ticks; this names
      // the verb for files and sends the upload. A file whose fix fails the
      // check against its original is held back by the server and named in
      // the confirmation, so it is never uploaded by mistake.
      const act = root.querySelector('[data-act="apply"]');
      if (act && !act.dataset.docsWired) {
        act.dataset.docsWired = '1';
        if (kind.report) {
          act.disabled = true;
          act.textContent = 'Upload';
          act.title = 'PDF triage never uploads a file.';
        } else {
          const ticked = new Set(gw.picked.map(String));
          const n = ((gw.state && gw.state.items) || [])
            .filter(it => ticked.has(String(it.id)) && docsCanUpload(it)).length;
          act.textContent = n ? 'Upload ' + n : 'Upload';
          act.onclick = apply;
        }
      }
    };

    polish();
    const watch = new MutationObserver(polish);
    watch.observe(root, { childList: true, subtree: true, characterData: true });
    onLeave(() => watch.disconnect());
  }

  /* The note after a fetch that could not do everything. One sentence per
     reason, the files under it, and the technical line for IT in small type
     under each. A network failure for every file is said once. */
  function docsFetchNoteHtml(o) {
    if (!o || o.ok) return '';
    const tech = d => (d ? `<span class="fetchTech">For IT: ${esc(d)}</span>` : '');
    if (o.list_failed) {
      const f = o.list_failed;
      return `<div class="callout${f.cls === 'denied' ? ' bad' : ''} fetchNote">
        <p class="fetchHead"><b>${esc(o.headline)}</b></p>
        <p>${esc(f.sentence)}</p>${tech(f.detail)}
        <p class="fetchActs"><button class="btn" type="button" data-fetch-retry>Try again</button></p></div>`;
    }
    const m = o.failed || 0;
    const r = (o.retry_ids || []).length;   // gone-from-course files have nothing to retry
    const groups = o.groups || [];
    let body;
    if (o.all_network) {
      const all = groups.flatMap(g => g.files || []);
      body = `<p>${esc(o.network_sentence || '')}</p>${tech(all[0] && all[0].detail)}
        <details class="fetchWhich"><summary>Which ${m === 1 ? 'file' : m + ' files'}</summary>
        <ul>${all.map(f => `<li>${esc(f.name)}</li>`).join('')}</ul></details>`;
    } else {
      body = groups.map(g => `<div class="fetchGroup">
        <p class="fetchGroupHead"><b>${esc(g.label)}</b> (${g.count})</p>
        ${g.sentence ? `<p>${esc(g.sentence)}</p>` : ''}
        <ul>${(g.files || []).map(f => `<li><b>${esc(f.name)}</b>${g.sentence ? '' : ': ' + esc(f.sentence)}${tech(f.detail)}</li>`).join('')}</ul>
      </div>`).join('');
    }
    return `<div class="callout fetchNote">
      <p class="fetchHead"><b>${esc(o.headline)}</b>${o.downloaded || o.kept
        ? ' The ones that came down stay on this computer and are not downloaded again.' : ''}</p>
      ${body}
      ${r ? `<p class="fetchActs"><button class="btn" type="button" data-fetch-retry>${r === 1 ? 'Try that file again' : 'Try the ' + r + ' again'}</button></p>` : ''}
    </div>`;
  }

  /* --------------------------------------------------------------- small */
  /* Saves while the person types, and once more on the way out so the last
     keystroke is never the one that is lost. A pane with nothing waiting sends
     nothing, so an old pane cannot overwrite a newer one's edits. */
  function docsDebounce(fn, ms) {
    let timer = null, waiting = false;
    const fire = () => { waiting = false; fn(); };
    const run = () => { waiting = true; clearTimeout(timer); timer = setTimeout(fire, ms); };
    onLeave(() => { clearTimeout(timer); if (waiting) fire(); });
    return run;
  }

  /* ------------------------------------------- review, one picture at a time */
  /* Claude's descriptions are drafts. Nothing Claude wrote goes into a file
     that is uploaded until a person has looked at the picture, read the text
     around it, and accepted the words or written their own. This is that
     screen, shared by Word, PowerPoint (here) and PDFs (pdf.js).

     One picture at a time, with Previous / Next, a filter (To review,
     Accepted, Skipped, Decoration) and a jump list, so 1,200 pictures are
     workable. Progress ("37 of 1,204 reviewed") comes from the server, so it
     is kept between sessions. There is deliberately no "accept all".

     Keys work when focus is not in a text box: A accept, E edit the words,
     D decoration, S skip, R report, N or Right next, P or Left previous.

     opts = { key, title, load() -> {items, counts, progress, bad, carries, limit},
              decide(item, {action, text, note}) -> {item, counts, progress, bad},
              context(item) -> Promise<string> (optional: more text around it),
              onChanged() (optional) } */
  const RV_FILTERS = [
    { id: 'todo', label: 'To review', states: ['draft', 'missing', 'rejected'] },
    { id: 'accepted', label: 'Accepted', states: ['accepted', 'written'] },
    { id: 'skipped', label: 'Skipped', states: ['skipped'] },
    { id: 'decoration', label: 'Decoration', states: ['decoration'] },
    { id: 'all', label: 'All', states: null },
  ];
  const RV_STATE = {
    draft: ['Claude’s draft: not in the file until you accept it', 'v-warn'],
    skipped: ['Skipped for now: nothing goes in the file yet', 'v-unknown'],
    missing: ['No description yet', 'v-fail'],
    rejected: ['Claude’s draft was turned down: write this one yourself', 'v-fail'],
    accepted: ['Accepted: Claude’s words, checked by a person', 'v-pass'],
    written: ['Written by a person', 'v-pass'],
    decoration: ['Decoration: a screen reader skips it', 'v-pass'],
  };
  const RV_DONE = ['accepted', 'written', 'decoration'];
  const rvTyping = el => !!el && (el.isContentEditable || /^(TEXTAREA|INPUT|SELECT)$/.test(el.tagName));
  const rvMem = key => {
    try { return JSON.parse(localStorage.getItem('cf.review.' + key) || '{}') || {}; } catch (_) { return {}; }
  };
  const rvKeep = (key, data) => {
    try { localStorage.setItem('cf.review.' + key, JSON.stringify(data)); } catch (_) { /* private mode */ }
  };

  function DescribeReview(host, opts) {
    if (!host) return null;
    const saved = rvMem(opts.key || 'x');
    const R = {
      items: [], counts: {}, progress: '', bad: { count: 0, folder: '' }, carries: '', limit: 110,
      filter: RV_FILTERS.some(f => f.id === saved.filter) ? saved.filter : 'todo',
      at: saved.at || null, edits: {}, busy: false, reporting: false, gone: false,
    };
    const shown = () => {
      const f = RV_FILTERS.find(x => x.id === R.filter) || RV_FILTERS[0];
      return f.states ? R.items.filter(it => f.states.indexOf(it.state) >= 0) : R.items.slice();
    };
    const current = () => {
      const list = shown();
      let i = list.findIndex(it => it.id === R.at);
      if (i < 0) i = Math.min(Math.max(0, R.lastIndex || 0), Math.max(0, list.length - 1));
      return { list, i, it: list[i] || null };
    };
    const remember = () => rvKeep(opts.key || 'x', { filter: R.filter, at: R.at });

    async function load(focusHead) {
      host.innerHTML = '<p class="hint">Reading the pictures on this computer…</p>';
      try {
        const res = await opts.load();
        Object.assign(R, {
          items: res.items || [], counts: res.counts || {}, progress: res.progress || '',
          bad: res.bad || R.bad, carries: res.carries || '', limit: res.limit || 110,
        });
      } catch (err) {
        host.innerHTML = `<div class="callout bad">Could not read the pictures: ${esc(firstLine(err.message))}</div>`;
        return;
      }
      // Arriving with nothing left to review: show what was done instead.
      if (R.filter === 'todo' && !shown().length && R.items.length) R.filter = 'all';
      paint(focusHead);
    }

    function boxValue(it) {
      if (Object.prototype.hasOwnProperty.call(R.edits, it.id)) return R.edits[it.id];
      if (RV_DONE.indexOf(it.state) >= 0) return it.text || '';
      return it.has_draft ? (it.draft || '') : '';
    }
    const baseline = it => (RV_DONE.indexOf(it.state) >= 0 ? (it.text || '')
      : it.has_draft ? (it.draft || '') : '');
    const norm = s => String(s || '').replace(/\s+/g, ' ').trim();

    function paint(focusHead) {
      if (!host.isConnected) { R.gone = true; return; }
      const { list, i, it } = current();
      if (it) { R.at = it.id; R.lastIndex = i; remember(); }
      const c = R.counts || {};
      const countOf = f => (f.states ? R.items.filter(x => f.states.indexOf(x.state) >= 0).length : R.items.length);
      const head = `<div class="rvTop">
          <p class="rvProgress" role="status" aria-live="polite"><b>${esc(R.progress || '0 of 0 reviewed')}</b>${
            c.drafts ? ' · ' + esc(c.drafts) + (c.drafts === 1 ? ' draft' : ' drafts') + ' to review' : ''}${
            c.no_description ? ' · ' + esc(c.no_description) + (c.no_description === 1 ? ' picture' : ' pictures')
              + ' with no description' : ''}</p>
          <div class="chips rvFilters" role="group" aria-label="Show">${RV_FILTERS.map(f => `<button type="button"
            class="chip" data-rv-filter="${f.id}" aria-pressed="${f.id === R.filter}">${esc(f.label)}
            <span class="rvN">${countOf(f)}</span></button>`).join('')}</div>
        </div>
        <p class="hint rvCarries">Claude’s descriptions are drafts. ${esc(R.carries)} There is no “accept all”:
          looking at each picture is the point.</p>`;
      const bad = `<p class="rvBad"><span>Bad descriptions saved: <b>${esc(R.bad.count || 0)}</b></span>
          <button type="button" class="btn sm" data-rv-bad="open">Open the folder</button>
          ${R.bad.count ? '<a class="btn sm" href="/api/docs/bad-descriptions/zip" download>Export as a zip</a>' : ''}
          <span class="hint rvBadWhere">Kept on this computer only, for the developer. Nothing is sent anywhere.</span></p>`;
      if (!R.items.length) {
        host.innerHTML = `<section class="rv" aria-label="Review picture descriptions">${head}
          <div class="empty"><p>No pictures to review yet. Fetch &amp; scan finds the pictures with no
          usable description; Describe images with Claude drafts words for them, a batch at a time.
          Nothing goes into a file until you accept it here.</p></div>${bad}</section>`;
        wire();
        return;
      }
      if (!it) {
        host.innerHTML = `<section class="rv" aria-label="Review picture descriptions">${head}
          <div class="empty"><p>Nothing here under “${esc((RV_FILTERS.find(f => f.id === R.filter) || {}).label)}”.
          Choose another filter above.</p></div>${bad}</section>`;
        wire();
        return;
      }
      const st = RV_STATE[it.state] || [it.state, 'v-unknown'];
      const value = boxValue(it);
      const where = [it.file, it.where].filter(Boolean).join(' · ');
      const who = (it.has_draft || it.draft)
        ? 'Claude wrote the draft' + (it.model ? ' (' + it.model + ')' : '')
          + (it.drafted_at ? ', ' + (typeof fmtDate === 'function' ? fmtDate(it.drafted_at) : it.drafted_at) : '') + '.'
        : '';
      const pic = it.picture
        ? `<img src="${esc(it.picture)}" alt="The picture to describe, from ${esc(where)}">`
        : '<p class="rvNoPic">No preview of this picture could be made on this computer. Read the text around it, '
          + 'or open the file to see it.</p>';
      // Claude's draft can be "": Claude says the picture is decoration, and
      // Accept confirms that. A PDF says whether the words are in the file yet.
      const claudeDeco = it.has_draft && !it.draft;
      const label = claudeDeco ? 'Claude says this is decoration (nothing for a screen reader to read). '
          + 'Accept to agree, or type what it shows'
        : it.has_draft ? 'Claude’s draft (you can change it)'
        : RV_DONE.indexOf(it.state) >= 0
          ? (it.in_file === false ? 'The description: it goes into the file at the next Upload check'
            : 'The description that goes into the file')
          : 'Your description';
      host.innerHTML = `<section class="rv" aria-label="Review picture descriptions">${head}
        <div class="rvNav">
          <button type="button" class="btn" data-rv-nav="-1"${i <= 0 ? ' disabled' : ''}>Previous</button>
          <label class="rvJump"><span class="srOnly">Go to picture</span>
            <select id="rvJump">${list.map((x, n) => `<option value="${esc(x.id)}"${n === i ? ' selected' : ''}>${
              n + 1}. ${esc(docsClamp([x.file, x.where].filter(Boolean).join(' · '), 70))}</option>`).join('')}</select></label>
          <span class="rvPos">${i + 1} of ${list.length}</span>
          <button type="button" class="btn" data-rv-nav="1"${i >= list.length - 1 ? ' disabled' : ''}>Next</button>
        </div>
        <div class="rvItem">
          <figure class="rvPic paperFrame">${pic}</figure>
          <div class="rvBody">
            <h3 class="rvWhere" tabindex="-1">${esc(where || 'Picture')}</h3>
            <p class="rvState">${pill(st[0], st[1])}${it.used > 1 ? ` <span class="hint">used ${esc(it.used)} times in this course; one description covers them all</span>` : ''}</p>
            ${it.note ? `<p class="hint">${esc(it.note)}</p>` : ''}
            <div class="rvCtx"><h4>The text around it</h4>
              <p class="rvCtxText">${it.context ? esc(it.context) : '<span class="hint">No text was found next to this picture.</span>'}</p>
              <p class="rvCtxMore"></p>
              ${it.current && it.state !== 'accepted' && it.state !== 'written' ? `<p class="hint">In the file now: “${esc(it.current)}”</p>` : ''}</div>
            <label class="rvLabel" for="rvText">${esc(label)}</label>
            <textarea id="rvText" rows="3" aria-describedby="rvCount rvWho"
              placeholder="What the picture shows, and why it is there, in one sentence">${esc(value)}</textarea>
            <p class="rvMeta"><span id="rvCount" class="rvCount"></span>
              <span id="rvWho" class="hint">${esc(who)}</span></p>
            <div class="rvActs">
              <button type="button" class="btn" data-rv-act="accept">Accept</button>
              <button type="button" class="btn" data-rv-act="edit">Save my edit</button>
              <button type="button" class="btn" data-rv-act="decoration">It is only decoration</button>
              <button type="button" class="btn" data-rv-act="skip">Skip for now</button>
              <button type="button" class="btn danger" data-rv-act="report">Report a bad description</button>
            </div>
            <div class="rvReport"${R.reporting ? '' : ' hidden'}>
              <label for="rvNote">What was wrong with it? (optional, one line)</label>
              <input id="rvNote" type="text" maxlength="200" placeholder="For example: it names the wrong animal">
              <p class="hint">This saves Claude’s words, your words if you typed any, your note, the text around
                the picture, where it is and a copy of the picture, on this computer only. Claude’s draft is
                then not offered again.</p>
              <div class="rvActs"><button type="button" class="btn danger" data-rv-act="report-save">Save the example</button>
                <button type="button" class="btn" data-rv-act="report-cancel">Cancel</button></div>
            </div>
          </div>
        </div>
        <p class="hint rvKeys">Keys, when you are not typing in a box: <kbd>A</kbd> accept · <kbd>E</kbd> change the
          words · <kbd>D</kbd> decoration · <kbd>S</kbd> skip · <kbd>R</kbd> report · <kbd>N</kbd> or <kbd>→</kbd> next ·
          <kbd>P</kbd> or <kbd>←</kbd> previous.</p>
        ${bad}</section>`;
      wire();
      refreshButtons();
      if (opts.context) {
        const more = host.querySelector('.rvCtxMore');
        const want = it.id;
        Promise.resolve(opts.context(it)).then(text => {
          if (R.at !== want || !more || !more.isConnected || !text) return;
          more.innerHTML = '<span class="rvCtxHead">On its page:</span> ' + esc(text);
        }).catch(() => { /* the context is a help, not a requirement */ });
      }
      if (focusHead) { const h = host.querySelector('.rvWhere'); if (h) h.focus(); }
    }

    function refreshButtons() {
      const { it } = current();
      const ta = host.querySelector('#rvText');
      if (!it || !ta) return;
      const v = norm(ta.value);
      const n = ta.value.trim().length;
      const over = n > R.limit;
      const count = host.querySelector('#rvCount');
      if (count) {
        count.textContent = n + '/' + R.limit + (over ? ' (over: it will be cut to ' + R.limit + ')' : '');
        count.classList.toggle('over', over);
      }
      const changed = v !== norm(baseline(it));
      const isDraft = !!it.has_draft;
      const knownDraft = !!(it.has_draft || it.known_draft || it.draft);
      const set = (act, on, why) => {
        const b = host.querySelector('[data-rv-act="' + act + '"]');
        if (!b) return;
        b.disabled = !on || R.busy;
        b.title = on ? '' : (why || '');
      };
      set('accept', isDraft && !changed,
        !isDraft ? 'There is no draft from Claude to accept here.'
          : changed ? 'You changed the words: use Save my edit.' : 'This one is already decided.');
      set('edit', changed && !!v, !v ? 'Type a description first.' : 'Change the words first.');
      set('decoration', it.state !== 'decoration', 'It is already marked as decoration.');
      set('skip', RV_DONE.indexOf(it.state) < 0 && it.state !== 'skipped',
        it.state === 'skipped' ? 'Already skipped.' : 'This one is already done.');
      set('report', knownDraft, 'There is no draft from Claude to report.');
      set('report-save', true);
      set('report-cancel', true);
    }

    function go(step) {
      const { list, i } = current();
      const next = list[i + step];
      if (!next) return;
      R.at = next.id;
      R.reporting = false;
      paint(true);
    }

    async function act(action) {
      const { i, it } = current();
      if (!it || R.busy) return;
      if (action === 'report') {
        R.reporting = true;
        const box = host.querySelector('.rvReport');
        if (box) { box.hidden = false; const n = host.querySelector('#rvNote'); if (n) n.focus(); }
        return;
      }
      if (action === 'report-cancel') {
        R.reporting = false;
        const box = host.querySelector('.rvReport');
        if (box) box.hidden = true;
        const b = host.querySelector('[data-rv-act="report"]');
        if (b) b.focus();
        return;
      }
      const ta = host.querySelector('#rvText');
      const body = { action: action === 'report-save' ? 'report' : action, text: ta ? ta.value : '' };
      if (action === 'report-save') {
        const note = host.querySelector('#rvNote');
        body.note = note ? note.value : '';
      }
      R.busy = true;
      refreshButtons();
      let res;
      try {
        res = await opts.decide(it, body);
      } catch (err) {
        R.busy = false;
        refreshButtons();
        setStatus(firstLine(err.message), 'err');
        announce(firstLine(err.message));
        return;
      }
      R.busy = false;
      R.reporting = false;
      delete R.edits[it.id];
      if (res && res.item) {
        const at = R.items.findIndex(x => x.id === it.id);
        if (at >= 0) R.items[at] = res.item;
      }
      if (res && res.counts) R.counts = res.counts;
      if (res && res.progress) R.progress = res.progress;
      if (res && res.bad) R.bad = res.bad;
      const said = {
        accept: 'Accepted.', edit: 'Your words are saved.', decoration: 'Marked as decoration.',
        skip: 'Skipped for now.', report: 'Saved as a bad example on this computer; Claude’s draft will not be offered again.',
      }[body.action] || 'Saved.';
      setStatus(said.toLowerCase().replace(/\.$/, '') + '; nothing is uploaded', 'ok');
      announce(said + ' ' + (R.progress || ''));
      // On to the next one in this list. The one just decided usually leaves
      // a "To review" list, so the same position is the next picture.
      const after = shown();
      const stay = after.findIndex(x => x.id === it.id);
      const nextIt = stay >= 0 ? (after[stay + 1] || after[stay]) : (after[i] || after[after.length - 1]);
      R.at = nextIt ? nextIt.id : null;
      R.lastIndex = Math.min(i, Math.max(0, after.length - 1));
      paint(true);
      if (opts.onChanged) opts.onChanged();
    }

    function wire() {
      host.querySelectorAll('[data-rv-filter]').forEach(b => {
        b.onclick = () => { R.filter = b.dataset.rvFilter; R.at = null; R.lastIndex = 0; R.reporting = false; paint(); remember();
          const again = host.querySelector('[data-rv-filter="' + R.filter + '"]'); if (again) again.focus(); };
      });
      host.querySelectorAll('[data-rv-nav]').forEach(b => { b.onclick = () => go(Number(b.dataset.rvNav)); });
      const jump = host.querySelector('#rvJump');
      if (jump) jump.onchange = () => { R.at = jump.value; R.reporting = false; paint(); const j = host.querySelector('#rvJump'); if (j) j.focus(); };
      host.querySelectorAll('[data-rv-act]').forEach(b => { b.onclick = () => act(b.dataset.rvAct); });
      const ta = host.querySelector('#rvText');
      if (ta) {
        ta.oninput = () => { const { it } = current(); if (it) R.edits[it.id] = ta.value; refreshButtons(); };
        ta.onkeydown = ev => { if (ev.key === 'Escape') { ev.preventDefault(); const h = host.querySelector('.rvWhere'); if (h) h.focus(); } };
      }
      const note = host.querySelector('#rvNote');
      if (note) note.onkeydown = ev => {
        if (ev.key === 'Enter') { ev.preventDefault(); act('report-save'); }
        if (ev.key === 'Escape') { ev.preventDefault(); act('report-cancel'); }
      };
      const open = host.querySelector('[data-rv-bad="open"]');
      if (open) open.onclick = async () => {
        try {
          const res = await api('/docs/bad-descriptions/open', { body: {} });
          const where = host.querySelector('.rvBadWhere');
          if (!res.opened && where) where.textContent = 'The folder is here on this computer: ' + res.dir;
          setStatus(res.opened ? 'opened the folder' : 'the folder path is shown', 'ok');
        } catch (err) { setStatus(firstLine(err.message), 'err'); }
      };
    }

    const keys = ev => {
      if (R.gone || !host.isConnected) { document.removeEventListener('keydown', keys); return; }
      if (ev.defaultPrevented || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      if (rvTyping(ev.target)) return;
      const modal = document.getElementById('modalHost');
      if (modal && modal.innerHTML.trim()) return;
      if (!host.offsetParent) return;                 // not on screen
      // Only while the person is working in the review (or nowhere in particular),
      // so a key pressed on another part of the page never decides a picture.
      const here = document.activeElement;
      if (here && here !== document.body && !host.contains(here)) return;
      const k = ev.key.length === 1 ? ev.key.toLowerCase() : ev.key;
      const map = { a: 'accept', d: 'decoration', s: 'skip', r: 'report' };
      if (k === 'n' || k === 'ArrowRight') { ev.preventDefault(); go(1); return; }
      if (k === 'p' || k === 'ArrowLeft') { ev.preventDefault(); go(-1); return; }
      if (k === 'e') { ev.preventDefault(); const ta = host.querySelector('#rvText'); if (ta) ta.focus(); return; }
      if (map[k]) {
        const b = host.querySelector('[data-rv-act="' + map[k] + '"]');
        if (b && !b.disabled) { ev.preventDefault(); act(map[k]); }
      }
    };
    document.addEventListener('keydown', keys);
    if (typeof onLeave === 'function') onLeave(() => { R.gone = true; document.removeEventListener('keydown', keys); });
    load(false);
    return { reload: () => load(false), stop: () => { R.gone = true; document.removeEventListener('keydown', keys); } };
  }
  window.DescribeReview = DescribeReview;

  /* The Word and PowerPoint review, opened from the verb row. */
  function docsPictures(courseId, kind, show, asked) {
    const host = document.getElementById('docsPictures');
    if (!host) return;
    const mem = docsMem(kind.id);
    mem.pictures = show;
    const btn = document.getElementById('docsReviewBtn');
    if (btn) btn.setAttribute('aria-expanded', String(!!show));
    if (!show) {
      if (mem.review) mem.review.stop();
      mem.review = null;
      host.innerHTML = '';
      return;
    }
    host.innerHTML = '<div class="rvHost"></div>';
    mem.review = DescribeReview(host.firstElementChild, {
      key: 'docs:' + courseId + ':' + kind.id,
      load: () => api(docsBase(courseId, kind.id) + '/review'),
      decide: (it, body) => api(docsBase(courseId, kind.id) + '/review',
        { body: { file_id: it.file_id, key: it.key, ...body } }),
      onChanged: () => docsRefresh(courseId, kind.id),
    });
    // Opened by the button, it may be below whatever else is on the screen: bring
    // it into view. Not when the page is only repainting with it already open.
    if (asked) {
      host.scrollIntoView({ block: 'start' });
      announce('Review picture descriptions is open below.');
    }
  }

  /* ------------------------------------------------------------ register */
  DOCS_KINDS.forEach(kind => {
    DocsStudio.a11yKinds[kind.id] = (courseId, rest) => docsOpenKind(courseId, kind.id, rest || []);
  });
  window.openDocs = openDocs;
  registerArea({
    id: 'docs', label: 'Documents', zone: 'a11y', open: openDocs,
    badge: hub => (hub && hub.docs && hub.docs.badge != null) ? hub.docs.badge : null,
  });
  Object.assign(DocsStudio, { openDocs });
})();
