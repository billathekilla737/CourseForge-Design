/* visit_sections.js: the "Other sections" tab of the Visit area.

   An instructor often teaches three or four sections built from one master,
   holding the same files. This tab lists the other sections (same course
   code, same term), says how many of their files are exactly the same as
   here, and carries the answers given here onto those files, so nobody is
   asked twice. Carrying writes only to this computer; uploading stays on the
   cross-course pages, behind one confirmation naming each course. */
(function () {
  'use strict';
  window.Studio = window.Studio || {};
  const EXT = (Studio.visit = Studio.visit || {});
  EXT.tabs = EXT.tabs || [];

  const base = cid => '/visit/' + encodeURIComponent(cid) + '/sections';
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const when = iso => (typeof fmtDate === 'function' && fmtDate(iso)) || iso || '';
  const KINDS = ['pptx', 'docx', 'pdf'];
  const mem = () => {
    S.visit = S.visit || {};
    S.visit.sections = S.visit.sections || { picked: {}, result: {} };
    return S.visit.sections;
  };
  const pickedFor = cid => {
    const m = mem();
    m.picked[cid] = m.picked[cid] || new Set();
    return m.picked[cid];
  };

  async function open(cid, body) {
    cid = String(cid);
    let st;
    try { st = await api(base(cid)); }
    catch (err) {
      body.innerHTML = `<div class="callout bad">Could not read the other sections: ${esc(firstLine(err.message))}</div>`;
      return;
    }
    if (!body.isConnected) return;
    paint(cid, body, st);
  }

  function filesCell(s) {
    const bits = KINDS.map(k => s.files[k]).filter(f => f && f.total).map(f => {
      let t = `${esc(f.label)}: ${esc(f.same)} of ${esc(f.total)} the same`;
      if (f.probably) t += ` <span class="muted">(${esc(f.probably)} probably the same, not downloaded yet)</span>`;
      return `<li>${t}</li>`;
    });
    return `<p>${esc(s.note)}</p>${bits.length ? `<ul class="vsSecsFiles">${bits.join('')}</ul>` : ''}`;
  }

  function resultHtml(res) {
    if (!res) return '';
    const rows = (res.courses || []).map(c => `
      <li><b>${esc(c.name)}</b>: ${c.carried_total
        ? esc(c.carried_text) + ' carried.'
        : '<span class="muted">nothing needed carrying.</span>'}
        ${(c.left || []).length ? `<ul class="vsSecsLeft">${c.left.map(l =>
          `<li><span class="muted">Left alone:</span> ${esc(l.text)}</li>`).join('')}</ul>` : ''}
        ${c.pdf_pending ? `<p class="hint">PDF picture descriptions are saved there. One more step writes them
          into its repaired PDFs: <a href="${esc(c.ask_href)}">open that section's questions</a> and choose
          "Write them into the PDFs".</p>` : ''}
      </li>`).join('');
    return `<div class="callout vsSecsDone">
        <h3>What was carried</h3>
        <ul class="vsSecsResult">${rows}</ul>
        <p><b>Nothing has been uploaded to Canvas yet.</b> The answers are saved on this computer, beside each
          section's own copy of the files. To upload the fixed files for several courses behind one
          confirmation that names each course, use
          <a href="#/files">ADA file compliance</a> (PowerPoint, Word and PDF files) or
          <a href="#/batch">Batch Course Restyle</a> (pages).</p>
      </div>`;
  }

  function paint(cid, body, st) {
    const sibs = st.siblings || [];
    if (!sibs.length) {
      body.innerHTML = `<p class="vsSecsNone">No other sections of ${esc(st.course)}
        ${st.term ? 'for ' + esc(st.term) + ' ' : ''}are in your course list.</p>`;
      return;
    }
    const picked = pickedFor(cid);
    [...picked].forEach(id => { if (!sibs.some(s => s.course_id === id)) picked.delete(id); });
    const fresh = sibs.filter(s => !s.looked_at);
    const res = mem().result[cid];

    body.innerHTML = `
      <p class="vsPrepWhat">${esc(n1(sibs.length, 'other section'))} of ${esc(st.code || st.course)}
        ${st.term ? 'in ' + esc(st.term) : ''}. Files that are exactly the same as here can take the answers
        already given here, so the instructor is not asked again. Carrying them writes only to this
        computer; nothing changes in Canvas.</p>
      <table class="gwTable vsSecsTable">
        <caption class="srOnly">Other sections of this course, and how many of their files are the same as here</caption>
        <thead><tr><th scope="col" class="gwPick"><span class="srOnly">Tick</span></th>
          <th scope="col">Section</th><th scope="col">Looked at</th><th scope="col">Same files as here</th></tr></thead>
        <tbody>${sibs.map(s => `<tr>
          <td class="gwPick"><input type="checkbox" data-sec="${esc(s.course_id)}"
            ${picked.has(s.course_id) ? 'checked' : ''} aria-label="Carry answers to ${esc(s.name)}"></td>
          <th scope="row"><a href="#/c/${esc(s.course_id)}/visit">${esc(s.name)}</a>
            ${(s.teachers || []).length ? `<span class="muted vsSecsWho">${esc(s.teachers.join(', '))}</span>` : ''}</th>
          <td>${s.looked_at ? esc(when(s.prepared_at)) + ((s.prep_errors || []).length
            ? ' ' + pill(n1(s.prep_errors.length, 'problem'), 'v-warn') : '')
            : '<span class="muted">not yet</span>'}</td>
          <td>${filesCell(s)}</td></tr>`).join('')}</tbody>
      </table>
      <div class="vsSecsActs vsNoPrint">
        ${fresh.length ? `<div class="vsSecsAct">
          <button class="btn" type="button" id="secPrep">Get the other ${esc(fresh.length === 1 ? 'section' : fresh.length + ' sections')} ready</button>
          <span class="hint">Reads Canvas, downloads and checks their files, and writes only to this computer.
            <span id="secPrepEta"></span></span></div>` : ''}
        <div class="vsSecsAct">
          <button class="btn primary" type="button" id="secCarry">Carry this course's answers to the ticked sections</button>
          <span class="hint" id="secCarryHint"></span></div>
      </div>
      <div id="secResult" role="status">${resultHtml(res)}</div>`;

    const carryBtn = body.querySelector('#secCarry');
    const hint = body.querySelector('#secCarryHint');
    const paintCarry = () => {
      carryBtn.disabled = !picked.size;
      hint.textContent = picked.size
        ? n1(picked.size, 'section') + ' ticked. Saves on this computer only; nothing is uploaded.'
        : 'Tick at least one section above.';
    };
    body.querySelectorAll('[data-sec]').forEach(cb => {
      cb.onchange = () => {
        if (cb.checked) picked.add(cb.dataset.sec); else picked.delete(cb.dataset.sec);
        paintCarry();
      };
    });
    paintCarry();

    carryBtn.onclick = () => {
      const ids = [...picked];
      if (!ids.length) return;
      runJob('Carrying answers to ' + n1(ids.length, 'other section'),
        () => api(base(cid) + '/carry', { body: { course_ids: ids } }),
        out => {
          mem().result[cid] = out;
          const said = (out && out.carried)
            ? n1(out.carried, 'answer') + ' carried; nothing uploaded yet'
            : 'nothing needed carrying';
          setStatus(said, 'ok');
          if (typeof announce === 'function') announce(said);
          if (body.isConnected) open(cid, body);
        });
    };

    const prep = body.querySelector('#secPrep');
    if (prep) {
      const ids = fresh.map(s => s.course_id);
      const eta = body.querySelector('#secPrepEta');
      if (eta && typeof EXT.estimate === 'function') {
        Promise.resolve().then(() => EXT.estimate({ course_ids: ids, fix_pdfs: true }))
          .then(text => { if (eta.isConnected) eta.textContent = text || ''; })
          .catch(() => {});
      }
      prep.onclick = () => runJob('Getting ' + n1(ids.length, 'section') + ' ready',
        () => api('/visit/prep', { body: { course_ids: ids, fix_pdfs: true } }),
        out => {
          const bad = ((out && out.failures) || []).length;
          const said = bad ? 'done, with ' + n1(bad, 'problem') : n1(ids.length, 'section') + ' ready';
          setStatus(said, bad ? 'err' : 'ok');
          if (typeof announce === 'function') announce(said);
          if (body.isConnected) open(cid, body);
        });
    }
  }

  EXT.tabs.push({ id: 'sections', label: 'Other sections', open });
})();
