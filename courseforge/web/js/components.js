/* CourseForge Design - shared components. Everything an area draws more than
   once lives here so the five areas look like one tool: the area head and its
   sub-tabs, the five-step gateway, the alt-text grid, install cards, the empty
   state, the ledger, the stat strip, pills and a poller. Every component is
   keyboard-usable and leans on classes style.css already has. */
(function () {
  'use strict';

  /* Accept an element or a selector wherever a host is asked for. */
  function el(host) {
    return typeof host === 'string' ? $(host) : host;
  }

  const clamp = (text, n) => {
    const s = String(text == null ? '' : text);
    return s.length > n ? s.slice(0, n - 1) + '…' : s;
  };

  function fmtBytes(n) {
    if (n == null || n === '' || isNaN(+n)) return '';
    const v = +n;
    if (v < 1024) return v + ' B';
    if (v < 1024 * 1024) return (v / 1024).toFixed(v < 10240 ? 1 : 0) + ' KB';
    return (v / 1048576).toFixed(1) + ' MB';
  }

  /* ------------------------------------------------------------- pills */
  /* Pills carry words, never colour alone: the class tints, the text says. */
  function pill(text, cls) {
    return `<span class="pill ${esc(cls || '')}">${esc(text)}</span>`;
  }

  const LANE_WORDS = {
    full: 'full fix', light: 'light fix', refused: 'refused',
    queued: 'queued for a person', review: 'needs review', skipped: 'left alone',
  };
  function lanePill(lane) {
    const key = String(lane || '').toLowerCase();
    return pill(LANE_WORDS[key] || key || 'no lane', 'lane-' + (key || 'none'));
  }

  const VERDICT_WORDS = {
    pass: 'pass', fail: 'fail', warn: 'check', skip: 'skipped', unknown: 'not checked',
    partial: 'partly', ok: 'ok', error: 'error', na: 'not applicable',
  };
  function verdictPill(verdict) {
    const key = String(verdict == null ? 'unknown' : verdict).toLowerCase();
    const word = VERDICT_WORDS[key] || key;
    const cls = key === 'ok' ? 'pass' : key;
    return pill(word, 'v-' + cls);
  }

  const STATE_WORDS = {
    'not-fetched': 'not fetched', listed: 'not fetched', fetched: 'fetched', scanned: 'scanned',
    issues: 'has issues', clean: 'clean', fixed: 'fixed', verified: 'verified',
    failed: 'verify failed', pushed: 'sent to Canvas', applied: 'sent to Canvas', uploaded: 'uploaded',
    excluded: 'excluded', queued: 'queued', error: 'error',
    unchanged: 'nothing to fix',                 // Fixes only found nothing to repair: the page is not sent
  };
  function statePill(state) {
    const key = String(state || 'not-fetched').toLowerCase();
    return pill(STATE_WORDS[key] || key.replace(/[-_]/g, ' '), 'st-' + key);
  }

  /* --------------------------------------------------------------- poll */
  /* Calls fn every ms until the stopper is called. The first call happens
     after ms, not at once: the caller has usually just loaded the state
     itself. Register the stopper with onLeave. */
  function poll(fn, ms) {
    let stopped = false, timer = null, busy = false;
    const loop = async () => {
      if (stopped) return;
      if (!busy) {
        busy = true;
        try { await fn(); } catch (_) { /* the next tick tries again */ }
        busy = false;
      }
      if (!stopped) timer = setTimeout(loop, ms);
    };
    timer = setTimeout(loop, ms);
    return () => { stopped = true; clearTimeout(timer); };
  }

  /* ---------------------------------------------------------- area head */
  function areaHead(title, hint, actionsHtml) {
    const t = $('#areaTitle'), h = $('#areaHint'), a = $('#areaActions');
    if (t) t.textContent = title || '';
    if (h) h.textContent = hint || '';
    if (a) a.innerHTML = actionsHtml || '';
    if (title) document.title = `${title} · CourseForge Design`;
  }

  /* An ARIA tablist. Arrow keys move focus between tabs; Enter or Space (the
     button's own click) picks one. Manual activation on purpose: picking
     usually changes the route and repaints, which would swallow focus mid-
     arrow-key. items = [{id, label, badge, title}]. */
  function areaTabs(items, activeId, onPick) {
    const host = $('#areaTabs');
    if (!host) return;
    items = items || [];
    host.hidden = !items.length;
    if (!items.length) { host.innerHTML = ''; return; }
    /* A tab may name the job it belongs to. Where two tabs do different things
       to the same file type -- fix a Word file's accessibility, replace a word
       inside one -- the labels alone cannot carry that, and a row of six
       reads as six variations on one theme. The group name is painted once,
       before the first tab that claims it, and folded into each tab's
       accessible name so it is not a sighted-only cue. */
    let group = null;
    host.innerHTML = items.map(t => {
      const on = t.id === activeId;
      let lead = '';
      if (t.group && t.group !== group) {
        group = t.group;
        lead = `<span class="subTabGroup" aria-hidden="true">${esc(t.group)}</span>`;
      }
      const name = t.group ? `${t.group}: ${t.label}` : t.label;
      return lead + `<button class="subTab" role="tab" type="button" id="tab-${esc(t.id)}"
        aria-selected="${on}" tabindex="${on ? 0 : -1}" aria-controls="areaBody"
        aria-label="${esc(name)}"
        data-tab="${esc(t.id)}"${t.title ? ` title="${esc(t.title)}"` : ''}>${esc(t.label)}${
        (t.badge == null || t.badge === 0 || t.badge === '') ? '' : `<span class="n">${esc(t.badge)}</span>`}</button>`;
    }).join('');
    const body = $('#areaBody');
    if (body && activeId) body.setAttribute('aria-labelledby', 'tab-' + activeId);
    const tabs = [...host.querySelectorAll('[role=tab]')];
    tabs.forEach((tab, i) => {
      tab.onclick = () => {
        tabs.forEach(x => { x.setAttribute('aria-selected', String(x === tab)); x.tabIndex = x === tab ? 0 : -1; });
        if (body) body.setAttribute('aria-labelledby', tab.id);
        if (onPick) onPick(tab.dataset.tab);
      };
      tab.onkeydown = ev => {
        let j = null;
        if (ev.key === 'ArrowRight') j = (i + 1) % tabs.length;
        else if (ev.key === 'ArrowLeft') j = (i - 1 + tabs.length) % tabs.length;
        else if (ev.key === 'Home') j = 0;
        else if (ev.key === 'End') j = tabs.length - 1;
        if (j == null) return;
        ev.preventDefault();
        tabs[j].focus();
      };
    });
  }

  /* --------------------------------------------------------- empty state */
  /* Says what the first action does, and that nothing is pushed. Returns an
     element; the caller appends it. */
  function emptyState(text, buttonLabel, onClick) {
    const box = document.createElement('div');
    box.className = 'empty';
    box.setAttribute('role', 'note');
    const p = document.createElement('p');
    p.textContent = text || 'Nothing here yet. Nothing has been sent to Canvas.';
    box.appendChild(p);
    if (buttonLabel) {
      const btn = document.createElement('button');
      btn.className = 'btn primary';
      btn.type = 'button';
      btn.textContent = buttonLabel;
      if (onClick) btn.onclick = onClick;
      box.appendChild(btn);
    }
    return box;
  }

  /* ---------------------------------------------------------- stat strip */
  /* [{label, value, kind}] -> a row of figures. Inside a .bandHead it takes the
     navy-and-gold look; anywhere else it sits on the panel colour. */
  function statStrip(host, stats) {
    host = el(host);
    if (!host) return;
    stats = (stats || []).filter(s => s && s.label != null);
    host.innerHTML = `<div class="statStrip" role="list">${stats.map(s => `
      <div class="stat ${esc(s.kind || '')}" role="listitem"${s.title ? ` title="${esc(s.title)}"` : ''}>
        <b>${esc(s.value == null || s.value === '' ? '—' : s.value)}</b>
        <span>${esc(s.label)}</span>
      </div>`).join('')}</div>`;
  }

  /* -------------------------------------------------------- install cards */
  /* One card per missing tool: what is missing, what it enables, how to
     install it, and Check again. `tools` is the /api/health tools dict, or a
     list of names looked up in the current S.health.tools. */
  function needCards(tools, host) {
    const fresh = (S.health && S.health.tools) || {};
    const names = Array.isArray(tools) ? tools : Object.keys(tools || {});
    const dict = Array.isArray(tools) ? {} : (tools || {});
    const missing = names
      .map(n => [n, fresh[n] || dict[n] || { ok: false, enables: '', install: '' }])
      .filter(([, t]) => t && t.ok === false);
    const html = !missing.length ? '' : `<div class="needCards">${missing.map(([name, t]) => `
      <div class="needCard" role="group" aria-labelledby="need-${esc(name)}">
        <b id="need-${esc(name)}">Install ${esc(t.label || name)}</b>
        <span class="needWhat">to enable ${esc(t.enables || 'this part of CourseForge')}.</span>
        ${t.install ? `<code class="needHow">${esc(t.install)}</code>` : ''}
        ${t.detail ? `<span class="needDetail muted">${esc(clamp(t.detail, 140))}</span>` : ''}
        <span class="needActs">
          ${t.can_install ? `<button class="btn sm primary" type="button" data-install="${esc(name)}">Install it</button>` : ''}
          <button class="btn sm" type="button" data-check="${esc(name)}">Check again</button>
        </span>
      </div>`).join('')}</div>`;
    host = el(host);
    if (host) {
      host.innerHTML = html;
      /* Installing a tool is not a Canvas write, so the server does not refuse
         it once the way it refuses those. It still changes this computer, so
         the asking happens here instead of not at all. */
      host.querySelectorAll('[data-install]').forEach(btn => {
        btn.onclick = () => {
          const name = btn.dataset.install;
          const info = ((S.health && S.health.tools) || {})[name] || {};
          const label = info.label || name;
          /* The shell's dialog rather than the browser's own: same look as
             every other question CourseForge asks, and it cannot be suppressed
             by a "stop asking" tick the way the browser's can. */
          askConfirm({
            summary: `Install ${label} on this computer now. It is fetched from the `
              + 'publisher and installed for your account only. Nothing is sent to Canvas.',
          }, () => runJob(`Installing ${label}`,
            () => api('/tools/install', { method: 'POST', body: { tools: [name] } }),
            out => {
              if (out && out.tools) S.health = { ...(S.health || {}), tools: out.tools };
              setStatus((out && out.sentence_done) || 'done',
                (out && (out.installed || []).length) ? 'ok' : 'err');
              needCards(names, host);
            }), { title: `Install ${label}?`, verb: 'Yes, install it',
            note: 'This changes this computer, not Canvas.' });
        };
      });
      host.querySelectorAll('[data-check]').forEach(btn => {
        btn.onclick = async () => {
          btn.disabled = true;
          btn.textContent = 'Checking…';
          try { S.health = await api('/health'); }
          catch (err) { setStatus('could not re-check: ' + firstLine(err.message), 'err'); }
          const still = ((S.health && S.health.tools) || {})[btn.dataset.check];
          setStatus(still && still.ok ? btn.dataset.check + ' found' : btn.dataset.check + ' still missing',
            still && still.ok ? 'ok' : 'err');
          needCards(names, host);
        };
      });
    }
    return html;
  }

  /* -------------------------------------------------------------- ledger */
  /* Rows from GET /api/courses/<cid>/ledger: when, which area, the sentence,
     a link into Canvas, and Roll back where the area left an undo. */
  const AREA_WORDS = {
    a11y: 'Accessibility', docs: 'Accessibility', pdf: 'Accessibility',
    content: 'Build', build: 'Build', courseops: 'Tools', tools: 'Tools', assistant: 'Assistant',
  };
  function renderLedger(host, rows, opts = {}) {
    host = el(host);
    if (!host) return;
    rows = Array.isArray(rows) ? rows : (rows && Array.isArray(rows.rows)) ? rows.rows : [];
    if (!rows.length) {
      host.replaceChildren(emptyState(opts.empty || 'Nothing has been written to Canvas from here yet.'));
      return;
    }
    host.innerHTML = `<ol class="ledger" aria-label="Canvas writes from CourseForge">${rows.map((r, i) => `
      <li class="ledgerRow">
        <time class="ledgerWhen" datetime="${esc(r.at || '')}">${esc(fmtDate(r.at) || '')}</time>
        ${pill(AREA_WORDS[r.area] || r.area || 'CourseForge', 'area-' + esc(r.area || ''))}
        <span class="ledgerWhat">${esc(r.sentence || '')}${r.count != null && r.count !== '' ?
          ` <span class="muted">(${esc(r.count)})</span>` : ''}</span>
        <span class="ledgerActs">
          ${r.url ? `<a class="btn sm" href="${esc(r.url)}" target="_blank" rel="noopener">Open in Canvas</a>` : ''}
          ${r.undo && r.undo.route ? `<button class="btn sm danger" type="button" data-undo="${i}">Roll back</button>` : ''}
        </span>
      </li>`).join('')}</ol>`;
    host.querySelectorAll('[data-undo]').forEach(btn => {
      btn.onclick = () => {
        const row = rows[+btn.dataset.undo];
        const undo = row.undo;
        runMaybeJob('Rolling back: ' + clamp(row.sentence, 60),
          // `apply` first: a restyle recorded before the body carried it would
          // otherwise get the restore's preview back and be reported as done.
          token => api(undo.route, { body: { apply: true, ...(undo.body || {}), confirm: token } }),
          res => {
            // A roll back that could not put everything back says so: the
            // undo's own result names what did not take.
            const bad = res && ((res.failures && res.failures.length) || res.failed || 0);
            if (bad) setStatus('rolled back, but ' + bad + (bad === 1 ? ' item' : ' items') + ' did not go back', 'err');
            else setStatus('rolled back', 'ok');
            if (opts.onChange) opts.onChange(res);
          },
          { title: 'Roll this change back?', verb: 'Yes, roll it back' });
      };
    });
  }

  /* ------------------------------------------------------- job or answer */
  /* Some endpoints answer at once, some hand back {job}, and either kind may
     be refused once with needs_confirm. This runs whichever comes back: a job
     gets the progress dialog and its confirm handshake; a plain answer goes
     straight to onDone. `start(token, choice)` is the call. */
  function runMaybeJob(title, start, onDone, opts = {}) {
    const go = (token, choice) => {
      Promise.resolve().then(() => start(token, choice)).then(res => {
        if (res && res.job) {
          runJob(title, () => Promise.resolve(res), onDone,
            { ...opts, onNeedsConfirm: info => askConfirm(info, go, opts) });
        } else if (res !== undefined && onDone) {
          onDone(res);
        }
      }).catch(err => {
        const body = (err && err.body) || {};
        if (body.needs_confirm) { askConfirm(body, go, opts); return; }
        setStatus(firstLine((err && err.message) || 'failed'), 'err');
        if (opts.onError) opts.onError(err);
      });
    };
    go(null);
  }

  /* ------------------------------------------------------------- gateway */
  /* List, Scan, Review, Apply: one component for every content kind.
     Nothing reaches Canvas before step 4, and step 4 asks first, naming
     exactly what it will write. What is ticked is what is acted on: Review
     and Apply take nothing that is not ticked. The state
     comes from spec.endpoints.state and is polled while the gateway is on
     screen; the person's selection and step survive each repaint.

     spec = {kind, courseId, label, endpoints:{state, list, fetch, describe,
             fixes, push, restore}, listColumns, reviewRenderer(host, state),
             confirmTitle, describeLabel, pollMs}
     state = {items:[{key, title, kind, size, modified, state, issues,
              verify:{ok, checks:[{label, ok, detail}]}, planned:{from, to}}],
              step, needs:[], summary} */
  const STEPS = [
    { id: 'list', label: 'List' },
    { id: 'scan', label: 'Scan' },
    { id: 'review', label: 'Review' },
    { id: 'apply', label: 'Apply' },
  ];
  // Older states still name a dry-run step. There is none now: Review shows
  // the preview, and Apply's own confirmation lists exactly what is written.
  const STEP_OF = {
    list: 1, listed: 1, scan: 2, scanned: 2, fetched: 2, review: 3, fixes: 3, fixed: 3,
    dry: 3, 'dry-run': 3, dryrun: 3, plan: 3, planned: 3, apply: 4, applied: 4, pushed: 4,
  };
  const LAST_STEP = STEPS.length;

  function gwItems(state) {
    if (!state) return [];
    if (Array.isArray(state.items)) return state.items;
    if (Array.isArray(state.files)) return state.files;
    return [];
  }
  function gwKey(it, i) { return String(it.key != null ? it.key : (it.id != null ? it.id : i)); }
  function gwTitle(it) { return it.title || it.name || it.key || ''; }
  function gwState(it) {
    if (it.state) return String(it.state).toLowerCase();
    if (it.verify) return it.verify.ok ? 'verified' : 'failed';
    return 'not-fetched';
  }
  function gwIssues(it) {
    const v = it.issues;
    if (Array.isArray(v)) return v;
    if (typeof v === 'number') return v ? [`${v} issue${v === 1 ? '' : 's'}`] : [];
    if (v && typeof v === 'object') return Object.entries(v).map(([k, n]) => n ? `${k}: ${n}` : '').filter(Boolean);
    return v ? [String(v)] : [];
  }
  /* How many, for sorting. gwIssues gives "5 issues" as one entry, which
     would sort a file with five problems level with a file with one. */
  function gwIssueCount(it) {
    const v = it.issues;
    if (typeof v === 'number') return v;
    if (Array.isArray(v)) return v.length;
    if (v && typeof v === 'object') return Object.values(v).reduce((a, n) => a + (+n || 0), 0);
    return v ? 1 : 0;
  }
  /* What each check is called on screen. A key not listed here is shown with
     its underscores taken out. */
  const CHECK_WORDS = {
    opens: 'the file opens', text_kept: 'words unchanged', images_same: 'pictures unchanged',
    slides_same: 'slides unchanged', alts_landed: 'descriptions in place', titles_landed: 'slide titles in place',
    headings_landed: 'headings in place', tables_same: 'tables unchanged', paragraphs_same: 'paragraphs unchanged',
  };
  /* Facts about a verification that are not themselves checks. They used to be
     drawn as checks: a count of 0 read as "failed" and a count of 1 as passed,
     and "stale: false" read as a failure on every file. */
  const VERIFY_META = new Set(['ok', 'checks', 'problems', 'remaining', 'remaining_hard', 'report_only',
    'stale', 'still_to_fix', 'at', 'hash', 'note', 'held_for_pictures']);
  function verifyChecks(it) {
    const v = it.verify;
    if (!v) return [];
    if (Array.isArray(v.checks)) return v.checks;
    // Either {checks: {name: true|false}, problems: [...]} or the checks at the top level.
    const nested = v.checks && typeof v.checks === 'object';
    const src = nested ? v.checks : v;
    const out = Object.entries(src).filter(([k]) => nested || !VERIFY_META.has(k)).map(([k, val]) => ({
      label: CHECK_WORDS[k] || k.replace(/[_-]/g, ' '),
      ok: !!val && typeof val === 'object' ? val.ok !== false : !!val,
    }));
    // What is wrong, in the server's own sentence, said once each.
    (Array.isArray(v.problems) ? v.problems : []).forEach(p => {
      if (p) out.push({ label: String(p), ok: false, plain: true });
    });
    if (v.stale === true) out.push({ label: 'the file changed since it was checked; check it again', ok: false, plain: true });
    return out;
  }
  function verifyHtml(it) {
    const checks = verifyChecks(it);
    const failed = it.verify && it.verify.ok === false;
    const bits = checks.map(c => pill(c.plain ? clamp(c.label, 110)
      : (c.label || 'check') + (c.ok ? '' : (c.detail ? ': ' + clamp(c.detail, 40) : ': failed')),
      c.ok ? 'v-pass' : 'v-fail'));
    if (failed) bits.push(pill('will not be sent', 'v-fail'));
    if (!bits.length && it.verify && it.verify.ok === true) bits.push(pill('verified', 'v-pass'));
    return bits.join(' ');
  }

  // Why a row has no checks yet, in words that say whether it ever will.
  function unverifiedWhy(it) {
    const st = gwState(it);
    if (st === 'unsupported') return 'old format: cannot be checked here';
    if (/^not (fetched|scanned)/.test(st)) return 'not scanned yet';
    return 'not verified yet';
  }

  const GW_FILTERS = [
    { id: 'all', label: 'All', test: () => true },
    { id: 'unfetched', label: 'Not fetched', test: it => /^(not|new|listed|unfetched|pending)/.test(gwState(it)) },
    { id: 'issues', label: 'Has issues', test: it => gwIssues(it).length > 0 },
    { id: 'verified', label: 'Verified', test: it => gwState(it) === 'verified' || !!(it.verify && it.verify.ok === true) },
    { id: 'pushed', label: 'Sent to Canvas', test: it => /pushed|applied|uploaded/.test(gwState(it)) },
  ];

  const byName = (a, b) => String(gwTitle(a)).localeCompare(String(gwTitle(b)), undefined,
    { numeric: true, sensitivity: 'base' });
  // What is left to do, when the row says (a fixed file sorts as nothing left).
  const gwSeverity = it => (!it.problem ? -1
    : typeof it.problem.severity_now === 'number' ? it.problem.severity_now
    : typeof it.problem.severity === 'number' ? it.problem.severity : -1);
  const when = it => { const t = Date.parse(it.modified || it.updated_at || ''); return isNaN(t) ? -Infinity : t; };
  const sizeOf = it => (typeof it.size === 'number' ? it.size : -1);
  const GW_SORTS = [
    { id: 'canvas', label: 'Canvas order', cmp: null },
    { id: 'name', label: 'Name (A to Z)', cmp: byName },
    // A row that carries a problem (Word, PowerPoint) ranks by how serious it
    // is; one that only counts issues (pages) ranks by the count.
    { id: 'issues', label: 'Worst first', cmp: (a, b) => (gwSeverity(b) - gwSeverity(a))
        || (gwIssueCount(b) - gwIssueCount(a)) || byName(a, b) },
    { id: 'modified', label: 'Recently modified', cmp: (a, b) => (when(b) - when(a)) || byName(a, b) },
    { id: 'size', label: 'Largest first', cmp: (a, b) => (sizeOf(b) - sizeOf(a)) || byName(a, b) },
    { id: 'type', label: 'Type', cmp: (a, b) => String(a.kind || a.type || a.ext || '')
        .localeCompare(String(b.kind || b.type || b.ext || '')) || byName(a, b) },
    { id: 'state', label: 'State', cmp: (a, b) => gwState(a).localeCompare(gwState(b)) || byName(a, b) },
  ];

  function renderGateway(host, spec) {
    host = el(host);
    if (!host) return null;
    const E = (spec && spec.endpoints) || {};
    const gw = {
      spec, host, state: null, items: [], step: 1, touched: false, picked: new Set(),
      filter: 'all', sort: (spec && spec.defaultSort) || 'canvas', anchor: null, print: '', result: null, stop: null, error: null,
    };

    host.innerHTML = `<div class="gw" data-kind="${esc(spec.kind || '')}">
      <ol class="steps" aria-label="${esc(spec.label || 'Steps')}">${STEPS.map((s, i) => `
        <li><button class="step" type="button" data-step="${i + 1}" aria-current="${i === 0 ? 'step' : 'false'}">
          <span class="stepNum" aria-hidden="true">${i + 1}</span>${esc(s.label)}</button></li>`).join('')}</ol>
      <div class="gwNeeds"></div>
      <div class="gwPane"></div>
      <div class="gwFoot">
        <span class="gwSummary" role="status"></span>
        <span class="spacer"></span>
        <span class="gwActs"></span>
      </div>
    </div>`;
    const root = host.firstElementChild;
    const pane = root.querySelector('.gwPane');
    const foot = root.querySelector('.gwActs');
    const summary = root.querySelector('.gwSummary');
    const needsBox = root.querySelector('.gwNeeds');

    const shown = () => {
      const f = GW_FILTERS.find(x => x.id === gw.filter) || GW_FILTERS[0];
      const rows = gw.items.filter(f.test);
      const s = GW_SORTS.find(x => x.id === gw.sort);
      return s && s.cmp ? rows.slice().sort(s.cmp) : rows;
    };
    /* The selection is exactly what is ticked. It used to fall back to every
       row shown when nothing was ticked, so Review and Apply quietly took the
       whole course while every box on screen sat empty. */
    const keysFor = () => gw.items.map(gwKey).filter(k => gw.picked.has(k));
    const pickedItems = () => gw.items.filter((it, i) => gw.picked.has(gwKey(it, i)));
    const withIssues = () => gw.items.filter(it => gwIssueCount(it) > 0);
    const stepButtons = [...root.querySelectorAll('.step')];

    function paintSteps() {
      stepButtons.forEach((b, i) => {
        const n = i + 1;
        b.setAttribute('aria-current', n === gw.step ? 'step' : 'false');
        b.classList.toggle('done', n < gw.step);
        b.disabled = n > gw.step + 1;
        b.title = n > gw.step + 1 ? 'Finish the earlier steps first' : '';
      });
    }

    function goto(n) {
      gw.step = Math.max(1, Math.min(LAST_STEP, n));
      gw.touched = true;
      paintSteps();
      paintPane(true);
    }
    stepButtons.forEach(b => { b.onclick = () => goto(+b.dataset.step); });

    function selectBar(withIssueTools) {
      const k = withIssues().length;
      return `<div class="gwSelBar" role="group" aria-label="Sort and select">
        <label class="gwSort">Sort by <select data-gw-focus="sort" id="gwSort">${GW_SORTS.map(s =>
          `<option value="${s.id}"${s.id === gw.sort ? ' selected' : ''}>${esc(s.label)}</option>`).join('')}</select></label>
        <span class="gwSelBtns">
          <button class="btn sm" type="button" data-sel="all" data-gw-focus="sel-all">Select all${gw.filter === 'all' ? '' : ' shown'}</button>
          ${withIssueTools && k ? `<button class="btn sm" type="button" data-sel="issues" data-gw-focus="sel-issues">Select the ${k} with issues</button>` : ''}
          <button class="btn sm" type="button" data-sel="none" data-gw-focus="sel-none">Clear</button>
        </span>
        <span class="gwSelCount" role="status" aria-live="polite"></span>
        <span class="gwSelHint muted">Shift-click selects a range; Ctrl-click adds or removes one.</span>
      </div>`;
    }

    function table(withIssueCol) {
      const rows = shown();
      let cols = spec.listColumns || null;
      // The scan's counts belong on screen when the list is sorted by them.
      // An area that already shows its own count column keeps it.
      if (cols && withIssueCol && !cols.some(c => ['issues', 'hits', 'alt_todo', 'cls'].includes(c.key || c.id))) {
        const at = cols.findIndex(c => (c.key || c.id) === 'state');
        const col = { label: 'Issues', key: 'issues', render: it => {
          const n = gwIssueCount(it);
          return n ? `<span class="num">${n}</span>` : '<span class="muted">none</span>';
        } };
        cols = at < 0 ? [...cols, col] : [...cols.slice(0, at), col, ...cols.slice(at)];
      }
      const allOn = rows.length && rows.every(it => gw.picked.has(gwKey(it)));
      const chips = `<div class="chips gwChips" role="group" aria-label="Show">${GW_FILTERS.map(f => {
        const n = gw.items.filter(f.test).length;
        return `<button class="chip" type="button" data-filter="${f.id}" data-gw-focus="filter-${f.id}" aria-pressed="${gw.filter === f.id}">${esc(f.label)}${
          f.id === 'all' ? '' : ` <span class="cnum">${n}</span>`}</button>`;
      }).join('')}</div>`;
      if (!gw.items.length) {
        return chips + `<div class="empty"><p>${esc(gw.error ? 'Could not read the state: ' + gw.error
          // Opening a course reads the file names in the background: say so
          // while it runs, and once a list has been read say there are none.
          : (S.fileListing && String(S.fileListing.cid) === String(spec.courseId) && E.list && spec.listLabel)
            ? `Reading this course’s file names from Canvas${S.fileListing.seen ? ' (' + S.fileListing.seen + ' so far)' : ''}. They appear here in a moment; there is nothing to press.`
          : (gw.state && gw.state.listed_at)
            ? `No ${spec.label || 'items'} in this course.`
          : `No ${spec.label || 'items'} listed yet. ${spec.listLabel || 'Refresh list'} reads the names from Canvas; nothing is written.`)}</p></div>`;
      }
      const head = cols ? cols.map(c => `<th scope="col">${esc(c.label)}</th>`).join('')
        : `<th scope="col">Name</th><th scope="col">Type</th><th scope="col">Size</th>
           <th scope="col">Modified</th>${withIssueCol ? '<th scope="col">Issues</th>' : ''}<th scope="col">State</th>`;
      const body = rows.map((it, i) => {
        const k = gwKey(it, i);
        // `render(item)` returns markup the area built; `format(value)` returns
        // text and is escaped here. `key` names the field, and `id` is read as
        // a synonym: an area that spelled it the other way used to render a
        // whole table of empty cells with no error anywhere to say why.
        const cells = cols ? cols.map(c => {
          const raw = it[c.key || c.id];
          if (c.render) return `<td>${c.render(it)}</td>`;
          return `<td>${c.format ? esc(c.format(raw)) : esc(raw)}</td>`;
        }).join('')
          : `<td><b>${esc(gwTitle(it))}</b>${it.folder ? `<span class="muted"> · ${esc(it.folder)}</span>` : ''}</td>
             <td>${esc(it.kind || it.type || '')}</td>
             <td class="num">${esc(typeof it.size === 'number' ? fmtBytes(it.size) : (it.size || ''))}</td>
             <td class="muted">${esc(fmtDate(it.modified || it.updated_at) || it.modified || '')}</td>
             ${withIssueCol ? `<td>${gwIssues(it).length ? esc(gwIssues(it).join('; ')) : '<span class="muted">none</span>'}</td>` : ''}
             <td>${statePill(gwState(it))}</td>`;
        return `<tr data-key="${esc(k)}" class="${gw.picked.has(k) ? 'picked' : ''}">
          <td class="gwPick"><input type="checkbox" data-pick="${esc(k)}" ${gw.picked.has(k) ? 'checked' : ''}
            aria-label="Include ${esc(gwTitle(it))}"></td>${cells}</tr>`;
      }).join('');
      return chips + selectBar(withIssueCol) + `<div class="gwTableWrap"><table class="gwTable gwSelectable">
        <caption class="srOnly">${esc(spec.label || 'Items')}: ${rows.length} shown of ${gw.items.length}</caption>
        <thead><tr><th scope="col" class="gwPick"><input type="checkbox" id="gwAll" ${allOn ? 'checked' : ''}
          aria-label="Include everything shown"></th>${head}</tr></thead>
        <tbody>${body}</tbody></table></div>`;
    }

    /* Ticks change in place, never by repainting the table: a repaint would
       throw away the scroll position and the keyboard focus mid-selection. */
    function syncPicks() {
      pane.querySelectorAll('tr[data-key]').forEach(tr => {
        const on = gw.picked.has(tr.dataset.key);
        tr.classList.toggle('picked', on);
        const cb = tr.querySelector('[data-pick]');
        if (cb) cb.checked = on;
      });
      const rows = shown();
      const all = pane.querySelector('#gwAll');
      if (all) all.checked = !!rows.length && rows.every(it => gw.picked.has(gwKey(it)));
      const n = gw.picked.size;
      const counter = pane.querySelector('.gwSelCount');
      if (counter) counter.textContent = n ? `${n} selected` : 'Nothing selected';
      paintFoot();
    }

    /* Shift-click: from the last row clicked to this one, in the order on
       screen, so a sorted list selects the run you can see. */
    function pickRange(toKey, on, replace) {
      const keys = shown().map(gwKey);
      const a = keys.indexOf(gw.anchor), b = keys.indexOf(toKey);
      if (a < 0 || b < 0) { if (on) gw.picked.add(toKey); else gw.picked.delete(toKey); return; }
      if (replace) gw.picked.clear();
      keys.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(k => { if (on) gw.picked.add(k); else gw.picked.delete(k); });
    }

    function wireTable() {
      pane.querySelectorAll('[data-filter]').forEach(b => {
        b.onclick = () => { gw.filter = b.dataset.filter; paintPane(true); };
      });
      const sort = pane.querySelector('#gwSort');
      if (sort) sort.onchange = () => { gw.sort = sort.value; paintPane(true); };
      pane.querySelectorAll('[data-sel]').forEach(b => {
        b.onclick = () => {
          const what = b.dataset.sel;
          if (what === 'none') gw.picked.clear();
          else if (what === 'issues') { gw.picked = new Set(withIssues().map(it => gwKey(it))); }
          else shown().forEach(it => gw.picked.add(gwKey(it)));
          gw.anchor = null;
          syncPicks();
        };
      });
      pane.querySelectorAll('[data-pick]').forEach(cb => {
        cb.onclick = e => {
          const k = cb.dataset.pick;
          if (e.shiftKey && gw.anchor != null) pickRange(k, cb.checked, false);
          else if (cb.checked) gw.picked.add(k); else gw.picked.delete(k);
          gw.anchor = k;
          syncPicks();
        };
      });
      const tbody = pane.querySelector('.gwSelectable tbody');
      if (tbody) {
        // Without this a shift-click paints a text selection across the rows.
        tbody.onmousedown = e => {
          if ((e.shiftKey || e.ctrlKey || e.metaKey) && !e.target.closest('input, button, a, select, textarea')) e.preventDefault();
        };
        tbody.onclick = e => {
          if (e.target.closest('input, button, a, select, textarea, label')) return;
          const tr = e.target.closest('tr[data-key]');
          if (!tr) return;
          const k = tr.dataset.key;
          const toggle = e.ctrlKey || e.metaKey;
          if (e.shiftKey && gw.anchor != null) pickRange(k, true, !toggle);
          else if (toggle) { if (gw.picked.has(k)) gw.picked.delete(k); else gw.picked.add(k); gw.anchor = k; }
          else { gw.picked = new Set([k]); gw.anchor = k; }
          syncPicks();
        };
      }
      const all = pane.querySelector('#gwAll');
      if (all) all.onchange = () => {
        shown().forEach((it, i) => { const k = gwKey(it, i); if (all.checked) gw.picked.add(k); else gw.picked.delete(k); });
        syncPicks();
      };
    }

    function summarySentence() {
      if (gw.state && gw.state.summary) return String(gw.state.summary);
      const n = gw.items.length;
      if (!n) return '';
      const issues = gw.items.filter(it => gwIssues(it).length).length;
      const verified = gw.items.filter(it => it.verify && it.verify.ok === true).length;
      const pushed = gw.items.filter(it => /pushed|applied|uploaded/.test(gwState(it))).length;
      return `${n} ${spec.label || 'items'} · ${issues} with issues · ${verified} verified · ${pushed} sent to Canvas`;
    }

    // What Apply would send: the ticked rows that are ready (spec.canApply),
    // less any the review set aside.
    const applicable = () => pickedItems().filter(it => it.excluded !== true
      && (!spec.canApply || spec.canApply(it)));

    function paintPane(force) {
      const typing = pane.contains(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)
        && document.activeElement.type !== 'checkbox';
      if (typing && !force) return;            // never repaint under a hand that is typing
      const focusId = pane.contains(document.activeElement) && document.activeElement.dataset
        ? document.activeElement.dataset.gwFocus : null;
      if (gw.step === 1) { pane.innerHTML = table(false); wireTable(); }
      else if (gw.step === 2) { pane.innerHTML = table(true); wireTable(); }
      else if (gw.step === 3) {
        pane.innerHTML = '<div class="gwReview"></div><div class="gwVerify"></div>';
        const rhost = pane.querySelector('.gwReview');
        const keys = keysFor();
        const list = pickedItems();
        if (!list.length) {
          const k = withIssues().length;
          pane.innerHTML = `<div class="empty"><p>Nothing is ticked, so there is nothing to review.
            Go back to <b>Scan</b> and tick the files to review${k ? `, or use <b>Select the ${k} with issues</b>` : ''}.</p></div>`;
          paintFoot();
          return;
        }
        try {
          // The review sees only what was ticked, and is told which keys
          // those are so it can keep to them when it redraws itself.
          const st = { ...(gw.state || {}), items: list, picked_keys: keys };
          if (spec.reviewRenderer) spec.reviewRenderer(rhost, st);
          else rhost.appendChild(emptyState('This kind has no review pane yet; the verification list below is what sending to Canvas will trust.'));
        } catch (err) {
          rhost.innerHTML = `<div class="callout bad">The review pane failed to draw: ${esc(err.message)}</div>`;
        }
        pane.querySelector('.gwVerify').innerHTML = !list.length ? '' : `<h3 class="gwH">Verification</h3>
          <table class="gwTable"><caption class="srOnly">Verification per item</caption>
          <thead><tr><th scope="col">Item</th><th scope="col">Checks</th></tr></thead>
          <tbody>${list.map(it => `<tr><td><b>${esc(gwTitle(it))}</b></td>
            <td>${verifyHtml(it) || `<span class="muted">${esc(unverifiedWhy(it))}</span>`}</td></tr>`).join('')}</tbody></table>`;
      } else {
        const done = gw.result && (gw.result.items || gw.result.pushed || gw.result.applied || gw.result.results);
        const rows = Array.isArray(done) && done.length ? done
          : gw.items.filter(it => /pushed|applied|uploaded|failed|error/.test(gwState(it)));
        pane.innerHTML = `<h3 class="gwH">Applied (${rows.length})</h3>
          ${rows.length ? `<ul class="applyList">${rows.map(r => {
            const it = gw.items.find((x, i) => gwKey(x, i) === String(r.key != null ? r.key : r.id)) || r;
            const bad = /failed|error/.test(gwState(it)) || r.ok === false || r.error;
            return `<li class="${bad ? 'bad' : 'done'}"><b>${esc(gwTitle(it) || r.title || r.key || '')}</b>
              ${statePill(r.error ? 'error' : gwState(it))} ${verifyHtml(it)}
              ${r.error ? `<span class="muted"> ${esc(r.error)}</span>` : ''}</li>`;
          }).join('')}</ul>`
          : '<div class="empty"><p>Nothing has been applied in this course yet.</p></div>'}`;
      }
      if (gw.step <= 2) syncPicks(); else paintFoot();
      if (focusId) {
        const back = pane.querySelector(`[data-gw-focus="${CSS.escape(focusId)}"]`);
        if (back) back.focus();
      }
    }

    function btn(label, cls, id, title) {
      return `<button class="btn ${cls || ''}" type="button" data-act="${id}"${title ? ` title="${esc(title)}"` : ''}>${esc(label)}</button>`;
    }

    function paintFoot() {
      const n = gw.picked.size;
      const total = gw.items.length;
      summary.textContent = summarySentence();
      let html = '';
      if (gw.step === 1) {
        // Fetching only reads, so with nothing ticked it reads everything, and
        // the button says so. An area whose fetch always reads everything
        // (spec.fetchesAll) never pretends to follow the ticks.
        const label = !total ? 'Fetch & scan'
          : (spec.fetchesAll || !n) ? `Fetch & scan all ${total}` : `Fetch & scan ${n}`;
        html = (E.list ? btn(spec.listLabel || 'Refresh list', '', 'list', 'Read the names from Canvas again; nothing is written') : '')
          + btn(label, 'primary', 'fetch', 'Download and scan for issues. Nothing is written to Canvas.');
      } else if (gw.step === 2) {
        // The list is on this step too, so reading it again is offered here:
        // a file added in Canvas since the scan should not need a trip back.
        html = (E.list ? btn(spec.listLabel || 'Refresh list', '', 'list', 'Read the names from Canvas again; nothing is written') : '')
          + (E.describe ? btn((spec.describeLabel || 'Describe images with Claude') + (n ? ` (${n})` : ' (all)'), 'ai', 'describe') : '')
          + btn(n ? `Review ${n}` : 'Review', 'primary', 'fixes', 'See the fixes for the ticked files. Nothing is sent.');
      } else if (gw.step === 3) {
        const m = applicable().length;
        html = btn('Back to the list', '', 'back2') + btn(m ? `Apply ${m} to Canvas` : 'Apply to Canvas', 'danger', 'apply',
          'Shows exactly what will be written and asks before anything is sent');
      } else {
        html = (E.restore ? btn('Restore the previous page text', 'danger', 'restore', 'Put the saved originals back. You are asked first.') : '')
          + btn('Back to list', '', 'back');
      }
      foot.innerHTML = html;
      foot.querySelectorAll('[data-act]').forEach(b => { b.onclick = () => act(b.dataset.act); });
      const disable = (id, why) => { const b = foot.querySelector(`[data-act="${id}"]`); if (b) { b.disabled = true; b.title = why; } };
      if (gw.step === 1 && !total) disable('fetch', 'Nothing listed yet: refresh the list');
      if (gw.step === 2 && !n) disable('fixes', 'Tick the files to review, or use Select the ones with issues');
      if (gw.step === 3 && !applicable().length) disable('apply', !n ? 'Nothing is ticked: go back to the list and tick the files'
        : (spec.notReady || 'None of the ticked files is ready to send yet'));
      if (gw.step <= 2 && !E.fetch) disable('fetch', 'This kind has no fetch endpoint yet');
    }

    function act(id) {
      const keys = keysFor();
      const body = { keys, kind: spec.kind };
      const after = step => res => { refresh().then(() => goto(step)); return res; };
      if (id === 'list') runMaybeJob(`Listing ${spec.label || 'items'}`, () => api(E.list, { body: {} }),
        after(gw.step === 2 ? 2 : 1), { autoClose: true });
      else if (id === 'fetch') runMaybeJob(`Fetching and scanning ${keys.length && !spec.fetchesAll ? keys.length : 'all'} ${spec.label || 'items'}`,
        () => api(E.fetch, { body }), after(2));
      else if (id === 'describe') runMaybeJob(spec.describeLabel || 'Describing images with Claude', () => api(E.describe, { body }), after(2));
      else if (id === 'fixes') goto(3);
      else if (id === 'apply') runMaybeJob(spec.confirmTitle || `Applying ${applicable().length} changes`,
        token => api(E.push, { body: { ...body, apply: true, confirm: token } }),
        res => { gw.result = res || null; announce('Applied to Canvas'); after(4)(res); },
        { title: spec.confirmTitle || 'Send this to Canvas?', verb: 'Yes, apply it' });
      else if (id === 'restore') runMaybeJob('Restoring the previous page text',
        token => api(E.restore, { body: { ...body, confirm: token } }),
        res => { gw.result = res || null; after(4)(res); },
        { title: 'Restore the previous page text?', verb: 'Yes, restore them' });
      else if (id === 'back') goto(1);
      else if (id === 'back2') goto(2);
    }

    async function refresh() {
      if (!E.state) return;
      try {
        const state = await api(E.state);
        gw.error = null;
        gw.state = state || {};
        gw.items = gwItems(gw.state);
        const needs = Array.isArray(gw.state.needs) ? gw.state.needs : [];
        needsBox.innerHTML = '';
        if (needs.length) needCards(needs, needsBox);
        if (!gw.touched && gw.state.step != null) {
          const s = typeof gw.state.step === 'number' ? gw.state.step : STEP_OF[String(gw.state.step).toLowerCase()];
          if (s >= 1 && s <= LAST_STEP) gw.step = s;
        }
        // Also when the list was read and whether the names are being read
        // now: an empty list says different things in each case.
        const reading = !!(S.fileListing && String(S.fileListing.cid) === String(spec.courseId));
        const print = JSON.stringify([gw.items, gw.state.summary, gw.state.listed_at || '',
          reading && !gw.items.length ? S.fileListing.seen : reading]);
        if (print !== gw.print) { gw.print = print; paintSteps(); paintPane(); }
        else paintFoot();
      } catch (err) {
        gw.error = firstLine(err.message);
        if (!gw.items.length) { paintSteps(); paintPane(); }
        summary.textContent = 'Could not read the state: ' + gw.error;
      }
    }

    paintSteps();
    paintPane();
    refresh();
    gw.stop = poll(refresh, spec.pollMs || 4000);
    onLeave(gw.stop);
    return { refresh, goto, stop: gw.stop, get state() { return gw.state; }, get picked() { return [...gw.picked]; } };
  }

  /* ------------------------------------------------------------ AltGrid */
  /* A card per figure: the picture, a kind pill, where it sits, an editable
     description with a 110-character counter, who wrote it, and a Decorative
     tick. Two more sections whenever they are non-empty: figures with no
     picture to show, and ones left alone because their alt text is only a
     filename (read-only until Replace anyway).

     items = [{key, picture, kind, context, alt, source, decorative, page,
               noPicture, leftAlone}]
     opts  = {onChange(item, patch), onDescribeAll, noPicture:[...], leftAlone:[...],
              title, limit} */
  const ALT_LIMIT = 110;
  const SOURCE_WORDS = { claude: 'Claude wrote', you: 'you edited', user: 'you edited', human: 'you edited',
    placeholder: 'placeholder', file: 'from the file', filename: 'filename only', none: 'empty' };

  function AltGrid(host, items, opts = {}) {
    host = el(host);
    if (!host) return;
    items = Array.isArray(items) ? items : [];
    const limit = opts.limit || ALT_LIMIT;
    const noPic = (opts.noPicture || []).concat(items.filter(it => it.noPicture));
    const alone = (opts.leftAlone || []).concat(items.filter(it => it.leftAlone));
    const main = items.filter(it => !it.noPicture && !it.leftAlone);
    const timers = new Map();

    const card = (it, i, mode) => {
      const key = String(it.key != null ? it.key : i);
      const alt = it.alt == null ? '' : String(it.alt);
      const ro = mode === 'alone' && !it.replacing;
      const src = SOURCE_WORDS[String(it.source || '').toLowerCase()] || (it.source ? String(it.source) : 'empty');
      const over = alt.length > limit;
      return `<figure class="altCard ${mode}" data-key="${esc(key)}">
        ${mode === 'nopic'
          ? '<div class="altPic none" aria-hidden="true">No picture available</div>'
          : `<div class="altPic"><img src="${esc(it.picture || it.src || '')}" alt="Figure ${i + 1}${it.page ? ' on page ' + esc(it.page) : ''}" loading="lazy"></div>`}
        <figcaption class="altBody">
          <div class="altTop">${pill(it.kind || 'image', 'kind-' + esc(String(it.kind || 'image').toLowerCase()))}
            ${it.page ? `<span class="muted">page ${esc(it.page)}</span>` : ''}
            ${it.file ? `<span class="muted">${esc(clamp(it.file, 40))}</span>` : ''}</div>
          ${it.context ? `<div class="altCtx">${esc(clamp(it.context, 220))}</div>` : ''}
          <label class="srOnly" for="alt-${esc(key)}">Description for figure ${i + 1}</label>
          <textarea class="altText" id="alt-${esc(key)}" rows="2" data-alt="${esc(key)}"
            ${ro || it.decorative ? 'disabled' : ''} aria-describedby="altc-${esc(key)}"
            placeholder="${it.decorative ? 'Decorative: read as nothing' : 'What the picture shows, in one sentence'}">${esc(alt)}</textarea>
          <div class="altMeta">
            <span class="altCount ${over ? 'over' : ''}" id="altc-${esc(key)}">${alt.length}/${limit}${over ? ' (over)' : ''}</span>
            ${pill(src, 'src-' + esc(String(it.source || 'none').toLowerCase()))}
            <label class="tick altDeco"><input type="checkbox" data-deco="${esc(key)}" ${it.decorative ? 'checked' : ''} ${ro ? 'disabled' : ''}> Decorative</label>
            ${ro ? `<button class="btn sm" type="button" data-replace="${esc(key)}" title="Edit this description even though it was left alone">Replace anyway</button>` : ''}
          </div>
        </figcaption>
      </figure>`;
    };

    const section = (title, list, mode, note) => !list.length ? '' : `<section class="altSection">
      <h3 class="gwH">${esc(title)} <span class="muted">(${list.length})</span></h3>
      ${note ? `<p class="muted altNote">${esc(note)}</p>` : ''}
      <div class="altGrid">${list.map((it, i) => card(it, i, mode)).join('')}</div></section>`;

    const total = main.length + noPic.length + alone.length;
    host.innerHTML = `<div class="altBar">
        <span class="altSum">${total} figure${total === 1 ? '' : 's'}${opts.title ? ' · ' + esc(opts.title) : ''}
          · ${items.filter(it => !it.alt && !it.decorative).length} without a description</span>
        <span class="spacer"></span>
        ${opts.onDescribeAll ? '<button class="btn ai" type="button" id="altDescribeAll">Describe with Claude</button>' : ''}
      </div>
      ${total ? '' : '<div class="empty"><p>No figures found. Nothing has been sent to Canvas.</p></div>'}
      ${main.length ? `<div class="altGrid">${main.map((it, i) => card(it, i, 'main')).join('')}</div>` : ''}
      ${section('No picture available', noPic, 'nopic', 'The description can still be written from the context.')}
      ${section('Left alone', alone, 'alone', 'Their alt text is only a filename. They are not changed unless you replace them.')}`;

    const find = key => items.find((it, i) => String(it.key != null ? it.key : i) === key)
      || noPic.find(it => String(it.key) === key) || alone.find(it => String(it.key) === key);
    const change = (it, patch) => { Object.assign(it, patch); if (opts.onChange) opts.onChange(it, patch); };

    host.querySelectorAll('[data-alt]').forEach(ta => {
      const key = ta.dataset.alt;
      const counter = host.querySelector(`#altc-${CSS.escape(key)}`);
      ta.oninput = () => {
        const n = ta.value.length;
        if (counter) {
          counter.textContent = `${n}/${limit}${n > limit ? ' (over)' : ''}`;
          counter.classList.toggle('over', n > limit);
        }
        clearTimeout(timers.get(key));
        timers.set(key, setTimeout(() => { const it = find(key); if (it) change(it, { alt: ta.value, source: 'you' }); }, 350));
      };
      ta.onblur = () => {
        clearTimeout(timers.get(key));
        const it = find(key);
        if (it && it.alt !== ta.value) change(it, { alt: ta.value, source: 'you' });
      };
    });
    host.querySelectorAll('[data-deco]').forEach(cb => {
      cb.onchange = () => {
        const it = find(cb.dataset.deco);
        if (!it) return;
        change(it, { decorative: cb.checked });
        const ta = host.querySelector(`[data-alt="${CSS.escape(cb.dataset.deco)}"]`);
        if (ta) { ta.disabled = cb.checked; ta.placeholder = cb.checked ? 'Decorative: read as nothing' : 'What the picture shows, in one sentence'; }
      };
    });
    host.querySelectorAll('[data-replace]').forEach(b => {
      b.onclick = () => {
        const it = find(b.dataset.replace);
        if (!it) return;
        it.replacing = true;
        change(it, { replace: true });
        AltGrid(host, items, opts);
        const ta = host.querySelector(`[data-alt="${CSS.escape(b.dataset.replace)}"]`);
        if (ta) ta.focus();
      };
    });
    const all = host.querySelector('#altDescribeAll');
    if (all) all.onclick = () => opts.onDescribeAll(items);
  }

  /* ------------------------------------------------------ Open in Canvas */
  /* One click from an item here to the same item in Canvas, so the designer
     can show the instructor the live result. The address is built only from
     the Canvas address this app is connected to (S.health.base_url), the
     course id and the item's own id as the server sent it, never from text
     inside course content. No known address, no link: a missing link is
     better than a broken one. */
  function canvasBase() {
    const raw = S.health && S.health.base_url;
    if (typeof raw !== 'string' || !raw.trim()) return '';
    let u;
    try { u = new URL(raw.trim()); } catch (_) { return ''; }
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return '';
    return u.origin + u.pathname.replace(/\/+$/, '');
  }

  /* canvasUrl(cid) is the course; canvasUrl(cid, 'files', id) one file. Every
     piece is encoded, and an empty piece means no address at all. */
  function canvasUrl(courseId, ...parts) {
    const root = canvasBase();
    if (!root || courseId == null || String(courseId) === '') return '';
    if (parts.some(p => p == null || String(p) === '')) return '';
    return root + '/courses/' + encodeURIComponent(String(courseId))
      + parts.map(p => '/' + encodeURIComponent(String(p))).join('');
  }

  /* A quiet text link. Its accessible name starts with the words on screen
     and then names the item, so a speech user can say what they see and a
     screen reader user hears which item and that a new tab opens. */
  function canvasLink(href, name, opts = {}) {
    if (!href) return '';
    const text = opts.text || 'Open in Canvas';
    const label = text + (name ? ': ' + String(name) : '') + ' (opens in a new tab)';
    return `<a class="cvOpen${opts.cls ? ' ' + esc(opts.cls) : ''}" href="${esc(href)}" target="_blank" rel="noopener"`
      + ` aria-label="${esc(label)}">${esc(text)}</a>`;
  }

  Object.assign(window, {
    areaHead, areaTabs, renderGateway, AltGrid, needCards, emptyState, renderLedger,
    statStrip, pill, lanePill, verdictPill, statePill, poll, runMaybeJob, fmtBytes,
    canvasUrl, canvasLink,
  });
  Object.assign(window.Studio || (window.Studio = {}), {
    areaHead, areaTabs, renderGateway, AltGrid, needCards, emptyState, renderLedger,
    statStrip, pill, lanePill, verdictPill, statePill, poll, runMaybeJob,
    canvasUrl, canvasLink,
  });
})();
