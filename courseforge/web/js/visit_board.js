/* visit_board.js: follow-ups and the course board.

   Two places:
     the report card   where this course stands (a status the designer picks)
                       and what the designer promised to come back to
     the home page     follow-ups due soon, then every course by status

   Everything is kept on this computer; nothing here touches Canvas. A status
   is only ever suggested, never changed for the designer. */
(function () {
  'use strict';

  window.Studio = window.Studio || {};
  const EXT = (Studio.visit = Studio.visit || {});
  EXT.tabs = EXT.tabs || [];
  EXT.cardExtras = EXT.cardExtras || [];

  const base = cid => '/visit/' + encodeURIComponent(cid);
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const when = iso => (typeof fmtDate === 'function' && fmtDate(iso)) || iso || '';
  const say = (text, cls) => {
    if (typeof setStatus === 'function') setStatus(text, cls || 'ok');
    if (typeof announce === 'function') announce(text);
  };
  const oops = err => say(typeof firstLine === 'function' ? firstLine(err && err.message) : String(err && err.message || err), 'err');

  /* A due date is a day, "2026-12-03", in the designer's own calendar: made
     from its parts so no time zone moves it a day. */
  function dayOf(ymd) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(ymd || ''));
    return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null;
  }
  function sayDay(ymd) {
    const d = dayOf(ymd);
    if (!d) return ymd || '';
    return d.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
  }
  function todayYmd() {
    const d = new Date();
    const p = n => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
  }
  // "Overdue" is said in words, not only shown in colour.
  const overdueTag = '<span class="vbOver"><span aria-hidden="true">! </span>Overdue</span>';
  const dueText = n => n.due
    ? (n.overdue && !n.done ? overdueTag + ' was due ' : 'due ') + esc(sayDay(n.due)) : 'no date';

  /* -------------------------------------------------- on the report card */
  async function cardExtra(cid, card, el) {
    let st;
    try { st = await api(base(cid) + '/board'); }
    catch (err) {
      el.innerHTML = `<h3>Status and follow-ups</h3>
        <p class="callout bad">The follow-ups could not be read: ${esc(firstLine(err.message))}</p>`;
      return;
    }
    if (!el.isConnected) return;
    el.classList.add('vbCard');
    el.setAttribute('aria-labelledby', 'vbCardH');
    paintCard(cid, el, st, null);
  }

  function paintCard(cid, el, st, focusSel) {
    const open = st.notes.filter(n => !n.done);
    const done = st.notes.filter(n => n.done);
    const sug = st.suggestion;
    const editing = el.dataset.editing || '';

    const noteRow = n => {
      if (n.id === editing) {
        return `<li class="vbNote vbEditing" data-note="${esc(n.id)}">
          <form class="vbEditForm" data-editform="${esc(n.id)}">
            <label class="vbLbl" for="vbEt-${esc(n.id)}">Follow-up</label>
            <input id="vbEt-${esc(n.id)}" type="text" maxlength="500" value="${esc(n.text)}">
            <label class="vbLbl" for="vbEd-${esc(n.id)}">Due <span class="muted">(optional)</span></label>
            <input id="vbEd-${esc(n.id)}" type="date" value="${esc(n.due || '')}">
            <button class="btn sm primary" type="submit">Save</button>
            <button class="btn sm" type="button" data-cancel="${esc(n.id)}">Cancel</button>
          </form></li>`;
      }
      return `<li class="vbNote${n.overdue ? ' over' : ''}${n.done ? ' done' : ''}" data-note="${esc(n.id)}">
        <input type="checkbox" id="vbTick-${esc(n.id)}" data-tick="${esc(n.id)}" ${n.done ? 'checked' : ''}>
        <label for="vbTick-${esc(n.id)}" class="vbText">${n.done ? '<span class="srOnly">Done: </span>' : ''}${esc(n.text)}</label>
        <span class="vbMeta">${dueText(n)} · written ${esc(when(n.written_at))}</span>
        <span class="vbActs vsNoPrint">
          <button class="btn sm" type="button" data-edit="${esc(n.id)}" aria-label="Edit: ${esc(n.text)}">Edit</button>
          <button class="btn sm danger" type="button" data-del="${esc(n.id)}" aria-label="Delete: ${esc(n.text)}">Delete</button>
        </span></li>`;
    };

    el.innerHTML = `<h3 id="vbCardH">Status and follow-ups</h3>
      <p class="hint">Kept on this computer for your own board on the home page. Nothing here changes Canvas.</p>
      <fieldset class="vbStatus">
        <legend>Where this course stands</legend>
        ${st.statuses.map((s, i) => `<label class="vbRadio"><input type="radio" name="vbStatus-${esc(cid)}"
            value="${esc(s)}" ${s === st.status ? 'checked' : ''} id="vbS${i}"> ${esc(s)}</label>`).join('')}
        ${!st.chosen ? '<span class="hint">Not picked yet.</span>' : ''}
      </fieldset>
      ${sug ? `<p class="vbSuggest vsNoPrint">Suggested: <b>${esc(sug.status)}</b>, because ${esc(sug.why)}.
          <button class="btn sm" type="button" id="vbUseSug">Set the status to ${esc(sug.status)}</button></p>` : ''}
      <h4 class="vbSub">Follow-ups${open.length ? ' <span class="vbCount">' + esc(open.length) + ' open</span>' : ''}</h4>
      <form class="vbAdd vsNoPrint" id="vbAdd">
        <label class="vbLbl" for="vbNew">New follow-up</label>
        <input id="vbNew" type="text" maxlength="500" autocomplete="off"
          placeholder="For example: send the captioned version of the week 3 video">
        <label class="vbLbl" for="vbNewDue">Due <span class="muted">(optional)</span></label>
        <input id="vbNewDue" type="date">
        <button class="btn primary sm" type="submit">Add follow-up</button>
      </form>
      ${open.length ? `<ul class="vbNotes" aria-label="Open follow-ups">${open.map(noteRow).join('')}</ul>`
        : '<p class="muted vbNone">No open follow-ups.</p>'}
      ${done.length ? `<details class="vbDone"><summary>${esc(n1(done.length, 'follow-up'))} done</summary>
          <ul class="vbNotes" aria-label="Done follow-ups">${done.map(noteRow).join('')}</ul></details>` : ''}`;

    const send = async (body, said, focus) => {
      try {
        const fresh = await api(base(cid) + '/board', { body });
        if (!el.isConnected) return;
        say(said, 'ok');
        paintCard(cid, el, fresh, focus);
        return true;
      } catch (err) { oops(err); return false; }
    };

    el.querySelectorAll('.vbStatus input[type=radio]').forEach((r, i) => {
      r.onchange = () => { if (r.checked) send({ action: 'status', status: r.value }, 'status set to ' + r.value, '#vbS' + i); };
    });
    const use = el.querySelector('#vbUseSug');
    if (use) use.onclick = () => {
      const i = st.statuses.indexOf(sug.status);
      send({ action: 'status', status: sug.status }, 'status set to ' + sug.status, '#vbS' + i);
    };
    el.querySelector('#vbAdd').onsubmit = async ev => {
      ev.preventDefault();
      const text = el.querySelector('#vbNew'), due = el.querySelector('#vbNewDue');
      if (!text.value.trim()) { say('type what needs following up first', 'err'); text.focus(); return; }
      const ok = await send({ action: 'add', text: text.value, due: due.value }, 'follow-up added', '#vbNew');
      if (!ok) text.focus();
    };
    el.querySelectorAll('[data-tick]').forEach(cb => {
      cb.onchange = () => {
        const id = cb.dataset.tick;
        send({ action: cb.checked ? 'done' : 'reopen', id },
          cb.checked ? 'follow-up marked done' : 'follow-up reopened', '#vbTick-' + cssId(id));
      };
    });
    el.querySelectorAll('[data-edit]').forEach(b => {
      b.onclick = () => { el.dataset.editing = b.dataset.edit; paintCard(cid, el, st, '#vbEt-' + cssId(b.dataset.edit)); };
    });
    el.querySelectorAll('[data-cancel]').forEach(b => {
      b.onclick = () => { const id = b.dataset.cancel; el.dataset.editing = ''; paintCard(cid, el, st, '[data-edit="' + cssId(id) + '"]'); };
    });
    el.querySelectorAll('[data-editform]').forEach(f => {
      const id = f.dataset.editform;
      f.onsubmit = async ev => {
        ev.preventDefault();
        const text = f.querySelector('input[type=text]').value, due = f.querySelector('input[type=date]').value;
        el.dataset.editing = '';
        const ok = await send({ action: 'edit', id, text, due }, 'follow-up saved', '[data-edit="' + cssId(id) + '"]');
        if (!ok) { el.dataset.editing = id; }
      };
      f.onkeydown = ev => { if (ev.key === 'Escape') { ev.preventDefault(); f.querySelector('[data-cancel]').click(); } };
    });
    el.querySelectorAll('[data-del]').forEach(b => {
      b.onclick = () => {
        const n = st.notes.find(x => x.id === b.dataset.del);
        if (!n) return;
        // Asked on the button itself, not in a browser pop-up: the first
        // press arms it, a second within a few seconds deletes.
        if (b.dataset.armed !== '1') {
          b.dataset.armed = '1';
          b.textContent = 'Delete for good?';
          b.setAttribute('aria-label', 'Delete for good, it cannot be brought back: ' + n.text);
          announce('Press Delete again to remove this follow-up. It cannot be brought back.');
          setTimeout(() => {
            if (!b.isConnected || b.dataset.armed !== '1') return;
            delete b.dataset.armed;
            b.textContent = 'Delete';
            b.setAttribute('aria-label', 'Delete: ' + n.text);
          }, 6000);
          return;
        }
        send({ action: 'delete', id: n.id }, 'follow-up deleted', '#vbNew');
      };
    });

    const target = focusSel && el.querySelector(focusSel);
    if (target) target.focus();
  }

  // Note ids are hex from the server; this keeps a selector safe regardless.
  const cssId = id => (window.CSS && CSS.escape) ? CSS.escape(String(id)) : String(id).replace(/[^\w-]/g, '');

  EXT.cardExtras.push(cardExtra);

  /* ---------------------------------------------------------- home page */
  let homeSeq = 0;

  function homeHtml(b) {
    const courses = b.courses || [];
    if (!courses.length) {
      return `<p class="hint vbQuiet">Statuses and follow-ups you set on a course's Visit tab appear here.</p>`;
    }
    const today = b.today || todayYmd();
    const soon = (b.soon || []).map(s => `<li class="vbNote${s.overdue ? ' over' : ''}">
        <input type="checkbox" id="vbH-${esc(s.course_id)}-${esc(s.id)}" data-hdone="${esc(s.id)}" data-cid="${esc(s.course_id)}">
        <label for="vbH-${esc(s.course_id)}-${esc(s.id)}" class="vbText">${esc(s.text)}</label>
        <span class="vbMeta">${s.overdue ? overdueTag + ' was due ' : (s.due === today ? 'due today, ' : 'due ')}${esc(sayDay(s.due))}
          · <a href="#/c/${esc(s.course_id)}/visit">${esc(s.name)}</a></span></li>`).join('');

    const groups = (b.statuses || []).map(status => {
      const rows = courses.filter(c => c.status === status);
      if (!rows.length) return '';
      return `<section class="vbGroup" aria-label="${esc(status)}">
        <h4>${esc(status)} <span class="vbCount">${esc(rows.length)}</span></h4>
        <ul>${rows.map(c => {
          const bits = [];
          if (c.open) bits.push(n1(c.open, 'open follow-up'));
          if (c.next_due) bits.push('next due ' + sayDay(c.next_due));
          if (c.visit_live) bits.push('visit in progress');
          else if (c.visited_at) bits.push('visited ' + when(c.visited_at));
          if (c.prepared_at) bits.push('looked at ' + when(c.prepared_at));
          if (!c.chosen) bits.push('status not picked yet');
          return `<li><a href="${esc(c.href || '#/c/' + c.course_id + '/visit')}">${esc(c.name)}</a>
            ${c.overdue ? overdueTag : ''}
            <span class="vbMeta">${esc(bits.join(' · '))}</span></li>`;
        }).join('')}</ul></section>`;
    }).join('');

    return `<section class="vbHome" aria-labelledby="vbHomeH">
      <div class="sectionHead"><h2 id="vbHomeH">Your course board</h2>
        <span class="hint">where each course stands, on this computer</span></div>
      ${soon ? `<div class="vbSoon"><h3>Follow-ups due in the next 7 days or overdue</h3>
          <ul class="vbNotes">${soon}</ul></div>` : ''}
      <div class="vbGroups">${groups}</div>
    </section>`;
  }

  async function paintHome() {
    const host = document.getElementById('pickerBoard');
    if (!host) return;
    const seq = ++homeSeq;
    let b;
    try { b = await api('/visit/board'); }
    catch (err) {
      if (seq !== homeSeq) return;
      host.innerHTML = `<p class="hint vbQuiet">Your course board could not be read: ${esc(
        typeof firstLine === 'function' ? firstLine(err.message) : String(err.message || ''))}</p>`;
      return;
    }
    if (seq !== homeSeq || !host.isConnected) return;
    host.innerHTML = homeHtml(b);
    host.querySelectorAll('[data-hdone]').forEach(cb => {
      cb.onchange = async () => {
        if (!cb.checked) return;
        cb.disabled = true;
        try {
          await api(base(cb.dataset.cid) + '/board', { body: { action: 'done', id: cb.dataset.hdone } });
          say('follow-up marked done', 'ok');
          await paintHome();
          const head = document.getElementById('vbHomeH');
          const next = host.querySelector('[data-hdone]');
          if (next) next.focus(); else if (head) { head.tabIndex = -1; head.focus(); }
        } catch (err) { cb.checked = false; cb.disabled = false; oops(err); }
      };
    });
  }

  document.addEventListener('studio:picker', () => {
    try { paintHome(); } catch (_) { /* the home page must still show */ }
  });
})();
