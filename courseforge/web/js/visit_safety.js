/* visit_safety.js: Sign-off and undo, a tab in the Visit area.

   Two parts:
     Instructor sign-off  what is waiting to go to Canvas, and the instructor's
                          approval of it by name. A record, not a lock: it
                          uploads nothing and blocks nothing.
     Undo this visit      every change made in Canvas since the visit started,
                          newest first. Each undo calls that change's own undo
                          route through runJobConfirmed, so the server's own
                          confirmation is shown before anything changes.

   Nothing here writes to Canvas by itself. */
(function () {
  'use strict';

  const base = cid => '/visit/' + encodeURIComponent(cid);
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const when = iso => (typeof fmtDate === 'function' && fmtDate(iso)) || iso || '';
  const day = iso => {
    const d = new Date(iso);
    return isNaN(d) ? String(iso || '') : d.toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' });
  };
  const clip = (t, n) => { t = String(t || ''); return t.length > n ? t.slice(0, n - 1) + '…' : t; };
  const SINCE = [
    { id: 'session', label: 'This visit' }, { id: 'today', label: 'Today' },
    { id: 'all', label: 'Everything on record' },
  ];
  const mem = () => {
    S.visit = S.visit || {};
    S.visit.safety = S.visit.safety || { since: 'session', walking: false };
    return S.visit.safety;
  };
  // #areaBody is reused by every tab, so "still on this tab" is our own node being there.
  const live = (cid, body) => S.visit && S.visit.courseId === String(cid) && body.isConnected
    && !!body.querySelector('#suUndo');

  window.Studio = window.Studio || {};
  Studio.visit = Studio.visit || {};
  Studio.visit.tabs = Studio.visit.tabs || [];
  Studio.visit.tabs.push({ id: 'signoff', label: 'Sign-off and undo', open: openSafety });

  async function openSafety(cid, body) {
    mem().walking = false;
    body.innerHTML = `
      <section class="suPart" aria-labelledby="suSignH">
        <h2 id="suSignH">Instructor sign-off</h2>
        <div id="suSign"><p class="hint">Reading what is waiting…</p></div>
      </section>
      <section class="suPart" aria-labelledby="suUndoH">
        <h2 id="suUndoH">Undo this visit</h2>
        <div id="suUndo"><p class="hint">Reading what was changed…</p></div>
      </section>`;
    await Promise.all([loadSign(cid, body), loadUndo(cid, body)]);
  }

  /* -------------------------------------------------------------- sign-off */
  /* An undo can put work back on the waiting list (a build taken out of
     Canvas is written and waiting again), so the list is read again. What is
     half typed in the approval form is kept. */
  async function reloadSign(cid, body) {
    if (Studio.visit.refreshGuide) Studio.visit.refreshGuide();
    const typed = {};
    body.querySelectorAll('#suSign input, #suSign textarea').forEach(el => {
      if (el.id) typed[el.id] = el.type === 'checkbox' ? el.checked : el.value;
    });
    await loadSign(cid, body);
    if (!live(cid, body)) return;
    Object.keys(typed).forEach(id => {
      const el = body.querySelector('#suSign #' + id);
      if (!el) return;
      if (el.type === 'checkbox') el.checked = typed[id]; else el.value = typed[id];
    });
  }

  async function loadSign(cid, body) {
    const host = body.querySelector('#suSign');
    let st;
    try { st = await api(base(cid) + '/signoff'); }
    catch (err) {
      if (host.isConnected) host.innerHTML = `<div class="callout bad">Could not read what is waiting: ${esc(firstLine(err.message))}</div>`;
      return;
    }
    if (!live(cid, body)) return;
    paintSign(cid, body, host, st);
  }

  function approvedHtml(s, cls) {
    return `<div class="suApproved ${cls || ''}">
        <p><b>Approved by ${esc(s.name)} on ${esc(day(s.at))}</b>
          <span class="muted">at ${esc(new Date(s.at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }))}${
            s.designer ? ', with ' + esc(s.designer) : ''}</span></p>
        ${s.what.length ? `<ul>${s.what.map(t => `<li>${esc(t)}</li>`).join('')}</ul>`
          : '<p class="muted">Nothing was waiting to go to Canvas at the time.</p>'}
        ${s.note ? `<p class="suNote"><span class="muted">Note:</span> ${esc(s.note)}</p>` : ''}
      </div>`;
  }

  function paintSign(cid, body, host, st) {
    const latest = st.latest;
    const newer = st.not_covered || [];
    const waitingHtml = st.waiting.length
      ? `<ul class="suWaiting">${st.waiting.map(w => `<li>${esc(w.text)}</li>`).join('')}</ul>`
      : '<p class="muted">Nothing is waiting to go to Canvas right now.</p>';
    let standing = '';
    if (latest && newer.length) {
      standing = `${approvedHtml(latest)}
        <div class="callout warn" role="note"><b>Prepared since this sign-off, so not covered by it:</b>
          <ul>${newer.map(w => `<li>${esc(w.text)}</li>`).join('')}</ul>
          The instructor can sign again below to approve these too.</div>`;
    } else if (latest) {
      standing = approvedHtml(latest) + (st.waiting.length
        ? '<p class="hint">Everything waiting now is covered by this sign-off.</p>' : '');
    }
    const earlier = (st.earlier || []).length
      ? `<details class="suEarlier"><summary>Earlier sign-offs (${esc(st.earlier.length)})</summary>
          ${st.earlier.map(s => approvedHtml(s, 'old')).join('')}</details>` : '';
    const nameVal = (latest && latest.name) || st.instructor || '';

    host.innerHTML = `
      <p class="hint">What has been prepared on this computer and is not in Canvas yet. The
        instructor's approval is kept as a record. It does not upload anything, and the
        uploads in the other areas still ask first.</p>
      <h3 class="suH3">Waiting to go to Canvas</h3>
      ${waitingHtml}
      ${standing}
      <form class="suForm vsNoPrint" id="suForm" novalidate>
        <h3 class="suH3">${latest ? 'Sign again' : 'The instructor signs off'}</h3>
        <label class="suLbl" for="suName">Instructor's name</label>
        <input id="suName" type="text" autocomplete="off" maxlength="80" required
          aria-required="true" value="${esc(nameVal)}">
        <label class="suTick"><input id="suAgree" type="checkbox" required aria-required="true">
          ${esc(st.statement)}</label>
        <label class="suLbl" for="suNoteIn">Note <span class="muted">(optional)</span></label>
        <textarea id="suNoteIn" rows="2" maxlength="600"
          placeholder="For example: leave the Week 3 quiz as it is for now"></textarea>
        <div class="suActs">
          <button class="btn primary" type="submit" id="suGo">Record the instructor's approval</button>
          <span class="hint">This changes nothing in Canvas.</span>
        </div>
      </form>
      ${earlier}`;

    host.querySelector('#suForm').onsubmit = async ev => {
      ev.preventDefault();
      const name = host.querySelector('#suName');
      const agree = host.querySelector('#suAgree');
      if (!name.value.trim()) {
        setStatus("type the instructor's name first", 'err');
        name.setAttribute('aria-invalid', 'true'); name.focus(); return;
      }
      name.removeAttribute('aria-invalid');
      if (!agree.checked) {
        setStatus('the instructor has to tick the box to agree', 'err');
        agree.setAttribute('aria-invalid', 'true'); agree.focus(); return;
      }
      const go = host.querySelector('#suGo');
      go.disabled = true;
      try {
        const out = await api(base(cid) + '/signoff', { body: {
          name: name.value, agreed: true, note: host.querySelector('#suNoteIn').value } });
        const said = 'Approved by ' + out.signed.name + ' on ' + day(out.signed.at);
        setStatus(said, 'ok');
        if (typeof announce === 'function') announce(said);
        if (!live(cid, body)) return;
        paintSign(cid, body, host, out.state);
        if (Studio.visit.refreshGuide) Studio.visit.refreshGuide();   // the path moves on
        const head = host.querySelector('.suApproved b');
        if (head) { head.tabIndex = -1; head.focus(); }
      } catch (err) {
        setStatus(firstLine(err.message), 'err');
        go.disabled = false;
      }
    };
  }

  /* ------------------------------------------------------------------ undo */
  async function loadUndo(cid, body, note) {
    const host = body.querySelector('#suUndo');
    let st;
    try { st = await api(base(cid) + '/undo?since=' + encodeURIComponent(mem().since)); }
    catch (err) {
      if (host && host.isConnected) host.innerHTML = `<div class="callout bad">Could not read what was changed: ${esc(firstLine(err.message))}</div>`;
      return;
    }
    if (!live(cid, body)) return;
    paintUndo(cid, body, host, st, note);
  }

  function paintUndo(cid, body, host, st, note) {
    const m = mem();
    const rows = st.rows || [];
    const todo = rows.filter(r => r.can_undo && !r.undone);
    const notHere = rows.filter(r => !r.can_undo && !r.undone && !r.is_undo);
    const allLabel = m.since === 'session' ? 'Undo everything from this visit' : 'Undo everything listed';
    const chips = `<div class="chips vsNoPrint" role="group" aria-label="Show changes from">${SINCE.map(o =>
      `<button class="chip" type="button" data-sus="${o.id}" aria-pressed="${o.id === m.since}">${esc(o.label)}</button>`).join('')}</div>`;
    const noVisit = m.since === 'session' && !st.visit_started
      ? '<p class="hint">No visit has been started for this course, so this shows today\'s changes.</p>' : '';
    const status = s => s.undone
      ? `${pill('undone', 'v-pass')} <span class="muted">${s.undone_at ? esc(when(s.undone_at)) : ''}</span>`
      : s.can_undo
        ? `<button class="btn sm danger" type="button" data-suundo="${esc(s.key)}"
             aria-label="Undo this: ${esc(clip(s.sentence, 90))}">Undo this</button>`
        : s.is_undo ? `<span class="suWhy">${esc(s.why_not)}</span>`
          : `${pill('cannot undo here', 'v-unknown')}<span class="suWhy">${esc(s.why_not)}</span>`;

    host.innerHTML = `
      <p class="hint">Every change CourseForge made in Canvas for ${esc(st.covers)}, newest first.
        Each undo first shows exactly what it will put back and asks; nothing changes until you agree.</p>
      ${chips}${noVisit}
      <p id="suWalk" class="suWalk" role="status" aria-live="polite">${esc(note || '')}</p>
      ${rows.length ? `
        <div class="suBar vsNoPrint">
          <button class="btn danger" type="button" id="suAll" ${todo.length && !m.walking ? '' : 'disabled'}>
            ${esc(allLabel)}${todo.length ? ' (' + esc(n1(todo.length, 'change')) + ')' : ''}</button>
          ${notHere.length ? `<span class="hint">${esc(n1(notHere.length, 'change'))} cannot be undone here and
            will be left as ${notHere.length === 1 ? 'it is' : 'they are'}; the list says why.</span>` : ''}
        </div>
        <table class="gwTable suTable"><caption class="srOnly">Changes made in Canvas, newest first</caption>
          <thead><tr><th scope="col">When</th><th scope="col">What changed</th>
            <th scope="col">Area</th><th scope="col">Undo</th></tr></thead>
          <tbody>${rows.map(s => `<tr class="${s.undone ? 'suDone' : ''}">
            <td class="suWhen">${esc(when(s.at))}</td>
            <td>${esc(s.sentence)}${s.count != null && s.count !== '' ? ` <span class="muted">(${esc(s.count)})</span>` : ''}</td>
            <td>${esc(s.area_label || s.area)}</td>
            <td class="suAct">${status(s)}</td></tr>`).join('')}</tbody></table>`
        : `<p class="muted">Nothing was changed in Canvas ${m.since === 'all' ? 'from here yet' : 'in this period'}.</p>`}`;

    host.querySelectorAll('[data-sus]').forEach(b => {
      b.onclick = () => { m.since = b.dataset.sus; loadUndo(cid, body); };
    });
    host.querySelectorAll('[data-suundo]').forEach(b => {
      b.onclick = async () => {
        if (m.walking) return;
        const row = rows.find(r => r.key === b.dataset.suundo);
        if (!row) return;
        m.walking = true;
        const got = await undoOne(cid, row);
        m.walking = false;
        const said = got.ok ? (got.nothing ? 'There was nothing left to put back; it is marked as undone.' : 'Undone: ' + clip(row.sentence, 80))
          : got.cancelled ? 'Nothing was changed.'
            : got.partial ? 'Undone as far as it safely could be: ' + got.error
              : 'The undo did not finish: ' + got.error + ' It is not marked as undone.';
        setStatus(said, got.ok || got.cancelled ? 'ok' : 'err');
        if (live(cid, body)) {
          loadUndo(cid, body, said);
          if (got.ok || got.partial) reloadSign(cid, body);
        }
      };
    });
    const all = host.querySelector('#suAll');
    if (all) all.onclick = () => walk(cid, body, todo);
  }

  /* Undo every undoable row, newest first, one confirmation each. Stops at
     the first cancel or failure and says how far it got. */
  async function walk(cid, body, list) {
    const m = mem();
    if (m.walking || !list.length) return;
    m.walking = true;
    const say = text => {
      const el = body.querySelector('#suWalk');
      if (el) el.textContent = text;
    };
    let done = 0;
    let end = '';
    for (const row of list) {
      if (!live(cid, body)) {                  // the page was left: ask nothing more
        end = 'Stopped after undoing ' + n1(done, 'change') + ' of ' + list.length
          + ', because the page was left. The rest were left as they are.';
        break;
      }
      say('Undoing ' + (done + 1) + ' of ' + list.length + ': ' + clip(row.sentence, 80));
      const got = await undoOne(cid, row);
      if (!got.ok) {
        const older = list.length - done - 1;
        end = (done ? 'Stopped after undoing ' + n1(done, 'change') + ' of ' + list.length + '. '
          : 'Stopped before anything was undone. ')
          + (got.cancelled ? 'You cancelled "' + clip(row.sentence, 70) + '"'
            : got.partial ? 'Undoing "' + clip(row.sentence, 70) + '" left some of it in Canvas (' + got.error + ')'
              : 'Undoing "' + clip(row.sentence, 70) + '" did not finish (' + got.error + ')')
          + (older ? ', so it and ' + n1(older, 'older change') + ' were left as they are.'
            : ', so it was left as it is.');
        break;
      }
      done++;
    }
    m.walking = false;
    if (!end) end = 'Undid all ' + n1(done, 'change') + ' that could be undone here.';
    setStatus(end, done === list.length ? 'ok' : 'err');
    if (typeof announce === 'function') announce(end);
    if (live(cid, body)) {
      loadUndo(cid, body, end);
      if (done) reloadSign(cid, body);
    }
  }

  /* What an undo that did not fully go through says. Taking a build-out back
     out names what it left in Canvas and why (left), and what failed
     (failures); other undo routes are summed up by the job window. */
  function troubleText(result) {
    const r = result || {};
    const left = Array.isArray(r.left) ? r.left : [];
    const failed = Array.isArray(r.failures) ? r.failures : [];
    if (!left.length && !failed.length) return 'part of it did not go through; the job window says what';
    const name = x => '"' + clip(x.title || 'untitled', 50) + '"';
    const bits = [];
    if (failed.length) {
      bits.push(n1(failed.length, 'thing') + ' could not be undone (' + failed.slice(0, 3)
        .map(x => name(x) + ': ' + clip(x.reason || 'Canvas refused', 80)).join('; ')
        + (failed.length > 3 ? '; and more' : '') + ')');
    }
    if (left.length) {
      bits.push(n1(left.length, 'thing') + ' left in Canvas on purpose (' + left.slice(0, 3)
        .map(x => name(x) + ': ' + clip(x.reason || '', 80)).join('; ')
        + (left.length > 3 ? '; and more' : '') + ')');
    }
    return bits.join(', and ') + '.';
  }

  /* One undo through that entry's own route, behind its own confirmation.
     Resolves {ok}, {ok:false, cancelled:true} or {ok:false, error}. */
  function undoOne(cid, row) {
    return new Promise(resolve => {
      let settled = false;
      const finish = v => { if (!settled) { settled = true; resolve(v); } };
      // runJob has no failure callback, so watch the job for an error the
      // same way runJob does, and stop the walk on it.
      const watch = id => {
        const tick = async () => {
          if (settled) return;
          let info;
          try { info = await api('/jobs/' + id); }
          catch (err) { finish({ ok: false, error: firstLine(err.message) || 'the job was lost' }); return; }
          if (info.state === 'running') { setTimeout(tick, 1500); return; }
          if (info.needs_confirm) return;           // the confirmation takes over; a new job follows
          if (info.state === 'error') finish({ ok: false, error: firstLine(info.error || 'it failed') });
        };
        setTimeout(tick, 1500);
      };
      runJobConfirmed('Undoing: ' + clip(row.sentence, 60),
        token => api(row.route, { body: { ...(row.body || {}), confirm: token } }).then(res => {
          if (!res || !res.job) {
            const msg = 'the undo did not start, so nothing was changed';
            finish({ ok: false, error: msg });
            throw new Error(msg);
          }
          watch(res.job);
          return res;
        }, err => {
          finish({ ok: false, error: firstLine(err.message) || 'it could not start' });
          throw err;
        }),
        async result => {
          const trouble = typeof resultHasTrouble === 'function' && resultHasTrouble(result);
          if (trouble) {
            // A build-out taken back with some of it left on purpose is done as far as
            // it safely can be (result.undone): say so, and still stop a walk here.
            finish({ ok: false, error: troubleText(result), partial: !!(result && result.undone === true) });
            return;
          }
          const nothing = !!(result && Array.isArray(result.restored) && !result.restored.length);
          try {
            await api(base(cid) + '/undo/mark', { body: { key: row.key, since: mem().since } });
          } catch (err) {
            finish({ ok: false, error: 'it was undone, but could not be marked here: ' + firstLine(err.message) });
            return;
          }
          finish({ ok: true, nothing });
        },
        { title: 'Undo this change?', verb: 'Yes, undo it',
          onCancel: () => finish({ ok: false, cancelled: true }) });
    });
  }
})();
