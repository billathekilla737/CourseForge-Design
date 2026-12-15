/* buildout_copy.js: "The instructor's other sections", a box on the last step
   of "Build a whole course" (docs/BUILDOUT-EXTENSIONS.md).

   Build it once, use it in every section. Copying saves this build into each
   ticked section on this computer only. Putting it in the sections changes
   Canvas, and goes through runJobConfirmed: one question names every course.

   Routes (content/buildout_copy.py), all under /build/<cid>/course:
     GET  /copy          the other sections and where each stands
     POST /copy/add      {link}
     POST /copy/remove   {course_id}
     POST /copy/run      job {course_ids, replace}
     POST /copy/send     job {course_ids, publish, apply, confirm}         */
(function () {
  'use strict';
  if (!window.Studio || !Studio.buildout || !Studio.buildout.canvasExtras) return;

  const base = cid => '/build/' + encodeURIComponent(cid) + '/course';
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const STATE_PILL = { none: 'muted', copy: 'v-pass', own: 'v-warn' };
  const OUTCOME = {
    copied: ['copied', 'v-pass'], refreshed: ['brought up to date', 'v-pass'], replaced: ['replaced', 'v-warn'],
    up_to_date: ['already up to date', 'muted'], refused: ['not copied', 'v-fail'], failed: ['did not work', 'v-fail'],
    sent: ['put in Canvas', 'v-pass'], partial: ['partly put in', 'v-fail'], left_out: ['left out', 'muted'],
  };

  Studio.buildout.canvasExtras.push((cid, st, el, tools) => {
    if (!st || !st.plan) return;
    el.innerHTML = '<p class="muted">Looking for the instructor\'s other sections…</p>';
    load(cid, el);
  });

  async function load(cid, el, result) {
    let data;
    try { data = await api(base(cid) + '/copy'); }
    catch (err) {
      el.innerHTML = `<div class="callout bad">The other sections could not be listed: ${esc(firstLine(err.message))}. Nothing has been changed.</div>`;
      return;
    }
    if (!el.isConnected) return;
    paint(cid, el, data, result);
  }

  function sectionWords(s) {
    const bits = [];
    if (s.section) bits.push('Section ' + s.section);
    bits.push((s.teachers || []).length ? 'taught by ' + s.teachers.join(' and ') : 'no instructor listed in Canvas yet');
    return bits.join(' · ');
  }

  function paint(cid, el, data, result) {
    const secs = data.sections || [];
    const copies = secs.filter(s => s.state === 'copy');
    const uid = 'bc' + String(cid).replace(/\W/g, '');
    const where = [data.code, data.term].filter(Boolean).join(' in ');
    el.innerHTML = `
      <section class="boPanel bcBox" aria-labelledby="${uid}H">
        <h3 id="${uid}H" class="gwH">The instructor's other sections</h3>
        <p class="muted">Build it once, use it in every section. Copying puts this build, its outline, its material
          and every written piece into each ticked section's own build, on this computer only: nothing in Canvas
          changes. Each section keeps its own section number and instructor, so its syllabus and Start Here page
          are written for it.</p>
        ${data.copied_from ? `<p class="muted">This build was copied from
          <a href="${esc(data.copied_from.href)}">${esc(data.copied_from.name || 'another section')}</a>.</p>` : ''}
        ${secs.length ? `
          <fieldset class="bcSecs">
            <legend>Sections${where ? ' of ' + esc(where) : ''}</legend>
            <ul class="bcList">${secs.map(s => `
              <li class="bcRow">
                <label class="tick"><input type="checkbox" data-bcsec="${esc(s.course_id)}"
                  ${s.state === 'copy' ? 'data-bccopy="1"' : ''}> <b>${esc(s.name)}</b></label>
                <span class="bcMeta">${esc(sectionWords(s))}</span>
                <span class="bcWhere">${pill(s.state === 'copy' ? (s.behind ? 'copy, behind' : 'copy') : s.state === 'own' ? 'its own build' : 'no build yet', STATE_PILL[s.state] || 'muted')}
                  <span class="bcText">${esc(s.text || '')}</span></span>
                <span class="bcLinks">
                  ${s.state !== 'none' ? `<a href="${esc(s.href)}">Open its build</a>` : ''}
                  ${s.added ? `<button class="btn sm" type="button" data-bcdrop="${esc(s.course_id)}"
                    aria-label="Take ${esc(s.name)} off this list">Take off the list</button>` : ''}
                </span>
                ${s.can_replace ? `<label class="tick bcReplace"><input type="checkbox" data-bcreplace="${esc(s.course_id)}">
                  Replace its own build (${esc(n1(s.written || 0, 'written piece'))}) with this one</label>` : ''}
              </li>`).join('')}</ul>
          </fieldset>`
          : `<p class="muted">No other sections of ${esc(where || 'this course')} are in your course list. If the
              instructor has a new, empty section, paste its link below.</p>`}
        <div class="bcAdd">
          <label for="${uid}Link">Add a section by pasting its Canvas link</label>
          <input id="${uid}Link" type="text" class="bcLink" autocomplete="off"
            placeholder="The address of the section while it is open in Canvas">
          <button class="btn" type="button" data-bcadd>Add the section</button>
          <span class="hint">Reads that course in Canvas; changes nothing.</span>
        </div>
        ${secs.length ? `
          <div class="bdActs">
            <button class="btn primary" type="button" data-bcrun>Copy this build to the ticked sections</button>
            <span class="hint">On this computer only. A piece changed by hand in a section is never replaced.</span>
          </div>` : ''}
        ${copies.length ? `
          <div class="bdActs">
            <label class="tick"><input type="checkbox" data-bcpublish> Publish what is created</label>
            <button class="btn" type="button" data-bccheck>Check what would happen in each</button>
            <button class="btn danger" type="button" data-bcsend>Put it in the ticked sections…</button>
            <span class="hint">Only sections holding a copy go. You are shown every course and asked once first.</span>
          </div>` : ''}
        <div class="bcResult" role="status" aria-live="polite"></div>
      </section>`;
    wire(cid, el, data);
    if (result) showResult(el, result);
  }

  function ticked(el, attr) {
    return Array.from(el.querySelectorAll('input[' + attr + ']:checked')).map(i => i.getAttribute(attr));
  }

  function wire(cid, el, data) {
    const q = sel => el.querySelector(sel);
    const reload = res => load(cid, el, res);
    const add = q('[data-bcadd]');
    const link = q('.bcLink');
    const doAdd = async () => {
      const text = (link.value || '').trim();
      if (!text) { setStatus('paste the section\'s link first', 'err'); link.focus(); return; }
      add.disabled = true;
      try {
        const res = await api(base(cid) + '/copy/add', { body: { link: text } });
        setStatus('added ' + res.added.name, 'ok');
        announce('Section added: ' + res.added.name);
        paint(cid, el, res.state);
      } catch (err) {
        setStatus(firstLine(err.message), 'err');
        add.disabled = false;
        link.focus();
      }
    };
    add.onclick = doAdd;
    link.onkeydown = ev => { if (ev.key === 'Enter') { ev.preventDefault(); doAdd(); } };
    el.querySelectorAll('[data-bcdrop]').forEach(b => {
      b.onclick = async () => {
        try { paint(cid, el, await api(base(cid) + '/copy/remove', { body: { course_id: b.dataset.bcdrop } })); }
        catch (err) { setStatus(firstLine(err.message), 'err'); }
      };
    });
    const run = q('[data-bcrun]');
    if (run) run.onclick = () => {
      const ids = ticked(el, 'data-bcsec');
      if (!ids.length) { setStatus('tick at least one section first', 'err'); return; }
      runJob('Copying the build to the other sections',
        () => api(base(cid) + '/copy/run', { body: { course_ids: ids, replace: ticked(el, 'data-bcreplace') } }),
        res => {
          const bad = (res.courses || []).filter(r => r.outcome === 'refused' || r.outcome === 'failed').length;
          setStatus(bad ? n1(bad, 'section') + ' not copied; see why below' : 'copied; nothing in Canvas changed', bad ? 'err' : 'ok');
          announce(res.sentence || 'Copied');
          paint(cid, el, res.state || data, { kind: 'copy', res });
        }, { autoClose: true });
    };
    const copyIds = () => {
      const ids = ticked(el, 'data-bcsec');
      const ok = ids.filter(id => el.querySelector(`input[data-bcsec="${CSS.escape(id)}"][data-bccopy]`));
      if (!ok.length) { setStatus('tick at least one section that holds a copy of this build', 'err'); return null; }
      return ok;
    };
    const publish = () => !!(q('[data-bcpublish]') && q('[data-bcpublish]').checked);
    const check = q('[data-bccheck]');
    if (check) check.onclick = () => {
      const ids = copyIds();
      if (!ids) return;
      runJob('Checking what would happen in each section',
        () => api(base(cid) + '/copy/send', { body: { course_ids: ids, publish: publish(), apply: false } }),
        res => { showResult(el, { kind: 'check', res }); setStatus('checked; nothing was sent', 'ok'); },
        { autoClose: true });
    };
    const send = q('[data-bcsend]');
    if (send) send.onclick = () => {
      const ids = copyIds();
      if (!ids) return;
      const pub = publish();
      runJobConfirmed('Putting the build in the other sections',
        token => api(base(cid) + '/copy/send', { body: { course_ids: ids, publish: pub, apply: true, confirm: token } }),
        res => {
          const bad = (res.courses || []).filter(r => r.outcome === 'failed' || r.outcome === 'partial').length;
          setStatus(res.nothing ? 'nothing was put in any section'
            : bad ? n1(bad, 'section') + ' did not go in fully; see why below' : 'the build is in the sections', bad ? 'err' : 'ok');
          announce(res.sentence || 'Done');
          reload({ kind: 'send', res });
        },
        { title: 'Build this in the live sections?', verb: 'Yes, build them all' });
    };
  }

  function showResult(el, result) {
    const host = el.querySelector('.bcResult');
    if (!host || !result) return;
    const res = result.res || {};
    const rows = res.courses || [];
    if (result.kind === 'check') {
      host.innerHTML = `<h4 class="bcH">What would happen in each section</h4>
        <ul class="applyList">${rows.map(r => `<li class="${r.left_out ? 'bad' : 'planned'}"><b>${esc(r.name)}</b>
          ${r.left_out ? `<span> left out: ${esc(r.left_out)}.</span>` : `<span> ${esc(r.sentence)}</span>`}
          <a href="${esc(r.href)}">Open its build</a></li>`).join('')}</ul>
        <p class="muted gwNote">A check only. Nothing has been sent to Canvas.</p>`;
      return;
    }
    host.innerHTML = `${res.sentence ? `<div class="callout${result.kind === 'send' && res.applied ? ' ok' : ''}">${esc(res.sentence)}</div>` : ''}
      <ul class="applyList">${rows.map(r => {
        const [word, cls] = OUTCOME[r.outcome] || [r.outcome || '', 'muted'];
        const good = ['copied', 'refreshed', 'replaced', 'up_to_date', 'sent'].includes(r.outcome);
        return `<li class="${good ? 'done' : 'bad'}"><b>${esc(r.name)}</b> ${pill(word, cls)}
          <span> ${esc(r.sentence || '')}</span>${r.why && r.outcome !== 'left_out' ? `<span class="bcWhy">Why: ${esc(r.why)}</span>` : ''}
          <a href="${esc(r.href)}">Open its build</a>
          ${r.outcome === 'sent' && r.review_url ? ` · <a href="${esc(r.review_url)}" target="_blank" rel="noopener">Open its modules in Canvas</a> (opens in a new tab)` : ''}</li>`;
      }).join('')}</ul>`;
  }
})();
